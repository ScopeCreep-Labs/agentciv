"""Tests for the replay package format and its export command."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from src.config import SimulationConfig
from src.engine.environment import create_new_agent, generate_world
from src.engine.persistence import append_bus_events, append_messages, save_tick_snapshot
from src.replay.errors import ExportError, SecretFound
from src.replay.package import (
    ExportOptions,
    export_legacy,
    export_package,
)
from src.replay.secrets import find_secret
from src.types import BusEvent, BusEventType, MemoryEntry, Message, Position

ROOT = Path(__file__).resolve().parents[1]
# A fixed instant the synthetic run starts at, so that times can be asserted
BASE = 1798349636.0
ENDPOINT = "https://api.example.invalid/v1"
PRIVATE = "172.17.2.110"


def _write(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)


def _recorded_run(root: Path, ticks: int = 4) -> SimulationConfig:
    """A recorded run as the engine writes one, with the files a run directory holds.

    Three agents; a fourth arrives at tick 2. Snapshots are spaced five
    minutes apart by file time, except that ticks 1 and 2 were rewritten
    together a moment before tick 3 was written.
    """
    config = SimulationConfig(initial_agent_count=3, grid_width=6, grid_height=6)
    _world, state = generate_world(config)
    state_dir = root / "simulation_state"
    events: list[BusEvent] = []
    for tick in range(ticks):
        state.tick = tick
        if tick == 2:
            create_new_agent(state, config)
        for agent in state.agents.values():
            agent.position = Position(agent.position.x, min(agent.position.y + 1, 5))
            agent.memories.append(MemoryEntry(tick=tick, summary=f"Step of tick {tick}"))
        save_tick_snapshot(state, state_dir)
        at = BASE + tick * 300
        events.append(
            BusEvent(
                type=BusEventType.AGENTIC_TURN_START,
                tick=tick,
                timestamp=at,
                agent_id=0,
                data={"backend": "default", "triggers": ["resource_discovered"]},
            )
        )
        events.append(
            BusEvent(
                type=BusEventType.REASONING_STEP,
                tick=tick,
                timestamp=at + 1,
                agent_id=0,
                data={"step": 0, "response": f"Tick {tick}: <b>I think</b> & move."},
            )
        )
    # Beyond the snapshots: not part of the replay
    events.append(
        BusEvent(
            type=BusEventType.REASONING_STEP,
            tick=ticks + 5,
            timestamp=BASE + 9900,
            agent_id=0,
            data={"response": "later"},
        )
    )
    append_bus_events(events, root / "logs")
    append_messages(
        [
            Message(sender_id=0, receiver_id=1, content="Water is north", tick=1),
            Message(sender_id=1, receiver_id=0, content="Thank you", tick=2),
            Message(sender_id=2, receiver_id=-1, content="Hello all", tick=3),
            Message(sender_id=2, receiver_id=1, content="After the end", tick=ticks + 2),
        ],
        root / "logs",
    )
    chronicle = [
        {
            "type": "milestone",
            "tick": 1,
            "timestamp": BASE + 300,
            "data": {"name": "First words", "commentary": "Two met."},
        },
        {"type": "tick_report", "tick": 2, "timestamp": BASE + 600, "data": {"population": 4}},
    ]
    _write(root / "logs" / "chronicle.jsonl", "".join(json.dumps(e) + "\n" for e in chronicle))
    _write(
        root / "logs" / "events.jsonl",
        json.dumps({"type": "resource_discovered", "tick": 0, "agent_id": 0, "data": {}}) + "\n",
    )

    settings = {
        "grid_width": 6,
        "grid_height": 6,
        "initial_agent_count": 3,
        "rule_establishment_threshold": 0.6,
        "model_provider": "local",
        "model_name": "story-reasoning-gemma-a",
        "llm_temperature": 0.7,
        "llm_max_tokens": 12288,
        "llm_timeout_seconds": 300,
        "llm_tool_calling": True,
        "api_key_env_var": "AGENT_CIV_API_KEY",
        "llm_backends": {
            "minimax_m4": {
                "model_name": "MiniMax-M4",
                "llm_max_tokens": 16384,
                "llm_base_url": ENDPOINT,
                "api_key_env_var": "MINIMAX_API_KEY",
            }
        },
        "agent_backends": {"minimax_m4": "2-3"},
        "save_path": "./data/run/simulation_state",
        "log_path": "./data/run/logs",
        # Keys the engine ignores, which an operator may have added
        "local_server": f"http://{PRIVATE}:8080/v1",
        "watcher_webhook": "https://hooks.slack.com/services/T000/B000/XXXXsecret",
        "notes_path": "/home/alice/agentciv/notes.md",
    }
    _write(
        root / "config.yaml",
        "# Agent Civilisation — a test run on two models\n"
        f"# the local server is at http://{PRIVATE}:8080\n"
        + yaml.safe_dump(settings, sort_keys=False),
        encoding="utf-8",
    )
    _write(
        root / "run.log",
        "Agent Civilisation\n"
        "Config: data/run/config.yaml\n"
        "21:33:56 [agent_civilisation] INFO: AgenticLoop initialized\n"
        f"POST http://{PRIVATE}:8080/v1/chat/completions 200\n"
        "22:26:20 [agent_civilisation] INFO: Tick 11 done\n"
        "Simulation ended. Ran 12 ticks (tick 0 -> 12).\n"
        "22:26:24 [agent_civilisation] INFO: Resumed from tick 12: 3 agents\n"
        "23:59:50 [agent_civilisation.watcher] INFO: Report written\n"
        "Simulation ended. Ran 4 ticks (tick 12 -> 16).\n"
        "00:24:30 [agent_civilisation] INFO: Resumed from tick 16: 3 agents\n"
        "05:20:30 [agent_civilisation] INFO: Saved\n"
        "Simulation ended. Ran 30 ticks (tick 28 -> 58).\n",
    )
    _write(
        root / "llm_calls.jsonl",
        "".join(
            json.dumps({"model": "story-reasoning-gemma-a", "fallback": fallback, "seconds": 1.0})
            + "\n"
            for fallback in (False, False, True, False, True)
        ),
    )

    # A run from before a snapshot said when it was written: the file's time is
    # all the evidence there is. Five minutes apart, with ticks 1 and 2
    # rewritten just before tick 3
    for tick in range(ticks):
        path = state_dir / "snapshots" / f"tick_{tick:04d}.json"
        data = json.loads(path.read_text())
        data.pop("written_at", None)
        path.write_text(json.dumps(data), encoding="utf-8")
        at = BASE + tick * 300
        if tick in (1, 2):
            at = BASE + 2 * 300 + 290 + tick * 0.05
        os.utime(path, (at, at))
    return config


def _tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _texts(package: Path) -> dict[str, str]:
    return {
        str(p.relative_to(package)): p.read_text(encoding="utf-8")
        for p in sorted(package.rglob("*"))
        if p.is_file()
    }


def _every_text(package: Path) -> str:
    return "\n".join(_texts(package).values())


def _snapshot(run: Path, tick: int) -> dict:
    return json.loads(
        (run / "simulation_state" / "snapshots" / f"tick_{tick:04d}.json").read_text()
    )


def _run_in(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    _recorded_run(run)
    return run


# --- The shape of format one -----------------------------------------------------------


def test_the_package_has_the_shape_of_format_one(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(run, out)

    assert (manifest["format"], manifest["format_version"]) == ("agentciv-replay", 1)
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8")) == manifest
    names = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert names == [
        "agents/0/chunk_000000_000003.json",
        "agents/1/chunk_000000_000003.json",
        "agents/2/chunk_000000_000003.json",
        "agents/3/chunk_000002_000003.json",
        "checksums.json",
        "chronicle.json",
        "conversations/agent-0.json",
        "conversations/agent-1.json",
        "conversations/agent-2.json",
        "conversations/agent-3.json",
        "events/tick_000000.json",
        "events/tick_000001.json",
        "events/tick_000002.json",
        "events/tick_000003.json",
        "manifest.json",
        "world/tick_000000.json",
        "world/tick_000001.json",
        "world/tick_000002.json",
        "world/tick_000003.json",
    ]


def test_a_tick_file_holds_the_world_and_each_agent_without_its_long_lists(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    export_package(run, out, ExportOptions(agent_chunk_ticks=2))

    world = json.loads((out / "world" / "tick_000002.json").read_text())
    recorded = _snapshot(run, 2)
    assert (world["tick"], world["grid_width"], world["grid_height"]) == (2, 6, 6)
    assert world["tiles"] == recorded["tiles"]
    assert world["collective_rules"] == recorded["collective_rules"]
    assert sorted(world["agents"]) == ["0", "1", "2", "3"]
    # The long lists by name, not by the constant a break would empty with them: none in the world file
    long_lists = {"memories", "visited_tiles", "known_resources", "met_agents", "recent_actions"}
    for who, agent in world["agents"].items():
        assert not set(agent) & long_lists, who
        assert agent["position"] == recorded["agents"][who]["position"]
        assert agent["goals"] == recorded["agents"][who]["goals"]

    # The agent's whole record, as recorded, is one file per agent per range of ticks, and holds every long list
    def as_recorded(tick: int, who: str) -> dict:
        return _snapshot(run, tick)["agents"][who]

    assert json.loads((out / "agents" / "0" / "chunk_000000_000001.json").read_text()) == {
        "0": as_recorded(0, "0"),
        "1": as_recorded(1, "0"),
    }
    assert long_lists <= set(as_recorded(0, "0"))
    assert json.loads((out / "agents" / "0" / "chunk_000002_000003.json").read_text()) == {
        "2": as_recorded(2, "0"),
        "3": as_recorded(3, "0"),
    }
    assert json.loads((out / "agents" / "3" / "chunk_000002_000003.json").read_text()) == {
        "2": as_recorded(2, "3"),
        "3": as_recorded(3, "3"),
    }
    viewer = json.loads((out / "manifest.json").read_text())["viewer"]
    assert viewer["agents"] == {
        "0": {"first_tick": 0, "last_tick": 3},
        "1": {"first_tick": 0, "last_tick": 3},
        "2": {"first_tick": 0, "last_tick": 3},
        "3": {"first_tick": 2, "last_tick": 3},
    }
    assert viewer["grid"] == {
        "value": {"width": 6, "height": 6},
        "source": "recorded: the last snapshot",
    }


def test_events_are_one_file_per_tick_and_what_falls_outside_is_counted(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(run, out)

    events = json.loads((out / "events" / "tick_000001.json").read_text())
    assert [e["type"] for e in events] == ["agentic_turn_start", "reasoning_step"]
    assert all(e["tick"] == 1 for e in events)
    assert all(
        e["tick"] == 3 for e in json.loads((out / "events" / "tick_000003.json").read_text())
    )
    index = manifest["files"]["events"]["value"]
    assert (index["pattern"], index["first_tick"], index["last_tick"]) == (
        "events/tick_{tick:06d}.json",
        0,
        3,
    )
    assert (index["files"], index["count"], index["dropped"], index["from"]) == (
        4,
        8,
        1,
        "bus_events.jsonl",
    )


def test_conversations_are_split_per_agent_and_the_chronicle_is_whole(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(run, out)

    def said(who):
        return [
            m["content"]
            for m in json.loads((out / "conversations" / f"agent-{who}.json").read_text())
        ]

    assert said(0) == ["Water is north", "Thank you", "Hello all"]
    assert said(1) == ["Water is north", "Thank you", "Hello all"]
    assert said(2) == ["Hello all"]
    assert said(3) == ["Hello all"]  # a message to all reaches every agent alive at its tick
    # A message after the last snapshot has no tick to be shown at
    assert manifest["files"]["conversations"]["value"]["dropped"] == 1
    chronicle = [
        json.loads(line) for line in (run / "logs" / "chronicle.jsonl").read_text().splitlines()
    ]
    assert json.loads((out / "chronicle.json").read_text()) == chronicle


# --- What the manifest says, and how it knows --------------------------------------------


def test_every_field_of_the_manifest_is_recorded_derived_or_unavailable(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(
        run,
        out,
        ExportOptions(
            experiment_id="pilot-001", repository_url="https://github.com/example/agentciv"
        ),
    )

    def field(group, name):
        return manifest[group][name]

    # Recorded
    assert field("experiment", "title") == {
        "value": "Agent Civilisation — a test run on two models",
        "source": "recorded: config.yaml, first line",
    }
    assert field("experiment", "id") == {"value": "pilot-001", "source": "supplied by the operator"}
    assert field("time", "started") == {
        "value": "2026-12-27T05:33:56Z",
        "source": "recorded: the first bus event's timestamp",
    }
    assert field("time", "completed") == {
        "value": "2026-12-27T05:48:57Z",
        "source": "recorded: the last bus event's timestamp",
    }
    assert manifest["ticks"] == {
        "value": {"min": 0, "max": 3, "snapshots": 4},
        "source": "recorded: the snapshots",
    }
    assert field("source", "repository_url") == {
        "value": "https://github.com/example/agentciv",
        "source": "supplied by the operator",
    }
    assert manifest["models"]["provider"] == {"value": "local", "source": "recorded: config.yaml"}
    assert manifest["models"]["backends"]["minimax_m4"] == {
        "model_name": "MiniMax-M4",
        "llm_max_tokens": 16384,
    }
    assert manifest["models"]["backends"]["default"]["model_name"] == "story-reasoning-gemma-a"
    assert manifest["models"]["agents_assigned"] == {"minimax_m4": "2-3"}
    assert manifest["viewer"]["rule_establishment_threshold"] == {
        "value": 0.6,
        "source": "recorded: config.yaml",
    }
    version = manifest["generated"]["exporter_version"]
    assert set(version) in ({"value", "source"}, {"value", "reason"})

    # Derived, with the rule
    assert field("runtime", "running_seconds") == {
        "value": (52 * 60 + 24) + (93 * 60 + 26) + (4 * 60 * 60 + 56 * 60),
        "source": "derived: the run log's timestamped lines, from each segment's first to its last",
    }
    assert field("runtime", "wall_seconds") == {
        "value": 7 * 60 * 60 + 46 * 60 + 34,
        "source": "derived: the run log's first and last timestamped lines",
    }
    window = field("source", "commit_window")
    assert window["source"].startswith("derived: the history of the repository at export")
    assert isinstance(window["value"], dict) and isinstance(window["value"]["during"], list)
    assert {"before", "after", "during"} <= set(window["value"])
    assert manifest["config_keys_left_out"]["value"] == [
        "local_server",
        "notes_path",
        "watcher_webhook",
    ]

    # Unavailable, with the reason, and listed
    assert manifest["seed"] == {
        "value": None,
        "reason": "the engine has no seed: the world is generated unseeded",
    }
    assert field("source", "commit") == {
        "value": None,
        "reason": "the run does not record the commit it ran with; see commit_window",
    }
    assert manifest["source"]["engine_version"] == {
        "value": None,
        "reason": "the run does not record the version of the engine that ran it",
    }
    assert field("source", "upstream_url") == {
        "value": None,
        "reason": "no upstream recorded; pass --upstream-url",
    }
    listed = {u["field"] for u in manifest["unavailable"]}
    assert {"seed", "source.commit", "source.engine_version", "source.upstream_url"} <= listed

    # Over every group: nothing marked unavailable holds a value, nothing with
    # a value has a reason, and every field with no value is listed
    def fields_of(node, where=""):
        for name, entry in node.items():
            path = f"{where}.{name}" if where else name
            if isinstance(entry, dict) and set(entry) in ({"value", "source"}, {"value", "reason"}):
                yield path, entry
            elif isinstance(entry, dict):
                yield from fields_of(entry, path)

    seen = dict(fields_of(manifest))
    assert {"ticks", "seed", "config", "files.index", "generated.exporter_commit"} <= set(seen)
    for path, entry in seen.items():
        if entry["value"] is None:
            assert "reason" in entry and path in listed, path
        else:
            assert "reason" not in entry and entry["source"], path
    assert listed == {path for path, entry in seen.items() if entry["value"] is None}


def test_resumes_rewritten_snapshots_and_fallbacks_are_reported_as_observed(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(
        run, out, ExportOptions(interventions=["tick=16: a rule fix, applied by hand"])
    )

    # By tick; at one tick, what the log recorded stands before what was supplied
    assert manifest["interventions"] == [
        {
            "tick": 12,
            "what": "resumed from a saved state",
            "source": "recorded: run.log",
            "at": "22:26:24",
        },
        {
            "tick": 16,
            "what": "resumed from a saved state",
            "source": "recorded: run.log",
            "at": "00:24:30",
        },
        {
            "tick": 16,
            "what": "a rule fix, applied by hand",
            "source": "supplied by the operator",
            "at": None,
        },
    ]
    assert [(a["kind"], a.get("ticks")) for a in manifest["anomalies"]] == [
        ("snapshots_written_together", [1, 2]),
        ("model_calls_lost_to_a_fallback", None),
    ]
    rewritten = manifest["anomalies"][0]
    assert rewritten["source"].startswith("derived") and rewritten["at"] == "2026-12-27T05:48:46Z"
    assert rewritten["span_seconds"] == 0.05
    fallback = next(
        a for a in manifest["anomalies"] if a["kind"] == "model_calls_lost_to_a_fallback"
    )
    assert (fallback["count"], fallback["of"]) == (2, 5)
    assert all(a["source"].startswith("derived") for a in manifest["anomalies"])


def test_the_operator_supplies_what_only_the_operator_knows(tmp_path):
    run = _run_in(tmp_path)
    (run / "run.log").unlink()
    (run / "llm_calls.jsonl").unlink()
    out = tmp_path / "package"

    manifest = export_package(
        run,
        out,
        ExportOptions(
            title="Twelve agents, three models",
            limitations=["thinking left on; a tick took minutes"],
        ),
    )

    assert manifest["experiment"]["title"] == {
        "value": "Twelve agents, three models",
        "source": "supplied by the operator",
    }
    assert manifest["experiment"]["id"]["value"] is None
    assert manifest["limitations"] == [
        {"text": "thinking left on; a tick took minutes", "source": "supplied by the operator"}
    ]
    # With no run log the running time is not to be had, and the wall time comes from the events
    assert manifest["runtime"]["running_seconds"] == {
        "value": None,
        "reason": "the run kept no log to read the segments from",
    }
    assert manifest["runtime"]["wall_seconds"] == {
        "value": 3 * 300 + 1,
        "source": "derived: the first and last bus event timestamps",
    }
    assert [(a["kind"], a["ticks"]) for a in manifest["anomalies"]] == [
        ("snapshots_written_together", [1, 2])
    ]
    repository = manifest["source"]["repository_url"]
    assert set(repository) in ({"value", "source"}, {"value", "reason"})


def test_the_index_of_files_matches_what_is_on_the_disk(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    manifest = export_package(run, out)

    index = manifest["files"]["index"]["value"]
    listed = {entry["path"]: entry for entry in index}
    on_disk = {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()} - {
        "manifest.json",
        "checksums.json",
    }
    assert set(listed) == on_disk
    for path, entry in listed.items():
        data = (out / path).read_bytes()
        assert entry["bytes"] == len(data), path
        assert entry["sha256"] == hashlib.sha256(data).hexdigest(), path
    assert manifest["files"]["checksums"]["value"] == {
        "path": "checksums.json",
        "algorithm": "sha256",
        "format": "<hex digest>  <path>, one per line, sorted by path, as sha256sum writes",
    }
    lines = (out / "checksums.json").read_text().splitlines()
    assert lines == [f"{entry['sha256']}  {entry['path']}" for entry in index]


# --- What must never leave the run ------------------------------------------------------


def test_no_endpoint_key_name_or_private_address_is_exported(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    export_package(run, out)

    everything = _every_text(out)
    for secret in (
        ENDPOINT,
        PRIVATE,
        "MINIMAX_API_KEY",
        "AGENT_CIV_API_KEY",
        "api.example.invalid",
        "llm_base_url",
        "api_key_env_var",
        "./data/run",
        "hooks.slack.com",
        "/home/alice",
    ):
        assert secret not in everything, secret
    config = json.loads((out / "manifest.json").read_text())["config"]["value"]
    assert (
        "llm_base_url" not in config
        and "api_key_env_var" not in config["llm_backends"]["minimax_m4"]
    )
    assert "save_path" not in config and "log_path" not in config and "local_server" not in config


@pytest.mark.parametrize(
    "leak, kind",
    [
        (f"the server is at http://{PRIVATE}:8080/v1", "private address"),
        ("the box at 10.0.0.5 answers", "private address"),
        ("key sk-abcdefghijklmnopqrstuvwxyz012345", "key"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345", "authentication header"),
        ("Bearer tok123456", "authentication header"),
        ("http://user:hunter2@example.com/x", "address with a user name and password"),
        ("see http://model.internal:8080", "private address"),
        ("on localhost:8000", "private address"),
        ("http://llm-router:8080/v1", "private address"),
        ("http://[fd00::10]:8080", "private address"),
        ("at fe80::1 now", "private address"),
        ("http://model.corp", "private address"),
        ("http://2130706433/", "private address"),
        ("reached 100.64.0.1 at last", "private address"),
        ("x-auth-token: abcdefghijklmnop", "key"),
        ("token ghp_" + "a" * 36, "key"),
        ("AWS_SECRET_ACCESS_KEY=abcdefghijklmnop", "key"),
        ('{"password": "abcdefghij"}', "key"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private key"),
        ("https://hooks.slack.com/services/T000/B000/XXXXsecret", "key"),
        ("the notes are in /home/alice/notes.md", "local path"),
    ],
)
def test_a_secret_in_the_record_refuses_the_package_without_repeating_it(tmp_path, leak, kind):
    run = _run_in(tmp_path)
    with open(run / "logs" / "bus_events.jsonl", "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "type": "reasoning_step",
                    "tick": 1,
                    "timestamp": BASE + 301,
                    "agent_id": 1,
                    "data": {"response": leak},
                }
            )
            + "\n"
        )
    out = tmp_path / "package"

    with pytest.raises(SecretFound) as refused:
        export_package(run, out)

    assert refused.value.file == "events/tick_000001.json"
    assert refused.value.kind == kind
    assert refused.value.place == "record 2 of the array"
    message = str(refused.value)
    for part in (leak, "hunter2", "sk-", "ghp_", "abcdefghij"):
        assert part not in message
    # Nothing is left behind: a package with a secret in it exists nowhere
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["run"]


def test_a_finding_the_operator_has_looked_at_is_kept_and_recorded(tmp_path):
    run = _run_in(tmp_path)
    with open(run / "logs" / "bus_events.jsonl", "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "type": "reasoning_step",
                    "tick": 1,
                    "timestamp": BASE + 301,
                    "agent_id": 1,
                    "data": {"response": "I read about localhost once."},
                }
            )
            + "\n"
        )
    out = tmp_path / "package"

    with pytest.raises(SecretFound) as refused:
        export_package(run, out)
    where = f"{refused.value.file}@{refused.value.offset}"

    manifest = export_package(run, out, ExportOptions(accept=[f"{where}: the word in a thought"]))

    assert manifest["reviewed_findings"] == [
        {
            "file": refused.value.file,
            "kind": "private address",
            "offset": refused.value.offset,
            "place": "record 2 of the array",
            "note": "the word in a thought",
            "source": "supplied by the operator: looked at, and kept",
        }
    ]
    assert "I read about localhost once." in _every_text(out)


def test_an_acceptance_that_matches_nothing_and_a_second_secret_are_refused(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    with pytest.raises(ExportError) as nothing:
        export_package(run, out, ExportOptions(accept=["events/tick_000001.json@40"]))
    assert "Nothing was found at events/tick_000001.json@40" in str(nothing.value)

    with open(run / "logs" / "bus_events.jsonl", "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "type": "reasoning_step",
                    "tick": 1,
                    "timestamp": BASE + 301,
                    "agent_id": 1,
                    "data": {"response": "localhost, and then the box at http://10.9.9.9/"},
                }
            )
            + "\n"
        )
    first = find_secret("localhost, and then the box at http://10.9.9.9/")
    assert first is not None
    with pytest.raises(SecretFound) as second:
        export_package(
            run, out, ExportOptions(accept=[f"events/tick_000001.json@{first[1] + 123}"])
        )
    assert second.value.kind == "private address"
    assert not out.exists()


def test_what_the_operator_writes_is_refused_not_accepted(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    with pytest.raises(SecretFound) as refused:
        export_package(
            run, out, ExportOptions(limitations=[f"the model server was at http://{PRIVATE}:8080"])
        )

    assert (refused.value.file, refused.value.kind) == ("--limitation", "private address")
    assert PRIVATE not in str(refused.value)
    assert not out.exists()


def test_the_run_is_untouched_however_the_directories_are_given(tmp_path):
    run = _run_in(tmp_path)
    before = _tree(run)
    out = tmp_path / "package"

    # The state directory is accepted as the input, and still finds the logs and the config
    manifest = export_package(run / "simulation_state", out)
    assert manifest["experiment"]["title"]["source"] == "recorded: config.yaml, first line"
    assert manifest["files"]["events"]["value"]["count"] == 8
    assert _tree(run) == before

    # Nothing is written inside the run, from either form of input, with or without --replace
    for given in (run, run / "simulation_state"):
        for target in (run / "package", run / "logs", run / "simulation_state" / "x"):
            with pytest.raises(ExportError) as inside:
                export_package(given, target)
            assert "inside the run" in str(inside.value)
            with pytest.raises(ExportError) as inside_replace:
                export_package(given, target, ExportOptions(replace=True))
            assert "inside the run" in str(inside_replace.value)
    assert not (run / "package").exists()

    # Nor over it
    with pytest.raises(ExportError) as over:
        export_package(run, tmp_path, ExportOptions(replace=True))
    assert "could replace" in str(over.value)
    assert _tree(run) == before
    assert (out / "manifest.json").exists()


def test_a_used_output_directory_is_refused_unless_it_holds_a_package_to_replace(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"
    out.mkdir()
    (out / "thesis.tex").write_text("not a package")

    with pytest.raises(ExportError) as refused:
        export_package(run, out)
    assert "--replace" in str(refused.value)
    with pytest.raises(ExportError) as not_a_package:
        export_package(run, out, ExportOptions(replace=True))
    assert "not a package" in str(not_a_package.value)
    assert (out / "thesis.tex").exists()

    (out / "thesis.tex").unlink()
    export_package(run, out)
    (out / "left-over.json").write_text("{}")
    export_package(run, out, ExportOptions(replace=True))
    assert not (out / "left-over.json").exists()
    assert not list(tmp_path.glob(".package.old.*")) and not list(tmp_path.glob(".package.*.tmp"))


def test_a_package_is_left_with_the_mode_of_a_directory_made_by_hand(tmp_path):
    run = _run_in(tmp_path)
    before = os.umask(0o027)
    try:
        export_package(run, tmp_path / "package")
    finally:
        os.umask(before)
    # Not the private mode of the work directory it was written in: a web
    # server running as another user has to read a published package
    assert os.stat(tmp_path / "package").st_mode & 0o777 == 0o777 & ~0o027
    assert os.stat(tmp_path / "package" / "manifest.json").st_mode & 0o777 == 0o666 & ~0o027
    assert not list(tmp_path.glob(".package.*"))


def test_a_package_whose_mode_cannot_be_set_leaves_the_one_it_was_to_replace_in_place(
    tmp_path, monkeypatch
):
    run = _run_in(tmp_path)
    out = tmp_path / "package"
    export_package(run, out)
    (out / "kept.txt").write_text("the package that was there")
    chmod = Path.chmod

    def refusing(path: Path, mode: int, **kwargs):
        if path.name.startswith(".package.") and path.suffix == ".tmp":
            raise PermissionError("not yours to change")
        return chmod(path, mode, **kwargs)

    monkeypatch.setattr(Path, "chmod", refusing)
    with pytest.raises(ExportError) as failed:
        export_package(run, out, ExportOptions(replace=True))
    assert "could not be put in place" in str(failed.value)
    assert (out / "kept.txt").read_text() == "the package that was there", "the old package is back"
    assert not list(tmp_path.glob(".package.*")), "and nothing is left beside it"


def test_a_work_directory_a_killed_export_left_is_removed_and_an_output_path_that_is_a_file_is_refused(
    tmp_path,
):
    run = _run_in(tmp_path)
    out = tmp_path / "package"
    stale = tmp_path / f".package.{2**22 + 7}.killed0.tmp"  # a process that is not running
    stale.mkdir()
    (stale / "world").mkdir()
    (stale / "world" / "tick_000000.json").write_text("{}")

    export_package(run, out)

    assert not stale.exists()
    a_file = tmp_path / "a_file"
    a_file.write_text("x")
    with pytest.raises(ExportError) as refused:
        export_package(run, a_file)
    assert "is a file" in str(refused.value)


# --- Records that cannot be read -----------------------------------------------------------


@pytest.mark.parametrize(
    "damage, said",
    [
        ("config", ("config.yaml", "cannot be read")),
        ("array", ("tick_0002.json", "world state")),
        ("misnamed", ("tick_0009.json", "disagree")),
        ("bad_key", ("'x9'", "not a number")),
        ("backends", ("llm_backends", "not a mapping")),
    ],
)
def test_a_record_that_cannot_be_read_is_named_not_crashed(tmp_path, damage, said):
    run = _run_in(tmp_path)
    snapshots = run / "simulation_state" / "snapshots"
    if damage == "config":
        (run / "config.yaml").write_text("model_name: [unclosed", encoding="utf-8")
    elif damage == "array":
        (snapshots / "tick_0002.json").write_text("[1, 2]", encoding="utf-8")
    elif damage == "misnamed":
        (snapshots / "tick_0003.json").rename(snapshots / "tick_0009.json")
    elif damage == "bad_key":
        snapshot = _snapshot(run, 1)
        snapshot["agents"]["x9"] = snapshot["agents"].pop("2")
        (snapshots / "tick_0001.json").write_text(json.dumps(snapshot), encoding="utf-8")
    else:
        config = yaml.safe_load((run / "config.yaml").read_text())
        config["llm_backends"] = ["minimax_m4"]
        (run / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")

    with pytest.raises(ExportError) as refused:
        export_package(run, tmp_path / "package")

    assert all(part in str(refused.value) for part in said), str(refused.value)
    assert not (tmp_path / "package").exists()


def test_lines_that_are_not_records_are_counted(tmp_path):
    run = _run_in(tmp_path)
    with open(run / "logs" / "messages.jsonl", "a", encoding="utf-8") as f:
        f.write("just words\n[1, 2]\n")
    manifest = export_package(run, tmp_path / "package")
    unreadable = next(a for a in manifest["anomalies"] if a["kind"] == "unreadable_lines")
    assert (unreadable["file"], unreadable["count"]) == ("messages.jsonl", 2)


def test_a_configuration_that_is_not_settings_says_so(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    (run / "config.yaml").write_text("- a\n- list\n", encoding="utf-8")
    manifest = export_package(run, out)

    assert manifest["config"]["value"] is None
    assert "not a mapping" in manifest["config"]["reason"]
    assert (
        manifest["models"]["value"] is None
        and manifest["models"]["reason"] == manifest["config"]["reason"]
    )
    assert {"config", "models", "viewer.rule_establishment_threshold"} <= {
        u["field"] for u in manifest["unavailable"]
    }


def test_times_come_from_the_first_and_last_event_whatever_their_order(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"

    lines = (run / "logs" / "bus_events.jsonl").read_text().splitlines()
    (run / "logs" / "bus_events.jsonl").write_text(
        "\n".join([lines[-2], *lines[:-2], lines[-1]]) + "\n"
    )
    manifest = export_package(run, out)

    assert manifest["time"]["started"]["value"] == "2026-12-27T05:33:56Z"
    assert manifest["time"]["completed"]["value"] == "2026-12-27T05:48:57Z"


def test_a_run_without_logs_still_exports_and_names_what_is_missing(tmp_path):
    run = _run_in(tmp_path)
    for name in ("bus_events.jsonl", "events.jsonl", "messages.jsonl", "chronicle.jsonl"):
        (run / "logs" / name).unlink()
    out = tmp_path / "package"

    manifest = export_package(run, out)

    assert not (out / "events").exists()
    assert not (out / "conversations").exists()
    assert not (out / "chronicle.json").exists()
    files = manifest["files"]
    assert files["events"]["value"] is None and files["conversations"]["value"] is None
    assert files["chronicle"]["value"] is None
    assert {"files.events", "files.conversations", "files.chronicle"} <= {
        u["field"] for u in manifest["unavailable"]
    }
    assert manifest["time"]["started"]["source"] == "derived: the first snapshot's file time"


# --- What the file times and the run log show -------------------------------------------


def test_snapshots_written_together_are_read_from_their_file_times():
    from src.replay.package import _written_anomalies

    def kinds(times):
        return [
            (a["kind"], a["ticks"], a.get("written_after_ticks")) for a in _written_anomalies(times)
        ]

    steady = {tick: BASE + tick * 300 for tick in range(11)}
    # A run too fast to tell says nothing
    assert _written_anomalies({tick: BASE + tick * 0.4 for tick in range(11)}) == []
    # Ticks 8 to 10 written together, a moment before tick 10 was due
    together = steady | {t: BASE + 3000 - (10 - t) * 0.05 for t in (8, 9, 10)}
    assert kinds(together) == [("snapshots_written_together", [8, 9, 10], None)]
    assert _written_anomalies(together)[0]["span_seconds"] == 0.1
    assert _written_anomalies(together)[0]["at"] == "2026-12-27T06:23:56Z"
    # One tick rewritten after the run had moved on: no burst, and written
    # after every later tick
    lone = steady | {5: BASE + 3001}
    assert kinds(lone) == [("snapshot_written_after_later_ticks", [5], [6, 7, 8, 9, 10])]
    # Several rewritten while the run had reached tick 27: the burst and no
    # tick outside it, whatever the order of the file times
    late = {tick: BASE + tick * 300 for tick in range(28)}
    advanced = late | {t: BASE + 6000 + (t - 12) * 0.05 for t in (12, 13, 14, 15, 16)}
    found = _written_anomalies(advanced)
    assert [a["ticks"] for a in found if a["kind"] == "snapshots_written_together"] == [
        [12, 13, 14, 15, 16]
    ]
    assert [a["ticks"] for a in found if a["kind"] == "snapshot_written_after_later_ticks"] == [
        [12],
        [13],
        [14],
        [15],
        [16],
    ]
    assert all(a["span_seconds"] >= 0 for a in found if "span_seconds" in a)


def test_a_segment_cut_short_ends_where_the_next_begins_and_a_line_out_of_order_is_no_day(tmp_path):
    from src.replay.package import _read_run_log

    log = "21:00:00 [a] INFO: start\n22:00:00 [a] INFO: last before the crash\n"
    log += "23:00:00 [a] INFO: Resumed from tick 5: 3 agents\n23:00:10 [a] INFO: Saved\n"
    log += "Simulation ended. Ran 5 ticks (tick 5 -> 10).\n"
    path = tmp_path / "run.log"
    path.write_text(log, encoding="utf-8")
    segments = _read_run_log(path)["segments"]
    assert [(s["from_tick"], s["to_tick"], s["seconds"], s["ended"]) for s in segments] == [
        (None, 5, 3600, False),
        (5, 10, 10, True),
    ]
    # A segment that never said where it began is given the tick its ending line names
    whole = "21:00:00 [a] INFO: start\n23:00:10 [a] INFO: Saved\nSimulation ended. Ran 5 ticks (tick 0 -> 5).\n"
    path.write_text(whole, encoding="utf-8")
    assert [
        (s["from_tick"], s["to_tick"], s["seconds"]) for s in _read_run_log(path)["segments"]
    ] == [(0, 5, 7210)]
    # A report that quotes the phrase is not a resume
    quoting = "21:00:00 [a] INFO: start\n21:00:30 [agent_civilisation.watcher] INFO: the report cites 'Resumed from tick 4'\nSimulation ended. Ran 5 ticks (tick 0 -> 5).\n"
    path.write_text(quoting, encoding="utf-8")
    read = _read_run_log(path)
    assert (
        read["resumes"] == []
        and len(read["segments"]) == 1
        and read["segments"][0]["seconds"] == 30
    )
    # A stamp a second behind the one before is a line out of order, not a day turned
    odd = "10:00:00 [a] INFO: one\n10:00:10 [a] INFO: two\n10:00:09 [a] INFO: three\n10:00:12 [a] INFO: four\n"
    path.write_text(odd, encoding="utf-8")
    assert _read_run_log(path)["wall_seconds"] == 12
    # A stamp nearly a day behind is a day turned
    turned = "23:59:50 [a] INFO: one\n23:59:59 [a] INFO: two\n00:00:00 [a] INFO: three\n00:00:01 [a] INFO: four\n"
    path.write_text(turned, encoding="utf-8")
    assert _read_run_log(path)["wall_seconds"] == 11
    path.unlink()


# --- The older layout --------------------------------------------------------------------


def test_the_older_layout_is_still_written_under_format_zero(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "legacy"

    summary = export_legacy(run / "simulation_state", out, chunk_size=3, name="Test Civilisation")

    assert sorted(p.name for p in out.iterdir()) == [
        "chronicle.json",
        "events",
        "messages.json",
        "metadata.json",
        "snapshots",
    ]
    metadata = json.loads((out / "metadata.json").read_text())
    assert set(metadata) == {
        "name",
        "min_tick",
        "max_tick",
        "total_ticks",
        "agent_count",
        "grid_width",
        "grid_height",
        "total_events",
        "total_messages",
        "total_chronicle_entries",
        "chunk_size",
        "snapshot_chunks",
        "event_chunks",
    }
    assert (
        metadata["name"],
        metadata["min_tick"],
        metadata["max_tick"],
        metadata["agent_count"],
    ) == (
        "Test Civilisation",
        0,
        3,
        4,
    )
    assert [c["file"] for c in metadata["snapshot_chunks"]] == [
        "snapshots/chunk_000_002.json",
        "snapshots/chunk_003_003.json",
    ]
    assert json.loads((out / "snapshots" / "chunk_000_002.json").read_text()).keys() == {
        "0",
        "1",
        "2",
    }
    assert summary["total_events"] == 9


# --- The command ---------------------------------------------------------------------------


def _cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/export_replay.py", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_writes_either_layout(tmp_path):
    run = _run_in(tmp_path)

    done = _cli(
        "--input",
        str(run),
        "--output",
        str(tmp_path / "v1"),
        "--id",
        "pilot-001",
        "--title",
        "Pilot",
    )
    assert done.returncode == 0, done.stderr
    assert (
        json.loads((tmp_path / "v1" / "manifest.json").read_text())["experiment"]["id"]["value"]
        == "pilot-001"
    )

    done = _cli(
        "--input", str(run / "simulation_state"), "--output", str(tmp_path / "v0"), "--format", "0"
    )
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "v0" / "metadata.json").exists()

    done = _cli("--input", str(tmp_path / "nowhere"), "--output", str(tmp_path / "x"))
    assert done.returncode == 1 and "snapshots" in done.stdout + done.stderr


def test_the_command_keeps_the_run_safe_and_its_exit_codes_apart(tmp_path):
    run = _run_in(tmp_path)
    before = _tree(run)

    into_the_run = _cli(
        "--input",
        str(run / "simulation_state"),
        "--output",
        str(run / "logs"),
        "--format",
        "0",
    )
    assert into_the_run.returncode == 1 and "inside the run" in into_the_run.stderr
    assert _tree(run) == before

    for ignored in (["--accept", "manifest.json@1"], ["--replace"]):
        refused = _cli(
            "--input", str(run), "--output", str(tmp_path / "older"), "--format", "0", *ignored
        )
        assert refused.returncode == 1 and "no effect under --format 0" in refused.stderr

    with open(run / "logs" / "bus_events.jsonl", "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "type": "reasoning_step",
                    "tick": 1,
                    "timestamp": BASE + 301,
                    "agent_id": 1,
                    "data": {"response": f"at http://{PRIVATE}:8080"},
                }
            )
            + "\n"
        )
    refused = _cli("--input", str(run), "--output", str(tmp_path / "secret"))
    assert refused.returncode == 2
    assert PRIVATE not in refused.stderr and "--accept" in refused.stderr
    assert not (tmp_path / "secret").exists()

    for wrong in (["--format", "5"], ["--agent-chunk-ticks", "x"], ["--input"]):
        assert _cli(*wrong).returncode == 1


# --- The second review's cases ----------------------------------------------------------


@pytest.mark.parametrize(
    "leak, kind",
    [
        ("the box answers at 10.0.0.1.", "private address"),
        ("see http://10.0.0.1./v1", "private address"),
        ("at :: now", "private address"),
        ("pwd=hunter2hunter2", "key"),
        ('{"password": "with spaces in it"}', "key"),
        ("x?&a=1&key=ABCDEFGHIJ", "key"),
        ("http://[fd00::10]:8080/x", "private address"),
        ("http://llm-router:8080/v1", "private address"),
        # A key inside a JSON string inside a JSON string: its quotes are escaped, its value bare
        ('{\\"api_key\\": 12345678901234}', "key"),
    ],
)
def test_leaks_found_by_the_second_review_are_caught(leak, kind):
    found = find_secret(leak)
    assert found is not None and found[0] == kind
    assert leak[found[1] : found[2]] or found[2] > found[1]


def test_what_must_pass_the_scan_passes():
    import json as _json

    for text in (
        _json.dumps({"r": "https://münchen-router.example.com/v1"}),
        "https://api.openai.com/v1",
        "10.0.0.1.5 is not an address",
        "a:b",
        "12:30:45",
        "password: no",
        "https://8.8.8.8:8080, fine",
        "Python 3.11.2",
        "hunger: thirst",
        "our page is https://example.com\U0001f389 and it is public",
        _json.dumps({"r": "our page is https://example.com\U0001f389 and it is public"}),
        _json.dumps({"r": "https://x\ud83c\udf89.example.com/v1"}),
    ):
        assert find_secret(text) is None, text


def test_a_run_without_logs_does_not_take_the_current_directory_s(tmp_path, monkeypatch):
    run = _run_in(tmp_path)
    (run / "logs" / "bus_events.jsonl").unlink()
    (run / "logs" / "events.jsonl").unlink()
    (run / "logs" / "messages.jsonl").unlink()
    (run / "logs" / "chronicle.jsonl").unlink()
    # Another run's logs where the engine puts them by default
    other = tmp_path / "elsewhere"
    (other / "data" / "logs").mkdir(parents=True)
    (other / "data" / "logs" / "bus_events.jsonl").write_text(
        json.dumps(
            {
                "type": "reasoning_step",
                "tick": 1,
                "timestamp": BASE + 301,
                "agent_id": 1,
                "data": {"response": "not this run"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(other)

    manifest = export_package(run, tmp_path / "package")

    assert manifest["files"]["events"]["value"] is None
    assert "files.events" in {u["field"] for u in manifest["unavailable"]}


def test_a_live_export_s_work_directory_is_left_alone_and_a_dead_one_removed(tmp_path):
    from src.replay.package import _remove_stale_work

    out = tmp_path / "package"
    out.parent.mkdir(parents=True, exist_ok=True)
    live = tmp_path / f".package.{os.getpid()}.abc.tmp"
    dead = tmp_path / ".package.4194304.abc.tmp"
    aside = tmp_path / ".package.4194305.def.old"
    for directory in (live, dead, aside):
        directory.mkdir()
        (directory / "world").mkdir()

    _remove_stale_work(out)

    assert live.exists() and not dead.exists() and not aside.exists()


@pytest.mark.parametrize("key", ["07", "x9", " 1", "1.0", "-1"])
def test_an_agent_keyed_other_than_as_its_number_is_refused(tmp_path, key):
    run = _run_in(tmp_path)
    snapshot = _snapshot(run, 1)
    snapshot["agents"][key] = snapshot["agents"].pop("2")
    (run / "simulation_state" / "snapshots" / "tick_0001.json").write_text(
        json.dumps(snapshot), encoding="utf-8"
    )

    with pytest.raises(ExportError) as refused:
        export_package(run, tmp_path / "package")
    assert "not a number" in str(refused.value) and key in str(refused.value)


@pytest.mark.parametrize("option", ["repository_url", "upstream_url", "experiment_id"])
def test_a_secret_in_any_option_s_text_is_refused_not_accepted(tmp_path, option):
    run = _run_in(tmp_path)
    name = {"experiment_id": "--id"}.get(option, "--" + option.replace("_", "-"))

    with pytest.raises(SecretFound) as refused:
        export_package(
            run, tmp_path / "package", ExportOptions(**{option: f"http://git.corp/{option}"})
        )

    assert refused.value.file == name and refused.value.kind == "private address"
    assert "reword it" in str(refused.value)
    assert not (tmp_path / "package").exists()


def test_the_same_finding_accepted_twice_and_a_manifest_acceptance_matching_nothing_are_refused(
    tmp_path,
):
    run = _run_in(tmp_path)

    with pytest.raises(ExportError) as twice:
        export_package(
            run,
            tmp_path / "package",
            ExportOptions(accept=["manifest.json@10", "manifest.json@10: again"]),
        )
    assert "more than once" in str(twice.value)

    with pytest.raises(ExportError) as nothing:
        export_package(run, tmp_path / "package", ExportOptions(accept=["manifest.json@999999"]))
    assert "Nothing was found at manifest.json@999999" in str(nothing.value)


def test_a_log_with_nothing_inside_the_range_is_not_a_missing_log(tmp_path):
    run = _run_in(tmp_path)
    lines = (run / "logs" / "bus_events.jsonl").read_text().splitlines()
    beyond = [json.dumps({**json.loads(line), "tick": 50}) for line in lines]
    (run / "logs" / "bus_events.jsonl").write_text("\n".join(beyond) + "\n", encoding="utf-8")
    manifest = export_package(run, tmp_path / "package")
    events = manifest["files"]["events"]["value"]
    assert (events["files"], events["count"], events["dropped"], events["first_tick"]) == (
        0,
        0,
        9,
        None,
    )


def test_a_tick_between_the_first_and_the_last_with_no_snapshot_is_said(tmp_path):
    run = _run_in(tmp_path)
    (run / "simulation_state" / "snapshots" / "tick_0002.json").unlink()
    manifest = export_package(run, tmp_path / "package")
    missing = next(a for a in manifest["anomalies"] if a["kind"] == "snapshots_missing")
    assert missing["ticks"] == [2]
    assert manifest["ticks"]["value"] == {"min": 0, "max": 3, "snapshots": 3}
    assert manifest["viewer"]["agents"]["3"]["first_tick"] == 3


def test_a_file_that_is_not_utf8_is_named(tmp_path):
    run = _run_in(tmp_path)
    out = tmp_path / "package"
    with open(run / "logs" / "messages.jsonl", "ab") as f:
        f.write(b'{"sender_id": 0, "receiver_id": 1, "content": "caf\xe9 na\xefve", "tick": 1}\n')

    with pytest.raises(ExportError) as refused:
        export_package(run, out)
    assert "messages.jsonl" in str(refused.value) and "UTF-8" in str(refused.value)
    assert not out.exists()


def test_a_byte_order_mark_changes_nothing(tmp_path):
    run = _run_in(tmp_path)
    log = run / "run.log"
    log.write_bytes(b"\xef\xbb\xbf" + log.read_bytes())
    manifest = export_package(run, tmp_path / "package")
    assert manifest["runtime"]["running_seconds"]["value"] == 26510


def test_the_export_names_the_command_that_ran_it(tmp_path):
    run = _run_in(tmp_path)

    manifest = export_package(run, tmp_path / "package")

    assert (
        manifest["generated"]["by"] == "src/replay/package.py, by way of scripts/export_replay.py"
    )
    other = export_package(
        run, tmp_path / "other", ExportOptions(command="scripts/generate_test_replay.py")
    )
    assert (
        other["generated"]["by"]
        == "src/replay/package.py, by way of scripts/generate_test_replay.py"
    )
    with pytest.raises(ValueError) as unnamed:
        export_package(run, tmp_path / "third", ExportOptions(command="  "))
    assert "command" in str(unnamed.value)


def test_the_commit_window_names_the_last_commit_before_the_run_and_the_first_after_it(tmp_path):
    """A repository of the test's own, with commits before, during and after the run, each at a time it sets."""
    from datetime import datetime, timedelta

    run = _run_in(tmp_path)
    repository = tmp_path / "repository"
    repository.mkdir()
    git = ["git", "-C", str(repository), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)

    def commit(when: datetime, name: str) -> str:
        stamp = when.strftime("%Y-%m-%dT%H:%M:%S%z")
        (repository / name).write_text(name, encoding="utf-8")
        env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        subprocess.run([*git, "add", "-A"], check=True, env=env)
        subprocess.run([*git, "commit", "-q", "-m", name], check=True, env=env)
        return subprocess.run(
            [*git, "rev-parse", "--short", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()

    def moment(field: dict) -> datetime:
        return datetime.fromisoformat(field["value"])

    # With nothing committed, there is no window to place the run in
    empty = export_package(run, tmp_path / "empty", ExportOptions(repository=repository))
    assert set(empty["source"]["commit_window"]) == {"value", "reason"}
    assert empty["source"]["commit_window"]["value"] is None

    started = moment(empty["time"]["started"])
    completed = moment(empty["time"]["completed"])
    day = timedelta(days=1)
    before = commit(started - day, "before")
    during = commit(started + (completed - started) / 2, "during")
    after = commit(completed + day, "after")

    manifest = export_package(run, tmp_path / "placed", ExportOptions(repository=repository))
    assert manifest["source"]["commit_window"] == {
        "value": {"before": before, "during": [during], "after": after},
        "source": (
            "derived: the history of the repository at export, by commit time: the last commit at or before "
            "the run's start, those during it, and the first after its completion"
        ),
    }


def test_a_seed_the_operator_supplies_is_recorded_as_supplied_and_as_missing_without_one(tmp_path):
    run = _run_in(tmp_path)

    plain = export_package(run, tmp_path / "plain")

    assert plain["seed"] == {
        "value": None,
        "reason": "the engine has no seed: the world is generated unseeded",
    }
    assert "seed" in {item["field"] for item in plain["unavailable"]}

    seeded = export_package(run, tmp_path / "seeded", ExportOptions(seed=20261227))

    assert seeded["seed"] == {"value": 20261227, "source": "supplied by the operator"}
    assert "seed" not in {item["field"] for item in seeded["unavailable"]}
    # Nothing else of the manifest moved with it
    (
        plain.pop("seed"),
        plain.pop("unavailable"),
        seeded.pop("seed"),
        seeded.pop("unavailable"),
        plain.pop("generated"),
        seeded.pop("generated"),
    )
    assert plain == seeded
    with pytest.raises(ValueError) as refused:
        ExportOptions(seed=-1)
    assert "seed" in str(refused.value)
