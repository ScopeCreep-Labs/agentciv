"""Tests for what an agent is told when it tries to store a resource."""
import asyncio

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import LLMClient
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.structures import describe_structures
from src.types import (
    Action,
    ActionType,
    BusEventType,
    EventBus,
    Structure,
    StructureType,
)

FULL = {"food": 4.0, "water": 3.0, "material": 3.0}


def _agent_beside_storage(stored: dict | None, carrying: list[str], storage: bool = True):
    config = SimulationConfig(
        initial_agent_count=1, grid_width=5, grid_height=5, max_steps_per_agentic_turn=1,
    )
    world, world_state = generate_world(config)
    agent = world_state.agents[0]
    agent.inventory = list(carrying)
    if storage:
        world.get_tile(agent.position.x, agent.position.y).structures.append(
            Structure(structure_type=StructureType.STORAGE, builder_id=0, built_tick=0,
                      stored_resources=dict(stored or {}))
        )
    loop = AgenticLoop(config, None, EventBus())
    loop.world_state = world_state
    return loop, agent, world, world_state


def _storage_on(agent, world) -> Structure:
    tile = world.get_tile(agent.position.x, agent.position.y)
    return next(s for s in tile.structures if s.structure_type == StructureType.STORAGE)


def _try_to_store(loop, agent, world, world_state, resource="material"):
    action = Action(type=ActionType.STORE, resource_type=resource)
    feedback, _ = asyncio.run(loop._execute_action(agent, action, world, world_state))
    observation = loop._observe(agent, action, world, world_state, feedback)
    return feedback, observation


def test_a_full_storage_is_reported_as_full_and_nothing_moves():
    loop, agent, world, world_state = _agent_beside_storage(FULL, ["material", "material"])
    feedback, observation = _try_to_store(loop, agent, world, world_state)
    assert feedback == (
        "You tried to store material but the storage here is full (10 of 10). "
        "Build another storage or keep carrying it."
    )
    assert observation.startswith(feedback)
    assert "You stored" not in observation
    assert agent.inventory == ["material", "material"]
    assert _storage_on(agent, world).stored_resources == FULL


def test_a_tile_without_storage_is_reported_as_such():
    loop, agent, world, world_state = _agent_beside_storage(None, ["material"], storage=False)
    feedback, observation = _try_to_store(loop, agent, world, world_state)
    assert feedback == "You tried to store material but there is no storage structure on this tile."
    assert observation.startswith(feedback)
    assert agent.inventory == ["material"]


def test_a_resource_the_agent_does_not_carry_is_reported_as_such():
    loop, agent, world, world_state = _agent_beside_storage({"food": 4.0}, ["food", "water"])
    feedback, observation = _try_to_store(loop, agent, world, world_state)
    assert feedback == (
        "You tried to store material but don't have any in your inventory. "
        "Your inventory: food, water."
    )
    assert observation.startswith(feedback)
    assert agent.inventory == ["food", "water"]
    assert _storage_on(agent, world).stored_resources == {"food": 4.0}


def test_a_store_with_room_behaves_as_before():
    loop, agent, world, world_state = _agent_beside_storage({"food": 4.0}, ["material", "water"])
    feedback, observation = _try_to_store(loop, agent, world, world_state)
    assert feedback == ""
    assert observation.startswith("You stored material in a storage structure. Carrying: water.")
    assert agent.inventory == ["water"]
    assert _storage_on(agent, world).stored_resources == {"food": 4.0, "material": 1.0}


def _turn_with_one_store_reply(stored: dict | None):
    """Run one turn for an agent whose model answers 'store material'."""
    loop, agent, world, world_state = _agent_beside_storage(stored, ["material"])

    class StoreOnly(LLMClient):
        async def call_llm(self, prompt: str) -> str:
            return "store material"

    bus = EventBus()
    turn = AgenticLoop(loop.config, StoreOnly(loop.config), bus)
    asyncio.run(turn.run_turn(agent, [], world, world_state))
    return [event for event in bus.get_log() if event.type == BusEventType.RESOURCE_STORED]


def test_the_stored_event_is_emitted_only_when_something_was_stored():
    assert len(_turn_with_one_store_reply({"food": 4.0})) == 1
    assert _turn_with_one_store_reply(FULL) == []


def _structures_on_the_agents_tile(stored: dict | None) -> list[str]:
    _loop, agent, world, _world_state = _agent_beside_storage(stored, [])
    return describe_structures(world.get_tile(agent.position.x, agent.position.y))


def test_agents_see_how_full_a_storage_is():
    (description,) = _structures_on_the_agents_tile(FULL)
    assert description.endswith("— holds 10 of 10: 4 food, 3 water, 3 material")

    (description,) = _structures_on_the_agents_tile({})
    assert description.endswith("— holds 0 of 10")
