"""Tests that an agent's own words are kept for it, whole, and can be found again."""

import asyncio
import json

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import Decision, LLMClient, ToolCall, words_whole
from src.agents.reflection import (
    HEADING,
    REFLECTIONS_KEPT,
    SHOWN,
    SHOWN_WHOLE_CHARS,
    describe_own_words,
    keep_words,
    normalise_words,
)
from src.agents.tool_calls import actions_from_calls, tool_definitions
from src.api.converters import agent_to_detail
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import load_state, save_state
from src.engine.tick import TickEngine
from src.types import Action, ActionType, Event, EventBus, EventType

LOOKED_BACK = "I have built and gathered, and spoken to no one. I will speak to Agent 8 next."
SPRING = "The spring north of here runs dry by tick 40."


def _world(tmp_path=None):
    """A small world. One whose engine will run keeps its logs and saves out of the repository."""
    kept = (
        {"log_path": str(tmp_path / "logs"), "save_path": str(tmp_path / "state")}
        if tmp_path is not None
        else {}
    )
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9, **kept)
    world, world_state = generate_world(config)
    return config, world, world_state


def _kept(agent):
    return [(r.tick_first, r.tick_last, r.times, r.text, r.origin) for r in agent.reflections]


def _look_back_event(world_state):
    return Event(
        type=EventType.REFLECTION,
        tick=world_state.tick,
        agent_id=0,
        data={"trigger": "periodic_reflection"},
    )


# --- Kept whole ------------------------------------------------------------------------


def test_the_words_are_kept_whole_with_a_templates_marks_taken_out():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    long = LOOKED_BACK + " " + "And still I gather. " * 300
    # What stands before a thinking's end-mark is thinking and the answer
    # follows it; a thought element's tags go and what they hold stays
    reply = "Let me think about this first.</mm:think><thought>Not again.</thought>" + long
    words = ("Not again." + long).strip()

    assert words_whole(reply) == words
    assert words_whole("   ") == ""
    assert keep_words(agent, 25, words_whole(reply), "looking back")

    assert _kept(agent) == [(25, 25, 1, words, "looking back")]
    assert len(agent.reflections[0].text) > 5000


def test_nothing_is_kept_of_nothing():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    assert not keep_words(agent, 25, "  ", "looking back")
    assert not keep_words(agent, 25, "", "kept")
    assert agent.reflections == []


def test_an_origin_is_one_of_two():
    _config, _grid, world_state = _world()
    assert keep_words(world_state.agents[0], 1, "Words.", "looking back")
    assert keep_words(world_state.agents[0], 2, "Other words.", "kept")
    with pytest.raises(ValueError):
        keep_words(world_state.agents[0], 3, "Words.", "the engine's opinion")
    assert [kept.origin for kept in world_state.agents[0].reflections] == ["looking back", "kept"]


# --- Said again -------------------------------------------------------------------------


def test_the_same_words_said_again_count_and_do_not_pile_up():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 41, SPRING, "kept")

    assert keep_words(agent, 44, "  the spring north of here runs dry by tick 40  ", "looking back")

    assert _kept(agent) == [(41, 44, 2, SPRING, "kept")]


def test_words_that_differ_are_different_thoughts():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    keep_words(agent, 41, "I need 2 more materials.", "kept")
    keep_words(agent, 42, "I need 3 more materials.", "kept")

    assert [r.text for r in agent.reflections] == [
        "I need 2 more materials.",
        "I need 3 more materials.",
    ]
    assert normalise_words("A  shelter, nearby!") == "a shelter nearby"
    assert normalise_words("a shelter nearby") == "a shelter nearby"


def test_the_thought_said_longest_ago_is_dropped_first():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    for n in range(1, REFLECTIONS_KEPT + 1):
        keep_words(agent, n, f"Thought number {n}.", "kept")
    # Said again at tick 40: no longer the one said longest ago
    keep_words(agent, 40, "Thought number 1.", "kept")

    keep_words(agent, 41, "Thought number 31.", "kept")

    assert len(agent.reflections) == REFLECTIONS_KEPT
    texts = [r.text for r in agent.reflections]
    assert "Thought number 2." not in texts
    assert "Thought number 1." in texts and _kept(agent)[0] == (
        1,
        40,
        2,
        "Thought number 1.",
        "kept",
    )
    assert "Thought number 31." in texts


# --- Shown to the agent -----------------------------------------------------------------


def test_nothing_is_shown_when_nothing_is_kept():
    _config, _grid, world_state = _world()

    assert describe_own_words(world_state.agents[0], hints=()) == []


def test_the_words_are_shown_newest_first_with_their_tick_and_how_often_they_were_said():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 25, LOOKED_BACK, "looking back")
    keep_words(agent, 41, SPRING, "kept")
    keep_words(agent, 44, "the spring north of here runs dry by tick 40", "kept")

    assert describe_own_words(agent, hints=()) == [
        HEADING,
        f'- Tick 41, kept by you (said also at tick 44): "{SPRING}"',
        f'- Tick 25, looking back: "{LOOKED_BACK}"',
    ]


def test_two_are_shown_and_up_to_two_more_that_name_something_in_sight():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 10, "Agent 3 took my water.", "kept")
    keep_words(agent, 11, "There is food at [4, 4].", "kept")
    keep_words(agent, 12, "The north is empty.", "kept")
    for n in range(13, 19):
        keep_words(agent, n, f"Thought {n}.", "kept")

    assert describe_own_words(agent, hints=()) == [
        HEADING,
        '- Tick 18, kept by you: "Thought 18."',
        '- Tick 17, kept by you: "Thought 17."',
    ]
    shown = describe_own_words(agent, hints=("Agent 3", "[4, 4]", "water"))
    assert shown[:3] == [
        HEADING,
        '- Tick 18, kept by you: "Thought 18."',
        '- Tick 17, kept by you: "Thought 17."',
    ]
    assert shown[3:] == [
        '- Tick 11, kept by you: "There is food at [4, 4]."',
        '- Tick 10, kept by you: "Agent 3 took my water."',
    ]
    # The two that name something in sight are the most recent such
    assert len(describe_own_words(agent, hints=("Thought",))) == SHOWN + 1
    assert describe_own_words(agent, hints=("Thought",))[3:] == [
        '- Tick 16, kept by you: "Thought 16."',
        '- Tick 15, kept by you: "Thought 15."',
    ]


def test_what_is_shown_is_whole_sentences_up_to_the_bound_and_the_whole_is_kept():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    sentence = "I keep gathering and building and never speaking to anyone. "
    text = (sentence * 20).strip()
    keep_words(agent, 25, text, "looking back")

    heading, shown = describe_own_words(agent, hints=())

    assert heading == HEADING
    body = shown.split(': "', 1)[1].rstrip('"')
    shown_text = body[:-2]
    assert body.endswith(" …")
    assert len(body) <= SHOWN_WHOLE_CHARS
    # Whole sentences from the start of the text, and the next would not fit
    assert text.startswith(shown_text) and shown_text.endswith(".")
    # ... and with the next sentence, and its ellipsis, it would pass the bound
    assert len(shown_text) + 1 + len(sentence.strip()) + 2 > SHOWN_WHOLE_CHARS
    assert agent.reflections[0].text == text


def test_whole_words_within_the_bound_are_shown_whole_with_no_mark():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 25, LOOKED_BACK, "looking back")

    (heading, shown) = describe_own_words(agent, hints=())

    assert heading == HEADING
    assert shown == f'- Tick 25, looking back: "{LOOKED_BACK}"'


# --- Asked to look back -----------------------------------------------------------------


class _Turns:
    """A stand-in for the loop: it notes every turn it is asked to run."""

    def __init__(self):
        self.turns = []

    async def run_turn(self, agent, events, world, world_state):
        self.turns.append((agent.id, [e.type for e in events]))
        return []


def _engine(world, world_state, config):
    turns = _Turns()
    return turns, TickEngine(world, world_state, config, agentic_loop=turns, event_bus=EventBus())


def test_a_due_look_back_is_asked_even_when_perception_raised_events(tmp_path):
    config, world, world_state = _world(tmp_path)
    turns, engine = _engine(world, world_state, config)
    agent = world_state.agents[0]
    agent.age = config.agent_reflection_interval
    assert engine._detect_events(agent, 0), (
        "the agent should have perception events, as nearly every agent has"
    )

    asyncio.run(engine._execute_tick())

    (who, types) = turns.turns[0]
    assert who == agent.id
    assert EventType.REFLECTION in types
    assert any(t is not EventType.REFLECTION for t in types)


def test_an_age_that_is_not_a_multiple_of_the_interval_is_not_asked(tmp_path):
    config, world, world_state = _world(tmp_path)
    turns, engine = _engine(world, world_state, config)
    world_state.agents[0].age = config.agent_reflection_interval + 1

    asyncio.run(engine._execute_tick())

    assert turns.turns and all(EventType.REFLECTION not in types for _, types in turns.turns)


def test_a_due_look_back_is_asked_when_no_other_event_caused_a_turn(tmp_path):
    config, world, world_state = _world(tmp_path)
    turns, engine = _engine(world, world_state, config)
    agent = world_state.agents[0]
    # Nothing left to discover and nobody else in sight: no event but the schedule's
    for column in world_state.tiles:
        for tile in column:
            tile.resources.clear()
    world_state.agents = {agent.id: agent}
    agent.age = config.agent_reflection_interval
    assert engine._detect_events(agent, 0) == []

    asyncio.run(engine._execute_tick())

    assert turns.turns == [(0, [EventType.REFLECTION])]
    # The engine's logs went to the test's own folder
    assert '"type": "reflection"' in (tmp_path / "logs" / "events.jsonl").read_text()


def test_the_look_back_leaves_no_marker_in_memory():
    _config, _grid, world_state = _world()
    from src.agents.memory import MemoryStore

    MemoryStore(world_state.agents[0].memories, 100).record_event(_look_back_event(world_state))

    assert world_state.agents[0].memories == []


class _Decides(LLMClient):
    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)
        self.prompts = []

    async def decide(self, prompt, tools=None):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else Decision("", [])


def _gather():
    return ToolCall(name="gather", arguments={"resource": "water"}, raw="{}", error=None)


def _loop(config, world_state, replies):
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides(replies)
    return loop


def test_a_look_back_turn_keeps_the_reply_whole_asks_the_question_and_writes_no_marker():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [Decision(LOOKED_BACK, [_gather()])])
    agent = world_state.agents[0]
    world_state.tick = 25

    asyncio.run(loop.run_turn(agent, [_look_back_event(world_state)], world, world_state))

    assert _kept(agent) == [(25, 25, 1, LOOKED_BACK, "looking back")]
    assert not any(m.summary == "Periodic self-reflection moment." for m in agent.memories)
    first_prompt, *later = loop.llm_client.prompts
    assert "Say first, in your own words" in first_prompt
    assert "periodic_reflection" not in first_prompt
    # Only the first step is asked; the words are kept from it and shown after
    assert later and all("Say first, in your own words" not in prompt for prompt in later)
    assert f'- Tick 25, looking back: "{LOOKED_BACK}"' in later[0]
    assert HEADING in later[0] and HEADING not in first_prompt


def test_a_look_back_is_kept_from_a_reply_of_words_when_the_backend_has_no_tools():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says([LOOKED_BACK + "\nGATHER water"])
    agent = world_state.agents[0]
    world_state.tick = 25

    asyncio.run(loop.run_turn(agent, [_look_back_event(world_state)], world, world_state))

    # The whole reply is the agent's words, the command line with it
    assert _kept(agent) == [(25, 25, 1, LOOKED_BACK + "\nGATHER water", "looking back")]
    assert "Say first, in your own words" in loop.llm_client.prompts[0]
    assert "Say first, in your own words" not in loop.llm_client.prompts[1]


def test_a_reply_of_a_bare_call_at_a_look_back_keeps_nothing():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [Decision("", [_gather()])])
    agent = world_state.agents[0]
    world_state.tick = 25

    asyncio.run(loop.run_turn(agent, [_look_back_event(world_state)], world, world_state))

    assert agent.reflections == []


def test_the_engines_fallback_words_are_not_the_agents_and_are_not_kept():
    config, world, world_state = _world()
    from src.agents.llm import _FALLBACK_RESPONSE

    loop = _loop(config, world_state, [Decision(_FALLBACK_RESPONSE, [], fallback=True)])
    agent = world_state.agents[0]
    world_state.tick = 25

    asyncio.run(loop.run_turn(agent, [_look_back_event(world_state)], world, world_state))

    assert agent.reflections == []


def test_an_ordinary_turn_with_events_writes_nothing_to_the_kept_words():
    config, world, world_state = _world()
    loop = _loop(
        config,
        world_state,
        [Decision(LOOKED_BACK, [_gather()]), Decision("More words.", [_gather()])],
    )
    agent = world_state.agents[0]
    seen = Event(
        type=EventType.RESOURCE_DISCOVERED,
        tick=0,
        agent_id=agent.id,
        data={"position": [0, 0], "resource_type": "water"},
    )

    asyncio.run(loop.run_turn(agent, [seen], world, world_state))

    assert any(m.summary.startswith("Discovered") for m in agent.memories)

    assert agent.reflections == []
    # The step memory is as it was: the first 100 characters of the reason
    steps = [m.summary for m in agent.memories if m.summary.startswith("Step ")]
    assert steps[:2] == ["Step 0: " + LOOKED_BACK[:100], "Step 1: More words."]


def test_a_long_reason_is_still_cut_at_100_in_the_step_memory():
    config, world, world_state = _world()
    long = "I will gather water now because I am thirsty. " * 6
    loop = _loop(config, world_state, [Decision(long, [_gather()])])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    steps = [m.summary for m in agent.memories if m.summary.startswith("Step 0")]
    assert steps == ["Step 0: " + long.strip()[:100]]


# --- Kept by the agent ------------------------------------------------------------------


def test_the_reflect_tool_is_offered():
    names = [tool["function"]["name"] for tool in tool_definitions()]

    assert "reflect" in names
    (reflect,) = [tool for tool in tool_definitions() if tool["function"]["name"] == "reflect"]
    assert reflect["function"]["parameters"]["required"] == ["text"]
    assert "your own words" in reflect["function"]["description"]


def test_a_reflect_call_keeps_its_words_and_leaves_the_action_to_the_action_called():
    config, world, world_state = _world()
    loop = _loop(
        config,
        world_state,
        [
            Decision(
                "",
                [
                    ToolCall(name="reflect", arguments={"text": SPRING}, raw="{}", error=None),
                    _gather(),
                ],
            )
        ],
    )
    agent = world_state.agents[0]
    world_state.tick = 41

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert _kept(agent)[:1] == [(41, 41, 1, SPRING, "kept")]
    assert agent.actions_tried[0] == "gather"
    assert "Say first, in your own words" not in loop.llm_client.prompts[0]
    assert f'- Tick 41, kept by you: "{SPRING}"' in loop.llm_client.prompts[1]


def test_a_reflect_call_with_no_words_keeps_nothing_and_says_what_went_wrong():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    actions, notes = actions_from_calls(
        [ToolCall(name="reflect", arguments={"text": "   "}, raw="{}", error=None)],
        agent,
        world_state,
        "",
    )

    assert [a.type for a in actions] == [ActionType.WAIT]
    assert actions[0].problem and "reflect" in actions[0].problem
    assert notes == []
    assert agent.reflections == []


def test_a_reflect_call_with_no_words_keeps_nothing_through_the_loop():
    config, world, world_state = _world()
    loop = _loop(
        config,
        world_state,
        [
            Decision(
                "",
                [
                    ToolCall(name="reflect", arguments={"text": " "}, raw="{}", error=None),
                    _gather(),
                ],
            )
        ],
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.reflections == []
    assert agent.actions_tried[0] == "gather"


def test_a_reflect_line_is_read_from_a_reply_of_words():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(
        'I will gather water.\nREFLECT "The spring runs dry."', agent, world_state
    )

    reflect = [a for a in actions if a.type == ActionType.REFLECT]
    assert [a.kept_words for a in reflect] == ["The spring runs dry."]
    assert [a.type for a in actions if a.type != ActionType.REFLECT] == [ActionType.GATHER]
    assert loop._apply_reflect(agent, reflect[0], tick=7)
    assert _kept(agent) == [(7, 7, 1, "The spring runs dry.", "kept")]


def test_prose_that_mentions_reflecting_is_not_a_command():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(
        "I reflect on what I have done, and will gather water.", agent, world_state
    )

    assert [a.type for a in actions] == [ActionType.GATHER]


def test_with_tools_words_cannot_keep_a_thought():
    # As for a goal or a plan: only a call may keep a thought. A reply of
    # words with no call in it, as the filter is reached only then
    config, world, world_state = _world()
    loop = _loop(
        config,
        world_state,
        [Decision('I need water.\nGATHER water\nREFLECT "The spring runs dry."', [])],
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.reflections == []
    assert agent.actions_tried[0] == "gather"


class _Says(LLMClient):
    """A backend without tools, asked in words and answering in words."""

    supports_tools = False

    def __init__(self, replies):
        super().__init__(SimulationConfig())
        self.replies = list(replies)
        self.prompts = []

    async def call_llm(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0) if self.replies else "I wait."


def test_a_kept_thought_on_the_last_line_does_not_hide_the_command_before_it():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(
        "I could gather water later, but the spring is far. I will move north instead.\n"
        'MOVE north\nREFLECT "The spring is far."',
        agent,
        world_state,
    )

    assert [(a.type, a.kept_words) for a in actions if a.type == ActionType.REFLECT] == [
        (ActionType.REFLECT, "The spring is far.")
    ]
    assert [a.type for a in actions if a.type != ActionType.REFLECT] == [ActionType.MOVE]
    # The reason is the words before the command, not the kept thought
    assert actions[-1].reasoning.startswith("I could gather water later")


@pytest.mark.parametrize(
    "line, kept",
    [
        ("REFLECT Water is at [3, 7]", "Water is at [3, 7]"),
        ("REFLECT [urgent] Build near water", "[urgent] Build near water"),
        ("REFLECT: build near water", "build near water"),
        ("REFLECT \u201cI said \u2018hi\u2019\u201d", "I said \u2018hi\u2019"),
        ("REFLECT:", None),
        ("REFLECT    ", None),
        ("REFLECT ?", None),
    ],
)
def test_kept_words_are_kept_as_written(line, kept):
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(line, agent, world_state)

    assert [a.kept_words for a in actions if a.type == ActionType.REFLECT] == (
        [kept] if kept is not None else []
    )


def test_an_underscore_is_punctuation_in_deciding_whether_words_are_the_same():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    keep_words(agent, 1, "Build a kitchen_garden here.", "kept")
    keep_words(agent, 2, "build a kitchen garden here", "kept")

    assert _kept(agent) == [(1, 2, 2, "Build a kitchen_garden here.", "kept")]


def test_what_is_in_sight_is_found_whatever_its_case():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 10, "agent 3 took my water.", "kept")
    keep_words(agent, 11, "Thought.", "kept")
    keep_words(agent, 12, "Another.", "kept")

    assert describe_own_words(agent, hints=("Agent 3",))[3] == (
        '- Tick 10, kept by you: "agent 3 took my water."'
    )


def test_every_reflect_line_of_a_reply_is_read():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(
        'REFLECT "The spring is far."\nI will gather water.\nGATHER water\n'
        "REFLECT And the path is rough.",
        agent,
        world_state,
    )

    kept = [a.kept_words for a in actions if a.type == ActionType.REFLECT]
    assert kept == ["The spring is far.", "And the path is rough."]
    for each in (a for a in actions if a.type == ActionType.REFLECT):
        loop._apply_reflect(agent, each, tick=3)
    assert _kept(agent) == [
        (3, 3, 1, "The spring is far.", "kept"),
        (3, 3, 1, "And the path is rough.", "kept"),
    ]


@pytest.mark.parametrize(
    "line",
    [
        "- REFLECT \u201cWater is north\u201d",
        "**REFLECT** \u2018Water is north\u2019",
        "> REFLECT Water is north\r",
        "- REFLECT Water is north\r",
    ],
)
def test_a_reflect_line_is_read_with_its_bullet_or_marks(line):
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(line + "\nGATHER water", agent, world_state)

    assert [a.kept_words for a in actions if a.type == ActionType.REFLECT] == ["Water is north"]


def test_prose_that_begins_with_reflect_in_any_case_is_not_a_thought():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response(
        "I will gather water.\nReflect on this before you move north.", agent, world_state
    )

    assert not [a for a in actions if a.type == ActionType.REFLECT]


def test_thoughts_in_any_script_are_told_apart():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    keep_words(agent, 1, "我在循环", "kept")
    keep_words(agent, 2, "一直在收集水", "kept")

    assert _kept(agent) == [(1, 1, 1, "我在循环", "kept"), (2, 2, 1, "一直在收集水", "kept")]


def test_a_reflect_line_in_any_script_is_kept():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    actions = loop._parse_agentic_response("REFLECT 我在循环", agent, world_state)

    assert [a.kept_words for a in actions if a.type == ActionType.REFLECT] == ["我在循环"]


def test_apply_reflect_without_words_keeps_nothing():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    assert not loop._apply_reflect(world_state.agents[0], Action(type=ActionType.REFLECT), tick=1)


# --- Saved and served -------------------------------------------------------------------


def test_the_kept_words_survive_a_save_and_a_load(tmp_path):
    _config, _grid, world_state = _world()
    keep_words(world_state.agents[0], 25, LOOKED_BACK, "looking back")
    keep_words(world_state.agents[0], 25, LOOKED_BACK, "looking back")

    save_state(world_state, tmp_path)

    assert _kept(load_state(tmp_path).agents[0]) == [(25, 25, 2, LOOKED_BACK, "looking back")]


def test_a_save_made_before_words_were_kept_loads_with_none(tmp_path):
    _config, _grid, world_state = _world()
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"].pop("reflections")
    path.write_text(json.dumps(saved))

    assert load_state(tmp_path).agents[0].reflections == []


def test_the_agents_detail_record_carries_the_kept_words():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    keep_words(agent, 25, LOOKED_BACK, "looking back")

    detail = agent_to_detail(agent)

    assert [(r.tick_first, r.tick_last, r.times, r.text, r.origin) for r in detail.reflections] == [
        (25, 25, 1, LOOKED_BACK, "looking back")
    ]


def test_a_fresh_agent_has_kept_nothing():
    _config, _grid, world_state = _world()

    assert all(agent.reflections == [] for agent in world_state.agents.values())
