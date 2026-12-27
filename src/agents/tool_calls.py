"""Tools: the actions an agent can take, offered to the model, and its calls read back.

A backend with tool calling on is asked to decide by calling a tool. A call
becomes the same ``Action`` the text parser builds, so everything after the
decision (execution, feedback, events, memory) is unchanged. No action is
inferred from the words of the reply.

One step is one action. A reply may also set a goal, replace a plan or keep a
thought. A call
that cannot be carried out becomes a wait that carries the reason, so the
agent is told and nothing is done.
"""

from __future__ import annotations

from collections.abc import Callable

from src.agents.llm import ToolCall, reason_from
from src.agents.naming import name_problem, normalise_name
from src.types import Action, ActionType, AgentState, WorldState

RESOURCES = ("water", "food", "material")
BASE_STRUCTURES = ("shelter", "storage", "marker", "path")

GOAL_TOOL = "set_goal"
PLAN_TOOL = "update_plan"
REFLECT_TOOL = "reflect"
NAME_TOOL = "name_self"

# One step, by compass name. A test checks these against the text parser's own.
DIRECTIONS: dict[str, tuple[int, int]] = {
    "north": (0, -1),
    "south": (0, 1),
    "east": (1, 0),
    "west": (-1, 0),
    "northeast": (1, -1),
    "northwest": (-1, -1),
    "southeast": (1, 1),
    "southwest": (-1, 1),
}


# ---------------------------------------------------------------------------
# What is offered to the model
# ---------------------------------------------------------------------------


def _tool(
    name: str,
    description: str,
    properties: dict | None = None,
    required: tuple[str, ...] = (),
) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": list(required),
            },
        },
    }


def tool_definitions() -> list[dict]:
    """One tool for each action an agent can take, in the OpenAI tool shape."""
    resource = {
        "type": "string",
        "enum": list(RESOURCES),
        "description": "Which resource.",
    }
    other_agent_id = {"type": "integer", "description": "The id of another agent."}
    return [
        _tool(
            "gather",
            "Take one unit of a resource from the tile you stand on into your inventory.",
            {"resource": resource},
            ("resource",),
        ),
        _tool(
            "move",
            "Move one tile. Give exactly one of direction, toward_agent_id or to.",
            {
                "direction": {
                    "type": "string",
                    "enum": list(DIRECTIONS),
                    "description": "The way to go.",
                },
                "toward_agent_id": {**other_agent_id, "description": "One step toward this agent."},
                "to": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 2,
                    "maxItems": 2,
                    "description": "One step toward this tile, as [x, y].",
                },
            },
        ),
        _tool(
            "build",
            "Build a structure on your tile from resources in your inventory.",
            {
                "structure": {
                    "type": "string",
                    "description": (
                        "What to build: shelter, storage, marker or path, or the "
                        "name of a structure this world has discovered."
                    ),
                },
                "message": {"type": "string", "description": "For a marker: the words it leaves."},
            },
            ("structure",),
        ),
        _tool(
            "consume",
            "Use one unit of a resource from your inventory to restore that need.",
            {"resource": resource},
            ("resource",),
        ),
        _tool(
            "store",
            "Put one unit of a resource from your inventory into a storage on your tile.",
            {"resource": resource},
            ("resource",),
        ),
        _tool(
            "give",
            "Hand one unit of a resource from your inventory to a nearby agent.",
            {"resource": resource, "to_agent_id": other_agent_id},
            ("resource", "to_agent_id"),
        ),
        _tool(
            "communicate",
            "Say something to nearby agents, or to one agent by its id.",
            {
                "message": {"type": "string", "description": "What to say."},
                "to_agent_id": {
                    **other_agent_id,
                    "description": "Leave out to speak to everyone nearby.",
                },
            },
            ("message",),
        ),
        _tool("read_marker", "Read the message left by a marker on your tile."),
        _tool("repair", "Spend one material to repair the most damaged structure on your tile."),
        _tool("wait", "Stay put and do nothing this step."),
        _tool(
            "compose",
            "Combine two structures on your tile into something new.",
            {
                "first": {"type": "string", "description": "One of the two."},
                "second": {"type": "string", "description": "The other."},
            },
            ("first", "second"),
        ),
        _tool(
            "propose_innovation",
            "Describe a new kind of structure to invent. If it is feasible, it becomes a recipe.",
            {"description": {"type": "string", "description": "What to invent and what it does."}},
            ("description",),
        ),
        _tool(
            "propose_rule",
            "Propose a collective agreement for all agents.",
            {"text": {"type": "string", "description": "The rule."}},
            ("text",),
        ),
        _tool(
            "accept_rule",
            "Accept a proposed rule.",
            {"rule_id": {"type": "integer", "description": "The rule's number."}},
            ("rule_id",),
        ),
        _tool(
            "ignore_rule",
            "Decline a proposed rule.",
            {"rule_id": {"type": "integer", "description": "The rule's number."}},
            ("rule_id",),
        ),
        _tool(
            GOAL_TOOL,
            "Set or replace your goal. Call only when you decide on a goal that is "
            "new or has changed.",
            {"goal": {"type": "string", "description": "The goal."}},
            ("goal",),
        ),
        _tool(
            PLAN_TOOL,
            "Replace your plan with these steps, in order.",
            {"steps": {"type": "array", "items": {"type": "string"}}},
            ("steps",),
        ),
        _tool(
            REFLECT_TOOL,
            "Keep a thought for your future self, in your own words: something you "
            "noticed, concluded or intend. It is shown to you at later turns and "
            "does not use your action.",
            {"text": {"type": "string", "description": "The thought, in your own words."}},
            ("text",),
        ),
        _tool(
            NAME_TOOL,
            "Give yourself a name, once, that no other agent has in any letter case: at most "
            "40 characters, on one line. It does not use your action. It is shown to other "
            "agents beside your number, where they perceive you or hear from you. A number, "
            'or "Agent N", cannot be a name.',
            {"name": {"type": "string", "description": "The name, in your own words."}},
            ("name",),
        ),
    ]


# ---------------------------------------------------------------------------
# Reading the calls
# ---------------------------------------------------------------------------


def _sign(n: int) -> int:
    return -1 if n < 0 else 1 if n > 0 else 0


def _text(arguments: dict, key: str) -> str | None:
    """A call's argument as words, or None when it is missing or blank."""
    value = arguments.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _integer(arguments: dict, key: str) -> int | None:
    """A call's argument as a whole number, or None when it is not one."""
    value = arguments.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _problem(reason: str) -> Action:
    """A wait that carries the reason a call could not be carried out."""
    return Action(type=ActionType.WAIT, problem=f"{reason}")


def _resource(call: ToolCall, arguments: dict) -> str | None:
    return arguments.get("resource") if arguments.get("resource") in RESOURCES else None


def _no_resource(call: ToolCall, arguments: dict) -> Action:
    named = arguments.get("resource")
    if named is None:
        return _problem(f"{call.name} needs a resource: {', '.join(RESOURCES)}.")
    return _problem(f"There is no resource called '{named}'. Resources are {', '.join(RESOURCES)}.")


def _gather(call, arguments, agent, world_state):
    resource = _resource(call, arguments)
    if resource is None:
        return _no_resource(call, arguments)
    return Action(type=ActionType.GATHER, resource_type=resource)


def _consume(call, arguments, agent, world_state):
    resource = _resource(call, arguments)
    if resource is None:
        return _no_resource(call, arguments)
    return Action(type=ActionType.CONSUME, resource_type=resource)


def _store(call, arguments, agent, world_state):
    resource = _resource(call, arguments)
    if resource is None:
        return _no_resource(call, arguments)
    return Action(type=ActionType.STORE, resource_type=resource)


def _give(call, arguments, agent, world_state):
    resource = _resource(call, arguments)
    if resource is None:
        return _no_resource(call, arguments)
    target = _integer(arguments, "to_agent_id")
    if target is None:
        return _problem("give needs a resource and the id of the agent to give it to.")
    if target == agent.id:
        return _problem("That is you. You cannot give something to yourself.")
    return Action(type=ActionType.GIVE, resource_type=resource, target_agent_id=target)


def _communicate(call, arguments, agent, world_state):
    message = _text(arguments, "message")
    if message is None:
        return _problem("communicate needs a message.")
    if arguments.get("to_agent_id") is not None:
        # An id that is not a number must not turn a private word into a broadcast
        target = _integer(arguments, "to_agent_id")
        if target is None:
            return _problem(
                "communicate needs the agent's id as a number, or no id to speak "
                "to everyone nearby."
            )
        return Action(type=ActionType.COMMUNICATE, message=message, target_agent_id=target)
    return Action(type=ActionType.COMMUNICATE, message=message, target_agent_id=-1)


def _move(call, arguments, agent, world_state):
    direction = arguments.get("direction")
    toward = arguments.get("toward_agent_id")
    to = arguments.get("to")

    if sum(option is not None for option in (direction, toward, to)) != 1:
        return _problem("move needs one of direction, toward_agent_id or to.")

    if direction is not None:
        vector = DIRECTIONS.get(direction) if isinstance(direction, str) else None
        if vector is None:
            return _problem(f"There is no direction called '{direction}'.")
        return Action(type=ActionType.MOVE, direction=vector)

    if toward is not None:
        other_id = _integer(arguments, "toward_agent_id")
        if other_id is None:
            return _problem("move needs the agent's id as a number.")
        other = world_state.agents.get(other_id)
        if other is None:
            return _problem(f"There is no Agent {other_id}.")
        if other is agent:
            return _problem(
                "That is you: you are already on your own tile, so there is nowhere to move."
            )
        step = (
            _sign(other.position.x - agent.position.x),
            _sign(other.position.y - agent.position.y),
        )
        if step == (0, 0):
            return _problem(
                f"You are already at Agent {other_id}'s tile, so there is nowhere to move."
            )
        return Action(type=ActionType.MOVE, direction=step)

    if not (
        isinstance(to, (list, tuple))
        and len(to) == 2
        and all(isinstance(value, int) and not isinstance(value, bool) for value in to)
    ):
        return _problem("move to needs a tile, as [x, y].")
    x, y = to
    step = (_sign(x - agent.position.x), _sign(y - agent.position.y))
    if step == (0, 0):
        return _problem(f"You are already at [{x}, {y}], so there is nowhere to move.")
    return Action(type=ActionType.MOVE, direction=step)


def _build(call, arguments, agent, world_state):
    wanted = _text(arguments, "structure")
    if wanted is None:
        return _problem("build needs the structure to build.")
    structure = wanted.lower().replace(" ", "_")
    buildable = list(BASE_STRUCTURES)
    for recipe in world_state.discovered_recipes:
        buildable += [recipe.output_name.lower().replace(" ", "_"), recipe.output_name.lower()]
    if structure not in buildable:
        return _problem(
            f"You tried to build {wanted} but there is no such thing to build here. "
            f"You can build: {', '.join(dict.fromkeys(buildable))}."
        )
    return Action(
        type=ActionType.BUILD,
        structure_type=structure,
        marker_message=_text(arguments, "message"),
    )


def _compose(call, arguments, agent, world_state):
    first, second = _text(arguments, "first"), _text(arguments, "second")
    if first is None or second is None:
        return _problem("compose needs the two structures to combine.")
    return Action(
        type=ActionType.COMPOSE,
        compose_targets=sorted(name.lower().replace(" ", "_") for name in (first, second)),
    )


def _propose_innovation(call, arguments, agent, world_state):
    description = _text(arguments, "description")
    if description is None:
        return _problem("propose_innovation needs a description of what to invent.")
    return Action(type=ActionType.PROPOSE_INNOVATION, innovation_description=description)


def _propose_rule(call, arguments, agent, world_state):
    text = _text(arguments, "text")
    if text is None:
        return _problem("propose_rule needs the words of the rule.")
    return Action(type=ActionType.PROPOSE_RULE, rule_text=text)


def _vote(action_type: ActionType) -> Callable:
    def read(call, arguments, agent, world_state):
        rule_id = _integer(arguments, "rule_id")
        if rule_id is None or rule_id < 0:
            return _problem(f"{call.name} needs the rule number.")
        return Action(type=action_type, rule_id=rule_id)

    return read


def _plain(action_type: ActionType) -> Callable:
    def read(call, arguments, agent, world_state):
        return Action(type=action_type)

    return read


_ACTIONS: dict[str, Callable] = {
    "gather": _gather,
    "move": _move,
    "build": _build,
    "consume": _consume,
    "store": _store,
    "give": _give,
    "communicate": _communicate,
    "read_marker": _plain(ActionType.READ_MARKER),
    "repair": _plain(ActionType.REPAIR),
    "wait": _plain(ActionType.WAIT),
    "compose": _compose,
    "propose_innovation": _propose_innovation,
    "propose_rule": _propose_rule,
    "accept_rule": _vote(ActionType.ACCEPT_RULE),
    "ignore_rule": _vote(ActionType.IGNORE_RULE),
}


def _set_goal(call: ToolCall) -> Action:
    goal = _text(call.arguments, "goal") if call.arguments is not None else None
    if goal is None:
        return _problem(
            _unreadable(call) if call.arguments is None else "set_goal needs the words of the goal."
        )
    return Action(type=ActionType.SET_GOAL, goal=goal)


def _name_self(call: ToolCall, agent: AgentState, world_state: WorldState) -> Action:
    """A name offered by a call: kept, or refused with the rule it broke."""
    offered = call.arguments.get("name") if call.arguments is not None else None
    if not isinstance(offered, str):
        offered = None
    problem = name_problem(offered, agent, world_state)
    return Action(
        type=ActionType.NAME_SELF,
        self_name=normalise_name(offered) if offered is not None else None,
        problem=problem,
    )


def _reflect(call: ToolCall) -> Action:
    text = _text(call.arguments, "text") if call.arguments is not None else None
    if text is None:
        return _problem(
            _unreadable(call) if call.arguments is None else "reflect needs the words to keep."
        )
    return Action(type=ActionType.REFLECT, kept_words=text)


def _update_plan(call: ToolCall) -> Action:
    steps = call.arguments.get("steps") if call.arguments is not None else None
    steps = (
        [step.strip() for step in steps if isinstance(step, str) and step.strip()]
        if isinstance(steps, list)
        else []
    )
    if not steps:
        return _problem(
            _unreadable(call) if call.arguments is None else "update_plan needs a list of steps."
        )
    return Action(type=ActionType.UPDATE_PLAN, plan_steps=steps)


def describe_calls(calls: list[ToolCall]) -> str:
    """The calls a reply made, in words: for when the reply has none of its own."""
    parts = []
    for call in calls:
        if call.arguments is None:
            parts.append(f"{call.name} (which could not be read)")
        else:
            offered = _as_offered(call.arguments)
            given = ", ".join(f"{key}={value!r}" for key, value in offered.items())
            parts.append(f"{call.name}({given})")
    return "; ".join(parts)


# The calls that change nothing in the world: a goal, a plan, a kept thought
_META_TOOLS = {GOAL_TOOL: _set_goal, PLAN_TOOL: _update_plan, REFLECT_TOOL: _reflect}


def actions_from_calls(
    calls: list[ToolCall],
    agent: AgentState,
    world_state: WorldState,
    reply: str = "",
) -> tuple[list[Action], list[str]]:
    """The actions a reply's calls ask for, and a sentence for the observation
    about each call that did nothing.

    Goal and plan calls come first, in the order made. Then the first action
    call. A later action call is not done, and a goal or plan call that cannot
    be carried out changes nothing; each gets its sentence. The agent's reason
    is the reply's own words in whole sentences, as it is for a reply read as
    text, or a description of the calls when the reply has none.
    """
    meta: list[Action] = []
    action: Action | None = None
    notes: list[str] = []

    for call in calls:
        if call.name == NAME_TOOL:
            # Named here and not in _META_TOOLS: the name is judged against
            # the agent and the world, which the other meta calls never need
            made = _name_self(call, agent, world_state)
            if made.problem is None:
                meta.append(made)
            else:
                notes.append(f"Your {call.name} call changed nothing: {made.problem}")
        elif call.name in (GOAL_TOOL, PLAN_TOOL, REFLECT_TOOL):
            made = _META_TOOLS[call.name](call)
            if made.problem is None:
                meta.append(made)
            else:
                notes.append(f"Your {call.name} call changed nothing: {made.problem}")
        elif action is None:
            action = _action(call, agent, world_state)
        else:
            notes.append(
                f"You also called {call.name}; one step is one action, so it was not done."
            )

    if action is None and notes:
        # Nothing else was called for: the step is a wait that says what went
        # wrong, so that the agent is told
        action, notes = _problem(notes[0]), notes[1:]

    actions = meta + ([action] if action is not None else [])
    # The agent's reason is the reply's own words in whole sentences, as it is
    # for a reply read as text; a reply that only calls is its own reason
    reason = reason_from(reply) or describe_calls(calls)
    for each in actions:
        each.reasoning = reason
    return actions, notes


def _unreadable(call: ToolCall) -> str:
    return f"Your call to {call.name} could not be understood: {call.error}."


# Argument names as they were first offered. A call may still carry them;
# nothing offers them any more.
_EARLIER_ARGUMENTS = {
    "to_entity_id": "to_agent_id",
    "toward_entity_id": "toward_agent_id",
}


def _as_offered(arguments: dict) -> dict:
    """A call's arguments, with any earlier argument name replaced by its own.

    A call that carries both names for one argument is read by the name in use.
    """
    offered = {_EARLIER_ARGUMENTS.get(name, name): value for name, value in arguments.items()}
    offered.update(
        {name: value for name, value in arguments.items() if name not in _EARLIER_ARGUMENTS}
    )
    return offered


def _action(call: ToolCall, agent: AgentState, world_state: WorldState) -> Action:
    """One action call: the action it asks for, or a wait that says why not."""
    if call.arguments is None:
        return _problem(_unreadable(call))
    read = _ACTIONS.get(call.name)
    if read is None:
        return _problem(f"You called '{call.name}', which is not an action you can take.")
    return read(call, _as_offered(call.arguments), agent, world_state)
