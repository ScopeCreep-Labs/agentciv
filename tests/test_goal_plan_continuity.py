"""Tests that an agent is told how long it has held its goal and its plan."""

import asyncio
import json
import re

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.continuity import PLAN_SHAPES_KEPT, describe_goals, describe_plan, plan_shape
from src.agents.llm import Decision, LLMClient, ToolCall
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import load_state, save_state
from src.types import Action, ActionType, EventBus, MemoryEntry


def _world():
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    return loop, world, world_state


def _agent(world_state):
    agent = world_state.agents[0]
    agent.goals = []
    agent.plan = []
    agent.goal_set_ticks = {}
    agent.plan_set_tick = None
    agent.plan_shapes = []
    agent.memories = []
    return agent


def _goal(loop, agent, tick, text):
    loop._apply_goal(agent, Action(type=ActionType.SET_GOAL, goal=text), tick)


def _plan(loop, agent, tick, steps):
    loop._apply_plan(agent, Action(type=ActionType.UPDATE_PLAN, plan_steps=list(steps)), tick)


def _prompt_lines(loop, agent, world, world_state, *prefixes):
    """The lines of the prompt that open with one of these."""
    context = loop._build_context(agent, [], world, world_state)
    prompt = loop._build_agentic_prompt(agent, context, 0, tools=True)
    return [
        line for line in prompt.splitlines() if line.startswith(prefixes or ("YOUR", "Ignoring"))
    ]


# --- What the prompt says ---------------------------------------------------------------


def test_a_goal_is_shown_with_the_tick_it_was_set_at_and_for_how_long_it_has_been_held():
    loop, world, world_state = _world()
    agent = _agent(world_state)
    _goal(loop, agent, 0, "Gather materials to build a shelter.")
    world_state.tick = 70

    assert describe_goals(agent, 70) == (
        "Gather materials to build a shelter. (set at tick 0; held for 70 ticks)"
    )
    assert _prompt_lines(loop, agent, world, world_state, "YOUR GOALS:") == [
        "YOUR GOALS: Gather materials to build a shelter. (set at tick 0; held for 70 ticks)"
    ]


def test_each_goal_carries_its_own_age():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    _goal(loop, agent, 0, "A")
    _goal(loop, agent, 41, "B")

    assert (
        describe_goals(agent, 44)
        == "A (set at tick 0; held for 44 ticks); B (set at tick 41; held for 3 ticks)"
    )


def test_a_goal_set_this_tick_is_said_to_be():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    _goal(loop, agent, 12, "A")

    assert describe_goals(agent, 12) == "A (set this tick)"


def test_a_goal_whose_tick_is_not_known_is_shown_plain():
    loop, world, world_state = _world()
    agent = _agent(world_state)
    agent.goals = ["A"]

    assert describe_goals(agent, 70) == "A"
    assert _prompt_lines(loop, agent, world, world_state, "YOUR GOALS:") == ["YOUR GOALS: A"]


def test_a_plan_is_shown_with_its_age_and_its_steps_as_written():
    loop, world, world_state = _world()
    agent = _agent(world_state)
    _plan(loop, agent, 37, ["Move to [2, 9]", "Gather water"])

    assert describe_plan(agent, 40) == [
        "Move to [2, 9] -> Gather water (set at tick 37; held for 3 ticks)"
    ]
    world_state.tick = 40
    assert _prompt_lines(loop, agent, world, world_state, "YOUR PLAN:") == [
        "YOUR PLAN: Move to [2, 9] -> Gather water (set at tick 37; held for 3 ticks)"
    ]
    assert describe_plan(agent, 37) == ["Move to [2, 9] -> Gather water (set this tick)"]


def test_a_plan_whose_tick_is_not_known_is_shown_plain():
    _loop, _grid, world_state = _world()
    agent = _agent(world_state)
    agent.plan = ["Gather water"]

    assert describe_plan(agent, 70) == ["Gather water"]


def test_a_shape_repeated_three_times_is_said_with_how_many_plans_it_is_over():
    loop, world, world_state = _world()
    agent = _agent(world_state)
    for tick, steps in (
        (10, ["Move to [1, 1]", "Gather water"]),
        (20, ["move to [2, 2]", "gather water"]),
    ):
        _plan(loop, agent, tick, steps)
    _plan(loop, agent, 30, ["Gather food", "Move to [3, 3]"])
    _plan(loop, agent, 60, ["MOVE TO [4, 4]", "gather water"])
    world_state.tick = 60

    assert describe_plan(agent, 60) == [
        "MOVE TO [4, 4] -> gather water (set this tick)",
        "Ignoring places and other numbers, these steps are those of 3 of your last 4 plans.",
    ]
    assert _prompt_lines(loop, agent, world, world_state)[-1] == (
        "Ignoring places and other numbers, these steps are those of 3 of your last 4 plans."
    )


def test_a_shape_repeated_twice_is_not_spoken_of():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    for tick, steps in ((10, ["Gather water"]), (20, ["Gather food"])):
        _plan(loop, agent, tick, steps)
    _plan(loop, agent, 60, ["gather water"])

    assert describe_plan(agent, 60) == ["gather water (set this tick)"]


def test_twenty_shapes_are_kept():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    for n in range(PLAN_SHAPES_KEPT + 1):
        _plan(loop, agent, n, [f"Move to [{n}, {n}]", "Gather water"])

    assert len(agent.plan_shapes) == PLAN_SHAPES_KEPT
    assert agent.plan_shapes[0] == plan_shape(["Move to [1, 1]", "Gather water"])
    assert describe_plan(agent, PLAN_SHAPES_KEPT)[-1] == (
        f"Ignoring places and other numbers, these steps are those of {PLAN_SHAPES_KEPT} "
        f"of your last {PLAN_SHAPES_KEPT} plans."
    )


# --- What counts as the same steps ------------------------------------------------------


def test_places_numbers_capitals_and_punctuation_do_not_make_steps_different():
    assert plan_shape(["Move to [2, 9]!", "give water to Agent 5", "Gather 3 food."]) == [
        "move to place",
        "give water to agent #",
        "gather # food",
    ]
    assert plan_shape(["move to (3, 11)", "MOVE TO [0, -2]"]) == ["move to place", "move to place"]
    assert plan_shape(["Go north-west", "go north west", "Go North/West"]) == ["go north west"] * 3
    assert plan_shape(["Gather café", "gather CAFÉ"]) == ["gather café", "gather café"]
    # A script whose letters carry vowel signs keeps them: to eat is not to row
    assert plan_shape(["खाना", "खेना"]) == ["खाना", "खेना"]


@pytest.mark.parametrize(
    "other",
    [["gather food"], ["build a shelter"], ["store water"]],
)
def test_a_step_that_differs_in_a_resource_a_structure_or_a_verb_is_a_different_step(other):
    assert plan_shape(["gather water"]) != plan_shape(other)


# --- The loop keeps the record ----------------------------------------------------------


class _Decides(LLMClient):
    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)
        self.prompts = []

    async def decide(self, prompt, tools=None):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else Decision("", [])


def test_the_loop_records_a_goal_and_a_plan_the_agent_sets():
    loop, world, world_state = _world()
    loop.llm_client = _Decides(
        [
            Decision(
                "",
                [
                    ToolCall(
                        name="set_goal",
                        arguments={"goal": "Speak with Agent 3"},
                        raw="{}",
                        error=None,
                    ),
                    ToolCall(
                        name="update_plan",
                        arguments={"steps": ["Gather water", "Move to [2, 2]"]},
                        raw="{}",
                        error=None,
                    ),
                ],
            )
        ]
    )
    agent = _agent(world_state)
    world_state.tick = 17

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.goal_set_ticks == {"Speak with Agent 3": 17}
    assert agent.plan_set_tick == 17
    assert agent.plan_shapes == [["gather water", "move to place"]]


def test_a_goal_that_replaces_another_takes_the_new_tick_and_a_dropped_goal_drops_its():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    _goal(loop, agent, 0, "Gather materials to build a shelter")
    _goal(loop, agent, 5, "Explore the north")
    _goal(loop, agent, 9, "Find Agent 2")

    assert agent.goal_set_ticks == {
        "Gather materials to build a shelter": 0,
        "Explore the north": 5,
        "Find Agent 2": 9,
    }

    # Replaced in place: two words in common
    _goal(loop, agent, 30, "Gather materials to build a path")
    assert agent.goals[0] == "Gather materials to build a path"
    assert agent.goal_set_ticks["Gather materials to build a path"] == 30
    assert "Gather materials to build a shelter" not in agent.goal_set_ticks

    # A fourth goal drops the oldest
    _goal(loop, agent, 40, "Store food")
    assert agent.goals == ["Explore the north", "Find Agent 2", "Store food"]
    assert set(agent.goal_set_ticks) == set(agent.goals)


def test_the_record_changes_no_goal_and_no_plan():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    assert agent.goals == [] and agent.plan == []

    _goal(loop, agent, 0, "A")
    _plan(loop, agent, 3, ["Gather water"])
    # As the two handlers always left them: the goal appended, the plan replaced
    assert agent.goals == ["A"] and agent.plan == ["Gather water"]

    describe_goals(agent, 70)
    describe_plan(agent, 70)

    assert agent.goals == ["A"] and agent.plan == ["Gather water"]


# --- Saved with the agent ---------------------------------------------------------------


def test_the_record_survives_a_save_and_a_load(tmp_path):
    _loop, _grid, world_state = _world()
    agent = _agent(world_state)
    agent.goal_set_ticks = {"A": 0}
    agent.plan_set_tick = 37
    agent.plan_shapes = [["gather water"], ["move to #,#", "gather water"]]

    save_state(world_state, tmp_path)

    loaded = load_state(tmp_path).agents[0]
    assert loaded.goal_set_ticks == {"A": 0}
    assert loaded.plan_set_tick == 37
    assert loaded.plan_shapes == [["gather water"], ["move to #,#", "gather water"]]


def test_a_save_made_before_ticks_were_recorded_reads_a_goal_s_tick_from_what_the_agent_remembers(
    tmp_path,
):
    _loop, _grid, world_state = _world()
    agent = _agent(world_state)
    agent.goals = ["Gather materials to build a shelter.", "Find Agent 2"]
    agent.plan = ["consume food", "gather water"]
    agent.memories = [
        MemoryEntry(
            tick=0, summary="Set new goal: Gather materials to build a shelter.", importance=0.7
        ),
        MemoryEntry(tick=12, summary="Discovered water at (3, 4)", importance=0.5),
        MemoryEntry(
            tick=30, summary="Set new goal: Gather materials to build a shelter.", importance=0.7
        ),
    ]
    # Another agent whose tick is known: an older memory of setting the goal
    # must not move it
    other = world_state.agents[1]
    other.goals = ["Speak with Agent 3"]
    other.goal_set_ticks = {"Speak with Agent 3": 45}  # set again after the memories
    other.memories = [
        MemoryEntry(tick=5, summary="Set new goal: Speak with Agent 3", importance=0.7),
        MemoryEntry(tick=30, summary="Set new goal: Speak with Agent 3", importance=0.7),
    ]
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    for name in ("goal_set_ticks", "plan_set_tick", "plan_shapes"):
        saved["agents"]["0"].pop(name)
    path.write_text(json.dumps(saved))

    loaded = load_state(tmp_path).agents[0]

    # The latest memory of setting it: set again at tick 30
    assert loaded.goal_set_ticks == {"Gather materials to build a shelter.": 30}
    assert load_state(tmp_path).agents[1].goal_set_ticks == {"Speak with Agent 3": 45}
    assert loaded.plan_set_tick is None and loaded.plan_shapes == []
    assert describe_goals(loaded, 70) == (
        "Gather materials to build a shelter. (set at tick 30; held for 40 ticks); Find Agent 2"
    )
    assert describe_plan(loaded, 70) == ["consume food -> gather water"]


# --- Nothing suggests changing anything --------------------------------------------------


def test_nothing_suggests_changing_a_goal_or_a_plan():
    loop, _grid, world_state = _world()
    agent = _agent(world_state)
    _goal(loop, agent, 0, "A")
    for tick in (10, 20, 30):
        _plan(loop, agent, tick, [f"Move to [{tick}, {tick}]", "Gather water"])

    said = " ".join([describe_goals(agent, 70)] + describe_plan(agent, 70))

    assert said
    assert not re.search(
        r"should|consider|instead|stuck|change|replace|too long|repetit", said, re.IGNORECASE
    )
