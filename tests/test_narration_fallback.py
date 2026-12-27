"""Tests for narration when the model call behind it fails."""

import asyncio

import pytest

from src.agents.llm import LLMClient
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.types import EventBus
from src.watcher.chronicle import Chronicle
from src.watcher.chronicler import Chronicler
from src.watcher.milestone import MilestoneDetector
from src.watcher.narrative_report import generate_narrative
from src.watcher.watcher import Watcher

PLACEHOLDER = "I will wait and observe."
REPORT = {
    "tick": 3,
    "population": {"total": 3, "avg_wellbeing": 0.5},
    "structures": {"total": 1},
    "communication": {},
}


class _Replies(LLMClient):
    def __init__(self, reply):
        super().__init__(SimulationConfig())
        self.reply = reply

    async def call_llm(self, prompt: str) -> str:
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


FAILED_CALLS = [
    pytest.param(_Replies(PLACEHOLDER), id="placeholder"),
    pytest.param(_Replies(""), id="empty"),
    pytest.param(_Replies(RuntimeError("backend down")), id="exception"),
]

LOCAL_MILESTONE = "Milestone 'First Contact' reached at tick 3."


def test_live_commentary_falls_back_to_its_local_text():
    significance = {"score": 0.9, "reasons": ["innovation:Rain Catcher"]}
    _world, world_state = generate_world(
        SimulationConfig(initial_agent_count=2, grid_width=5, grid_height=5)
    )
    chronicler = Chronicler(SimulationConfig(), _Replies(PLACEHOLDER))
    text = asyncio.run(
        chronicler._generate_llm_commentary(significance, REPORT, [], world_state, 3)
    )
    assert PLACEHOLDER not in text
    assert text == chronicler._generate_local_commentary(significance, REPORT, [], 3)


@pytest.mark.parametrize("client", FAILED_CALLS)
def test_a_milestone_whose_commentary_fails_keeps_a_true_statement(client):
    text = asyncio.run(MilestoneDetector()._generate_commentary("First Contact", 3, client))
    assert text == LOCAL_MILESTONE


@pytest.mark.parametrize("client", FAILED_CALLS)
def test_a_narrative_whose_call_fails_does_not_record_the_placeholder(client):
    _world, world_state = generate_world(
        SimulationConfig(initial_agent_count=2, grid_width=5, grid_height=5)
    )
    text = asyncio.run(generate_narrative([REPORT], world_state, SimulationConfig(), client))
    assert PLACEHOLDER not in text
    assert "Narrative generation failed" in text


def test_the_watcher_never_records_the_placeholder(tmp_path):
    config = SimulationConfig(
        initial_agent_count=2, grid_width=5, grid_height=5, narrative_report_interval=5
    )
    _world, world_state = generate_world(config)
    bus = EventBus()
    chronicle = Chronicle(str(tmp_path / "chronicle.jsonl"))
    watcher = Watcher(config, bus, chronicle, _Replies(PLACEHOLDER))

    # Every tenth tick a narrative report is due; nothing else needs the model here
    for tick in range(1, 11):
        asyncio.run(watcher.observe_tick(world_state, tick))

    recorded = " ".join(str(entry) for entry in chronicle.get_reports())
    announced = " ".join(str(event.data) for event in bus.get_log())
    assert PLACEHOLDER not in recorded
    assert PLACEHOLDER not in announced
