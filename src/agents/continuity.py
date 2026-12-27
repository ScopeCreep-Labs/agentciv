"""What the engine remembers of an agent's goals and plans, and what it says of them.

Only facts are said: when a goal or a plan was set, how long it has been
held, and how often a plan's shape has recurred. Nothing here replaces a
goal, alters a plan, or calls repetition a fault: a plan kept for many
ticks may be exactly what the agent's goal asks of it.
"""

from __future__ import annotations

import re
import unicodedata

from src.types import AgentState

# How many plans' shapes are kept, and how many times a shape must recur
# among them before the agent is told
PLAN_SHAPES_KEPT = 20
PLAN_SHAPE_SAYS = 3

# A place, as a model writes it: [x, y] or (x, y), either number negative
_PLACE = re.compile(r"\[\s*-?\d+\s*,\s*-?\d+\s*\]|\(\s*-?\d+\s*,\s*-?\d+\s*\)")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# The combining marks of every script: vowel signs and the like, which a
# word's letters carry and which `\w` leaves out
_MARKS = "".join(chr(c) for c in range(0x20000) if unicodedata.category(chr(c))[0] == "M")
# What is not a word in any script: punctuation, symbols, hyphens, spacing
_NOT_WORD = re.compile(rf"[^\w#{_MARKS}]+", re.UNICODE)

_GOAL_MEMORY = "Set new goal: "


def plan_shape(steps: list[str]) -> list[str]:
    """A plan's steps with what is incidental taken out.

    A place becomes ``place``, any other number ``#`` (an agent's or a
    rule's number included), capital letters small, and punctuation, symbols
    and spacing even. Nothing else is normalised: two steps that differ in a
    word are different steps.
    """
    shape: list[str] = []
    for step in steps:
        words = _NUMBER.sub(" # ", _PLACE.sub(" place ", step.lower()))
        shape.append(" ".join(_NOT_WORD.sub(" ", words).split()))
    return shape


def note_goal(agent: AgentState, goal: str, tick: int) -> None:
    """Record that a goal was set at a tick, and drop the ticks of goals no longer held."""
    agent.goal_set_ticks[goal] = tick
    agent.goal_set_ticks = {
        held: set_at for held, set_at in agent.goal_set_ticks.items() if held in agent.goals
    }


def note_plan(agent: AgentState, tick: int) -> None:
    """Record that the agent's plan was set at a tick, and the shape of it."""
    agent.plan_set_tick = tick
    kept = agent.plan_shapes[-(PLAN_SHAPES_KEPT - 1) :] if PLAN_SHAPES_KEPT > 1 else []
    agent.plan_shapes = [*kept, plan_shape(agent.plan)]


def _age(set_at: int | None, tick: int | None) -> str:
    """How long something set at a tick has been held; nothing where that is not known."""
    if set_at is None or tick is None:
        return ""
    held = tick - set_at
    if held <= 0:
        return " (set this tick)"
    return f" (set at tick {set_at}; held for {held} tick{'s' if held != 1 else ''})"


def describe_goals(agent: AgentState, tick: int | None) -> str:
    """The agent's goals for its prompt, each with its age where that is known."""
    if not agent.goals:
        return "none"
    return "; ".join(goal + _age(agent.goal_set_ticks.get(goal), tick) for goal in agent.goals)


def describe_plan(agent: AgentState, tick: int | None) -> list[str]:
    """The agent's plan for its prompt, with its age, and a line when its shape has recurred.

    The shape of the current plan is compared with the shapes of the last
    ``PLAN_SHAPES_KEPT`` plans set, itself included. It is spoken of when it
    is the shape of ``PLAN_SHAPE_SAYS`` or more of them.
    """
    if not agent.plan:
        return ["none"]
    lines = [" -> ".join(agent.plan) + _age(agent.plan_set_tick, tick)]
    shapes = agent.plan_shapes[-PLAN_SHAPES_KEPT:]
    shape = plan_shape(agent.plan)
    same = sum(1 for kept in shapes if kept == shape)
    if same >= PLAN_SHAPE_SAYS:
        lines.append(
            f"Ignoring places and other numbers, these steps are those of {same} "
            f"of your last {len(shapes)} plans."
        )
    return lines


def read_goal_ticks(agent: AgentState) -> None:
    """Read the tick of each held goal from what the agent remembers of setting it.

    For a save made before ticks were kept. The latest memory of setting a
    goal is the tick of its current holding; a goal with no such memory keeps
    none.
    """
    for memory in agent.memories:
        if not memory.summary.startswith(_GOAL_MEMORY):
            continue
        goal = memory.summary[len(_GOAL_MEMORY) :].strip()
        if goal in agent.goals:
            known = agent.goal_set_ticks.get(goal)
            if known is None or memory.tick > known:
                agent.goal_set_ticks[goal] = memory.tick
