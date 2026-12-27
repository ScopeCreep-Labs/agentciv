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
import logging
import os
from collections.abc import Callable
from typing import Optional

from src.config import SimulationConfig

logger = logging.getLogger(__name__)

# Fallback response when the LLM call fails — must be a valid action
_FALLBACK_RESPONSE = "I will wait and observe."


def is_fallback_reply(text: str) -> bool:
    """Whether a reply is the placeholder call_llm returns when a call fails."""
    return text == _FALLBACK_RESPONSE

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

        # Read API key from the env var specified in config, with fallback
        self.api_key: str = os.environ.get(config.api_key_env_var, "") or ""

        # For local provider, the custom base URL
        self.base_url: str = (
            config.llm_base_url
            or os.environ.get("AGENT_CIV_API_BASE", "http://localhost:11434/v1")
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

    async def call_llm(self, prompt: str) -> str:
        """Send a prompt to the configured LLM and return the response text.

        Retries with exponential backoff on rate-limit (429) errors.
        Returns a safe fallback string on unrecoverable failure.
        """
        backoff = _INITIAL_BACKOFF_SECONDS

        for attempt in range(_MAX_RETRIES + 1):
            try:
                # Waiting for this backend's request slot is not counted
                # against the call timeout
                async with self._slot:
                    return await asyncio.wait_for(
                        self._call(prompt), timeout=self.timeout_seconds,
                    )

            except asyncio.TimeoutError:
                logger.warning(
                    "LLM call timed out after %.0fs (provider=%s, attempt=%d/%d)",
                    self.timeout_seconds, self.provider, attempt + 1, _MAX_RETRIES + 1,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                return _FALLBACK_RESPONSE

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
                        self.provider, attempt + 1, exc,
                    )
                return _FALLBACK_RESPONSE

        return _FALLBACK_RESPONSE

    # ------------------------------------------------------------------
    # Provider dispatch
    # ------------------------------------------------------------------

    async def _call(self, prompt: str) -> str:
        """One request to this backend's provider."""
        match self.provider:
            case "openai" | "local":
                return await self._call_openai(prompt)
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

    async def _call_openai(self, prompt: str) -> str:
        """Call OpenAI or OpenAI-compatible API (also used for 'local' provider)."""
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
        response = await client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            extra_body=self.extra_body or None,
        )

        choice = response.choices[0]
        return choice.message.content or _FALLBACK_RESPONSE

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
                    raise Exception(
                        f"Google API returned {resp.status}: {body[:300]}"
                    )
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
    "max_concurrent_llm_calls",
)


def _backend_config(
    config: SimulationConfig, name: str, overrides: dict,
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
            self.backends[name] = client_factory(
                _backend_config(config, name, overrides), name=name,
            )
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
