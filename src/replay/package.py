"""The replay package: the recorded run in a form a viewer can read tick by tick.

A package is a directory holding ``manifest.json`` and the files it names.
Every field of the manifest is one of three things: a value the run
recorded, with where; a value derived from the run, with how; or no value,
with the reason it is not to be had. Nothing is filled in by guesswork.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from datetime import UTC, date, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml

from src.config import SimulationConfig
from src.replay.errors import ExportError, SecretFound
from src.replay.legacy import export_legacy
from src.replay.secrets import find_secret, scan

FORMAT = "agentciv-replay"
FORMAT_VERSION = 1

# What an agent's record holds that the map and the panels do not need, and
# that grows with the agent: kept apart, fetched when the agent is selected
HEAVY_AGENT_KEYS = ("memories", "visited_tiles", "known_resources", "met_agents", "recent_actions")

WORLD_PATTERN = "world/tick_{tick:06d}.json"
EVENTS_PATTERN = "events/tick_{tick:06d}.json"
AGENTS_PATTERN = "agents/{agent}/chunk_{start:06d}_{end:06d}.json"
CONVERSATIONS_PATTERN = "conversations/agent-{agent}.json"
CHRONICLE_PATH = "chronicle.json"
CHECKSUMS_PATH = "checksums.json"
CHECKSUMS_FORMAT = "<hex digest>  <path>, one per line, sorted by path, as sha256sum writes"

# What a configuration holds that is not a parameter of the experiment
_NOT_PARAMETERS = ("llm_base_url", "api_key_env_var", "save_path", "log_path")
_DEFAULT_MODEL_KEYS = (
    "model_name",
    "llm_temperature",
    "llm_max_tokens",
    "llm_timeout_seconds",
    "llm_tool_calling",
    "llm_extra_body",
    "max_concurrent_llm_calls",
)
# Snapshots written less than this apart were written together: in a run
# whose ticks take a second or more, the tick loop cannot write two of them
# within a second
_TOGETHER_SECONDS = 1.0
# A line of a dated log a minute or more behind the one before it means the
# clock was put back (the seasonal change is an hour); a line a little behind
# is a line out of order, for one handler writes the lines in turn
_CLOCK_PUT_BACK = 60


class ExportOptions:
    """What only the operator knows, and how to write."""

    def __init__(
        self,
        title: str | None = None,
        experiment_id: str | None = None,
        repository_url: str | None = None,
        upstream_url: str | None = None,
        interventions: list[str] | None = None,
        limitations: list[str] | None = None,
        agent_chunk_ticks: int = 50,
        replace: bool = False,
        repository: Path | None = None,
        now: datetime | None = None,
        accept: list[str] | None = None,
        command: str = "scripts/export_replay.py",
        seed: int | None = None,
    ) -> None:
        self.title = title
        self.experiment_id = experiment_id
        self.repository_url = repository_url
        self.upstream_url = upstream_url
        self.interventions = list(interventions or [])
        self.limitations = list(limitations or [])
        self.agent_chunk_ticks = agent_chunk_ticks
        self.replace = replace
        self.repository = Path(repository) if repository is not None else None
        # The script that ran the export, named in the manifest; another command
        # that calls the export says so here
        self.command = command.strip() if isinstance(command, str) else ""
        if not self.command:
            raise ValueError(
                "command names the script that ran the export, as its path in the repository; not nothing"
            )
        # A seed only the operator can know, as for a run a script made; the engine records none
        self.seed = seed
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
            raise ValueError("seed is a whole number from zero up, or nothing")
        self.now = now
        self.accept = list(accept or [])


# ---------------------------------------------------------------------------
# Fields: recorded, derived, supplied, or missing
# ---------------------------------------------------------------------------


def _recorded(value: Any, where: str) -> dict:
    return {"value": value, "source": f"recorded: {where}"}


def _derived(value: Any, how: str) -> dict:
    return {"value": value, "source": f"derived: {how}"}


def _supplied(value: Any) -> dict:
    return {"value": value, "source": "supplied by the operator"}


def _missing(reason: str) -> dict:
    return {"value": None, "reason": reason}


def _written(value: Any) -> dict:
    return {"value": value, "source": "written by this export"}


def _is_field(entry: Any) -> bool:
    return isinstance(entry, dict) and (
        set(entry) == {"value", "source"} or set(entry) == {"value", "reason"}
    )


def _unavailable(manifest: dict, where: str = "") -> list[dict]:
    """Every field of the manifest that holds no value, with its reason."""
    found: list[dict] = []
    for name, entry in manifest.items():
        path = f"{where}.{name}" if where else name
        if _is_field(entry):
            if entry["value"] is None:
                found.append({"field": path, "reason": entry["reason"]})
        elif isinstance(entry, dict):
            found.extend(_unavailable(entry, path))
    return found


def _end_read(known_from: str) -> str:
    """One end of the run's times, named by where its time is known from."""
    return "written_at" if known_from == _FROM_OWN else "file time"


def _ends_read(first: str, last: str) -> str:
    """Both ends of the run's times, named by where each is known from."""
    if first == last:
        return f"the first and the last snapshot's {_end_read(first)}"
    return f"the first snapshot's {_end_read(first)} and the last snapshot's {_end_read(last)}"


def _lines_of(run_log: dict) -> str:
    """The run log's lines, named by whether they carried their dates."""
    stamped, dated = run_log.get("stamped_lines", 0), run_log.get("dated_lines", 0)
    if stamped and dated == stamped:
        return "dated lines"
    if dated:
        return (
            "dated and undated lines (the first dated line is read as the same day, or the day "
            "after the last undated one, so days between them are not counted)"
        )
    return "timestamped lines"


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lines(path: Path) -> list[str]:
    """The lines of a text file. A byte that is not UTF-8 is an error naming the file, not a silent mark."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.readlines()
    except UnicodeDecodeError as e:
        raise ExportError(
            f"{path.name} is not text in UTF-8 near character {e.start}: {e.reason}"
        ) from e


def _read(path: Path) -> str:
    """The file as text. A byte that is not UTF-8 is an error naming the file, not a silent mark."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except UnicodeDecodeError as e:
        raise ExportError(
            f"{path.name} is not text in UTF-8 near character {e.start}: {e.reason}"
        ) from e


# ---------------------------------------------------------------------------
# Reading the run
# ---------------------------------------------------------------------------


def _state_dir(input_dir: Path) -> Path:
    """The directory holding ``snapshots/``, given a run directory or that directory itself."""
    if (input_dir / "snapshots").is_dir():
        return input_dir
    if (input_dir / "simulation_state" / "snapshots").is_dir():
        return input_dir / "simulation_state"
    raise ExportError(
        f"No snapshots directory found at {input_dir / 'snapshots'} or "
        f"{input_dir / 'simulation_state' / 'snapshots'}. Was the simulation run with --record?"
    )


def _run_root(input_dir: Path, state_dir: Path) -> Path:
    """The run directory: where the logs, the configuration and the run log are."""
    if state_dir == input_dir / "simulation_state":
        return input_dir
    if state_dir == input_dir and input_dir.name == "simulation_state":
        return input_dir.parent
    return input_dir


def _find(roots: tuple[Path, ...], name: str) -> Path | None:
    for root in roots:
        for candidate in (root / "logs" / name, root / "simulation_state" / name, root / name):
            if candidate.is_file():
                return candidate
    return None


def _when_written(data: dict, path: Path) -> tuple[float, str]:
    """When a snapshot was written, and where that is known from.

    A snapshot of a run made since the engine wrote ``written_at`` says so
    itself. One from before has only its file's time, which a copy can lose;
    one that says something that is not a time has that too, and says so.
    """
    own = data.get("written_at")
    if isinstance(own, int | float) and not isinstance(own, bool) and math.isfinite(own):
        try:
            datetime.fromtimestamp(own, tz=UTC)
        except (OverflowError, OSError, ValueError):
            own = None
    else:
        own = None
    if own is not None:
        return float(own), _FROM_OWN
    if "written_at" in data:
        return path.stat().st_mtime, _FROM_FILE_UNREADABLE
    return path.stat().st_mtime, _FROM_FILE


def _load_snapshots(state_dir: Path) -> tuple[dict[int, dict], dict[int, tuple[float, str]]]:
    """The snapshots by tick, and for each when it was written and where that is known from."""
    files = sorted((state_dir / "snapshots").glob("tick_*.json"))
    if not files:
        raise ExportError(
            f"No snapshots found in {state_dir / 'snapshots'}. Was the simulation run with --record?"
        )
    snapshots: dict[int, dict] = {}
    written: dict[int, tuple[float, str]] = {}
    for path in files:
        try:
            data = json.loads(_read(path))
        except json.JSONDecodeError as e:
            raise ExportError(f"The snapshot {path.name} cannot be read: {e}") from e
        if not isinstance(data, dict):
            raise ExportError(f"The snapshot {path.name} does not hold a world state.")
        tick = data.get("tick")
        if not isinstance(tick, int) or isinstance(tick, bool):
            raise ExportError(f"The snapshot {path.name} does not say which tick it holds.")
        if path.name != f"tick_{tick:04d}.json":
            raise ExportError(
                f"The snapshot {path.name} says it holds tick {tick}: its name and its content disagree, "
                "so which tick it shows cannot be known."
            )
        snapshots[tick] = data
        written[tick] = _when_written(data, path)
    return snapshots, written


def _load_jsonl(path: Path | None) -> tuple[list[dict], int]:
    """The records of a JSONL file, and how many lines are not records."""
    if path is None:
        return [], 0
    records: list[dict] = []
    unreadable = 0
    for line in _lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            unreadable += 1
            continue
        if not isinstance(record, dict):
            unreadable += 1
            continue
        records.append(record)
    return records, unreadable


class _Config:
    """The configuration as written, or why it cannot be used."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.values: dict | None = None
        self.title: str | None = None
        self.problem: str | None = None
        if path is None:
            self.problem = "the run kept no configuration file"
            return
        text = _read(path)
        try:
            loaded = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise ExportError(f"The configuration {path.name} cannot be read: {e}") from e
        if not isinstance(loaded, dict):
            self.problem = f"{path.name} does not hold settings: it is not a mapping"
            return
        self.values = loaded
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if first.startswith("#"):
            self.title = first.lstrip("#").strip() or None

    def public(self) -> tuple[dict, list[str]]:
        """The engine's parameters as written, and the keys that are not parameters."""
        fields = SimulationConfig.__dataclass_fields__
        kept = {
            key: value
            for key, value in (self.values or {}).items()
            if key in fields and key not in _NOT_PARAMETERS
        }
        left_out = sorted(key for key in (self.values or {}) if key not in fields)
        backends = kept.get("llm_backends")
        if backends is not None and not isinstance(backends, dict):
            raise ExportError(f"llm_backends in {self.path.name} is not a mapping.")
        if isinstance(backends, dict):
            kept["llm_backends"] = {}
            for name, backend in backends.items():
                if backend is not None and not isinstance(backend, dict):
                    raise ExportError(
                        f"The backend {name} of llm_backends in {self.path.name} is not a mapping."
                    )
                kept["llm_backends"][name] = (
                    {k: v for k, v in backend.items() if k not in _NOT_PARAMETERS}
                    if backend
                    else backend
                )
        return kept, left_out


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# "HH:MM:SS [logger] LEVEL: message", or with the date before the time: the
# engine's lines carry it since it began to write the date
_STAMPED = re.compile(r"^(?:(\d{4}-\d{2}-\d{2}) )?(\d{2}):(\d{2}):(\d{2}) ")
# "HH:MM:SS [logger] LEVEL: Resumed from tick N": the engine's own line, not a
# report that quotes the phrase
_RESUMED = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2} )?\d{2}:\d{2}:\d{2} \[[^\]]+\] \w+: Resumed from tick (\d+)"
)
_ENDED = re.compile(r"Simulation ended\. Ran (\d+) ticks \(tick (\d+) -> (\d+)\)")


def _read_run_log(path: Path | None) -> dict:
    """The resumes and the segments a run log records.

    A segment runs from its first timestamped line to its last, and ends
    where the log says the simulation ended, or where a resume begins the
    next. The engine writes the date before the time in every line since it
    began to; before that, a time of day alone.

    With the date, a day turned is read from the date. A line a minute or
    more behind the one before it, on its day or across midnight, is a clock
    put back, and time goes on from the new reading; a line a little behind
    is out of order, as is a line of an earlier date at nearly the same
    time, and neither moves a clock. Without the date, a step nearly a day
    back is a day turned and a small step back is a line out of order. Where
    one log holds both forms, the first dated line is read as the same day,
    or the day after the last undated one; and an undated day turned after
    a dated line turns the day for the next dated one too.

    The log's times are the clock of the machine that ran it, local time
    with no zone. Only differences within the log are measured.
    """
    out: dict = {
        "path": path,
        "resumes": [],
        "segments": [],
        "running_seconds": None,
        "wall_seconds": None,
        "stamped_lines": 0,
        "dated_lines": 0,
    }
    if path is None:
        return out
    absolute: int | None = None
    reference: int | None = None
    day: int | None = None
    first: int | None = None
    last: int | None = None
    segment_first: int | None = None
    segment_last: int | None = None
    segment_from: int | None = None
    # The line of an earlier date that moved no clock, waiting for the next
    # line to agree: its day, its time, and the clock's place when it came
    pending_back: tuple[int, int, int] | None = None

    def close(to_tick: int | None, ran: int | None, ended: bool) -> None:
        nonlocal segment_first, segment_last
        if segment_first is not None:
            out["segments"].append(
                {
                    "from_tick": segment_from,
                    "to_tick": to_tick,
                    "ran_ticks": ran,
                    "seconds": segment_last - segment_first,
                    "ended": ended,
                }
            )
        segment_first = None
        segment_last = None

    for raw in _lines(path):
        line = _ANSI.sub("", raw)
        stamped = _STAMPED.match(line)
        if stamped:
            date_text, hours, minutes, seconds = stamped.groups()
            time_of_day = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
            out["stamped_lines"] += 1
            this_day: int | None = None
            if date_text:
                try:
                    this_day = date.fromisoformat(date_text).toordinal()
                except ValueError:
                    this_day = None  # an impossible date is no date
            out["dated_lines"] += this_day is not None
            put_back = False
            turned = False
            if absolute is None:
                absolute = time_of_day
                reference = time_of_day
            elif this_day is not None and day is not None:
                if (
                    pending_back is not None
                    and this_day == pending_back[0]
                    and time_of_day >= pending_back[1]
                ):
                    # A line before, of this earlier date, moved no clock; this
                    # one agrees with it, so the date really went back, and time
                    # goes on from that line, whatever was read between them
                    day, reference, absolute = this_day, pending_back[1], pending_back[2]
                pending_back = None
                # How far behind the one before it, by date and clock together
                behind = (day - this_day) * 86400 + (reference - time_of_day)  # type: ignore[operator]
                if this_day > day:
                    absolute += (this_day - day) * 86400 + (time_of_day - reference)  # type: ignore[operator]
                    reference = time_of_day
                elif behind <= 0:
                    # The same day, forward by the clock
                    absolute += time_of_day - reference  # type: ignore[operator]
                    reference = time_of_day
                elif _CLOCK_PUT_BACK <= behind < 86400:
                    # Behind by a minute or more and less than a day: the clock
                    # was put back, and time goes on from its new reading
                    reference = time_of_day
                    put_back = True
                else:
                    # An earlier date at nearly the same time: a line out of
                    # order, which moves no clock, unless the next line agrees
                    # with its date
                    pending_back = (this_day, time_of_day, absolute)
                # A little behind: a line out of order, which moves no clock
            elif this_day is not None:
                # The first dated line places the day: the same day while the
                # clock has not gone back, and the day after once it has
                forward = time_of_day - reference  # type: ignore[operator]
                absolute += forward if forward >= 0 else forward + 86400
                reference = time_of_day
            else:
                step = time_of_day - reference  # type: ignore[operator]
                if step >= 0:
                    absolute += step
                    reference = time_of_day
                elif step + 86400 < -step:
                    # Nearly a day back: a day turned
                    absolute += step + 86400
                    reference = time_of_day
                    turned = day is not None
                # A little back: a line out of order, which moves no clock
                # and leaves the reference where it was
            if turned:
                day = day + 1  # type: ignore[operator]
            if this_day is not None and (put_back or day is None or this_day >= day):
                day = this_day
            first = absolute if first is None else first
            last = absolute
            resumed = _RESUMED.search(line)
            if resumed:
                # A resume begins a segment, and ends whatever was open:
                # a segment that never logged its end was cut short
                close(int(resumed.group(1)), None, False)
                segment_from = int(resumed.group(1))
                segment_first = absolute
                out["resumes"].append(
                    {
                        "tick": int(resumed.group(1)),
                        "at": (f"{date_text} " if this_day is not None else "")
                        + f"{int(hours):02d}:{int(minutes):02d}:{int(seconds):02d}",
                    }
                )
            else:
                if segment_first is None:
                    segment_first = absolute
            segment_last = absolute
        ended = _ENDED.search(line)
        if ended:
            # The line says which tick the segment began at, where none did
            if segment_from is None:
                segment_from = int(ended.group(2))
            close(int(ended.group(3)), int(ended.group(1)), True)
            segment_from = int(ended.group(3))
    close(None, None, False)
    segments = out["segments"]
    if segments:
        out["running_seconds"] = sum(s["seconds"] for s in segments)
    if first is not None:
        out["wall_seconds"] = last - first
    return out


def _bursts(times: dict[int, float]) -> list[list[int]]:
    """Runs of consecutive ticks whose snapshots were written less than a second apart.

    Only in a run slow enough to tell: when no two consecutive snapshots are
    a second or more apart, nothing can be said.
    """
    ticks = sorted(times)
    gaps = [times[b] - times[a] for a, b in pairwise(ticks)]
    if not any(gap >= _TOGETHER_SECONDS for gap in gaps):
        return []
    bursts: list[list[int]] = []
    run: list[int] = []
    for (a, b), gap in zip(pairwise(ticks), gaps):
        if 0 <= gap < _TOGETHER_SECONDS:
            if not run:
                run.append(a)
            run.append(b)
        else:
            if run:
                bursts.append(run)
            run = []
    if run:
        bursts.append(run)
    return bursts


_FROM_FILE = "derived: the file's time"
_FROM_FILE_UNREADABLE = "derived: the file's time; the snapshot's written_at could not be read"
_FROM_OWN = "recorded: the snapshot's written_at"


def _time_known_from(ticks: list[int], known_from: dict[int, str] | None) -> str:
    """In words, which kinds of time the ticks' times are."""
    kinds = {known_from.get(tick, _FROM_FILE) for tick in ticks} if known_from else {_FROM_FILE}
    if kinds == {_FROM_OWN}:
        return "the snapshots' own written_at"
    if _FROM_OWN in kinds:
        return "written_at where the snapshots have it, file times where they do not"
    return "file times"


def _written_anomalies(
    times: dict[int, float], known_from: dict[int, str] | None = None
) -> list[dict]:
    """What the times the snapshots were written show about how they were written."""
    found: list[dict] = []
    ticks = sorted(times)
    unreadable = [tick for tick in ticks if (known_from or {}).get(tick) == _FROM_FILE_UNREADABLE]
    if unreadable:
        found.append(
            {
                "kind": "snapshot_time_unreadable",
                "ticks": unreadable,
                "source": "derived: written_at is not a time that can be read; the file's time stands in",
            }
        )
    missing = sorted(set(range(ticks[0], ticks[-1] + 1)) - set(ticks))
    if missing:
        found.append(
            {
                "kind": "snapshots_missing",
                "ticks": missing,
                "source": "derived: the ticks between the first and the last that have no snapshot",
            }
        )
    for burst in _bursts(times):
        latest = max(times[tick] for tick in burst)
        earliest = min(times[tick] for tick in burst)
        found.append(
            {
                "kind": "snapshots_written_together",
                "ticks": burst,
                "at": _iso(latest),
                "span_seconds": round(latest - earliest, 3),
                "source": (
                    f"derived: {_time_known_from(burst, known_from)}; written under a second apart, "
                    "where a tick of this run took longer"
                ),
            }
        )
    for a in ticks:
        written_before_it = [b for b in ticks if b > a and times[b] < times[a]]
        if written_before_it:
            found.append(
                {
                    "kind": "snapshot_written_after_later_ticks",
                    "ticks": [a],
                    "written_after_ticks": written_before_it,
                    "at": _iso(times[a]),
                    "source": (
                        f"derived: {_time_known_from([a], known_from)}; written after the snapshots "
                        "of later ticks"
                    ),
                }
            )
    return found


def _git(repository: Path, *arguments: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _commit_window(repository: Path, started: datetime, completed: datetime) -> dict:
    """The commits of the repository around the run, by their times.

    The run does not record the commit it ran with. Its window in the
    history is the nearest thing: the last commit before it started, the
    first after it ended, and those that landed while it ran.
    """
    history = _git(repository, "log", "--format=%h %ct")
    if history is None:
        return _missing("no repository at export to place the run in")
    start = int(started.timestamp())
    end = int(completed.timestamp())
    before: str | None = None
    after: str | None = None
    during: list[str] = []
    for line in history.splitlines():
        commit, _, when = line.rpartition(" ")
        if not when.isdigit():
            continue
        moment = int(when)
        if moment <= start:
            before = before or commit
        elif moment <= end:
            during.append(commit)
        else:
            after = commit
    return _derived(
        {"before": before, "after": after, "during": during},
        "the history of the repository at export, by commit time: the last commit at or before "
        "the run's start, those during it, and the first after its completion",
    )


def _pyproject_urls(repository: Path) -> dict:
    path = repository / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as f:
            project = tomllib.load(f).get("project", {})
    except (tomllib.TOMLDecodeError, OSError):
        return {}
    urls = project.get("urls", {})
    return urls if isinstance(urls, dict) else {}


def _parse_intervention(text: str) -> dict:
    match = re.match(r"^\s*tick\s*=\s*(\d+)\s*:\s*(.+)$", text, re.DOTALL)
    if match:
        return {
            "tick": int(match.group(1)),
            "what": match.group(2).strip(),
            "source": "supplied by the operator",
            "at": None,
        }
    return {"tick": None, "what": text.strip(), "source": "supplied by the operator", "at": None}


def _noted(entries: list[dict], accepted: dict[str, dict[int, str]]) -> list[dict]:
    """The findings reviewed, each with the note the operator gave beside it."""
    for entry in entries:
        entry["note"] = accepted.get(entry["file"], {}).get(entry["offset"]) or None
    return entries


def _parse_acceptance(text: str) -> tuple[str, int, str]:
    """``file@offset`` or ``file@offset: note``, as the operator reviewed it."""
    match = re.match(r"^\s*(\S+)@(\d+)\s*(?::\s*(.*))?$", text, re.DOTALL)
    if match is None:
        raise ExportError(
            f"--accept takes '<file>@<offset>' as the refusal named it, or '<file>@<offset>: a note'; "
            f"not {text!r}."
        )
    return match.group(1), int(match.group(2)), (match.group(3) or "").strip()


# ---------------------------------------------------------------------------
# Writing the package
# ---------------------------------------------------------------------------


def _dump(work: Path, relative: str, data: Any) -> None:
    path = work / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")


def _light(agent: dict) -> dict:
    return {key: value for key, value in agent.items() if key not in HEAVY_AGENT_KEYS}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _refuse_containment(output_dir: Path, roots: tuple[Path, ...]) -> None:
    """The package is never written inside the run, nor over it."""
    for root in roots:
        if output_dir == root or root in output_dir.parents:
            raise ExportError(
                f"The output directory {output_dir} is inside the run {root}. "
                "The export writes nowhere in a run: choose a directory outside it."
            )
        if output_dir in root.parents:
            raise ExportError(
                f"The run {root} is inside the output directory {output_dir}, "
                "which the export could replace. Choose a directory outside the run."
            )


def resolve_run(input_dir: Path) -> tuple[Path, Path]:
    """The state directory and the run directory of what was given: a run, or its state directory."""
    input_dir = Path(input_dir).resolve()
    state_dir = _state_dir(input_dir)
    return state_dir, _run_root(input_dir, state_dir)


def guard_output(output_dir: Path, input_dir: Path, replace: bool | None = False) -> Path:
    """Refuse an output that is a file, lies inside the run, or holds the run.

    With ``replace`` not None, an output that holds files is refused too,
    unless ``replace`` asks for a package there to be replaced.
    """
    output_dir = Path(output_dir).resolve()
    if output_dir.exists() and not output_dir.is_dir():
        raise ExportError(f"The output path {output_dir} is a file, not a directory.")
    input_dir = Path(input_dir).resolve()
    _refuse_containment(output_dir, (input_dir, resolve_run(input_dir)[1]))
    if replace is not None:
        _refuse_used_output(output_dir, replace)
    return output_dir


def _looks_like_package(directory: Path) -> bool:
    return (directory / "manifest.json").is_file() or (directory / "metadata.json").is_file()


def _refuse_used_output(output_dir: Path, replace: bool) -> None:
    if not output_dir.is_dir():
        return
    held = sorted(p.name for p in output_dir.iterdir())
    if not held:
        return
    if not replace:
        raise ExportError(
            f"The output directory {output_dir} holds files (for example {held[0]}). "
            "Choose an empty directory, or pass --replace to replace a package there."
        )
    if not _looks_like_package(output_dir):
        raise ExportError(
            f"The output directory {output_dir} holds files that are not a package "
            f"(for example {held[0]}), so it is not replaced. Choose an empty directory."
        )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def _our_directories(output_dir: Path) -> list[tuple[Path, int | None]]:
    """The export's own directories beside the output, each with the process that made it.

    A work directory is ``.<output name>.<pid>.<random>.tmp``; one put aside
    while a package is replaced is ``.<output name>.<pid>.<random>.old``.
    """
    found: list[tuple[Path, int | None]] = []
    if not output_dir.parent.is_dir():
        return found
    for stale in output_dir.parent.glob(f".{output_dir.name}.*"):
        if not stale.is_dir():
            continue
        if not (stale.name.endswith(".tmp") or stale.name.endswith(".old")):
            continue
        body = stale.name[len(output_dir.name) + 2 :].removesuffix(".tmp").removesuffix(".old")
        first = body.rsplit(".", 1)[0]
        if first.isdigit():
            found.append((stale, int(first)))
    return found


def _remove_stale_work(output_dir: Path) -> None:
    """Remove what an export that died left beside the output; a live export's directories stay."""
    for stale, pid in _our_directories(output_dir):
        if not _alive(pid):
            shutil.rmtree(stale, ignore_errors=True)


def _work_directory(output_dir: Path) -> Path:
    return Path(
        tempfile.mkdtemp(
            prefix=f".{output_dir.name}.{os.getpid()}.", suffix=".tmp", dir=output_dir.parent
        )
    )


def _aside_directory(output_dir: Path) -> Path:
    aside = Path(
        tempfile.mkdtemp(
            prefix=f".{output_dir.name}.{os.getpid()}.", suffix=".old", dir=output_dir.parent
        )
    )
    aside.rmdir()
    return aside


def _as_if_made(work: Path) -> None:
    """Give the package the mode of a directory made here, not a work directory's private one.

    A work directory is private by design; a package is published as any
    directory the operator makes would be.
    """
    umask = os.umask(0)
    os.umask(umask)
    work.chmod(0o777 & ~umask)


def _place(work: Path, output_dir: Path, replace: bool) -> None:
    _refuse_used_output(output_dir, replace)
    aside: Path | None = None
    if output_dir.is_dir():
        aside = _aside_directory(output_dir)
        os.replace(output_dir, aside)
    try:
        _as_if_made(work)
        os.replace(work, output_dir)
    except OSError as e:
        if aside is not None:
            try:
                os.replace(aside, output_dir)
                aside = None
            except OSError:
                raise ExportError(
                    f"The package could not be put in place at {output_dir}: {e}. The package "
                    f"that was there is whole at {aside}; move it back by hand."
                ) from e
        raise ExportError(f"The package could not be put in place at {output_dir}: {e}") from e
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def export_package(run_dir: Path, output_dir: Path, options: ExportOptions | None = None) -> dict:
    """Write a format-1 package of a recorded run and return its manifest.

    ``run_dir`` holds ``simulation_state/snapshots/`` and, where the run kept
    them, ``logs/``, ``config.yaml``, ``run.log`` and ``llm_calls.jsonl``;
    the state directory itself is accepted too. The run is read, never
    written. The package is written beside its place and moved into it only
    once every file has been scanned, so a package holding a secret is never
    left on disk.
    """
    options = options or ExportOptions()
    input_dir = Path(run_dir).resolve()
    state_dir, run_root = resolve_run(input_dir)
    roots = (input_dir, run_root)
    output_dir = guard_output(output_dir, input_dir, options.replace)

    accepted: dict[str, dict[int, str]] = {}
    for text in options.accept:
        file, offset, note = _parse_acceptance(text)
        if offset in accepted.setdefault(file, {}):
            raise ExportError(
                f"{file}@{offset} is accepted more than once; accept each finding once."
            )
        accepted[file][offset] = note
    # What the operator writes is published as written: a secret in it is refused
    for option, texts in (
        ("--title", [options.title] if options.title is not None else []),
        ("--id", [options.experiment_id] if options.experiment_id is not None else []),
        ("--repository-url", [options.repository_url] if options.repository_url else []),
        ("--upstream-url", [options.upstream_url] if options.upstream_url else []),
        ("--intervention", options.interventions),
        ("--limitation", options.limitations),
        (
            "--accept",
            [note for text in options.accept for note in [_parse_acceptance(text)[2]] if note],
        ),
    ):
        for text in texts:
            found = find_secret(text)
            if found is not None:
                raise SecretFound(
                    option,
                    found[0],
                    found[1],
                    f"the text supplied, {found[1]} characters in",
                    "The text is published as written, so reword it; it cannot be accepted.",
                )
    snapshots, written = _load_snapshots(state_dir)
    ticks = sorted(snapshots)
    min_tick, max_tick = ticks[0], ticks[-1]
    times = {tick: written[tick][0] for tick in ticks}
    known_from = {tick: written[tick][1] for tick in ticks}

    # ---- what the run recorded ------------------------------------------------
    bus_path = _find(roots, "bus_events.jsonl") or _find(roots, "events.jsonl")
    events, events_unreadable = _load_jsonl(bus_path)
    messages_path = _find(roots, "messages.jsonl")
    messages, messages_unreadable = _load_jsonl(messages_path)
    chronicle_path = _find(roots, "chronicle.jsonl")
    chronicle, chronicle_unreadable = _load_jsonl(chronicle_path)
    calls, _ = _load_jsonl(_find(roots, "llm_calls.jsonl"))
    config = _Config(_find(roots, "config.yaml"))
    run_log = _read_run_log(_find(roots, "run.log"))

    kept = [
        e for e in events if _int(e.get("tick")) is not None and min_tick <= e["tick"] <= max_tick
    ]
    dropped = len(events) - len(kept)
    by_tick: dict[int, list[dict]] = {}
    for event in kept:
        by_tick.setdefault(event["tick"], []).append(event)
    kept_messages = [
        m for m in messages if _int(m.get("tick")) is None or min_tick <= m["tick"] <= max_tick
    ]
    messages_dropped = len(messages) - len(kept_messages)

    # ---- the work directory -----------------------------------------------------
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    _remove_stale_work(output_dir)
    work = _work_directory(output_dir)
    try:
        agent_ticks: dict[int, list[int]] = {}
        for tick in ticks:
            snapshot = snapshots[tick]
            world = dict(snapshot)
            agents = snapshot.get("agents")
            if not isinstance(agents, dict):
                raise ExportError(f"The snapshot of tick {tick} holds no agents.")
            light: dict[str, dict] = {}
            for who, agent in agents.items():
                if not (isinstance(who, str) and who.isdigit() and str(int(who)) == who):
                    raise ExportError(
                        f"An agent of tick {tick} is keyed {who!r}, which is not a number."
                    )
                if not isinstance(agent, dict):
                    raise ExportError(f"The record of agent {who} at tick {tick} is not a record.")
                light[who] = _light(agent)
                agent_ticks.setdefault(int(who), []).append(tick)
            world["agents"] = light
            _dump(work, WORLD_PATTERN.format(tick=tick), world)
        chunk_ticks = max(1, options.agent_chunk_ticks)
        for who in sorted(agent_ticks):
            present = agent_ticks[who]
            for start in range(present[0], present[-1] + 1, chunk_ticks):
                end = min(start + chunk_ticks - 1, present[-1])
                chunk = {
                    str(tick): snapshots[tick]["agents"][str(who)]
                    for tick in present
                    if start <= tick <= end
                }
                _dump(work, AGENTS_PATTERN.format(agent=who, start=start, end=end), chunk)

        for tick, tick_events in sorted(by_tick.items()):
            _dump(work, EVENTS_PATTERN.format(tick=tick), tick_events)

        # Conversations per agent; a message to all reaches every agent alive at its tick
        alive_at = {tick: {int(who) for who in snapshots[tick]["agents"]} for tick in ticks}
        conversations: dict[int, list[dict]] = {}
        for message in kept_messages:
            receivers = [_int(message.get("receiver_id"))]
            if message.get("receiver_id") == -1 and _int(message.get("tick")) in alive_at:
                receivers = sorted(alive_at[message["tick"]])
            parties = {_int(message.get("sender_id")), *receivers}
            for party in sorted(p for p in parties if p is not None and p >= 0):
                conversations.setdefault(party, []).append(dict(message))
        spoken_with = sorted(conversations)
        for who in spoken_with:
            _dump(work, CONVERSATIONS_PATTERN.format(agent=who), conversations[who])
        if chronicle:
            _dump(work, CHRONICLE_PATH, chronicle)

        # ---- nothing may leave the run that should not --------------------------
        index: list[dict] = []
        reviewed: list[dict] = []
        world_ticks = {WORLD_PATTERN.format(tick=tick): tick for tick in ticks}
        written_files = sorted(
            (p for p in work.rglob("*") if p.is_file()),
            key=lambda p: p.relative_to(work).as_posix(),
        )
        for path in written_files:
            relative = path.relative_to(work).as_posix()
            reviewed.extend(
                _noted(
                    scan(
                        relative, _read(path), {(relative, o) for o in accepted.get(relative, ())}
                    ),
                    accepted,
                )
            )
            data = path.read_bytes()
            entry: dict = {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            tick = world_ticks.get(relative)
            if tick is not None:
                entry["written_at"] = _iso(times[tick])
                entry["written_from"] = known_from[tick]
            index.append(entry)
        checksums = "".join(f"{entry['sha256']}  {entry['path']}\n" for entry in index)
        (work / CHECKSUMS_PATH).write_text(checksums, encoding="utf-8")

        # ---- the manifest ---------------------------------------------------------
        repository = options.repository or Path(__file__).resolve().parents[2]
        now = options.now or datetime.now(tz=UTC)

        # When the run began and ended: the events say, or else the files' times
        stamps = [e["timestamp"] for e in kept if isinstance(e.get("timestamp"), (int, float))]
        if stamps:
            started, completed = min(stamps), max(stamps)
            start_field = _recorded(_iso(started), "the first bus event's timestamp")
            complete_field = _recorded(_iso(completed), "the last bus event's timestamp")
        else:
            # No events to say: the first and the last snapshot do, each by the
            # time it has, itself where it can
            started, completed = times[min_tick], times[max_tick]
            start_field = (
                _recorded(_iso(started), "the first snapshot's written_at")
                if known_from[min_tick] == _FROM_OWN
                else _derived(_iso(started), "the first snapshot's file time")
            )
            complete_field = (
                _recorded(_iso(completed), "the last snapshot's written_at")
                if known_from[max_tick] == _FROM_OWN
                else _derived(_iso(completed), "the last snapshot's file time")
            )
        anomalies: list[dict] = list(_written_anomalies(times, known_from))
        if calls:
            lost = sum(1 for c in calls if c.get("fallback") is True)
            if lost:
                anomalies.append(
                    {
                        "kind": "model_calls_lost_to_a_fallback",
                        "count": lost,
                        "of": len(calls),
                        "source": "derived: llm_calls.jsonl",
                    }
                )
        for name, count in (
            ("bus_events.jsonl", events_unreadable),
            ("messages.jsonl", messages_unreadable),
            ("chronicle.jsonl", chronicle_unreadable),
        ):
            if count:
                anomalies.append(
                    {
                        "kind": "unreadable_lines",
                        "file": name,
                        "count": count,
                        "source": "derived: the log files",
                    }
                )

        interventions = [
            {
                "tick": r["tick"],
                "what": "resumed from a saved state",
                "source": "recorded: run.log",
                "at": r["at"],
            }
            for r in run_log["resumes"]
        ] + [_parse_intervention(text) for text in options.interventions]
        interventions.sort(
            key=lambda i: (
                i["tick"] if i["tick"] is not None else -1,
                0 if i["source"].startswith("recorded") else 1,
            )
        )

        if options.title is not None:
            title_field = _supplied(options.title)
        elif config.title:
            title_field = _recorded(config.title, "config.yaml, first line")
        else:
            title_field = _missing("no title recorded; pass --title")
        id_field = (
            _supplied(options.experiment_id)
            if options.experiment_id is not None
            else _missing("no identifier recorded; pass --id")
        )

        urls = _pyproject_urls(repository)
        repository_field = (
            _supplied(options.repository_url)
            if options.repository_url
            else (
                _recorded(urls["Repository"], "pyproject.toml at export")
                if urls.get("Repository")
                else _missing("no repository recorded; pass --repository-url")
            )
        )
        upstream_field = (
            _supplied(options.upstream_url)
            if options.upstream_url
            else _missing("no upstream recorded; pass --upstream-url")
        )

        if run_log["running_seconds"] is not None:
            running = _derived(
                run_log["running_seconds"],
                f"the run log's {_lines_of(run_log)}, from each segment's first to its last",
            )
        elif run_log["path"] is None:
            running = _missing("the run kept no log to read the segments from")
        else:
            running = _missing("the run log has no segment with timestamped lines to read")
        if run_log["wall_seconds"] is not None:
            wall = _derived(
                run_log["wall_seconds"], f"the run log's first and last {_lines_of(run_log)}"
            )
        elif stamps:
            wall = _derived(completed - started, "the first and last bus event timestamps")
        elif completed < started:
            wall = _missing(
                "the last snapshot was written before the first was, by the times at hand: "
                "a copy without its times, or a clock that went back"
            )
        else:
            wall = _derived(
                completed - started, _ends_read(known_from[min_tick], known_from[max_tick])
            )

        last_snapshot = snapshots[max_tick]
        grid = (
            _recorded(
                {
                    "width": last_snapshot.get("grid_width"),
                    "height": last_snapshot.get("grid_height"),
                },
                "the last snapshot",
            )
            if isinstance(last_snapshot.get("grid_width"), int)
            and isinstance(last_snapshot.get("grid_height"), int)
            else _missing("the snapshots do not say how wide the world is")
        )
        if config.problem:
            models: Any = _missing(config.problem)
            config_field = _missing(config.problem)
            threshold = _missing(config.problem)
            left_out_field = _missing(config.problem)
        else:
            values, left_out = config.public()
            default = {key: values[key] for key in _DEFAULT_MODEL_KEYS if key in values}
            backends = dict(values.get("llm_backends") or {})
            backends["default"] = default
            provider = values.get("model_provider")
            models = {
                "provider": (
                    _recorded(provider, "config.yaml")
                    if provider is not None
                    else _missing("config.yaml does not say")
                ),
                "backends": backends,
                "agents_assigned": values.get("agent_backends") or {},
            }
            config_field = _recorded(values, "config.yaml: the engine's parameters as written")
            left_out_field = (
                _derived(
                    left_out, "the keys of config.yaml that are not parameters of the simulation"
                )
                if left_out
                else _written([])
            )
            threshold = (
                _recorded(values["rule_establishment_threshold"], "config.yaml")
                if "rule_establishment_threshold" in values
                else _missing("the configuration does not set it; the engine's default applied")
            )

        commit_window = (
            _commit_window(
                repository,
                datetime.fromtimestamp(started, tz=UTC),
                datetime.fromtimestamp(completed, tz=UTC),
            )
            if started is not None and completed is not None
            else _missing("no times to place the run in the history")
        )

        try:
            exporter_version: str | None = importlib.metadata.version("agentciv-sim")
        except importlib.metadata.PackageNotFoundError:
            exporter_version = None
        exporter_commit = _git(repository, "rev-parse", "--short=7", "HEAD")

        # A log the run kept, with nothing inside the snapshots' range, is not a missing log
        if by_tick:
            events_field = _written(
                {
                    "pattern": EVENTS_PATTERN,
                    "first_tick": min(by_tick),
                    "last_tick": max(by_tick),
                    "files": len(by_tick),
                    "count": len(kept),
                    "dropped": dropped,
                    "from": bus_path.name,
                }
            )
        elif bus_path is not None:
            events_field = _written(
                {
                    "pattern": EVENTS_PATTERN,
                    "first_tick": None,
                    "last_tick": None,
                    "files": 0,
                    "count": 0,
                    "dropped": dropped,
                    "from": bus_path.name,
                }
            )
        else:
            events_field = _missing("the run kept no event log")
        if messages_path is not None:
            conversations_field = _written(
                {
                    "pattern": CONVERSATIONS_PATTERN,
                    "agents": spoken_with,
                    "dropped": messages_dropped,
                }
            )
        else:
            conversations_field = _missing("the run kept no messages")

        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "experiment": {"id": id_field, "title": title_field},
            "time": {"started": start_field, "completed": complete_field},
            "ticks": _recorded(
                {"min": min_tick, "max": max_tick, "snapshots": len(ticks)}, "the snapshots"
            ),
            "runtime": {
                "running_seconds": running,
                "wall_seconds": wall,
                "segments": run_log["segments"],
            },
            "source": {
                "repository_url": repository_field,
                "upstream_url": upstream_field,
                "engine_version": _missing(
                    "the run does not record the version of the engine that ran it"
                ),
                "commit": _missing(
                    "the run does not record the commit it ran with; see commit_window"
                ),
                "commit_window": commit_window,
            },
            "models": models,
            "seed": (
                _supplied(options.seed)
                if options.seed is not None
                else _missing("the engine has no seed: the world is generated unseeded")
            ),
            "config": config_field,
            "config_keys_left_out": left_out_field,
            "interventions": interventions,
            "anomalies": anomalies,
            "limitations": [
                {"text": text, "source": "supplied by the operator"} for text in options.limitations
            ],
            "reviewed_findings": [],
            "viewer": {
                "grid": grid,
                "rule_establishment_threshold": threshold,
                "agents": {
                    str(who): {"first_tick": present[0], "last_tick": present[-1]}
                    for who, present in sorted(agent_ticks.items())
                },
            },
            "files": {
                "world": _written(
                    {
                        "pattern": WORLD_PATTERN,
                        "first_tick": min_tick,
                        "last_tick": max_tick,
                        "count": len(ticks),
                    }
                ),
                "events": events_field,
                "agents": _written({"pattern": AGENTS_PATTERN, "chunk_ticks": chunk_ticks}),
                "conversations": conversations_field,
                "chronicle": (
                    _written({"path": CHRONICLE_PATH, "entries": len(chronicle)})
                    if chronicle
                    else _missing("the run kept no chronicle")
                ),
                "index": _written(index),
                "checksums": _written(
                    {"path": CHECKSUMS_PATH, "algorithm": "sha256", "format": CHECKSUMS_FORMAT}
                ),
            },
            "unavailable": [],
            "generated": {
                "by": f"src/replay/package.py, by way of {options.command}",
                "format_version": FORMAT_VERSION,
                "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "exporter_version": (
                    _recorded(exporter_version, "the agentciv-sim package installed at export")
                    if exporter_version
                    else _missing("agentciv-sim is not installed as a package at export")
                ),
                "exporter_commit": (
                    _recorded(exporter_commit, "the repository at export")
                    if exporter_commit
                    else _missing("the exporter was not run from a git checkout")
                ),
            },
        }
        # The manifest carries the configuration and the title as well as what
        # was reviewed, so it is scanned too; a finding of its own that the
        # operator accepted is written into it, which moves nothing before it
        manifest_text = ""
        for _pass in range(2):
            manifest["reviewed_findings"] = [
                dict(entry, source="supplied by the operator: looked at, and kept")
                for entry in reviewed
            ]
            manifest["unavailable"] = _unavailable(manifest)
            manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
            found = _noted(
                scan(
                    "manifest.json",
                    manifest_text,
                    {("manifest.json", o) for o in accepted.get("manifest.json", ())},
                ),
                accepted,
            )
            known = {(entry["file"], entry["offset"]) for entry in reviewed}
            fresh = [entry for entry in found if (entry["file"], entry["offset"]) not in known]
            if not fresh:
                break
            reviewed.extend(fresh)
        matched = {(entry["file"], entry["offset"]) for entry in reviewed}
        unmatched = sorted(
            (file, offset)
            for file, offsets in accepted.items()
            for offset in offsets
            if (file, offset) not in matched
        )
        if unmatched:
            file, offset = unmatched[0]
            raise ExportError(
                f"Nothing was found at {file}@{offset}, so there is nothing to accept there: "
                "the offset is as the refusal named it."
            )
        (work / "manifest.json").write_text(manifest_text, encoding="utf-8")
        _place(work, output_dir, options.replace)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return manifest


__all__ = [
    "AGENTS_PATTERN",
    "CHECKSUMS_FORMAT",
    "CHECKSUMS_PATH",
    "CHRONICLE_PATH",
    "CONVERSATIONS_PATTERN",
    "EVENTS_PATTERN",
    "FORMAT",
    "FORMAT_VERSION",
    "HEAVY_AGENT_KEYS",
    "WORLD_PATTERN",
    "ExportError",
    "ExportOptions",
    "SecretFound",
    "export_legacy",
    "export_package",
    "guard_output",
    "resolve_run",
]
