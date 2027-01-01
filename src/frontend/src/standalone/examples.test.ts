/**
 * The examples' article, examples/replay/article.html: its three embeds are
 * the viewer's own snippet for their views, with the viewer's page made
 * relative to the article; each address is one the viewer takes as it stands,
 * over the sample as committed, and shows what its caption says; and each
 * link opens the full replay at that view.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import { committed, framesIn, SAMPLE, servedFromDisk } from "../replay/onDisk.test-support";
import {
  DEFAULT_VIEW,
  buildEmbedCode,
  buildViewUrl,
  type Known,
  parseViewParams,
  type ViewState,
} from "../replay/params";
import { type RawWorld, openReplaySource } from "../replay/source";

const ARTICLE = "https://example.org/examples/replay/article.html";
const VIEWER = "https://example.org/examples/replay/replay.html";
const MANIFEST = "https://example.org/examples/replay/data/sample/manifest.json";
const REPLAY = "data/sample/manifest.json";
const HEIGHT = 400;

const article = committed("article.html");
const manifest = JSON.parse(committed("data/sample/manifest.json")) as { experiment: { title: { value: string } } };
const TITLE = manifest.experiment.title.value;

/** The three views the article embeds, as its captions say them. */
const VIEWS: ViewState[] = [
  { ...DEFAULT_VIEW, replay: REPLAY, tick: 6, structure: { x: 1, y: 0 }, embed: true },
  { ...DEFAULT_VIEW, replay: REPLAY, tick: 12, agent: 5, embed: true },
  { ...DEFAULT_VIEW, replay: REPLAY, tick: 17, panel: "rules", embed: true },
];

/**
 * Markup as it is once pasted into a page and set under its element: compared
 * line by line with the ends trimmed, since a page indents a pasted snippet
 * to its own place and that is the only thing it changes.
 */
const reindented = (markup: string) => markup.split("\n").map((line) => line.trim()).join("\n");
/** An address the viewer writes for itself, named as the article names the viewer beside it. */
const beside = (address: string) => address.replace(VIEWER, "replay.html");
const snippets = VIEWS.map((view) => reindented(beside(buildEmbedCode(VIEWER, view, { title: TITLE, height: HEIGHT }))));
const links = VIEWS.map((view) => beside(buildViewUrl(VIEWER, view)));
const embeds = framesIn(article);
// An anchor's address as a browser reads it: `&amp;` in the source is `&`
const fullReplayLinks = [...article.matchAll(/<a href="(replay\.html[^"]*)"[^>]*>([^<]*)<\/a>/g)].map((match) => [
  match[1].replace(/&amp;/g, "&"),
  match[2],
]);

type Tile = { structures?: unknown[] };
type Rule = { text: string; established: boolean };
const tilesOf = (world: RawWorld) => world.tiles as Tile[][];
const rulesOf = (world: RawWorld) => (world.collective_rules ?? []) as Rule[];

test("the article embeds the viewer's own snippet three times, at three ticks of one replay", () => {
  assert.equal(embeds.length, 3);
  assert.deepEqual(embeds, snippets);
  assert.equal(new Set(VIEWS.map((view) => view.tick)).size, 3);
  for (const view of VIEWS) assert.equal(view.replay, REPLAY);
});

test("each embed's address is one the viewer takes as it stands, and shows what its caption says", async () => {
  const source = await openReplaySource(MANIFEST, { fetch: servedFromDisk(SAMPLE).fetch });
  await source.ready;
  const worlds = new Map<number, RawWorld>();
  for (const view of VIEWS) worlds.set(view.tick!, await source.world(view.tick!));
  worlds.set(5, await source.world(5));
  worlds.set(11, await source.world(11));
  const standing = (x: number, y: number, tick: number) =>
    ((tilesOf(worlds.get(tick)!)[x]?.[y]?.structures?.length ?? 0) > 0);
  const known: Known = {
    minTick: source.ticks.min,
    maxTick: source.ticks.max,
    agentTicks: (id) => source.agentTicks(id),
    structureAt: standing,
  };

  for (const [number, embed] of embeds.entries()) {
    // The attribute as a browser reads it: `&amp;` in the source is `&`
    const address = new URL(/src="([^"]+)"/.exec(embed)![1].replace(/&amp;/g, "&"), ARTICLE);
    assert.equal(address.pathname, new URL(VIEWER).pathname, "the viewer beside the article");
    const { view, reports } = parseViewParams(address.search, known);
    assert.deepEqual(reports, [], `embed ${number + 1}: nothing to report`);
    assert.deepEqual(view, VIEWS[number]);
  }

  // What the captions say, in the sample's own records
  assert.equal(standing(1, 0, 6), true, "the shelter stands at (1, 0) from tick 6");
  assert.equal(standing(1, 0, 5), false, "and not at tick 5");
  assert.equal("5" in worlds.get(12)!.agents, true, "Agent 5 is in the tick-12 world");
  assert.equal("5" in worlds.get(11)!.agents, false, "and not in the tick-11 world");
  const [rule, ...others] = rulesOf(worlds.get(17)!);
  assert.equal(others.length, 0, "one rule by tick 17");
  assert.equal(rule.text, "Share what you gather with whoever has none.");
  assert.equal(rule.established, true);
  assert.equal(rulesOf(worlds.get(5)!).length, 0, "no rule at tick 5");
});

test("each embed's link opens the full replay at the same view, and never as an embed", () => {
  assert.deepEqual(
    fullReplayLinks.map(([href]) => href),
    links,
  );
  for (const [href, words] of fullReplayLinks) {
    assert.ok(!href.includes("embed"), href);
    assert.match(words, /full replay/i);
  }
});

test("each embed's markup is shown beside it as text, escaped, never as markup", () => {
  const shown = (embed: string) =>
    reindented(embed)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  /** Where a run of lines is found from a point, allowing what shares the run's first and last lines. */
  const runAt = (hay: string[], needle: string[], from: number, firstPrefix = "", lastSuffix = "") =>
    hay.findIndex((line, at) =>
      at >= from &&
      needle.every((wanted, j) => {
        const held = hay[at + j];
        if (held === undefined) return false;
        if (j === 0) return held === firstPrefix + wanted;
        return j === needle.length - 1 ? held === wanted + lastSuffix : held === wanted;
      }),
    );
  const lines = reindented(article).split("\n");
  for (const [number, embed] of embeds.entries()) {
    const frame = embed.split("\n");
    const at = runAt(lines, frame, 0);
    assert.ok(at >= 0, `embed ${number + 1}: its frame is in the article`);
    assert.ok(
      runAt(lines, shown(embed).split("\n"), at + frame.length, "<pre><code>", "</code></pre>") >= 0,
      `embed ${number + 1}: its markup is shown after it, as text`,
    );
  }
  assert.equal(lines.filter((line) => line === "<iframe").length, 3, "three frames open, and none in a code block");
});

test("the article says the replay is synthetic before its first embed and in its title, and is words and frames only", () => {
  const before = article.slice(0, article.indexOf("<iframe"));
  assert.match(article, /<html lang="en">/);
  assert.match(/<title>([^<]*)<\/title>/.exec(article)![1], /synthetic/i);
  assert.match(before, /<h1>[^<]*<\/h1>/);
  assert.ok(before.toLowerCase().indexOf("synthetic") < before.indexOf("<h2"), "said before the first embed's heading");
  assert.equal(/<script\b/i.test(article), false, "no script of its own");
  assert.equal(/@import|<link[^>]+stylesheet/i.test(article), false, "and nothing fetched for its looks");
});
