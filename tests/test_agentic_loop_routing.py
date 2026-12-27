"""Tests for which backend speaks for an agent during its turn."""
import asyncio

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import LLMClient, LLMPool
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import BusEventType, EventBus


class _EndsTurnAtOnce(LLMClient):
    """Records which backend was asked to speak, then ends the turn."""

    def __init__(self, config, name="default"):
        super().__init__(config, name=name)
        self.turns = []

    async def call_llm(self, prompt):
        self.turns.append(prompt)
        return "I have seen enough for now. Done."


def _run_one_turn(assignments: dict, agent_id: int, backends: tuple = ("b",)):
    config = SimulationConfig(
        initial_agent_count=12,
        grid_width=8,
        grid_height=8,
        llm_backends={name: {} for name in backends},
        agent_backends=assignments,
    )
    pool = LLMPool(config, client_factory=_EndsTurnAtOnce)
    world, world_state = generate_world(config)
    bus = EventBus()
    loop = AgenticLoop(config, pool, bus)
    asyncio.run(loop.run_turn(world_state.agents[agent_id], [], world, world_state))
    turn_starts = [
        event for event in bus.get_log() if event.type == BusEventType.AGENTIC_TURN_START
    ]
    return pool, turn_starts


def test_a_listed_agents_turn_is_spoken_by_its_backend():
    pool, _ = _run_one_turn({"b": "6-11"}, agent_id=8)
    assert len(pool.backends["b"].turns) == 1
    assert pool.default.turns == []


def test_an_unlisted_agents_turn_is_spoken_by_the_default_backend():
    pool, _ = _run_one_turn({"b": "6-11"}, agent_id=2)
    assert len(pool.default.turns) == 1
    assert pool.backends["b"].turns == []


def test_the_turn_start_event_names_the_backend():
    _, turn_starts = _run_one_turn({"b": "6-11"}, agent_id=9)
    assert len(turn_starts) == 1
    assert turn_starts[0].agent_id == 9
    assert turn_starts[0].data["backend"] == "b"


def test_a_doubly_listed_agent_is_spoken_by_the_backend_listed_first():
    pool, _ = _run_one_turn({"b": "0-5", "c": "3-8"}, agent_id=4, backends=("b", "c"))
    assert len(pool.backends["b"].turns) == 1
    assert pool.backends["c"].turns == []
    assert pool.default.turns == []


def test_a_single_client_still_runs_turns_and_reports_the_default_backend():
    config = SimulationConfig(initial_agent_count=3, grid_width=6, grid_height=6)
    world, world_state = generate_world(config)
    bus = EventBus()
    client = _EndsTurnAtOnce(config)
    loop = AgenticLoop(config, client, bus)
    asyncio.run(loop.run_turn(world_state.agents[1], [], world, world_state))
    assert len(client.turns) == 1
    (turn_start,) = [e for e in bus.get_log() if e.type == BusEventType.AGENTIC_TURN_START]
    assert turn_start.data["backend"] == "default"
