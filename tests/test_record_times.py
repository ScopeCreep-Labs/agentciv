"""Tests that a record says when it was written, and that the export reads it."""

import json
import logging
import os
import re
import time

import pytest

from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import (
    append_bus_events,
    load_state,
    load_tick_snapshot,
    save_state,
    save_tick_snapshot,
)
from src.replay.package import _read_run_log, export_package
from src.types import BusEvent, BusEventType

AT = 1798349636.5


def _state(tick: int = 3):
    config = SimulationConfig(initial_agent_count=2, grid_width=5, grid_height=5)
    _world, state = generate_world(config)
    state.tick = tick
    return state


def _recorded_run(root, ticks: int = 3, with_times: bool = True, written=None) -> None:
    """A run directory with snapshots, a bus log and a run log, as the engine writes them.

    Every snapshot's ``written_at`` is set from ``written`` (a tick to the
    time it was written), five minutes apart where not said. ``with_times``
    false strips ``written_at`` from every snapshot, as a run from before the
    change would be.
    """
    state = _state()
    events = []
    for tick in range(ticks):
        state.tick = tick
        save_tick_snapshot(state, root / "simulation_state")
        events.append(
            BusEvent(
                type=BusEventType.TICK_START,
                tick=tick,
                timestamp=AT - 600 + tick * 300,
                agent_id=-1,
                data={},
            )
        )
    append_bus_events(events, root / "logs")
    if not with_times:
        for path in (root / "simulation_state" / "snapshots").glob("tick_*.json"):
            data = json.loads(path.read_text())
            data.pop("written_at", None)
            path.write_text(json.dumps(data), encoding="utf-8")
    # A run from before says nothing; only the ticks given a time of their own do
    times = (
        (written or {})
        if not with_times
        else {tick: AT + tick * 300 for tick in range(ticks)} | (written or {})
    )
    for tick, at in times.items():
        path = root / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json"
        path.write_text(
            json.dumps({**json.loads(path.read_text()), "written_at": at}), encoding="utf-8"
        )
    (root / "run.log").write_text(
        "2026-12-26 21:33:56 [agent_civilisation] INFO: AgenticLoop initialized\n"
        f"2026-12-26 21:{33 + ticks:02d}:00 [agent_civilisation] INFO: Saved\n"
        f"Simulation ended. Ran {ticks} ticks (tick 0 -> {ticks}).\n",
        encoding="utf-8",
    )


# --- The engine's records -----------------------------------------------------------------


def test_a_snapshot_and_a_checkpoint_say_when_they_were_written(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: AT)
    state = _state()

    save_tick_snapshot(state, tmp_path / "state")
    save_state(state, tmp_path / "state")

    snapshot = json.loads((tmp_path / "state" / "snapshots" / "tick_0003.json").read_text())
    checkpoint = json.loads((tmp_path / "state" / "world_state.json").read_text())
    assert snapshot["written_at"] == checkpoint["written_at"] == AT
    # It is the engine's clock, at the top level, beside the tick
    assert "written_at" not in snapshot["agents"]["0"]


def test_a_record_reads_the_same_with_or_without_the_time(tmp_path):
    state = _state()
    save_tick_snapshot(state, tmp_path / "state")
    save_state(state, tmp_path / "state")
    with_time = load_tick_snapshot(tmp_path / "state", 3)
    with_checkpoint = load_state(tmp_path / "state")

    for path in (
        tmp_path / "state" / "snapshots" / "tick_0003.json",
        tmp_path / "state" / "world_state.json",
    ):
        data = json.loads(path.read_text())
        data.pop("written_at")
        path.write_text(json.dumps(data), encoding="utf-8")

    without_time = load_tick_snapshot(tmp_path / "state", 3)
    without_checkpoint = load_state(tmp_path / "state")
    for loaded in (with_time, without_time):
        assert loaded is not None
        assert loaded.tick == 3 and sorted(loaded.agents) == sorted(state.agents)
        assert loaded.agents[0].position == state.agents[0].position
    assert with_checkpoint.tick == without_checkpoint.tick == 3


# --- The run log ----------------------------------------------------------------------------


def test_the_run_log_s_lines_carry_the_date():
    from scripts.run import configure_logging

    # Through the handler the script installs, with the test runner's own put aside
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers = []
    try:
        assert configure_logging("debug") == logging.DEBUG
        record = logging.LogRecord(
            "agent_civilisation", logging.INFO, "run.py", 1, "Resumed from tick 12", None, None
        )
        line = root.handlers[0].formatter.format(record)
    finally:
        root.handlers = handlers
        root.setLevel(level)
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[agent_civilisation\] INFO: Resumed from tick 12",
        line,
    ), line
    assert configure_logging("quiet") == logging.INFO


def test_a_dated_run_log_is_read_without_a_guess(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "2026-12-26 23:59:50 [a] INFO: one\n"
        "2026-12-27 00:00:05 [a] INFO: two, a day turned\n"
        "2026-12-27 10:00:00 [agent_civilisation] INFO: Resumed from tick 5: 3 agents\n"
        "2026-12-27 09:00:00 [a] INFO: the clock was put back an hour\n"
        "2026-12-27 09:00:10 [a] INFO: Saved\n"
        "Simulation ended. Ran 5 ticks (tick 5 -> 10).\n",
        encoding="utf-8",
    )

    read = _read_run_log(log)

    # 23:59:50 to 00:00:05 is 15 s; to 10:00:00 on the day after, 10 s more than 10 h
    assert read["wall_seconds"] == 15 + (10 * 3600 - 5) + 10
    assert read["resumes"] == [{"tick": 5, "at": "2026-12-27 10:00:00"}]
    assert [(s["from_tick"], s["to_tick"], s["seconds"], s["ended"]) for s in read["segments"]] == [
        (None, 5, 15, False),
        (5, 10, 10, True),
    ]
    assert read["dated_lines"] == read["stamped_lines"] > 0


def test_a_run_log_from_before_is_read_as_before(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "23:59:50 [a] INFO: one\n"
        "00:00:05 [a] INFO: two, a day turned by the size of the step\n"
        "00:00:06 [a] INFO: three, a line out of order is next\n"
        "00:00:04 [a] INFO: four, a little back\n"
        "00:00:07 [a] INFO: five\n",
        encoding="utf-8",
    )

    read = _read_run_log(log)

    assert read["wall_seconds"] == 17
    assert read["dated_lines"] < read["stamped_lines"]
    assert [(s["seconds"], s["ended"]) for s in read["segments"]] == [(17, False)]


def test_a_run_log_of_both_forms_reads_each_line_its_own_way(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "23:59:50 [a] INFO: one, from the engine before\n"
        "2026-12-27 00:00:05 [a] INFO: two, the first dated line places the day\n"
        "00:00:06 [a] INFO: three\n"
        "2026-12-28 00:00:05 [a] INFO: four, a day later\n",
        encoding="utf-8",
    )

    read = _read_run_log(log)

    # 15 s to the day after, 1 s more, then a day less one second to the day after that
    assert read["wall_seconds"] == 15 + 1 + 86399
    assert read["dated_lines"] < read["stamped_lines"]


def test_a_resume_s_time_is_the_date_and_the_time_where_the_log_has_them(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "2026-12-26 21:00:00 [a] INFO: start\n"
        "2026-12-26 22:26:24 [agent_civilisation] INFO: Resumed from tick 12: 3 agents\n"
        "Simulation ended. Ran 12 ticks (tick 12 -> 24).\n",
        encoding="utf-8",
    )
    assert _read_run_log(log)["resumes"] == [{"tick": 12, "at": "2026-12-26 22:26:24"}]


# --- The package ------------------------------------------------------------------------------


def test_the_index_says_when_each_tick_was_written_and_where_that_is_from(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, written={1: AT + 290.05, 2: AT + 290.1})
    # tick 0 at AT, tick 1 at AT + 290.05 s and tick 2 at AT + 290.1 s: the second shown to the second

    manifest = export_package(run, tmp_path / "package")

    world = {
        e["path"]: e for e in manifest["files"]["index"]["value"] if e["path"].startswith("world/")
    }
    assert [world[f"world/tick_{t:06d}.json"]["written_from"] for t in range(3)] == [
        "recorded: the snapshot's written_at"
    ] * 3
    assert [world[f"world/tick_{t:06d}.json"]["written_at"] for t in range(3)] == [
        "2026-12-27T05:33:56Z",
        "2026-12-27T05:38:46Z",
        "2026-12-27T05:38:46Z",
    ]
    # Nothing but a world file has a time of its own
    assert all(
        "written_at" not in e
        for e in manifest["files"]["index"]["value"]
        if not e["path"].startswith("world/")
    )


def test_the_anomalies_read_the_snapshot_s_own_time_and_say_so(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, written={1: AT + 599.8, 2: AT + 599.9})

    manifest = export_package(run, tmp_path / "package")

    bursts = [a for a in manifest["anomalies"] if a["kind"] == "snapshots_written_together"]
    assert [(a["ticks"], a["span_seconds"]) for a in bursts] == [([1, 2], 0.1)]
    assert bursts[0]["source"] == (
        "derived: the snapshots' own written_at; written under a second apart, where a tick of this run took longer"
    )
    assert bursts[0]["at"] == "2026-12-27T05:43:56Z"


def test_a_run_from_before_keeps_the_file_s_time_and_says_so(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, with_times=False)
    os_times = {t: AT + t * 300 for t in range(3)}
    for tick, at in os_times.items():
        os.utime(run / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json", (at, at))

    manifest = export_package(run, tmp_path / "package")

    world = {
        e["path"]: e for e in manifest["files"]["index"]["value"] if e["path"].startswith("world/")
    }
    assert {e["written_from"] for e in world.values()} == {"derived: the file's time"}
    assert world["world/tick_000002.json"]["written_at"] == "2026-12-27T05:43:56Z"


def test_a_run_of_both_kinds_reads_each_snapshot_its_own_way(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, with_times=False, written={2: AT + 899.9})
    for tick, at in {0: AT, 1: AT + 899.8}.items():
        os.utime(run / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json", (at, at))

    manifest = export_package(run, tmp_path / "package")

    world = {
        e["path"]: e for e in manifest["files"]["index"]["value"] if e["path"].startswith("world/")
    }
    assert world["world/tick_000000.json"]["written_from"] == "derived: the file's time"
    assert world["world/tick_000002.json"]["written_from"] == "recorded: the snapshot's written_at"
    burst = next(a for a in manifest["anomalies"] if a["kind"] == "snapshots_written_together")
    assert burst["ticks"] == [1, 2]
    assert burst["source"].startswith(
        "derived: written_at where the snapshots have it, file times where they do not"
    )


def test_the_fallback_times_read_the_snapshot_s_own_time(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, written={0: AT, 1: AT + 450, 2: AT + 901})
    (run / "logs" / "bus_events.jsonl").unlink()

    manifest = export_package(run, tmp_path / "package")

    assert manifest["time"]["started"] == {
        "value": "2026-12-27T05:33:56Z",
        "source": "recorded: the first snapshot's written_at",
    }
    assert manifest["time"]["completed"] == {
        "value": "2026-12-27T05:48:57Z",
        "source": "recorded: the last snapshot's written_at",
    }


def test_the_manifest_says_whether_the_run_log_had_dates(tmp_path):
    for dated, source in (
        (True, "derived: the run log's dated lines, from each segment's first to its last"),
        (False, "derived: the run log's timestamped lines, from each segment's first to its last"),
    ):
        run = tmp_path / ("dated" if dated else "undated")
        run.mkdir()
        _recorded_run(run)
        if not dated:
            log = run / "run.log"
            log.write_text(
                log.read_text(encoding="utf-8").replace("2026-12-26 ", ""),
                encoding="utf-8",
            )
        manifest = export_package(run, tmp_path / f"package-{dated}")
        assert manifest["runtime"]["running_seconds"]["source"] == source, dated
        assert manifest["runtime"]["wall_seconds"]["value"] > 0


# --- Orders of lines the first review found --------------------------------------------------


def _read(tmp_path, text):
    log = tmp_path / "run.log"
    log.write_text(text, encoding="utf-8")
    return _read_run_log(log)


def test_a_clock_put_back_across_midnight_is_a_clock_put_back(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-27 00:30:00 [a] INFO: one\n"
        "2026-12-26 23:30:00 [a] INFO: the clock put back an hour, across midnight\n"
        "2026-12-26 23:30:10 [a] INFO: two\n"
        "2026-12-27 00:31:00 [a] INFO: three\n",
    )
    # 10 s, then from 23:30:10 to 00:31:00; the time before the clock changed is not to be had
    assert read["wall_seconds"] == 10 + 3650


def test_a_line_of_an_earlier_date_at_nearly_the_same_time_moves_no_clock(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-27 10:00:00 [a] INFO: one\n"
        "2026-12-26 10:00:00 [a] INFO: out of order, a day back at the same time\n"
        "2026-12-27 10:00:05 [a] INFO: two\n",
    )
    assert read["wall_seconds"] == 5


def test_a_line_of_an_earlier_date_an_hour_behind_is_a_clock_put_back(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-27 10:00:00 [a] INFO: one\n"
        "2026-12-26 23:00:00 [a] INFO: the clock put back, across midnight\n"
        "2026-12-27 10:00:05 [a] INFO: two\n",
    )
    # From 23:00 to 10:00:05 the next day; the time before the clock changed is not to be had
    assert read["wall_seconds"] == 11 * 3600 + 5


def test_an_undated_day_turned_after_a_dated_line_turns_the_day_for_the_next_dated_one(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-27 23:59:50 [a] INFO: one\n"
        "00:00:05 [a] INFO: two, undated, a day turned\n"
        "2026-12-28 00:00:10 [a] INFO: three\n",
    )
    assert read["wall_seconds"] == 20
    assert read["dated_lines"] == 2 and read["stamped_lines"] == 3


def test_the_seasonal_clock_change_is_read_as_a_clock_put_back(tmp_path):
    # Where the clocks go back on 2026-11-07, local time runs 01:59:59, 01:00:00
    read = _read(
        tmp_path,
        "2026-11-07 01:59:50 [a] INFO: one\n"
        "2026-11-07 01:00:00 [a] INFO: the clocks went back\n"
        "2026-11-07 01:00:10 [a] INFO: two\n"
        "2026-11-07 01:59:55 [a] INFO: three\n",
    )
    # The 10 s before the change are not to be had; the rest is
    assert read["wall_seconds"] == 10 + 3585


def test_an_impossible_date_is_no_date(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-27 10:00:00 [a] INFO: one\n"
        "2026-13-45 10:00:05 [agent_civilisation] INFO: Resumed from tick 5: 3 agents\n",
    )
    assert read["resumes"] == [{"tick": 5, "at": "10:00:05"}]
    assert read["dated_lines"] == 1 and read["wall_seconds"] == 5


def test_a_mixed_log_says_how_its_days_were_placed(tmp_path):
    run = tmp_path / "mixed"
    run.mkdir()
    _recorded_run(run)
    log = run / "run.log"
    log.write_text(
        "21:33:56 [agent_civilisation] INFO: AgenticLoop initialized\n"
        + log.read_text(encoding="utf-8").split("\n", 1)[1],
        encoding="utf-8",
    )
    manifest = export_package(run, tmp_path / "package")
    assert manifest["runtime"]["running_seconds"]["source"] == (
        "derived: the run log's dated and undated lines (the first dated line is read as the same "
        "day, or the day after the last undated one, so days between them are not counted), from "
        "each segment's first to its last"
    )


def test_a_snapshot_whose_time_cannot_be_read_takes_its_file_s_time_and_says_so(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run)
    for tick, junk in {0: float("nan"), 1: "yesterday", 2: 10**20}.items():
        path = run / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json"
        path.write_text(
            json.dumps({**json.loads(path.read_text()), "written_at": junk}), encoding="utf-8"
        )
    os.utime(run / "simulation_state" / "snapshots" / "tick_0001.json", (AT + 300, AT + 300))
    (run / "logs" / "bus_events.jsonl").unlink()

    manifest = export_package(run, tmp_path / "package")

    world = {
        e["path"]: e for e in manifest["files"]["index"]["value"] if e["path"].startswith("world/")
    }
    assert {e["written_from"] for e in world.values()} == {
        "derived: the file's time; the snapshot's written_at could not be read"
    }
    assert world["world/tick_000001.json"]["written_at"] == "2026-12-27T05:38:56Z"
    unreadable = next(a for a in manifest["anomalies"] if a["kind"] == "snapshot_time_unreadable")
    assert unreadable["ticks"] == [0, 1, 2]
    # With no events to say, the first and the last snapshot say, by the file's time here
    assert manifest["time"]["started"]["source"] == "derived: the first snapshot's file time"


def test_the_fallback_times_name_each_snapshot_s_own_kind_of_time(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run, with_times=False, written={2: AT + 901})
    (run / "logs" / "bus_events.jsonl").unlink()

    manifest = export_package(run, tmp_path / "package")

    assert manifest["time"]["started"]["source"] == "derived: the first snapshot's file time"
    assert manifest["time"]["completed"] == {
        "value": "2026-12-27T05:48:57Z",
        "source": "recorded: the last snapshot's written_at",
    }


# --- The second review's cases ---------------------------------------------------------------


@pytest.mark.parametrize(
    "lines, seconds",
    [
        (
            [
                "2026-12-30 10:00:00 [a] INFO: one",
                "2026-12-27 10:00:05 [a] INFO: the clock corrected back three days",
                "2026-12-27 10:01:00 [a] INFO: two, which agrees with the date",
                "2026-12-27 10:02:00 [a] INFO: three",
            ],
            55 + 60,
        ),
        (
            [
                "2026-12-30 10:00:00 [a] INFO: one",
                "2026-12-28 09:00:00 [a] INFO: the clock corrected back a day and an hour",
                "2026-12-28 09:01:00 [a] INFO: two, which agrees with the date",
                "2026-12-28 09:02:00 [a] INFO: three",
            ],
            2 * 60,
        ),
    ],
)
def test_a_clock_corrected_back_by_more_than_a_day_is_believed_once_the_next_line_agrees(
    tmp_path, lines, seconds
):
    read = _read(tmp_path, "".join(line + "\n" for line in lines))

    assert read["wall_seconds"] == seconds
    assert read["dated_lines"] == read["stamped_lines"]


def test_the_wall_s_source_names_what_was_read(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run)
    (run / "run.log").unlink()
    (run / "logs" / "bus_events.jsonl").unlink()
    manifest = export_package(run, tmp_path / "package")
    assert manifest["runtime"]["wall_seconds"] == {
        "value": 600.0,
        "source": "derived: the first and the last snapshot's written_at",
    }

    before = tmp_path / "before"
    before.mkdir()
    _recorded_run(before, with_times=False)
    for tick in range(3):
        at = AT + tick * 300
        os.utime(before / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json", (at, at))
    (before / "run.log").unlink()
    (before / "logs" / "bus_events.jsonl").unlink()
    manifest = export_package(before, tmp_path / "package-before")
    assert manifest["runtime"]["wall_seconds"]["source"] == (
        "derived: the first and the last snapshot's file time"
    )

    # Ends of different kinds are each named; a run whose last snapshot is
    # written before its first, by the times at hand, has no wall to give
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    _recorded_run(mixed, with_times=False, written={2: AT + 901})
    for tick in (0, 1):
        at = AT + tick * 300
        os.utime(mixed / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json", (at, at))
    (mixed / "run.log").unlink()
    (mixed / "logs" / "bus_events.jsonl").unlink()
    manifest = export_package(mixed, tmp_path / "package-mixed")
    assert manifest["runtime"]["wall_seconds"]["source"] == (
        "derived: the first snapshot's file time and the last snapshot's written_at"
    )

    backwards = tmp_path / "backwards"
    backwards.mkdir()
    _recorded_run(backwards, written={2: AT - 1000})
    (backwards / "run.log").unlink()
    (backwards / "logs" / "bus_events.jsonl").unlink()
    manifest = export_package(backwards, tmp_path / "package-backwards")
    assert manifest["runtime"]["wall_seconds"]["value"] is None
    assert (
        "a copy without its times, or a clock that went back"
        in manifest["runtime"]["wall_seconds"]["reason"]
    )
    assert "runtime.wall_seconds" in {u["field"] for u in manifest["unavailable"]}


def test_the_latest_line_of_an_earlier_date_is_the_one_held(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-30 10:00:00 [a] INFO: one\n"
        "2026-12-28 10:00:00 [a] INFO: a first step back\n"
        "2026-12-27 10:00:00 [a] INFO: a second step back\n"
        "2026-12-27 10:01:00 [a] INFO: two, agreeing with the latest date\n"
        "2026-12-27 10:02:00 [a] INFO: three\n",
    )
    assert read["wall_seconds"] == 120


def test_a_line_without_a_date_between_the_held_line_and_the_one_that_agrees_is_read_once(tmp_path):
    read = _read(
        tmp_path,
        "2026-12-30 10:00:00 [a] INFO: one\n"
        "2026-12-27 10:00:05 [a] INFO: held\n"
        "10:00:30 [a] INFO: undated, read against the clock before the held line\n"
        "2026-12-27 10:01:00 [a] INFO: two, agreeing\n",
    )
    assert read["wall_seconds"] == 55
