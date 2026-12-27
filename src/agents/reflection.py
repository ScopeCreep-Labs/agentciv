"""An agent's own words, kept for it.

Two kinds of words are kept, and nothing else: what the agent said when it
was asked to look back, and what it chose to keep with ``reflect``. The
engine writes nothing here in its own voice and never rewrites a word.
Kept words are kept whole, apart from the agent's memory of events, so that
the flood of discovery cannot evict them; the same words said again count on
the first saying; and the agent is shown the newest, and any that name
something in its sight.
"""

from __future__ import annotations

import re

from src.agents.llm import sentences_up_to
from src.types import AgentState, Reflection

# How many thoughts are kept, how many are shown, and how much of each
REFLECTIONS_KEPT = 30
SHOWN = 4
NEWEST_SHOWN = 2
SHOWN_WHOLE_CHARS = 600

ORIGINS = ("looking back", "kept")

_NOT_WORD = re.compile(r"[\W_]+")

HEADING = (
    "YOUR OWN WORDS — what you said when you were asked to look back, and "
    "what you chose to keep. Nobody wrote these but you:"
)


def normalise_words(text: str) -> str:
    """Words as the same whatever their capital letters, spacing or punctuation, in any script."""
    return " ".join(_NOT_WORD.sub(" ", text.lower()).split())


def keep_words(agent: AgentState, tick: int, text: str, origin: str) -> bool:
    """Keep words the agent has said, whole. False when there were none to keep.

    The same words said again count on the first saying and take the later
    tick. At most ``REFLECTIONS_KEPT`` thoughts are kept: the one said
    longest ago gives way.
    """
    if origin not in ORIGINS:
        raise ValueError(f"words are kept as one of {ORIGINS}, not {origin!r}")
    words = text.strip()
    if not words:
        return False
    same = normalise_words(words)
    for kept in agent.reflections:
        if normalise_words(kept.text) == same:
            kept.times += 1
            kept.tick_last = tick
            return True
    if len(agent.reflections) >= REFLECTIONS_KEPT:
        agent.reflections.remove(min(agent.reflections, key=lambda kept: kept.tick_last))
    agent.reflections.append(
        Reflection(tick_first=tick, tick_last=tick, times=1, text=words, origin=origin)
    )
    return True


def describe_own_words(agent: AgentState, hints: tuple[str, ...] = ()) -> list[str]:
    """The kept words for the agent's prompt: the heading and up to four entries.

    The two said most recently, and up to two more that name something in
    the agent's sight. Each is shown in whole sentences up to
    ``SHOWN_WHOLE_CHARS``; nothing when nothing is kept.
    """
    if not agent.reflections:
        return []
    by_recency = sorted(agent.reflections, key=lambda kept: kept.tick_last, reverse=True)
    chosen = by_recency[:NEWEST_SHOWN]
    # What is in sight is named in any case, as the agent may write it
    lowered = [hint.lower() for hint in hints]
    chosen += [
        kept
        for kept in by_recency[NEWEST_SHOWN:]
        if any(hint in kept.text.lower() for hint in lowered)
    ][: SHOWN - NEWEST_SHOWN]
    lines = [HEADING]
    for kept in chosen:
        if kept.origin == "looking back":
            head = f"- Tick {kept.tick_first}, looking back"
        else:
            head = f"- Tick {kept.tick_first}, kept by you"
        if kept.times > 1:
            head += f" (said also at tick {kept.tick_last})"
        lines.append(f'{head}: "{sentences_up_to(kept.text, SHOWN_WHOLE_CHARS)}"')
    return lines
