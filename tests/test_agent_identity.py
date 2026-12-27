"""Tests that an agent is told its own number, and its own work from others'."""

import asyncio

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.communication import _build_conversation_prompt
from src.agents.decision import build_prompt as build_decision_prompt
from src.agents.decision import build_world_view
from src.agents.llm import LLMClient, ToolCall
from src.agents.tool_calls import actions_from_calls
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.structures import describe_structures
from src.engine.tick import TickEngine
from src.types import Action, ActionType, EventBus, Position


def _world(agent_count=4):
    config = SimulationConfig(initial_agent_count=agent_count, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    return loop, world, world_state


def _step_prompt(loop, agent, world, world_state):
    context = loop._build_context(agent, [], world, world_state)
    return loop._build_agentic_prompt(agent, context, 0, tools=True)


def _lines_naming(prompt):
    """The lines of a prompt that say what the agent is, without their bullet."""
    lines = [line.strip() for line in prompt.splitlines()]
    return [
        line[2:].strip() if line.startswith("- ") else line
        for line in lines
        if line[2:].startswith("You are Agent")
    ]


def _act(loop, agent, action, world, world_state):
    told, _ = asyncio.run(loop._execute_action(agent, action, world, world_state))
    return loop._observe(agent, action, world, world_state, action_feedback=told)


# --- Its number ----------------------------------------------------------------------


@pytest.mark.parametrize("agent_id", [0, 4, 11])
def test_the_prompt_of_a_step_names_the_agent_to_itself(agent_id):
    loop, world, world_state = _world(agent_count=12)
    agent = world_state.agents[agent_id]

    prompt = _step_prompt(loop, agent, world, world_state)

    said = f"You are Agent {agent_id}. Others know you by this number, "
    said += "and it stands on everything you build."
    assert _lines_naming(prompt) == [said]
    # Said where its own state is described, after the sentence that denies it a name
    state, after = prompt.index("YOUR STATE:"), prompt.index("YOUR INNER LIFE:")
    assert state < prompt.index(f"You are Agent {agent_id}.") < after
    assert "You were not given a name" in prompt


def test_others_are_still_named_their_own_way():
    loop, world, world_state = _world()
    agent, other = world_state.agents[0], world_state.agents[1]
    agent.position = Position(4, 4)
    other.position = Position(4, 5)

    prompt = _step_prompt(loop, agent, world, world_state)

    assert _lines_naming(prompt) == [
        "You are Agent 0. Others know you by this number, and it stands on everything you build."
    ]
    assert f"Agent {other.id} at [4, 5]" in prompt


def test_the_conversation_prompt_names_the_agent_to_itself():
    _loop, _grid, world_state = _world()
    agent = world_state.agents[2]

    prompt = _build_conversation_prompt(agent, 1, "I found water", tick=0)

    assert prompt.startswith("You are Agent 2 in a world. Your current state:")
    assert "Agent 1 communicated to you" in prompt


def test_the_earlier_decision_prompt_names_the_agent_to_itself():
    _loop, _grid, world_state = _world()
    agent = world_state.agents[3]

    prompt = build_decision_prompt(agent, [], build_world_view(agent, [], [], []), "")

    assert _lines_naming(prompt) == [
        "You are Agent 3. Others know you by this number, and it stands on everything you build."
    ]


# --- Its own work --------------------------------------------------------------------


def _shared_tile(loop, world, world_state):
    """Agent 0 has built a shelter and a marker on the tile; agent 3 a storage."""
    mine, theirs = world_state.agents[0], world_state.agents[3]
    mine.position = theirs.position = Position(4, 4)
    mine.inventory = ["water", "material"]
    asyncio.run(
        loop._execute_action(
            mine, Action(type=ActionType.BUILD, structure_type="shelter"), world, world_state
        )
    )
    mine.inventory = ["material"]
    asyncio.run(
        loop._execute_action(
            mine,
            Action(
                type=ActionType.BUILD, structure_type="marker", marker_message="Water to the north"
            ),
            world,
            world_state,
        )
    )
    theirs.inventory = ["food", "material"]
    asyncio.run(
        loop._execute_action(
            theirs, Action(type=ActionType.BUILD, structure_type="storage"), world, world_state
        )
    )
    return mine, theirs


def test_a_structure_it_built_is_said_to_be_its_own():
    loop, world, world_state = _world()
    mine, _theirs = _shared_tile(loop, world, world_state)

    seen = " | ".join(loop._build_context(mine, [], world, world_state)["structures"])
    told = _act(loop, mine, Action(type=ActionType.WAIT), world, world_state)

    for text in (seen, told):
        assert "shelter (health 100%, built by you)" in text
        assert "storage (health 100%, built by Agent 3)" in text


def test_another_agent_is_told_which_are_its_own():
    loop, world, world_state = _world()
    _mine, theirs = _shared_tile(loop, world, world_state)

    told = _act(loop, theirs, Action(type=ActionType.WAIT), world, world_state)

    assert "storage (health 100%, built by you)" in told
    assert "shelter (health 100%, built by Agent 0)" in told


def test_reading_its_own_marker():
    loop, world, world_state = _world()
    mine, _theirs = _shared_tile(loop, world, world_state)
    read = Action(type=ActionType.READ_MARKER)

    told = _act(loop, mine, read, world, world_state)

    assert 'Your own marker: "Water to the north"' in told
    assert "Marker from Agent" not in told
    assert any(m.summary == "Read your own marker: Water to the north" for m in mine.memories)


def test_reading_another_agents_marker():
    loop, world, world_state = _world()
    _mine, theirs = _shared_tile(loop, world, world_state)
    read = Action(type=ActionType.READ_MARKER)

    told = _act(loop, theirs, read, world, world_state)

    assert 'Marker from Agent 0: "Water to the north"' in told
    assert "Your own marker" not in told
    assert any(m.summary == "Read marker from Agent 0: Water to the north" for m in theirs.memories)


def test_the_engines_own_way_of_reading_a_marker_says_whose_it_is():
    loop, world, world_state = _world()
    mine, theirs = _shared_tile(loop, world, world_state)
    engine = TickEngine(world, world_state, loop.config, event_bus=EventBus())
    read = Action(type=ActionType.READ_MARKER)

    # Through the engine's own dispatch, as a step carried out by the engine
    mine.current_action = read
    engine._process_action(mine, tick=0)
    theirs.current_action = read
    engine._process_action(theirs, tick=0)

    assert any(m.summary == "Read your own marker: Water to the north" for m in mine.memories)
    assert any(m.summary == "Read marker from Agent 0: Water to the north" for m in theirs.memories)


# --- Naming itself ------------------------------------------------------------------


def test_naming_itself_as_the_one_to_give_to_changes_nothing():
    loop, world, world_state = _world()
    mine = world_state.agents[0]
    mine.inventory = ["water"]
    give = Action(type=ActionType.GIVE, resource_type="water", target_agent_id=mine.id)

    told = _act(loop, mine, give, world, world_state)

    assert told.startswith("That is you. You cannot give something to yourself.")
    assert mine.inventory == ["water"]
    assert mine.id not in mine.relationships
    assert not any(m.summary.startswith("Gave water") for m in mine.memories)


def test_a_call_that_names_the_agent_itself_is_reported_and_not_carried_out():
    _loop, _grid, world_state = _world()
    mine = world_state.agents[0]
    mine.inventory = ["water"]

    def read(name, **arguments):
        call = ToolCall(name=name, arguments=arguments, raw="{}", error=None)
        (action,), _notes = actions_from_calls([call], mine, world_state)
        return action

    to_itself = read("give", resource="water", to_agent_id=mine.id)
    assert to_itself.type == ActionType.WAIT
    assert to_itself.problem == "That is you. You cannot give something to yourself."

    toward_itself = read("move", toward_agent_id=mine.id)
    assert toward_itself.problem == (
        "That is you: you are already on your own tile, so there is nowhere to move."
    )
    assert mine.inventory == ["water"]


def test_a_move_toward_another_agent_still_reads_as_before():
    _loop, _grid, world_state = _world()
    mine, other = world_state.agents[0], world_state.agents[2]
    mine.position = Position(4, 4)
    other.position = Position(4, 4)

    call = ToolCall(name="move", arguments={"toward_agent_id": other.id}, raw="{}", error=None)
    (action,), _notes = actions_from_calls([call], mine, world_state)

    assert (
        action.problem
        == f"You are already at Agent {other.id}'s tile, so there is nowhere to move."
    )


def test_without_a_viewer_every_builder_is_named():
    loop, world, world_state = _world()
    _mine, _theirs = _shared_tile(loop, world, world_state)
    tile = world.get_tile(4, 4)

    described = " | ".join(describe_structures(tile))

    assert "shelter (health 100%, built by Agent 0)" in described
    assert "built by you" not in described
