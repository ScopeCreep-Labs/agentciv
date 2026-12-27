"""Tests for what it takes for a collective rule to count as adopted."""

import asyncio

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import LLMClient
from src.api.routes import get_rules
from src.api.server import sim_state
from src.config import SimulationConfig
from src.engine.environment import _create_agent, generate_world
from src.types import Action, ActionType, BusEventType, CollectiveRule, EventBus, Position
from src.watcher.tick_report import generate_tick_report

THRESHOLD = SimulationConfig().rule_establishment_threshold
BENEFIT = f"{SimulationConfig().rule_need_depletion_reduction:.0%} slower need depletion"

# The smallest count that is at least 60% of a world, worked out by hand
VOTES_TO_ESTABLISH = {3: 2, 5: 3, 10: 6, 12: 8, 20: 12}

# Rows of the spec's table: the size of the world, the yes votes (the proposer's
# included), the no votes, and whether the rule is established
TABLE = [
    (12, 5, 0, False),
    (12, 8, 0, True),
    (12, 8, 4, True),
    (10, 6, 0, True),
    (10, 5, 0, False),
]


class _MustNotBeAsked(LLMClient):
    def __init__(self):
        super().__init__(SimulationConfig())

    async def call_llm(self, prompt: str) -> str:
        raise AssertionError("the model was asked although the outcome needs no model")

    async def decide(self, prompt, tools=None):
        raise AssertionError("the model was asked although the outcome needs no model")


def _world(agent_count):
    config = SimulationConfig(
        initial_agent_count=agent_count,
        grid_width=9,
        grid_height=9,
        max_steps_per_agentic_turn=1,
    )
    world, world_state = generate_world(config)
    bus = EventBus()
    loop = AgenticLoop(config, _MustNotBeAsked(), bus)
    loop.world_state = world_state
    return loop, world, world_state, bus


def _act(loop, agent_id, world, world_state, action):
    agent = world_state.agents[agent_id]
    return asyncio.run(loop._execute_action(agent, action, world, world_state))[0]


def _propose(loop, world, world_state):
    return _act(
        loop,
        0,
        world,
        world_state,
        Action(type=ActionType.PROPOSE_RULE, rule_text="Share water"),
    )


def _accept(loop, world, world_state, agent_id):
    return _act(loop, agent_id, world, world_state, Action(type=ActionType.ACCEPT_RULE, rule_id=0))


def _ignore(loop, world, world_state, agent_id):
    return _act(loop, agent_id, world, world_state, Action(type=ActionType.IGNORE_RULE, rule_id=0))


def _established_events(bus):
    return [e for e in bus.get_log() if e.type == BusEventType.RULE_ESTABLISHED]


def _play(loop, world, world_state, yes, no, population):
    """Propose a rule, then take `no` ignore votes and `yes` acceptances, the
    proposer's the first of them, each from a different agent."""
    _propose(loop, world, world_state)
    no_voters = list(range(population - no, population))
    for agent_id in no_voters:
        _ignore(loop, world, world_state, agent_id)
    for agent_id in range(1, yes):
        _accept(loop, world, world_state, agent_id)
    return no_voters


def _prompt_rule_list(loop, world, world_state, reader):
    return loop._build_context(world_state.agents[reader], [], world, world_state)["rules"]


@pytest.fixture(autouse=True)
def _restore_sim_state():
    before = sim_state.world_state
    yield
    sim_state.world_state = before


# --- The vote ----------------------------------------------------------------------


def test_an_agent_is_told_where_the_vote_stands_and_what_it_still_needs():
    loop, world, world_state, bus = _world(agent_count=12)
    _propose(loop, world, world_state)

    for agent_id in (1, 2, 3):
        _accept(loop, world, world_state, agent_id)
    told = _accept(loop, world, world_state, 4)

    # Five of twelve said yes and nobody said no. That used to read as 100%
    assert told == (
        'You accepted rule #0: "Share water". 5 of 12 entities have accepted it. '
        "3 more must accept it to make it an established norm."
    )
    assert world_state.collective_rules[0].established is False
    assert _established_events(bus) == []

    for agent_id in (5, 6):
        _accept(loop, world, world_state, agent_id)
    assert world_state.collective_rules[0].established is False

    told = _accept(loop, world, world_state, 7)

    assert told == (
        'You accepted rule #0: "Share water". 8 of 12 entities have accepted it. '
        "It is now an established norm."
    )
    assert world_state.collective_rules[0].established is True
    assert len(_established_events(bus)) == 1


@pytest.mark.parametrize("population, votes", sorted(VOTES_TO_ESTABLISH.items()))
def test_a_rule_is_established_by_exactly_the_hand_counted_vote(population, votes):
    loop, world, world_state, bus = _world(agent_count=population)
    _propose(loop, world, world_state)
    rule = world_state.collective_rules[0]

    # The proposer's acceptance is the first, so `votes` - 1 more are taken
    for agent_id in range(1, votes):
        _accept(loop, world, world_state, agent_id)
        assert rule.established is (len(rule.accepted_by) == votes), agent_id

    assert len(rule.accepted_by) == votes
    assert len(_established_events(bus)) == 1


def test_a_share_that_comes_out_whole_needs_no_extra_vote():
    rule = CollectiveRule(rule_id=0, text="Share water", proposed_by=0, proposed_tick=0)

    # 0.07 * 100 is a touch above 7 in floating point, and so makes 7.000...001
    assert 0.07 * 100 > 7
    assert rule.votes_needed(100, 0.07) == 7
    # Three of five is exactly the threshold
    assert rule.votes_needed(5, THRESHOLD) == 3


def test_only_the_proposer_behind_a_rule_is_not_full_adoption():
    loop, world, world_state, bus = _world(agent_count=12)
    _propose(loop, world, world_state)
    rule = world_state.collective_rules[0]

    # Nobody else has voted either way
    assert rule.adoption_rate(12) == pytest.approx(1 / 12)
    assert (rule.established, _established_events(bus)) == (False, [])


def test_an_ignore_vote_is_recorded_and_cannot_be_changed():
    loop, world, world_state, _ = _world(agent_count=12)
    _propose(loop, world, world_state)
    _accept(loop, world, world_state, 1)
    rule = world_state.collective_rules[0]

    told = _ignore(loop, world, world_state, 2)

    assert told.startswith("You ignored rule #0.")
    assert rule.ignored_by == [2]
    assert rule.adoption_rate(12) == pytest.approx(2 / 12)

    told = _accept(loop, world, world_state, 2)

    assert told.startswith("You had already ignored rule #0, so your vote stands.")
    assert rule.accepted_by == [0, 1]


def test_vote_events_carry_the_share_of_all_agents():
    loop, world, world_state, bus = _world(agent_count=12)
    _propose(loop, world, world_state)
    for agent_id in range(1, 8):
        _accept(loop, world, world_state, agent_id)

    accepted = [e for e in bus.get_log() if e.type == BusEventType.RULE_ACCEPTED]
    assert [e.data["adoption_rate"] for e in accepted] == pytest.approx(
        [n / 12 for n in range(2, 9)]
    )
    established = _established_events(bus)
    assert len(established) == 1
    assert established[0].data["adoption_rate"] == pytest.approx(8 / 12)


# --- Every row of the table, everywhere ---------------------------------------------


@pytest.mark.parametrize("population, yes, no, established", TABLE)
def test_every_row_of_the_table_at_the_vote_in_the_prompt_the_api_and_the_tick_report(
    population, yes, no, established
):
    loop, world, world_state, bus = _world(agent_count=population)
    no_voters = _play(loop, world, world_state, yes, no, population)
    rule = world_state.collective_rules[0]

    # At the vote
    assert rule.established is established
    assert (len(rule.accepted_by), len(rule.ignored_by)) == (yes, no)
    assert len(_established_events(bus)) == int(established)

    # In the prompt: counts against every agent, and the same number that establishes it
    undecided = [
        a for a in range(population) if a not in rule.accepted_by and a not in rule.ignored_by
    ]
    reader = undecided[0] if undecided else no_voters[0]
    votes = f"{yes} of {population} entities have accepted it"
    if established:
        expected = [f'Rule #0: "Share water" (established, {votes})']
    else:
        more = VOTES_TO_ESTABLISH[population] - yes
        expected = [
            (
                f'Rule #0: "Share water" (proposed by Entity 0, {votes}, '
                f"needs {more} more to establish. BENEFIT IF ESTABLISHED: {BENEFIT} "
                "for ALL entities. Use ACCEPT_RULE #0 to vote yes)"
            )
        ]
    assert _prompt_rule_list(loop, world, world_state, reader) == expected

    # Through the API route
    sim_state.world_state = world_state
    listed = asyncio.run(get_rules())
    assert listed.rules[0].adoption_rate == pytest.approx(yes / population)
    assert listed.rules[0].established is established
    assert listed.rules[0].ignored_by == no_voters
    assert listed.established_count == int(established)

    # In the tick report
    report = generate_tick_report(world_state, bus, 0, loop.config)
    assert report["rules"]["avg_adoption_rate"] == round(yes / population, 3)
    assert report["rules"]["total_active"] == int(established)
    assert report["rules"]["newly_established"] == int(established)


def test_an_agent_that_accepted_is_told_how_many_more_are_needed():
    loop, world, world_state, _ = _world(agent_count=12)
    _propose(loop, world, world_state)
    _accept(loop, world, world_state, 1)

    assert _prompt_rule_list(loop, world, world_state, 1) == [
        (
            'Rule #0: "Share water" (you accepted this, 2 of 12 entities have accepted it, '
            "needs 6 more)"
        )
    ]


def test_the_tick_report_still_describes_the_population():
    # The runner prints each tick from the report's population summary. A figure
    # computed for rules once shared its name, and the summary was replaced by a
    # bare count, which broke the watcher at the end of every tick of a live run
    loop, world, world_state, bus = _world(agent_count=12)
    _play(loop, world, world_state, yes=5, no=0, population=12)

    report = generate_tick_report(world_state, bus, 0, loop.config)

    assert isinstance(report["population"], dict)
    assert report["population"]["total"] == 12
    assert isinstance(report["population"]["avg_wellbeing"], float)


# --- A changing world --------------------------------------------------------------


def test_agents_that_arrive_later_do_not_undo_an_established_rule():
    loop, world, world_state, _ = _world(agent_count=10)
    _propose(loop, world, world_state)
    for agent_id in range(1, VOTES_TO_ESTABLISH[10]):
        _accept(loop, world, world_state, agent_id)
    rule = world_state.collective_rules[0]
    assert rule.established is True

    # Five newcomers: the six acceptances are now 40% of the world
    for agent_id in range(10, 15):
        world_state.agents[agent_id] = _create_agent(agent_id, Position(0, 0), loop.config, 0)

    assert rule.established is True
    assert rule.adoption_rate(15) == pytest.approx(6 / 15)
    sim_state.world_state = world_state
    listed = asyncio.run(get_rules())
    assert (listed.rules[0].established, listed.established_count) == (True, 1)
    assert listed.rules[0].adoption_rate == pytest.approx(6 / 15)
    assert _prompt_rule_list(loop, world, world_state, 11) == [
        'Rule #0: "Share water" (established, 6 of 15 entities have accepted it)'
    ]


# --- Saved states -----------------------------------------------------------------


def test_a_rule_established_under_the_old_count_stays_established():
    loop, world, world_state, bus = _world(agent_count=12)
    world_state.collective_rules.append(
        CollectiveRule(
            rule_id=0,
            text="Share water",
            proposed_by=0,
            proposed_tick=1,
            accepted_by=[0, 1],
            established=True,
        )
    )

    sim_state.world_state = world_state
    listed = asyncio.run(get_rules())

    assert (listed.rules[0].established, listed.established_count) == (True, 1)
    assert listed.rules[0].adoption_rate == pytest.approx(2 / 12)

    # A later vote neither breaks it nor announces it again
    _accept(loop, world, world_state, 2)
    assert _established_events(bus) == []
    assert world_state.collective_rules[0].established is True
