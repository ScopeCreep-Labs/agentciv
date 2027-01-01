/**
 * Tests for the view's address in the URL: what a link says, what is made of
 * what it says, and the iframe snippet.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import {
  DEFAULT_VIEW,
  type Known,
  buildEmbedCode,
  buildViewUrl,
  parseViewParams,
} from "./params.ts";

const KNOWN: Known = {
  minTick: 0,
  maxTick: 70,
  agentTicks: (id) => ({ 4: { first: 0, last: 70 }, 12: { first: 51, last: 70 } })[id] ?? null,
  structureAt: (x, y, tick) => x === 3 && y === 4 && tick >= 10,
};

test("the whole view is read from the URL", () => {
  const { view, reports } = parseViewParams(
    "?replay=/data/pilot-001/manifest.json&tick=26&agent=4&panel=inspector&filter=conversation&autoplay=true&speed=2&embed=true&theme=system",
    KNOWN,
  );
  assert.deepEqual(view, {
    replay: "/data/pilot-001/manifest.json",
    tick: 26,
    agent: 4,
    structure: null,
    panel: "inspector",
    filter: "conversation",
    autoplay: true,
    speed: 2,
    embed: true,
    theme: "system",
  });
  assert.deepEqual(reports, []);
});

test("a structure is addressed by its tile, and a tile and an agent are not both selected", () => {
  const both = parseViewParams("?tick=26&agent=4&structure=3,4", KNOWN);
  assert.deepEqual(both.view.structure, { x: 3, y: 4 });
  assert.equal(both.view.agent, null);
  assert.match(both.reports[0], /agent=4.*structure/);
});

test("without the URL saying, the view is the default", () => {
  assert.deepEqual(parseViewParams("", KNOWN).view, { ...DEFAULT_VIEW, tick: 70 });
  assert.deepEqual(parseViewParams("?replay=/x/manifest.json", KNOWN).view, {
    ...DEFAULT_VIEW,
    replay: "/x/manifest.json",
    tick: 70,
  });
});

test("what is wrong in the URL is replaced and reported, never crashed on", () => {
  const { view, reports } = parseViewParams(
    "?tick=abc&agent=4.5&structure=3&panel=gallery&filter=gossip&autoplay=maybe&speed=99&embed=sure&theme=neon",
    KNOWN,
  );
  assert.deepEqual(view, { ...DEFAULT_VIEW, tick: 70, speed: 16 });
  assert.equal(reports.length, 9);
  assert.match(reports[0], /tick=abc/);
  assert.match(reports[1], /agent=4\.5/);
  assert.match(reports[3], /panel=gallery/);
  assert.match(reports[7], /embed=sure/);
  assert.match(reports[8], /speed=99/);
});

test("a tick beyond the run is brought to its nearest end and reported", () => {
  const beyond = parseViewParams("?tick=99", KNOWN);
  assert.equal(beyond.view.tick, 70);
  assert.match(beyond.reports[0], /tick=99.*70/);
  assert.equal(parseViewParams("?tick=-3", KNOWN).view.tick, 0);
  const fraction = parseViewParams("?tick=3.7", KNOWN);
  assert.equal(fraction.view.tick, 70);
  assert.match(fraction.reports[0], /tick=3\.7 is not a whole number/);
});

test("a speed that is not a decimal number is the default, and the first of a repeated name is kept", () => {
  const words = parseViewParams("?speed=abc&tick=1&tick=70", KNOWN);
  assert.equal(words.view.speed, 1);
  assert.equal(words.view.tick, 1);
  assert.deepEqual(words.reports, ["speed=abc is not a number; 1 is used."]);
  for (const odd of ["", "0x10", "1e1", " 2", "2 ", "two", "1,5"]) {
    assert.equal(parseViewParams(`?speed=${encodeURIComponent(odd)}`, KNOWN).view.speed, 1, JSON.stringify(odd));
  }
  assert.equal(parseViewParams("?speed=.5", KNOWN).view.speed, 0.5);
  assert.equal(parseViewParams("?speed=2.50", KNOWN).view.speed, 2.5);
  // A number outside the range is brought to its nearest end, a negative one too
  const negative = parseViewParams("?speed=-1", KNOWN);
  assert.equal(negative.view.speed, 0.25);
  assert.match(negative.reports[0], /speed=-1 is outside 0\.25 to 16; 0\.25 is used\./);
  assert.equal(parseViewParams("?speed=-0.5", KNOWN).view.speed, 0.25);
});

test("a replay address is taken without the spaces around it, and the default view cannot be changed from outside", () => {
  assert.equal(parseViewParams("?replay=%20%2Fx%2Fmanifest.json%20%20", KNOWN).view.replay, "/x/manifest.json");
  assert.ok(Object.isFrozen(DEFAULT_VIEW));
});

test("a speed is kept within 0.25 and 16", () => {
  assert.equal(parseViewParams("?speed=0.01", KNOWN).view.speed, 0.25);
  assert.equal(parseViewParams("?speed=0.5", KNOWN).view.speed, 0.5);
  assert.equal(parseViewParams("?speed=64", KNOWN).view.speed, 16);
});

test("an agent that did not exist at the tick selects nothing and says when it first appears", () => {
  const { view, reports } = parseViewParams("?tick=3&agent=12", KNOWN);
  assert.equal(view.agent, null);
  assert.equal(view.tick, 3);
  assert.match(reports[0], /agent=12 did not exist at tick 3.*first appears at tick 51/);
  const unknown = parseViewParams("?agent=99", KNOWN);
  assert.equal(unknown.view.agent, null);
  assert.match(unknown.reports[0], /agent=99.*not in this replay/);
  assert.equal(parseViewParams("?agent=12", KNOWN).view.agent, 12, "alive at the last tick");
  assert.equal(parseViewParams("?tick=51&agent=12", KNOWN).view.agent, 12, "selected at its first tick");
  const gone = parseViewParams("?tick=65&agent=4", { ...KNOWN, agentTicks: () => ({ first: 0, last: 60 }) });
  assert.equal(gone.view.agent, null);
  assert.match(gone.reports[0], /agent=4 was last recorded at tick 60; nothing is selected/);
});

test("a structure that was not standing at the tick selects nothing and says so", () => {
  const { view, reports } = parseViewParams("?tick=3&structure=3,4", KNOWN);
  assert.deepEqual(view.structure, null);
  assert.match(reports[0], /structure=3,4.*not standing at tick 3/);
  assert.deepEqual(parseViewParams("?tick=26&structure=3,4", KNOWN).view.structure, { x: 3, y: 4 });
});

test("without a package's knowledge only the shapes are checked", () => {
  const { view, reports } = parseViewParams("?tick=999&agent=12");
  assert.equal(view.tick, 999);
  assert.equal(view.agent, 12);
  assert.deepEqual(parseViewParams("?tick=999&structure=3,4").view.structure, { x: 3, y: 4 });
  assert.deepEqual(reports, []);
});

test("a link is built that restores the view", () => {
  assert.equal(
    buildViewUrl("https://labs.lantzy.net/replay/?replay=/data/pilot-001/manifest.json&tick=1", {
      ...DEFAULT_VIEW,
      replay: "/data/pilot-001/manifest.json",
      tick: 26,
      agent: 4,
      autoplay: false,
    }),
    "https://labs.lantzy.net/replay/?replay=%2Fdata%2Fpilot-001%2Fmanifest.json&tick=26&agent=4",
  );
  assert.equal(
    buildViewUrl("https://labs.lantzy.net/replay/", {
      ...DEFAULT_VIEW,
      replay: "/data/pilot-001/manifest.json",
      tick: 26,
      structure: { x: 3, y: 4 },
      panel: "rules",
      filter: "building",
      autoplay: true,
      speed: 4,
      theme: "system",
    }),
    "https://labs.lantzy.net/replay/?replay=%2Fdata%2Fpilot-001%2Fmanifest.json&tick=26&structure=3%2C4&panel=rules&filter=building&autoplay=true&speed=4&theme=system",
  );
  // A link never carries both an agent and a structure, whatever it is given
  assert.equal(
    buildViewUrl("https://labs.lantzy.net/replay/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 2, agent: 4, structure: { x: 1, y: 2 } }),
    "https://labs.lantzy.net/replay/?replay=%2Fm.json&tick=2&structure=1%2C2",
  );
  // A link never carries the embed flag: it opens the full viewer
  assert.equal(
    buildViewUrl("https://labs.lantzy.net/replay/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 2, embed: true }),
    "https://labs.lantzy.net/replay/?replay=%2Fm.json&tick=2",
  );
});

test("an embed's own address keeps saying it is one as the view changes; a link never does", () => {
  const view = { ...DEFAULT_VIEW, replay: "/m.json", tick: 2, agent: 4, embed: true };
  assert.equal(buildViewUrl("https://x/r/", view), "https://x/r/?replay=%2Fm.json&tick=2&agent=4");
  assert.equal(buildViewUrl("https://x/r/", view, { keepEmbed: true }), "https://x/r/?replay=%2Fm.json&tick=2&agent=4&embed=true");
  assert.equal(buildViewUrl("https://x/r/", { ...view, autoplay: true }, { keepEmbed: true }), "https://x/r/?replay=%2Fm.json&tick=2&agent=4&embed=true&autoplay=true");
  // A page that is not an embed does not gain the flag
  assert.equal(buildViewUrl("https://x/r/", { ...view, embed: false }, { keepEmbed: true }), "https://x/r/?replay=%2Fm.json&tick=2&agent=4");
});

test("a link is built back to what it was read from", () => {
  const view = { ...DEFAULT_VIEW, replay: "/data/pilot-001/manifest.json", tick: 26, agent: 4, panel: "inspector" as const, filter: "conversation" as const, autoplay: true, speed: 2 };
  const url = buildViewUrl("https://labs.lantzy.net/replay/", view);
  assert.deepEqual(parseViewParams(new URL(url).search, KNOWN).view, view);
});

test("the iframe snippet keeps its text as text, and names a view before any tick is chosen", () => {
  const code = buildEmbedCode(
    "https://x/r/?a=1&b=2",
    { ...DEFAULT_VIEW, replay: '/m.json?q="1"<2>', tick: null },
    { title: 'T & <b>"quoted"</b>', height: 400 },
  );
  const [open, src, title] = code.split("\n");
  assert.equal(open, "<iframe");
  assert.equal(src, '  src="https://x/r/?replay=%2Fm.json%3Fq%3D%221%22%3C2%3E&amp;embed=true&amp;autoplay=false"');
  assert.equal(title, '  title="T &amp; &lt;b&gt;&quot;quoted&quot;&lt;/b&gt;: the last tick"');
  const sized = buildEmbedCode("https://x/r/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 2 }, { title: "T", height: Number.NaN });
  assert.equal(sized.split("\n")[4], '  height="400"', "a height that is no size falls back to the default");
  for (const odd of [0, -10, 0.4, 1e21]) {
    assert.equal(buildEmbedCode("https://x/r/", DEFAULT_VIEW, { title: "T", height: odd }).split("\n")[4], '  height="400"', String(odd));
  }
  assert.throws(() => buildEmbedCode("javascript:alert(1)//", DEFAULT_VIEW, { title: "T", height: 400 }), /http or https/);
  const credited = buildViewUrl("https://user:pw@labs.lantzy.net/replay/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 2 });
  assert.equal(credited, "https://labs.lantzy.net/replay/?replay=%2Fm.json&tick=2", "a page's credentials are not carried into links");
  assert.equal(
    buildEmbedCode("https://x/r/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 2 }, { title: "T", height: 650.4 }).split("\n")[4],
    '  height="650"',
  );
  assert.throws(() => buildViewUrl("replay.html", DEFAULT_VIEW), /whole address/);
  assert.throws(() => buildEmbedCode("/replay/", DEFAULT_VIEW, { title: "T", height: 400 }), /whole address/);
});

test("the iframe snippet names the replay and the view, and loads lazily", () => {
  const code = buildEmbedCode(
    "https://labs.lantzy.net/replay/",
    { ...DEFAULT_VIEW, replay: "/data/pilot-001/manifest.json", tick: 26, agent: 4, panel: "inspector" },
    { title: "Pilot 001", height: 650 },
  );
  assert.equal(
    code,
    [
      "<iframe",
      '  src="https://labs.lantzy.net/replay/?replay=%2Fdata%2Fpilot-001%2Fmanifest.json&amp;tick=26&amp;agent=4&amp;panel=inspector&amp;embed=true&amp;autoplay=false"',
      '  title="Pilot 001: Agent 4 at tick 26"',
      '  width="100%"',
      '  height="650"',
      '  loading="lazy"',
      '  allow="clipboard-write"',
      "  allowfullscreen>",
      "</iframe>",
    ].join("\n"),
  );
  assert.equal(
    buildEmbedCode("https://x/r/", { ...DEFAULT_VIEW, replay: "/m.json", tick: 9, structure: { x: 1, y: 2 } }, { title: "T", height: 400 }).split("\n")[2],
    '  title="T: the structure at [1, 2], tick 9"',
  );
});

test("a speed written in thousands of digits is no number, and is read as fast as a short one", () => {
  const long = "1".repeat(60000);
  const started = performance.now();

  const { view, reports } = parseViewParams(`speed=${long}`);

  const taken = performance.now() - started;
  assert.equal(view.speed, 1);
  assert.ok(reports[0].endsWith("is not a number; 1 is used."));
  assert.ok(taken < 200, `read in ${Math.round(taken)} ms`);
});
