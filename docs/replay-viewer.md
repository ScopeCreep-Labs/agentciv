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

**The feed.** A tick's events are listed as recorded, each said in words
with what it holds and never as its type's name, and a figure is shown as
the engine recorded it (a wellbeing that fell from 1 to 0.995 says so). Two
kinds are not listed as they stand. A structure taking its upkeep is
recorded once per structure per tick, with no agent, and a long run has
hundreds of a tick, all at its end: the feed carries one line per tick
instead, counted from the tick's events and saying so, so that its two
hundred lines keep what the agents did. The bookends of a tick and of an
agent's turn are the engine's bookkeeping, and are left out where the feed
is gathered. Nothing in the records is changed, and a counted line is a
figure the viewer works out, labelled as such.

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

## The standalone page

The viewer has a page of its own, apart from the site:
`src/frontend/replay.html`, built by `npm run build:replay` into
`dist-replay/`. The directory holds `replay.html` and two assets and nothing
else: no site navigation, no other page, no backend and no socket, and a test
builds it and reads the bundle to see that it reaches neither the live API
nor the websocket. It is read-only, and it is the whole document, in or out
of an embed.

The build uses a relative base, so the directory deploys at a domain root or
under any subdirectory without rebuilding; `npm run build:replay -- --base
/replay/` sets an absolute base for a host that wants one. Open the page with
the address of a package:

```
replay.html?replay=runs/pilot-002/manifest.json
```

A relative `replay` is taken from the page's own directory. Without `replay`
the page says that no replay is linked, and lists what an address can hold.

The repository's examples are this page and an article that embeds it three
times over the synthetic sample; `examples/replay/README.md` has the two
commands that build and serve them.

## Deep links

Everything a reader can reach has an address, and the page's address follows
the view as the reader moves: a seek, a selection, another panel or filter
replaces the address without adding an entry to the history, so the address
bar, or the toolbar's *Copy link*, always gives the view as it stands.

| Parameter | Says | When it cannot be taken as asked |
|---|---|---|
| `replay` | The package: its directory, its `manifest.json`, or an older layout's `metadata.json`. | Without it nothing is opened. |
| `tick` | A whole number; the last tick by default. | Beyond either end of the replay, the nearest end. Not a whole number: the last tick. |
| `agent` | An agent's number, never a name. | Not a whole number, not in the replay, not born yet at the tick, or last recorded before it: nothing is selected. |
| `structure` | A tile, as `x,y`, for the structure standing on it. | Not a tile written as `x,y`, or nothing standing there at that tick: nothing is selected. Given with `agent`, the structure is selected and the agent is not. |
| `panel` | `inspector`, `spotlight` (the default), `chronicle` or `rules`. | Any other word: the default. |
| `filter` | The feed's: `reasoning`, `conversation`, `building`, `watcher`, or `all` (the default). | Any other word: the default. |
| `autoplay` | `true` or `false` (the default). | `true` in an embed: the embed starts paused. |
| `speed` | Ticks a second, from `0.25` to `16`; `1` by default. | Outside the range: the nearest end. Not a number: the default. |
| `embed` | `true` in an embed's own address. | See below. |
| `theme` | `light` (the default), `dark` or `system`. | The viewer is light: `dark` and `system` show light until a dark theme lands as its own change, and the about panel says so. |

What was asked and not taken is said in the about panel and on the console,
and in an embed also in a brief line over the viewer, and the address is
corrected where it can be: a tick beyond
the end becomes the last tick, a structure that was not standing is dropped. Of
a repeated parameter the first is kept. What a tick holds is never inferred
from an address: an agent or a structure is shown only where the records of
that tick hold it.

## Embedding

An embed is the same page in an iframe, with `embed=true` in its address. It
starts paused, whatever `autoplay` says; its own address keeps `embed` as the
view changes; and a link copied out of it, or the whole replay opened out of
it, never carries `embed`, so following one leaves the frame. The toolbar
keeps all of its acts inside the frame. Below 768 pixels wide the toolbar is
one row that scrolls, and the panel opens over the map from a button, as it
does on the site.

The snippet is the toolbar's *Copy embed*:

```html
<iframe
  src="https://example.org/replay/replay.html?replay=runs%2Fpilot-002%2Fmanifest.json&amp;tick=26&amp;agent=4&amp;embed=true&amp;autoplay=false"
  title="The run's title: Agent 4 at tick 26"
  width="100%"
  height="400"
  loading="lazy"
  allow="clipboard-write"
  allowfullscreen></iframe>
```

The height is the viewer's as it stands when the snippet is copied, and may
be edited. The `title` says what the frame shows and is what a screen reader
reads for it. `allow="clipboard-write"` lets the embed copy a link or a
snippet of its own from inside the frame, where a browser would otherwise
refuse; where it is refused all the same, the viewer lays the text out to be
copied by hand.

Several embeds on one page are fine: each opens the package for itself and
keeps its own copy, so they share nothing and cannot disagree. An embed that
is off screen, or in a hidden tab, stops drawing until it is seen again. An
embed asks for nothing from the page around it: the examples' article is
three frames and words, with no script.

## Hosting

**The viewer and the package need not share a host.** Both are static files.
`replay` may be absolute, as `https://data.example.org/runs/pilot-002/manifest.json`,
and the page then reads the package across origins. A browser asks the
package's server for leave first, so that server must answer with
`Access-Control-Allow-Origin`: the page's origin, or `*` for a public
package. Nothing of the reader's is asked for. A request to another origin
carries no cookie and no password, so a package there is public; on the
page's own origin the browser sends what it sends for the page itself, so
a host may keep a package behind a password. No `Referer` is sent with any
request. A page on
HTTPS cannot read a package served on plain HTTP; the browser stops it.

**A page on plain HTTP checks less.** A browser offers a digest only on a
secure context (HTTPS, or localhost). Elsewhere each file is still checked
against the index by its byte count alone; the about panel says which check
was made, and nothing else changes.

**What the page fetches beyond the package.** Two typefaces, Lora and Inter,
from Google Fonts, as the site does. A host that wants no third-party request
can delete the three `<link>` elements for them from `replay.html`, before or
after the build; the viewer then falls back to Georgia and the system's sans.

**Deploying.** `npm run build:replay` writes `dist-replay/`; upload it to
where it will be served. It works at a domain root or under a subdirectory
(`https://example.org/labs/replay/`) without rebuilding, and a package beside
it is `replay=data/pilot-002/manifest.json`. `npm run build:example` does
exactly that for the examples: the viewer's build into `examples/replay/`,
beside the article and the sample, a directory to upload as it stands.

## Caching

**The manifest is never left to a cache.** It is asked for afresh each time a
page opens a package (`cache: "no-cache"`, which always checks with the
server, a `304` when it is unchanged), and an older layout's `metadata.json`
in the same way; so a corrected manifest is seen at the next open. Send
`Cache-Control: no-cache` for it.

**Every other file is checked against the manifest.** A browser may cache a
package's files as it likes: each is compared with the manifest's index as it
loads, by byte count and, on a secure context, by SHA-256, and one that
differs is refused as unlike its index, never shown under another's name. A
stale file cannot pass for a new one; it can only be refused. So:

- never change a package in place. A corrected run is a new directory, and
  the page's `replay` names that;
- give the package's files a cache lifetime you would wait out (a day, or
  `no-cache`): a reader whose cache holds a file of the old package sees that
  file refused until the cache lets it go.

**The page's own files.** `replay.html` is small and names its assets by a
hash of their content: send it with `Cache-Control: no-cache`, and let
`assets/` be kept for as long as you like (`immutable`, a year), since a new
build has new names. A page whose package is gone says so, by the file it
asked for, and shows nothing in its place.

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
