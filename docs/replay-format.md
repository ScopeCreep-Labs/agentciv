# The replay package

A replay package is a recorded simulation in a form a viewer can read tick
by tick from static files. It holds everything needed to show any tick as it
stood, and a manifest that says, for every fact about the run, whether it was
recorded, derived (and how), supplied by the operator, or is not to be had.
Nothing in it is filled in by guesswork.

The export command is `scripts/export_replay.py`. How a viewer reads a
package is in `docs/replay-viewer.md`. The format is `agentciv-replay`,
version 1.

## The files

```
<package>/
  manifest.json                        what the run is, and an index of every file
  world/tick_000070.json               one file per tick
  agents/<id>/chunk_000050_000070.json one file per agent per range of ticks
  events/tick_000069.json              one file per tick that has events
  conversations/agent-<id>.json        one file per agent that spoke or heard
  chronicle.json                       the chronicle, in order
  checksums.json                       the same index, as sha256sum writes it
```

All paths are relative to the manifest, so a package works wherever it is
put and whatever it is called.

A **world file** holds the tick as the engine recorded it: the tiles with
their terrain, resources and structures, the collective rules with their
votes, the discovered recipes, and each agent as it stood, without the lists
that grow long with the agent. Those lists, fixed by name, are `memories`,
`visited_tiles`, `known_resources`, `met_agents` and `recent_actions`. On a
run of thirteen agents a world file is 12 KB compressed, on average, and
its events 17 KB; an agent's record for fifty ticks 620 to 770 KB, and for
its last twenty 270 to 400 KB, since a record grows with what the agent
remembers.

An **agent file** holds the agent's whole record, exactly as recorded, for
each tick of its range in which the agent existed. The manifest says, for
every agent, its first and last tick, and how many ticks a file covers; a
viewer names the file for agent `a` over ticks `s` to `e` by the manifest's
pattern, `agents/{agent}/chunk_{start:06d}_{end:06d}.json`, with ranges
counted from the agent's first tick.

An **events file** holds the bus events of its tick in the order the engine
logged them: actions, thoughts, messages, governance, structures, the
watcher's reports. Events without a tick, or with a tick outside the
snapshots, are left out and counted in the manifest. There is a world file
for each tick the run has a snapshot for; a tick between the first and the
last without one is named under `anomalies`, as `snapshots_missing`.

A **conversations file** holds, in order, every message the agent sent or
received up to the last snapshot. A message to all nearby is in the file of
every agent alive at its tick. The engine logs each such message once per
agent who heard it, so this case arises only in records written by hand.

## The manifest

Every field that could be unknown is one object: `{"value": ...,
"source": "recorded: ..."}` for what the run recorded, `{"value": ...,
"source": "derived: ..."}` for what the export worked out and how,
`{"value": ..., "source": "supplied by the operator"}` for what only the
operator knows, or `{"value": null, "reason": "..."}` for what is not to be
had. `unavailable` lists every field of the last kind, with its reason.

| Group | Holds | Where it comes from |
|---|---|---|
| `experiment` | `id`, `title` | supplied; a title otherwise from the first line of `config.yaml` |
| `time` | `started`, `completed` | the earliest and the latest bus event timestamp; otherwise the first and the last snapshot's own `written_at`, and for a run from before their file times |
| `ticks` | `min`, `max`, how many snapshots | the snapshots |
| `runtime` | `running_seconds`, `wall_seconds`, the segments | `run.log`: each segment from its first timestamped line to its last, closed by the log's own "Simulation ended" line (`ended: true`) or by a resume or the end of the file (`ended: false`). Without a log the wall comes from the events' timestamps, or without events from the first and the last snapshot, by the time each has, each end named by where its time is known from; where the last is written before the first by the times at hand, there is no wall to give, and it says so. The source says what was read, and, for a log of both kinds, how its days were placed |
| `source` | `repository_url`, `upstream_url`, `engine_version`, `commit`, `commit_window` | supplied, or `pyproject.toml` at export; the run records neither the version nor the commit it ran with |
| `models` | the provider, each backend's model and settings, which agents were assigned to which | `config.yaml`, without endpoints, key names and local paths |
| `seed` | | supplied by the operator, as for a run a script made from a seed it knows; otherwise never recorded: the engine has none |
| `config` | the engine's parameters | `config.yaml`, as written, without endpoints, key names and local paths, and any key that is not a parameter |
| `config_keys_left_out` | the names of the keys of `config.yaml` that are not parameters of the simulation | |
| `interventions` | what was done to the run by hand | resumes from `run.log`; the rest supplied, each `tick=N: what was done`; by tick, and at one tick what was recorded before what was supplied |
| `anomalies` | what the records show | derived, as below |
| `limitations` | what a reader should know | supplied |
| `reviewed_findings` | secrets looked at and meant to be kept | supplied, through `--accept` |
| `viewer` | the grid, the rule establishment threshold, each agent's first and last tick | the snapshots and `config.yaml` |
| `files` | the patterns and ranges of every kind of file, `index` with the path, byte size and SHA-256 of every file but the manifest and the checksum file, each world file's `written_at` with `written_from`, and the checksum file | written by the export; the times from the snapshots, or from their files for a run from before |
| `unavailable` | every field with no value, and why | |
| `generated` | by what, when, from which version and commit of the exporter | |

`commit_window` is the nearest thing to a commit the run can have: the last
commit of the repository at or before the run's start, the first after its
completion, and those that landed while it ran. It says so in its source. A
run that restarted several times may have run different code in each
segment.

The run log's lines carry their date, and before the engine wrote it they
carried a time of day alone. With the date, a day turned is read from the
date; a line a minute or more behind the one before it, on its day or
across midnight, is a clock put back, and time goes on from the new
reading; a line a little behind, or of an earlier date at nearly the same
time, is out of order and moves no clock. Without the date, a time nearly a
day behind the one before it is read as a day turned, and a small step back
as a line out of order; a clock put back by hours, or a line out of order
across midnight, cannot be told from these, and the running time of such a
segment is then wrong by the size of the change. Where one log holds both
forms, the first dated line is read as the same day, or the day after the
last undated one, and the source under `runtime` says so.

The run log's times are the clock of the machine that ran it: local time,
with no zone. Only differences within the log are measured. The `at` of a
resume is that time, as logged; every other time in the manifest is UTC.
Where that clock changes with the seasons, the hour it goes back is read
as a clock put back, and the time between the last line before the change
and the first after it is not to be had; the hour it springs forward is
counted as an hour of running. A date that goes back by more than a day
with the clock is believed once the next line agrees with it.

## How the derived anomalies are read

- *Snapshots written together:* in a run where some consecutive snapshots
  are a second or more apart, the tick loop cannot write two within a
  second. A run of consecutive snapshots written under a second apart was
  written together, after the fact; the anomaly names the ticks and when
  the last was written. In a run too fast to tell, nothing is said. The
  times read are the snapshots' own `written_at` where they have it, and
  else their files' times; the anomaly says which. The
  first tick a resumed run wrote may have been rewritten too. A resume
  saves the resumed tick's snapshot again before the first new tick runs,
  so that snapshot's `written_at` is the resume: a record says when it was
  last written, and its first writing is not to be had. What was done is
  for the operator's `--intervention`.
  A re-save slower than a tick a second is invisible, unless it was made
  after later ticks had been written.
- *Snapshots missing:* the ticks between the first and the last that have
  no snapshot.
- *A snapshot written after later ticks:* one whose time, its own or its
  file's, is later than that of a snapshot of a tick after it.
- *A snapshot time unreadable:* one whose `written_at` is not a time that
  can be read; its file's time stands in, and says so.
- *Model calls lost to a fallback:* the calls in `llm_calls.jsonl` marked
  `fallback`, of all the calls.
- *Unreadable lines:* lines of a log that are not a record, by file.

These say what the files show. What was done is for the operator to say.

## When a snapshot was written

The engine writes into every snapshot the moment the file was written:
`written_at`, the epoch time at its top level, beside the tick. It cannot
be lost by a copy. The manifest's index shows it for each world file, to
the second, with `written_from: "recorded: the snapshot's written_at"`,
and the world file itself carries it whole. A snapshot from before the
engine wrote it says nothing, and its file's time is all the evidence
there is: the index shows that, with `written_from: "derived: the file's
time"`. A run begun before and resumed after has both, each read its own
way. A `written_at` that is not a time that can be read is named under
`anomalies`, and the file's time stands in. A checkpoint
(`world_state.json`) carries `written_at` too, that of its last save.

A record of a run from before that is to be copied must be copied with its
file times kept (`cp -a`), or exported first.

## Exporting a run

```
python3 scripts/export_replay.py --input data/<run>/simulation_state --output <package dir> \
    --id pilot-001 --title "Twelve agents, three models" \
    --repository-url https://github.com/example/agentciv \
    --intervention "tick=16: a rule fix, applied by hand" \
    --limitation "thinking left on; a tick took minutes"
```

`--input` is the run directory, holding `simulation_state/snapshots/` and,
where the run kept them, `logs/`, `config.yaml`, `run.log` and
`llm_calls.jsonl`; the state directory itself is accepted too, and either
way the run's other files are found, never those of another run in the
current directory. `--intervention`, `--limitation` and `--accept` repeat.
`--agent-chunk-ticks` sets how many ticks an agent file covers (50).

The export reads the run and writes nowhere in it. The run is the directory
given, or its parent when that is named `simulation_state`; an output
directory inside it, or one holding it, is refused, with or without
`--replace`. The package is written into a directory of the export's own
beside the output, named `.<output name>.<process number>.<random>.tmp`,
and moved into place only when every file has been scanned. An export that
is killed or refused leaves no such directory; one that is killed outright
does, and the next export beside the same output removes it, and any
`.<output name>.<process number>.<random>.old` left by a kill in the
middle of a replacement, never one whose process is still running. An
output directory that holds files is refused unless it holds a package and
`--replace` is passed; the old package is moved aside before the new one is
put in its place, and back if that fails.

The export takes about nine seconds on a run of seventy ticks and thirteen
agents, and writes about 180 files and a manifest of 53 KB.

A file that is not text in UTF-8 stops the export, named; a byte order mark
at the start of a file is allowed.

## What never leaves a run

No file of a package may hold a credential or an authentication header, an
address with a user name and password in it, a private or local network
address, or a local file path. The export scans every file it wrote, the
manifest included. An address is read out of a URL and parsed rather than
matched as text, so that `http://llm-router:8080`, `http://[fd00::10]:8080`
and `http://2130706433/` are each seen for what they are; a private, shared,
link-local or loopback address on its own is seen too. Tokens known by their
shape are known by it. On a hit the export stops, names the file, the record
or line, and the kind of secret without repeating the value, and writes no
package; it exits with 2. A usage error or a record that cannot be read
exits with 1.

A finding the operator has looked at and means to keep is accepted with
`--accept "<file>@<offset>: a note"`, as the refusal named it, and is
recorded in the manifest under `reviewed_findings`; an acceptance with
nothing at that place, or the same finding accepted twice, is refused. What
the operator writes on the command line, whichever option it is given to,
is published as written, so a secret in it is refused and cannot be
accepted: reword it. The offset is the file's own, so an acceptance holds
for the same run exported again by the same version of the export.

A word of eight characters or more after a name that holds a secret is
taken for one, and so is a quoted phrase of eight or more: `token:
gathering` or `the secret: "look before you leap"` in a thought stops the
export. Look at the record the refusal names, and accept the finding if it
is nothing.

The configuration's endpoints, key names and local paths are dropped before
that, as is every key that is not a parameter of the simulation (their names
are kept, in `config_keys_left_out`). The run log and the config's comments
are never copied: the run log's timestamps, resume lines and the tick
numbers of its "Simulation ended" lines are read, nothing else.

## The older layout

Before packages had a version, the export wrote `metadata.json` with
chunks of fifty ticks under `snapshots/` and `events/`, a `chronicle.json`
and a `messages.json`. The fishbowl page reads that layout from
`replay_data/`. The export still writes it under `--format 0`, unchanged
except that the run is protected as above. That layout is written over
whatever is in the output directory, is not scanned, and takes no
`--accept` or `--replace`: the command refuses those two with it. A viewer
reads both layouts from one manifest: the older `metadata.json` has no
`format` field, which tells the two apart.
