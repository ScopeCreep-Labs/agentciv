# The replay viewer

The replay viewer shows a recorded simulation from a replay package
(`docs/replay-format.md`) tick by tick, from static files alone: no
simulation, no backend, no socket. The fishbowl page on the AgentCiv site
is one shell over it; the standalone page and its embeds are others, and
all read a package the same way.

## Reading a package

**The manifest comes first.** A viewer fetches `manifest.json` and nothing
else until it has it, and fetches it afresh each time (the browser's
`cache: "no-cache"`), so that a corrected package is seen. It reads a
package whose `format` is `agentciv-replay` and whose `format_version` is a
major version it knows; of another version it says so in words and loads
nothing. A `metadata.json` without a `format` field is the older layout,
read as described below. A file that is missing, unreadable, or holds
another tick's record is named by its path, and nothing stands in for it.

**Files are named from the manifest, never guessed.** Each group under
`files` is either an object with a `value` or one with a `reason`. A
viewer fills a pattern with Python-style fields:

| What | Pattern | Filled with |
|---|---|---|
| The world of a tick | `files.world.value.pattern` | `tick` |
| The events of a tick | `files.events.value.pattern` | `tick` |
| An agent over a range of ticks | `files.agents.value.pattern` | `agent`, `start`, `end` |
| An agent's conversations | `files.conversations.value.pattern` | `agent` |
| The chronicle | `files.chronicle.value.path` | |

A world file exists for each tick from `files.world.value.first_tick` to
`last_tick` when `ticks.value.snapshots` equals `last_tick - first_tick + 1`;
where it is fewer, the ticks without one are named in `anomalies` as
`snapshots_missing`, and a viewer has nothing to show for them. An events
file exists only for a tick that has events: the index says which ticks
have one, so a tick with none had no events, while an events file the
index lists and does not have is named as missing. An agent's files cover
its ticks from
`viewer.agents[id].first_tick` to `last_tick`, in ranges of
`files.agents.value.chunk_ticks` counted from its first tick. An agent has
no conversations file when it never spoke or heard.

**What each file is for.** The map, the rules, the structures, the
population figures and the spotlight need only the world file of the tick.
An agent's memories, the paths it has walked and the rest of its long
lists are in its own file, fetched when the agent is selected. The feed
reads the tick's events; the chronicle panel reads the chronicle up to the
tick; an agent's conversations are fetched when asked for.

**Tick truth.** Everything shown belongs to the tick selected. An agent,
a structure, a rule, a recipe, a chronicle entry or a message is shown only
from the tick it appears in: the files of the tick are the whole of the
evidence, and nothing from a later tick stands in for an earlier one.

**Integrity.** `files.index.value` holds the path, the byte size and the
SHA-256 of every file of the package but the manifest and the checksum file
(and, for each world file, when its snapshot was written and where that is
known from),
and `checksums.json` holds the same digests as `sha256sum` writes them, so
a package can be checked on disk with `sha256sum -c checksums.json` run
from inside it. A viewer may check a file's digest as
it loads it where the browser offers `SubtleCrypto`, which it does only on
a secure context; where it cannot, it says that the files are not checked.

**What the viewer says about the run.** The manifest's fields are each
recorded, derived, supplied or missing, and the viewer says which. Figures
it works out itself (a population count, a wellbeing share, a movement
between two ticks) are derived, and are labelled so.

## The older layout

A `metadata.json` without `format` describes chunks of ticks. Its
`snapshot_chunks` and `event_chunks` name files holding whole snapshots and
events for a range of ticks; `chronicle.json` and `messages.json` sit
beside it. There is no manifest, so nothing can be said of where the run
came from; a viewer shows the run and says that its provenance is unknown.
Nothing says when an agent was alive either, so a viewer reads the
snapshot files at open to learn it, and one that cannot be read is left
out: a tick missing between its neighbours is named when it is asked for,
and the rest of the run plays.
