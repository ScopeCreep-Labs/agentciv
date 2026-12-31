/**
 * Tests for reading a replay package: the manifest first, both layouts, every
 * file named from the manifest and fetched once per source, and what cannot be
 * read named.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import type { Fetch, ReplaySource } from "./source";
import { openReplaySource, resolveFile, resolveReplayUrl } from "./source";
import { type ModelSet, ReplayLoadError, kindOfProblem } from "./manifest";

// A format-1 package in memory: three ticks, two agents, one of them arriving late
function package_v1(): Record<string, string | object> {
  const agent = (id: number, tick: number) => ({
    id,
    position: { x: id, y: tick },
    wellbeing: 0.5,
    curiosity: 0.5,
    needs: { levels: { water: 1, food: 1, material: 1 } },
    capabilities: { perception_range: 3, movement_speed: 1, memory_capacity: 100, base_perception_range: 3, base_movement_speed: 1, base_memory_capacity: 100 },
    goals: [],
    plan: [],
    inventory: [],
    specialisations: [],
    memories: [{ tick, summary: `Step of tick ${tick}`, importance: 0.6, access_count: 0 }],
    relationships: {},
    age: tick,
    alive_since_tick: tick,
  });
  const files: Record<string, string | object> = {
    "world/tick_000000.json": { tick: 0, grid_width: 4, grid_height: 4, tiles: [[{ terrain: "plain", resources: [], structures: [] }]], agents: { "0": agent(0, 0) }, collective_rules: [], discovered_recipes: [] },
    "world/tick_000001.json": { tick: 1, grid_width: 4, grid_height: 4, tiles: [], agents: { "0": agent(0, 1), "1": agent(1, 1) }, collective_rules: [{ rule_id: 0, text: "Share water", established: false, accepted_by: [] }], discovered_recipes: [] },
    "world/tick_000002.json": { tick: 2, grid_width: 4, grid_height: 4, tiles: [], agents: { "0": agent(0, 2), "1": agent(1, 2) }, collective_rules: [{ rule_id: 0, text: "Share water", established: true, accepted_by: [0, 1] }], discovered_recipes: [] },
    "agents/0/chunk_000000_000002.json": { "0": agent(0, 0), "1": agent(0, 1), "2": agent(0, 2) },
    "agents/1/chunk_000001_000002.json": { "1": agent(1, 1), "2": agent(1, 2) },
    "events/tick_000000.json": [{ type: "reasoning_step", tick: 0, timestamp: 1, agent_id: 0, data: { step: 0, response: "I <think>move</think>." } }],
    "events/tick_000002.json": [{ type: "message_sent", tick: 2, timestamp: 3, agent_id: 0, data: { receiver_id: 1, content: "Hello" } }],
    "conversations/agent-0.json": [{ sender_id: 0, receiver_id: 1, content: "Hello", tick: 2 }],
    "chronicle.json": [
      { type: "milestone", tick: 1, timestamp: 2, data: { name: "First words", commentary: "Two met." } },
      { type: "milestone", tick: 2, timestamp: 3, data: { name: "First rule", commentary: "Water is shared." } },
    ],
  };
  const manifest = {
    format: "agentciv-replay",
    format_version: 1,
    experiment: {
      id: { value: "pilot-001", source: "supplied by the operator" },
      title: { value: "Pilot <b>one</b>", source: "supplied by the operator" },
    },
    time: {
      started: { value: "2026-12-27T05:33:56Z", source: "recorded: the first bus event's timestamp" },
      completed: { value: "2026-12-27T05:48:57Z", source: "recorded: the last bus event's timestamp" },
    },
    ticks: { value: { min: 0, max: 2, snapshots: 3 }, source: "recorded: the snapshots" },
    runtime: {
      running_seconds: { value: 900, source: "derived: the run log's dated lines" },
      wall_seconds: { value: 901, source: "derived: the run log's first and last dated lines" },
      segments: [{ from_tick: 0, to_tick: 2, ran_ticks: 2, seconds: 900, ended: true }],
    },
    source: {
      repository_url: { value: "https://github.com/example/agentciv", source: "supplied by the operator" },
      upstream_url: { value: null, reason: "no upstream recorded; pass --upstream-url" },
      engine_version: { value: null, reason: "the run does not record the version of the engine that ran it" },
      commit: { value: null, reason: "the run does not record the commit it ran with; see commit_window" },
      commit_window: { value: { before: "fa555f8", after: "1b8332a", during: ["a", "b"] }, source: "derived: history" },
    },
    models: { provider: { value: "local", source: "recorded: config.yaml" }, backends: { default: { model_name: "gemma-a" } }, agents_assigned: {} },
    seed: { value: null, reason: "the engine has no seed" },
    config: { value: { grid_width: 4, rule_establishment_threshold: 0.6 }, source: "recorded: config.yaml" },
    config_keys_left_out: { value: [], source: "written by this export" },
    interventions: [{ tick: 1, what: "resumed from a saved state", source: "recorded: run.log", at: "2026-12-27 00:00:00" }],
    anomalies: [{ kind: "snapshots_written_together", ticks: [1], source: "derived: file times" }],
    limitations: [{ text: "thinking left on", source: "supplied by the operator" }],
    reviewed_findings: [],
    viewer: {
      grid: { value: { width: 4, height: 4 }, source: "recorded: the last snapshot" },
      rule_establishment_threshold: { value: 0.6, source: "recorded: config.yaml" },
      agents: { "0": { first_tick: 0, last_tick: 2 }, "1": { first_tick: 1, last_tick: 2 } },
    },
    files: {
      world: { value: { pattern: "world/tick_{tick:06d}.json", first_tick: 0, last_tick: 2, count: 3 }, source: "written by this export" },
      events: {
        value: { pattern: "events/tick_{tick:06d}.json", first_tick: 0, last_tick: 2, files: 2, count: 2, dropped: 0, from: "bus_events.jsonl" },
        source: "written by this export",
      },
      agents: { value: { pattern: "agents/{agent}/chunk_{start:06d}_{end:06d}.json", chunk_ticks: 50 }, source: "written by this export" },
      conversations: { value: { pattern: "conversations/agent-{agent}.json", agents: [0], dropped: 0 }, source: "written by this export" },
      chronicle: { value: { path: "chronicle.json", entries: 2 }, source: "written by this export" },
      index: { value: Object.keys(files).map((path) => ({ path, bytes: 10, sha256: "ab" })), source: "written by this export" },
      checksums: { value: { path: "checksums.json", algorithm: "sha256", format: "x" }, source: "written by this export" },
    },
    unavailable: [
      { field: "seed", reason: "the engine has no seed" },
      { field: "source.commit", reason: "the run does not record the commit it ran with; see commit_window" },
    ],
    generated: {
      by: "src/replay/package.py",
      format_version: 1,
      at: "2026-12-28T01:00:00Z",
      exporter_version: { value: "0.2.0", source: "recorded" },
      exporter_commit: { value: "55caae5", source: "recorded" },
    },
  };
  files["manifest.json"] = manifest;
  return files;
}

function package_legacy(): Record<string, string | object> {
  const agent = (id: number, tick: number) => ({ id, position: { x: id, y: tick }, memories: [{ tick, summary: "s" }], wellbeing: 0.5 });
  const world = (tick: number, agents: Record<string, object>) => ({
    tick,
    grid_width: 5,
    grid_height: 6,
    tiles: [],
    agents,
    collective_rules: [],
  });
  return {
    "metadata.json": {
      name: "Test Civilisation",
      min_tick: 0,
      max_tick: 2,
      total_ticks: 3,
      agent_count: 3,
      grid_width: 4,
      grid_height: 4,
      total_events: 3,
      total_messages: 2,
      total_chronicle_entries: 0,
      chunk_size: 2,
      snapshot_chunks: [
        { name: "chunk_000_001", start_tick: 0, end_tick: 1, snapshot_count: 2, file: "snapshots/chunk_000_001.json" },
        { name: "chunk_000_002", start_tick: 2, end_tick: 2, snapshot_count: 1, file: "snapshots/chunk_000_002.json" },
      ],
      event_chunks: [
        { name: "chunk_000_001", start_tick: 0, end_tick: 1, event_count: 2, file: "events/chunk_000_001.json" },
        { name: "chunk_000_002", start_tick: 2, end_tick: 2, event_count: 1, file: "events/chunk_000_002.json" },
      ],
    },
    "snapshots/chunk_000_001.json": {
      "0": world(0, { "0": agent(0, 0) }),
      "1": world(1, { "0": agent(0, 1), "1": agent(1, 1) }),
    },
    "snapshots/chunk_000_002.json": {
      "2": world(2, { "0": agent(0, 2), "1": agent(1, 2), "2": agent(2, 2) }),
    },
    "events/chunk_000_001.json": [
      { type: "action_taken", tick: 0, agent_id: 0, data: {} },
      { type: "action_taken", tick: 1, agent_id: 1, data: {} },
    ],
    "events/chunk_000_002.json": [{ type: "action_taken", tick: 2, agent_id: 0, data: {} }],
    "messages.json": [
      { sender_id: 0, receiver_id: 1, content: "Hi", tick: 1 },
      { sender_id: 1, receiver_id: -1, content: "Early", tick: 1 },
      { sender_id: 1, receiver_id: -1, content: "To everyone", tick: 2 },
    ],
  };
}

type Files = Record<string, string | object>;

function served(files: Files, base = "https://example.com/data/pilot-001/", slow: Record<string, number> = {}): {
  fetch: Fetch;
  asked: string[];
  /** The most requests in flight at once. */
  peak: () => number;
} {
  const asked: string[] = [];
  let inFlight = 0;
  let peak = 0;
  const fetch: Fetch = async (input) => {
    const url = new URL(String(input));
    asked.push(url.pathname.slice(new URL(base).pathname.length));
    const name = asked[asked.length - 1];
    inFlight += 1;
    peak = Math.max(peak, inFlight);
    if (slow[name]) await new Promise((resolve) => setTimeout(resolve, slow[name]));
    inFlight -= 1;
    const body = files[name];
    if (body === undefined) {
      return new Response("no such file", { status: 404, headers: { "content-type": "text/plain" } });
    }
    return new Response(typeof body === "string" ? body : JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  return { fetch, asked, peak: () => peak };
}

const PILOT = "https://example.com/data/pilot-001/manifest.json";
const open = (files: Files, url = PILOT, base?: string) =>
  openReplaySource(url, { fetch: served(files, new URL(url, base).href.endsWith(".json") ? new URL("./", new URL(url, base)).href : new URL(url, base).href).fetch });

async function problem(run: () => Promise<unknown>): Promise<ReplayLoadError> {
  const error = await run().catch((e: unknown) => e);
  assert.ok(error instanceof ReplayLoadError, `a ReplayLoadError, got ${String(error)}`);
  return error;
}

// --- The manifest first, and the files after it ---------------------------------------

test("a package is read from its manifest, and only what is asked for is fetched", async () => {
  const { fetch, asked } = served(package_v1());

  const pkg = await openReplaySource(PILOT, { fetch });

  assert.deepEqual(asked, ["manifest.json"]);
  assert.equal(pkg.formatVersion, 1);
  assert.equal(pkg.provenanceKnown, true);
  assert.equal(pkg.info.title, "Pilot <b>one</b>");
  assert.equal(pkg.info.id, "pilot-001");
  assert.deepEqual(pkg.ticks, { min: 0, max: 2, snapshots: 3 });
  assert.deepEqual(pkg.grid, { width: 4, height: 4 });
  assert.equal(pkg.ruleThreshold, 0.6);
  assert.equal(pkg.manifestUrl, PILOT);

  const world = await pkg.world(1);
  assert.deepEqual(asked.slice(1), ["world/tick_000001.json"]);
  assert.equal(world.tick, 1);
  assert.deepEqual(Object.keys(world.agents), ["0", "1"]);
  assert.equal(world.collective_rules?.[0] && (world.collective_rules[0] as { established: boolean }).established, false);
  assert.equal((await pkg.world(1)).tick, 1);
  assert.equal(asked.filter((p) => p === "world/tick_000001.json").length, 1, "fetched once");

  assert.deepEqual(await pkg.agent(1, 1), (package_v1()["agents/1/chunk_000001_000002.json"] as Record<string, object>)["1"]);
  assert.deepEqual(await pkg.agent(1, 0), null, "not yet alive");
  assert.deepEqual(pkg.agentTicks(1), { first: 1, last: 2 });
  assert.deepEqual(pkg.agentTicks(7), null);
  assert.deepEqual(asked.slice(2), ["agents/1/chunk_000001_000002.json"], "an agent's chunk ends at its last tick");
  assert.deepEqual((await pkg.events(0)).map((e) => e.type), ["reasoning_step"]);
  assert.deepEqual(await pkg.events(1), [], "a tick without an events file had no events");
  assert.equal(asked.includes("events/tick_000001.json"), false, "and nothing is fetched for it");
  assert.equal((await pkg.chronicle()).length, 2);
  assert.equal((await pkg.chronicle()).length, 2);
  assert.equal(asked.filter((p) => p === "chronicle.json").length, 1, "fetched once");
  assert.deepEqual((await pkg.conversations(0)).map((m) => m.content), ["Hello"]);
  assert.deepEqual(await pkg.conversations(1), [], "an agent the manifest does not list spoke with nobody");
  assert.equal(asked.includes("conversations/agent-1.json"), false);
});

test("the world file is the record of its tick, and nothing of a later tick stands in", async () => {
  const pkg = await open(package_v1());
  const late = await pkg.world(2);
  assert.equal((late.collective_rules?.[0] as { established: boolean }).established, true);
  assert.equal((await pkg.world(0)).collective_rules?.length ?? 0, 0);
  assert.deepEqual(await pkg.events(3), [], "and no events are looked for outside the replay");
});

test("a tick outside the replay is refused before anything is fetched", async () => {
  const { fetch, asked } = served(package_v1());
  const pkg = await openReplaySource(PILOT, { fetch });
  const error = await problem(() => pkg.world(3));
  assert.equal(kindOfProblem(error), "not-found");
  assert.match(error.message, /tick 3 is not in this replay/);
  pkg.prefetch(-1);
  pkg.prefetch(3);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(asked, ["manifest.json"]);
});

test("what the manifest says of the run is read as it was written, kinds and all", async () => {
  const pkg = await open(package_v1());
  const info = pkg.info;
  assert.equal(info.started?.value, "2026-12-27T05:33:56Z");
  assert.equal(info.started?.source, "recorded: the first bus event's timestamp");
  assert.equal(info.commit?.value, null);
  assert.equal(info.commitWindow?.value?.before, "fa555f8");
  assert.equal(info.commitWindow?.source, "derived: history");
  assert.equal(info.unavailable.length, 2);
  assert.equal(info.interventions[0].at, "2026-12-27 00:00:00");
  assert.equal(info.generated?.by, "src/replay/package.py");
  assert.equal(info.limitations[0].text, "thinking left on");
  assert.equal(info.anomalies[0].kind, "snapshots_written_together");
  assert.equal(pkg.manifest?.format_version, 1);
  assert.equal(info.repositoryUrl?.value, "https://github.com/example/agentciv");
  assert.equal((info.models as ModelSet).provider.value, "local", "the models as the manifest writes them");
  assert.equal((info.models as ModelSet).source, undefined, "the set is not itself a field");
  assert.equal(info.upstreamUrl?.value, null);
  assert.equal(info.engineVersion?.reason, "the run does not record the version of the engine that ran it");
});

test("a manifest that says less is read with less", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as Record<string, unknown>;
  delete manifest.experiment;
  delete manifest.interventions;
  delete manifest.unavailable;
  delete manifest.generated;
  const pkg = await open(files);
  assert.equal(pkg.info.title, "Untitled replay");
  assert.equal(pkg.info.id, null);
  assert.deepEqual(pkg.info.interventions, []);
  assert.deepEqual(pkg.info.unavailable, []);
  assert.equal(pkg.info.generated, null);
});

test("the index tells a tick without events from a file that is missing", async () => {
  const files = package_v1();
  const listed = (files["manifest.json"] as { files: { index: { value: { path: string }[] } } }).files.index.value.map((e) => e.path);
  assert.deepEqual(listed.filter((p) => p.startsWith("events/")), ["events/tick_000000.json", "events/tick_000002.json"]);

  // A file the index lists must be there
  delete files["events/tick_000002.json"];
  const missing = await open(files);
  const error = await problem(() => missing.events(2));
  assert.equal(kindOfProblem(error), "not-found");
  assert.match(error.message, /events\/tick_000002\.json/);

  // A file that is there but is not a list
  const odd = package_v1();
  odd["events/tick_000002.json"] = { type: "message_sent" };
  const error2 = await problem(() => open(odd).then((pkg) => pkg.events(2)));
  assert.equal(kindOfProblem(error2), "unreadable");
  assert.match(error2.message, /not a list of events/);

  // Without an index, the range of ticks with events is what the manifest says
  const unindexed = package_v1();
  const manifest = unindexed["manifest.json"] as Record<string, never>;
  delete manifest.files.index;
  const { fetch, asked } = served(unindexed);
  const pkg = await openReplaySource(PILOT, { fetch });
  assert.equal((await pkg.events(0)).length, 1);
  assert.deepEqual(await pkg.events(1), [], "not there, and nothing says whether it ever was");
  assert.equal((await pkg.events(2)).length, 1);
  assert.deepEqual(asked.slice(1), ["events/tick_000000.json", "events/tick_000001.json", "events/tick_000002.json"]);
});

// --- Both layouts ----------------------------------------------------------------------

test("the older layout is read from its directory, with its provenance unknown", async () => {
  const { fetch, asked } = served(package_legacy(), "https://example.com/replay_data/");
  const pkg = await openReplaySource("/replay_data/", { fetch, base: "https://example.com/fishbowl" });

  assert.equal(pkg.formatVersion, 0);
  assert.equal(pkg.provenanceKnown, false);
  assert.equal(pkg.info.title, "Test Civilisation");
  assert.equal(pkg.manifestUrl, "https://example.com/replay_data/metadata.json");
  assert.deepEqual(pkg.ticks, { min: 0, max: 2, snapshots: 3 });
  assert.deepEqual(pkg.grid, { width: 4, height: 4 }, "the metadata's own summary");
  assert.equal(pkg.ruleThreshold, null);
  assert.equal(pkg.info.unavailable.length, 0, "nothing is claimed of where it came from");
  assert.equal(pkg.manifest, null);
  assert.deepEqual(asked.slice(0, 2), ["manifest.json", "metadata.json"], "the versioned name is tried first");
  assert.deepEqual(asked.slice(2).sort(), ["snapshots/chunk_000_001.json", "snapshots/chunk_000_002.json"], "and each snapshot file is read once, together");

  assert.deepEqual(Object.keys((await pkg.world(1)).agents), ["0", "1"]);
  assert.deepEqual(await pkg.agent(1, 0), null);
  assert.deepEqual(await pkg.agent(1, 1), { id: 1, position: { x: 1, y: 1 }, memories: [{ tick: 1, summary: "s" }], wellbeing: 0.5 });
  assert.equal(await pkg.agent(1, 1), (await pkg.agent(1, 1)), "the same record, not a copy per call");
  assert.deepEqual(pkg.agentTicks(0), { first: 0, last: 2 });
  assert.deepEqual(pkg.agentTicks(1), { first: 1, last: 2 });
  assert.deepEqual(pkg.agentTicks(2), { first: 2, last: 2 }, "first appearing in the second chunk");
  assert.deepEqual((await pkg.events(0)).map((e) => e.agent_id), [0], "each tick's events from its own chunk, and of its own tick");
  assert.deepEqual((await pkg.events(1)).map((e) => e.agent_id), [1]);
  assert.deepEqual((await pkg.events(2)).map((e) => e.agent_id), [0]);
  assert.equal(asked.filter((p) => p === "events/chunk_000_001.json").length, 1, "one events file, read once for its ticks");
  assert.deepEqual(await pkg.chronicle(), [], "no chronicle file is no chronicle");
  assert.deepEqual((await pkg.conversations(0)).map((m) => m.content), ["Hi", "Early", "To everyone"], "what it said, and what was said to all while it lived");
  assert.deepEqual((await pkg.conversations(1)).map((m) => m.content), ["Hi", "Early", "To everyone"]);
  assert.deepEqual((await pkg.conversations(2)).map((m) => m.content), ["To everyone"], "not what was said to all before it was born");
  assert.deepEqual(await pkg.conversations(7), []);
});

test("an older package with a gap opens, and the gap is named when its tick is asked for", async () => {
  // A tick missing between its neighbours in a file that is there
  const gap = package_legacy();
  delete (gap["snapshots/chunk_000_001.json"] as Record<string, object>)["1"];
  const first = await open(gap, "https://example.com/replay_data/metadata.json");
  assert.deepEqual(first.ticks, { min: 0, max: 2, snapshots: 3 });
  assert.deepEqual(first.agentTicks(0), { first: 0, last: 2 }, "an agent present either side of the gap");
  assert.deepEqual(first.agentTicks(1), { first: 2, last: 2 }, "one recorded in the gap is claimed from what is there");
  assert.equal((await first.world(0)).tick, 0);
  assert.equal((await first.world(2)).tick, 2);
  const missing = await problem(() => first.world(1));
  assert.equal(kindOfProblem(missing), "not-found");
  assert.match(missing.message, /tick 1 is not in it \(snapshots\/chunk_000_001\.json\)/);

  // A whole file that is not there
  const lost = package_legacy();
  delete lost["snapshots/chunk_000_002.json"];
  const second = await open(lost, "https://example.com/replay_data/");
  assert.equal(second.formatVersion, 0);
  assert.deepEqual(second.agentTicks(0), { first: 0, last: 1 });
  assert.equal((await second.world(1)).tick, 1);
  const error = await problem(() => second.world(2));
  assert.equal(kindOfProblem(error), "not-found");
  assert.match(error.message, /snapshots\/chunk_000_002\.json/);
  await assert.rejects(() => second.agent(0, 2), /snapshots\/chunk_000_002\.json/, "no record stands in from another tick");
});

test("a file that holds another tick's record is refused, not shown for the tick asked for", async () => {
  const files = package_v1();
  files["world/tick_000000.json"] = files["world/tick_000001.json"];
  files["events/tick_000000.json"] = [{ type: "message_sent", tick: 0, agent_id: 0, data: {} }, null];
  const pkg = await open(files);
  const world = await problem(() => pkg.world(0));
  assert.equal(kindOfProblem(world), "unreadable");
  assert.match(world.message, /it holds tick 1, not tick 0 \(world\/tick_000000\.json\)/);
  const events = await problem(() => pkg.events(0));
  assert.equal(kindOfProblem(events), "unreadable");
  assert.match(events.message, /an event of tick \?, not tick 0 \(events\/tick_000000\.json\)/, "an entry that is no event is named");
  files["events/tick_000000.json"] = [{ type: "message_sent", tick: 2, agent_id: 0, data: {} }];
  const later = await open(files);
  assert.match((await problem(() => later.events(0))).message, /an event of tick 2, not tick 0 \(events\/tick_000000\.json\)/);
  assert.equal((await pkg.world(1)).tick, 1, "the tick it does hold is shown for itself");
});

test("an agent's record is read from the chunk of its tick, and is that tick's", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as { files: { agents: { value: { chunk_ticks: number } } } };
  manifest.files.agents.value.chunk_ticks = 2;
  const whole = files["agents/0/chunk_000000_000002.json"] as Record<string, object>;
  delete files["agents/0/chunk_000000_000002.json"];
  files["agents/0/chunk_000000_000001.json"] = { "0": whole["0"], "1": whole["1"] };
  files["agents/0/chunk_000002_000002.json"] = { "2": whole["2"] };
  (files["manifest.json"] as { files: { index: { value: { path: string }[] } } }).files.index.value = Object.keys(files)
    .filter((path) => path !== "manifest.json")
    .map((path) => ({ path, bytes: 10, sha256: "ab" }));
  const { fetch, asked } = served(files);
  const pkg = await openReplaySource(PILOT, { fetch });
  const first = await pkg.agent(0, 1);
  assert.equal((first?.position as { y: number }).y, 1, "the record of its own tick, not the first of its chunk");
  const second = await pkg.agent(0, 2);
  assert.equal((second?.position as { y: number }).y, 2);
  assert.deepEqual(asked.slice(1), ["agents/0/chunk_000000_000001.json", "agents/0/chunk_000002_000002.json"], "the boundary at two ticks");
});

test("nothing is invented where the manifest says nothing: no grid, no threshold, no chronicle, no conversations", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as Record<string, never>;
  delete manifest.viewer.grid;
  delete manifest.viewer.rule_establishment_threshold;
  delete manifest.files.chronicle;
  delete manifest.files.conversations;
  const { fetch, asked } = served(files);
  const pkg = await openReplaySource(PILOT, { fetch });
  assert.equal(pkg.grid, null);
  assert.equal(pkg.ruleThreshold, null);
  assert.deepEqual(await pkg.chronicle(), []);
  assert.deepEqual(await pkg.conversations(0), []);
  assert.equal(asked.some((p) => p === "chronicle.json" || p.startsWith("conversations/")), false, "and nothing is fetched for them");
});

test("a pattern the viewer cannot read is named at open, not when a view asks", async () => {
  for (const [pattern, words] of [
    ["world/tick_{tick:d}.json", /it names \{nothing\} and the viewer asks for \{tick\}/],
    ["world/tick_{step:06d}.json", /pattern of its world files is not one the viewer can read: it names \{step\} and the viewer asks for \{tick\}/],
    ["world/{tick:06d}_{agent}.json", /it names \{tick\}, \{agent\} and the viewer asks for \{tick\}/],
  ] as const) {
    const files = package_v1();
    const manifest = files["manifest.json"] as { files: { world: { value: { pattern: string } } } };
    manifest.files.world.value.pattern = pattern;
    assert.match((await problem(() => open(files))).message, words);
  }
});

test("the manifest is asked for afresh, and an address is named without what it carries", async () => {
  const inits: (RequestInit | undefined)[] = [];
  const fetch: Fetch = async (input, init) => {
    inits.push(init);
    const path = new URL(String(input)).pathname.split("/").pop() ?? "";
    const body = package_v1()[path];
    return body === undefined
      ? new Response("", { status: 404 })
      : new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
  };
  await openReplaySource("https://example.com/data/pilot-001/", { fetch });
  assert.deepEqual(inits, [{ cache: "no-cache" }], "the manifest without the cache, and nothing else fetched");

  const refused = (() => {
    try {
      resolveReplayUrl("ftp://user:s3cret@example.net/x/?token=abc123");
      return null;
    } catch (error) {
      return error;
    }
  })();
  assert.ok(refused instanceof ReplayLoadError);
  assert.ok(!refused.message.includes("s3cret") && !refused.message.includes("abc123"), "no credentials, no query");
  assert.match(refused.message, /ftp:\/\/example\.net\/x\/\)\.$/);
  assert.throws(() => resolveFile("https://example.com/data/p/manifest.json", "http://["), /not an address/);
});

test("the older layout is read by its metadata file's own address too", async () => {
  const { fetch, asked } = served(package_legacy(), "https://example.com/replay_data/");
  const pkg = await openReplaySource("https://example.com/replay_data/metadata.json", { fetch });
  assert.equal(pkg.formatVersion, 0);
  assert.deepEqual(pkg.grid, { width: 4, height: 4 });
  assert.equal(asked[0], "metadata.json");
  assert.equal(asked.includes("manifest.json"), false, "no look for the versioned name");
  pkg.prefetch(2);
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(asked.includes("events/chunk_000_002.json"), true, "the older layout's prefetch fetches the tick's events");
  assert.deepEqual((await pkg.events(2)).map((e) => e.agent_id), [0]);
  assert.equal(asked.filter((p) => p === "events/chunk_000_002.json").length, 1, "and once");
});

// --- What cannot be read ---------------------------------------------------------------

test("a package that is not there is named, not crashed on", async () => {
  const { fetch, asked } = served({});
  for (const address of [PILOT, "https://example.com/data/pilot-001/", "https://example.com/data/pilot-001"]) {
    const error = await problem(() => openReplaySource(address, { fetch }));
    assert.equal(kindOfProblem(error), "not-found", address);
    assert.match(error.message, /manifest\.json/, "the versioned name is the one named");
  }
  assert.deepEqual(asked, ["manifest.json", "manifest.json", "metadata.json", "manifest.json", "metadata.json"]);
});

test("a dev server's page served for a missing manifest is no package", async () => {
  const fetch: Fetch = async () => new Response("<!doctype html><title>App</title>", { status: 200, headers: { "content-type": "text/html" } });
  for (const url of [PILOT, "https://example.com/replay_data/", "https://example.com/replay_data/metadata.json"]) {
    const error = await problem(() => openReplaySource(url, { fetch }));
    assert.equal(kindOfProblem(error), "not-found", url);
  }
});

test("a format or a version this viewer does not know is refused in words", async () => {
  for (const [format, version] of [
    ["someone-elses-replay", 1],
    ["agentciv-replay", 2],
  ] as const) {
    const files = package_v1();
    files["manifest.json"] = { ...(files["manifest.json"] as Record<string, unknown>), format, format_version: version };
    const error = await problem(() => open(files));
    assert.equal(kindOfProblem(error), "incompatible");
    assert.ok(error.message.includes(String(version)) && error.message.includes(format), error.message);
    assert.ok(error.message.includes("version 1"), "and what this viewer reads");
  }
  const bare = package_v1();
  bare["manifest.json"] = { experiment: {} };
  const error = await problem(() => open(bare));
  assert.equal(kindOfProblem(error), "incompatible");
  assert.match(error.message, /does not say its format/);

  // A version without a format is not the older layout, wherever it is met, and a version not written as a number is refused as that
  const versioned = package_legacy();
  versioned["metadata.json"] = { format_version: 1, min_tick: 0, max_tick: 2, snapshot_chunks: [] };
  const noFormat = await problem(() => open(versioned, "https://example.com/replay_data/"));
  assert.equal(kindOfProblem(noFormat), "incompatible");
  assert.match(noFormat.message, /says it is no format, only version 1, and this viewer reads agentciv-replay version 1 \(metadata\.json\)/);
  versioned["manifest.json"] = versioned["metadata.json"];
  assert.match(
    (await problem(() => open(versioned, "https://example.com/replay_data/"))).message,
    /says it is no format, only version 1, and this viewer reads agentciv-replay version 1 \(manifest\.json\)/,
  );
  for (const version of ["1", null, [1]]) {
    const words = package_v1();
    (words["manifest.json"] as Record<string, unknown>).format_version = version;
    const said = await problem(() => open(words));
    assert.match(said.message, /its version is not written as a number/, String(version));
  }
});

test("an older package's files are read together at open, whichever answers first", async () => {
  const { fetch, peak } = served(package_legacy(), "https://example.com/replay_data/", {
    "snapshots/chunk_000_001.json": 15,
    "snapshots/chunk_000_002.json": 15,
  });
  const pkg = await openReplaySource("https://example.com/replay_data/metadata.json", { fetch });
  assert.deepEqual(pkg.agentTicks(0), { first: 0, last: 2 });
  assert.equal(peak(), 2, "both files asked for before either answered");
});

test("an older package's file that could not be read at open is scanned when a view first asks for it", async () => {
  const files = package_legacy();
  const asked: string[] = [];
  let refuse = true;
  const fetch: Fetch = async (input) => {
    const name = new URL(String(input)).pathname.slice("/replay_data/".length);
    asked.push(name);
    if (name === "snapshots/chunk_000_001.json" && refuse) {
      return new Response("later", { status: 503 });
    }
    const body = files[name];
    return body === undefined
      ? new Response("", { status: 404 })
      : new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
  };
  const pkg = await openReplaySource("https://example.com/replay_data/", { fetch });
  assert.equal(asked.filter((p) => p === "snapshots/chunk_000_001.json").length, 2, "tried once more at open");
  assert.deepEqual(pkg.agentTicks(0), { first: 2, last: 2 }, "only what was read at open is claimed");
  assert.deepEqual(pkg.agentTicks(1), { first: 2, last: 2 });
  refuse = false;
  assert.equal((await pkg.world(1)).tick, 1);
  assert.deepEqual(pkg.agentTicks(0), { first: 0, last: 2 }, "and the rest once its file is read");
  assert.deepEqual(pkg.agentTicks(1), { first: 1, last: 2 });
});

test("an older package's file that fails once at open is read by a second try, so no first tick is claimed without it", async () => {
  const files = package_legacy();
  let refusals = 1;
  const fetch: Fetch = async (input) => {
    const name = new URL(String(input)).pathname.slice("/replay_data/".length);
    if (name === "snapshots/chunk_000_001.json" && refusals > 0) {
      refusals -= 1;
      return new Response("later", { status: 503 });
    }
    const body = files[name];
    return body === undefined
      ? new Response("", { status: 404 })
      : new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
  };
  const pkg = await openReplaySource("https://example.com/replay_data/", { fetch });
  assert.deepEqual(pkg.agentTicks(1), { first: 1, last: 2 }, "read by the second try");
});

test("an older package whose snapshot files are not named is refused in words, naming the file read", async () => {
  const files = package_legacy();
  (files["metadata.json"] as Record<string, unknown>).snapshot_chunks = [];
  const error = await problem(() => open(files, "https://example.com/replay_data/"));
  assert.equal(kindOfProblem(error), "unreadable");
  assert.match(error.message, /its snapshot chunks are not as the viewer reads them \(metadata\.json\)/);
  const named = package_legacy();
  delete named["metadata.json"];
  (named as Files)["manifest.json"] = { ...(package_legacy()["metadata.json"] as object), snapshot_chunks: [] };
  assert.match((await problem(() => open(named, "https://example.com/replay_data/"))).message, /\(manifest\.json\)\.$/);
  (files["metadata.json"] as Record<string, unknown>).snapshot_chunks = "oops";
  const notLayout = await problem(() => open(files, "https://example.com/replay_data/"));
  assert.equal(kindOfProblem(notLayout), "incompatible", "a metadata file that names no chunks is not the older layout");
});

test("an older package's events file with an event that is no event, and a message that is no message, are refused", async () => {
  const events = package_legacy();
  (events["events/chunk_000_001.json"] as unknown[]).push({ type: "action_taken", agent_id: 0 });
  assert.match(
    (await problem(() => open(events, "https://example.com/replay_data/").then((pkg) => pkg.events(1)))).message,
    /an event in it is not as the viewer reads it \(events\/chunk_000_001\.json\)/,
  );
  const messages = package_legacy();
  (messages["messages.json"] as unknown[]).push("Hi");
  assert.match(
    (await problem(() => open(messages, "https://example.com/replay_data/").then((pkg) => pkg.conversations(0)))).message,
    /a message in it is not as the viewer reads it \(messages\.json\)/,
  );
});

test("where nothing says the older layout's size, none is given", async () => {
  const files = package_legacy();
  const metadata = files["metadata.json"] as Record<string, unknown>;
  delete metadata.grid_width;
  delete metadata.grid_height;
  for (const name of ["snapshots/chunk_000_001.json", "snapshots/chunk_000_002.json"]) {
    for (const snapshot of Object.values(files[name] as Record<string, Record<string, unknown>>)) {
      delete snapshot.grid_height;
    }
  }
  const pkg = await open(files, "https://example.com/replay_data/");
  assert.equal(pkg.grid, null);
});

test("where the older layout's metadata says no size, the last snapshot's is read", async () => {
  const files = package_legacy();
  const metadata = files["metadata.json"] as Record<string, unknown>;
  delete metadata.grid_width;
  delete metadata.grid_height;
  const pkg = await open(files, "https://example.com/replay_data/");
  assert.deepEqual(pkg.grid, { width: 5, height: 6 });
});

test("a manifest without what a viewer needs is named unreadable", async () => {
  const files = package_v1();
  files["manifest.json"] = { format: "agentciv-replay", format_version: 1, experiment: {} };
  const error = await problem(() => open(files));
  assert.equal(kindOfProblem(error), "unreadable");
  assert.match(error.message, /tick range/);

  const noWorld = package_v1();
  (noWorld["manifest.json"] as Record<string, never>).files.world = { value: null, reason: "none" };
  assert.match((await problem(() => open(noWorld))).message, /world files is not recorded: none/);

  const shaped = (ticks: unknown, world: unknown) => {
    const files = package_v1();
    const manifest = files["manifest.json"] as { ticks: { value: unknown }; files: { world: { value: unknown } } };
    manifest.ticks.value = ticks;
    manifest.files.world.value = world;
    return files;
  };
  for (const ticks of [{ min: "0", max: 2, snapshots: 3 }, { min: 0, max: 2 }, { min: 3, max: 2, snapshots: 0 }]) {
    assert.match((await problem(() => open(shaped(ticks, undefined)))).message, /tick range is not as the viewer reads it/);
  }
  assert.match(
    (await problem(() => open(shaped({ min: 0, max: 2, snapshots: 3 }, { first_tick: 0, last_tick: 2 })))).message,
    /world files are not as the viewer reads them/,
  );
});

test("a server that fails on the manifest is not read as the older layout", async () => {
  const files = package_legacy();
  files["manifest.json"] = "{}";
  const asked: string[] = [];
  const fetch: Fetch = async (input) => {
    const path = new URL(String(input)).pathname.split("/").pop() ?? "";
    asked.push(path);
    return path === "manifest.json"
      ? new Response("upstream unavailable", { status: 503 })
      : new Response(JSON.stringify(files[path]), { headers: { "content-type": "application/json" } });
  };
  const error = await problem(() => openReplaySource("https://example.com/replay_data/", { fetch }));
  assert.equal(kindOfProblem(error), "network");
  assert.match(error.message, /answered 503 \(manifest\.json\)/);
  assert.deepEqual(asked, ["manifest.json"], "and nothing else is asked for");
  assert.ok(!error.message.includes("upstream unavailable"), "the body is not repeated");
});

test("a file that is missing, or is not what it should hold, is named with its path", async () => {
  const files = package_v1();
  delete files["world/tick_000002.json"];
  files["events/tick_000000.json"] = "{not json";
  const pkg = await open(files);

  const missing = await problem(() => pkg.world(2));
  assert.equal(kindOfProblem(missing), "not-found");
  assert.match(missing.message, /world\/tick_000002\.json/);
  const odd = await problem(() => pkg.events(0));
  assert.equal(kindOfProblem(odd), "unreadable");
  assert.match(odd.message, /events\/tick_000000\.json/);
  // A failed load is not kept: a later ask tries again
  files["world/tick_000002.json"] = { tick: 2, agents: {} };
  files["events/tick_000000.json"] = [];
  assert.equal((await pkg.world(2)).tick, 2);
  assert.deepEqual(await pkg.events(0), []);
});

test("a world file unlike what the viewer reads is named unreadable", async () => {
  const files = package_v1();
  files["world/tick_000000.json"] = { tick: 0, agents: [] };
  const error = await problem(() => open(files).then((pkg) => pkg.world(0)));
  assert.equal(kindOfProblem(error), "unreadable");
  assert.match(error.message, /world\/tick_000000\.json/);
});

test("a network that fails is named, and the body of a response is never repeated", async () => {
  const failing: Fetch = async () => {
    throw new TypeError("network down");
  };
  const error = await problem(() => openReplaySource(PILOT, { fetch: failing }));
  assert.equal(kindOfProblem(error), "network");
  assert.match(error.message, /could not be fetched/);

  const secret: Fetch = async () => new Response("sk-abcdefghijklmnopqrstuvwx", { status: 500 });
  const error2 = await problem(() => openReplaySource(PILOT, { fetch: secret }));
  assert.equal(kindOfProblem(error2), "network");
  assert.ok(!error2.message.includes("sk-"), error2.message);
  const page: Fetch = async () => new Response("<p>sk-abcdefghijklmnopqrstuvwx</p>", { headers: { "content-type": "application/json" } });
  const error3 = await problem(() => openReplaySource(PILOT, { fetch: page }));
  assert.equal(kindOfProblem(error3), "unreadable");
  assert.ok(!error3.message.includes("sk-"), error3.message);
});

// --- Where the files are ---------------------------------------------------------------

test("files are resolved against the manifest's own address, under any directory or origin", () => {
  assert.equal(resolveFile("https://labs.example.net/replay/data/pilot-001/manifest.json", "world/tick_000026.json").href, "https://labs.example.net/replay/data/pilot-001/world/tick_000026.json");
  assert.equal(resolveFile("https://labs.example.net/replay/manifest.json", "events/tick_000001.json").href, "https://labs.example.net/replay/events/tick_000001.json");
  assert.equal(resolveFile("http://localhost:3000/replay_data/metadata.json", "snapshots/chunk_000_049.json").href, "http://localhost:3000/replay_data/snapshots/chunk_000_049.json");
  assert.equal(resolveFile("https://cdn.example.org/runs/x/manifest.json", "agents/12/chunk_000051_000070.json").href, "https://cdn.example.org/runs/x/agents/12/chunk_000051_000070.json");
  // A file of the index that is not under the package is refused
  assert.throws(() => resolveFile("https://example.com/data/p/manifest.json", "../other/manifest.json"), /outside the package/);
  assert.throws(() => resolveFile("https://example.com/data/p/manifest.json", "https://other.example.net/x.json"), /outside the package/);
});

test("a replay's address is a file's own, or a package's directory, taken from the page when relative", () => {
  assert.equal(resolveReplayUrl("https://labs.example.net/data/pilot-001/manifest.json").href, "https://labs.example.net/data/pilot-001/manifest.json");
  assert.equal(resolveReplayUrl("/data/pilot-001/", "https://labs.example.net/replay/index.html").href, "https://labs.example.net/data/pilot-001/");
  assert.equal(resolveReplayUrl("../data/pilot-001", "https://labs.example.net/replay/").href, "https://labs.example.net/data/pilot-001/");
  assert.equal(resolveReplayUrl("data/pilot-001/manifest.json", "https://labs.example.net/replay/").href, "https://labs.example.net/replay/data/pilot-001/manifest.json");
  assert.throws(() => resolveReplayUrl("/data/pilot-001/"), /no page is given to take it from/);
  assert.throws(() => resolveReplayUrl("data/pilot-001/", "not an address"), /it is not an address/);
  for (const refused of ["javascript:alert(1)", "file:///etc/passwd", "data:application/json,{}", "ftp://example.net/x/"]) {
    assert.throws(() => resolveReplayUrl(refused), /only http and https addresses are read/, refused);
  }
});

test("a package is opened from a directory address, either layout", async () => {
  const { fetch, asked } = served(package_v1());
  const pkg = await openReplaySource("https://example.com/data/pilot-001", { fetch });
  assert.equal(pkg.formatVersion, 1);
  assert.equal(pkg.manifestUrl, PILOT);
  assert.deepEqual(asked, ["manifest.json"]);
  assert.equal(resolveFile(pkg.manifestUrl, "world/tick_000001.json").href, "https://example.com/data/pilot-001/world/tick_000001.json");
});

// --- One source, one cache -------------------------------------------------------------

test("each source fetches for itself: two over one package share nothing", async () => {
  const { fetch, asked } = served(package_v1());
  const a: ReplaySource = await openReplaySource(PILOT, { fetch });
  const b: ReplaySource = await openReplaySource(PILOT, { fetch });
  assert.deepEqual(asked, ["manifest.json", "manifest.json"]);
  await a.world(1);
  await b.world(1);
  await a.world(1);
  assert.equal(asked.filter((p) => p === "world/tick_000001.json").length, 2);
});

test("two asks for one file while it is still loading share the request", async () => {
  const { fetch, asked } = served(package_v1());
  const pkg = await openReplaySource(PILOT, { fetch });
  const [a, b] = await Promise.all([pkg.world(1), pkg.world(1)]);
  assert.equal(a.tick, b.tick);
  assert.equal(asked.filter((p) => p === "world/tick_000001.json").length, 1);
});

test("a prefetch fetches the tick's world and events once, and its failure is only a later ask's", async () => {
  const files = package_v1();
  delete files["world/tick_000001.json"];
  const { fetch, asked } = served(files);
  const pkg = await openReplaySource(PILOT, { fetch });
  pkg.prefetch(2);
  pkg.prefetch(1);
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(asked.slice(1).sort(), ["events/tick_000002.json", "world/tick_000001.json", "world/tick_000002.json"]);
  assert.deepEqual((await pkg.world(2)).agents && Object.keys((await pkg.world(2)).agents), ["0", "1"]);
  assert.deepEqual((await pkg.events(2)).length, 1);
  assert.equal(asked.filter((p) => p === "world/tick_000002.json").length, 1, "already there, not fetched again");
  // The tick whose file was missing: asked again, and served once it is there
  files["world/tick_000001.json"] = { tick: 1, agents: {} };
  assert.equal((await pkg.world(1)).tick, 1);
  assert.equal(asked.filter((p) => p === "world/tick_000001.json").length, 2);
});
