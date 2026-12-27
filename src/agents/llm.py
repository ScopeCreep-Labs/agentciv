"""Provider-agnostic LLM wrapper for Agent Civilisation.

Thin async wrapper supporting:
  - "openai": OpenAI Python package
  - "anthropic": Anthropic Python package
  - "google": Google Generative AI (aiohttp fallback)
  - "local": OpenAI-compatible API at a custom base URL (ollama, vllm, etc.)

Handles rate limiting with exponential backoff (max 3 retries) and returns
a safe fallback on failure so the simulation never crashes.

A simulation can also mix backends: make_llm_client() returns an LLMPool when
the config names further backends, and agents are routed by agent id.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import os
import re
from collections.abc import Callable
from typing import Any, Optional

from src.config import SimulationConfig

logger = logging.getLogger(__name__)

# Fallback response when the LLM call fails — must be a valid action
_FALLBACK_RESPONSE = "I will wait and observe."


def is_fallback_reply(text: str) -> bool:
    """Whether a reply is the placeholder call_llm returns when a call fails."""
    return text == _FALLBACK_RESPONSE


@dataclasses.dataclass(frozen=True)
class ToolCall:
    """One tool call in a model's reply.

    ``arguments`` is None when they could not be read, and ``error`` says why.
    """

    name: str
    arguments: dict | None
    raw: str
    error: str | None = None


@dataclasses.dataclass(frozen=True)
class Decision:
    """A model's reply to a request that offered tools.

    ``fallback`` is set when the model could not be reached at all; ``text``
    is then the placeholder reply.
    """

    text: str
    calls: list[ToolCall]
    fallback: bool = False


# An action's reason keeps whole sentences up to this many characters
REASON_MAX_CHARS = 2000

# The end of a sentence: a full stop, a question or an exclamation mark, any
# closing quote, bracket or bold mark that follows it, and then a space; or
# the end of a line
_SENTENCE_END = re.compile(r"(?<=[.!?])((?:[\"'\u201d\u2019)\]]|\*\*)*)[ \t]+|\r?\n+")

# Marks that a model or its serving template puts into a reply. They are
# mark-up, not words. One model opens a thought element, sometimes after a
# paragraph of its own; the tags go and what they hold stays. The MiniMax
# models sometimes think inside the answer and close it with a mark: what
# stands before the mark is thinking, and the answer follows it
_THOUGHT_TAGS = re.compile(r"</?thought>", re.IGNORECASE)
_THINKING_END = re.compile(r"</mm:think>", re.IGNORECASE)


def words_whole(words: str) -> str:
    """A model's words with a template's marks taken out, and nothing else removed.

    An opened thought element's tags go and what they hold stays. What stands
    before a thinking's closing mark is thinking, and the answer follows it.
    """
    words = words.strip()
    marks = list(_THINKING_END.finditer(words))
    if marks:
        words = words[marks[-1].end() :].strip()
    return _THOUGHT_TAGS.sub("", words).strip()


def sentences_up_to(words: str, limit: int) -> str:
    """Whole sentences kept up to ``limit`` characters.

    Words left out are marked with an ellipsis after a sentence's end. Only a
    first sentence that is by itself longer than the limit is cut inside a
    sentence, and then at the end of a word.
    """
    if len(words) <= limit:
        return words
    end = 0
    for mark in _SENTENCE_END.finditer(words):
        if mark.start() > limit - 2:
            break
        # After a sentence's last mark, with the closing quotes that follow it
        end = mark.end(1) if mark.group(1) is not None else mark.start()
    if end == 0:
        end = words.rfind(" ", 0, limit - 2)
        if end <= 0:
            end = limit - 2
    return words[:end].rstrip() + " …"


def reason_from(words: str) -> str:
    """A model's words for one step, as the reason of its action.

    A template's marks are taken out first; whole sentences are then kept up
    to ``REASON_MAX_CHARS`` as ``sentences_up_to`` says.
    """
    return sentences_up_to(words_whole(words), REASON_MAX_CHARS)


# Providers whose API takes tools in the OpenAI shape
_TOOL_CALLING_PROVIDERS = ("openai", "local")


def _unreachable() -> Decision:
    """The decision when the model could not be reached."""
    return Decision(text=_FALLBACK_RESPONSE, calls=[], fallback=True)


def _read_tool_call(call: Any) -> ToolCall:
    """One call as the SDK returns it: its name, and its arguments if they can be read."""
    raw = call.function.arguments or ""
    if not raw.strip():
        # A call that takes no arguments can come with nothing to read
        return ToolCall(name=call.function.name, arguments={}, raw=raw)
    error = None
    try:
        arguments = json.loads(raw)
    except ValueError:
        arguments, error = None, "its arguments were not valid JSON"
    else:
        if not isinstance(arguments, dict):
            arguments, error = None, "its arguments were not an object of named values"
    return ToolCall(name=call.function.name, arguments=arguments, raw=raw, error=error)


# Exponential backoff parameters
_MAX_RETRIES = 3
_INITIAL_BACKOFF_SECONDS = 1.0


class LLMClient:
    """Async LLM client that abstracts away the provider."""

    def __init__(self, config: SimulationConfig, name: str = "default") -> None:
        self.name = name
        self.config = config
        self.provider = config.model_provider
        self.model = config.model_name
        self.max_tokens = config.llm_max_tokens
        self.temperature = config.llm_temperature
        self.timeout_seconds = config.llm_timeout_seconds
        self.extra_body = config.llm_extra_body
        self.tool_calling = config.llm_tool_calling
        if self.tool_calling and self.provider not in _TOOL_CALLING_PROVIDERS:
            raise ValueError(
                f"llm_tool_calling needs the openai or local provider, not {self.provider}"
            )

        # Read API key from the env var specified in config, with fallback
        self.api_key: str = os.environ.get(config.api_key_env_var, "") or ""

        # For local provider, the custom base URL
        self.base_url: str = config.llm_base_url or os.environ.get(
            "AGENT_CIV_API_BASE", "http://localhost:11434/v1"
        )

        # This backend's cap on in-flight requests (0 = unlimited)
        limit = config.max_concurrent_llm_calls
        if limit < 0:
            raise ValueError(f"max_concurrent_llm_calls must be 0 or more, got {limit}")
        self.max_concurrent_calls = limit
        self._slot = asyncio.Semaphore(limit) if limit > 0 else contextlib.nullcontext()

        # Lazily initialised provider clients
        self._openai_client: Optional[object] = None
        self._anthropic_client: Optional[object] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def for_agent(self, agent_id: int) -> LLMClient:
        """The backend that speaks for this agent (one backend serves everyone)."""
        return self

    def describe(self) -> str:
        return f"{self.provider}/{self.model}"

    @property
    def backends(self) -> dict[str, LLMClient]:
        return {"default": self}

    @property
    def supports_tools(self) -> bool:
        """Whether this backend is asked for its decisions as tool calls."""
        return self.tool_calling

    async def call_llm(self, prompt: str) -> str:
        """Send a prompt to the configured LLM and return the response text.

        Retries with exponential backoff on rate-limit (429) errors.
        Returns a safe fallback string on unrecoverable failure.
        """
        return (await self.decide(prompt)).text

    async def decide(self, prompt: str, tools: list[dict] | None = None) -> Decision:
        """Send a prompt, offering tools, and return the model's decision.

        The same retries and timeout as call_llm. When the model cannot be
        reached, the decision is the placeholder reply with ``fallback`` set.
        """
        backoff = _INITIAL_BACKOFF_SECONDS

        for attempt in range(_MAX_RETRIES + 1):
            try:
                # Waiting for this backend's request slot is not counted
                # against the call timeout
                async with self._slot:
                    return await asyncio.wait_for(
                        self._decide(prompt, tools),
                        timeout=self.timeout_seconds,
                    )

            except asyncio.TimeoutError:
                logger.warning(
                    "LLM call timed out after %.0fs (provider=%s, attempt=%d/%d)",
                    self.timeout_seconds,
                    self.provider,
                    attempt + 1,
                    _MAX_RETRIES + 1,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                return _unreachable()

            except Exception as exc:
                exc_str = str(exc).lower()
                is_rate_limit = (
                    "429" in exc_str
                    or "rate" in exc_str
                    or "too many" in exc_str
                    or "quota" in exc_str
                )

                if is_rate_limit and attempt < _MAX_RETRIES:
                    logger.warning(
                        "Rate limited (attempt %d/%d). Backing off %.1fs.",
                        attempt + 1,
                        _MAX_RETRIES,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue

                # Log at warning level for import errors (no package installed),
                # error level for actual API failures
                if "package is required" in str(exc) or "ImportError" in type(exc).__name__:
                    if not getattr(self, "_import_warned", False):
                        logger.warning("LLM provider '%s' unavailable: %s", self.provider, exc)
                        self._import_warned = True
                else:
                    logger.error(
                        "LLM call failed (provider=%s, attempt=%d): %s",
                        self.provider,
                        attempt + 1,
                        exc,
                    )
                return _unreachable()

        return _unreachable()

    # ------------------------------------------------------------------
    # Provider dispatch
    # ------------------------------------------------------------------

    async def _decide(self, prompt: str, tools: list[dict] | None) -> Decision:
        """One request to this backend's provider."""
        if not tools:
            return Decision(text=await self._call(prompt), calls=[])
        match self.provider:
            case "openai" | "local":
                return await self._call_openai(prompt, tools)
            case _:
                # Refused when the client is built, so not reached
                raise ValueError(
                    f"llm_tool_calling needs the openai or local provider, not {self.provider}"
                )

    async def _call(self, prompt: str) -> str:
        """One request answered in words."""
        match self.provider:
            case "openai" | "local":
                return (await self._call_openai(prompt, tools=None)).text
            case "anthropic":
                return await self._call_anthropic(prompt)
            case "google":
                return await self._call_google(prompt)
            case _:
                logger.error("Unknown LLM provider: %s", self.provider)
                return _FALLBACK_RESPONSE

    # ------------------------------------------------------------------
    # Provider implementations
    # ------------------------------------------------------------------

    async def _call_openai(self, prompt: str, tools: list[dict] | None = None) -> Decision:
        """Call OpenAI or OpenAI-compatible API (also used for 'local' provider).

        With tools, the reply's calls are read back alongside its words.
        """
        try:
            from openai import AsyncOpenAI
        except ImportError:
            raise ImportError(
                "The 'openai' package is required for the openai/local provider. "
                "Install it with: pip install openai"
            )

        if self._openai_client is None:
            kwargs: dict = {"api_key": self.api_key}
            if self.provider == "local":
                kwargs["base_url"] = self.base_url
                if not self.api_key:
                    # Local servers need no key, but the OpenAI SDK refuses to
                    # build a client without one
                    kwargs["api_key"] = "not-needed"
            self._openai_client = AsyncOpenAI(**kwargs)

        client: AsyncOpenAI = self._openai_client  # type: ignore[assignment]
        offered: dict = {}
        if tools:
            offered = {"tools": tools, "tool_choice": "auto"}
        response = await client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            extra_body=self.extra_body or None,
            **offered,
        )

        message = response.choices[0].message
        calls = [_read_tool_call(call) for call in (message.tool_calls or [])]
        text = message.content or ""
        if not text and not calls:
            # Nothing to read in the reply: the same decision as a failed call,
            # so that a turn which stops getting replies ends as it always did
            return _unreachable()
        return Decision(text=text, calls=calls)

    async def _call_anthropic(self, prompt: str) -> str:
        """Call the Anthropic Messages API."""
        try:
            from anthropic import AsyncAnthropic
        except ImportError:
            raise ImportError(
                "The 'anthropic' package is required for the anthropic provider. "
                "Install it with: pip install anthropic"
            )

        if self._anthropic_client is None:
            # If api_key is empty, omit it so the SDK can discover from
            # ANTHROPIC_API_KEY env var automatically
            kwargs: dict = {}
            if self.api_key:
                kwargs["api_key"] = self.api_key
            self._anthropic_client = AsyncAnthropic(**kwargs)

        client: AsyncAnthropic = self._anthropic_client  # type: ignore[assignment]
        response = await client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            messages=[{"role": "user", "content": prompt}],
        )

        # Anthropic returns a list of content blocks
        if response.content:
            return response.content[0].text
        return _FALLBACK_RESPONSE

    async def _call_google(self, prompt: str) -> str:
        """Call Google Gemini API via aiohttp (no SDK dependency required)."""
        try:
            import aiohttp
        except ImportError:
            raise ImportError(
                "The 'aiohttp' package is required for the google provider. "
                "Install it with: pip install aiohttp"
            )

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": self.max_tokens,
                "temperature": self.temperature,
            },
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload) as resp:
                if resp.status == 429:
                    raise Exception("429 rate limit from Google API")
                if resp.status != 200:
                    body = await resp.text()
                    raise Exception(f"Google API returned {resp.status}: {body[:300]}")
                data = await resp.json()

        # Parse the Gemini response
        try:
            candidates = data.get("candidates", [])
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", _FALLBACK_RESPONSE)
        except (KeyError, IndexError, TypeError):
            pass

        return _FALLBACK_RESPONSE


# ---------------------------------------------------------------------------
# Several backends in one simulation
# ---------------------------------------------------------------------------

# Settings a named backend may override; everything else is inherited
_BACKEND_FIELDS = (
    "model_provider",
    "model_name",
    "api_key_env_var",
    "llm_base_url",
    "llm_max_tokens",
    "llm_temperature",
    "llm_timeout_seconds",
    "llm_extra_body",
    "llm_tool_calling",
    "max_concurrent_llm_calls",
)


def _backend_config(
    config: SimulationConfig,
    name: str,
    overrides: dict,
) -> SimulationConfig:
    """The simulation config as the named backend sees it."""
    if not isinstance(overrides, dict):
        raise TypeError(f"LLM backend '{name}' must map settings to values")
    unknown = sorted(set(overrides) - set(_BACKEND_FIELDS))
    if unknown:
        raise ValueError(
            f"LLM backend '{name}' overrides settings that are not LLM options: "
            f"{', '.join(unknown)}"
        )
    return dataclasses.replace(config, **overrides)


def _agents_matching(spec: str) -> frozenset[int] | None:
    """The agent ids an assignment names; None means every agent."""
    text = str(spec).strip().lower()
    if text in ("all", "*"):
        return None

    def unreadable() -> ValueError:
        return ValueError(
            f"cannot read agent list '{spec}' (expected ids or ranges such as '0,3,7-9', or 'all')"
        )

    ids: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise unreadable()
        bounds = [bound.strip() for bound in part.split("-")]
        if not all(bound.isdecimal() for bound in bounds):
            raise unreadable()
        if len(bounds) == 1:
            ids.add(int(part))
        else:
            low, high = sorted(int(bound) for bound in bounds)
            ids.update(range(low, high + 1))
    return frozenset(ids)


class LLMPool:
    """Several LLM backends in one simulation.

    An agent's own decisions go to the backend it is assigned to. Anything
    that is not an agent's decision (narration, judging innovations, ...)
    goes to the default backend, so a pool can stand in for an LLMClient.
    """

    def __init__(
        self,
        config: SimulationConfig,
        client_factory: Callable[..., LLMClient] = LLMClient,
    ) -> None:
        self.config = config
        self.default = client_factory(config, name="default")
        self.backends: dict[str, LLMClient] = {"default": self.default}
        for name, overrides in config.llm_backends.items():
            if name == "default":
                raise ValueError(
                    "llm_backends cannot define 'default': "
                    "the top-level LLM settings are the default backend"
                )
            backend_config = _backend_config(config, name, overrides)
            try:
                self.backends[name] = client_factory(backend_config, name=name)
            except ValueError as exc:
                # The client's own checks do not know which backend they are for
                raise ValueError(f"llm_backends '{name}': {exc}") from None
        self._routes: list[tuple[frozenset[int] | None, LLMClient]] = []
        for name, spec in config.agent_backends.items():
            if name not in self.backends:
                raise ValueError(
                    f"agent_backends names '{name}', which llm_backends does not define"
                )
            try:
                ids = _agents_matching(spec)
            except ValueError as exc:
                raise ValueError(f"agent_backends for '{name}': {exc}") from None
            self._routes.append((ids, self.backends[name]))

    def for_agent(self, agent_id: int) -> LLMClient:
        """The backend that speaks for this agent."""
        for ids, client in self._routes:
            if ids is None or agent_id in ids:
                return client
        return self.default

    async def call_llm(self, prompt: str) -> str:
        """Speak as the default backend."""
        return await self.default.call_llm(prompt)


def make_llm_client(config: SimulationConfig) -> LLMClient | LLMPool:
    """One client for the default backend, or a pool when the config names more."""
    if config.llm_backends or config.agent_backends:
        return LLMPool(config)
    return LLMClient(config)
