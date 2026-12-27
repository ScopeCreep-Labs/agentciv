"""Tests for what an agent is told when an action does not happen as written."""

import asyncio

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import LLMClient
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import (
    Action,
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
INVENTION = "a rain catcher that collects water from the air"
ACCEPTED = (
    "NAME: Rain Catcher\nEFFECT: Collects water from the air.\n"
    "EFFECT_TYPE: boost_regeneration\nRECIPE: material, material"
)


class _Replies(LLMClient):
    """A model that always gives the same answer and keeps what it was asked."""

    def __init__(self, reply: str):
        super().__init__(SimulationConfig())
        self.reply = reply
        self.prompts: list[str] = []

    async def call_llm(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


class _MustNotBeAsked(LLMClient):
    def __init__(self):
        super().__init__(SimulationConfig())

    async def call_llm(self, prompt: str) -> str:
        raise AssertionError("the model was asked although the outcome needs no model")


def _world(agent_count: int = 3):
    config = SimulationConfig(
        initial_agent_count=agent_count,
        grid_width=9,
        grid_height=9,
        max_steps_per_agentic_turn=1,
    )
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, _MustNotBeAsked(), EventBus())
    loop.world_state = world_state
    return loop, world, world_state


def _act(loop, agent, world, world_state, action):
    """Run one action and return what the agent is told afterwards."""
    feedback, _ = asyncio.run(loop._execute_action(agent, action, world, world_state))
    return loop._observe(agent, action, world, world_state, feedback)


# --- Talking ---------------------------------------------------------------


def _speaker_and_listener_apart(distance: int):
    loop, world, world_state = _world()
    speaker, listener = world_state.agents[0], world_state.agents[1]
    speaker.position = Position(4, 4)
    listener.position = Position(4, 4 + distance)
    return loop, world, world_state, speaker


def test_talking_to_an_entity_out_of_earshot_sends_nothing_and_says_so():
    loop, world, world_state, speaker = _speaker_and_listener_apart(3)  # a voice carries 2
    action = Action(type=ActionType.COMMUNICATE, message="Hello", target_agent_id=1)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith(
        "Entity 1 is out of earshot (3 tiles away; your voice carries 2). "
        "Nothing was sent. Move closer first."
    )
    assert world_state.messages_this_tick == []


def test_talking_to_an_entity_that_does_not_exist_sends_nothing():
    loop, world, world_state, speaker = _speaker_and_listener_apart(1)
    action = Action(type=ActionType.COMMUNICATE, message="Hello", target_agent_id=7)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith("Entity 7 does not exist. Nothing was sent.")
    assert world_state.messages_this_tick == []


def test_a_broadcast_nobody_hears_says_so():
    loop, world, world_state, speaker = _speaker_and_listener_apart(3)
    for other in world_state.agents.values():
        if other is not speaker:
            other.position = Position(8, 8)  # 4 tiles from the speaker at (4, 4)
    action = Action(type=ActionType.COMMUNICATE, message="Hello", target_agent_id=-1)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith(
        "Nobody is within earshot (your voice carries 2 tiles). Nothing was sent."
    )
    assert world_state.messages_this_tick == []


def test_a_heard_message_is_quoted_with_who_heard_it():
    loop, world, world_state, speaker = _speaker_and_listener_apart(2)
    action = Action(type=ActionType.COMMUNICATE, message="Hello", target_agent_id=1)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith('You told Entity 1: "Hello".')
    assert [message.receiver_id for message in world_state.messages_this_tick] == [1]


def test_a_heard_broadcast_names_everyone_who_heard():
    loop, world, world_state, speaker = _speaker_and_listener_apart(2)
    world_state.agents[2].position = Position(4, 5)
    action = Action(type=ActionType.COMMUNICATE, message="Hello", target_agent_id=-1)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith('You said: "Hello". Entities 1 and 2 heard you.')
    assert len(world_state.messages_this_tick) == 2


# --- Collective rules ------------------------------------------------------


def _propose(loop, world, world_state, text="Share water"):
    return _act(
        loop,
        world_state.agents[0],
        world,
        world_state,
        Action(type=ActionType.PROPOSE_RULE, rule_text=text),
    )


def test_proposing_a_rule_reports_its_number():
    loop, world, world_state = _world()
    observation = _propose(loop, world, world_state)
    assert observation.startswith(
        'You proposed a rule: "Share water". It is rule #0. '
        "Others can ACCEPT_RULE #0 or IGNORE_RULE #0."
    )


def test_voting_on_an_unknown_rule_lists_the_rules_that_exist():
    loop, world, world_state = _world()
    vote = Action(type=ActionType.ACCEPT_RULE, rule_id=5)
    observation = _act(loop, world_state.agents[1], world, world_state, vote)
    assert observation.startswith("There is no rule #5. No rules have been proposed yet.")

    _propose(loop, world, world_state)
    observation = _act(loop, world_state.agents[1], world, world_state, vote)
    assert observation.startswith('There is no rule #5. Rules that exist: #0 "Share water".')
    assert len(world_state.collective_rules) == 1


def test_accepting_a_rule_quotes_it_counts_adoption_and_notes_the_norm():
    loop, world, world_state = _world()
    _propose(loop, world, world_state)
    vote = Action(type=ActionType.ACCEPT_RULE, rule_id=0)
    observation = _act(loop, world_state.agents[1], world, world_state, vote)
    assert observation.startswith(
        'You accepted rule #0: "Share water". 2 of 3 entities have accepted it. '
        "It is now an established norm."
    )
    assert world_state.collective_rules[0].established is True


def test_repeating_a_vote_changes_nothing_and_says_so():
    loop, world, world_state = _world()
    _propose(loop, world, world_state)
    rule = world_state.collective_rules[0]

    observation = _act(
        loop,
        world_state.agents[0],
        world,
        world_state,
        Action(type=ActionType.ACCEPT_RULE, rule_id=0),
    )
    assert observation.startswith("You had already accepted rule #0.")

    observation = _act(
        loop,
        world_state.agents[1],
        world,
        world_state,
        Action(type=ActionType.IGNORE_RULE, rule_id=0),
    )
    assert observation.startswith("You ignored rule #0.")

    observation = _act(
        loop,
        world_state.agents[1],
        world,
        world_state,
        Action(type=ActionType.IGNORE_RULE, rule_id=0),
    )
    assert observation.startswith("You had already ignored rule #0.")
    assert rule.ignored_by == [1]


def test_a_vote_the_other_way_round_changes_nothing_and_says_so():
    loop, world, world_state = _world()
    _propose(loop, world, world_state)
    rule = world_state.collective_rules[0]

    observation = _act(
        loop,
        world_state.agents[1],
        world,
        world_state,
        Action(type=ActionType.IGNORE_RULE, rule_id=0),
    )
    assert observation.startswith("You ignored rule #0.")

    observation = _act(
        loop,
        world_state.agents[1],
        world,
        world_state,
        Action(type=ActionType.ACCEPT_RULE, rule_id=0),
    )
    assert observation.startswith("You had already ignored rule #0, so your vote stands.")

    observation = _act(
        loop,
        world_state.agents[0],
        world,
        world_state,
        Action(type=ActionType.IGNORE_RULE, rule_id=0),
    )
    assert observation.startswith("You had already accepted rule #0, so your vote stands.")
    assert rule.accepted_by == [0] and rule.ignored_by == [1]


def test_ignoring_an_unknown_rule_lists_the_rules_that_exist():
    loop, world, world_state = _world()
    _propose(loop, world, world_state)
    observation = _act(
        loop,
        world_state.agents[1],
        world,
        world_state,
        Action(type=ActionType.IGNORE_RULE, rule_id=3),
    )
    assert observation.startswith('There is no rule #3. Rules that exist: #0 "Share water".')
    assert world_state.collective_rules[0].ignored_by == []


def test_rules_switched_off_are_reported_as_not_part_of_the_world():
    loop, world, world_state = _world()
    loop.config.enable_collective_rules = False
    for action in (
        Action(type=ActionType.PROPOSE_RULE, rule_text="Share water"),
        Action(type=ActionType.ACCEPT_RULE, rule_id=0),
        Action(type=ActionType.IGNORE_RULE, rule_id=0),
    ):
        observation = _act(loop, world_state.agents[0], world, world_state, action)
        assert observation.startswith("Collective rules are not part of this world.")
    assert world_state.collective_rules == []


# --- Composing and inventing -----------------------------------------------


def _agent_on(structures: list[Structure]):
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    tile = world.get_tile(agent.position.x, agent.position.y)
    tile.structures.extend(structures)
    return loop, world, world_state, agent, tile


def _structure(kind: StructureType) -> Structure:
    return Structure(structure_type=kind, builder_id=0, built_tick=0)


def _compose(loop, agent, world, world_state):
    return _act(
        loop,
        agent,
        world,
        world_state,
        Action(type=ActionType.COMPOSE, compose_targets=["shelter", "storage"]),
    )


def _events(loop, kind: BusEventType) -> list:
    return [event for event in loop.bus.get_log() if event.type == kind]


def test_composing_names_what_was_created():
    loop, world, world_state, agent, tile = _agent_on(
        [_structure(StructureType.SHELTER), _structure(StructureType.STORAGE)]
    )
    world_state.discovered_recipes.append(
        DiscoveredRecipe(
            inputs=["shelter", "storage"],
            output_name="Haven",
            output_description="A shelter with a store of food",
            discovered_by=0,
            discovered_tick=0,
            effect_type="reduce_degradation",
        )
    )
    observation = _compose(loop, agent, world, world_state)
    assert observation.startswith(
        "You combined shelter + storage into Haven: A shelter with a store of food."
    )
    assert [s.custom_name for s in tile.structures] == ["Haven"]
    assert len(_events(loop, BusEventType.COMPOSITION_DISCOVERED)) == 1


def test_composing_says_which_structure_is_missing():
    loop, world, world_state, agent, tile = _agent_on([_structure(StructureType.SHELTER)])
    observation = _compose(loop, agent, world, world_state)
    assert observation.startswith(
        "You tried to compose shelter + storage but there is no storage on this tile."
    )
    assert len(tile.structures) == 1


def test_a_rejected_composition_is_reported_as_judged_not_to_work():
    loop, world, world_state, agent, tile = _agent_on(
        [_structure(StructureType.SHELTER), _structure(StructureType.STORAGE)]
    )
    loop.llm_client = _Replies("NO_RESULT: these do not make anything new")
    observation = _compose(loop, agent, world, world_state)
    assert observation.startswith(
        "You tried to compose shelter + storage but the combination produced nothing new."
    )
    assert len(_events(loop, BusEventType.COMPOSITION_FAILED)) == 1
    assert len(tile.structures) == 2


@pytest.mark.parametrize("reply", ["Hmm, shelter and storage, let me see...", PLACEHOLDER])
def test_a_composition_that_could_not_be_judged_is_not_a_rejection(reply):
    loop, world, world_state, agent, tile = _agent_on(
        [_structure(StructureType.SHELTER), _structure(StructureType.STORAGE)]
    )
    loop.llm_client = _Replies(reply)
    observation = _compose(loop, agent, world, world_state)
    assert observation.startswith(
        "You tried to compose shelter + storage but it could not be judged just now. "
        "Try again later."
    )
    assert loop.bus.get_log() == []
    assert not any("didn't work" in memory.summary for memory in agent.memories)
    assert len(tile.structures) == 2


def test_a_composition_the_judge_approves_is_made_and_named():
    loop, world, world_state, agent, tile = _agent_on(
        [_structure(StructureType.SHELTER), _structure(StructureType.STORAGE)]
    )
    loop.llm_client = _Replies(
        "NAME: Sanctuary\nEFFECT: A shelter that keeps a store of food.\n"
        "EFFECT_TYPE: reduce_degradation"
    )
    observation = _compose(loop, agent, world, world_state)
    assert observation.startswith(
        "You combined shelter + storage into Sanctuary: A shelter that keeps a store of food."
    )
    assert [(s.custom_name, s.composed_from) for s in tile.structures] == [
        ("Sanctuary", ["shelter", "storage"])
    ]
    assert [r.output_name for r in world_state.discovered_recipes] == ["Sanctuary"]
    assert len(_events(loop, BusEventType.COMPOSITION_DISCOVERED)) == 1


def test_naming_the_same_structure_twice_says_there_is_only_one():
    loop, world, world_state, agent, tile = _agent_on([_structure(StructureType.SHELTER)])
    observation = _act(
        loop,
        agent,
        world,
        world_state,
        Action(type=ActionType.COMPOSE, compose_targets=["shelter", "shelter"]),
    )
    assert observation.startswith(
        "You tried to compose shelter + shelter but there is only one shelter"
    )
    assert loop.bus.get_log() == []
    assert len(tile.structures) == 1


def test_a_structure_can_be_named_by_its_own_name_when_composing():
    haven = _structure(StructureType.SHELTER)
    haven.custom_name = "Haven"
    loop, world, world_state, agent, tile = _agent_on([haven, _structure(StructureType.STORAGE)])
    loop.llm_client = _Replies(
        "NAME: Haven Store\nEFFECT: A home with a larder.\nEFFECT_TYPE: store_resources"
    )
    observation = _act(
        loop,
        agent,
        world,
        world_state,
        Action(type=ActionType.COMPOSE, compose_targets=["haven", "storage"]),
    )
    assert observation.startswith(
        "You combined haven + storage into Haven Store: A home with a larder."
    )
    assert [s.custom_name for s in tile.structures] == ["Haven Store"]


def _invent(loop, agent, world, world_state, description=INVENTION):
    return _act(
        loop,
        agent,
        world,
        world_state,
        Action(type=ActionType.PROPOSE_INNOVATION, innovation_description=description),
    )


def test_an_accepted_innovation_is_named_with_its_effect_and_its_cost():
    loop, world, world_state, agent, _tile = _agent_on([])
    loop.llm_client = _Replies(ACCEPTED)
    observation = _invent(loop, agent, world, world_state)
    assert observation.startswith(
        "You invented Rain Catcher: Collects water from the air. "
        "It takes material, material to build, and everyone can build it now."
    )
    assert [recipe.output_name for recipe in world_state.discovered_recipes] == ["Rain Catcher"]
    assert len(_events(loop, BusEventType.INNOVATION_SUCCEEDED)) == 1


def test_a_rejected_innovation_is_reported_as_judged_not_feasible():
    loop, world, world_state, agent, _tile = _agent_on([])
    loop.llm_client = _Replies("REJECTED: too vague")
    observation = _invent(loop, agent, world, world_state)
    assert observation.startswith(
        f'You proposed an innovation, "{INVENTION}", but it was judged not feasible.'
    )
    assert len(_events(loop, BusEventType.INNOVATION_FAILED)) == 1


def test_an_innovation_that_is_not_new_is_rejected_without_asking_the_judge():
    loop, world, world_state, agent, _tile = _agent_on([])
    observation = _invent(loop, agent, world, world_state, description="a bigger storage barn")
    assert observation.startswith(
        'You proposed an innovation, "a bigger storage barn", but it was judged not feasible.'
    )


@pytest.mark.parametrize(
    "reply",
    [
        "Let me think about whether a rain catcher makes sense...",
        # Cut off before its recipe
        "NAME: Rain Catcher\nEFFECT: Collects water from the air.\nEFFECT_TYPE: boost_regeneration",
        PLACEHOLDER,
    ],
)
def test_an_innovation_that_could_not_be_judged_is_not_a_rejection(reply):
    loop, world, world_state, agent, _tile = _agent_on([])
    loop.llm_client = _Replies(reply)
    observation = _invent(loop, agent, world, world_state)
    assert observation.startswith(
        f'You proposed an innovation, "{INVENTION}", but it could not be judged just now. '
        "Try again later."
    )
    assert loop.bus.get_log() == []
    assert not any("wasn't feasible" in memory.summary for memory in agent.memories)
    assert world_state.discovered_recipes == []


# --- Moving ----------------------------------------------------------------


def test_a_step_off_the_edge_of_the_world_says_so():
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    agent.position = Position(0, 4)
    observation = _act(
        loop, agent, world, world_state, Action(type=ActionType.MOVE, direction=(-1, 0))
    )
    assert observation.startswith("You tried to move west but the world ends that way.")


def test_a_step_that_slow_ground_stopped_says_so_and_invites_a_retry():
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    agent.position = Position(4, 4)
    agent.capabilities.movement_speed = 0.0  # cannot get across unaided, whatever the dice
    world.get_tile(5, 4).terrain = TerrainType.DENSE
    observation = _act(
        loop, agent, world, world_state, Action(type=ActionType.MOVE, direction=(1, 0))
    )
    assert observation.startswith(
        "You set off east but the dense ground is slow and you did not get there this time. "
        "Slow ground can take several attempts."
    )
    assert agent.position == Position(4, 4)


# --- How talk is written ---------------------------------------------------


TALK_FORMS = [
    ('COMMUNICATE: "Hello there"', "Hello there", -1),
    ('SAY: "Hello there"', "Hello there", -1),
    ('Communicate: "Hello there" to Entity 2', "Hello there", 2),
    ('Tell Entity 2 "I found water"', "I found water", 2),
    ('Ask Entity 2: "I need help"', "I need help", 2),
    ('COMMUNICATE "Hello there"', "Hello there", -1),
    ("Say hello to Entity 2", "hello", 2),
    # An apostrophe inside the message does not end it
    ('Tell Entity 1 "I\'ve found water north of here"', "I've found water north of here", 1),
    ("SAY: \"Don't go north, it's dangerous\"", "Don't go north, it's dangerous", -1),
    ('COMMUNICATE "I\'m hungry"', "I'm hungry", -1),
    ('Ask Entity 2: "I\'m lost, where is water?"', "I'm lost, where is water?", 2),
    # A quote inside the message does not end it either
    ("COMMUNICATE \"I said 'hi' to Entity 3\" to Entity 2", "I said 'hi' to Entity 3", 2),
    # Curly quotes read as straight ones
    ("COMMUNICATE \u201cI found water to the north\u201d", "I found water to the north", -1),
    ("Tell Entity 1 \u201cI\u2019ve found water\u201d", "I've found water", 1),
    # "Entity N: message", the way agents naturally write it
    ('Entity 3: "I\'m coming over"', "I'm coming over", 3),
]


@pytest.mark.parametrize("line, message, target", TALK_FORMS)
def test_ways_of_writing_a_message_are_read_as_that_message(line, message, target):
    loop, _grid, world_state = _world(agent_count=4)
    agent = world_state.agents[0]
    (action,) = loop._parse_agentic_response(line, agent, world_state)
    assert (action.type, action.message, action.target_agent_id) == (
        ActionType.COMMUNICATE,
        message,
        target,
    )


@pytest.mark.parametrize(
    "line", ["I will tell Entity 2 about the water", "I say to myself that I should rest"]
)
def test_a_sentence_that_only_mentions_talking_sends_nothing(line):
    loop, _grid, world_state = _world(agent_count=4)
    agent = world_state.agents[0]
    actions = loop._parse_agentic_response(line, agent, world_state)
    assert all(action.type != ActionType.COMMUNICATE for action in actions)


def test_a_talk_command_without_a_readable_message_is_not_sent_and_shows_the_form():
    loop, world, world_state, speaker = _speaker_and_listener_apart(1)
    loop.llm_client = _Replies("communicate hello everyone")
    asyncio.run(loop.run_turn(speaker, [], world, world_state))
    assert world_state.messages_this_tick == []
    (observation,) = [
        event.data["observation"] for event in _events(loop, BusEventType.OBSERVATION)
    ]
    assert observation.startswith(
        "You tried to speak but your message could not be understood. "
        'Put it in quotes: COMMUNICATE "your message" (or COMMUNICATE "your message" to Entity N).'
    )


def test_a_talk_line_in_the_middle_of_a_reply_is_not_sent_and_not_flagged():
    # Only a reply's command line is read as talk: its closing line when that is
    # a command, otherwise its first line. A line in the middle is thinking aloud.
    loop, world, world_state, speaker = _speaker_and_listener_apart(1)
    loop.llm_client = _Replies("I'm thirsty.\nTell Entity 1 about the water\nThat's my plan.")
    asyncio.run(loop.run_turn(speaker, [], world, world_state))
    assert world_state.messages_this_tick == []
    observations = [event.data["observation"] for event in _events(loop, BusEventType.OBSERVATION)]
    assert observations and all("could not be understood" not in text for text in observations)


def test_talking_to_yourself_sends_nothing_and_says_so():
    loop, world, world_state, speaker = _speaker_and_listener_apart(1)
    action = Action(type=ActionType.COMMUNICATE, message="Hello me", target_agent_id=speaker.id)
    observation = _act(loop, speaker, world, world_state, action)
    assert observation.startswith("That is you. Name another entity")
    assert world_state.messages_this_tick == []


# --- Gathering and events --------------------------------------------------


def test_a_gather_taken_from_storage_says_so():
    storage = Structure(
        structure_type=StructureType.STORAGE,
        builder_id=0,
        built_tick=0,
        stored_resources={"water": 2.0},
    )
    loop, world, world_state, agent, tile = _agent_on([storage])
    if "water" in tile.resources:
        tile.resources["water"].amount = 0.0
    agent.inventory = []
    observation = _act(
        loop, agent, world, world_state, Action(type=ActionType.GATHER, resource_type="water")
    )
    assert observation.startswith(
        "You took water from the storage on this tile into your inventory. Carrying: water (1/3)."
    )
    assert agent.inventory == ["water"]
    assert storage.stored_resources == {"water": 1.0}


def test_a_gather_from_the_tile_itself_is_still_reported_as_gathered():
    loop, world, world_state, agent, tile = _agent_on([])
    if "water" in tile.resources:
        tile.resources["water"].amount = 1.0
    else:
        tile.resources["water"] = Resource("water", 1.0, 1.0, 0.05)
    agent.inventory = []
    observation = _act(
        loop, agent, world, world_state, Action(type=ActionType.GATHER, resource_type="water")
    )
    assert observation.startswith("You gathered water into your inventory.")


def test_a_gather_near_a_gathering_innovation_is_not_reported_as_yielding_more():
    # The innovation only makes the tile give up more; the agent still gets one unit
    catcher = Structure(
        structure_type=StructureType.MARKER,
        builder_id=0,
        built_tick=0,
        custom_name="Rain Catcher",
        effect_type="boost_gathering",
    )
    loop, world, world_state, agent, tile = _agent_on([catcher])
    if "water" in tile.resources:
        tile.resources["water"].amount = 1.0
    else:
        tile.resources["water"] = Resource("water", 1.0, 1.0, 0.05)
    agent.inventory = []
    observation = _act(
        loop, agent, world, world_state, Action(type=ActionType.GATHER, resource_type="water")
    )
    assert observation.startswith("You gathered water into your inventory. Carrying: water (1/3).")
    assert "boosted" not in observation
    assert agent.inventory == ["water"]


def test_the_consumed_event_is_emitted_only_when_something_was_consumed():
    loop, world, world_state = _world()
    loop.llm_client = _Replies("consume water")
    agent = world_state.agents[0]
    agent.inventory = []
    asyncio.run(loop.run_turn(agent, [], world, world_state))
    assert _events(loop, BusEventType.RESOURCE_CONSUMED) == []

    agent.inventory = ["water"]
    asyncio.run(loop.run_turn(agent, [], world, world_state))
    assert len(_events(loop, BusEventType.RESOURCE_CONSUMED)) == 1
