"""Tests for running one civilisation on several LLM backends."""
import asyncio

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import LLMClient, LLMPool, make_llm_client
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.tick import TickEngine
from src.types import BusEventType, EventBus


def _config(**extra) -> SimulationConfig:
    values = {"model_provider": "openai", "model_name": "model-a", "max_concurrent_llm_calls": 3}
    values.update(extra)
    return SimulationConfig(**values)


def test_without_backends_a_single_client_serves_everyone():
    client = make_llm_client(_config())
    assert type(client) is LLMClient
    assert client.for_agent(4) is client
    assert client.describe() == "openai/model-a"


def test_a_backend_inherits_what_it_does_not_override():
    pool = make_llm_client(_config(
        llm_backends={"b": {"model_name": "model-b", "llm_max_tokens": 99}},
    ))
    default, other = pool.default, pool.backends["b"]
    assert (default.model, default.max_tokens) == ("model-a", 300)
    assert (other.model, other.max_tokens) == ("model-b", 99)
    assert other.provider == default.provider == "openai"
    assert other.max_concurrent_calls == default.max_concurrent_calls == 3
    assert (default.name, other.name) == ("default", "b")


def test_a_backend_may_set_its_own_address_and_cap(monkeypatch):
    monkeypatch.setenv("AGENT_CIV_API_BASE", "http://env-host:1234/v1")
    pool = make_llm_client(_config(
        model_provider="local",
        llm_backends={"b": {"llm_base_url": "http://other:8080/v1", "max_concurrent_llm_calls": 0}},
    ))
    assert pool.default.base_url == "http://env-host:1234/v1"
    assert pool.backends["b"].base_url == "http://other:8080/v1"
    assert pool.backends["b"].max_concurrent_calls == 0


@pytest.mark.parametrize("overrides, field", [
    ({"grid_width": 99}, "grid_width"),
    ({"model_nam": "x"}, "model_nam"),
])
def test_a_backend_cannot_override_settings_that_are_not_llm_options(overrides, field):
    with pytest.raises(ValueError) as raised:
        make_llm_client(_config(llm_backends={"b": overrides}))
    assert "'b'" in str(raised.value) and field in str(raised.value)


def test_an_assignment_must_name_a_defined_backend():
    with pytest.raises(ValueError, match="nowhere"):
        make_llm_client(_config(agent_backends={"nowhere": "0-3"}))


def test_a_backend_that_is_not_a_mapping_stops_the_run():
    with pytest.raises(TypeError, match="'b'"):
        make_llm_client(_config(llm_backends={"b": "model-b"}))


@pytest.mark.parametrize("spec", ["a", "1-", "1..3", "0--", "6--11", "-3", "", "0,,", "1-3,"])
def test_an_unreadable_agent_list_stops_the_run(spec):
    with pytest.raises(ValueError) as raised:
        make_llm_client(_config(llm_backends={"b": {}}, agent_backends={"b": spec}))
    assert "'b'" in str(raised.value) and "cannot read agent list" in str(raised.value)


def test_the_default_backend_is_defined_by_the_top_level_settings_only():
    with pytest.raises(ValueError, match="'default'"):
        make_llm_client(_config(llm_backends={"default": {"model_name": "model-z"}}))


@pytest.mark.parametrize("where", [
    {"max_concurrent_llm_calls": -1},
    {"llm_backends": {"b": {"max_concurrent_llm_calls": -1}}},
])
def test_a_negative_request_cap_stops_the_run(where):
    with pytest.raises(ValueError, match="-1"):
        make_llm_client(_config(**where))


def _pool_routed(assignments: dict) -> LLMPool:
    return make_llm_client(_config(llm_backends={"b": {}, "c": {}}, agent_backends=assignments))


def test_listed_agents_use_their_backend_and_everyone_else_the_default():
    pool = _pool_routed({"b": "6-11"})
    assert pool.for_agent(6) is pool.backends["b"]
    assert pool.for_agent(11) is pool.backends["b"]
    assert pool.for_agent(5) is pool.default
    assert pool.for_agent(12) is pool.default  # an agent that arrives later


@pytest.mark.parametrize("spec, inside, outside", [
    ("0,3,7-9", [0, 3, 7, 8, 9], [1, 6, 10]),
    ("5-2", [2, 3, 4, 5], [1, 6]),
    ("all", [0, 40], []),
    ("*", [0, 40], []),
])
def test_agent_lists_accept_ids_ranges_and_all(spec, inside, outside):
    pool = _pool_routed({"b": spec})
    assert all(pool.for_agent(agent) is pool.backends["b"] for agent in inside)
    assert all(pool.for_agent(agent) is pool.default for agent in outside)


def test_the_backend_listed_first_serves_a_doubly_listed_agent():
    pool = _pool_routed({"b": "0-5", "c": "3-8"})
    assert pool.for_agent(4) is pool.backends["b"]
    assert pool.for_agent(7) is pool.backends["c"]


def test_the_default_backend_can_be_listed_too():
    pool = _pool_routed({"default": "0-2", "b": "all"})
    assert pool.for_agent(1) is pool.default
    assert pool.for_agent(9) is pool.backends["b"]


def test_calls_that_are_not_an_agents_decision_use_the_default_backend():
    class Recorder(LLMClient):
        def __init__(self, config, name="default"):
            super().__init__(config, name=name)
            self.prompts = []

        async def call_llm(self, prompt):
            self.prompts.append(prompt)
            return f"{self.name} speaks"

    pool = LLMPool(
        _config(llm_backends={"b": {}}, agent_backends={"b": "0"}),
        client_factory=Recorder,
    )
    assert asyncio.run(pool.call_llm("narrate this tick")) == "default speaks"
    assert pool.default.prompts == ["narrate this tick"]
    assert pool.backends["b"].prompts == []


class _StubClient(LLMClient):
    """Answers from memory and reports how many of its calls overlapped."""

    def __init__(self, config, name="default", delay=0.0, counter=None, reply=None):
        super().__init__(config, name=name)
        self.delay = delay
        self.reply = reply
        self.counter = counter if counter is not None else {"in_flight": 0, "peak": 0}

    async def _call(self, prompt):
        self.counter["in_flight"] += 1
        self.counter["peak"] = max(self.counter["peak"], self.counter["in_flight"])
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.counter["in_flight"] -= 1
        return self.reply or f"{self.name}: {prompt}"


async def _together(calls):
    return await asyncio.gather(*calls)


def _call_together(*calls):
    return asyncio.run(_together(calls))


def test_a_backend_holds_at_most_its_cap_in_flight():
    client = _StubClient(_config(max_concurrent_llm_calls=2), delay=0.02)
    assert len(_call_together(*(client.call_llm("p") for _ in range(6)))) == 6
    assert client.counter["peak"] == 2


def test_a_cap_of_zero_means_no_cap():
    client = _StubClient(_config(max_concurrent_llm_calls=0), delay=0.02)
    _call_together(*(client.call_llm("p") for _ in range(5)))
    assert client.counter["peak"] == 5


def test_each_backend_gets_its_own_cap():
    shared = {"in_flight": 0, "peak": 0}
    pool = LLMPool(
        _config(max_concurrent_llm_calls=2, llm_backends={"b": {}}, agent_backends={"b": "4-7"}),
        client_factory=lambda config, name="default": _StubClient(config, name, 0.02, shared),
    )
    # Eight calls per backend, two per agent, all started together
    calls = [pool.for_agent(agent).call_llm("go") for agent in range(8) for _ in range(2)]
    assert len(_call_together(*calls)) == 16
    assert shared["peak"] == 4  # two slots on each backend at once, not two in total


def test_waiting_for_a_slot_is_not_part_of_the_call_timeout(monkeypatch):
    # A timeout must show up as a fallback reply, not be retried away
    monkeypatch.setattr("src.agents.llm._MAX_RETRIES", 0)
    client = _StubClient(
        _config(max_concurrent_llm_calls=1, llm_timeout_seconds=0.2), delay=0.05,
    )
    # Each call takes a quarter of the timeout, but through one slot the last of
    # these waits about 0.25 s before it starts
    assert _call_together(*(client.call_llm(f"p{i}") for i in range(6))) == [
        f"default: p{i}" for i in range(6)
    ]


def test_a_tick_runs_every_agents_turn_and_each_backend_keeps_its_cap(tmp_path):
    config = SimulationConfig(
        initial_agent_count=6,
        grid_width=8,
        grid_height=8,
        max_concurrent_llm_calls=1,
        llm_backends={"b": {}},
        agent_backends={"b": "3-5"},
        # The tick archives its events to disk; keep that out of the repo
        log_path=str(tmp_path / "logs"),
        save_path=str(tmp_path / "state"),
    )
    ends_turn = "I have seen enough for now. Done."
    pool = LLMPool(
        config,
        client_factory=lambda cfg, name="default": _StubClient(cfg, name, 0.03, reply=ends_turn),
    )
    world, world_state = generate_world(config)
    bus = EventBus()
    engine = TickEngine(
        world, world_state, config,
        agentic_loop=AgenticLoop(config, pool, bus), event_bus=bus,
    )

    asyncio.run(engine._execute_tick())

    turns = [e for e in bus.get_log() if e.type == BusEventType.AGENTIC_TURN_START]
    turns.sort(key=lambda event: event.agent_id)
    assert [event.agent_id for event in turns] == list(range(6))
    assert [event.data["backend"] for event in turns] == ["default"] * 3 + ["b"] * 3
    assert all(client.counter["peak"] == 1 for client in pool.backends.values())
