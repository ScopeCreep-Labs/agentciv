"""Tests that an agent is called an agent, wherever an agent is spoken about."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from src.agents.agentic_loop import AgenticLoop, _agents
from src.agents.llm import LLMClient, ToolCall
from src.agents.memory import MemoryStore
from src.agents.tool_calls import actions_from_calls, describe_calls, tool_definitions
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import Action, ActionType, EventBus, Position

ROOT = Path(__file__).resolve().parents[1]

# Files that hold words written for a person or a model. The examples' pages are
# named one by one, since the viewer's build lands beside them and is not written.
WRITTEN = [
    ("", "*.md"),  # the repository's own pages
    ("src", "*.py"),
    ("scripts", "*.py"),
    ("docs", "*.md"),
    ("examples", "*.md"),
    ("examples", "article.html"),
    ("src/frontend/src", "*.ts"),
    ("src/frontend/src", "*.tsx"),
]

THE_WORD = re.compile(r"\bentit(?:y|ies)\b", re.IGNORECASE)
# The word at the start of a name, as in to_entity_id or entityId. "identity"
# does not match: the word boundary is missing.
IN_A_NAME = re.compile(r"\bentit(?:y|ies)(?=[_A-Z0-9])", re.IGNORECASE)

# The only lines that may keep the word are those that read it, or name a file
# by it, and never those that write it for a reader. Each entry is an exact
# piece of such a line. Interview transcripts are kept as entity_NN.json.
KEPT = (
    "(?:entity|agent)",  # the reply parser accepts either spelling
    '"to_entity_id": "to_agent_id"',  # an earlier tool argument, read as an alias
    '"toward_entity_id": "toward_agent_id"',
    r'r"(\d+)\s+entities"',  # the natural-language config reader's synonym
    'context_hints.append(f"Entity {other.id}")',  # memories written before the rename
)

# What an agent said, as a page of the viewer records it: the value of a quote
# property, or words inside single quotation marks within a narration. The
# closing mark is followed by space, the end of the line or a mark of
# punctuation, so that an apostrophe in a word (wasn't, What's) never closes a
# quotation.
UTTERANCE_VALUE = re.compile(r'\b(?:quote|inventorQuote|text)(:\s*)("(?:[^"\\]|\\.)*")')
INNER_QUOTE = re.compile(r"(?<!\w)'(?!\s)[^']*(?<=\S)'(?=$|[\s.,;:!?)\]}])")


def _files(folder, pattern):
    base = ROOT / folder
    if not base.is_dir():
        return []
    found = base.glob(pattern) if folder == "" else base.rglob(pattern)
    return sorted(path for path in found if "node_modules" not in path.parts)


def _kept(line):
    if any(piece in line for piece in KEPT):
        return True
    return "entity_" in line and ".json" in line


def _without_what_was_said(line):
    return INNER_QUOTE.sub("", UTTERANCE_VALUE.sub(r"\1", line))


def test_no_words_written_for_a_person_or_a_model_call_an_agent_an_entity():
    offenders = []
    for folder, pattern in WRITTEN:
        for path in _files(folder, pattern):
            on_a_page = "frontend" in path.parts
            lines = path.read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines, start=1):
                if _kept(line):
                    continue
                if on_a_page:
                    line = _without_what_was_said(line)
                if THE_WORD.search(line) or IN_A_NAME.search(line):
                    offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:80]}")

    assert offenders == []


def test_the_guard_reads_the_pages_it_names():
    # A guard that opened nothing would pass on anything
    read = {
        str(path.relative_to(ROOT))
        for folder, pattern in WRITTEN
        for path in _files(folder, pattern)
    }

    assert "README.md" in read
    assert "FUTURE_DIRECTIONS.md" in read
    assert "examples/replay/README.md" in read
    assert "examples/replay/article.html" in read
    assert "src/agents/agentic_loop.py" in read
    assert "scripts/interview_agents.py" in read


# --- Tools -------------------------------------------------------------------------


def test_the_tools_offer_no_name_that_says_entity():
    definitions = tool_definitions()

    offered = json.dumps(definitions)
    assert not THE_WORD.search(offered) and not IN_A_NAME.search(offered)
    by_name = {tool["function"]["name"]: tool["function"]["parameters"] for tool in definitions}
    assert by_name["give"]["required"] == ["resource", "to_agent_id"]
    assert "toward_agent_id" in by_name["move"]["properties"]


def _world():
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    world_state.agents[0].position = Position(4, 4)
    world_state.agents[2].position = Position(6, 4)
    return loop, world, world_state


def _read(loop, world_state, name, **arguments):
    call = ToolCall(name=name, arguments=arguments, raw=json.dumps(arguments), error=None)
    actions, notes = actions_from_calls([call], world_state.agents[0], world_state)
    assert notes == []
    (action,) = actions
    return (
        action.type,
        action.resource_type,
        action.target_agent_id,
        action.message,
        action.direction,
    )


@pytest.mark.parametrize(
    "name, current, earlier, expected",
    [
        (
            "give",
            {"resource": "water", "to_agent_id": 2},
            {"resource": "water", "to_entity_id": 2},
            (ActionType.GIVE, "water", 2, None, None),
        ),
        (
            "communicate",
            {"message": "Hello", "to_agent_id": 2},
            {"message": "Hello", "to_entity_id": 2},
            (ActionType.COMMUNICATE, None, 2, "Hello", None),
        ),
        (
            "move",
            {"toward_agent_id": 2},
            {"toward_entity_id": 2},
            (ActionType.MOVE, None, None, None, (1, 0)),
        ),
    ],
)
def test_a_call_made_with_an_earlier_argument_name_is_read_as_the_same_call(
    name, current, earlier, expected
):
    loop, _grid, world_state = _world()

    under_current = _read(loop, world_state, name, **current)
    under_earlier = _read(loop, world_state, name, **earlier)

    assert under_current == expected
    assert under_earlier == expected


def test_a_call_that_carries_both_names_is_read_by_the_name_in_use():
    loop, _grid, world_state = _world()

    for arguments in (
        {"resource": "water", "to_entity_id": 3, "to_agent_id": 2},
        {"resource": "water", "to_agent_id": 2, "to_entity_id": 3},
    ):
        assert _read(loop, world_state, "give", **arguments) == (
            ActionType.GIVE,
            "water",
            2,
            None,
            None,
        )
    # For a move the two names come to one argument, so there is still one way to move
    for arguments in (
        {"toward_entity_id": 3, "toward_agent_id": 2},
        {"toward_agent_id": 2, "toward_entity_id": 3},
    ):
        assert _read(loop, world_state, "move", **arguments) == (
            ActionType.MOVE,
            None,
            None,
            None,
            (1, 0),
        )


def test_a_wordless_reply_is_described_by_the_names_in_use():
    call = ToolCall(
        name="give",
        arguments={"resource": "water", "to_entity_id": 2},
        raw="{}",
        error=None,
    )

    assert describe_calls([call]) == "give(resource='water', to_agent_id=2)"


# --- Prose --------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["Agent", "agent", "entity", "Entity"])
def test_words_that_name_an_agent_in_a_reply_are_read_whichever_they_are(word):
    loop, _grid, world_state = _world()
    agent = world_state.agents[0]

    def read(line):
        actions = loop._parse_agentic_response(line, agent, world_state)
        (action,) = actions
        return action

    # A quoted message, in each of the shapes a reply takes
    said = read(f'Tell {word} 2 "I found water"')
    assert (said.type, said.message, said.target_agent_id) == (
        ActionType.COMMUNICATE,
        "I found water",
        2,
    )
    assert read(f'{word} 2: "I am coming over"').target_agent_id == 2
    assert read(f'COMMUNICATE "I found water" to {word} 2').target_agent_id == 2
    # Without a colon, this shape is read by one pattern alone
    assert read(f'Say to {word} 2 "I need help"').message == "I need help"
    # Unquoted
    assert read(f"say hello to {word} 2").message == "hello"
    given = read(f"give water to {word} 2")
    assert (given.type, given.resource_type, given.target_agent_id) == (
        ActionType.GIVE,
        "water",
        2,
    )
    assert read(f"move toward {word} 2").direction == (1, 0)


def test_agents_are_named_by_their_own_number_in_prose():
    assert _agents([4]) == "Agent 4"
    assert _agents([1, 2]) == "Agents 1 and 2"
    assert _agents([1, 2, 3]) == "Agents 1, 2 and 3"
    assert _agents([]) == "Nobody"


def test_the_prompt_names_agents():
    loop, world, world_state = _world()
    world_state.agents[1].position = Position(4, 5)
    agent = world_state.agents[0]
    context = loop._build_context(agent, [], world, world_state)

    prompt = loop._build_agentic_prompt(agent, context, 0, tools=True)

    assert "You exist in a world alongside other agents like you." in prompt
    assert "- Nearby agents:" in prompt
    assert "Agent 1 at [4, 5]" in prompt
    assert "Agent 2 at [6, 4]" in prompt
    assert not THE_WORD.search(prompt) and not IN_A_NAME.search(prompt)

    proposal = Action(type=ActionType.PROPOSE_RULE, rule_text="Share water")
    asyncio.run(loop._execute_action(agent, proposal, world, world_state))
    context = loop._build_context(world_state.agents[3], [], world, world_state)

    assert context["rules"] == [
        (
            'Rule #0: "Share water" (proposed by Agent 0, 1 of 4 agents have accepted it, '
            "needs 2 more to establish. BENEFIT IF ESTABLISHED: "
            f"{SimulationConfig().rule_need_depletion_reduction:.0%} slower need depletion "
            "for ALL agents. Use ACCEPT_RULE #0 to vote yes)"
        )
    ]


# --- Saved states -----------------------------------------------------------------


def test_a_memory_written_before_the_rename_is_still_recalled_by_a_nearby_agent(
    monkeypatch,
):
    loop, world, world_state = _world()
    world_state.agents[1].position = Position(4, 5)
    asked = {}
    original = MemoryStore.get_summary

    def capture(self, max_entries, context_hints):
        asked["hints"] = list(context_hints)
        return original(self, max_entries, context_hints)

    monkeypatch.setattr(MemoryStore, "get_summary", capture)

    loop._build_context(world_state.agents[0], [], world, world_state)

    # Agent 1 is nearby: its memory is recalled under either way of naming it
    assert "Agent 1" in asked["hints"]
    assert "Entity 1" in asked["hints"]
