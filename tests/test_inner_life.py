"""Tests that the inner life tells an agent the truth about itself."""

import asyncio
import json

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.drives import format_inner_life
from src.agents.llm import Decision, LLMClient, ToolCall
from src.agents.specialisation import actions_practised, apply_teaching, note_action
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import load_state, load_tick_snapshot, save_state, save_tick_snapshot
from src.engine.tick import TickEngine
from src.types import (
    Action,
    ActionType,
    CollectiveRule,
    EventBus,
    MemoryEntry,
    Position,
    RelationshipRecord,
)

DONE = "You have done 'gathering' 132 times — you understand it better than most"
UNHEARD = f"{DONE}. But you have never shared this knowledge with anyone."
SPOKEN = f"{DONE}. You have spoken with others, but you have not taught this to anyone."
TRIED = f"{DONE}. You have tried to speak with others, but you have not taught this to anyone."
UNSAID = f"{DONE}, and you have not taught this to anyone."
TAUGHT = f"{DONE}, and you have taught it to others."


def _world():
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    return config, world, world_state


def _inner(agent, config, world_state):
    """The lines of an agent's inner life at the level where both notices appear."""
    agent.maslow_level = 7
    lines = format_inner_life(agent, config, world_state).splitlines()
    return [line.strip() for line in lines if line.strip()]


def _agent(world_state, **fields):
    agent = world_state.agents[0]
    for name, value in fields.items():
        setattr(agent, name, value)
    return agent


def _repetition(lines):
    return [line for line in lines if line.startswith("Your recent actions have been repetitive")]


def _sharing(lines):
    return [line for line in lines if "you understand it better than most" in line]


def _done(lines):
    """The line that says how many times the agent has done its main activity."""
    return [line for line in lines if line.startswith(("You have done '", "Your practice at '"))]


def _done(lines):
    """The line that says how many times the agent has done its main activity."""
    return [line for line in lines if line.startswith(("You have done '", "Your practice at '"))]


# --- What the agent has never tried ------------------------------------------------


def test_what_an_agent_is_told_it_never_tried_is_what_it_never_did():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 132, "building": 58, "movement": 35},
        recent_actions=["gather", "build"] * 5,
    )

    lines = _inner(agent, config, world_state)

    assert _repetition(lines) == [
        (
            "Your recent actions have been repetitive: build, gather. "
            "You have never tried: communicate, compose, propose_innovation, propose_rule, store."
        )
    ]


def test_an_invention_and_a_rule_the_agent_proposed_count_as_tried():
    config, _grid, world_state = _world()
    world_state.collective_rules.append(
        CollectiveRule(rule_id=0, text="Share water", proposed_by=0, proposed_tick=1)
    )
    agent = _agent(
        world_state,
        activity_counts={
            "gathering": 40,
            "communication": 9,
            "composition": 2,
            "storage": 2,
            "movement": 3,
        },
        innovations_proposed=["Rain Cistern"],
        recent_actions=["communicate", "communicate", "communicate", "gather", "gather"] * 2,
    )

    lines = _inner(agent, config, world_state)

    assert _repetition(lines) == [
        (
            "Your recent actions have been repetitive: communicate, gather. "
            "You have never tried: build."
        )
    ]


def test_an_invention_that_was_refused_still_counts_as_tried():
    # The engine keeps only accepted inventions on the agent, so the attempt
    # is what says an agent has tried
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 30},
        actions_tried=["gather", "propose_innovation"],
        recent_actions=["gather", "propose_innovation"] * 5,
    )

    lines = _inner(agent, config, world_state)

    assert _repetition(lines) == [
        (
            "Your recent actions have been repetitive: gather, propose_innovation. "
            "You have never tried: build, communicate, compose, move, propose_rule, store."
        )
    ]


@pytest.mark.parametrize("without_a_world", [True, False])
def test_a_rule_is_not_named_where_its_attempt_cannot_be_known(without_a_world):
    # An old save, with no record of attempts: where rules are switched off,
    # or there is no world to ask, a rule proposed left no trace
    config, _grid, world_state = _world()
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    config.enable_collective_rules = False
    agent = _agent(
        world_state,
        activity_counts={"gathering": 40},
        recent_actions=["gather"] * 10,
    )

    lines = _inner(agent, config, None if without_a_world else world_state)

    assert "propose_rule" not in _repetition(lines)[0]
    assert "propose_innovation" in _repetition(lines)[0]


def test_a_rule_is_named_again_where_its_attempt_cannot_be_known_but_attempts_are_recorded():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 40},
        actions_tried=["gather"],
        recent_actions=["gather"] * 10,
    )

    lines = _inner(agent, config, None)

    expected = (
        "You have never tried: build, communicate, compose, move, "
        "propose_innovation, propose_rule, store."
    )
    assert expected in _repetition(lines)[0]


def test_with_nothing_recorded_the_true_half_of_the_notice_is_still_given():
    config, _grid, world_state = _world()
    agent = _agent(world_state, recent_actions=["gather", "build"] * 5)

    lines = _inner(agent, config, world_state)

    assert _repetition(lines) == ["Your recent actions have been repetitive: build, gather."]


def test_a_repair_is_not_named_either_way_when_only_builds_are_counted():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 132, "building": 58},
        recent_actions=["gather", "build"] * 5,
    )

    lines = _inner(agent, config, world_state)

    assert "repair" not in _repetition(lines)[0]


# --- How many times the agent has done it --------------------------------------------

NEVER = "But you have never shared this knowledge with anyone."


def test_the_number_of_times_done_counts_its_own_attempts_and_lessons_apart():
    # Agent 8 of the run at tick 70: a score of 97, of which 73 gatherings of
    # its own and 8 lessons, worth three each
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 97},
        actions_done={"gather": 73},
        lessons_received={"gathering": 8},
        specialisations=["gathering"],
    )

    lines = _inner(agent, config, world_state)

    assert _done(lines) == [
        "You have done 'gathering' 73 times and been taught it 8 times — "
        "you understand it better than most. " + NEVER
    ]


def test_an_agent_whose_attempts_were_never_counted_is_told_its_score_as_a_score():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 97},
        actions_done=None,
        specialisations=["gathering"],
    )

    lines = _inner(agent, config, world_state)

    assert _done(lines) == [
        "Your practice at 'gathering' counts 97 — you understand it better than most. " + NEVER
    ]


def test_an_agent_that_was_taught_before_it_did_anything_is_told_so():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 12},
        actions_done={},
        lessons_received={"gathering": 4},
        specialisations=["gathering"],
    )

    lines = _inner(agent, config, world_state)

    assert _done(lines) == [
        "You have done 'gathering' 0 times and been taught it 4 times — "
        "you understand it better than most. " + NEVER
    ]


@pytest.mark.parametrize("with_a_world", [True, False])
def test_better_than_most_is_said_only_where_the_agent_is_above_the_others(with_a_world):
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 25},
        actions_done={"gather": 25},
        specialisations=["gathering"],
    )
    for other in (1, 2, 3):
        world_state.agents[other].activity_counts = {"gathering": 200}

    lines = _inner(agent, config, world_state if with_a_world else None)

    assert _done(lines) == ["You have done 'gathering' 25 times. " + NEVER]


def test_better_than_most_needs_more_than_half_of_the_others_below():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 25},
        actions_done={"gather": 25},
        specialisations=["gathering"],
    )
    # Three others: 25, 25 and 10. One is below: not more than half
    for other, count in ((1, 25), (2, 25), (3, 10)):
        world_state.agents[other].activity_counts = {"gathering": count}

    assert _done(_inner(agent, config, world_state)) == [
        "You have done 'gathering' 25 times. " + NEVER
    ]

    world_state.agents[1].activity_counts = {"gathering": 20}

    assert _done(_inner(agent, config, world_state)) == [
        "You have done 'gathering' 25 times — you understand it better than most. " + NEVER
    ]


def test_a_repair_counts_among_the_builds_the_agent_has_done():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"building": 20},
        actions_done={"build": 12, "repair": 8},
        specialisations=["building"],
    )

    assert _done(_inner(agent, config, world_state)) == [
        "You have done 'building' 20 times — you understand it better than most. " + NEVER
    ]


def test_a_lesson_is_counted_on_the_learner_who_receives_it():
    config, _grid, world_state = _world()
    teacher, learner = _master_and_novice(world_state)

    apply_teaching(teacher, learner, config)

    assert learner.lessons_received == {"gathering": 1}


def test_lessons_received_survive_a_save_and_a_load_and_are_read_from_memory_for_an_older_save(
    tmp_path,
):
    _config, _grid, world_state = _world()
    world_state.agents[0].lessons_received = {"gathering": 2, "movement": 1}
    for learner, memory in (
        (1, "Learned gathering from Agent 0"),
        (2, "Learned taught movement from Agent 3"),
    ):
        world_state.agents[learner].memories.append(
            MemoryEntry(tick=6, summary=memory, importance=0.8)
        )
    world_state.agents[3].lessons_received = {"gathering": 5}  # counted already
    world_state.agents[3].memories.append(
        MemoryEntry(tick=6, summary="Learned gathering from Agent 0", importance=0.8)
    )
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["1"].pop("lessons_received")
    saved["agents"]["2"].pop("lessons_received")
    path.write_text(json.dumps(saved))

    loaded = load_state(tmp_path)

    assert loaded.agents[0].lessons_received == {"gathering": 2, "movement": 1}  # as saved
    assert loaded.agents[1].lessons_received == {"gathering": 1}  # read from what it remembers
    assert loaded.agents[2].lessons_received == {"movement": 1}
    assert loaded.agents[3].lessons_received == {"gathering": 5}  # not counted again


def test_what_the_agent_has_done_survives_a_save_and_a_load_and_is_unknown_for_an_older_save(
    tmp_path,
):
    _config, _grid, world_state = _world()
    world_state.agents[0].actions_done = {"gather": 73, "build": 12}
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["1"].pop("actions_done")
    path.write_text(json.dumps(saved))

    loaded = load_state(tmp_path)

    assert loaded.agents[0].actions_done == {"gather": 73, "build": 12}
    assert loaded.agents[1].actions_done is None
    # Known from then on, but never read as all it has done
    note_action(loaded.agents[1], "gather")
    assert loaded.agents[1].actions_done is None
    assert loaded.agents[1].actions_tried == ["gather"]


# --- What the agent has shared ------------------------------------------------------


@pytest.mark.parametrize(
    "fields, said",
    [
        ({}, UNHEARD),
        # It tried to speak, but nobody heard: an attempt is not a sharing
        ({"actions_tried": ["communicate"]}, TRIED),
        ({"recent_actions": ["gather"] * 9 + ["communicate"]}, TRIED),
        # A count of communication, and no recorded attempt: a master's
        # lessons raise it as well as the agent's own speaking, so it says
        # nothing of speaking either way
        ({"activity_counts": {"gathering": 132, "communication": 7}}, UNSAID),
        # Spoken to by others, and never spoken itself: agent 7 of the run at
        # tick 70, with 23 messages received and none of its own delivered
        (
            {
                "relationships": {
                    8: RelationshipRecord(interaction_count=17),
                    3: RelationshipRecord(interaction_count=3),
                }
            },
            UNHEARD,
        ),
        ({"messages_heard": 3}, SPOKEN),
        ({"lessons_taught": {"gathering": 3}}, TAUGHT),
        # Two things true at once: the most that is true is said
        (
            {
                "activity_counts": {"gathering": 132, "communication": 7},
                "actions_tried": ["communicate"],
            },
            TRIED,
        ),
        (
            {
                "messages_heard": 3,
                "actions_tried": ["communicate"],
                "lessons_taught": {"gathering": 1},
            },
            TAUGHT,
        ),
    ],
)
def test_the_line_about_sharing_says_what_is_true(fields, said):
    config, _grid, world_state = _world()
    given = {
        "activity_counts": {"gathering": 132},
        "actions_done": {"gather": 132},
        "specialisations": ["gathering"],
        **fields,
    }
    agent = _agent(world_state, **given)

    lines = _inner(agent, config, world_state)

    assert _sharing(lines) == [said]


def test_the_line_about_sharing_is_for_the_skill_it_is_best_at():
    config, _grid, world_state = _world()
    agent = _agent(
        world_state,
        activity_counts={"gathering": 132, "building": 40},
        actions_done={"gather": 132, "build": 40},
        specialisations=["gathering", "building"],
        lessons_taught={"building": 5},
    )

    lines = _inner(agent, config, world_state)

    assert _sharing(lines) == [UNHEARD]


# --- What the agent has practised ---------------------------------------------------


def test_what_an_agent_has_practised_does_not_claim_a_repair():
    # A repair is counted as a build, so a count of builds cannot say whether
    # the agent ever repaired
    _config, _grid, world_state = _world()
    agent = _agent(world_state, activity_counts={"building": 5, "gathering": 2})

    assert actions_practised(agent) == {"build", "gather"}


# --- Being heard is recorded --------------------------------------------------------


def test_a_lesson_in_speaking_does_not_make_the_learner_a_speaker():
    # Agent 9 of the run is a master of communication; one message of its
    # teaching raises the hearer's count of communication by three
    config, _grid, world_state = _world()
    master, learner = world_state.agents[0], world_state.agents[1]
    master.specialisations = ["communication"]
    master.activity_counts = {"communication": 60}
    learner.activity_counts = {"gathering": 132, "communication": 0}
    learner.actions_done = {"gather": 132}
    learner.specialisations = ["gathering"]
    learner.recent_actions = ["gather"] * 10
    assert apply_teaching(master, learner, config) == "communication"
    assert learner.lessons_received == {"communication": 1}

    lines = _inner(learner, config, world_state)

    assert _sharing(lines) == [UNSAID]


def test_a_message_delivered_is_heard_on_the_sender_and_not_on_the_receiver():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    speaker, listener = world_state.agents[2], world_state.agents[3]

    loop._deliver_message(speaker, listener, "The spring north of here is full", world_state)

    assert speaker.messages_heard == 1
    assert listener.messages_heard == 0


def test_being_heard_survives_a_save_and_a_load(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[0].messages_heard = 12

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].messages_heard == 12

    # A save made before being heard was counted has no such field
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"].pop("messages_heard")
    path.write_text(json.dumps(saved))
    assert load_state(tmp_path).agents[0].messages_heard == 0


# --- Attempts are recorded ----------------------------------------------------------


def test_an_attempt_is_recorded_whatever_came_of_it():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    agent.actions_tried = ["gather"]

    note_action(agent, "gather")
    note_action(agent, "propose_innovation")

    assert agent.actions_tried == ["gather", "propose_innovation"]
    assert agent.actions_done == {"gather": 1, "propose_innovation": 1}

    note_action(agent, "gather")

    assert agent.actions_done == {"gather": 2, "propose_innovation": 1}


def test_the_loop_records_the_actions_it_carries_out():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides(
        [
            Decision(
                "", [ToolCall(name="gather", arguments={"resource": "water"}, raw="{}", error=None)]
            )
        ]
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.actions_tried[0] == "gather"
    assert agent.actions_done["gather"] == 1


def test_the_loop_records_an_attempt_that_no_activity_counts():
    # A refused invention leaves nothing on the agent but this record
    config, world, world_state = _world()
    config.enable_innovation = False
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides(
        [
            Decision(
                "",
                [
                    ToolCall(
                        name="propose_innovation",
                        arguments={"description": "A rain barrel"},
                        raw="{}",
                        error=None,
                    )
                ],
            )
        ]
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert "propose_innovation" in agent.actions_tried
    assert agent.innovations_proposed == []


def test_the_engines_own_way_of_acting_records_the_attempt_too():
    config, world, world_state = _world()
    engine = TickEngine(world, world_state, config, event_bus=EventBus())
    agent = world_state.agents[0]
    agent.current_action = Action(type=ActionType.MOVE, direction=(1, 0))

    engine._process_action(agent, tick=0)

    assert "move" in agent.actions_tried
    assert agent.actions_done == {"move": 1}


class _Decides(LLMClient):
    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)

    async def decide(self, prompt, tools=None):
        return self.replies.pop(0) if self.replies else Decision("", [])


# --- Lessons are counted on the teacher ---------------------------------------------


def _master_and_novice(world_state):
    teacher, learner = world_state.agents[0], world_state.agents[1]
    teacher.specialisations = ["gathering"]
    teacher.activity_counts = {"gathering": 60}
    learner.activity_counts = {"gathering": 10}
    return teacher, learner


def test_a_lesson_is_counted_on_the_teacher_who_gives_it():
    config, _grid, world_state = _world()
    teacher, learner = _master_and_novice(world_state)

    assert apply_teaching(teacher, learner, config) == "gathering"
    assert apply_teaching(teacher, learner, config) == "gathering"

    assert teacher.lessons_taught == {"gathering": 2}

    # Nothing to teach once the learner knows as much as the teacher
    learner.activity_counts = {"gathering": 60}
    assert apply_teaching(teacher, learner, config) is None
    assert teacher.lessons_taught == {"gathering": 2}


def test_one_lesson_in_two_skills_is_counted_once_in_each():
    config, _grid, world_state = _world()
    teacher, learner = _master_and_novice(world_state)
    teacher.specialisations = ["gathering", "movement"]
    teacher.activity_counts = {"gathering": 60, "movement": 60}
    learner.activity_counts = {"gathering": 10, "movement": 10}

    assert apply_teaching(teacher, learner, config) == "gathering, movement"

    assert teacher.lessons_taught == {"gathering": 1, "movement": 1}


def test_a_message_delivered_by_the_loop_counts_as_a_lesson_when_it_teaches():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    teacher, learner = _master_and_novice(world_state)
    teacher.position = Position(4, 4)
    learner.position = Position(4, 5)

    loop._deliver_message(teacher, learner, "Check the tile before you gather", world_state)

    assert teacher.lessons_taught == {"gathering": 1}
    assert any(m.summary == "Learned gathering from Agent 0" for m in learner.memories)


def test_a_lesson_in_two_skills_is_remembered_by_the_learner_in_one_sentence():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    teacher, learner = _master_and_novice(world_state)
    teacher.specialisations = ["gathering", "movement"]
    teacher.activity_counts = {"gathering": 60, "movement": 60}
    learner.activity_counts = {"gathering": 10, "movement": 10}
    teacher.position = Position(4, 4)
    learner.position = Position(4, 5)

    loop._deliver_message(teacher, learner, "Watch how I move", world_state)

    assert any(m.summary == "Learned gathering, movement from Agent 0" for m in learner.memories)


def test_the_count_of_lessons_survives_a_save_and_a_load(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[0].lessons_taught = {"gathering": 2, "building": 1}

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].lessons_taught == {"gathering": 2, "building": 1}

    # A save made before lessons were counted has no such field
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"].pop("lessons_taught")
    path.write_text(json.dumps(saved))
    assert load_state(tmp_path).agents[0].lessons_taught == {}


def test_the_record_of_attempts_survives_a_save_and_a_load(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[0].actions_tried = ["gather", "propose_innovation"]

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].actions_tried == ["gather", "propose_innovation"]

    # A save made before attempts were recorded has none
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"].pop("actions_tried")
    path.write_text(json.dumps(saved))
    assert load_state(tmp_path).agents[0].actions_tried == []


def test_an_agent_starts_with_nothing_to_its_name():
    _config, _grid, world_state = _world()

    assert all(
        agent.lessons_taught == {} and agent.actions_tried == []
        for agent in world_state.agents.values()
    )


def test_lessons_of_a_save_made_before_they_were_counted_are_read_from_what_learners_remember(
    tmp_path,
):
    _config, _grid, world_state = _world()
    world_state.agents[1].memories.append(
        MemoryEntry(
            tick=5, summary="Learned taught gathering, movement from Agent 0", importance=0.8
        )
    )
    world_state.agents[2].memories.append(
        MemoryEntry(tick=6, summary="Learned gathering from Agent 0", importance=0.8)
    )
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    for agent in saved["agents"].values():
        agent.pop("lessons_taught")
    path.write_text(json.dumps(saved))

    assert load_state(tmp_path).agents[0].lessons_taught == {"gathering": 2, "movement": 1}


def test_lessons_are_also_read_when_a_recorded_tick_is_loaded(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[1].memories.append(
        MemoryEntry(tick=6, summary="Learned gathering from Agent 0", importance=0.8)
    )
    save_tick_snapshot(world_state, tmp_path)
    path = tmp_path / "snapshots" / "tick_0000.json"
    saved = json.loads(path.read_text())
    for agent in saved["agents"].values():
        agent.pop("lessons_taught")
    path.write_text(json.dumps(saved))

    assert load_tick_snapshot(tmp_path, 0).agents[0].lessons_taught == {"gathering": 1}


def test_a_teacher_whose_lessons_were_counted_is_not_counted_again(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[0].lessons_taught = {"gathering": 1}
    world_state.agents[1].memories.append(
        MemoryEntry(tick=6, summary="Learned gathering from Agent 0", importance=0.8)
    )

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].lessons_taught == {"gathering": 1}
