"""Tests that an agent may give itself a name, once."""

import asyncio
import json
import re
import time

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import Decision, LLMClient, ToolCall
from src.agents.memory import MemoryStore
from src.agents.naming import NAME_MAX_CHARS, calls_itself, name_problem, normalise_name
from src.agents.tool_calls import actions_from_calls, tool_definitions
from src.api.converters import action_to_schema, agent_to_detail, agent_to_summary
from src.config import SimulationConfig
from src.engine.environment import create_new_agent, generate_world
from src.engine.persistence import load_state, save_state
from src.types import (
    Action,
    ActionType,
    BusEvent,
    BusEventType,
    Event,
    EventBus,
    EventType,
    Position,
    RelationshipRecord,
)

SPOKEN_FOR = "is how agents are told apart by number; a name is something else."
NEVER_CLOSES = "the quote that opens the name never closes at the end of the line"
AFTER_CLOSE = (
    "words stood after the closing quote; a name in quotes ends the line, or is followed only "
    "by one of . , ; : ! ? \u2026 or a mark of bold"
)
UNSEEN = "A name cannot hold a control character or an invisible mark."
BARE_MARKS = (
    "a name without quotes holds letters, digits, spaces, hyphens, underscores and full stops "
    "only; any other mark goes within quotes"
)


def _world(agent_count=4):
    config = SimulationConfig(initial_agent_count=agent_count, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    return config, world, world_state


def _loop(config, world_state, replies, bus=None):
    loop = AgenticLoop(config, LLMClient(config), bus or EventBus())
    loop.world_state = world_state
    loop.llm_client = _Decides(replies)
    return loop


def _step_prompt(loop, agent, world, world_state):
    context = loop._build_context(agent, [], world, world_state)
    return loop._build_agentic_prompt(agent, context, 0, tools=True)


def _naming(prompt):
    """The line of the prompt that says what the agent is, without its bullet."""
    return [
        line[2:].strip() for line in prompt.splitlines() if line[2:].startswith("You are Agent")
    ]


class _Decides(LLMClient):
    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)
        self.prompts = []
        self.offered = []

    async def decide(self, prompt, tools=None):
        self.prompts.append(prompt)
        self.offered.append([tool["function"]["name"] for tool in tools or []])
        return self.replies.pop(0) if self.replies else Decision("", [])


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


def _call(tool, **arguments):
    return Decision("", [ToolCall(name=tool, arguments=arguments, raw="{}", error=None)])


def _naming_call(text):
    return _call("name_self", name=text)


def _gather():
    return _call("gather", resource="water")


def _goal_call():
    return ToolCall(name="set_goal", arguments={"goal": "Keep well"}, raw="{}", error=None)


def _bus_where_another_takes_the_name(world_state, taker=1):
    """A bus on which another agent takes the name Ash while a turn waits on the goal event."""
    bus = EventBus()

    async def on_goal(event):
        if event.type == BusEventType.GOAL_SET and world_state.agents[taker].name is None:
            world_state.agents[taker].name = "Ash"

    bus.subscribe_async(on_goal)
    return bus


# --- The name is taken -----------------------------------------------------------------


def test_an_agent_may_give_itself_a_name_with_a_call():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [_naming_call("Ash"), _gather()])
    agent = world_state.agents[0]
    world_state.tick = 12

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"
    assert "name_self" in loop.llm_client.offered[0]
    assert agent.id == 0
    # Told so in its own state from the next step, beside its number
    assert _naming(loop.llm_client.prompts[1]) == [
        (
            "You are Agent 0, and you have given yourself the name Ash. "
            "Others know you by this number, and it stands on everything you build."
        )
    ]
    named = [e for e in loop.bus.get_log() if e.type.value == "agent_named"]
    assert [(e.agent_id, e.data) for e in named] == [(0, {"name": "Ash"})]


def test_a_name_may_be_taken_in_a_reply_of_words():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['I will take a name.\nNAME_SELF "Ash"\nGATHER water'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"
    assert agent.actions_tried[0] == "gather"


def test_a_bare_name_after_the_word_in_capitals_is_taken_and_prose_is_not():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    bare = loop._parse_agentic_response(
        "NAME_SELF Ash\nGATHER water", world_state.agents[0], world_state
    )
    lower = loop._parse_agentic_response(
        "name_self Ash\nGATHER water", world_state.agents[0], world_state
    )
    prose = loop._parse_agentic_response(
        "I will name myself Ash someday. For now I gather.\nGATHER water",
        world_state.agents[0],
        world_state,
    )

    assert [(a.type, a.self_name) for a in bare if a.type == ActionType.NAME_SELF] == [
        (ActionType.NAME_SELF, "Ash")
    ]
    assert not [a for a in prose if a.type == ActionType.NAME_SELF]
    # The word in lower case without quotes is prose, as with a kept thought
    assert not [a for a in lower if a.type == ActionType.NAME_SELF]


def test_with_tools_words_cannot_name():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [Decision('NAME_SELF "Ash"', []), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None


@pytest.mark.parametrize(
    "line",
    [
        'NAME_SELF "Ash"',
        'name_self "Ash"',
        'Name_Self "Ash"',
        '- NAME_SELF: "Ash"',
        "**name_self**: ‘Ash’",
        "> NAME_SELF 'Ash'",
        "• name_self: “Ash”",
    ],
)
def test_a_quoted_name_is_taken_in_any_letter_case_and_line_form(line):
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    actions = loop._parse_agentic_response(line, world_state.agents[0], world_state)

    assert [
        (a.type, a.self_name, a.problem) for a in actions if a.type == ActionType.NAME_SELF
    ] == [(ActionType.NAME_SELF, "Ash", None)]


@pytest.mark.parametrize(
    "line, kept, problem",
    [
        ('NAME_SELF "Ash".', "Ash", None),
        ('NAME_SELF "Ash",', "Ash", None),
        ("NAME_SELF 'Ash';", "Ash", None),
        ('**NAME_SELF "Ash"**', "Ash", None),
        ('- name_self: "Ash"!', "Ash", None),
        ('NAME_SELF "Ash" - it reminds me of home', None, AFTER_CLOSE),
        ('NAME_SELF "Ash" -', None, AFTER_CLOSE),
        ('NAME_SELF "Ash" \u2014', None, AFTER_CLOSE),
        ('NAME_SELF "Ash", for the trees', None, AFTER_CLOSE),
        ('NAME_SELF "Ash" or "Birch"', None, AFTER_CLOSE),
        ('NAME_SELF "Ash', None, NEVER_CLOSES),
        ("- name_self: ‘Ash", None, NEVER_CLOSES),
        ("NAME_SELF", "", "A name needs a word or more."),
        ("NAME_SELF:", "", "A name needs a word or more."),
        ("NAME_SELF:   ", "", "A name needs a word or more."),
    ],
)
def test_a_quoted_line_is_read_whole_or_refused_and_never_kept_mangled(line, kept, problem):
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    actions = loop._parse_agentic_response(line, world_state.agents[0], world_state)

    names = [(a.self_name, a.problem) for a in actions if a.type == ActionType.NAME_SELF]
    assert names == [(kept, problem)]
    # Whatever is kept is the name and nothing else: no quote mark, no mark of bold
    assert not names[0][0] or not set(names[0][0]) & set("\"'“”‘’*")


@pytest.mark.parametrize(
    "line, kept, problem",
    [
        # The bare form is words: any other mark goes within quotes
        ('NAME_SELF ("Ash")', None, BARE_MARKS),
        ('NAME_SELF ["Ash"]', None, BARE_MARKS),
        ("NAME_SELF [Ash]", None, BARE_MARKS),
        ('NAME_SELF:: "Ash"', None, BARE_MARKS),
        ('NAME_SELF = "Ash"', None, BARE_MARKS),
        ('NAME_SELF Ash"', None, BARE_MARKS),
        ("NAME_SELF Ash'", None, BARE_MARKS),
        ('NAME_SELF Ash "Birch"', None, BARE_MARKS),
        ("NAME_SELF O'Brien", None, BARE_MARKS),
        ("*NAME_SELF* Ash", "Ash", None),
        ("NAME_SELF Ash.", "Ash", None),
        ("NAME_SELF Anne\u00b7Marie", None, BARE_MARKS),
        # A mark that completes a letter is part of the word: a decomposed accent, a vowelled script
        ("NAME_SELF A\u0301sh", "A\u0301sh", None),
        ("NAME_SELF \u0928\u093e\u092e", "\u0928\u093e\u092e", None),
        ("NAME_SELF Ash\u200dBirch", None, BARE_MARKS),
        ("NAME_SELF Rowan of the North", "Rowan of the North", None),
        ("NAME_SELF Jean-Luc", "Jean-Luc", None),
        ("NAME_SELF 7th", "7th", None),
        # The quote closed with its other mark: the reason says so
        ("NAME_SELF \u2018Ash' - home", None, AFTER_CLOSE),
        ('NAME_SELF \u201cAsh" - home', None, AFTER_CLOSE),
        # The word alone in lower case is prose, as a bare name in lower case is
        ("name_self", None, None),
        ("name_self:", None, None),
        ("**name_self**", None, None),
        ("name_self   ", None, None),
    ],
)
def test_a_bare_name_is_words_and_any_other_mark_goes_within_quotes(line, kept, problem):
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    actions = loop._parse_agentic_response(line, world_state.agents[0], world_state)

    names = [(a.self_name, a.problem) for a in actions if a.type == ActionType.NAME_SELF]
    # Prose is no offer at all: there is no action to read
    assert names == ([(kept, problem)] if kept is not None or problem is not None else [])
    if kept:
        assert not set(kept) & set("\"'“”‘’*")


def test_a_quoted_name_with_trailing_spaces_is_kept():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(
        ['I will take the name my mother used.\nNAME_SELF "Ash"  \nGATHER water']
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"


def test_a_line_of_many_marks_or_spaces_is_read_at_once():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]
    hostile = [
        'NAME_SELF "Ash"' + "*" * 26 + " x",
        'NAME_SELF "Ash"' + ". " * 24 + "ok",
        "NAME_SELF" + " " * 20000 + "x",
        "NAME_SELF Ash" + " " * 20000,
        "NAME_SELF Ash" + " " * 20000 + "y",
        "NAME_SELF " + "." * 20000,
    ]

    started = time.perf_counter()
    for line in hostile:
        loop._parse_agentic_response(line, agent, world_state)
    taken = time.perf_counter() - started

    # A line of 26 marks took seconds before; the bound is loose for a slow machine
    assert taken < 1.0


def test_a_full_stop_after_the_quotes_is_not_part_of_the_name():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Ash".\nGATHER water'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"


def test_a_name_line_after_the_command_does_not_hide_it():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    reply = (
        "I need to build a shelter one day, but first I must collect material.\n"
        'gather material\nNAME_SELF "Ash"'
    )

    actions = loop._parse_agentic_response(reply, world_state.agents[0], world_state)

    assert [a.type for a in actions] == [ActionType.NAME_SELF, ActionType.GATHER]


# --- Offered once, and only while nameless ---------------------------------------------


def test_the_command_is_listed_while_nameless_and_not_once_named():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    agent = world_state.agents[0]

    before = _step_prompt(loop, agent, world, world_state)
    agent.name = "Ash"
    after = _step_prompt(loop, agent, world, world_state)

    listed = [line for line in before.splitlines() if line.startswith('- NAME_SELF "name"')]
    assert listed == [
        (
            '- NAME_SELF "name": give yourself a name, once, that no other agent has in any letter '
            "case. It does not use your action."
        )
    ]
    assert not [line for line in after.splitlines() if "NAME_SELF" in line]
    assert "name_self" in [tool["function"]["name"] for tool in tool_definitions()]


def test_a_named_agent_is_not_offered_the_tool():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [_naming_call("Ash"), _gather(), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert "name_self" in loop.llm_client.offered[0]
    assert all("name_self" not in offered for offered in loop.llm_client.offered[1:])


def _question(prompt):
    """The question a prompt closes its response section with."""
    lines = prompt.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("Decide your next step."))
    return lines[at]


def test_with_tools_the_question_names_the_call_while_nameless_and_not_once_named():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    agent = world_state.agents[0]

    before = _question(_step_prompt(loop, agent, world, world_state))
    agent.name = "Ash"
    after = _question(_step_prompt(loop, agent, world, world_state))

    assert before.endswith(
        "to keep a thought for your future self, which does not use your action, and call "
        "name_self, with a name of your own choosing, to give yourself a name, once; it does "
        "not use your action either."
    )
    assert after.endswith("to keep a thought for your future self, which does not use your action.")


def test_nothing_suggests_taking_a_name():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    (line,) = [
        line
        for line in _step_prompt(loop, world_state.agents[0], world, world_state).splitlines()
        if line.startswith("- NAME_SELF")
    ]
    (tool,) = [tool for tool in tool_definitions() if tool["function"]["name"] == "name_self"]
    prompt = _step_prompt(loop, world_state.agents[0], world, world_state)
    said = line + tool["function"]["description"] + _question(prompt)

    assert said
    assert not re.search(
        r"\b(?:should|consider|better|identity|become|urge[d]?|worthy|nameless|must|ought|deserve)"
        r"\b|word or two|will see|need a name",
        said,
        re.IGNORECASE,
    )


def test_the_console_says_when_an_agent_is_named(capsys):
    from scripts.run import make_cli_subscriber

    config, _grid, world_state = _world()

    make_cli_subscriber(config, world_state)(
        BusEvent(type=BusEventType.AGENT_NAMED, tick=59, agent_id=9, data={"name": "Tally"})
    )

    assert "Agent 9 gave itself the name Tally" in capsys.readouterr().out


# --- A refused name changes nothing and is told ----------------------------------------


@pytest.mark.parametrize(
    "offered, refused_because",
    [
        ("   ", "A name needs a word or more."),
        (
            "x" * (NAME_MAX_CHARS + 1),
            f"A name is at most {NAME_MAX_CHARS} characters; this is {NAME_MAX_CHARS + 1}.",
        ),
        ("Agent 9", f'"Agent 9" {SPOKEN_FOR}'),
        ("entity 3", f'"entity 3" {SPOKEN_FOR}'),
        ("9", f'"9" {SPOKEN_FOR}'),
        (9, "A name needs a word or more."),
        (["Ash"], "A name needs a word or more."),
        ({"name": "Ash"}, "A name needs a word or more."),
    ],
)
def test_a_name_that_breaks_a_rule_is_refused_and_the_agent_is_told(offered, refused_because):
    config, world, world_state = _world()
    loop = _loop(config, world_state, [_naming_call(offered), _gather(), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None
    assert f"Your name_self call changed nothing: {refused_because}" in loop.llm_client.prompts[1]


def test_a_name_is_kept_on_one_line_with_whitespace_evened():
    config, world, world_state = _world()
    world_state.agents[1].name = "Ash of the North"
    loop = _loop(
        config,
        world_state,
        [_naming_call("Ash\nof   the north"), _naming_call("Rowan\n  of  the\nSouth"), _gather()],
    )
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    # The first was another's, whatever its whitespace and case; the second is kept on one line
    assert "Agent 1 already has the name Ash of the North." in loop.llm_client.prompts[1]
    assert agent.name == "Rowan of the South"


def test_a_name_another_agent_has_is_refused_in_any_letter_case():
    config, world, world_state = _world()
    world_state.agents[1].name = "Ash"
    loop = _loop(config, world_state, [_naming_call("  ASH  "), _gather(), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None
    assert (
        "Your name_self call changed nothing: Agent 1 already has the name Ash."
        in loop.llm_client.prompts[1]
    )


def test_a_newcomer_cannot_take_a_name_that_is_taken():
    config, _grid, world_state = _world()
    world_state.agents[0].name = "Ash"
    latecomer = create_new_agent(world_state, config)

    assert name_problem("ash", latecomer, world_state) == "Agent 0 already has the name Ash."
    assert name_problem("Birch", latecomer, world_state) is None


def test_a_refused_name_does_not_consume_the_naming():
    config, world, world_state = _world()
    world_state.agents[1].name = "Ash"
    loop = _loop(config, world_state, [_naming_call("Ash"), _naming_call("Birch"), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Birch"


def test_a_reply_that_only_offers_a_refused_name_is_told_of_it():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Agent 9"'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None
    assert (
        f'Your NAME_SELF line changed nothing: "Agent 9" {SPOKEN_FOR}'
        in (loop.llm_client.prompts[1])
    )


def _refused_line():
    return f'Your NAME_SELF line changed nothing: "Agent 9" {SPOKEN_FOR}'


def test_a_refusal_followed_by_done_is_kept_for_the_next_turn():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Agent 9"\nDONE', "GATHER water"])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None
    assert any(m.summary == _refused_line() for m in agent.memories)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert _refused_line() in loop.llm_client.prompts[1]


def test_a_refusal_on_the_last_step_of_a_turn_is_kept_for_the_next_turn():
    config, world, world_state = _world()
    config.max_steps_per_agentic_turn = 1
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Agent 9"\nGATHER water', "GATHER water"])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert len(loop.llm_client.prompts) == 1
    assert any(m.summary == _refused_line() for m in agent.memories)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert _refused_line() in loop.llm_client.prompts[1]


def test_a_refused_call_alone_on_the_last_step_is_kept_for_the_next_turn():
    config, world, world_state = _world()
    config.max_steps_per_agentic_turn = 1
    loop = _loop(config, world_state, [_naming_call("Agent 9"), _gather()])
    agent = world_state.agents[0]
    told = f'Your name_self call changed nothing: "Agent 9" {SPOKEN_FOR}'

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert len(loop.llm_client.prompts) == 1
    assert [m.summary for m in agent.memories if m.summary == told] == [told]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert told in loop.llm_client.prompts[1]


def test_a_refusal_shown_in_the_next_step_is_not_kept_twice():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Agent 9"\nGATHER water', "DONE"])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert _refused_line() in loop.llm_client.prompts[1]
    assert not any(m.summary == _refused_line() for m in agent.memories)


def test_a_name_refused_in_words_is_told_too():
    config, world, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Agent 9"\nGATHER water'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None
    assert (
        f'Your NAME_SELF line changed nothing: "Agent 9" {SPOKEN_FOR}' in loop.llm_client.prompts[1]
    )


def test_a_name_taken_between_the_reading_and_the_setting_is_told_of_it_by_call():
    config, world, world_state = _world()
    both = Decision("", [_goal_call(), _naming_call("Ash").calls[0]])
    bus = _bus_where_another_takes_the_name(world_state)
    loop = _loop(config, world_state, [both, _gather()], bus=bus)
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None and world_state.agents[1].name == "Ash"
    assert (
        "Your name_self call changed nothing: Agent 1 already has the name Ash."
        in (loop.llm_client.prompts[1])
    )


def test_a_name_taken_between_the_reading_and_the_setting_is_told_of_it_by_line():
    config, world, world_state = _world()
    bus = _bus_where_another_takes_the_name(world_state)
    loop = AgenticLoop(config, LLMClient(config), bus)
    loop.world_state = world_state
    loop.llm_client = _Says(['SET_GOAL: Keep well\nNAME_SELF "Ash"\nGATHER water'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name is None and world_state.agents[1].name == "Ash"
    assert (
        "Your NAME_SELF line changed nothing: Agent 1 already has the name Ash."
        in (loop.llm_client.prompts[1])
    )


# --- Once -------------------------------------------------------------------------------


def test_once_named_a_later_call_changes_nothing_and_says_so():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [_naming_call("Ash"), _naming_call("Birch"), _gather()])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"
    assert (
        "Your name_self call changed nothing: You already have the name Ash; "
        "a name is kept and cannot be changed." in loop.llm_client.prompts[2]
    )
    assert len([e for e in loop.bus.get_log() if e.type.value == "agent_named"]) == 1


def test_once_named_a_later_line_changes_nothing_and_says_so():
    config, world, world_state = _world()
    world_state.agents[0].name = "Ash"
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    loop.llm_client = _Says(['NAME_SELF "Birch"\nGATHER water'])
    agent = world_state.agents[0]

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.name == "Ash"
    assert (
        "Your NAME_SELF line changed nothing: You already have the name Ash; "
        "a name is kept and cannot be changed." in loop.llm_client.prompts[1]
    )


def test_the_last_gate_holds_whatever_the_action_claims():
    config, _grid, world_state = _world()
    world_state.agents[1].name = "Ash"
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    agent = world_state.agents[0]

    def claims(name):
        return Action(type=ActionType.NAME_SELF, self_name=name, problem=None)

    # An action that says all is well is still judged against the world
    assert loop._set_name(agent, claims("Ash")) == "Agent 1 already has the name Ash."
    assert agent.name is None
    assert loop._set_name(agent, claims("Agent 9")).startswith(
        '"Agent 9" is how agents are told apart'
    )
    assert loop._set_name(agent, claims(None)) == "A name needs a word or more."

    # And a name once kept is kept
    assert loop._set_name(agent, claims("Rowan")) is None
    assert agent.name == "Rowan"
    assert loop._set_name(agent, claims("Birch")) == (
        "You already have the name Rowan; a name is kept and cannot be changed."
    )
    assert agent.name == "Rowan"


# --- One validator, every path ---------------------------------------------------------


@pytest.mark.parametrize(
    "offered, kept, problem",
    [
        ("Ash", "Ash", "Agent 1 already has the name Ash."),
        ("  ash  ", "ash", "Agent 1 already has the name Ash."),
        ("ASH", "ASH", "Agent 1 already has the name Ash."),
        ("", "", "A name needs a word or more."),
        ("Agent 9", "Agent 9", f'"Agent 9" {SPOKEN_FOR}'),
        ("x" * 41, "x" * 41, "A name is at most 40 characters; this is 41."),
    ],
)
def test_every_path_to_a_name_decides_as_the_validator_does(offered, kept, problem):
    """A call, a quoted line and a bare line each reach the same verdict, with its reason."""
    config, _grid, world_state = _world()
    world_state.agents[1].name = "Ash"
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]

    # By call: a name is the meta-action; a refusal is a wait that says why
    made, notes = actions_from_calls(
        [ToolCall(name="name_self", arguments={"name": offered}, raw="{}", error=None)],
        agent,
        world_state,
        "",
    )
    assert notes == []
    assert [(a.type, a.self_name, a.problem) for a in made] == [
        (ActionType.NAME_SELF, kept, None)
        if problem is None
        else (ActionType.WAIT, None, f"Your name_self call changed nothing: {problem}")
    ]

    # By a line of words: the action carries the name and, if refused, why
    for line in (f'NAME_SELF "{offered}"', f"NAME_SELF {offered}".rstrip()):
        if line == "NAME_SELF":
            continue  # the word alone: read by its own test
        actions = loop._parse_agentic_response(line, agent, world_state)
        names = [(a.self_name, a.problem) for a in actions if a.type == ActionType.NAME_SELF]
        assert names == [(kept, problem)], line


def test_the_word_alone_offers_nothing_and_is_told_so():
    config, _grid, world_state = _world()
    loop = AgenticLoop(config, LLMClient(config), EventBus())

    actions = loop._parse_agentic_response("NAME_SELF", world_state.agents[0], world_state)

    assert [(a.self_name, a.problem) for a in actions if a.type == ActionType.NAME_SELF] == [
        ("", "A name needs a word or more.")
    ]


def test_the_validator_sees_every_agent_and_nothing_else_changes():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    assert name_problem("Ash", agent, world_state) is None
    for other in world_state.agents.values():
        if other.id != agent.id:
            other.name = "ash"
    assert name_problem("Ash", agent, world_state) == "Agent 1 already has the name ash."
    assert agent.name is None and agent.id == 0
    assert calls_itself(None) == ""


# --- Saved, and the number unchanged ---------------------------------------------------


def test_the_name_survives_a_save_and_a_load_and_an_older_save_loads_nameless(tmp_path):
    _config, _grid, world_state = _world()
    world_state.agents[0].name = "Ash"
    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].name == "Ash"
    assert load_state(tmp_path).agents[1].name is None

    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"].pop("name")
    path.write_text(json.dumps(saved))
    assert load_state(tmp_path).agents[0].name is None


def test_a_damaged_save_loads_no_name_the_validator_never_saw(tmp_path):
    _config, _grid, world_state = _world()
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["0"]["name"] = ""
    saved["agents"]["1"]["name"] = 9
    saved["agents"]["2"]["name"] = "   "
    path.write_text(json.dumps(saved))

    loaded = load_state(tmp_path)

    assert [loaded.agents[who].name for who in (0, 1, 2, 3)] == [None, None, None, None]
    assert name_problem("Ash", loaded.agents[3], loaded) is None


@pytest.mark.parametrize(
    "held",
    ["  Ash  ", "Ash\nBirch", "Agent 9", "Ash\x00x", "\u200b", "x" * 10000, "…", True, 3.5, []],
)
def test_a_save_holding_a_name_the_engine_would_not_write_loads_nameless(tmp_path, held):
    _config, _grid, world_state = _world()
    world_state.agents[0].name = "Rowan"
    save_state(world_state, tmp_path)
    path = tmp_path / "world_state.json"
    saved = json.loads(path.read_text())
    saved["agents"]["1"]["name"] = held
    path.write_text(json.dumps(saved))

    loaded = load_state(tmp_path)

    assert loaded.agents[1].name is None
    assert loaded.agents[0].name == "Rowan"


def test_numerals_that_are_not_digits_are_addresses_too():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    for offered in ("\u2177", "\u2168", "\u00bd", "\u2460", "\u00b2", "Agent \u2179", "-\u2468"):
        assert name_problem(offered, agent, world_state) == f'"{offered}" {SPOKEN_FOR}', offered
    assert name_problem("Tally", agent, world_state) is None
    assert name_problem("7th", agent, world_state) is None


def test_a_mark_that_reorders_text_or_cannot_be_seen_is_not_read():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    # A mark that reorders text, a control character, or one that cannot be seen at all
    for offered in (
        "Ash\u202ehsimS",
        "\u202aAsh",
        "Ash\u2067",
        "Ash\x00",
        "Ash\x1b[0m",
        "Ash\u200b",
        "Ash\u200e",
        "\u200fAsh",
        "\u061cAsh",
        "Ash\xad",
        "\ufeffAsh",
        "Ash\u2060",
        "Ash\u180e",
    ):
        assert name_problem(offered, agent, world_state) == UNSEEN, offered
    assert name_problem("Ash", agent, world_state) is None


def test_the_marks_that_join_letters_are_kept():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    for offered in ("Ash\u200dBirch", "Ash\u200cBirch"):
        assert name_problem(offered, agent, world_state) is None


def test_an_address_with_a_suffix_is_still_an_address():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]

    for offered in ("Agent 9th", "Agent 9.", "Agent 9 (old)", "agent-9th", "Agent  \u2153"):
        said = f'"{normalise_name(offered)}" {SPOKEN_FOR}'
        assert name_problem(offered, agent, world_state) == said, offered
    for offered in ("7th", "Tally 2", "Agent Ash", "Ninth"):
        assert name_problem(offered, agent, world_state) is None, offered


@pytest.mark.parametrize("offered", [":", "…", "!!!", "---", "  .  "])
def test_a_name_with_no_letter_or_number_needs_a_word(offered):
    _config, _grid, world_state = _world()

    assert (
        name_problem(offered, world_state.agents[0], world_state) == "A name needs a word or more."
    )
    assert name_problem("Tally", world_state.agents[0], world_state) is None
    assert name_problem("7th", world_state.agents[0], world_state) is None
    assert name_problem("Rowan of the North", world_state.agents[0], world_state) is None


def test_the_number_is_immutable_and_still_addresses_the_agent():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [_naming_call("Ash")])
    agent, other = world_state.agents[0], world_state.agents[1]
    agent.position, other.position = Position(4, 4), Position(4, 5)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.id == 0 and agent.name == "Ash"
    word = Action(type=ActionType.COMMUNICATE, message="Still you", target_agent_id=agent.id)
    assert loop._execute_communicate(other, word, world_state) == ""


# --- Seen by others --------------------------------------------------------------------


def test_another_agent_sees_the_name_where_it_perceives_the_agent():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    agent, named = world_state.agents[0], world_state.agents[1]
    agent.position, named.position = Position(4, 4), Position(4, 5)
    named.name = "Ash"
    agent.agents_in_perception = {1}
    agent.relationships[1] = RelationshipRecord(interaction_count=3, last_interaction_tick=2)

    prompt = _step_prompt(loop, agent, world, world_state)

    assert "Agent 1 (calls itself Ash) at [4, 5] (distance 1)" in prompt
    assert "Agent 1 (calls itself Ash): 3 past interactions (neutral), last met tick 2" in prompt
    # Its own line is about itself only
    assert _naming(prompt) == [
        "You are Agent 0. Others know you by this number, and it stands on everything you build."
    ]


def test_another_agent_sees_the_name_where_it_hears_from_the_agent():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    speaker, hearer = world_state.agents[0], world_state.agents[1]
    speaker.position, hearer.position = Position(4, 4), Position(4, 5)
    speaker.name = "Ash"

    loop._deliver_message(speaker, hearer, "The spring is north", world_state)

    assert any(
        m.summary == "Communicated with Agent 0 (calls itself Ash): The spring is north"
        for m in hearer.memories
    )
    (received,) = [e for e in world_state.events_this_tick if e.type == EventType.RECEIVED_MESSAGE]
    assert received.data["sender_name"] == "Ash"
    context = loop._build_context(hearer, [received], world, world_state)
    assert "sender_name" in loop._build_agentic_prompt(hearer, context, 0, tools=False)


def test_a_message_from_a_nameless_agent_is_shown_as_before():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    speaker, hearer = world_state.agents[0], world_state.agents[1]
    speaker.position, hearer.position = Position(4, 4), Position(4, 5)

    loop._deliver_message(speaker, hearer, "The spring is north", world_state)

    (received,) = [e for e in world_state.events_this_tick if e.type == EventType.RECEIVED_MESSAGE]
    assert received.data == {"sender_id": 0, "content": "The spring is north"}
    context = loop._build_context(hearer, [received], world, world_state)
    assert "sender_name" not in loop._build_agentic_prompt(hearer, context, 0, tools=False)
    assert MemoryStore([], 100).record_event(received).summary == (
        "Received message from Agent 0: The spring is north"
    )


def test_the_memory_of_an_event_carries_the_name_when_there_is_one():
    said = Event(
        type=EventType.RECEIVED_MESSAGE,
        tick=1,
        agent_id=1,
        data={"sender_id": 0, "sender_name": "Ash", "content": "Still water"},
    )

    assert MemoryStore([], 100).record_event(said).summary == (
        "Received message from Agent 0 (calls itself Ash): Still water"
    )


def test_the_observation_after_an_action_names_a_named_agent_nearby():
    config, world, world_state = _world()
    loop = _loop(config, world_state, [])
    agent, named = world_state.agents[0], world_state.agents[1]
    agent.position, named.position = Position(4, 4), Position(4, 5)
    named.name = "Ash"
    agent.agents_in_perception = {1}

    seen = loop._observe(
        agent, Action(type=ActionType.GATHER, resource_type="water"), world, world_state
    )

    assert "Nearby agents: Agent 1 (calls itself Ash) at [4, 5]" in seen


def test_the_records_that_name_an_agent_by_number_keep_their_wording():
    config, _grid, world_state = _world()
    loop = _loop(config, world_state, [])
    teacher, learner = world_state.agents[0], world_state.agents[1]
    teacher.position, learner.position = Position(4, 4), Position(4, 5)
    teacher.name = "Ash"
    teacher.specialisations = ["gathering"]
    teacher.activity_counts = {"gathering": 60}
    learner.activity_counts = {"gathering": 10}

    loop._deliver_message(teacher, learner, "Watch how I move", world_state)
    loop._deliver_message(learner, teacher, "I will try", world_state)

    assert any(m.summary == "Learned gathering from Agent 0" for m in learner.memories)
    # And the one who has no name is remembered as before
    assert any(m.summary == "Communicated with Agent 1: I will try" for m in teacher.memories)


# --- Served ----------------------------------------------------------------------------


def test_the_summary_and_detail_of_the_api_carry_the_name():
    _config, _grid, world_state = _world()
    agent = world_state.agents[0]
    assert agent_to_summary(agent).name is None and agent_to_detail(agent).name is None

    agent.name = "Ash"

    assert agent_to_summary(agent).name == "Ash"
    assert agent_to_detail(agent).name == "Ash"


def test_the_api_carries_the_offered_name_on_an_action():
    offered = Action(type=ActionType.NAME_SELF, self_name="Ash")

    assert action_to_schema(offered).self_name == "Ash"


def test_a_fresh_agent_is_nameless():
    _config, _grid, world_state = _world()

    assert all(agent.name is None for agent in world_state.agents.values())
