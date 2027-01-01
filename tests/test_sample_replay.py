"""The repository's synthetic sample, made by ``scripts/generate_test_replay.py``.

The sample is a run written by a script with the engine's own records and
exported by the real exporter, so that the examples and the tests have a
package without a recorded run. These tests hold it to what a reader is told
it is: labelled synthetic wherever a reader looks, and coherent, in that its
events, its snapshots and its run log agree with one another.
"""

from __future__ import annotations

import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import generate_test_replay as sample
from src.replay.errors import ExportError
from src.replay.legacy import LegacyExportError

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / "examples" / "replay" / "data" / "sample"
# What the sample records of where it lives: the fork, and the upstream beside it
REPOSITORY_URL = "https://github.com/ScopeCreep-Labs/agentciv"
UPSTREAM_URL = "https://github.com/agentciv/agentciv"
STAMPED = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ")


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _world(package: Path, tick: int) -> dict:
    return _json(package / "world" / f"tick_{tick:06d}.json")


def _events(package: Path, tick: int) -> list[dict]:
    return _json(package / "events" / f"tick_{tick:06d}.json")


def _structures(world: dict) -> list[tuple[int, int, str]]:
    return [
        (x, y, structure["structure_type"])
        for x, column in enumerate(world["tiles"])
        for y, tile in enumerate(column)
        for structure in tile["structures"]
    ]


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text)


def make_package(tmp_path: Path) -> tuple[Path, dict]:
    out = tmp_path / "sample"
    manifest = sample.write_package(out, repository_url=REPOSITORY_URL, upstream_url=UPSTREAM_URL)
    return out, manifest


# --- What the sample says it is ----------------------------------------------------------------


def test_a_package_says_it_is_synthetic_wherever_a_reader_looks(tmp_path):
    _, manifest = make_package(tmp_path)

    assert manifest["experiment"]["id"] == {
        "value": "synthetic-sample",
        "source": "supplied by the operator",
    }
    assert manifest["experiment"]["title"]["value"].startswith("Synthetic sample:")
    assert "not recorded from any model" in manifest["experiment"]["title"]["value"]
    first = manifest["limitations"][0]
    assert "scripts/generate_test_replay.py" in first["text"]
    assert "No model ran" in first["text"]
    assert manifest["models"]["provider"] == {
        "value": "synthetic",
        "source": "recorded: config.yaml",
    }
    assert "script" in manifest["models"]["backends"]["default"]["model_name"]
    # The export names the command that ran it, which for the sample is the script itself
    assert manifest["generated"]["by"].endswith("by way of scripts/generate_test_replay.py")
    assert manifest["source"]["repository_url"] == {
        "value": REPOSITORY_URL,
        "source": "supplied by the operator",
    }
    assert manifest["source"]["upstream_url"] == {
        "value": UPSTREAM_URL,
        "source": "supplied by the operator",
    }
    # The seed only the script can know, recorded as supplied; what no one can know of a run no engine ran is said so
    assert manifest["seed"] == {"value": 20261227, "source": "supplied by the operator"}
    assert {item["field"] for item in manifest["unavailable"]} == {
        "source.engine_version",
        "source.commit",
    }
    # The run's own files stay in its directory: the package holds what the viewer reads
    assert not (tmp_path / "sample" / "config.yaml").exists()
    assert not (tmp_path / "sample" / "run.log").exists()


def test_the_default_writes_the_older_layout_where_the_site_reads_it(tmp_path, monkeypatch):
    monkeypatch.setattr(sample, "PROJECT_ROOT", tmp_path)
    out = tmp_path / "src" / "frontend" / "public" / "replay_data"

    assert sample.main([]) == 0

    assert not (out / "manifest.json").exists()
    metadata = _json(out / "metadata.json")
    assert metadata["name"].startswith("Synthetic sample")
    assert [chunk["start_tick"] for chunk in metadata["event_chunks"]] == [0]
    assert metadata["event_chunks"][-1]["end_tick"] == 19
    assert metadata["snapshot_chunks"][0]["start_tick"] == 0
    assert (out / "chronicle.json").is_file() and (out / "messages.json").is_file()
    # Written over, as the older layout always has been, leaving nothing of the time before
    held = sorted(path.name for path in out.iterdir())
    assert sample.main([]) == 0
    assert sorted(path.name for path in out.iterdir()) == held


# --- The records agree with one another -------------------------------------------------------


def test_nothing_in_the_sample_is_an_anomaly_or_unreadable(tmp_path):
    _, manifest = make_package(tmp_path)

    assert manifest["anomalies"] == []
    assert manifest["reviewed_findings"] == []
    assert manifest["ticks"]["value"] == {"min": 0, "max": 19, "snapshots": 20}
    assert manifest["files"]["events"]["value"]["files"] == 20
    assert manifest["files"]["events"]["value"]["count"] > 300
    assert manifest["files"]["events"]["value"]["dropped"] == 0
    assert manifest["files"]["conversations"]["value"]["dropped"] == 0


def test_every_event_is_stamped_inside_its_tick_and_before_its_snapshot(tmp_path):
    out, manifest = make_package(tmp_path)
    index = {entry["path"]: entry for entry in manifest["files"]["index"]["value"]}

    for tick in range(20):
        events = _events(out, tick)
        stamps = [event["timestamp"] for event in events]
        assert stamps == sorted(stamps), f"tick {tick}: events out of order"
        assert all(event["tick"] == tick for event in events)
        assert stamps[0] >= sample.at(tick), f"tick {tick}: an event before the tick began"
        entry = index[f"world/tick_{tick:06d}.json"]
        assert entry["written_from"] == "recorded: the snapshot's written_at"
        written = _moment(entry["written_at"]).timestamp()
        assert stamps[-1] < written, f"tick {tick}: an event after its snapshot was written"
        if tick > 0:
            previous = _moment(index[f"world/tick_{tick - 1:06d}.json"]["written_at"]).timestamp()
            assert written - previous > 60, f"tick {tick}: snapshots written together"
    assert manifest["time"]["started"]["value"] == "2025-12-01T14:40:00Z"
    # The last event is the last tick's end, as the engine's own stamp writes it
    last = datetime.fromtimestamp(sample.at(19, sample.TICK_SECONDS - 2), UTC)
    assert manifest["time"]["completed"]["value"] == last.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_the_newcomer_arrives_with_the_tick_the_run_resumes_at(tmp_path):
    out, manifest = make_package(tmp_path)

    assert "5" not in _world(out, 11)["agents"]
    assert "5" in _world(out, 12)["agents"]
    assert manifest["viewer"]["agents"]["5"] == {"first_tick": 12, "last_tick": 19}
    assert manifest["viewer"]["agents"]["0"] == {"first_tick": 0, "last_tick": 19}
    arrivals = [event for event in _events(out, 12) if event["type"] == "agent_arrived"]
    assert [event["agent_id"] for event in arrivals] == [5]
    # Arriving with the tick, it has not taken a turn in it
    turns = [event for event in _events(out, 12) if event["type"] == "agentic_turn_start"]
    assert 5 not in [event["agent_id"] for event in turns] and len(turns) == 5
    # One intervention, the resume, from the run log
    assert len(manifest["interventions"]) == 1
    resume = manifest["interventions"][0]
    assert (resume["tick"], resume["what"], resume["source"]) == (
        12,
        "resumed from a saved state",
        "recorded: run.log",
    )
    assert [
        (s["from_tick"], s["to_tick"], s["ran_ticks"], s["ended"])
        for s in manifest["runtime"]["segments"]
    ] == [
        (0, 12, 12, True),
        (12, 20, 8, True),
    ]


def test_the_story_is_in_the_snapshots_and_the_events_alike(tmp_path):
    out, _ = make_package(tmp_path)

    # A rule accepted twice by tick 9, established at tick 10 by the third acceptance
    assert [
        (r["established"], len(r["accepted_by"])) for r in _world(out, 9)["collective_rules"]
    ] == [(False, 2)]
    assert [
        (r["established"], len(r["accepted_by"])) for r in _world(out, 10)["collective_rules"]
    ] == [(True, 3)]
    established = [
        (event["tick"], event["data"]["rule_id"])
        for tick in range(20)
        for event in _events(out, tick)
        if event["type"] == "rule_established"
    ]
    assert established == [(10, 0)]

    # What was built stands from its tick on, where the event says
    built = [
        (
            event["tick"],
            event["data"]["position"]["x"],
            event["data"]["position"]["y"],
            event["data"]["structure_type"],
        )
        for tick in range(20)
        for event in _events(out, tick)
        if event["type"] == "structure_built"
    ]
    assert [(tick, kind) for tick, _, _, kind in built] == [(6, "shelter"), (14, "storage")]
    for tick, x, y, kind in built:
        assert (x, y, kind) in _structures(_world(out, tick))
        assert (x, y, kind) not in _structures(_world(out, tick - 1))
    assert {(x, y, kind) for _, x, y, kind in built} <= set(_structures(_world(out, 19)))


def test_what_an_agent_gives_is_what_it_held(tmp_path):
    out, _ = make_package(tmp_path)
    gifts = [
        (event["agent_id"], event["data"]["target_agent_id"], event["data"]["resource_type"])
        for event in _events(out, 16)
        if event["type"] == "resource_given"
    ]
    assert len(gifts) == 1, "one gift, at tick 16"
    giver, receiver, resource = gifts[0]
    gathered = {
        event["agent_id"]
        for event in _events(out, 16)
        if event["type"] == "action_taken" and event["data"]["action"] == "gather"
    }
    for who in (giver, receiver):
        assert str(who) in _world(out, 16)["agents"]
    before = _world(out, 15)["agents"]
    after = _world(out, 16)["agents"]
    assert resource in before[str(giver)]["inventory"]
    # Each may also have gathered in its turn that tick; the gift is one item across
    assert (
        len(after[str(giver)]["inventory"])
        == len(before[str(giver)]["inventory"]) + (giver in gathered) - 1
    )
    assert (
        len(after[str(receiver)]["inventory"])
        == len(before[str(receiver)]["inventory"]) + (receiver in gathered) + 1
    )


def test_no_thought_carries_markup_and_one_is_long_enough_to_be_cut_short(tmp_path):
    """A run's thoughts are plain words: the engine strips a model's thinking before it records one."""
    out, _ = make_package(tmp_path)
    thoughts = [
        event["data"]["response"]
        for tick in range(20)
        for event in _events(out, tick)
        if event["type"] == "reasoning_step"
    ]
    assert len(thoughts) > 100
    assert all("<" not in thought for thought in thoughts), "no tag in a recorded thought"
    long_ones = [thought for thought in thoughts if len(thought) > 200]
    assert len(long_ones) == 1 and "written by the sample's script" in long_ones[0]


def test_each_tick_report_is_the_engine_s_own_count_of_that_tick_s_world(tmp_path):
    out, _ = make_package(tmp_path)
    for tick in range(20):
        reports = [event for event in _events(out, tick) if event["type"] == "watcher_tick_report"]
        assert len(reports) == 1, f"tick {tick}: one report"
        report = reports[0]["data"]
        world = _world(out, tick)
        assert report["population"]["total"] == len(world["agents"])
        assert report["structures"]["total"] == len(_structures(world))
        standing = [rule for rule in world["collective_rules"] if rule["established"]]
        assert report["rules"]["total_active"] == len(standing)


def test_the_run_log_is_two_segments_in_order(tmp_path):
    run = tmp_path / "run"
    sample.write_run(run)
    lines = (run / "run.log").read_text(encoding="utf-8").splitlines()

    stamps = [line[:19] for line in lines if STAMPED.match(line)]
    assert stamps == sorted(stamps)
    assert len(stamps) >= 21, "each tick and the resume carry the clock"
    ended = [i for i, line in enumerate(lines) if line.startswith("Simulation ended.")]
    resumed = [i for i, line in enumerate(lines) if "Resumed from tick 12" in line]
    assert len(ended) == 2 and len(resumed) == 1
    assert ended[0] < resumed[0] < ended[1]
    assert lines[ended[0]] == "Simulation ended. Ran 12 ticks (tick 0 -> 12)."
    assert lines[ended[1]] == "Simulation ended. Ran 8 ticks (tick 12 -> 20)."
    assert lines[resumed[0]].endswith("[agent_civilisation] INFO: Resumed from tick 12: 5 agents")


def test_a_short_run_has_no_resume_to_show(tmp_path):
    run = tmp_path / "short"
    sample.write_run(run, ticks=5)
    log = (run / "run.log").read_text(encoding="utf-8")
    assert "Resumed" not in log
    assert log.count("Simulation ended.") == 1
    assert "Ran 5 ticks (tick 0 -> 5)." in log


# --- The same run for a seed; the committed sample ---------------------------------------------


def test_the_run_is_the_same_for_a_seed_and_another_for_another(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    sample.write_run(a, seed=7)
    sample.write_run(b, seed=7)
    sample.write_run(c, seed=8)

    names = sorted(str(p.relative_to(a)) for p in a.rglob("*") if p.is_file())
    assert names == sorted(str(p.relative_to(b)) for p in b.rglob("*") if p.is_file())
    assert all((a / name).read_bytes() == (b / name).read_bytes() for name in names)
    assert any(
        (a / name).read_bytes() != (c / name).read_bytes() for name in names if "snapshots" in name
    )


def test_the_committed_sample_is_what_the_script_writes(tmp_path):
    assert (COMMITTED / "manifest.json").is_file(), "the repository's sample is not committed"
    committed = _json(COMMITTED / "manifest.json")
    # What only the operator knows is read from the committed manifest; everything else is written
    fresh = tmp_path / "fresh"
    sample.write_package(
        fresh,
        repository_url=committed["source"]["repository_url"]["value"],
        upstream_url=committed["source"]["upstream_url"]["value"],
    )

    written = sorted(str(p.relative_to(COMMITTED)) for p in COMMITTED.rglob("*") if p.is_file())
    assert written == sorted(str(p.relative_to(fresh)) for p in fresh.rglob("*") if p.is_file())
    for name in written:
        if name != "manifest.json":
            assert (COMMITTED / name).read_bytes() == (fresh / name).read_bytes(), name
    # The manifest is the same but for when it was written, from which commit, and the history
    # around the run's invented times
    now = _json(fresh / "manifest.json")
    for manifest in (committed, now):
        for field in ("at", "exporter_commit"):
            manifest["generated"][field] = None
        manifest["source"]["commit_window"] = None
    assert committed == now


# --- The command ------------------------------------------------------------------------------


def test_the_examples_command_writes_the_sample_and_replaces_only_a_package(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(sample, "PROJECT_ROOT", tmp_path)
    out = tmp_path / "examples" / "replay" / "data" / "sample"

    assert sample.main(["--examples"]) == 0
    committed = _json(COMMITTED / "manifest.json")
    written = _json(out / "manifest.json")
    assert written["experiment"] == committed["experiment"]
    assert written["limitations"] == committed["limitations"]
    # Where it says it lives, and what it says no one can know: as committed
    assert written["source"]["repository_url"] == committed["source"]["repository_url"]
    assert written["source"]["upstream_url"] == committed["source"]["upstream_url"]
    assert written["unavailable"] == committed["unavailable"]
    assert "Synthetic sample" in capsys.readouterr().out
    assert sample.main(["--examples"]) == 0, "written over, as it is a package"

    (out / "notes.txt").write_text("not the package's\n", encoding="utf-8")
    assert sample.main(["--examples"]) == 1
    error = capsys.readouterr().err
    assert "notes.txt" in error and "not replaced" in error
    assert (out / "notes.txt").read_text(encoding="utf-8") == "not the package's\n"
    assert (out / "manifest.json").is_file(), "and the package beside it is untouched"

    # A file kept in one of the package's own directories counts the same, by its path
    (out / "notes.txt").unlink()
    (out / "world" / "scratch.json").write_text("{}", encoding="utf-8")
    assert sample.main(["--examples"]) == 1
    assert "world/scratch.json" in capsys.readouterr().err
    assert (out / "world" / "scratch.json").is_file()

    # A manifest that cannot be read says nothing of what belongs there, so nothing is written over it
    (out / "world" / "scratch.json").unlink()
    (out / "manifest.json").write_text("{not json", encoding="utf-8")
    assert sample.main(["--examples"]) == 1
    assert "could not be read" in capsys.readouterr().err
    assert (out / "manifest.json").read_text(encoding="utf-8") == "{not json"


def test_a_directory_that_is_no_package_is_refused_by_name(tmp_path, capsys):
    out = tmp_path / "elsewhere"
    out.mkdir()
    (out / "report.html").write_text("<p>mine</p>\n", encoding="utf-8")

    assert sample.main(["--format", "1", "--output", str(out)]) == 1
    assert "report.html" in capsys.readouterr().err
    assert sample.main(["--format", "1", "--output", str(out), "--replace"]) == 1
    assert "not replaced" in capsys.readouterr().err
    assert [path.name for path in out.iterdir()] == ["report.html"]


def test_the_labels_a_reader_might_mistake_for_a_watcher_s_or_a_model_s_are_in_the_records_themselves(
    tmp_path,
):
    out, _ = make_package(tmp_path)
    chronicle = _json(out / "chronicle.json")
    narratives = [entry for entry in chronicle if entry["type"] == "narrative"]
    milestones = [entry for entry in chronicle if entry["type"] == "milestone"]
    assert len(narratives) == 2 and len(milestones) == 4
    # Not only in the limitations: where a reader meets the words, they say who wrote them
    assert all("no watcher ran" in entry["data"]["text"] for entry in narratives)
    assert all("sample's script" in entry["data"]["commentary"] for entry in milestones)
    spoken = [
        event
        for tick in range(20)
        for event in _events(out, tick)
        if event["type"] == "watcher_narrative"
    ]
    assert [event["data"]["source"] for event in spoken] == [
        f"{sample.COMMAND}: no watcher ran"
    ] * 2
    thought = next(
        event["data"]["response"]
        for tick in range(20)
        for event in _events(out, tick)
        if event["type"] == "reasoning_step" and len(event["data"]["response"]) > 200
    )
    assert "written by the sample's script" in thought


def test_a_package_is_not_written_into_the_site_s_directory_and_the_older_layout_not_over_a_package(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(sample, "PROJECT_ROOT", tmp_path)
    site = tmp_path / "src" / "frontend" / "public" / "replay_data"

    assert sample.main(["--format", "1"]) == 1
    assert "--output" in capsys.readouterr().err
    assert not site.exists(), "nothing written where the site reads"

    # A package's directory is refused for the older layout, which would leave the two in one place
    held = tmp_path / "held"
    sample.write_package(held)
    before = sorted(str(path.relative_to(held)) for path in held.rglob("*") if path.is_file())
    with pytest.raises(sample.SampleError) as refused:
        sample.write_older(held)
    assert "holds a package" in str(refused.value)
    assert (
        sorted(str(path.relative_to(held)) for path in held.rglob("*") if path.is_file()) == before
    )
    assert sample.main(["--output", str(held)]) == 1
    assert "holds a package" in capsys.readouterr().err


def test_the_seed_a_package_records_is_the_seed_it_was_made_from(tmp_path, capsys):
    out = tmp_path / "seven"
    manifest = sample.write_package(out, seed=7)
    assert manifest["seed"] == {"value": 7, "source": "supplied by the operator"}
    assert "from seed 7" in manifest["limitations"][-1]["text"]
    # A seed that is none is said so, not a traceback
    nowhere = tmp_path / "nowhere"
    assert sample.main(["--format", "1", "--output", str(nowhere), "--seed", "-1"]) == 1
    assert "--seed is a whole number from zero up." in capsys.readouterr().err
    assert not nowhere.exists()


def test_the_examples_command_takes_no_option_that_would_make_another_sample(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(sample, "PROJECT_ROOT", tmp_path)
    for option in (
        ["--seed", "7"],
        ["--ticks", "5"],
        ["--replace"],
        ["--output", str(tmp_path / "x")],
    ):
        assert sample.main(["--examples", *option]) == 1, option
        assert (
            "--examples writes the repository's sample as it is committed"
            in capsys.readouterr().err
        )
    assert not (tmp_path / "examples").exists()


def test_the_refusals_of_either_exporter_are_said_not_raised(tmp_path, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise ExportError("the export refused")

    monkeypatch.setattr(sample, "write_package", refuse)
    assert sample.main(["--format", "1", "--output", str(tmp_path / "pkg")]) == 1
    assert "the export refused" in capsys.readouterr().err
    assert not (tmp_path / "pkg").exists()

    def refuse_older(*args, **kwargs):
        raise LegacyExportError("No snapshots found. Nothing to export.")

    monkeypatch.setattr(sample, "write_older", refuse_older)
    assert sample.main(["--output", str(tmp_path / "older")]) == 1
    assert "No snapshots found" in capsys.readouterr().err


def test_the_run_is_written_nowhere_it_could_be_mistaken_for_one(tmp_path):
    """The synthetic run lives in a temporary directory, removed after the export."""
    left = lambda: sorted(
        path.name for path in Path(tempfile.gettempdir()).glob("agentciv-synthetic-run-*")
    )
    before = left()
    sample.write_package(tmp_path / "pkg")
    assert (tmp_path / "pkg" / "manifest.json").is_file()
    assert left() == before, "no synthetic run is left behind"
    kept = tmp_path / "kept"
    sample.write_package(tmp_path / "again", keep_run=kept)
    assert (kept / "run.log").is_file() and (kept / "simulation_state" / "snapshots").is_dir()
