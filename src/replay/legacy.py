"""The older replay layout: chunks of ticks under a ``metadata.json``.

This is the layout ``scripts/export_replay.py`` wrote before packages had a
manifest and a version, and the layout the fishbowl page still reads from
``replay_data/``. It is kept as it was, so that older recordings and the
pages that read them carry on; a new export writes format 1 instead.
"""

from __future__ import annotations

import json
from pathlib import Path


class LegacyExportError(Exception):
    """Nothing could be exported: there are no snapshots to read."""


def load_snapshots(input_dir: Path) -> dict[int, dict]:
    """Load all per-tick snapshot files, keyed by tick number."""
    snapshots_dir = input_dir / "snapshots"
    if not snapshots_dir.exists():
        raise LegacyExportError(f"No snapshots directory found at {snapshots_dir}")

    snapshots: dict[int, dict] = {}
    for f in sorted(snapshots_dir.glob("tick_*.json")):
        try:
            with open(f) as fh:
                data = json.load(fh)
            tick = data.get("tick", -1)
            snapshots[tick] = data
        except (json.JSONDecodeError, KeyError) as e:
            print(f"WARNING: Skipping corrupt snapshot {f}: {e}")

    return snapshots


def load_jsonl(filepath: Path) -> list[dict]:
    """Load a JSONL file (one JSON object per line)."""
    if not filepath.exists():
        return []
    entries: list[dict] = []
    with open(filepath) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return entries


def find_log_file(input_dir: Path, name: str) -> Path:
    """Search for a log file in input_dir, then data/logs, then parent/logs."""
    candidates = [
        input_dir / name,
        input_dir.parent / "logs" / name,
        Path("data/logs") / name,
    ]
    for c in candidates:
        if c.exists():
            return c
    return input_dir / name  # default (will return empty list via load_jsonl)


def export_legacy(
    input_dir: Path,
    output_dir: Path,
    chunk_size: int = 50,
    name: str = "Civilisation Alpha",
) -> dict:
    """Write the older layout and return what was written, for the command to print."""
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)

    snapshots = load_snapshots(input_dir)
    if not snapshots:
        raise LegacyExportError("No snapshots found. Nothing to export.")

    ticks = sorted(snapshots.keys())
    min_tick = ticks[0]
    max_tick = ticks[-1]

    last_snapshot = snapshots[max_tick]
    agent_count = len(last_snapshot.get("agents", {}))
    grid_width = last_snapshot.get("grid_width", 0)
    grid_height = last_snapshot.get("grid_height", 0)

    # Prefer bus_events.jsonl (rich bus events with reasoning, observations, etc.)
    # and fall back to events.jsonl (basic agent-level triggers)
    bus_events_path = find_log_file(input_dir, "bus_events.jsonl")
    if bus_events_path.exists():
        events = load_jsonl(bus_events_path)
        events_source = str(bus_events_path)
    else:
        events_path = find_log_file(input_dir, "events.jsonl")
        events = load_jsonl(events_path)
        events_source = str(events_path)

    chronicle_path = find_log_file(input_dir, "chronicle.jsonl")
    chronicle = load_jsonl(chronicle_path)
    messages_path = find_log_file(input_dir, "messages.jsonl")
    messages = load_jsonl(messages_path)

    (output_dir / "snapshots").mkdir(parents=True, exist_ok=True)
    (output_dir / "events").mkdir(parents=True, exist_ok=True)

    snapshot_chunks: list[dict] = []
    for start in range(min_tick, max_tick + 1, chunk_size):
        end = min(start + chunk_size - 1, max_tick)
        chunk_name = f"chunk_{start:03d}_{end:03d}"

        chunk_data: dict[str, dict] = {}
        for tick in range(start, end + 1):
            if tick in snapshots:
                chunk_data[str(tick)] = snapshots[tick]

        if chunk_data:
            chunk_path = output_dir / "snapshots" / f"{chunk_name}.json"
            with open(chunk_path, "w") as f:
                json.dump(chunk_data, f, separators=(",", ":"))
            snapshot_chunks.append(
                {
                    "name": chunk_name,
                    "start_tick": start,
                    "end_tick": end,
                    "snapshot_count": len(chunk_data),
                    "file": f"snapshots/{chunk_name}.json",
                }
            )

    event_chunks: list[dict] = []
    for start in range(min_tick, max_tick + 1, chunk_size):
        end = min(start + chunk_size - 1, max_tick)
        chunk_name = f"chunk_{start:03d}_{end:03d}"

        chunk_events = [e for e in events if start <= e.get("tick", -1) <= end]
        if chunk_events:
            chunk_path = output_dir / "events" / f"{chunk_name}.json"
            with open(chunk_path, "w") as f:
                json.dump(chunk_events, f, separators=(",", ":"))
            event_chunks.append(
                {
                    "name": chunk_name,
                    "start_tick": start,
                    "end_tick": end,
                    "event_count": len(chunk_events),
                    "file": f"events/{chunk_name}.json",
                }
            )

    with open(output_dir / "chronicle.json", "w") as f:
        json.dump(chronicle, f, separators=(",", ":"))

    with open(output_dir / "messages.json", "w") as f:
        json.dump(messages, f, separators=(",", ":"))

    metadata = {
        "name": name,
        "min_tick": min_tick,
        "max_tick": max_tick,
        "total_ticks": max_tick - min_tick + 1,
        "agent_count": agent_count,
        "grid_width": grid_width,
        "grid_height": grid_height,
        "total_events": len(events),
        "total_messages": len(messages),
        "total_chronicle_entries": len(chronicle),
        "chunk_size": chunk_size,
        "snapshot_chunks": snapshot_chunks,
        "event_chunks": event_chunks,
    }

    with open(output_dir / "metadata.json", "w") as f:
        json.dump(metadata, f, indent=2)

    return {
        "format": 0,
        "output": str(output_dir),
        "min_tick": min_tick,
        "max_tick": max_tick,
        "total_ticks": max_tick - min_tick + 1,
        "agent_count": agent_count,
        "snapshot_chunks": [c["name"] for c in snapshot_chunks],
        "event_chunks": [c["name"] for c in event_chunks],
        "total_events": len(events),
        "total_messages": len(messages),
        "total_chronicle_entries": len(chronicle),
        "events_source": events_source,
        "total_bytes": sum(f.stat().st_size for f in output_dir.rglob("*.json")),
    }
