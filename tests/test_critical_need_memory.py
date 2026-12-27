"""Tests that a need which turned critical is remembered by its name."""

import pytest

from src.agents.memory import MemoryStore
from src.agents.perception import detect_events
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.tick import TickEngine
from src.types import BusEvent, BusEventType, EventBus, EventType


def _world():
    config = SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9)
    world, world_state = generate_world(config)
    engine = TickEngine(world, world_state, config, event_bus=EventBus())
    return engine, world, world_state


def _turn_critical(agent, need, level):
    agent.needs.levels[need] = level


def _remembered(agent, events):
    store = MemoryStore(agent.memories, agent.capabilities.memory_capacity)
    return [
        store.record_event(event).summary
        for event in events
        if event.type == EventType.NEEDS_CRITICAL
    ]


@pytest.mark.parametrize(
    "level, shown",
    [(0.1, "0.1"), (0.27999999999999996, "0.28"), (0.7 - 0.5, "0.2")],
)
def test_a_need_that_turned_critical_is_remembered_by_its_name(level, shown):
    engine, _grid, world_state = _world()
    agent = world_state.agents[0]
    _turn_critical(agent, "water", level)

    summaries = _remembered(agent, engine._detect_events(agent, tick=5))

    assert summaries == [f"Need 'water' reached critical level ({shown})."]


def test_the_runners_console_names_the_need_too(capsys):
    from scripts.run import make_cli_subscriber

    _engine, _grid, world_state = _world()
    on_event = make_cli_subscriber(SimulationConfig(log_level="DEBUG"), world_state)

    on_event(
        BusEvent(
            type=BusEventType.NEEDS_CRITICAL,
            tick=5,
            agent_id=0,
            data={"need_type": "water", "level": 0.1},
        )
    )

    assert "Agent 0: water critical (0.1)" in capsys.readouterr().out


def test_perceptions_event_of_the_same_kind_is_remembered_the_same_way():
    engine, _grid, world_state = _world()
    agent = world_state.agents[0]
    _turn_critical(agent, "food", 0.2)

    events = detect_events(agent, set(), [], [], engine.config, tick=5)

    assert _remembered(agent, events) == ["Need 'food' reached critical level (0.2)."]
