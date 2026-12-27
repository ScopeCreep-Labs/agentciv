"""Tests for parsing an agent's free-text reply into actions."""
from src.agents.agentic_loop import AgenticLoop
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import ActionType, EventBus


def _loop_with_world():
    config = SimulationConfig(initial_agent_count=2, grid_width=8, grid_height=8)
    _world, world_state = generate_world(config)
    loop = AgenticLoop(config, None, EventBus())
    loop.world_state = world_state
    return loop, world_state.agents[0], world_state


def test_closing_command_wins_over_actions_named_in_thoughts():
    loop, agent, world_state = _loop_with_world()
    reply = (
        "I need to build a shelter one day, but first I must collect material.\n"
        "SET_GOAL: Gather resources to build a shelter.\n"
        "gather material"
    )
    actions = loop._parse_agentic_response(reply, agent, world_state)
    assert [a.type for a in actions] == [ActionType.SET_GOAL, ActionType.GATHER]


def test_command_line_labels_are_tolerated():
    loop, agent, world_state = _loop_with_world()
    reply = "I will build a shelter soon.\n**ACTION:** move north"
    actions = loop._parse_agentic_response(reply, agent, world_state)
    assert [a.type for a in actions] == [ActionType.MOVE]


def test_prose_closing_line_falls_back_to_whole_text():
    loop, agent, world_state = _loop_with_world()
    reply = "I will gather water now.\nThat is my plan."
    actions = loop._parse_agentic_response(reply, agent, world_state)
    assert [a.type for a in actions] == [ActionType.GATHER]


def test_single_line_reply_and_done_are_unchanged():
    loop, agent, world_state = _loop_with_world()
    actions = loop._parse_agentic_response("gather food", agent, world_state)
    assert [a.type for a in actions] == [ActionType.GATHER]

    actions = loop._parse_agentic_response("I have what I need. gather water\nDone.", agent, world_state)
    assert [a.type for a in actions] == [ActionType.DONE]


def test_an_action_keeps_the_words_of_its_reply_as_its_reason_not_its_command():
    loop, agent, world_state = _loop_with_world()
    reply = "I am thirsty.\ngather water"
    (action,) = loop._parse_agentic_response(reply, agent, world_state)
    assert (action.type, action.reasoning) == (ActionType.GATHER, "I am thirsty.")
