"""Tests that the notice of repetition remembers what it has said."""

import asyncio
import json
import random
import re

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.drives import REPETITION_TOLD_AT_LEVEL, format_inner_life, tell_of_repetition
from src.agents.llm import Decision, LLMClient, ToolCall
from src.agents.specialisation import apply_teaching
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import load_state, save_state
from src.types import EventBus

# The inner life speaks of repetition from this level; its tests give their
# agents it unless they are testing the level itself
LEVEL = REPETITION_TOLD_AT_LEVEL


def _world():
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    return config, world, world_state


def _agent(world_state, recent, **fields):
    """An agent at the level of the notice, with these last actions and no history."""
    agent = world_state.agents[0]
    agent.maslow_level = LEVEL
    agent.recent_actions = list(recent)
    agent.activity_counts = {}
    agent.actions_tried = []
    agent.actions_done = {}
    agent.repetition_first_tick = None
    agent.repetition_first_kinds = []
    agent.repetition_kinds = []
    agent.repetition_notices = 0
    agent.untried_at_notice = []
    for name, value in fields.items():
        if isinstance(value, dict):
            value = dict(value)
        elif isinstance(value, list):
            value = list(value)
        setattr(agent, name, value)
    return agent


def _turn(agent, config, world_state, tick):
    """One turn at a tick: what the agent is told, with the record kept."""
    world_state.tick = tick
    return tell_of_repetition(agent, config, world_state).lines


# The agent of the table: it has gathered and built, and nothing else
GATHER_BUILD = ["gather"] * 6 + ["build"] * 4
PRACTISED = {"gathering": 6, "building": 4}
UNTRIED = (
    "You have never tried: communicate, compose, move, propose_innovation, propose_rule, store."
)


def test_the_first_notice_of_a_stretch_reads_as_it_always_did():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)

    assert _turn(agent, config, world_state, 14) == [
        f"Your recent actions have been repetitive: build, gather. {UNTRIED}"
    ]
    assert (agent.repetition_first_tick, agent.repetition_kinds, agent.repetition_notices) == (
        14,
        ["build", "gather"],
        1,
    )
    assert agent.repetition_first_kinds == ["build", "gather"]
    assert agent.untried_at_notice == [
        "communicate",
        "compose",
        "move",
        "propose_innovation",
        "propose_rule",
        "store",
    ]


def test_a_later_notice_says_since_when_and_how_many_times_before():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)

    _turn(agent, config, world_state, 14)
    assert _turn(agent, config, world_state, 15) == [
        (
            "Your recent actions have been repetitive: build, gather, since tick 14. "
            f"You have been told this once before. {UNTRIED}"
        )
    ]

    for tick in range(16, 19):
        _turn(agent, config, world_state, tick)
    assert _turn(agent, config, world_state, 19) == [
        (
            "Your recent actions have been repetitive: build, gather, since tick 14. "
            f"You have been told this 5 times before. {UNTRIED}"
        )
    ]
    assert agent.repetition_notices == 6


def test_a_change_in_the_kinds_repeated_does_not_end_the_stretch():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    _turn(agent, config, world_state, 14)
    agent.recent_actions = ["gather"] * 8 + ["consume", "wait"]

    lines = _turn(agent, config, world_state, 15)

    assert lines == [
        (
            "Your recent actions have been repetitive: consume, gather, wait, since tick 14. "
            f"You have been told this once before. {UNTRIED}"
        )
    ]
    assert agent.repetition_kinds == ["consume", "gather", "wait"]
    assert agent.repetition_first_kinds == ["build", "gather"]


def test_an_action_tried_since_the_notice_is_acknowledged_once_and_ends_the_stretch():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    for tick in range(14, 20):
        _turn(agent, config, world_state, tick)
    agent.recent_actions = ["gather"] * 9 + ["communicate"]
    agent.actions_tried = ["gather", "build", "communicate"]

    # Still repetitive by the rule, and not called so on the turn of the change
    assert _turn(agent, config, world_state, 20) == [
        "Since you were told, you have tried: communicate."
    ]
    assert (agent.repetition_first_tick, agent.repetition_notices, agent.untried_at_notice) == (
        None,
        0,
        [],
    )

    agent.activity_counts["communication"] = 1
    assert _turn(agent, config, world_state, 21) == [
        (
            "Your recent actions have been repetitive: communicate, gather. "
            "You have never tried: compose, move, propose_innovation, propose_rule, store."
        )
    ]
    assert (agent.repetition_first_tick, agent.repetition_notices) == (21, 1)


def test_the_end_of_a_stretch_the_agent_was_told_of_is_said_once():
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 9 + ["communicate"], activity_counts=PRACTISED)
    _turn(agent, config, world_state, 21)
    # Varied by actions that were never named as untried
    agent.recent_actions = ["gather"] * 3 + ["build"] * 3 + ["consume"] * 2 + ["wait"] * 2

    assert _turn(agent, config, world_state, 22) == [
        (
            "Your recent actions are no longer repetitive: "
            "communicate, gather had repeated since tick 21."
        )
    ]
    assert _turn(agent, config, world_state, 23) == []
    assert agent.repetition_first_tick is None


def test_the_end_of_a_stretch_whose_kinds_changed_is_said_of_late():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    _turn(agent, config, world_state, 13)
    # The kinds change by actions never named as untried, so no acknowledgement
    agent.recent_actions = ["gather"] * 8 + ["consume"] * 2
    _turn(agent, config, world_state, 20)
    agent.recent_actions = ["gather"] * 3 + ["build"] * 3 + ["consume"] * 2 + ["wait"] * 2

    assert _turn(agent, config, world_state, 21) == [
        (
            "Your recent actions are no longer repetitive: they had repeated since tick 13, "
            "of late in consume, gather."
        )
    ]


def test_a_stretch_the_agent_was_never_told_of_is_not_announced_when_it_ends():
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    # Rendering alone keeps no record, so the agent has not been told
    format_inner_life(agent, config, world_state)
    agent.recent_actions = ["gather", "build", "move", "store", "communicate"] * 2

    assert _turn(agent, config, world_state, 30) == []


def test_nothing_is_told_or_remembered_below_the_level_at_which_the_inner_life_speaks():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED, maslow_level=LEVEL - 1)

    for tick in (13, 14):
        assert _turn(agent, config, world_state, tick) == []
        assert format_inner_life(agent, config, world_state).count("repetitive") == 0
    assert (agent.repetition_first_tick, agent.repetition_notices) == (None, 0)

    # Reaching the level: a first notice, with no history claimed
    agent.maslow_level = LEVEL
    assert _turn(agent, config, world_state, 15) == [
        f"Your recent actions have been repetitive: build, gather. {UNTRIED}"
    ]
    assert (agent.repetition_first_tick, agent.repetition_notices) == (15, 1)


def test_an_acknowledgement_rests_on_an_attempt_and_not_on_a_lesson():
    # Agent 9 of the run is a master of communication. Its teaching raises
    # the hearer's count of communication by three; that is not the hearer
    # having tried to speak
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    master = world_state.agents[1]
    master.specialisations = ["communication"]
    master.activity_counts = {"communication": 60}
    told = _turn(agent, config, world_state, 30)
    assert "communicate" in told[0]

    assert apply_teaching(master, agent, config) == "communication"
    assert agent.activity_counts["communication"] == 3

    # The count keeps communicate off the list; it does not make an attempt
    assert _turn(agent, config, world_state, 31) == [
        (
            "Your recent actions have been repetitive: gather, since tick 30. "
            "You have been told this once before. You have never tried: build, compose, move, "
            "propose_innovation, propose_rule, store."
        )
    ]


# --- Nothing else is said, and nothing is written by the text ---------------------


_FORMS = [
    (
        r"Your recent actions have been repetitive: [a-z_]+(, [a-z_]+)*"
        r"(, since tick \d+\. You have been told this (once|\d+ times) before)?"
        r"\.( You have never tried: [a-z_]+(, [a-z_]+)*\.)?"
    ),
    r"Since you were told, you have tried: [a-z_]+(, [a-z_]+)*\.",
    (
        r"Your recent actions are no longer repetitive: ([a-z_]+(, [a-z_]+)* had repeated "
        r"since tick \d+\.|they had repeated since tick \d+, of late in [a-z_]+(, [a-z_]+)*\.)"
    ),
]
_FORMS = [re.compile(form + "$") for form in _FORMS]


def _walk(agent, config, world_state, ticks, seed):
    """Have the agent act at random and take a turn at every tick of a stretch."""
    kinds = ["gather", "build", "consume", "wait", "move", "communicate", "store"]
    chance = random.Random(seed)
    counted = {
        "gather": "gathering",
        "build": "building",
        "move": "movement",
        "communicate": "communication",
        "store": "storage",
    }
    said = []
    for tick in range(ticks):
        for _ in range(chance.randint(0, 3)):
            kind = chance.choice(kinds)
            agent.recent_actions.append(kind)
            agent.recent_actions = agent.recent_actions[-20:]
            agent.actions_tried.append(kind)
        agent.activity_counts = {counted[k]: 1 for k in set(agent.actions_tried) if k in counted}
        said += _turn(agent, config, world_state, tick)
    return said


def test_nothing_is_said_of_repetition_but_the_four_sentences():
    config, _grid, world_state = _world()
    agent = _agent(world_state, [])

    said = _walk(agent, config, world_state, 300, seed=7)

    assert said
    for line in said:
        assert any(form.match(line) for form in _FORMS), line


def test_a_long_walk_meets_each_of_the_four_sentences():
    config, _grid, world_state = _world()
    agent = _agent(world_state, [])

    said = _walk(agent, config, world_state, 400, seed=11)

    first = [line for line in said if line.startswith("Your recent actions have been repetitive")]
    later = [line for line in said if "You have been told this" in line]
    acknowledged = [line for line in said if line.startswith("Since you were told")]
    ended = [line for line in said if line.startswith("Your recent actions are no longer")]
    assert first and later and acknowledged and ended, (
        len(first),
        len(later),
        len(acknowledged),
        len(ended),
    )


def test_no_sentence_calls_repetition_good_or_bad():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    said = []
    for tick in range(14, 40):
        said += _turn(agent, config, world_state, tick)

    assert said
    for line in said:
        assert not re.search(
            r"should|consider|instead|stuck|bad|good|better|change|try something",
            line,
            re.IGNORECASE,
        )


def test_the_text_alone_writes_nothing():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    world_state.tick = 14

    first = format_inner_life(agent, config, world_state)
    again = format_inner_life(agent, config, world_state)

    assert first == again
    assert "Your recent actions have been repetitive: build, gather." in first
    assert (agent.repetition_first_tick, agent.repetition_notices) == (None, 0)


def test_without_a_world_to_date_it_nothing_is_written():
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)

    # Without a world there are no rules to ask whether the agent proposed one
    assert tell_of_repetition(agent, config, None).lines == [
        (
            "Your recent actions have been repetitive: build, gather. "
            "You have never tried: communicate, compose, move, propose_innovation, store."
        )
    ]
    assert (agent.repetition_first_tick, agent.repetition_notices) == (None, 0)


# --- A turn tells once, and what it says stays true through the turn ----------------


class _Decides(LLMClient):
    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)
        self.prompts = []

    async def decide(self, prompt, tools=None):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else Decision("", [])


def _call(name, **arguments):
    return Decision("", [ToolCall(name=name, arguments=arguments, raw="{}", error=None)])


def _repetition_lines(prompt):
    return [
        line.strip()
        for line in prompt.splitlines()
        if line.startswith(("Your recent actions", "Since you were told"))
    ]


def test_every_step_of_a_turn_shows_the_same_lines_and_the_turn_counts_once():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    # Four steps of the one kind: nothing in the turn changes what is true
    loop.llm_client = _Decides([_call("gather", resource="water")] * 4)
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    world_state.tick = 31

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    told = [_repetition_lines(prompt) for prompt in loop.llm_client.prompts]
    assert len(told) == 4
    assert told[0] and all(lines == told[0] for lines in told), told
    assert agent.repetition_notices == 1
    assert agent.repetition_first_tick == 31


def test_what_the_agent_does_later_in_a_turn_cannot_make_the_lines_false():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides(
        [_call("gather", resource="water"), _call("store", resource="water")]
    )
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    agent.inventory = ["water"]
    world_state.tick = 31

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    first, second, *rest = [_repetition_lines(prompt) for prompt in loop.llm_client.prompts]
    # Steps 0 and 1: store is named as never tried, and has not been taken yet
    assert first == [
        (
            "Your recent actions have been repetitive: gather. "
            "You have never tried: build, communicate, compose, move, propose_innovation, "
            "propose_rule, store."
        )
    ]
    assert second == first
    # Step 1 took store. From step 2 the last ten hold two kinds, and the
    # notice, with its list of what was never tried, would be false: it is
    # withheld; what was new is acknowledged next turn
    assert rest and all(lines == [] for lines in rest)
    assert agent.repetition_notices == 1

    world_state.tick = 32
    assert _turn(agent, config, world_state, 32) == ["Since you were told, you have tried: store."]


def test_a_notice_is_withheld_once_the_last_ten_no_longer_hold_its_kinds():
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    world_state.tick = 31
    telling = tell_of_repetition(agent, config, world_state)
    assert telling.lines

    # The agent moves and builds within the turn
    agent.recent_actions += ["move", "build", "move", "build", "move", "build"]

    assert telling.as_shown_at(agent) == []


def test_an_ending_is_withheld_once_the_agents_own_action_makes_it_untrue():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides([_call("gather", resource="water")])
    # An agent that has tried everything, so that nothing is named as never
    # tried and a varied stretch ends rather than being acknowledged
    tried = ["gather", "build", "move", "wait", "communicate", "store", "compose"]
    agent = _agent(
        world_state, ["gather"] * 10, actions_tried=tried + ["propose_innovation", "propose_rule"]
    )
    _turn(agent, config, world_state, 30)
    # Four kinds, the oldest one of a kind: one more gather leaves three
    agent.recent_actions = ["build"] + ["gather"] * 7 + ["move", "wait"]
    world_state.tick = 31

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    first, *rest = [_repetition_lines(prompt) for prompt in loop.llm_client.prompts]
    assert first == [
        "Your recent actions are no longer repetitive: gather had repeated since tick 30."
    ]
    # Step 0 gathered, and the last ten hold three kinds again: the ending
    # would be false from step 1. The next turn says what is true then
    assert rest and all(lines == [] for lines in rest)
    assert _turn(agent, config, world_state, 32) == [
        "Your recent actions have been repetitive: gather, move, wait."
    ]


def test_an_acknowledgement_stays_through_the_turn_whatever_the_agent_does():
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    told = _turn(agent, config, world_state, 30)
    assert "communicate" in told[0]
    agent.recent_actions = ["gather"] * 9 + ["communicate"]
    agent.actions_tried = ["gather", "communicate"]
    telling = tell_of_repetition(agent, config, world_state)
    assert telling.lines == ["Since you were told, you have tried: communicate."]

    # The agent then gathers, moves and builds within the turn
    agent.recent_actions += ["move", "build", "move", "build", "move"]

    assert telling.as_shown_at(agent) == ["Since you were told, you have tried: communicate."]


def test_a_name_taken_off_the_list_by_a_lesson_is_still_acknowledged_when_really_tried():
    config, _grid, world_state = _world()
    agent = _agent(world_state, ["gather"] * 10, activity_counts={"gathering": 10})
    master = world_state.agents[1]
    master.specialisations = ["communication"]
    master.activity_counts = {"communication": 60}
    assert "communicate" in _turn(agent, config, world_state, 30)[0]

    apply_teaching(master, agent, config)
    assert "communicate" not in _turn(agent, config, world_state, 31)[0]

    agent.recent_actions = ["gather"] * 9 + ["communicate"]
    agent.actions_tried = ["gather", "communicate"]

    assert _turn(agent, config, world_state, 32) == [
        "Since you were told, you have tried: communicate."
    ]


# --- Saved with the agent ---------------------------------------------------------------


FIELDS = (
    "repetition_first_tick",
    "repetition_first_kinds",
    "repetition_kinds",
    "repetition_notices",
    "untried_at_notice",
)


def test_the_record_survives_a_save_and_a_load(tmp_path):
    _config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    agent.repetition_first_tick = 14
    agent.repetition_first_kinds = ["build", "gather"]
    agent.repetition_kinds = ["build", "gather", "store"]
    agent.repetition_notices = 6
    agent.untried_at_notice = ["communicate", "compose"]

    save_state(world_state, tmp_path)

    loaded = load_state(tmp_path).agents[0]
    assert (
        loaded.repetition_first_tick,
        loaded.repetition_first_kinds,
        loaded.repetition_kinds,
        loaded.repetition_notices,
    ) == (14, ["build", "gather"], ["build", "gather", "store"], 6)
    assert loaded.untried_at_notice == ["communicate", "compose"]


def test_a_save_made_before_stretches_were_recorded_loads_with_none_and_claims_no_history(tmp_path):
    config, _grid, world_state = _world()
    agent = _agent(world_state, GATHER_BUILD, activity_counts=PRACTISED)
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    for name in FIELDS:
        saved["agents"]["0"].pop(name)
    path.write_text(json.dumps(saved))

    world_state = load_state(tmp_path)
    agent = world_state.agents[0]
    assert agent.repetition_first_tick is None
    assert agent.repetition_first_kinds == [] and agent.repetition_kinds == []
    assert agent.repetition_notices == 0 and agent.untried_at_notice == []

    # Agent 7 of the run at tick 60, resumed: a first notice, as if never told
    assert _turn(agent, config, world_state, 60) == [
        f"Your recent actions have been repetitive: build, gather. {UNTRIED}"
    ]


@pytest.mark.parametrize(
    "count, said",
    [(1, "once before"), (2, "2 times before"), (6, "6 times before")],
)
def test_how_many_times_before_is_worded(count, said):
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        GATHER_BUILD,
        activity_counts=PRACTISED,
        repetition_first_tick=14,
        repetition_first_kinds=["build", "gather"],
        repetition_kinds=["build", "gather"],
        repetition_notices=count,
    )

    assert _turn(agent, config, world_state, 60) == [
        (
            f"Your recent actions have been repetitive: build, gather, since tick 14. "
            f"You have been told this {said}. {UNTRIED}"
        )
    ]
    assert agent.repetition_notices == count + 1
