# Replay examples

Two pages over one replay: the viewer's own page, and an article that embeds it
three times at three ticks. The replay is the repository's synthetic sample,
written by `scripts/generate_test_replay.py` with no model anywhere in it. It
is here so that the viewer can be tried without a recorded run, and it says
what it is in its title, in its limitations and in the article's first lines.

## What is here

| Path | What it is |
|---|---|
| `article.html` | An article with three embeds of one replay, at ticks 6, 12 and 17, each followed by the markup that made it. |
| `data/sample/` | The synthetic sample, a replay package ([`docs/replay-format.md`](../../docs/replay-format.md)), committed. |
| `replay.html`, `assets/` | The standalone viewer's build, made by `npm run build:example`. Not committed: it is a build. |

The article has no script and fetches nothing for its looks. Each frame is the
markup the viewer's own *Copy embed* button gives for that view, with the
viewer's address made relative because the viewer sits beside the article.

## Build and serve

```bash
cd src/frontend
npm install
npm run build:example     # the viewer, into examples/replay/
npm run preview:example   # serves examples/replay/ at http://localhost:4174/
```

Then open <http://localhost:4174/article.html>, or the viewer on its own at
<http://localhost:4174/replay.html?replay=data/sample/manifest.json>.

Any static server over `examples/replay/` will do once the viewer is built,
`python3 -m http.server 8000 --directory examples/replay` for instance. The
directory is what a host uploads: it works at a domain root or under any
subdirectory, and nothing in it is rebuilt for either.

## What an address says

Both pages take the same parameters, and the article's three frames are three
examples of them:

| Address | Shows |
|---|---|
| `replay.html?replay=data/sample/manifest.json&tick=6&structure=1,0` | Tick 6, with the structure standing at the tile (1, 0) selected. |
| `replay.html?replay=data/sample/manifest.json&tick=12&agent=5` | Tick 12, with Agent 5 selected. |
| `replay.html?replay=data/sample/manifest.json&tick=17&panel=rules` | Tick 17, with the rules panel on show. |

`embed=true` makes a frame an embed: no site navigation, paused until the
reader plays it. `autoplay`, `speed`, `filter` and `theme` are the rest; the
viewer's documentation has each, with what happens when an address asks for
something the replay does not hold (a tick beyond the end, an agent not yet
born): the viewer shows what it can and says what it left out.

## The sample again

```bash
python3 scripts/generate_test_replay.py --examples
```

writes the sample as it is committed, over the one in `data/sample/`. It
refuses, and changes nothing, if that directory holds a file that is not of
the package. The run is the same for its seed, so the package is the same but
for when it was written and from which commit;
`tests/test_sample_replay.py` holds the committed
sample to what the script writes, and to its own records agreeing with one
another.

Without `--examples` the script writes the same run in the older layout, where
the site's pages read a replay (`src/frontend/public/replay_data/`), and
`--format 1 --output DIR` writes a package somewhere else.

## Further

- [The viewer's documentation](../../docs/replay-viewer.md): reading a package,
  the standalone page, deep links, embedding, hosting on another origin, and
  caching.
- [The replay format](../../docs/replay-format.md): what a package holds.
