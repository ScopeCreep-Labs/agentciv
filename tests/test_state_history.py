"""Tests for the history route: the past of a running simulation, tick by tick.

Each test writes real snapshot and checkpoint files into a temporary run
folder with the simulation's own writers, then asks the route for a tick.
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from src.api.routes import get_state_history
from src.api.server import create_app, sim_state
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import (
    drop_tick_snapshots,
    save_state,
    save_tick_snapshot,
)
from src.types import Position

GRID_WIDTH = 8


@pytest.fixture(autouse=True)
def _restore_sim_state():
    before = (sim_state.world_state, sim_state.config, sim_state.recording)
    sim_state.recording = False
    yield
    sim_state.world_state, sim_state.config, sim_state.recording = before


def _run_folder(path):
    return generate_world(
        SimulationConfig(
            initial_agent_count=2, grid_width=GRID_WIDTH, grid_height=5, save_path=str(path)
        )
    )[1]


def _record(path, ticks, live_tick, recording=False):
    """Snapshots for `ticks`, then a live simulation at `live_tick`.

    In the snapshot of a tick, agent 0 stands at x = tick, so every state can
    be told from every other. The live agent stands where no snapshot does.
    """
    world_state = _run_folder(path)
    for tick in ticks:
        world_state.tick = tick
        world_state.agents[0].position = Position(tick % GRID_WIDTH, 0)
        save_tick_snapshot(world_state, path)
    world_state.tick = live_tick
    world_state.agents[0].position = Position(7, 4)
    sim_state.world_state = world_state
    sim_state.config = SimulationConfig(save_path=str(path))
    sim_state.recording = recording


def _checkpoint(path, tick, where):
    """A checkpoint file, as `save_state` writes it."""
    world_state = _run_folder(path)
    world_state.tick = tick
    world_state.agents[0].position = where
    save_state(world_state, path)


def _get(tick):
    return asyncio.run(get_state_history(tick))


def _status(tick):
    with pytest.raises(HTTPException) as raised:
        asyncio.run(get_state_history(tick))
    return raised.value.status_code, str(raised.value.detail)


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


def test_a_recorded_tick_is_served_as_it_was(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2, 3], live_tick=5)
    for tick in range(4):
        state = _get(tick)
        assert (state.tick, state.agents[0].position.x) == (tick, tick)
    # Reading the past leaves the present alone
    assert sim_state.world_state.tick == 5
    assert sim_state.world_state.agents[0].position == Position(7, 4)


def test_the_current_tick_is_served_from_its_own_snapshot(tmp_path):
    _record(tmp_path, ticks=[3, 4, 5], live_tick=5)
    state = _get(5)
    assert state.tick == 5
    assert state.agents[0].position.x == 5


def test_a_tick_the_simulation_has_not_reached_is_not_served(tmp_path):
    # Ticks 6 and 9 were left in the folder by an earlier run that got further
    _record(tmp_path, ticks=[0, 1, 6, 9], live_tick=5)
    assert _status(6)[0] == 404
    assert _status(9)[0] == 404


def test_a_snapshot_is_preferred_to_a_later_checkpoint(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2, 3, 4, 5], live_tick=15)
    _checkpoint(tmp_path, tick=10, where=Position(0, 0))

    state = _get(3)
    assert (state.tick, state.agents[0].position.x) == (3, 3)


def test_without_a_snapshot_the_checkpoint_is_served_as_before(tmp_path):
    # The route reports the checkpoint under whatever tick number it carries
    _checkpoint(tmp_path, tick=10, where=Position(2, 3))
    world_state = _run_folder(tmp_path)
    world_state.tick = 15
    sim_state.world_state = world_state
    sim_state.config = SimulationConfig(save_path=str(tmp_path))

    state = _get(12)
    assert (state.tick, state.agents[0].position.x) == (10, 2)

    status, detail = _status(3)
    assert status == 404
    assert "3" in detail


def test_a_tick_with_no_state_at_all_is_not_found(tmp_path):
    _record(tmp_path, ticks=[4, 5], live_tick=5)
    status, detail = _status(3)
    assert status == 404
    assert "3" in detail


def test_a_recording_run_does_not_serve_the_checkpoint_for_a_tick_in_hand(tmp_path):
    # The counter moves on before the tick's snapshot is written; meanwhile
    # the checkpoint is older than the tick asked for
    _record(tmp_path, ticks=[0, 1, 2, 3], live_tick=4, recording=True)
    _checkpoint(tmp_path, tick=2, where=Position(0, 0))

    status, detail = _status(4)
    assert status == 404
    assert "4" in detail
    # What the run has written is still served
    assert _get(3).tick == 3


def test_a_snapshot_that_cannot_be_read_is_reported(tmp_path):
    _record(tmp_path, ticks=[1, 2, 3], live_tick=5)
    (tmp_path / "snapshots" / "tick_0002.json").write_text("{not json")

    status, detail = _status(2)
    assert status == 500
    assert "2" in detail


def test_a_file_that_is_not_a_world_state_is_reported(tmp_path):
    _record(tmp_path, ticks=[1, 2, 3], live_tick=5)
    (tmp_path / "snapshots" / "tick_0002.json").write_text('{"grid_width": 8, "tiles": []}')

    status, detail = _status(2)
    assert status == 500
    assert "2" in detail


def test_an_interrupted_write_is_not_read(tmp_path):
    _record(tmp_path, ticks=[1, 3], live_tick=5)
    (tmp_path / "snapshots" / "tick_0002.json.tmp").write_text('{"tick": 2, "agents')

    assert _status(2)[0] == 404


def test_without_a_simulation_the_route_is_unavailable(tmp_path):
    sim_state.world_state = None
    assert _status(1)[0] == 503

    _record(tmp_path, ticks=[1], live_tick=2)
    sim_state.config = None
    assert _status(1)[0] == 503


def test_a_tick_snapshot_round_trips_through_its_reader(tmp_path):
    from src.engine.persistence import load_tick_snapshot

    _record(tmp_path, ticks=[1, 2], live_tick=3)

    loaded = load_tick_snapshot(tmp_path, 2)
    assert loaded is not None
    assert (loaded.tick, loaded.agents[0].position) == (2, Position(2, 0))

    assert load_tick_snapshot(tmp_path, 7) is None


# ---------------------------------------------------------------------------
# The same route over HTTP, called the way a server calls an ASGI app
# ---------------------------------------------------------------------------

APP = create_app()


def _http(path):
    """One GET request to the whole app, without a network or a client library."""

    async def call():
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"test")],
            "client": ("test", 50000),
            "server": ("test", 80),
        }
        await APP(scope, receive, send)
        status = next(m["status"] for m in sent if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return status, body

    status, body = asyncio.run(call())
    try:
        return status, json.loads(body)
    except ValueError:
        return status, body.decode()


def test_over_http_a_recorded_tick_is_returned_as_json(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2, 3], live_tick=5)

    status, body = _http("/api/state/history/2")
    assert status == 200
    assert body["tick"] == 2
    assert body["agents"][0]["position"] == {"x": 2, "y": 0}


def test_over_http_a_tick_that_is_not_a_number_is_rejected(tmp_path):
    _record(tmp_path, ticks=[1], live_tick=2)
    assert _http("/api/state/history/abc")[0] == 422


def test_over_http_a_negative_tick_is_not_found(tmp_path):
    # FastAPI takes -1 as a valid int, so the route is asked. Nothing on disk
    # can be the state of a tick before the first one.
    _record(tmp_path, ticks=[1], live_tick=2)
    assert _http("/api/state/history/-1")[0] == 404


def test_over_http_an_unreadable_snapshot_is_a_reported_error(tmp_path):
    _record(tmp_path, ticks=[1, 2, 3], live_tick=5)
    (tmp_path / "snapshots" / "tick_0002.json").write_text("{not json")

    status, body = _http("/api/state/history/2")
    assert status == 500
    assert "tick 2" in body["detail"]


def test_over_http_a_recording_run_has_no_snapshot_yet(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2, 3], live_tick=4, recording=True)
    _checkpoint(tmp_path, tick=2, where=Position(0, 0))

    status, body = _http("/api/state/history/4")
    assert status == 404
    assert "4" in body["detail"]


def test_over_http_without_a_simulation(tmp_path):
    sim_state.world_state = None
    status, body = _http("/api/state/history/1")
    assert status == 503
    assert "detail" in body


# ---------------------------------------------------------------------------
# The writer: snapshots that no longer describe the run
# ---------------------------------------------------------------------------


def test_a_fresh_world_drops_every_earlier_snapshot(tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    for name in ("tick_0000.json", "tick_0003.json", "tick_0003.json.tmp"):
        (snapshots / name).write_text("{}")
    (snapshots / "notes.txt").write_text("kept")
    (tmp_path / "world_state.json").write_text("{}")

    assert drop_tick_snapshots(tmp_path) == 3
    assert sorted(p.name for p in snapshots.iterdir()) == ["notes.txt"]
    assert (tmp_path / "world_state.json").exists()


def test_a_resumed_run_keeps_its_own_past(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2, 3, 4, 5], live_tick=3)

    assert drop_tick_snapshots(tmp_path, after=3) == 2
    remaining = sorted(p.name for p in (tmp_path / "snapshots").iterdir())
    assert remaining == [f"tick_{tick:04d}.json" for tick in range(4)]


def test_nothing_is_dropped_from_a_folder_without_snapshots(tmp_path):
    assert drop_tick_snapshots(tmp_path) == 0
    assert drop_tick_snapshots(tmp_path, after=3) == 0
    assert not (tmp_path / "snapshots").exists()


def test_only_files_named_after_a_tick_are_dropped(tmp_path):
    _record(tmp_path, ticks=[0, 1, 2], live_tick=3)
    snapshots = tmp_path / "snapshots"
    (snapshots / "tick_0004.json").mkdir()  # a folder wearing a snapshot's name
    (snapshots / "tick_².json").write_text("{}")  # a digit look-alike
    (snapshots / "tick_0005.json").write_text("{}")  # sorts after both

    assert drop_tick_snapshots(tmp_path, after=1) == 2
    assert sorted(p.name for p in snapshots.iterdir()) == [
        "tick_0000.json",
        "tick_0001.json",
        "tick_0004.json",
        "tick_².json",
    ]


# ---------------------------------------------------------------------------
# The runner, end to end, in a folder that another run left behind
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_runner(config, tmp_path):
    """Run scripts/run.py for one tick, offline.

    No API key reaches it, so every model call fails at once and the run
    takes a fraction of a second.
    """
    return subprocess.run(
        [
            sys.executable,
            "scripts/run.py",
            "--config",
            str(config),
            "--ticks",
            "1",
            "--record",
            "--fast",
        ],
        cwd=REPO_ROOT,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout


def test_the_runner_drops_an_earlier_runs_snapshots_as_it_starts(tmp_path):
    state = tmp_path / "state"
    (state / "snapshots").mkdir(parents=True)
    for tick in range(5):
        (state / "snapshots" / f"tick_{tick:04d}.json").write_text("{}")
    config = tmp_path / "config.yaml"
    config.write_text(
        "initial_agent_count: 2\ngrid_width: 5\ngrid_height: 5\n"
        f'save_path: "{state}"\nlog_path: "{tmp_path / "logs"}"\nllm_max_tokens: 32\n'
    )

    # A new world: nothing of the earlier run is left to be served or replayed
    output = _run_runner(config, tmp_path)
    assert "Removed 5 tick snapshot(s) from an earlier run" in output
    assert [p.name for p in sorted((state / "snapshots").iterdir())] == [
        "tick_0000.json",
        "tick_0001.json",
    ]

    # A resume keeps its own past and drops what lies beyond it
    (state / "snapshots" / "tick_0005.json").write_text("{}")
    (state / "snapshots" / "tick_0007.json.tmp").write_text("{")
    output = _run_runner(config, tmp_path)
    assert "Resumed from saved state at tick 1" in output
    assert "Removed 2 tick snapshot(s) from an earlier run" in output
    assert [p.name for p in sorted((state / "snapshots").iterdir())] == [
        "tick_0000.json",
        "tick_0001.json",
        "tick_0002.json",
    ]

    # With nothing stale there is nothing to say
    assert "Removed" not in _run_runner(config, tmp_path)
