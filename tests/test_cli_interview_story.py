"""Tests for the interview and story commands on a saved run."""
import asyncio
import os
import shutil
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
import yaml
from rich.console import Console

import src.dashboard as dashboard_module
from src.agents.llm import LLMClient
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import save_state
from src.types import MemoryEntry, RelationshipRecord
from src.watcher.chronicle import Chronicle
from src.watcher.chronicler import Chronicler

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = "I will wait and observe."


class _Replies(LLMClient):
    """A model that always gives the same answer and keeps what it was asked."""

    def __init__(self, reply: str):
        super().__init__(SimulationConfig())
        self.reply = reply
        self.prompts: list[str] = []

    async def call_llm(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


def _agent_with_a_past():
    config = SimulationConfig(initial_agent_count=3, grid_width=6, grid_height=6)
    _world, world_state = generate_world(config)
    agent = world_state.agents[0]
    agent.memories = [MemoryEntry(tick=1, summary="Gathered water by the stream")]
    agent.specialisations = ["gather"]
    agent.relationships = {
        1: RelationshipRecord(interaction_count=2),
        2: RelationshipRecord(interaction_count=12, is_bonded=True),
    }
    return world_state


def _interview(client) -> str:
    world_state = _agent_with_a_past()
    chronicler = Chronicler(SimulationConfig(), client)
    return asyncio.run(chronicler.interview_agent(0, world_state, Chronicle("unused")))


def _chronicle_with_a_milestone(tmp_path: Path) -> Chronicle:
    chronicle = Chronicle(str(tmp_path / "chronicle.jsonl"))
    chronicle.record("milestone", 2, {"name": "First Structure"})
    chronicle.record("chronicler", 2, {"text": "A shelter rises."})
    return chronicle


def _story(client, chronicle: Chronicle) -> str:
    chronicler = Chronicler(SimulationConfig(), client)
    return asyncio.run(chronicler.tell_story(chronicle, _agent_with_a_past()))


def test_without_a_model_the_interview_summarises_the_saved_agent():
    text = _interview(None)
    assert "Agent 0 Interview" in text
    assert "(no LLM available)" in text
    assert "Wellbeing: 0." in text
    assert "Specialisations: ['gather']" in text
    assert "Bonds: ['2']" in text
    assert "Memories: 1 entries" in text
    assert "water" in text  # the agent's needs


def test_the_interview_prompt_carries_the_agents_memories_needs_and_bonds():
    model = _Replies("I remember the stream.")
    assert _interview(model) == "I remember the stream."
    (prompt,) = model.prompts
    assert "Gathered water by the stream" in prompt
    assert "water 1.00" in prompt
    assert "['gather']" in prompt
    assert "['2']" in prompt


def test_a_failed_model_call_is_not_shown_as_the_agents_words():
    text = _interview(_Replies(PLACEHOLDER))
    assert PLACEHOLDER not in text
    assert "Agent 0 Interview" in text
    assert "The agent could not respond" in text
    assert "Memories: 1 entries" in text


def test_an_unknown_agent_is_reported():
    world_state = _agent_with_a_past()
    result = asyncio.run(
        Chronicler(SimulationConfig(), None).interview_agent(7, world_state, Chronicle("unused"))
    )
    assert result == "Agent 7 not found."


def test_interview_printing_keeps_square_brackets_in_the_reply(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(dashboard_module, "console", Console(file=output, width=200))
    reply = "I [pauses] remember the stream.\nThen [/i] nothing."
    dashboard_module.Dashboard().print_interview(0, reply)
    printed = output.getvalue()
    assert "[pauses]" in printed
    assert "[/i]" in printed


def test_without_a_model_the_story_lists_the_milestones(tmp_path):
    story = _story(None, _chronicle_with_a_milestone(tmp_path))
    assert "First Structure" in story
    assert "Tick    2" in story


def test_the_model_writes_the_story_when_it_answers(tmp_path):
    model = _Replies("Once, a small society raised a shelter.")
    assert _story(model, _chronicle_with_a_milestone(tmp_path)) == model.reply


def test_a_failed_model_call_gives_the_milestone_story(tmp_path):
    story = _story(_Replies(PLACEHOLDER), _chronicle_with_a_milestone(tmp_path))
    assert PLACEHOLDER not in story
    assert "First Structure" in story


def _cli(*args: str, cwd: Path = PROJECT_ROOT) -> subprocess.CompletedProcess:
    # Run from cwd with the project on the path, so nothing under the project's
    # own data/ can leak into what the command reads
    return subprocess.run(
        [sys.executable, "-m", "src.cli", *args],
        cwd=cwd, capture_output=True, text=True, check=False,
        env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
    )


@pytest.fixture
def saved_run(tmp_path: Path):
    """A saved state with a config beside it whose log path holds a chronicle."""
    config = SimulationConfig(initial_agent_count=3, grid_width=6, grid_height=6)
    _world, world_state = generate_world(config)
    state_dir = tmp_path / "simulation_state"
    save_state(world_state, state_dir)
    logs = tmp_path / "logs"
    logs.mkdir()
    _chronicle_with_a_milestone(logs)
    run_config = tmp_path / "run.yaml"
    run_config.write_text(yaml.safe_dump({"log_path": str(logs)}))
    return state_dir, run_config, tmp_path / "config.yaml"


def test_interview_command_without_a_model(saved_run):
    state_dir, _run_config, _beside = saved_run
    result = _cli("interview", "0", "--state", str(state_dir), "--no-llm")
    assert result.returncode == 0, result.stderr
    assert "Agent 0 Interview" in result.stdout
    assert "(no LLM available)" in result.stdout


def test_interview_command_reports_an_unknown_agent(saved_run):
    state_dir, _run_config, _beside = saved_run
    result = _cli("interview", "7", "--state", str(state_dir), "--no-llm")
    assert result.returncode == 0, result.stderr
    assert "Agent 7 not found." in result.stdout


def test_story_command_reads_the_chronicle_named_by_its_config(saved_run, tmp_path):
    state_dir, run_config, _beside = saved_run
    result = _cli(
        "story", "--state", str(state_dir), "--no-llm", "--config", str(run_config), cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "First Structure" in result.stdout
    assert "Chronicler made 1 observations. 1 milestones reached." in result.stdout


def test_story_command_falls_back_to_a_config_beside_the_state(saved_run, tmp_path):
    state_dir, run_config, beside = saved_run
    shutil.copy(run_config, beside)
    result = _cli("story", "--state", str(state_dir), "--no-llm", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "First Structure" in result.stdout
    assert "Chronicler made 1 observations. 1 milestones reached." in result.stdout


@pytest.mark.parametrize("command, agent, message", [
    ("interview", ("0",), "Interview failed"),
    ("story", (), "Story generation failed"),
])
def test_a_config_file_that_does_not_exist_stops_the_command(
    saved_run, tmp_path, command, agent, message,
):
    state_dir, _run_config, _beside = saved_run
    missing = state_dir / "nowhere.yaml"
    result = _cli(
        command, *agent, "--state", str(state_dir), "--no-llm",
        "--config", str(missing), cwd=tmp_path,
    )
    assert result.returncode == 1
    assert message in result.stderr
    assert "nowhere.yaml" in result.stderr
