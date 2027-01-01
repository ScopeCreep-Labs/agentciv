/**
 * Packages in memory for the tests: a format-1 one of three ticks and two
 * agents (one arriving late), the older layout of three ticks in two files,
 * and a fetch that serves them and remembers what was asked.
 */

import { type Fetch, openReplaySource } from "./source";
import { ReplayLoadError } from "./manifest";

// A format-1 package in memory: three ticks, two agents, one of them arriving late
export function package_v1(): Record<string, string | object> {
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
  const structure = (type: string, builder: number, tick: number) => ({
    structure_type: type,
    builder_id: builder,
    built_tick: tick,
    health: 1,
    message: null,
    stored_resources: {},
    capacity: 3,
    custom_name: null,
    custom_description: null,
    composed_from: null,
  });
  const rule = (established: boolean, accepted: number[], tick: number) => ({
    rule_id: 0,
    text: "Share water",
    proposed_by: 0,
    proposed_tick: tick,
    accepted_by: accepted,
    ignored_by: [],
    established,
    adoption_rate: accepted.length / 2,
  });
  // A 4 by 4 world, one array per column, with what stands on the tiles asked
  const grid = (standing: Record<string, object[]> = {}) =>
    Array.from({ length: 4 }, (_, x) =>
      Array.from({ length: 4 }, (_, y) => ({ position: { x, y }, terrain: "plain", resources: {}, structures: standing[`${x},${y}`] ?? [] })),
    );
  const files: Record<string, string | object> = {
    "world/tick_000000.json": { tick: 0, grid_width: 4, grid_height: 4, tiles: grid(), agents: { "0": agent(0, 0) }, collective_rules: [], discovered_recipes: [] },
    "world/tick_000001.json": {
      tick: 1,
      grid_width: 4,
      grid_height: 4,
      tiles: grid({ "1,1": [structure("shelter", 0, 1)] }),
      agents: { "0": agent(0, 1), "1": agent(1, 1) },
      collective_rules: [rule(false, [], 1)],
      discovered_recipes: [],
    },
    "world/tick_000002.json": {
      tick: 2,
      grid_width: 4,
      grid_height: 4,
      tiles: grid({
        "1,1": [structure("shelter", 0, 1)],
        "2,1": [structure("marker", 1, 2)],
      }),
      agents: { "0": agent(0, 2), "1": agent(1, 2) },
      collective_rules: [rule(true, [0, 1], 1)],
      discovered_recipes: [],
    },
    "agents/0/chunk_000000_000002.json": { "0": agent(0, 0), "1": agent(0, 1), "2": agent(0, 2) },
    "agents/1/chunk_000001_000002.json": { "1": agent(1, 1), "2": agent(1, 2) },
    "events/tick_000000.json": [
      { type: "reasoning_step", tick: 0, timestamp: 1, agent_id: 0, data: { step: 0, response: "I <think>move</think>." } },
      { type: "watcher_milestone", tick: 0, timestamp: 2, agent_id: -1, data: { name: "First contact", commentary: "Two met." } },
    ],
    "events/tick_000002.json": [{ type: "message_sent", tick: 2, timestamp: 3, agent_id: 0, data: { receiver_id: 1, content: "Hello" } }],
    "conversations/agent-0.json": [
      { sender_id: 0, receiver_id: 1, content: "Hello", tick: 2 },
      { sender_id: 0, receiver_id: 7, content: "To seven", tick: 2 },
      { sender_id: 0, receiver_id: 1, content: "Said at no tick" },
    ],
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

export function package_legacy(): Record<string, string | object> {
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

export type Files = Record<string, string | object>;

/** A file as a package serves it: text as it is, anything else as JSON. */
export const bodyOf = (body: string | object): string => (typeof body === "string" ? body : JSON.stringify(body));

// The browser's digest as this module loads, kept: a test may take the global away to see what the viewer does without it
const digest: SubtleCrypto["digest"] = (globalThis.crypto as { subtle: SubtleCrypto }).subtle.digest.bind((globalThis.crypto as { subtle: SubtleCrypto }).subtle);
const digestOf = (bytes: Uint8Array): Promise<ArrayBuffer> => digest("SHA-256", bytes);

/**
 * Serve a package in memory. Its manifest, each time it is asked for, carries
 * an index of the files as they are at that moment (path, bytes and SHA-256,
 * as the export writes them), so that a package the viewer checks against its
 * index holds together; a file changed after that is unlike its index, as it
 * would be on a server.
 */
export function served(files: Files, base = "https://example.com/data/pilot-001/", slow: Record<string, number> = {}): {
  fetch: Fetch;
  asked: string[];
  /** The most requests in flight at once. */
  peak: () => number;
} {
  const asked: string[] = [];
  let inFlight = 0;
  let peak = 0;
  const indexed = async (): Promise<{ path: string; bytes: number; sha256: string; written_at?: string; written_from?: string }[]> => {
    const manifest = files["manifest.json"] as { files?: { index?: { value?: { path: string; written_at?: string; written_from?: string }[] } } } | undefined;
    const before = new Map((manifest?.files?.index?.value ?? []).map((entry) => [entry.path, entry]));
    const names = Object.keys(files).filter((path) => path !== "manifest.json" && path !== "checksums.json");
    return Promise.all(
      names.map(async (path) => {
        const data = new TextEncoder().encode(bodyOf(files[path]));
        const digest = await digestOf(data);
        const sha256 = [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
        const { written_at, written_from } = before.get(path) ?? {};
        return { path, bytes: data.byteLength, sha256, ...(written_at ? { written_at } : {}), ...(written_from ? { written_from } : {}) };
      }),
    );
  };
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
    const manifest = body as { files?: { index?: unknown } } | string;
    const text =
      name === "manifest.json" && typeof manifest === "object" && manifest.files?.index
        ? JSON.stringify({ ...manifest, files: { ...manifest.files, index: { value: await indexed(), source: "written by this export" } } })
        : bodyOf(body);
    return new Response(text, {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  return { fetch, asked, peak: () => peak };
}

export const PILOT = "https://example.com/data/pilot-001/manifest.json";
export const open = (files: Files, url = PILOT, base?: string) =>
  openReplaySource(url, { fetch: served(files, new URL(url, base).href.endsWith(".json") ? new URL("./", new URL(url, base)).href : new URL(url, base).href).fetch });

export async function problem(run: () => Promise<unknown>): Promise<ReplayLoadError> {
  const error = await run().catch((e: unknown) => e);
  if (!(error instanceof ReplayLoadError)) throw new Error(`a ReplayLoadError was expected, got ${String(error)}`);
  return error;
}
