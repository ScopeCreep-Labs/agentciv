#!/usr/bin/env python3
"""Export a recorded simulation as a replay package for the standalone viewer.

Usage:
    python3 scripts/export_replay.py --input data/<run> --output data/replay_packages/<run> \\
        --id pilot-001 --title "Twelve agents, three models"
    python3 scripts/export_replay.py --input data/<run> --output src/frontend/public/replay_data --format 0

Input: a run directory, holding simulation_state/snapshots/ and, where the run
kept them, logs/, config.yaml, run.log and llm_calls.jsonl. The state
directory itself is accepted too.

Output, format 1 (the default): a package the standalone viewer reads
(docs/replay-format.md):
    manifest.json            what is recorded, what is derived, what is missing
    world/tick_000000.json   one file per tick: the world and each agent as it stood
    agents/<id>/chunk_*.json each agent's whole record, per range of ticks
    events/tick_000000.json  one file per tick: the bus events, in order
    conversations/agent-<id>.json
    chronicle.json
    checksums.json           the SHA-256 of every file, as sha256sum writes it

Output, format 0 (the older layout, which the fishbowl page reads from
replay_data/): metadata.json, snapshots/chunk_*.json, events/chunk_*.json,
chronicle.json, messages.json.

What only the operator knows is taken only from the operator: --title, --id,
--repository-url, --upstream-url, --intervention "tick=N: what was done" and
--limitation "what a reader should know", the last two repeatable. Everything
else is read from the run, or derived and marked as derived, or left empty
with the reason.

The export reads the run and writes nowhere in it. It refuses to finish if
any file it wrote holds a credential, an authentication header or a private
address, naming the file and the place without repeating the value. A
finding the operator has looked at and means to keep is accepted with
--accept "<file>@<offset>", as the refusal named it, and is recorded in the
manifest.

Exit codes: 0 for a package written, 1 for anything wrong with the request
or the run, 2 for a secret found.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from src.replay.errors import ExportError, SecretFound
from src.replay.legacy import LegacyExportError, export_legacy
from src.replay.package import ExportOptions, export_package, guard_output, resolve_run


class _Parser(argparse.ArgumentParser):
    """A usage error is a wrong request, not a secret: it exits with 1."""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        sys.exit(1)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = _Parser(description="Export a recorded simulation as a replay package")
    parser.add_argument(
        "--input",
        "-i",
        default="data/simulation_state",
        help="The run directory, or its simulation_state directory (default: data/simulation_state)",
    )
    parser.add_argument(
        "--output",
        "-o",
        default="src/frontend/public/replay_data",
        help="Directory to write the package into (default: src/frontend/public/replay_data)",
    )
    parser.add_argument(
        "--format",
        type=int,
        choices=(0, 1),
        default=1,
        help="1: the versioned package (default); 0: the older layout the fishbowl page reads",
    )
    parser.add_argument("--title", help="The experiment's title, if the run does not record one")
    parser.add_argument("--id", dest="experiment_id", help="The experiment's identifier")
    parser.add_argument("--repository-url", help="Where the code that ran the experiment lives")
    parser.add_argument("--upstream-url", help="The repository this one derives from, if any")
    parser.add_argument(
        "--intervention",
        action="append",
        default=[],
        metavar='"tick=N: what was done"',
        help="Something done to the run by hand; repeatable",
    )
    parser.add_argument(
        "--limitation",
        action="append",
        default=[],
        metavar='"what a reader should know"',
        help="A known limitation of the run; repeatable",
    )
    parser.add_argument(
        "--accept",
        action="append",
        default=[],
        metavar='"<file>@<offset>: a note"',
        help="A finding looked at and meant to be kept, named as the refusal named it; repeatable",
    )
    parser.add_argument(
        "--agent-chunk-ticks",
        type=int,
        default=50,
        help="Ticks per file in each agent's record (default: 50)",
    )
    parser.add_argument(
        "--replace", action="store_true", help="Replace a package already in the output directory"
    )
    # The older layout's options
    parser.add_argument(
        "--chunk-size", type=int, default=50, help="Format 0: ticks per chunk (default: 50)"
    )
    parser.add_argument("--name", default="Civilisation Alpha", help="Format 0: a name for the run")
    return parser.parse_args(argv)


def _times(seconds: int) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min {seconds:02d} s"


def print_manifest_summary(manifest: dict, output: Path) -> None:
    print()
    print(f"Package: {output}/")
    ticks = manifest["ticks"]["value"]
    print(
        f"  Ticks: {ticks['min']} to {ticks['max']} ({ticks['snapshots']} snapshots)   "
        f"Agents: {len(manifest['viewer']['agents'])}"
    )
    events = manifest["files"]["events"]["value"]
    if events:
        print(
            f"  Events: {events['count']} in {events['files']} tick files"
            + (
                f" ({events['dropped']} outside the snapshots left out)"
                if events["dropped"]
                else ""
            )
        )
    chronicle = manifest["files"]["chronicle"]["value"]
    print(f"  Chronicle: {chronicle['entries'] if chronicle else 0} entries")
    running = manifest["runtime"]["running_seconds"]
    if running["value"] is not None:
        print(f"  Running time: {_times(running['value'])} ({running['source']})")
    total = sum(entry["bytes"] for entry in manifest["files"]["index"]["value"])
    print(
        f"  Total size: {total / 1024 / 1024:.1f} MB in {len(manifest['files']['index']['value'])} files"
    )
    if manifest["interventions"]:
        print("  Interventions:")
        for entry in manifest["interventions"]:
            where = f"tick {entry['tick']}" if entry["tick"] is not None else "no tick"
            print(f"    {where}: {entry['what']} ({entry['source']})")
    if manifest["anomalies"]:
        print("  Observed in the records:")
        for entry in manifest["anomalies"]:
            print(
                f"    {entry['kind']}: "
                + ", ".join(f"{k} {v}" for k, v in entry.items() if k not in ("kind", "source"))
            )
    if manifest["reviewed_findings"]:
        print("  Looked at, and kept:")
        for entry in manifest["reviewed_findings"]:
            print(f"    {entry['file']} ({entry['place']}): a {entry['kind']}")
    left_out = manifest["config_keys_left_out"]["value"]
    if left_out:
        print(f"  Keys of config.yaml that are not parameters, left out: {', '.join(left_out)}")
    if manifest["unavailable"]:
        print("  Not recorded:")
        for entry in manifest["unavailable"]:
            print(f"    {entry['field']}: {entry['reason']}")


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()

    print(f"Input:  {input_dir}")
    print(f"Output: {output_dir}")
    print(f"Format: {args.format}")
    print()

    if args.format == 0 and (args.accept or args.replace):
        print(
            "ERROR: --accept and --replace have no effect under --format 0, which writes the older "
            "layout over whatever is there and scans nothing.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        state_dir, _run_root = resolve_run(input_dir)
        # The older layout writes over what is there, as it always has; the
        # run is protected all the same
        guard_output(output_dir, input_dir, replace=None if args.format == 0 else args.replace)
    except ExportError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    if args.format == 0:
        print("Loading snapshots...")
        try:
            summary = export_legacy(
                input_dir=state_dir,
                output_dir=output_dir,
                chunk_size=args.chunk_size,
                name=args.name,
            )
        except (LegacyExportError, ExportError) as e:
            print(f"ERROR: {e}")
            if isinstance(e, LegacyExportError):
                print("Did you run the simulation with --record flag?")
            sys.exit(1)
        print(
            f"  Found {summary['total_ticks']} snapshots (tick {summary['min_tick']} to {summary['max_tick']})"
        )
        print(f"  Events: {summary['total_events']} from {summary['events_source']}")
        print(
            f"  Chronicle: {summary['total_chronicle_entries']} entries, messages: {summary['total_messages']}"
        )
        print(f"  Snapshot chunks: {', '.join(summary['snapshot_chunks']) or 'none'}")
        print(f"  Event chunks: {', '.join(summary['event_chunks']) or 'none'}")
        print()
        print("Export complete!")
        print(
            f"  Ticks: {summary['min_tick']} to {summary['max_tick']} ({summary['total_ticks']} total)"
        )
        print(f"  Agents: {summary['agent_count']}")
        print(f"  Total size: {summary['total_bytes'] / 1024 / 1024:.1f} MB")
        print(f"  Output: {output_dir}/")
        return

    try:
        manifest = export_package(
            input_dir,
            output_dir,
            ExportOptions(
                title=args.title,
                experiment_id=args.experiment_id,
                repository_url=args.repository_url,
                upstream_url=args.upstream_url,
                interventions=args.intervention,
                limitations=args.limitation,
                agent_chunk_ticks=args.agent_chunk_ticks,
                replace=args.replace,
                accept=args.accept,
            ),
        )
    except SecretFound as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        print(
            'To keep a finding you have looked at, pass --accept "<file>@<offset>: a note".',
            file=sys.stderr,
        )
        sys.exit(2)
    except ExportError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    print_manifest_summary(manifest, output_dir)


if __name__ == "__main__":
    main()
