"""An agent's name, which it may give itself once.

One validator decides every name, wherever it is asked for: by a tool call,
or by a line of words. A name that breaks a rule changes nothing and does
not use the agent's one naming, and the agent is told which rule it broke,
so that it may offer another. The agent's number is never touched: it stays
the way every command addresses an agent and the way every record names it;
the name is added beside it, where another agent perceives or hears it.
"""

from __future__ import annotations

import re
import unicodedata

from src.types import AgentState, WorldState

# A name is a word or two
NAME_MAX_CHARS = 40

# How agents are told apart: a number, under either word a model may read,
# with a sign where there is one
_AN_ADDRESS = re.compile(r"^(?P<word>(?:entity|agent)\s*)?[-+]?(?P<number>.+)$", re.IGNORECASE)
# Marks that cannot be read: those that reorder text, and those that cannot be
# seen at all (a zero-width space, the directional marks, a soft hyphen, a
# byte-order mark, a word joiner). The marks that join letters in some
# scripts are read.
_UNREADABLE = (
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    "\u200b\u200e\u200f\u061c\u00ad\ufeff\u2060\u180e"
)


def normalise_name(text: str) -> str:
    """A name as kept and as compared: one line, whitespace evened, quotation marks off."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return " ".join(text.split())


def name_flaw(name: str) -> str | None:
    """Why a name in its kept form cannot be one, or None. The rules that need no world.

    A name is one line of one to forty characters that holds a letter or a
    number and no mark that cannot be read, and does not read as an address
    by number.
    """
    # A word or more: blank, or only punctuation and the like, is none
    if not any(ch.isalnum() for ch in name):
        return "A name needs a word or more."
    if any(unicodedata.category(ch) == "Cc" or ch in _UNREADABLE for ch in name):
        return "A name cannot hold a control character or an invisible mark."
    if len(name) > NAME_MAX_CHARS:
        return f"A name is at most {NAME_MAX_CHARS} characters; this is {len(name)}."
    address = _AN_ADDRESS.match(name)
    if address is not None:
        number = address.group("number")
        # A number in any of its forms; under the word, a number with anything after it
        if number.isnumeric() or (address.group("word") is not None and number[:1].isnumeric()):
            return f'"{name}" is how agents are told apart by number; a name is something else.'
    return None


def name_problem(text: str | None, agent: AgentState, world_state: WorldState) -> str | None:
    """Why ``text`` cannot be this agent's name, or None when it can.

    A name once kept cannot be changed. A new one must pass the rules that
    need no world (``name_flaw``) and be no other agent alive's in any
    letter case.
    """
    if agent.name is not None:
        return f"You already have the name {agent.name}; a name is kept and cannot be changed."
    if text is None:
        return "A name needs a word or more."
    name = normalise_name(text)
    flaw = name_flaw(name)
    if flaw is not None:
        return flaw
    for other in world_state.agents.values():
        if other.id == agent.id or other.name is None:
            continue
        if normalise_name(other.name).casefold() == name.casefold():
            return f"Agent {other.id} already has the name {other.name}."
    return None


def name_from_save(raw: object) -> str | None:
    """The name a save holds, where it is one the engine would write; None otherwise.

    A save the engine wrote holds each name in its kept form. Anything else
    in its place, a blank, a number, a form the validator would refuse, is
    read as no name rather than trusted.
    """
    if not isinstance(raw, str) or raw != " ".join(raw.split()):
        return None
    return raw if name_flaw(raw) is None else None


def calls_itself(agent: AgentState | None) -> str:
    """How another agent's self-given name is said beside its number, or nothing."""
    if agent is None or not agent.name:
        return ""
    return f" (calls itself {agent.name})"
