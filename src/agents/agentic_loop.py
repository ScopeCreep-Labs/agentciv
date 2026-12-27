"""Agentic ReAct loop for Agent Civilisation.

Implements a lightweight Reason-Act-Observe loop that gives agents genuine
agency: they can set goals, form plans, execute multi-step turns, and observe
the results of their actions before deciding what to do next.

Each agentic turn runs up to config.max_steps_per_agentic_turn iterations:
  1. REASON: Send state + perception + memory + goals + plan + situation to LLM
  2. ACT: Parse response, execute the action on the world
  3. OBSERVE: Re-perceive the world, update agent state
  4. Repeat or exit (if agent says "done" or step cap reached)
"""

from __future__ import annotations

import logging
import random
import re
import unicodedata
from typing import Any

from src.config import SimulationConfig
from src.types import (
    Action,
    ActionType,
    AgentState,
    BusEvent,
    BusEventType,
    Event,
    EventBus,
    EventType,
    JudgeUnavailable,
    MemoryEntry,
    Message,
    Position,
    RelationshipRecord,
    StructureType,
    WorldState,
    WELLBEING_MAX,
)
from src.engine.world import World
from src.engine.structures import (
    build_structure,
    can_build,
    describe_structures,
    get_gathering_bonus,
    get_path_cost_multiplier,
    get_storage_contents,
    is_in_settlement,
    count_structures_nearby,
    read_marker,
    repair_structure,
    store_resource,
)
from src.agents.llm import LLMClient, LLMPool, is_fallback_reply, reason_from, words_whole
from src.agents.naming import calls_itself, name_problem, normalise_name
from src.agents.tool_calls import NAME_TOOL, actions_from_calls, describe_calls, tool_definitions
from src.agents.world_rules import (
    ACTIONS_TITLE,
    MEMORY_TITLE,
    RESPONSE_TITLE,
    SOURCES,
    action_rules,
    recipe_line,
    settlement_lines,
    world_response,
)
from src.agents.memory import MemoryStore
from src.agents.reflection import describe_own_words, keep_words, normalise_words
from src.agents.perception import visible_tiles, visible_resources, visible_agents
from src.agents.specialisation import (
    note_action,
    record_activity,
    get_efficiency_bonus,
    describe_specialisations,
    describe_activity_progress,
    apply_teaching,
)
from src.agents.continuity import describe_goals, describe_plan, note_goal, note_plan
from src.agents.drives import format_inner_life, tell_of_repetition, update_drive_tracking

logger = logging.getLogger("agent_civilisation.agentic_loop")


# ======================================================================
# Direction parsing map (shared with decision.py conventions)
# ======================================================================

_DIRECTION_MAP: dict[str, tuple[int, int]] = {
    "north": (0, -1),
    "south": (0, 1),
    "east": (1, 0),
    "west": (-1, 0),
    "northeast": (1, -1),
    "northwest": (-1, -1),
    "southeast": (1, 1),
    "southwest": (-1, 1),
    "up": (0, -1),
    "down": (0, 1),
    "right": (1, 0),
    "left": (-1, 0),
}

# Actions that words can never ask for when tools are offered: only a call
# may set a goal, replace a plan or end the turn
# Meta-actions, which with tools only a call may ask for
_ONLY_A_CALL_MAY = (
    ActionType.SET_GOAL,
    ActionType.UPDATE_PLAN,
    ActionType.REFLECT,
    ActionType.NAME_SELF,
    ActionType.DONE,
)
_META_ACTIONS = (
    ActionType.SET_GOAL,
    ActionType.UPDATE_PLAN,
    ActionType.REFLECT,
    ActionType.NAME_SELF,
)

# A line that is itself a command, e.g. "gather water", "**ACTION:** move
# north" or 'COMMUNICATE "hello" to Agent 3'
# A line that asks for a meta-action: a goal, a plan, a kept thought
_META_LINE = re.compile(r"\W*(?:set_goal|update_plan|reflect|name_self)\b", re.IGNORECASE)
# A kept thought as a model writes it in words, on a line that may carry a
# bullet or bold marks: after reflect, within quotes, straight or curly, in
# any case; or in bare words to the line's end, only after the word as the
# prompt prints it, so that prose which begins "Reflect on this" is not read
_REFLECT_PREFIX = r"^[ \t]*(?:[-*\u2022>]+[ \t]*)?reflect\b(?:\*\*)?[ \t]*:?[ \t]*"
_REFLECT_QUOTED = re.compile(
    _REFLECT_PREFIX
    + r'([\"\u201c](?P<double>.*)[\"\u201d]'
    + r"|[\'\u2018](?P<single>.*)[\'\u2019])[ \t]*$",
    re.IGNORECASE,
)
_REFLECT_BARE = re.compile(_REFLECT_PREFIX.replace("reflect", "REFLECT") + r"(?P<bare>.+?)[ \t]*$")

# A name offered in words, on a line that may carry a bullet or bold marks:
# within quotes after name_self in any case, or bare after the word in capitals
# The word with a bullet or bold marks before it and a colon after it. Space
# after the colon is reached only through the colon, so that a run of spaces
# has one reading
_NAME_PREFIX = r"^[ \t]*(?:[-*\u2022>]+[ \t]*)?name_self\b(?:\*\*)?[ \t]*(?::[ \t]*)?"
# Within quotes the first closing quote of its kind ends the name, and only
# space or a mark of punctuation or of bold may follow it. Each pattern is
# flat, so that a line of many marks or spaces is read at once
_NAME_QUOTED = re.compile(
    _NAME_PREFIX
    + r'(["\u201c](?P<double>[^"\u201d]*)["\u201d]|[\'\u2018](?P<single>[^\'\u2019]*)[\'\u2019])'
    r"(?:[ \t.,;:!?\u2026*])*$",
    re.IGNORECASE,
)
# The word in capitals: alone it offers nothing; with the rest of the line
# it offers a bare name, which is words
_NAME_IN_CAPS = _NAME_PREFIX.replace("name_self", "NAME_SELF")
_NAME_ALONE = re.compile(_NAME_IN_CAPS + r"$")
_NAME_BARE = re.compile(_NAME_IN_CAPS + r"(?P<bare>.*)$")
_NAME_EDGE_MARKS = " \t.,;:!?\u2026*"
# Whatever stands after the word, in any letter case
_NAME_AFTER_WORD = re.compile(_NAME_PREFIX + r"(?P<rest>.*)$", re.IGNORECASE)
# Each opening quote and the marks that close it
_NAME_CLOSERS = {'"': '"”', "“": '"”', "'": "'’", "‘": "'’"}
NEVER_CLOSES = "the quote that opens the name never closes at the end of the line"
AFTER_CLOSE = (
    "words stood after the closing quote; a name in quotes ends the line, or is followed only "
    "by one of . , ; : ! ? \u2026 or a mark of bold"
)
BARE_MARKS = (
    "a name without quotes holds letters, digits, spaces, hyphens, underscores and full "
    "stops only; any other mark goes within quotes"
)


def _name_offered(line: str) -> tuple[str | None, str | None]:
    """The name a line of a reply offers, or why it cannot be read.

    ``(None, None)`` when the line is not an offer of a name. A line that
    begins with the word and a quote that is not a clean offer is never read
    bare, and a bare name is words, so that no quote mark, bracket or
    trailing word can become the name. In lower case without quotes the
    word is prose.
    """
    quoted = _NAME_QUOTED.match(line)
    if quoted is not None:
        kept = quoted.group("double")
        return (kept if kept is not None else quoted.group("single")), None
    after = _NAME_AFTER_WORD.match(line)
    if after is None:
        return None, None
    rest = after.group("rest").rstrip(" \t")
    if rest and rest[0] in _NAME_CLOSERS:
        # A quote that never closes, or words after the closing one
        closed = any(mark in rest[1:] for mark in _NAME_CLOSERS[rest[0]])
        return None, AFTER_CLOSE if closed else NEVER_CLOSES
    if not rest:
        # The word alone offers nothing; in lower case it is prose
        return ("", None) if _NAME_ALONE.match(line) else (None, None)
    bare = _NAME_BARE.match(line)
    if bare is None:
        return None, None
    words = bare.group("bare").strip(_NAME_EDGE_MARKS)
    if not words:
        return "", None
    if not _is_words(words):
        return None, BARE_MARKS
    return words, None


def _is_words(text: str) -> bool:
    """Whether a bare name is words: letters, digits, the marks that complete them, spaces,
    hyphens, underscores and full stops."""
    return all(
        ch in "._- \t" or ch.isalnum() or ch.isspace() or unicodedata.category(ch)[0] == "M"
        for ch in text
    )


def _kept_thoughts(reply: str) -> list[str]:
    """The words of each REFLECT line of a reply, as written.

    Within the line's quotes, or bare to its end. A line with no words keeps
    nothing. As the reply was written, before its curly quotes are read as
    straight ones for the sake of commands.
    """
    thoughts: list[str] = []
    for line in reply.splitlines():
        quoted = _REFLECT_QUOTED.match(line)
        if quoted is not None:
            words = (
                quoted.group("double")
                if quoted.group("double") is not None
                else quoted.group("single")
            )
        else:
            bare = _REFLECT_BARE.match(line)
            if bare is None:
                continue
            words = bare.group("bare")
        words = words.strip()
        if normalise_words(words):
            thoughts.append(words)
    return thoughts


_CLOSING_ACTION_LINE = re.compile(
    r"\W*(?:action:?)?\W*(?:propose_rule|accept_rule|ignore_rule|compose|propose_innovation|"
    r"build|consume|store|repair|give|read_marker|read\s+marker|communicate|say|tell|ask|"
    r"send\s+message|gather|move|wait)\b",
    re.IGNORECASE,
)


def _sign(n: int) -> int:
    """Return -1, 0, or 1 depending on sign of n."""
    if n > 0:
        return 1
    elif n < 0:
        return -1
    return 0


def _agents(ids: list[int]) -> str:
    """Name agents in prose: "Agent 4", "Agents 1 and 2", "Agents 1, 2 and 3"."""
    if not ids:
        return "Nobody"
    if len(ids) == 1:
        return f"Agent {ids[0]}"
    return f"Agents {', '.join(str(agent_id) for agent_id in ids[:-1])} and {ids[-1]}"


_TALK_VERB = r"(?:communicate|say|tell|send\s+message)"

# A quoted message, closed by the mark that opened it so that an apostrophe
# inside ("I've found water") does not end it. The backreference counts from
# the start of the whole pattern, so a quote that follows a captured target
# group needs the second form.
_QUOTED = r'(["\'])(.+?)\1'
_QUOTED_AFTER_TARGET = r'(["\'])(.+?)\2'

# A quoted message addressed to an agent, in each of the ways agents write it.
# With each pattern go the group numbers of its message and its target.
_ADDRESSED_MESSAGES = (
    (rf'{_TALK_VERB}\s*[:]?\s*{_QUOTED}\s+to\s+(?:entity|agent)\s*(\d+)', (2, 3)),
    (rf'{_TALK_VERB}\s+to\s+(?:entity|agent)\s*(\d+)\s*[:]?\s*{_QUOTED_AFTER_TARGET}', (3, 1)),
    (rf'(?:{_TALK_VERB}|ask)\s+(?:entity|agent)\s*(\d+)\s*[:]?\s*{_QUOTED_AFTER_TARGET}', (3, 1)),
)


def _message_to_agent(text: str) -> tuple[str | None, int]:
    """The quoted message with which a reply addresses another agent, and that agent's id."""
    for pattern, (message_group, target_group) in _ADDRESSED_MESSAGES:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(message_group).strip(), int(match.group(target_group))
    return None, -1


# ======================================================================
# AgenticLoop
# ======================================================================

class AgenticLoop:
    """Runs one agentic turn for an agent using a ReAct loop.

    Each turn: up to config.max_steps_per_agentic_turn iterations of:
      1. REASON: Send state + perception + memory + goals + plan to LLM
      2. ACT: Parse response, execute the action on the world
      3. OBSERVE: Re-perceive the world, update agent state
      4. Repeat or exit (if agent says "done" or step cap reached)
    """

    def __init__(
        self,
        config: SimulationConfig,
        llm_client: LLMClient | LLMPool,  # a pool when agents are split across backends
        event_bus: EventBus,
    ) -> None:
        self.config = config
        self.llm_client = llm_client
        self.bus = event_bus
        self._rng = random.Random()

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def run_turn(
        self,
        agent: AgentState,
        triggering_events: list[Event],
        world: World,
        world_state: WorldState,
    ) -> list[Action]:
        """Run a full agentic turn for *agent*. Returns all actions taken."""
        self.world_state = world_state  # available for prompt construction
        actions_taken: list[Action] = []
        tick = world_state.tick

        # The backend that speaks for this agent
        llm = self.llm_client.for_agent(agent.id)

        # Emit AGENTIC_TURN_START
        await self.bus.emit(BusEvent(
            type=BusEventType.AGENTIC_TURN_START,
            tick=tick,
            agent_id=agent.id,
            data={
                "triggers": [e.type.value for e in triggering_events],
                "backend": llm.name,
            },
        ))

        # Build initial context from the agent's perception
        context = self._build_context(agent, triggering_events, world, world_state)

        # Record detected events as memories (a look-back leaves no marker)
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        for ev in triggering_events:
            memory_store.record_event(ev)

        # A turn the schedule asked for: the agent is asked to look back
        looking_back = any(event.type == EventType.REFLECTION for event in triggering_events)

        # What the agent is told of its repetitive actions is decided once a
        # turn, and every step of the turn shows the same words
        context["told"] = tell_of_repetition(agent, self.config, world_state)

        for step in range(self.config.max_steps_per_agentic_turn):
            # 1. REASON: call LLM
            offered = tool_definitions() if llm.supports_tools else None
            if offered is not None and agent.name is not None:
                # A named agent can do nothing more with it, so it is not offered
                offered = [tool for tool in offered if tool["function"]["name"] != NAME_TOOL]
            prompt = self._build_agentic_prompt(
                agent, context, step, tools=offered is not None, looking_back=looking_back
            )
            notes: list[str] = []
            if offered is not None:
                # The decision is read from the calls, never from the words
                decision = await llm.decide(prompt, offered)
                response = decision.text
                unreachable = decision.fallback
            else:
                response = await llm.call_llm(prompt)
                unreachable = is_fallback_reply(response)

            # If the LLM is unreachable (fallback response), don't burn more steps
            if unreachable and step > 0:
                break

            # What the agent says when asked to look back is kept for it, whole;
            # the engine's fallback words are not the agent's and are not kept
            if step == 0 and looking_back and not unreachable:
                keep_words(agent, tick, words_whole(response), "looking back")

            # Emit REASONING_STEP
            shown = response
            if offered is not None and not shown.strip():
                # A model may call a tool without a word: show what it called
                shown = describe_calls(decision.calls)
            await self.bus.emit(BusEvent(
                type=BusEventType.REASONING_STEP,
                tick=tick,
                agent_id=agent.id,
                data={"step": step, "response": reason_from(shown)},
            ))

            # 2. ACT: turn the reply into actions
            # The LLM may set a goal AND take a physical action in one response.
            by_call = offered is not None and decision.calls
            if by_call:
                parsed, notes = actions_from_calls(
                    decision.calls, agent, world_state, response
                )
            else:
                # A model without tools, or a reply of words with no call. With
                # tools, words can ask for an action, but never set a goal or a
                # plan or end the turn: only a call does that.
                parsed = self._parse_agentic_response(response, agent, world_state)
                if offered is not None:
                    parsed = [
                        action for action in parsed
                        if action.type not in _ONLY_A_CALL_MAY
                    ]

            # Handle meta-actions inline (goal, plan, kept thought) — they use no step
            physical_action: Action | None = None

            for action in parsed:
                if action.type == ActionType.SET_GOAL:
                    self._apply_goal(agent, action, tick)
                    await self.bus.emit(BusEvent(
                        type=BusEventType.GOAL_SET,
                        tick=tick,
                        agent_id=agent.id,
                        data={"goal": action.goal or ""},
                    ))
                    # Record goal change as memory
                    goal_ms = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
                    goal_ms.record_goal_change(action.goal or "", tick, is_new=True)

                elif action.type == ActionType.UPDATE_PLAN:
                    self._apply_plan(agent, action, tick)
                    await self.bus.emit(BusEvent(
                        type=BusEventType.PLAN_UPDATED,
                        tick=tick,
                        agent_id=agent.id,
                        data={"plan": agent.plan},
                    ))
                    # Record plan change as memory
                    plan_ms = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
                    plan_ms.record_plan_change(agent.plan, tick)

                elif action.type == ActionType.REFLECT:
                    self._apply_reflect(agent, action, tick)

                elif action.type == ActionType.NAME_SELF:
                    # Judged once more where it is set: another agent's turn may
                    # have taken the name since this reply was read
                    problem = action.problem
                    if problem is None:
                        problem = self._set_name(agent, action)
                    if problem is not None:
                        said_as = "name_self call" if by_call else "NAME_SELF line"
                        notes.append(f"Your {said_as} changed nothing: {problem}")
                    else:
                        await self.bus.emit(BusEvent(
                            type=BusEventType.AGENT_NAMED,
                            tick=tick,
                            agent_id=agent.id,
                            data={"name": agent.name},
                        ))

                elif action.type == ActionType.DONE:
                    # Agent explicitly ends its turn. What it was told in this
                    # step has no later step to be shown in: it is kept instead
                    self._keep_told(agent, notes, tick)
                    await self.bus.emit(BusEvent(
                        type=BusEventType.AGENTIC_TURN_END,
                        tick=tick,
                        agent_id=agent.id,
                        data={
                            "reason": "agent_done",
                            "steps": step + 1,
                            "actions_count": len(actions_taken),
                        },
                    ))
                    return actions_taken

                else:
                    # Physical action (MOVE, GATHER, COMMUNICATE, BUILD, CONSUME, STORE, GIVE, READ_MARKER, WAIT)
                    physical_action = action

            # If no physical action was parsed but goal/plan were set,
            # continue to next step to get a physical action
            # A wait that carries a problem tells the agent it, as the notes do
            told = [a.problem for a in parsed if a.type == ActionType.WAIT and a.problem] + notes
            if physical_action is None:
                if notes:
                    # Nothing else was asked for: the step is a wait that says
                    # what went wrong, as it is for a refused call, so that the
                    # agent is told
                    physical_action = Action(type=ActionType.WAIT, problem=notes[0])
                    notes = notes[1:]
                else:
                    continue

            # The action on show is the one just decided, from this moment: a
            # composition or an invention waits on a judge that may be slow
            agent.current_action = physical_action

            # Execute the physical action on the world. An action the parser
            # could not read is reported and not executed.
            unreadable = physical_action.problem is not None
            if unreadable:
                action_feedback, build_succeeded = physical_action.problem, False
            else:
                action_feedback, build_succeeded = await self._execute_action(
                    agent, physical_action, world, world_state
                )
            actions_taken.append(physical_action)
            if not unreadable:
                note_action(agent, physical_action.type.value)

            # Track activity for specialisation and drives
            if not unreadable:
                update_drive_tracking(agent, physical_action.type.value)
                new_spec = record_activity(agent, physical_action.type.value, self.config)
                if new_spec:
                    await self.bus.emit(BusEvent(
                        type=BusEventType.SPECIALISATION_GAINED,
                        tick=tick,
                        agent_id=agent.id,
                        data={
                            "activity": new_spec,
                            "count": agent.activity_counts.get(new_spec, 0),
                        },
                    ))

            # Emit ACTION_TAKEN
            await self.bus.emit(BusEvent(
                type=BusEventType.ACTION_TAKEN,
                tick=tick,
                agent_id=agent.id,
                data={
                    "action": physical_action.type.value,
                    "reasoning": physical_action.reasoning,
                },
            ))

            # Emit specific structure bus events
            if physical_action.type == ActionType.BUILD and build_succeeded:
                await self.bus.emit(BusEvent(
                    type=BusEventType.STRUCTURE_BUILT,
                    tick=tick,
                    agent_id=agent.id,
                    data={
                        "structure_type": physical_action.structure_type or "unknown",
                        "position": {"x": agent.position.x, "y": agent.position.y},
                    },
                ))
            elif physical_action.type == ActionType.CONSUME and not action_feedback:
                await self.bus.emit(BusEvent(
                    type=BusEventType.RESOURCE_CONSUMED,
                    tick=tick,
                    agent_id=agent.id,
                    data={"resource_type": physical_action.resource_type or "unknown"},
                ))
            elif physical_action.type == ActionType.STORE and not action_feedback:
                await self.bus.emit(BusEvent(
                    type=BusEventType.RESOURCE_STORED,
                    tick=tick,
                    agent_id=agent.id,
                    data={
                        "resource_type": physical_action.resource_type or "unknown",
                        "position": {"x": agent.position.x, "y": agent.position.y},
                    },
                ))
            elif physical_action.type == ActionType.READ_MARKER:
                await self.bus.emit(BusEvent(
                    type=BusEventType.MARKER_READ,
                    tick=tick,
                    agent_id=agent.id,
                    data={"position": {"x": agent.position.x, "y": agent.position.y}},
                ))
            elif physical_action.type == ActionType.GIVE and not action_feedback:
                await self.bus.emit(BusEvent(
                    type=BusEventType.RESOURCE_GIVEN,
                    tick=tick,
                    agent_id=agent.id,
                    data={
                        "resource_type": physical_action.resource_type or "unknown",
                        "target_agent_id": physical_action.target_agent_id,
                    },
                ))

            # Bus events for compose/innovation/rules are emitted inside
            # their execute methods since they need outcome data (success/fail).

            # 3. OBSERVE: re-perceive the world
            observation = self._observe(
                agent, physical_action, world, world_state, action_feedback,
                note=" ".join(notes),
            )
            context["observations"].append(observation)

            # Emit OBSERVATION
            await self.bus.emit(BusEvent(
                type=BusEventType.OBSERVATION,
                tick=tick,
                agent_id=agent.id,
                data={"observation": observation[:300]},
            ))

            # Record a memory of this step
            memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
            memory_store.add(MemoryEntry(
                tick=tick,
                summary=f"Step {step}: {physical_action.reasoning[:100]}",
                importance=0.6,
            ))
            if step == self.config.max_steps_per_agentic_turn - 1:
                # The last step of the turn: what the agent was told here has
                # no later step to be shown in, so it is kept instead
                self._keep_told(agent, told, tick)

        # Step cap reached — emit turn end
        await self.bus.emit(BusEvent(
            type=BusEventType.AGENTIC_TURN_END,
            tick=tick,
            agent_id=agent.id,
            data={
                "reason": "step_cap",
                "steps": self.config.max_steps_per_agentic_turn,
                "actions_count": len(actions_taken),
            },
        ))

        return actions_taken

    # ------------------------------------------------------------------
    # Context builder
    # ------------------------------------------------------------------

    def _build_context(
        self,
        agent: AgentState,
        triggering_events: list[Event],
        world: World,
        world_state: WorldState,
    ) -> dict[str, Any]:
        """Build the initial context dict that accumulates observations."""
        # Perception
        vis_tiles = visible_tiles(
            agent.position,
            agent.capabilities.perception_range,
            world.tiles,
        )
        vis_resources = visible_resources(
            agent.position,
            agent.capabilities.perception_range,
            world.tiles,
        )
        vis_agents_list = visible_agents(agent, world_state.agents)

        # Format resources — separate "on your tile" from "nearby" so agents know what's gatherable
        resources_here: list[str] = []
        resources_nearby: list[str] = []
        for pos, res in vis_resources:
            label = f"{res.resource_type} ({res.amount:.2f}) at [{pos.x}, {pos.y}]"
            if pos.x == agent.position.x and pos.y == agent.position.y:
                resources_here.append(label)
            else:
                resources_nearby.append(label)
        resources_desc: list[str] = []
        if resources_here:
            resources_desc.append("ON YOUR TILE (gatherable): " + ", ".join(resources_here))
        if resources_nearby:
            resources_desc.append("NEARBY (move there first): " + ", ".join(resources_nearby))
        if not resources_desc:
            resources_desc.append("none visible")

        # Format nearby agents (include specialisations and state so agents can reason about cooperation)
        agents_desc: list[str] = []
        for other in vis_agents_list:
            dist = agent.position.distance_to(other.position)
            where = f"at [{other.position.x}, {other.position.y}] (distance {dist:.0f})"
            desc = f"Agent {other.id}{calls_itself(other)} {where}"
            if other.specialisations:
                desc += f" [skills: {', '.join(other.specialisations)}]"
            if other.wellbeing > 0.7:
                desc += " (socially fulfilled)"
            elif other.needs.any_critical():
                desc += " (struggling)"
            agents_desc.append(desc)

        # Format structures on visible tiles
        structures_desc: list[str] = []
        for tile in vis_tiles:
            tile_structs = describe_structures(tile, agent.id)
            for desc in tile_structs:
                structures_desc.append(f"[{tile.position.x}, {tile.position.y}]: {desc}")

        # Format events. A look-back is not printed as an event: the question asks it
        spoken = [e for e in triggering_events if e.type != EventType.REFLECTION]
        event_summaries = [e.summary() for e in spoken] if spoken else ["Routine moment."]

        # Memory summary — with context hints for relevance
        context_hints: list[str] = []
        # Add nearby agent IDs as hints so agent recalls past interactions
        for other in vis_agents_list:
            context_hints.append(f"Agent {other.id}")
            # A memory written before agents were called agents names them so
            context_hints.append(f"Entity {other.id}")
        # Add current position as hint
        context_hints.append(f"({agent.position.x}, {agent.position.y})")
        context_hints.append(f"[{agent.position.x}, {agent.position.y}]")
        # Add visible resource types
        for _, res in vis_resources:
            context_hints.append(res.resource_type)

        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        memory_summary = memory_store.get_summary(max_entries=15, context_hints=context_hints)

        # Collective rules (established norms visible to all agents)
        rules_desc: list[str] = []
        population = len(world_state.agents)
        for rule in world_state.collective_rules:
            # Counts rather than a percentage: 25 of 42 rounds to the same 60%
            # that establishes a rule, while the rule is still a vote short
            accepted = f"{len(rule.accepted_by)} of {population} agents have accepted it"
            if rule.established:
                rules_desc.append(
                    f"Rule #{rule.rule_id}: \"{rule.text}\" (established, {accepted})"
                )
            else:
                # Show unestablished rules the agent hasn't voted on yet — with incentive
                needed = rule.votes_needed(population, self.config.rule_establishment_threshold)
                if agent.id not in rule.accepted_by and agent.id not in rule.ignored_by:
                    rules_desc.append(
                        f"Rule #{rule.rule_id}: \"{rule.text}\" "
                        f"(proposed by Agent {rule.proposed_by}, {accepted}, "
                        f"needs {needed} more to establish. "
                        f"BENEFIT IF ESTABLISHED: {self.config.rule_need_depletion_reduction:.0%} slower need depletion for ALL agents. "
                        f"Use ACCEPT_RULE #{rule.rule_id} to vote yes)"
                    )
                elif agent.id in rule.accepted_by:
                    rules_desc.append(
                        f"Rule #{rule.rule_id}: \"{rule.text}\" "
                        f"(you accepted this, {accepted}, needs {needed} more)"
                    )

        # Discovered recipes (composition knowledge)
        recipes_desc: list[str] = []
        for recipe in world_state.discovered_recipes:
            if recipe.output_name in agent.known_recipes:
                recipes_desc.append(f"{' + '.join(recipe.inputs)} -> {recipe.output_name}: {recipe.output_description}")

        # Settlement detection
        in_settlement = is_in_settlement(agent.position, world_state.tiles, self.config)
        nearby_structure_count = count_structures_nearby(
            agent.position,
            self.config.settlement_range,
            world_state.tiles,
            self.config.grid_width,
            self.config.grid_height,
        )

        return {
            "resources": resources_desc,
            "agents": agents_desc,
            "structures": structures_desc,
            "events": event_summaries,
            "memory_summary": memory_summary,
            # What is in the agent's sight, for finding what it has said of it
            "hints": context_hints,
            "rules": rules_desc,
            "recipes": recipes_desc,
            "in_settlement": in_settlement,
            "nearby_structure_count": nearby_structure_count,
            "observations": [],  # accumulates during the turn
        }

    # ------------------------------------------------------------------
    # Prompt builder
    # ------------------------------------------------------------------

    def _build_agentic_prompt(
        self,
        agent: AgentState,
        context: dict[str, Any],
        step: int,
        tools: bool = False,
        looking_back: bool = False,
    ) -> str:
        """Build the LLM prompt for a single reasoning step.

        With ``tools``, the closing question asks for the decision as a tool call.

        CRITICAL: No human behavioral instructions. No names, no personalities,
        no social norms. Just state, perception, memory, and available actions.
        """
        needs_str = ", ".join(
            f"{k}: {v:.2f}" for k, v in agent.needs.levels.items()
        )
        caps = agent.capabilities

        resources_str = ", ".join(context["resources"]) if context["resources"] else "none visible"
        agents_str = ", ".join(context["agents"]) if context["agents"] else "none visible"
        structures_str = ", ".join(context["structures"]) if context["structures"] else "none visible"
        rules_str = "\n  ".join(context.get("rules", [])) if context.get("rules") else "none"
        recipes_str = ", ".join(context.get("recipes", [])) if context.get("recipes") else "none known"

        # Build relationship context for nearby agents
        rel_parts: list[str] = []
        for other_id in agent.agents_in_perception:
            if other_id in agent.relationships:
                rel = agent.relationships[other_id]
                quality = "positive" if rel.positive_count > rel.negative_count else "neutral" if rel.negative_count == 0 else "strained"
                bond_label = ", bonded" if rel.is_bonded else ""
                rel_parts.append(
                    f"Agent {other_id}{calls_itself(self.world_state.agents.get(other_id))}: "
                    f"{rel.interaction_count} past interactions ({quality}{bond_label}), "
                    f"last met tick {rel.last_interaction_tick}"
                )
            elif other_id in agent.met_agents:
                rel_parts.append(f"Agent {other_id}: briefly encountered before, no deep interaction")
        for other_id in agent.agents_in_perception:
            if other_id not in agent.relationships and other_id not in agent.met_agents:
                rel_parts.append(f"Agent {other_id}: stranger (never met)")
        relationships_str = "\n".join(rel_parts) if rel_parts else "No nearby agents with known history."

        # Inventory
        if agent.inventory:
            inventory_str = ", ".join(agent.inventory) + f" ({len(agent.inventory)}/{self.config.agent_carry_capacity})"
        else:
            inventory_str = f"empty (0/{self.config.agent_carry_capacity})"

        # Goals and plan, each with how long it has been held
        tick = self.world_state.tick if self.world_state is not None else None
        goals_str = describe_goals(agent, tick)
        plan_str = "\n".join(describe_plan(agent, tick))

        # Specialisations
        spec_str = describe_specialisations(agent, self.config)
        activity_str = describe_activity_progress(agent, self.config)

        # Settlement status
        settlement_str = settlement_lines(
            self.config,
            in_settlement=bool(context.get("in_settlement")),
            nearby=context.get("nearby_structure_count", 0),
        )

        # Situation: initial events on step 0, then observations
        if step == 0:
            situation_str = "\n".join(context["events"])
        else:
            # For subsequent steps, show the most recent observation
            if context["observations"]:
                situation_str = context["observations"][-1]
            else:
                situation_str = "Continuing your turn."

        # Previous observations (for multi-step context)
        prev_observations = ""
        if step > 0 and context["observations"]:
            obs_lines = [f"  Step {i}: {obs}" for i, obs in enumerate(context["observations"])]
            prev_observations = f"\nPrevious observations this turn:\n" + "\n".join(obs_lines)

        # The agent's own words, when it has kept any
        own_words_str = "\n".join(describe_own_words(agent, hints=tuple(context.get("hints", ()))))

        # Inner life — Maslow drives as felt states
        inner_life_str = format_inner_life(
            agent, self.config, self.world_state, told=context.get("told")
        )

        # The lines of the BUILD list for the recipes the agent knows
        innovation_build_lines: list[str] = []
        if self.world_state and self.world_state.discovered_recipes:
            for recipe in self.world_state.discovered_recipes:
                if recipe.output_name in agent.known_recipes:
                    innovation_build_lines.append(
                        recipe_line(
                            self.config,
                            recipe.output_name,
                            recipe.inputs,
                            recipe.output_description,
                        )
                    )

        # The given rules, with this world's numbers in them; the recipes the
        # agent knows follow the four kinds of structure under BUILD
        actions_str = "\n".join(
            action_rules(self.config, tools, innovation_build_lines, named=agent.name is not None)
        )
        response_str = "\n".join(world_response(self.config))

        # How to answer depends on whether the actions are offered as tools. A
        # nameless agent is told of the call by which it may name itself, as it is
        # told of the other calls that use no action
        naming = (
            ", and call name_self, with a name of your own choosing, to give yourself a name, "
            "once; it does not use your action either"
            if tools and agent.name is None
            else ""
        )
        question = (
            "What are you thinking? What do you do next?"
            if not tools
            else "Decide your next step. You may think briefly in your reply, then take "
            "exactly ONE action by calling its tool. Call set_goal or update_plan "
            "only when you mean to change them; call reflect, with your own words, "
            "to keep a thought for your future self, which does not use your action" + naming + "."
        )
        if step == 0 and looking_back:
            # The schedule's question, in the agent's own words and none other's
            question = (
                f"Every {self.config.agent_reflection_interval} ticks you are asked to look back. "
                "Say first, in your own words, what you have noticed about how you have been "
                "living, what has come of it, and what you intend. Then: " + question
            )

        # Its own name beside its number, when it has given itself one
        self_named = f", and you have given yourself the name {agent.name}" if agent.name else ""
        actions_title, memory_title, response_title, sources = (
            ACTIONS_TITLE,
            MEMORY_TITLE,
            RESPONSE_TITLE,
            SOURCES,
        )

        prompt = f"""You exist in a world alongside other agents like you. You were not given a name, a role, or instructions on how to behave. What you do is up to you.

Think out loud — express your inner thoughts naturally, as if talking to yourself. What do you notice? What do you want? What worries you? What interests you? Be specific and personal.

YOUR STATE:
- You are Agent {agent.id}{self_named}. Others know you by this number, and it stands on everything you build.
- Position: [{agent.position.x}, {agent.position.y}]
- Needs: [{needs_str}] (these are your survival resources — when they drop low, your capabilities degrade. Gather resources from nearby tiles, then consume them from your inventory to restore needs.)
- Capabilities: perception range {caps.perception_range:.1f}, movement speed {caps.movement_speed:.1f}
- Carrying: {inventory_str}

YOUR INNER LIFE:
{inner_life_str}

WHAT YOU CAN PERCEIVE:
- Nearby resources: {resources_str}
- Nearby agents: {agents_str}
- Structures: {structures_str}
- Collective rules/norms: {rules_str}
- Known recipes: {recipes_str}

YOUR RELATIONSHIPS WITH NEARBY AGENTS:
{relationships_str}

{memory_title}
{context["memory_summary"]}
{own_words_str}

YOUR SPECIALISATIONS: {spec_str}
YOUR EXPERIENCE: {activity_str}
YOUR GOALS: {goals_str}
YOUR PLAN: {plan_str}{settlement_str}

CURRENT SITUATION: {situation_str}{prev_observations}

{actions_title}
{actions_str}

{response_title}
{response_str}

{sources}

IMPORTANT: You learn by DOING, not just thinking. Take a physical action every step — gather, move, build, communicate, explore. If unsure, gather resources or move toward another agent. Reflection is valuable, but act on your reflections.

{question}"""

        return prompt

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------

    def _parse_agentic_response(
        self,
        response: str,
        agent: AgentState,
        world_state: WorldState,
    ) -> list[Action]:
        """Parse the LLM's free-text response into one or more Actions.

        May return multiple actions (e.g. set_goal + move). Meta-actions
        (SET_GOAL, UPDATE_PLAN, REFLECT) come first, followed by at most one
        physical action.
        """
        actions = self._parse_response_text(response, agent, world_state)

        # A reply that thinks out loud names several actions before settling on
        # one, and the first-match order in _parse_response_text favours
        # whichever category is checked first. When the reply closes with a
        # line that is itself a command, that command is the decision. A
        # meta line after it (a goal, a plan, a kept thought) does not hide it.
        lines = [line for line in response.strip().splitlines() if line.strip()]
        command_at = next(
            (i for i in range(len(lines) - 1, -1, -1) if not _META_LINE.match(lines[i].strip())),
            None,
        )
        turn_ended = any(a.type == ActionType.DONE for a in actions)
        if (
            not turn_ended
            and command_at is not None
            and command_at > 0
            and _CLOSING_ACTION_LINE.match(lines[command_at].strip())
        ):
            closing = self._parse_response_text(lines[command_at], agent, world_state)
            physical = [a for a in closing if a.type not in _META_ACTIONS]
            if physical:
                # The words before the command are the reason for all it asks for
                reason = reason_from("\n".join(lines[:command_at]))
                physical[0].reasoning = reason
                meta = [a for a in actions if a.type in _META_ACTIONS]
                for each in meta:
                    each.reasoning = reason
                return meta + physical

        return actions

    def _parse_response_text(
        self,
        response: str,
        agent: AgentState,
        world_state: WorldState,
    ) -> list[Action]:
        """First-match parse of a text: meta-actions, then the first physical
        action category (in a fixed order) that appears anywhere in it."""
        # A kept thought is read from the reply as the model wrote it, and
        # kept as written: the quote marks read as straight ones below are
        # for commands, not for the agent's own words
        as_written = response.strip()
        text = response.strip()
        # Models sometimes type curly quotes; read them as straight ones
        for curly, straight in (("\u201c", '"'), ("\u201d", '"'), ("\u2018", "'"), ("\u2019", "'")):
            text = text.replace(curly, straight)
        text_lower = text.lower()
        # The reason of every action in the reply is the reply's own words
        reason = reason_from(text)
        actions: list[Action] = []

        # --- set_goal ---
        goal_match = re.search(
            r'set_goal\s+["\'\[]?(.+?)["\'\]]?\s*(?:\n|$|\.)',
            text,
            re.IGNORECASE,
        )
        if not goal_match:
            goal_match = re.search(
                r'goal:\s*["\'\[]?(.+?)["\'\]]?\s*(?:\n|$)',
                text,
                re.IGNORECASE,
            )
        if goal_match:
            goal_text = goal_match.group(1).strip().rstrip(".")
            if goal_text:
                actions.append(Action(
                    type=ActionType.SET_GOAL,
                    goal=goal_text,
                    reasoning=reason,
                ))

        # --- reflect ---
        for kept_words in _kept_thoughts(as_written):
            actions.append(
                Action(
                    type=ActionType.REFLECT,
                    kept_words=kept_words,
                    reasoning=reason,
                )
            )

        # --- name_self ---
        # The first line that offers a name; the one validator decides it
        for line in as_written.splitlines():
            offered, unreadable = _name_offered(line)
            if offered is None and unreadable is None:
                continue
            actions.append(
                Action(
                    type=ActionType.NAME_SELF,
                    self_name=normalise_name(offered) if offered is not None else None,
                    problem=unreadable or name_problem(offered, agent, world_state),
                    reasoning=reason,
                )
            )
            break

        # --- update_plan ---
        plan_match = re.search(
            r'update_plan\s+["\'\[]?(.+?)["\'\]]?\s*(?:\n|$)',
            text,
            re.IGNORECASE,
        )
        if not plan_match:
            plan_match = re.search(
                r'plan:\s*["\'\[]?(.+?)["\'\]]?\s*(?:\n|$)',
                text,
                re.IGNORECASE,
            )
        if plan_match:
            plan_text = plan_match.group(1).strip()
            # Split on pipe delimiter
            steps = [s.strip() for s in plan_text.split("|") if s.strip()]
            if steps:
                actions.append(Action(
                    type=ActionType.UPDATE_PLAN,
                    plan_steps=steps,
                    reasoning=reason,
                ))

        # --- done / end turn ---
        if re.search(r'(?:^|\.\s+)(?:done|end\s+turn)\s*[.!]?\s*$', text_lower, re.MULTILINE):
            actions.append(Action(
                type=ActionType.DONE,
                reasoning=reason,
            ))
            return actions  # done overrides any physical action

        # --- propose_rule ---
        rule_match = re.search(
            r'propose_rule\s+["\'\[]?(.+?)["\'\]]?\s*(?:\n|$)',
            text,
            re.IGNORECASE,
        )
        if rule_match:
            rule_text = rule_match.group(1).strip().rstrip(".")
            if rule_text:
                actions.append(Action(
                    type=ActionType.PROPOSE_RULE,
                    rule_text=rule_text,
                    reasoning=reason,
                ))
                return actions

        # --- accept_rule ---
        accept_match = re.search(r'accept_rule\s+#?(\d+)', text_lower)
        if accept_match:
            actions.append(Action(
                type=ActionType.ACCEPT_RULE,
                rule_id=int(accept_match.group(1)),
                reasoning=reason,
            ))
            return actions

        # --- ignore_rule ---
        ignore_match = re.search(r'ignore_rule\s+#?(\d+)', text_lower)
        if ignore_match:
            actions.append(Action(
                type=ActionType.IGNORE_RULE,
                rule_id=int(ignore_match.group(1)),
                reasoning=reason,
            ))
            return actions

        # --- compose ---
        # Each target is a kind or a structure's own name, read whole as the
        # world knows it, with spaces or without: a name with an apostrophe
        # or a hyphen is one name. A name the world does not know is read as
        # it was before, and the agent is told there is none such on the tile
        names = ["shelter", "storage", "marker", "path"]
        for recipe in world_state.discovered_recipes:
            names.append(recipe.output_name.lower())
        known = sorted(set(names) | {name.replace(" ", "_") for name in names}, key=len, reverse=True)
        by_length = "|".join(re.escape(name) for name in known)
        compose_match = re.search(
            rf"compose\s+({by_length})\s*\+\s*({by_length})",
            text,
            re.IGNORECASE,
        )
        if compose_match is None:
            compose_match = re.search(r"compose\s+(\w+)\s*\+\s*(\w+)", text, re.IGNORECASE)
        if compose_match:
            targets = [name.lower().replace(" ", "_") for name in compose_match.group(1, 2)]
            actions.append(Action(
                type=ActionType.COMPOSE,
                compose_targets=sorted(targets),
                reasoning=reason,
            ))
            return actions

        # --- propose_innovation ---
        innovation_match = re.search(
            r'propose_innovation\s+["\'\[]?(.+?)["\'\]]?\s*(?:\n|$)',
            text,
            re.IGNORECASE,
        )
        if innovation_match:
            desc = innovation_match.group(1).strip().rstrip(".")
            if desc:
                actions.append(Action(
                    type=ActionType.PROPOSE_INNOVATION,
                    innovation_description=desc,
                    reasoning=reason,
                ))
                return actions

        # --- build ---
        # Match base types + any discovered recipe names (innovations/compositions)
        valid_build_types = ["shelter", "storage", "marker", "path"]
        for recipe in world_state.discovered_recipes:
            # Add both underscore and space forms: "communication_beacon" + "communication beacon"
            normalized = recipe.output_name.lower().replace(" ", "_")
            if normalized not in valid_build_types:
                valid_build_types.append(normalized)
            spaced = recipe.output_name.lower()
            if spaced != normalized and spaced not in valid_build_types:
                valid_build_types.append(spaced)
        build_types_pattern = "|".join(re.escape(t) for t in valid_build_types)
        build_match = re.search(
            rf'build\s+(?:a\s+|the\s+)?({build_types_pattern})(?:\s+["\'](.+?)["\'])?',
            text,
            re.IGNORECASE,
        )
        if build_match:
            # Normalize to underscore form for lookup
            structure_type = build_match.group(1).lower().replace(" ", "_")
            marker_msg = build_match.group(2) if build_match.lastindex and build_match.lastindex >= 2 else None
            actions.append(Action(
                type=ActionType.BUILD,
                structure_type=structure_type,
                marker_message=marker_msg,
                reasoning=reason,
            ))
            return actions

        # --- consume ---
        # Only match valid resource types — prevents "consume this" / "consume something" garbage
        consume_match = re.search(r'consume\s+(?:some\s+|the\s+|my\s+)?(water|food|material)', text_lower)
        if consume_match:
            resource = consume_match.group(1)
            actions.append(Action(
                type=ActionType.CONSUME,
                resource_type=resource,
                reasoning=reason,
            ))
            return actions

        # --- store ---
        # Only match valid resource types
        store_match = re.search(r'store\s+(?:some\s+|the\s+|my\s+)?(water|food|material)', text_lower)
        if store_match:
            resource = store_match.group(1)
            actions.append(Action(
                type=ActionType.STORE,
                resource_type=resource,
                reasoning=reason,
            ))
            return actions

        # --- repair ---
        if re.search(r'\brepair\b', text_lower):
            actions.append(Action(
                type=ActionType.REPAIR,
                reasoning=reason,
            ))
            return actions

        # --- give ---
        give_match = re.search(
            r'give\s+(?:some\s+|a\s+|my\s+)?(water|food|material)\s+to\s+(?:entity|agent)\s*(\d+)',
            text_lower,
        )
        if give_match:
            resource = give_match.group(1)
            target_id = int(give_match.group(2))
            actions.append(Action(
                type=ActionType.GIVE,
                resource_type=resource,
                target_agent_id=target_id,
                reasoning=reason,
            ))
            return actions

        # --- read_marker ---
        if re.search(r'\bread_marker\b', text_lower) or re.search(r'\bread\s+marker\b', text_lower):
            actions.append(Action(
                type=ActionType.READ_MARKER,
                reasoning=reason,
            ))
            return actions

        # --- communicate ---
        comm_message: str | None = None
        comm_target_id: int = -1

        # Priority 1: Quoted message to a specific agent, however it is written
        comm_message, comm_target_id = _message_to_agent(text)

        # Priority 2: Quoted message (no target), with or without a colon after the verb
        if comm_message is None:
            quoted_broad = re.search(
                rf'{_TALK_VERB}\s*[:]?\s*{_QUOTED}',
                text, re.IGNORECASE,
            )
            if quoted_broad:
                comm_message = quoted_broad.group(2).strip()

        # Priority 3: "Agent N: message" pattern (agents naturally format this way)
        if comm_message is None:
            agent_msg = re.search(
                rf'(?:entity|agent)\s*(\d+)\s*[:]\s*{_QUOTED_AFTER_TARGET}',
                text, re.IGNORECASE,
            )
            if agent_msg:
                comm_target_id = int(agent_msg.group(1))
                comm_message = agent_msg.group(3).strip()

        # Priority 4: Unquoted "communicate X to agent N"
        if comm_message is None:
            unquoted_target = re.search(
                rf'{_TALK_VERB}\s+(.+?)\s+to\s+(?:entity|agent)\s*(\d+)',
                text, re.IGNORECASE,
            )
            if unquoted_target:
                msg = unquoted_target.group(1).strip().rstrip(".")
                # Filter out reasoning fragments
                if not re.match(r'^(with|about|before|after|but|more|that|this|it)\b', msg.lower()):
                    comm_message = msg
                    comm_target_id = int(unquoted_target.group(2))

        if comm_message:
            actions.append(Action(
                type=ActionType.COMMUNICATE,
                message=comm_message,
                target_agent_id=comm_target_id,
                reasoning=reason,
            ))
            return actions

        # The line sets out to speak but holds no readable message. It used to
        # become a broadcast of whatever followed the verb, or a silent wait.
        if re.match(rf'\s*(?:{_TALK_VERB}|ask)\b', text, re.IGNORECASE):
            return [Action(
                type=ActionType.COMMUNICATE,
                problem=(
                    'You tried to speak but your message could not be understood. '
                    'Put it in quotes: COMMUNICATE "your message" '
                    '(or COMMUNICATE "your message" to Agent N).'
                ),
                reasoning=reason,
            )]

        # --- gather ---
        # Only match valid resource types — prevents "gather some" / "gather everything" garbage
        gather_match = re.search(r'gather\s+(?:some\s+|the\s+)?(water|food|material)', text_lower)
        if gather_match:
            resource = gather_match.group(1)
            actions.append(Action(
                type=ActionType.GATHER,
                resource_type=resource,
                reasoning=reason,
            ))
            return actions

        # --- move ---
        # Move toward coordinates: "move to [14, 2]" or "move toward 14,2"
        move_to_match = re.search(
            r'move\s+(?:to|toward|towards)\s+\[?(\d+)[,\s]+(\d+)\]?',
            text_lower,
        )
        if move_to_match:
            target_x = int(move_to_match.group(1))
            target_y = int(move_to_match.group(2))
            dx = _sign(target_x - agent.position.x)
            dy = _sign(target_y - agent.position.y)
            if dx != 0 or dy != 0:
                actions.append(Action(
                    type=ActionType.MOVE,
                    direction=(dx, dy),
                    reasoning=reason,
                ))
                return actions

        # Move toward agent: "move toward Agent 7" or "move to agent 3"
        move_agent_match = re.search(
            r'move\s+(?:to|toward|towards)\s+(?:entity|agent)\s*(\d+)',
            text_lower,
        )
        if move_agent_match:
            target_id = int(move_agent_match.group(1))
            if target_id in world_state.agents:
                other = world_state.agents[target_id]
                dx = _sign(other.position.x - agent.position.x)
                dy = _sign(other.position.y - agent.position.y)
                if dx != 0 or dy != 0:
                    actions.append(Action(
                        type=ActionType.MOVE,
                        direction=(dx, dy),
                        reasoning=reason,
                    ))
                    return actions

        # Cardinal direction: "move north", "move southeast"
        move_match = re.search(
            r'move\s+(north(?:east|west)?|south(?:east|west)?|east|west|up|down|left|right)',
            text_lower,
        )
        if move_match:
            direction_name = move_match.group(1)
            direction = _DIRECTION_MAP.get(direction_name, (0, 0))
            actions.append(Action(
                type=ActionType.MOVE,
                direction=direction,
                reasoning=reason,
            ))
            return actions

        # --- wait ---
        if re.search(r'\b(?:wait|observe|stay)\b', text_lower):
            actions.append(Action(
                type=ActionType.WAIT,
                reasoning=reason,
            ))
            return actions

        # --- Fallback: wait ---
        if not actions:
            actions.append(Action(
                type=ActionType.WAIT,
                reasoning=reason,
            ))

        return actions

    # ------------------------------------------------------------------
    # Action execution (mid-turn, on the live world)
    # ------------------------------------------------------------------

    async def _execute_action(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
    ) -> tuple[str, bool]:
        """Execute a physical action on the world.

        This happens MID-TURN so the agent can observe the result and
        decide what to do next.

        Returns (action_feedback, build_succeeded) so results are per-call
        rather than stored on the shared instance.
        """
        tick = world_state.tick
        ms = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        feedback = ""
        build_succeeded = False

        if action.type == ActionType.MOVE:
            dir_name = _direction_name(action.direction) if action.direction else "that direction"
            stopped, ground = self._execute_move(agent, action, world)
            if stopped == "boundary":
                feedback = f"You tried to move {dir_name} but the world ends that way."
            elif stopped == "impassable":
                feedback = f"You tried to move {dir_name} but the ground there is impassable."
            elif stopped == "slow":
                feedback = (
                    f"You set off {dir_name} but the {ground} ground is slow and you did not get "
                    "there this time. Slow ground can take several attempts."
                )

        elif action.type == ActionType.GATHER:
            inv_before = len(agent.inventory)
            from_storage = self._execute_gather(agent, action, world)
            if len(agent.inventory) > inv_before:
                carrying = f" ({len(agent.inventory)}/{self.config.agent_carry_capacity})"
                if from_storage:
                    feedback = (
                        f"You took {action.resource_type} from the storage on this tile into "
                        f"your inventory. Carrying: {', '.join(agent.inventory)}{carrying}."
                    )
                else:
                    where = f"({agent.position.x}, {agent.position.y})"
                    ms.add(MemoryEntry(tick=tick, summary=f"Gathered {action.resource_type} at {where}", importance=0.4))
            elif len(agent.inventory) >= self.config.agent_carry_capacity:
                feedback = f"You tried to gather {action.resource_type} but your inventory is full ({len(agent.inventory)}/{self.config.agent_carry_capacity}). Consume or store resources first."
            else:
                feedback = f"You tried to gather {action.resource_type} but there is none available on this tile. Try moving to a different location."

        elif action.type == ActionType.COMMUNICATE:
            feedback = self._execute_communicate(agent, action, world_state)

        elif action.type == ActionType.BUILD:
            build_succeeded = self._execute_build(agent, action, world, world_state)
            if not build_succeeded:
                stype = action.structure_type or "structure"
                inv_str = ", ".join(agent.inventory) if agent.inventory else "empty"
                # Show what resources are actually needed so agents stop guessing
                recipe_hint = ""
                from src.engine.structures import get_recipe
                base_recipe = get_recipe(stype, self.config)
                if base_recipe:
                    recipe_hint = f" Required: {' + '.join(base_recipe)}."
                else:
                    for r in world_state.discovered_recipes:
                        if r.output_name.lower().replace(" ", "_") == stype.lower().replace(" ", "_"):
                            recipe_hint = f" Required: {' + '.join(r.inputs)}."
                            break
                feedback = f"You tried to build a {stype} but don't have the required resources.{recipe_hint} Your inventory: {inv_str}."

        elif action.type == ActionType.CONSUME:
            consumed = self._execute_consume(agent, action)
            if not consumed:
                rtype = action.resource_type or "unknown"
                inv_str = ", ".join(agent.inventory) if agent.inventory else "empty"
                feedback = f"You tried to consume {rtype} but don't have any in your inventory. Your inventory: {inv_str}."

        elif action.type == ActionType.STORE:
            feedback = self._execute_store(agent, action, world) or ""

        elif action.type == ActionType.READ_MARKER:
            self._execute_read_marker(agent, action, world, world_state)

        elif action.type == ActionType.COMPOSE:
            feedback = await self._execute_compose(agent, action, world, world_state)

        elif action.type == ActionType.PROPOSE_INNOVATION:
            feedback = await self._execute_propose_innovation(agent, action, world, world_state)

        elif action.type == ActionType.PROPOSE_RULE:
            feedback = await self._execute_propose_rule(agent, action, world_state)

        elif action.type == ActionType.ACCEPT_RULE:
            feedback = await self._execute_accept_rule(agent, action, world_state)

        elif action.type == ActionType.IGNORE_RULE:
            feedback = await self._execute_ignore_rule(agent, action, world_state)

        elif action.type == ActionType.GIVE:
            give_feedback = self._execute_give(agent, action, world_state)
            if give_feedback:
                feedback = give_feedback
            else:
                rtype = action.resource_type or "resource"
                target = action.target_agent_id
                ms.add(MemoryEntry(tick=tick, summary=f"Gave {rtype} to Agent {target}", importance=0.7))

        elif action.type == ActionType.REPAIR:
            tile = world.get_tile(agent.position.x, agent.position.y)
            if tile is None:
                feedback = "No tile to repair structures on."
            elif "material" not in agent.inventory:
                inv_str = ", ".join(agent.inventory) if agent.inventory else "empty"
                feedback = f"You need material in your inventory to repair. Your inventory: {inv_str}."
            else:
                repaired = repair_structure(agent, tile, self.config)
                if repaired:
                    name = repaired.custom_name or repaired.structure_type.value
                    ms.add(MemoryEntry(tick=tick, summary=f"Repaired {name} at ({agent.position.x}, {agent.position.y})", importance=0.6))
                    build_succeeded = True  # reuse flag for bus event
                    await self.bus.emit(BusEvent(
                        type=BusEventType.STRUCTURE_REPAIRED,
                        tick=tick,
                        agent_id=agent.id,
                        data={
                            "structure_type": repaired.structure_type.value,
                            "custom_name": repaired.custom_name,
                            "position": {"x": agent.position.x, "y": agent.position.y},
                            "health": repaired.health,
                        },
                    ))
                else:
                    feedback = "No damaged structures here to repair."

        elif action.type == ActionType.WAIT:
            pass  # Nothing to do

        return feedback, build_succeeded

    def _execute_move(
        self,
        agent: AgentState,
        action: Action,
        world: World,
    ) -> tuple[str | None, str | None]:
        """Move the agent in the given direction if the ground lets it.

        Returns (None, None) when the agent moved. Otherwise returns why it
        stayed ("boundary", "impassable" or "slow") and, for slow ground, the
        terrain it tried to enter.
        """
        if action.direction is None:
            return "impassable", None

        dx, dy = action.direction
        new_x = agent.position.x + dx
        new_y = agent.position.y + dy

        # Bounds check
        if not world.in_bounds(new_x, new_y):
            return "boundary", None

        # Terrain movement cost (with path structure bonus)
        target_tile = world.get_tile(new_x, new_y)
        if target_tile is None:
            return "impassable", None

        terrain_name = target_tile.terrain.value
        base_cost = self.config.movement_cost.get(terrain_name, 1)
        path_mult = get_path_cost_multiplier(target_tile, self.config)
        cost = base_cost * path_mult

        move_bonus = get_efficiency_bonus(agent, "move", self.config)
        effective_speed = agent.capabilities.movement_speed * move_bonus
        chance = effective_speed / cost if cost > 0 else 1.0
        if chance >= 1.0 or self._rng.random() < chance:
            agent.position = Position(new_x, new_y)
            return None, None
        return "slow", terrain_name

    def _execute_gather(
        self,
        agent: AgentState,
        action: Action,
        world: World,
    ) -> bool:
        """Gather a resource from the current tile into inventory.

        Resources go to inventory, not directly to needs. Also checks
        storage structures if tile resources are depleted.
        Specialisation bonus: gathering specialists deplete more efficiently.

        Returns True when the resource came out of a storage on the tile.
        """
        if action.resource_type is None:
            return False

        # Check inventory capacity
        if len(agent.inventory) >= self.config.agent_carry_capacity:
            logger.debug(
                "Agent %d inventory full, cannot gather", agent.id,
            )
            return False

        # Specialisation bonus: gathering specialists extract more
        bonus = get_efficiency_bonus(agent, "gather", self.config)
        # Innovation structure bonus: boost_gathering structures on tile
        tile = world.get_tile(agent.position.x, agent.position.y)
        struct_bonus = get_gathering_bonus(tile) if tile else 1.0
        effective_rate = self.config.resource_depletion_rate * bonus * struct_bonus

        # Try natural tile resources first
        depleted = world.deplete_resource(
            agent.position,
            action.resource_type,
            effective_rate,
        )

        if depleted > 0:
            agent.inventory.append(action.resource_type)
            # Record gathering pressure for environmental co-evolution
            from src.engine.feedback import record_gathering_pressure
            tile = world.get_tile(agent.position.x, agent.position.y)
            if tile is not None:
                record_gathering_pressure(tile, action.resource_type, depleted)
            logger.debug(
                "Agent %d gathered %s -> inventory (%d/%d)",
                agent.id, action.resource_type,
                len(agent.inventory), self.config.agent_carry_capacity,
            )
            return False

        # Try storage structures on the tile
        from src.engine.structures import retrieve_from_storage
        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile is not None and retrieve_from_storage(tile, action.resource_type):
            agent.inventory.append(action.resource_type)
            logger.debug(
                "Agent %d took %s from storage -> inventory",
                agent.id, action.resource_type,
            )
            return True
        return False

    def _execute_communicate(
        self,
        agent: AgentState,
        action: Action,
        world_state: WorldState,
    ) -> str:
        """Send the agent's message to its target, or to everyone in earshot.

        Returns "" when at least one agent heard it, otherwise a sentence
        saying why nothing was sent.
        """
        message = action.message
        if message is None or not message.strip():
            return "You tried to speak but your message was empty."

        comm_bonus = get_efficiency_bonus(agent, "communicate", self.config)
        reach = self.config.agent_communication_range * comm_bonus

        target_id = action.target_agent_id
        if target_id is not None and target_id != -1:
            target = world_state.agents.get(target_id)
            if target is None:
                return f"Agent {target_id} does not exist. Nothing was sent."
            if target is agent:
                return (
                    "That is you. Name another agent, "
                    "or leave the target out to speak to everyone nearby."
                )
            distance = agent.position.distance_to(target.position)
            if distance > reach:
                return (
                    f"Agent {target_id} is out of earshot ({distance:.0f} tiles away; "
                    f"your voice carries {reach:g}). Nothing was sent. Move closer first."
                )
            self._deliver_message(agent, target, message, world_state)
            return ""

        nearby = self._get_agents_in_comm_range(agent, world_state)
        if not nearby:
            return (
                f"Nobody is within earshot (your voice carries {reach:g} tiles). "
                "Nothing was sent."
            )
        for other in nearby:
            self._deliver_message(agent, other, message, world_state)
        return ""

    def _execute_build(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
    ) -> bool:
        """Build a structure on the agent's current tile. Returns True if successful."""
        stype = action.structure_type
        if stype is None:
            return False

        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile is None:
            return False

        # Try base structure types first (shelter, storage, marker, path)
        structure = build_structure(
            agent, stype, tile, self.config, world_state.tick,
            message=action.marker_message,
        )
        # build_structure returns None if requirements not met
        if structure is not None:
            agent.structures_built_count += 1
            memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
            memory_store.add(MemoryEntry(tick=world_state.tick, summary=f"Built a {stype} at ({agent.position.x}, {agent.position.y})", importance=0.8))
            return True

        # Try innovated/composed structure types (from discovered recipes)
        from src.agents.innovation import build_innovation
        for recipe in world_state.discovered_recipes:
            if recipe.output_name.lower().replace(" ", "_") == stype.lower().replace(" ", "_"):
                inno_structure = build_innovation(agent, recipe, tile, world_state)
                if inno_structure is not None:
                    agent.structures_built_count += 1
                    memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
                    memory_store.add(MemoryEntry(
                        tick=world_state.tick,
                        summary=f"Built {recipe.output_name} at ({agent.position.x}, {agent.position.y}): {recipe.output_description}",
                        importance=0.9,
                    ))
                    return True
                break  # Found the recipe but lacked resources

        return False

    def _execute_consume(
        self,
        agent: AgentState,
        action: Action,
    ) -> bool:
        """Consume a resource from inventory to satisfy the corresponding need. Returns True if successful."""
        rtype = action.resource_type
        if rtype is None:
            return False

        if rtype in agent.inventory:
            agent.inventory.remove(rtype)
            agent.needs.satisfy(rtype, self.config.agent_gather_restore)
            logger.debug(
                "Agent %d consumed %s, %s need now %.2f",
                agent.id, rtype, rtype, agent.needs.levels.get(rtype, 0),
            )
            return True
        return False

    def _execute_store(
        self,
        agent: AgentState,
        action: Action,
        world: World,
    ) -> str | None:
        """Store a held resource in a storage structure on the current tile.

        Returns None when the resource was stored, otherwise a sentence saying
        why it was not.
        """
        rtype = action.resource_type
        if rtype is None:
            return "You tried to store something but did not say what."

        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile is None:
            return f"You tried to store {rtype} but there is no storage structure on this tile."

        storages = [
            s for s in tile.structures
            if s.structure_type == StructureType.STORAGE and s.health > 0
        ]
        if not storages:
            return f"You tried to store {rtype} but there is no storage structure on this tile."
        if rtype not in agent.inventory:
            inv_str = ", ".join(agent.inventory) if agent.inventory else "empty"
            return (
                f"You tried to store {rtype} but don't have any in your inventory. "
                f"Your inventory: {inv_str}."
            )
        if store_resource(agent, tile, rtype):
            return None

        held = sum(sum(s.stored_resources.values()) for s in storages)
        capacity = sum(s.capacity for s in storages)
        return (
            f"You tried to store {rtype} but the storage here is full "
            f"({held:.0f} of {capacity:.0f}). Build another storage or keep carrying it."
        )

    def _execute_read_marker(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
    ) -> None:
        """Read marker messages on the current tile."""
        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile is None:
            return

        markers = read_marker(tile)
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        for builder_id, message in markers:
            memory_store.add(MemoryEntry(
                tick=world_state.tick,
                summary=(
                    f"Read your own marker: {message}"
                    if builder_id == agent.id
                    else f"Read marker from Agent {builder_id}: {message}"
                ),
                importance=0.7,
            ))

    # ------------------------------------------------------------------
    # Resource transfer (GIVE)
    # ------------------------------------------------------------------

    def _execute_give(
        self,
        agent: AgentState,
        action: Action,
        world_state: WorldState,
    ) -> str:
        """Transfer a resource from agent's inventory to a nearby agent.

        Returns empty string on success, feedback string on failure.
        """
        resource = action.resource_type
        target_id = action.target_agent_id

        if resource is None or target_id is None:
            return "You tried to give something but the target or resource wasn't clear."

        if target_id not in world_state.agents:
            return f"Agent {target_id} doesn't exist."

        target = world_state.agents[target_id]
        if target is agent:
            return "That is you. You cannot give something to yourself."

        # Must be within communication range
        comm_range = self.config.agent_communication_range
        if agent.position.distance_to(target.position) > comm_range:
            return f"Agent {target_id} is too far away. Move closer first."

        if resource not in agent.inventory:
            inv_str = ", ".join(agent.inventory) if agent.inventory else "empty"
            return f"You don't have {resource} in your inventory. Carrying: {inv_str}."

        if len(target.inventory) >= self.config.agent_carry_capacity:
            return f"Agent {target_id}'s inventory is full — they can't carry more."

        # Transfer the resource
        agent.inventory.remove(resource)
        target.inventory.append(resource)

        # Memory for the receiver
        target_ms = MemoryStore(target.memories, target.capabilities.memory_capacity)
        target_ms.add(MemoryEntry(
            tick=world_state.tick,
            summary=f"Received {resource} from Agent {agent.id}",
            importance=0.7,
        ))

        # Relationship boost for both parties
        if target_id not in agent.relationships:
            agent.relationships[target_id] = RelationshipRecord()
        agent.relationships[target_id].interaction_count += 1
        agent.relationships[target_id].positive_count += 1
        agent.relationships[target_id].last_interaction_tick = world_state.tick

        if agent.id not in target.relationships:
            target.relationships[agent.id] = RelationshipRecord()
        target.relationships[agent.id].interaction_count += 1
        target.relationships[agent.id].positive_count += 1
        target.relationships[agent.id].last_interaction_tick = world_state.tick

        return ""  # success

    # ------------------------------------------------------------------
    # Collective rules execution
    # ------------------------------------------------------------------

    async def _execute_propose_rule(
        self,
        agent: AgentState,
        action: Action,
        world_state: WorldState,
    ) -> str:
        """Propose a new collective rule. Returns what to tell the agent."""
        if not self.config.enable_collective_rules:
            return "Collective rules are not part of this world."
        if not action.rule_text:
            return "You tried to propose a rule but gave no wording."

        from src.types import CollectiveRule
        rule = CollectiveRule(
            rule_id=world_state.next_rule_id,
            text=action.rule_text,
            proposed_by=agent.id,
            proposed_tick=world_state.tick,
            accepted_by=[agent.id],  # proposer implicitly accepts
        )
        world_state.collective_rules.append(rule)
        world_state.next_rule_id += 1

        await self.bus.emit(BusEvent(
            type=BusEventType.RULE_PROPOSED,
            tick=world_state.tick,
            agent_id=agent.id,
            data={"rule_id": rule.rule_id, "text": rule.text},
        ))
        # Record rule proposal as memory
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        memory_store.add(MemoryEntry(
            tick=world_state.tick,
            summary=f"Proposed collective rule: \"{rule.text}\"",
            importance=0.8,
        ))
        return (
            f'You proposed a rule: "{rule.text}". It is rule #{rule.rule_id}. '
            f"Others can ACCEPT_RULE #{rule.rule_id} or IGNORE_RULE #{rule.rule_id}."
        )

    async def _execute_accept_rule(
        self,
        agent: AgentState,
        action: Action,
        world_state: WorldState,
    ) -> str:
        """Accept a proposed collective rule. Returns what to tell the agent."""
        if not self.config.enable_collective_rules:
            return "Collective rules are not part of this world."
        if action.rule_id is None:
            return "You tried to vote on a rule but did not say which."

        rule = self._find_rule(action.rule_id, world_state)
        if rule is None:
            return f"There is no rule #{action.rule_id}. {self._describe_rules(world_state)}"
        if agent.id in rule.accepted_by:
            return f"You had already accepted rule #{rule.rule_id}."
        if agent.id in rule.ignored_by:
            return f"You had already ignored rule #{rule.rule_id}, so your vote stands."

        rule.accepted_by.append(agent.id)

        # Adoption counts everyone: an agent that has not voted counts the
        # same as one that voted no
        population = len(world_state.agents)
        await self.bus.emit(BusEvent(
            type=BusEventType.RULE_ACCEPTED,
            tick=world_state.tick,
            agent_id=agent.id,
            data={"rule_id": rule.rule_id, "adoption_rate": rule.adoption_rate(population)},
        ))
        # Record acceptance as memory
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        memory_store.add(MemoryEntry(
            tick=world_state.tick,
            summary=f"Accepted rule #{rule.rule_id}: \"{rule.text}\"",
            importance=0.6,
        ))

        accepted = len(rule.accepted_by)
        told = (
            f'You accepted rule #{rule.rule_id}: "{rule.text}". '
            f"{accepted} of {population} agents have accepted it."
        )

        needed = rule.votes_needed(population, self.config.rule_establishment_threshold)
        if not rule.established and needed == 0:
            # The rule just became established
            rule.established = True
            # Credit the proposer
            proposer = world_state.agents.get(rule.proposed_by)
            if proposer is not None:
                proposer.rules_established_count += 1
            await self.bus.emit(BusEvent(
                type=BusEventType.RULE_ESTABLISHED,
                tick=world_state.tick,
                agent_id=agent.id,
                data={
                    "rule_id": rule.rule_id,
                    "text": rule.text,
                    "adoption_rate": rule.adoption_rate(population),
                },
            ))
            told += " It is now an established norm."
        elif not rule.established:
            told += f" {needed} more must accept it to make it an established norm."
        return told

    async def _execute_ignore_rule(
        self,
        agent: AgentState,
        action: Action,
        world_state: WorldState,
    ) -> str:
        """Explicitly ignore a proposed collective rule. Returns what to tell the agent."""
        if not self.config.enable_collective_rules:
            return "Collective rules are not part of this world."
        if action.rule_id is None:
            return "You tried to vote on a rule but did not say which."

        rule = self._find_rule(action.rule_id, world_state)
        if rule is None:
            return f"There is no rule #{action.rule_id}. {self._describe_rules(world_state)}"
        if agent.id in rule.ignored_by:
            return f"You had already ignored rule #{rule.rule_id}."
        if agent.id in rule.accepted_by:
            return f"You had already accepted rule #{rule.rule_id}, so your vote stands."

        rule.ignored_by.append(agent.id)
        return f"You ignored rule #{rule.rule_id}."

    def _describe_rules(self, world_state: WorldState) -> str:
        """The proposed rules, for an agent that named one that does not exist."""
        if not world_state.collective_rules:
            return "No rules have been proposed yet."
        listed = ", ".join(
            f'#{rule.rule_id} "{rule.text}"' for rule in world_state.collective_rules
        )
        return f"Rules that exist: {listed}."

    def _find_rule(self, rule_id: int, world_state: WorldState) -> Any:
        """Find a collective rule by ID."""
        for rule in world_state.collective_rules:
            if rule.rule_id == rule_id:
                return rule
        return None

    # ------------------------------------------------------------------
    # Composition execution
    # ------------------------------------------------------------------

    async def _execute_compose(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
    ) -> str:
        """Try to compose structures on the current tile. Returns what to tell the agent."""
        if not self.config.enable_composition:
            return "Combining structures is not part of this world."
        if not action.compose_targets:
            return "You tried to compose but did not say which structures."

        tried = " + ".join(action.compose_targets)
        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile is None:
            return f"You tried to compose {tried} but there is nothing here to combine."

        # The same matching the engine uses, so the message and the outcome agree:
        # a target names a kind or a structure's own name, one structure per target
        from src.engine.composition import attempt_composition, find_inputs, structure_names
        found, missing = find_inputs(tile, action.compose_targets)
        if missing:
            problems = []
            for target in missing:
                if any(target in structure_names(s) for s in found):
                    problems.append(f"only one {target}")
                else:
                    problems.append(f"no {target}")
            return (
                f"You tried to compose {tried} but there is "
                f"{' and '.join(problems)} on this tile."
            )

        try:
            result = await attempt_composition(
                agent=agent,
                targets=action.compose_targets,
                world=world,
                world_state=world_state,
                config=self.config,
                llm_client=self.llm_client,
            )
        except JudgeUnavailable:
            logger.warning(
                "Agent %d: composition of %s could not be judged", agent.id, action.compose_targets,
            )
            return (
                f"You tried to compose {tried} but it could not be judged just now. "
                "Try again later."
            )

        if result is not None:
            recipe_name, description = result
            await self.bus.emit(BusEvent(
                type=BusEventType.COMPOSITION_DISCOVERED,
                tick=world_state.tick,
                agent_id=agent.id,
                data={
                    "inputs": action.compose_targets,
                    "output_name": recipe_name,
                    "description": description,
                },
            ))
            # Record composition as memory
            memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
            memory_store.add(MemoryEntry(
                tick=world_state.tick,
                summary=f"Combined {' + '.join(action.compose_targets)} to create {recipe_name}: {description}",
                importance=0.9,
            ))
            return f"You combined {tried} into {recipe_name}: {description.rstrip('.')}."

        await self.bus.emit(BusEvent(
            type=BusEventType.COMPOSITION_FAILED,
            tick=world_state.tick,
            agent_id=agent.id,
            data={"inputs": action.compose_targets},
        ))
        # Record failed attempt as memory
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        memory_store.add(MemoryEntry(
            tick=world_state.tick,
            summary=f"Tried to combine {' + '.join(action.compose_targets)} but it didn't work.",
            importance=0.5,
        ))
        return f"You tried to compose {tried} but the combination produced nothing new."

    # ------------------------------------------------------------------
    # Innovation execution
    # ------------------------------------------------------------------

    async def _execute_propose_innovation(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
    ) -> str:
        """Propose and evaluate an entirely new structure type. Returns what to tell the agent."""
        if not self.config.enable_innovation:
            return "Inventing new structures is not part of this world."
        if not action.innovation_description:
            return "You tried to propose an innovation but did not say what."

        described = f'"{action.innovation_description}"'
        from src.agents.innovation import evaluate_innovation, register_innovation
        try:
            result = await evaluate_innovation(
                agent=agent,
                description=action.innovation_description,
                world=world,
                world_state=world_state,
                config=self.config,
                llm_client=self.llm_client,
            )
        except JudgeUnavailable:
            logger.warning(
                "Agent %d: innovation %r could not be judged",
                agent.id, action.innovation_description,
            )
            return (
                f"You proposed an innovation, {described}, but it could not be judged just now. "
                "Try again later."
            )

        if result is not None:
            name, effect_desc, recipe, effect_type = result
            # Register as a discoverable recipe with mechanical effect
            register_innovation(agent, name, effect_desc, recipe, world_state, effect_type=effect_type)
            agent.innovations_proposed.append(name)

            await self.bus.emit(BusEvent(
                type=BusEventType.INNOVATION_SUCCEEDED,
                tick=world_state.tick,
                agent_id=agent.id,
                data={
                    "name": name,
                    "description": effect_desc,
                    "recipe": recipe,
                },
            ))

            # Record as memory
            memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
            memory_store.add(MemoryEntry(
                tick=world_state.tick,
                summary=f"Invented {name}: {effect_desc}. Requires: {', '.join(recipe)}.",
                importance=0.9,
            ))
            return (
                f"You invented {name}: {effect_desc.rstrip('.')}. "
                f"It takes {', '.join(recipe)} to build, and everyone can build it now."
            )

        await self.bus.emit(BusEvent(
            type=BusEventType.INNOVATION_FAILED,
            tick=world_state.tick,
            agent_id=agent.id,
            data={"description": action.innovation_description},
        ))
        # Record failed innovation as memory
        memory_store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
        memory_store.add(MemoryEntry(
            tick=world_state.tick,
            summary=f"Proposed innovation '{action.innovation_description}' but it wasn't feasible.",
            importance=0.6,
        ))
        return (
            f"You proposed an innovation, {described}, but it was judged not feasible. "
            f"An innovation must be new, buildable from {', '.join(self.config.resource_types)}, "
            "and worth what it costs."
        )

    def _get_agents_in_comm_range(
        self,
        agent: AgentState,
        world_state: WorldState,
    ) -> list[AgentState]:
        """Return agents within communication range."""
        result: list[AgentState] = []
        for other in world_state.agents.values():
            if other.id == agent.id:
                continue
            comm_bonus = get_efficiency_bonus(agent, "communicate", self.config)
            effective_range = self.config.agent_communication_range * comm_bonus
            if agent.position.distance_to(other.position) <= effective_range:
                result.append(other)
        return result

    def _deliver_message(
        self,
        sender: AgentState,
        receiver: AgentState,
        content: str,
        world_state: WorldState,
    ) -> None:
        """Deliver a message and record the interaction for wellbeing bonuses."""
        tick = world_state.tick
        msg = Message(
            sender_id=sender.id,
            receiver_id=receiver.id,
            content=content,
            tick=tick,
        )
        world_state.messages_this_tick.append(msg)

        # Track interactions for wellbeing bonuses
        if receiver.id not in sender.interactions_this_tick:
            sender.interactions_this_tick.append(receiver.id)
        if sender.id not in receiver.interactions_this_tick:
            receiver.interactions_this_tick.append(sender.id)

        truncated_msg = content[:300] if len(content) > 300 else content

        # This message was heard: the sender's own record of having shared
        sender.messages_heard += 1

        # Record memory of this communication for the sender
        sender_memory = MemoryStore(sender.memories, sender.capabilities.memory_capacity)
        sender_memory.record_interaction(receiver.id, truncated_msg, tick)

        # Update sender's relationship with receiver
        if receiver.id not in sender.relationships:
            sender.relationships[receiver.id] = RelationshipRecord()
        s_rel = sender.relationships[receiver.id]
        s_rel.interaction_count += 1
        s_rel.positive_count += 1  # communication is inherently positive
        s_rel.last_interaction_tick = tick
        if s_rel.positive_count >= self.config.agent_bond_threshold and not s_rel.is_bonded:
            s_rel.is_bonded = True

        # Record memory of this communication for the receiver
        receiver_memory = MemoryStore(receiver.memories, receiver.capabilities.memory_capacity)
        receiver_memory.record_interaction(sender.id, truncated_msg, tick, sender.name)

        # Update receiver's relationship with sender
        if sender.id not in receiver.relationships:
            receiver.relationships[sender.id] = RelationshipRecord()
        r_rel = receiver.relationships[sender.id]
        r_rel.interaction_count += 1
        r_rel.positive_count += 1
        r_rel.last_interaction_tick = tick
        if r_rel.positive_count >= self.config.agent_bond_threshold and not r_rel.is_bonded:
            r_rel.is_bonded = True

        # Emit MESSAGE_SENT to event bus (powers watcher communication stats)
        self.bus.emit_sync(BusEvent(
            type=BusEventType.MESSAGE_SENT,
            tick=tick,
            agent_id=sender.id,
            data={
                "sender_id": sender.id,
                "receiver_id": receiver.id,
                "content": content[:500],
            },
        ))

        # Teaching: master-level specialists transfer skill XP when communicating
        taught = apply_teaching(sender, receiver, self.config)
        if taught:
            teach_ms = MemoryStore(receiver.memories, receiver.capabilities.memory_capacity)
            teach_ms.add(MemoryEntry(
                tick=tick,
                summary=f"Learned {taught} from Agent {sender.id}",
                importance=0.8,
            ))

        # Fire RECEIVED_MESSAGE event on receiver — they'll receive it as
        # a trigger for their agentic turn (same tick if they haven't gone
        # yet, otherwise next tick).
        from src.types import Event, EventType
        recv_event = Event(
            type=EventType.RECEIVED_MESSAGE,
            tick=tick,
            agent_id=receiver.id,
            data=(
                {"sender_id": sender.id, "sender_name": sender.name, "content": content}
                if sender.name
                else {"sender_id": sender.id, "content": content}
            ),
        )
        world_state.events_this_tick.append(recv_event)

        logger.debug(
            "Agent %d -> Agent %d: '%s'",
            sender.id, receiver.id, content[:60],
        )

    # ------------------------------------------------------------------
    # Observation (re-perceive after action)
    # ------------------------------------------------------------------

    def _observe(
        self,
        agent: AgentState,
        action: Action,
        world: World,
        world_state: WorldState,
        action_feedback: str = "",
        note: str = "",
    ) -> str:
        """Re-perceive the world after an action and return a text description.

        The observation tells the agent what changed as a result of their action.
        ``note`` adds something else it should know about this step, such as a
        second call that was not carried out.
        """
        # Re-run perception
        vis_res = visible_resources(
            agent.position,
            agent.capabilities.perception_range,
            world.tiles,
        )
        vis_agents_list = visible_agents(agent, world_state.agents)

        # Build observation text based on what action was taken
        parts: list[str] = []

        if action.type == ActionType.MOVE:
            if action_feedback:
                parts.append(action_feedback)
            elif action.direction:
                dir_name = _direction_name(action.direction)
                parts.append(f"You moved {dir_name}. You are now at [{agent.position.x}, {agent.position.y}].")
            else:
                parts.append(f"You are at [{agent.position.x}, {agent.position.y}].")

        elif action.type == ActionType.GATHER:
            if action_feedback:
                parts.append(action_feedback)
            else:
                rtype = action.resource_type or "unknown"
                parts.append(f"You gathered {rtype} into your inventory. Carrying: {', '.join(agent.inventory)} ({len(agent.inventory)}/{self.config.agent_carry_capacity}).")

        elif action.type == ActionType.CONSUME:
            if action_feedback:
                parts.append(action_feedback)
            else:
                rtype = action.resource_type or "unknown"
                need_level = agent.needs.levels.get(rtype, 0)
                parts.append(f"You consumed {rtype}. Your {rtype} need is now {need_level:.2f}. Carrying: {', '.join(agent.inventory) or 'nothing'}.")

        elif action.type == ActionType.BUILD:
            if action_feedback:
                parts.append(action_feedback)
            else:
                stype = action.structure_type or "unknown"
                parts.append(f"You built a {stype} at [{agent.position.x}, {agent.position.y}]. Remaining inventory: {', '.join(agent.inventory) or 'empty'}.")

        elif action.type == ActionType.STORE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                rtype = action.resource_type or "unknown"
                carrying = ", ".join(agent.inventory) or "nothing"
                parts.append(f"You stored {rtype} in a storage structure. Carrying: {carrying}.")

        elif action.type == ActionType.READ_MARKER:
            tile = world.get_tile(agent.position.x, agent.position.y)
            if tile:
                markers = read_marker(tile)
                if markers:
                    for builder_id, message in markers[:3]:
                        if builder_id == agent.id:
                            parts.append(f'Your own marker: "{message}"')
                        else:
                            parts.append(f'Marker from Agent {builder_id}: "{message}"')
                else:
                    parts.append("No readable markers here.")
            else:
                parts.append("No markers here.")

        elif action.type == ActionType.COMMUNICATE:
            if action_feedback:
                parts.append(action_feedback)
            elif action.target_agent_id not in (None, -1):
                said = f'"{(action.message or "")[:80]}"'
                parts.append(f"You told Agent {action.target_agent_id}: {said}.")
            else:
                heard = [other.id for other in self._get_agents_in_comm_range(agent, world_state)]
                said = f'"{(action.message or "")[:80]}"'
                parts.append(f"You said: {said}. {_agents(heard)} heard you.")

        elif action.type == ActionType.COMPOSE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                targets = action.compose_targets or []
                parts.append(f"You attempted to compose {' + '.join(targets)}.")

        elif action.type == ActionType.PROPOSE_INNOVATION:
            if action_feedback:
                parts.append(action_feedback)
            else:
                desc = action.innovation_description or "unknown"
                parts.append(f"You proposed an innovation: {desc}.")

        elif action.type == ActionType.PROPOSE_RULE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                text = action.rule_text or "unknown"
                parts.append(f"You proposed a rule: \"{text}\".")

        elif action.type == ActionType.ACCEPT_RULE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                parts.append(f"You accepted rule #{action.rule_id}.")

        elif action.type == ActionType.IGNORE_RULE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                parts.append(f"You ignored rule #{action.rule_id}.")

        elif action.type == ActionType.GIVE:
            if action_feedback:
                parts.append(action_feedback)
            else:
                rtype = action.resource_type or "resource"
                target = action.target_agent_id
                inv_str = ", ".join(agent.inventory) if agent.inventory else "nothing"
                parts.append(f"You gave {rtype} to Agent {target}. Carrying: {inv_str}.")

        elif action.type == ActionType.REPAIR:
            if action_feedback:
                parts.append(action_feedback)
            else:
                parts.append(f"You repaired a structure. Remaining inventory: {', '.join(agent.inventory) or 'empty'}.")

        elif action.type == ActionType.WAIT:
            # A wait can carry why an action could not be carried out as written
            parts.append(action_feedback or "You waited.")

        if note:
            parts.append(note)

        # Describe what's visible now — distinguish on-tile from nearby
        res_here: list[str] = []
        res_nearby: list[str] = []
        for pos, res in vis_res:
            label = f"{res.resource_type} ({res.amount:.2f}) at [{pos.x}, {pos.y}]"
            if pos.x == agent.position.x and pos.y == agent.position.y:
                res_here.append(label)
            else:
                res_nearby.append(label)
        if res_here:
            parts.append(f"ON YOUR TILE (gatherable): {', '.join(res_here[:5])}.")
        if res_nearby:
            parts.append(f"NEARBY (move there first): {', '.join(res_nearby[:5])}.")
        if not res_here and not res_nearby:
            parts.append("No resources visible nearby.")

        # Describe visible structures
        tile = world.get_tile(agent.position.x, agent.position.y)
        if tile and tile.structures:
            struct_descs = describe_structures(tile, agent.id)
            if struct_descs:
                parts.append(f"Structures here: {'; '.join(struct_descs[:3])}.")

        if vis_agents_list:
            agent_strs = [
                f"Agent {a.id}{calls_itself(a)} at [{a.position.x}, {a.position.y}]"
                for a in vis_agents_list[:5]
            ]
            parts.append(f"Nearby agents: {', '.join(agent_strs)}.")

        # Note critical needs
        if agent.needs.any_critical():
            lowest_type, lowest_val = agent.needs.lowest()
            parts.append(f"Warning: your {lowest_type} need is critically low ({lowest_val:.2f}).")

        return " ".join(parts)

    # ------------------------------------------------------------------
    # Goal, plan and kept-word management
    # ------------------------------------------------------------------

    def _apply_goal(self, agent: AgentState, action: Action, tick: int) -> None:
        """Apply a SET_GOAL action to the agent's state.

        Replaces an existing goal about the same topic, or appends if new.
        Keeps goals list short (max 3 active goals).
        """
        new_goal = action.goal
        if not new_goal:
            return

        # Simple topic matching: if any existing goal shares 2+ words
        # with the new goal, replace it
        new_words = set(new_goal.lower().split())
        replaced = False
        for i, existing in enumerate(agent.goals):
            existing_words = set(existing.lower().split())
            overlap = new_words & existing_words
            if len(overlap) >= 2:
                agent.goals[i] = new_goal
                replaced = True
                break

        if not replaced:
            agent.goals.append(new_goal)

        # Keep at most 3 active goals
        if len(agent.goals) > 3:
            agent.goals = agent.goals[-3:]
        note_goal(agent, new_goal, tick)

    def _apply_plan(self, agent: AgentState, action: Action, tick: int) -> None:
        """Apply an UPDATE_PLAN action to the agent's state."""
        if action.plan_steps:
            agent.plan = list(action.plan_steps)
            note_plan(agent, tick)

    def _keep_told(self, agent: AgentState, told: list[str], tick: int) -> None:
        """Keep for the agent what a step told it, when no later step of the turn can show it.

        What an agent is told of a step is shown in the prompt of the step
        after it. A turn that ends at that step, by the agent's own DONE or by
        the step cap, would otherwise drop it.
        """
        if not told:
            return
        MemoryStore(agent.memories, agent.capabilities.memory_capacity).add(
            MemoryEntry(tick=tick, summary=" ".join(told), importance=0.6)
        )

    def _set_name(self, agent: AgentState, action: Action) -> str | None:
        """Give the agent the name it offered. None once it is named, else why not.

        The validator decides it here once more, as it does everywhere: an
        agent that already has a name keeps it, and a name another agent has
        is not given, whoever asks.
        """
        if action.self_name is None:
            return "A name needs a word or more."
        problem = name_problem(action.self_name, agent, self.world_state)
        if problem is not None:
            return problem
        agent.name = normalise_name(action.self_name)
        return None

    def _apply_reflect(self, agent: AgentState, action: Action, tick: int) -> bool:
        """Keep the words of a REFLECT action for the agent. False when there were none."""
        if not action.kept_words:
            return False
        return keep_words(agent, tick, action.kept_words, "kept")


# ======================================================================
# Utility
# ======================================================================

def _direction_name(direction: tuple[int, int]) -> str:
    """Convert a (dx, dy) tuple to a human-readable direction name."""
    dx, dy = direction
    for name, (ndx, ndy) in _DIRECTION_MAP.items():
        if ndx == dx and ndy == dy:
            return name
    return f"({dx}, {dy})"
