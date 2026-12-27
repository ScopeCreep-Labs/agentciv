"""Tests for agents that decide by calling tools.

A stand-in backend answers each decision request from a script, so the turn
loop, the tools and the reading of calls are exercised on the real code.
"""

import asyncio
import json
from types import SimpleNamespace
from typing import ClassVar

import pytest

from src.agents.agentic_loop import _DIRECTION_MAP, AgenticLoop
from src.agents.llm import Decision, LLMClient, ToolCall, make_llm_client
from src.agents.tool_calls import DIRECTIONS, actions_from_calls, tool_definitions
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import (
    ActionType,
    BusEventType,
    DiscoveredRecipe,
    EventBus,
    Position,
    Resource,
    Structure,
    StructureType,
    TerrainType,
)

PLACEHOLDER = "I will wait and observe."
TOOLS = {
    "set_goal",
    "update_plan",
    "reflect",
    "name_self",
    "gather",
    "move",
    "build",
    "consume",
    "store",
    "give",
    "communicate",
    "read_marker",
    "repair",
    "wait",
    "compose",
    "propose_innovation",
    "propose_rule",
    "accept_rule",
    "ignore_rule",
}


def call(name, error=None, raw=None, **arguments):
    """A tool call: readable, unless `error` says why it is not."""
    return ToolCall(
        name=name,
        arguments=None if error else arguments,
        raw=raw if raw is not None else json.dumps(arguments),
        error=error,
    )


def unreadable(name, raw):
    return ToolCall(name=name, arguments=None, raw=raw, error="its arguments were not valid JSON")


class _Decides(LLMClient):
    """A backend with tool calling on that answers from a script, one reply per request.

    A plain string in the script is a reply of words with no call.
    """

    def __init__(self, replies=()):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)
        self.requests = []

    async def decide(self, prompt, tools=None):
        self.requests.append((prompt, tools))
        reply = self.replies.pop(0) if self.replies else Decision("", [])
        return reply if isinstance(reply, Decision) else Decision(reply, [])


class _Words(LLMClient):
    """A model without tool calling that answers from a script of words."""

    def __init__(self, replies=()):
        super().__init__(SimulationConfig())
        self.replies = list(replies)
        self.requests = []

    async def call_llm(self, prompt):
        self.requests.append(prompt)
        return self.replies.pop(0) if self.replies else ""


def _world(replies=(), steps=1):
    config = SimulationConfig(
        initial_agent_count=4,
        grid_width=9,
        grid_height=9,
        max_steps_per_agentic_turn=steps,
    )
    world, world_state = generate_world(config)
    backend = _Decides(replies)
    bus = EventBus()
    loop = AgenticLoop(config, backend, bus)
    loop.world_state = world_state
    agent = world_state.agents[0]
    agent.position = Position(4, 4)
    for x in range(3, 6):
        for y in range(3, 6):
            world.get_tile(x, y).terrain = TerrainType.PLAIN
    return loop, backend, bus, world, world_state, agent


def _water_on_home_tile(world):
    world.get_tile(4, 4).resources["water"] = Resource("water", 1.0, 1.0, 0.05)


def _run(loop, bus, world, world_state, agent):
    asyncio.run(loop.run_turn(agent, [], world, world_state))
    events = bus.get_log()
    actions = [e.data["action"] for e in events if e.type == BusEventType.ACTION_TAKEN]
    observations = [e.data["observation"] for e in events if e.type == BusEventType.OBSERVATION]
    return actions, observations, events


# --- The decision ------------------------------------------------------------------


def test_a_goal_call_and_an_action_call_are_both_carried_out():
    loop, backend, bus, world, world_state, agent = _world(
        [
            Decision(
                "Taking stock.",
                [call("set_goal", goal="Stockpile resources"), call("gather", resource="water")],
            ),
        ]
    )
    _water_on_home_tile(world)

    actions, _, events = _run(loop, bus, world, world_state, agent)

    assert "Stockpile resources" in agent.goals
    assert [e.data["goal"] for e in events if e.type == BusEventType.GOAL_SET] == [
        "Stockpile resources"
    ]
    assert actions == ["gather"]
    assert agent.inventory == ["water"]
    offered = {tool["function"]["name"] for tool in backend.requests[0][1]}
    assert {"set_goal", "gather"} <= offered


def test_prose_about_a_goal_sets_no_goal():
    loop, _, bus, world, world_state, agent = _world(
        [
            Decision("My goal: find water. I will gather it.", [call("gather", resource="water")]),
        ]
    )
    _water_on_home_tile(world)
    goals_before = list(agent.goals)

    actions, _, events = _run(loop, bus, world, world_state, agent)

    assert agent.goals == goals_before
    assert not [e for e in events if e.type == BusEventType.GOAL_SET]
    assert actions == ["gather"]


def test_only_a_goal_call_costs_a_step_and_the_next_step_asks_again():
    loop, backend, bus, world, world_state, agent = _world(
        [
            Decision("", [call("set_goal", goal="Stockpile resources")]),
            Decision("", [call("gather", resource="water")]),
        ],
        steps=2,
    )
    _water_on_home_tile(world)

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert "Stockpile resources" in agent.goals
    assert actions == ["gather"]
    assert len(backend.requests) == 2


def test_a_plan_call_replaces_the_plan():
    loop, _, bus, world, world_state, agent = _world(
        [
            Decision(
                "",
                [
                    call("update_plan", steps=["Gather water", "Build shelter"]),
                    call("move", direction="north"),
                ],
            ),
        ]
    )

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert agent.plan == ["Gather water", "Build shelter"]
    assert actions == ["move"]
    assert agent.position == Position(4, 3)


def test_several_action_calls_take_the_first_and_say_so():
    loop, _, bus, world, world_state, agent = _world(
        [
            Decision(
                "",
                [
                    call("update_plan", steps=["Look around"]),
                    call("move", direction="north"),
                    call("communicate", message="Hello"),
                ],
            ),
        ]
    )

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["move"]
    assert agent.position == Position(4, 3)
    assert world_state.messages_this_tick == []
    assert (
        "You also called communicate; one step is one action, so it was not done."
        in observations[0]
    )


def test_a_reply_of_words_with_no_call_is_read_as_text():
    loop, _, bus, world, world_state, agent = _world(["I gather water from my tile."])
    _water_on_home_tile(world)

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["gather"]
    assert agent.inventory == ["water"]


def test_words_set_no_goal_or_plan_even_with_no_call():
    # A model that rambles instead of calling can still have its action read
    # from its words. Nothing else.
    loop, _, bus, world, world_state, agent = _world(
        ["My goal: find water. UPDATE_PLAN: gather, build. I gather water now."]
    )
    _water_on_home_tile(world)
    plan_before = list(agent.plan)

    actions, _, events = _run(loop, bus, world, world_state, agent)

    assert actions == ["gather"]
    assert [
        e.type for e in events if e.type in (BusEventType.GOAL_SET, BusEventType.PLAN_UPDATED)
    ] == []
    assert agent.plan == plan_before


def test_words_never_end_the_turn_either():
    words = "That is all I have to do. Done."
    loop, backend, bus, world, world_state, agent = _world([words], steps=2)

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    # Nothing was read from the words, so the next step asked again; its
    # empty reply is the one wait
    assert len(backend.requests) == 2
    assert actions == ["wait"]

    # The same words end the turn for a model without tools, as they always did
    config = SimulationConfig(
        initial_agent_count=4, grid_width=9, grid_height=9, max_steps_per_agentic_turn=2
    )
    world, world_state = generate_world(config)
    backend = _Words([words])
    bus = EventBus()
    loop = AgenticLoop(config, backend, bus)
    loop.world_state = world_state

    actions, _, _ = _run(loop, bus, world, world_state, world_state.agents[0])

    assert len(backend.requests) == 1
    assert actions == []


UNREADABLE = [
    pytest.param(
        call("fly", direction="north"), "which is not an action you can take", id="unknown tool"
    ),
    pytest.param(
        unreadable("gather", "{not json"), "could not be understood", id="unreadable arguments"
    ),
    pytest.param(
        call("gather", resource="gold"), "no resource called 'gold'", id="no such resource"
    ),
    pytest.param(
        call("build", structure="palace"), "no such thing to build", id="no such structure"
    ),
    pytest.param(call("move"), "move needs one of", id="move with nowhere to go"),
    pytest.param(
        call("move", direction="sideways"), "no direction called 'sideways'", id="no such direction"
    ),
    pytest.param(
        call("move", direction="north", toward_agent_id=1), "move needs one of", id="move two ways"
    ),
    pytest.param(
        call("move", toward_agent_id=99), "There is no Agent 99", id="nobody to move toward"
    ),
    pytest.param(call("give", resource="water"), "give needs", id="give without a recipient"),
    pytest.param(call("communicate"), "communicate needs a message", id="talk without words"),
    pytest.param(call("set_goal", goal="   "), "set_goal needs", id="goal without words"),
    pytest.param(call("accept_rule", rule_id="two"), "rule number", id="rule that is not a number"),
    pytest.param(
        call("move", toward_agent_id=True),
        "id as a number",
        id="an agent id that is true or false",
    ),
    pytest.param(call("move", toward_agent_id="1"), "id as a number", id="an agent id in words"),
    pytest.param(
        call("communicate", message="Where is water?", to_agent_id="2"),
        "id as a number",
        id="a recipient id in words",
    ),
    pytest.param(
        call("communicate", message="Where is water?", to_agent_id=2.0),
        "id as a number",
        id="a recipient id that is not whole",
    ),
]


@pytest.mark.parametrize("bad, told", UNREADABLE)
def test_a_call_that_cannot_be_carried_out_is_reported_and_not_done(bad, told):
    loop, _, bus, world, world_state, agent = _world([Decision("", [bad])])
    _water_on_home_tile(world)
    agent.inventory = []
    before = agent.position

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["wait"]
    assert told in observations[0]
    assert agent.position == before
    assert agent.inventory == []
    assert agent.activity_counts == {}
    assert world_state.messages_this_tick == []


def test_an_unknown_structure_is_reported_with_what_can_be_built():
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [call("build", structure="palace")])]
    )
    world_state.discovered_recipes.append(
        DiscoveredRecipe(
            inputs=["material"],
            output_name="Rain Catcher",
            output_description="Collects water from the air",
            discovered_by=0,
            discovered_tick=0,
        )
    )

    _, observations, _ = _run(loop, bus, world, world_state, agent)

    assert "You tried to build palace but there is no such thing to build here." in observations[0]
    assert (
        "You can build: shelter, storage, marker, path, rain_catcher, rain catcher."
        in observations[0]
    )


def test_move_toward_an_agent_or_a_tile_takes_one_step():
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [call("move", toward_agent_id=1)])]
    )
    world_state.agents[1].position = Position(7, 6)

    _run(loop, bus, world, world_state, agent)

    assert agent.position == Position(5, 5)

    loop, _, bus, world, world_state, agent = _world([Decision("", [call("move", to=[2, 8])])])

    _run(loop, bus, world, world_state, agent)

    assert agent.position == Position(3, 5)


def test_build_accepts_a_base_structure_or_a_discovered_recipe():
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [call("build", structure="Shelter")])]
    )
    agent.inventory = ["water", "material"]

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["build"]
    assert [s.structure_type.value for s in world.get_tile(4, 4).structures] == ["shelter"]

    # A structure this world has discovered, written the way its name is spoken
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [call("build", structure="rain catcher")])]
    )
    agent.inventory = ["material", "material"]
    world_state.discovered_recipes.append(
        DiscoveredRecipe(
            inputs=["material", "material"],
            output_name="Rain Catcher",
            output_description="Collects water from the air",
            discovered_by=0,
            discovered_tick=0,
            effect_type="boost_regeneration",
        )
    )

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["build"]
    assert "no such thing to build" not in observations[0]
    assert [s.custom_name for s in world.get_tile(4, 4).structures] == ["Rain Catcher"]
    assert agent.inventory == []


def test_a_goal_that_cannot_be_set_is_reported():
    # Alone, it is the step: a wait that says why
    loop, _, bus, world, world_state, agent = _world([Decision("", [call("set_goal", goal="   ")])])
    goals_before = list(agent.goals)

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["wait"]
    assert "set_goal needs the words of the goal." in observations[0]
    assert agent.goals == goals_before

    # Alongside an action, the action is taken and the reason rides along
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [unreadable("set_goal", "{oops"), call("wait")])]
    )

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["wait"]
    assert (
        "Your set_goal call changed nothing: Your call to set_goal could not be "
        "understood: its arguments were not valid JSON."
    ) in observations[0]


def test_the_reasoning_event_carries_the_words_of_the_reply():
    loop, _, bus, world, world_state, agent = _world([Decision("Taking stock.", [call("wait")])])

    _, _, events = _run(loop, bus, world, world_state, agent)

    assert [e.data["response"] for e in events if e.type == BusEventType.REASONING_STEP] == [
        "Taking stock."
    ]


def test_a_backend_that_cannot_be_reached_at_a_later_step_ends_the_turn():
    loop, backend, bus, world, world_state, agent = _world(
        [
            Decision("", [call("gather", resource="water")]),
            Decision(text=PLACEHOLDER, calls=[], fallback=True),
        ],
        steps=3,
    )
    _water_on_home_tile(world)

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["gather"]
    assert len(backend.requests) == 2


def test_an_empty_reply_at_a_later_step_ends_the_turn(monkeypatch):
    # End to end through the real client: the model calls a tool, then sends
    # back nothing at all
    replies = [_reply("", ("gather", '{"resource": "water"}')), _reply("", finish="stop")]

    async def create(self, **kwargs):
        _FakeOpenAI.requests.append(kwargs)
        return replies.pop(0)

    monkeypatch.setattr("openai.AsyncOpenAI", _FakeOpenAI)
    monkeypatch.setattr(_FakeOpenAI, "create", create)
    _FakeOpenAI.requests = []
    client = LLMClient(SimulationConfig(model_provider="local", llm_tool_calling=True))
    config = SimulationConfig(
        initial_agent_count=4, grid_width=9, grid_height=9, max_steps_per_agentic_turn=3
    )
    world, world_state = generate_world(config)
    bus = EventBus()
    loop = AgenticLoop(config, client, bus)
    loop.world_state = world_state
    agent = world_state.agents[0]
    home = world.get_tile(agent.position.x, agent.position.y)
    home.resources["water"] = Resource("water", 1.0, 1.0, 0.05)

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["gather"]
    assert len(_FakeOpenAI.requests) == 2


def test_a_backend_that_cannot_be_reached_at_the_first_step_is_read_as_words():
    loop, _, bus, world, world_state, agent = _world(
        [Decision(text=PLACEHOLDER, calls=[], fallback=True)]
    )

    actions, _, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["wait"]


def test_the_prompt_asks_for_a_tool_call_only_in_tool_mode():
    loop, _, _, world, world_state, agent = _world()
    context = loop._build_context(agent, [], world, world_state)

    with_tools = loop._build_agentic_prompt(agent, context, 0, tools=True)

    # While the agent is nameless, the question also names the call by which it
    # may give itself a name; once named, it does not
    assert with_tools.endswith(
        "to keep a thought for your future self, which does not use your action, and call "
        "name_self, with a name of your own choosing, to give yourself a name, once; it does "
        "not use your action either."
    )
    agent.name = "Ash"
    with_tools = loop._build_agentic_prompt(agent, context, 0, tools=True)
    assert with_tools.endswith(
        "to keep a thought for your future self, which does not use your action."
    )
    assert loop._build_agentic_prompt(agent, context, 0).endswith("What do you do next?")


# --- The tools ---------------------------------------------------------------------


def test_every_action_is_a_tool_and_nothing_else_is():
    tools = tool_definitions()
    names = [tool["function"]["name"] for tool in tools]

    assert len(names) == len(set(names))
    assert set(names) == TOOLS
    for tool in tools:
        assert tool["type"] == "function"
        parameters = tool["function"]["parameters"]
        assert parameters["type"] == "object"
        for name in parameters.get("required", []):
            assert name in parameters["properties"]


def test_the_move_directions_are_the_parsers_directions():
    assert len(DIRECTIONS) == 8
    for name, vector in DIRECTIONS.items():
        assert _DIRECTION_MAP[name] == vector


EVERY_TOOL = [
    pytest.param(call("gather", resource="food"), "GATHER", {"resource_type": "food"}, id="gather"),
    pytest.param(
        call("consume", resource="water"), "CONSUME", {"resource_type": "water"}, id="consume"
    ),
    pytest.param(
        call("store", resource="material"), "STORE", {"resource_type": "material"}, id="store"
    ),
    pytest.param(call("move", direction="southwest"), "MOVE", {"direction": (-1, 1)}, id="move"),
    pytest.param(call("build", structure="Path"), "BUILD", {"structure_type": "path"}, id="build"),
    pytest.param(
        call("build", structure="marker", message="Water east"),
        "BUILD",
        {"structure_type": "marker", "marker_message": "Water east"},
        id="marker with a message",
    ),
    pytest.param(
        call("give", resource="water", to_agent_id=3),
        "GIVE",
        {"resource_type": "water", "target_agent_id": 3},
        id="give",
    ),
    pytest.param(
        call("communicate", message="Hello", to_agent_id=2),
        "COMMUNICATE",
        {"message": "Hello", "target_agent_id": 2},
        id="talk to one",
    ),
    pytest.param(
        call("communicate", message="Hello"),
        "COMMUNICATE",
        {"message": "Hello", "target_agent_id": -1},
        id="talk to everyone nearby",
    ),
    pytest.param(call("read_marker"), "READ_MARKER", {}, id="read_marker"),
    pytest.param(call("repair"), "REPAIR", {}, id="repair"),
    pytest.param(call("wait"), "WAIT", {}, id="wait"),
    pytest.param(
        call("compose", first="Shelter", second="storage"),
        "COMPOSE",
        {"compose_targets": ["shelter", "storage"]},
        id="compose",
    ),
    pytest.param(
        call("propose_innovation", description="A rain catcher"),
        "PROPOSE_INNOVATION",
        {"innovation_description": "A rain catcher"},
        id="propose_innovation",
    ),
    pytest.param(
        call("propose_rule", text="Share water"),
        "PROPOSE_RULE",
        {"rule_text": "Share water"},
        id="propose_rule",
    ),
    pytest.param(call("accept_rule", rule_id=2), "ACCEPT_RULE", {"rule_id": 2}, id="accept_rule"),
    pytest.param(call("ignore_rule", rule_id=0), "IGNORE_RULE", {"rule_id": 0}, id="ignore_rule"),
]


@pytest.mark.parametrize("tool_call, kind, fields", EVERY_TOOL)
def test_each_tool_becomes_the_action_the_text_parser_builds(tool_call, kind, fields):
    _, _, _, _, world_state, agent = _world()

    actions, notes = actions_from_calls([tool_call], agent, world_state, "Why I did it.")

    assert notes == []
    (action,) = actions
    assert action.type == ActionType[kind]
    assert {name: getattr(action, name) for name in fields} == fields
    assert action.problem is None
    assert action.reasoning == "Why I did it."


# --- The client --------------------------------------------------------------------


class _FakeOpenAI:
    """Stands in for the OpenAI client and keeps what it was asked."""

    reply = None
    requests: ClassVar[list] = []

    def __init__(self, **kwargs):
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **kwargs):
        _FakeOpenAI.requests.append(kwargs)
        return _FakeOpenAI.reply


def _reply(content, *calls, finish="tool_calls"):
    def tool_call(name, arguments):
        return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))

    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish,
                message=SimpleNamespace(
                    content=content,
                    tool_calls=[tool_call(name, args) for name, args in calls],
                    reasoning_content=None,
                ),
            )
        ],
        usage=None,
    )


def _client(monkeypatch, reply):
    monkeypatch.setattr("openai.AsyncOpenAI", _FakeOpenAI)
    _FakeOpenAI.reply = reply
    _FakeOpenAI.requests = []
    return LLMClient(SimulationConfig(model_provider="local", llm_tool_calling=True))


def test_the_client_sends_the_tools_and_reads_the_calls_back(monkeypatch):
    client = _client(
        monkeypatch,
        _reply("Taking stock.", ("gather", '{"resource": "water"}'), ("move", "{not json")),
    )

    decision = asyncio.run(client.decide("A prompt.", tool_definitions()))

    sent = _FakeOpenAI.requests[0]
    assert sent["tool_choice"] == "auto"
    assert sent["tools"] == tool_definitions()
    assert sent["messages"] == [{"role": "user", "content": "A prompt."}]
    assert (decision.text, decision.fallback) == ("Taking stock.", False)
    first, second = decision.calls
    assert (first.name, first.arguments, first.error) == ("gather", {"resource": "water"}, None)
    assert (second.name, second.arguments, second.raw) == ("move", None, "{not json")
    assert second.error


def test_a_reply_of_calls_with_no_words_is_not_a_failure(monkeypatch):
    client = _client(monkeypatch, _reply(None, ("wait", "{}")))

    decision = asyncio.run(client.decide("A prompt.", tool_definitions()))

    assert (decision.text, decision.fallback) == ("", False)
    assert decision.calls[0].arguments == {}


def test_without_tools_an_empty_reply_is_still_the_fallback(monkeypatch):
    client = _client(monkeypatch, _reply("", finish="stop"))

    assert asyncio.run(client.call_llm("A prompt.")) == PLACEHOLDER
    assert "tools" not in _FakeOpenAI.requests[0]


def test_a_call_with_no_arguments_to_read_takes_none(monkeypatch):
    client = _client(monkeypatch, _reply("", ("repair", "   ")))

    decision = asyncio.run(client.decide("A prompt.", tool_definitions()))

    assert (decision.calls[0].name, decision.calls[0].arguments) == ("repair", {})
    assert decision.fallback is False


def test_an_empty_reply_with_tools_offered_is_the_fallback_decision(monkeypatch):
    client = _client(monkeypatch, _reply("", finish="stop"))

    decision = asyncio.run(client.decide("A prompt.", tool_definitions()))

    assert decision == Decision(text=PLACEHOLDER, calls=[], fallback=True)


def test_a_backend_that_cannot_be_reached_gives_the_fallback_decision(monkeypatch):
    class _Down:
        def __init__(self, **kwargs):
            raise RuntimeError("connection refused")

    monkeypatch.setattr("openai.AsyncOpenAI", _Down)
    monkeypatch.setattr("src.agents.llm._MAX_RETRIES", 0)
    client = LLMClient(SimulationConfig(model_provider="local", llm_tool_calling=True))

    decision = asyncio.run(client.decide("A prompt.", tool_definitions()))

    assert decision == Decision(text=PLACEHOLDER, calls=[], fallback=True)


# --- The setting -------------------------------------------------------------------


def test_a_backend_inherits_the_setting_and_is_named_when_refused():
    pool = make_llm_client(SimulationConfig(llm_tool_calling=True, llm_backends={"words": {}}))

    assert pool.backends["words"].supports_tools

    with pytest.raises(ValueError, match=r"llm_backends 'words': .*openai or local"):
        make_llm_client(
            SimulationConfig(
                llm_tool_calling=True,
                llm_backends={"words": {"model_provider": "google"}},
            )
        )


def test_a_call_that_needs_no_arguments_is_carried_out():
    loop, _, bus, world, world_state, agent = _world([Decision("", [call("repair")])])
    tile = world.get_tile(4, 4)
    shelter = Structure(
        structure_type=StructureType.SHELTER,
        builder_id=agent.id,
        built_tick=0,
    )
    shelter.health = 0.5
    tile.structures.append(shelter)
    agent.inventory = ["material"]

    actions, observations, _ = _run(loop, bus, world, world_state, agent)

    assert actions == ["repair"]
    assert "could not be understood" not in observations[0]
    assert agent.inventory == []
    assert tile.structures[0].health > 0.5


def test_a_reply_that_only_calls_is_its_own_reason():
    loop, _, bus, world, world_state, agent = _world(
        [Decision("", [call("gather", resource="water")])]
    )
    _water_on_home_tile(world)

    _, _, events = _run(loop, bus, world, world_state, agent)

    assert [e.data["response"] for e in events if e.type == BusEventType.REASONING_STEP] == [
        "gather(resource='water')"
    ]
    assert [m.summary for m in agent.memories if m.summary.startswith("Step 0")] == [
        "Step 0: gather(resource='water')"
    ]


def test_tool_calling_is_off_unless_turned_on_and_a_backend_may_differ():
    assert not LLMClient(SimulationConfig()).supports_tools

    pool = make_llm_client(
        SimulationConfig(
            llm_tool_calling=True,
            llm_backends={"words": {"model_name": "m", "llm_tool_calling": False}},
        )
    )

    assert pool.default.supports_tools
    assert not pool.backends["words"].supports_tools


def test_tool_calling_needs_an_openai_compatible_provider():
    with pytest.raises(ValueError, match="openai or local"):
        LLMClient(SimulationConfig(model_provider="anthropic", llm_tool_calling=True))
    with pytest.raises(ValueError, match="openai or local"):
        make_llm_client(
            SimulationConfig(
                llm_backends={"words": {"model_provider": "google", "llm_tool_calling": True}},
            )
        )
