/**
 * Reading a replay package (docs/replay-format.md): the manifest first, then
 * only the files a view asks for, each fetched once and named from the
 * manifest, never guessed. The older layout (a `metadata.json`) is read
 * through the same interface; it says nothing of when an agent was alive, so
 * its snapshot files are read at open, together, to learn it. Every source has
 * its own cache, so several on one page share nothing (INV-7).
 *
 * Nothing here touches a document: it runs under Node, so it is tested there.
 */

import {
  type CheckedManifest,
  type IndexEntry,
  isRecord,
  kindOfProblem,
  type LegacyChunk,
  type LegacyMetadata,
  type RawAgent,
  type RawChronicleEntry,
  type RawEvent,
  type RawMessage,
  type RawWorld,
  type ReplayInfo,
  ReplayLoadError,
  type ReplayManifest,
  type TickRange,
  fill,
  infoOf,
  legacyInfo,
  readManifest,
} from "./manifest";

export type Fetch = (input: string | URL, init?: RequestInit) => Promise<Response>;

export interface ReplaySource {
  /** 1 for a versioned package, 0 for the older layout. */
  readonly formatVersion: number;
  /** False for the older layout: nothing can be said of where the run came from. */
  readonly provenanceKnown: boolean;
  readonly manifestUrl: string;
  readonly info: ReplayInfo;
  /** The manifest as it was read, for whatever the about panel shows beyond `info`; null for the older layout. */
  readonly manifest: ReplayManifest | null;
  readonly ticks: TickRange;
  /** The world's size as the last snapshot says it, or null where that is not recorded. */
  readonly grid: { width: number; height: number } | null;
  /** The share of agents who must accept a rule to establish it, where the run says. */
  readonly ruleThreshold: number | null;
  /** An agent's first and last tick, or null where no such agent is in the replay. */
  agentTicks(id: number): { first: number; last: number } | null;
  /** The tick's world file, which is the record of its tick. */
  world(tick: number): Promise<RawWorld>;
  /** An agent's whole record as it stood at the tick, or null where it was not alive. */
  agent(id: number, tick: number): Promise<RawAgent | null>;
  /** The events of the tick, in order; a tick with no events file had none. */
  events(tick: number): Promise<RawEvent[]>;
  chronicle(): Promise<RawChronicleEntry[]>;
  /** The messages to, from, or heard by the agent, in order. */
  conversations(id: number): Promise<RawMessage[]>;
  /** Fetches what a view of the tick will need, while the view shows another; a failure here is only a later ask's. */
  prefetch(tick: number): void;
  /**
   * Settled once `agentTicks` is whole: at once for a versioned package; for
   * the older layout, whose snapshot files are read to learn it, when they
   * have been read or have failed.
   */
  readonly ready: Promise<void>;
  /**
   * How a file is checked against the package's index as it loads: by its
   * SHA-256 and its byte count where the browser offers a digest (`digest`);
   * by its byte count alone where it does not (`bytes`); not at all for a
   * package with no index (`unchecked`).
   */
  readonly integrity: "digest" | "bytes" | "unchecked";
}

const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/** An address as it can be named: its scheme, host and path, never what it carries by way of credentials or query. */
function named(url: URL): string {
  return `${url.protocol}//${url.host}${url.pathname}`;
}

/** A file's address: against the manifest's own, and never outside the package. */
export function resolveFile(manifestUrl: string | URL, path: string): URL {
  let url: URL;
  try {
    url = new URL(path, manifestUrl);
  } catch {
    throw new ReplayLoadError("unreadable", "the manifest", "it names a file by something that is not an address");
  }
  const base = new URL(".", manifestUrl);
  if (!url.href.startsWith(base.href)) {
    throw new ReplayLoadError("unreadable", path, "the manifest names a file outside the package");
  }
  return url;
}

/**
 * Where a `replay` address leads: a manifest's or a metadata file's own address,
 * or a package's directory. Relative addresses are taken from the page's.
 */
export function resolveReplayUrl(replay: string, base?: string): URL {
  let url: URL;
  try {
    url = new URL(replay, base);
  } catch {
    throw new ReplayLoadError(
      "unreadable",
      "the replay address",
      base === undefined ? "it is not a whole address, and no page is given to take it from" : "it is not an address",
    );
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new ReplayLoadError("unreadable", named(url), "only http and https addresses are read");
  }
  // An address that names no manifest or metadata file is a package's directory, with or without its last slash
  const namesAManifest = /\/(manifest|metadata)\.json$/.test(url.pathname);
  if (!namesAManifest && !url.pathname.endsWith("/")) url.pathname = `${url.pathname}/`;
  return url;
}

function notAList(path: string, what: string): ReplayLoadError {
  return new ReplayLoadError("unreadable", path, `it is not a list of ${what}`);
}

/** The browser's digests, where it offers them (a secure context); read once. */
const subtle: SubtleCrypto | null = typeof globalThis.crypto?.subtle === "object" ? globalThis.crypto.subtle : null;

async function sha256(bytes: ArrayBuffer): Promise<string> {
  const digest = await subtle!.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** What the index says of a file, by its path; null where the package has no index. */
export type IndexLookup = (path: string) => IndexEntry | null | undefined;

/** Fetch a package's files and keep each once. One loader belongs to one source. */
function loader(fetch: Fetch, packageUrl: URL, indexed?: IndexLookup) {
  const cache = new Map<string, Promise<unknown>>();
  const json = (path: string, init?: RequestInit): Promise<unknown> => {
    const inFlight = cache.get(path);
    if (inFlight) return inFlight;
    const request = (async () => {
      const url = resolveFile(packageUrl, path);
      let response: Response;
      try {
        // The browser's own rules for credentials stand: a request to another origin carries
        // none, so a package there is public; on the page's own origin it sends what it sends
        // for the page, so a host may keep a package behind a password
        response = await fetch(url, init);
      } catch {
        throw new ReplayLoadError("network", path, "it could not be fetched");
      }
      if (response.status === 404) {
        throw new ReplayLoadError("not-found", path, "there is no such file");
      }
      if (!response.ok) {
        throw new ReplayLoadError("network", path, `the server answered ${response.status}`);
      }
      const type = response.headers.get("content-type") ?? "";
      if (type && !type.includes("json")) {
        // A development server answers a missing file with its page
        throw new ReplayLoadError("not-found", path, "the server did not answer with JSON");
      }
      let bytes: ArrayBuffer;
      try {
        bytes = await response.arrayBuffer();
      } catch {
        throw new ReplayLoadError("network", path, "its body could not be read");
      }
      // Checked against the index, where it lists this file: a package that
      // has been changed since it was indexed says so rather than showing
      // a file under another's name
      const entry = indexed?.(path);
      if (entry) {
        if (Number.isFinite(entry.bytes) && entry.bytes !== bytes.byteLength) {
          throw new ReplayLoadError("unreadable", path, `it is unlike its index: ${bytes.byteLength} bytes where the index says ${entry.bytes}`);
        }
        if (typeof entry.sha256 === "string" && subtle) {
          const digest = await sha256(bytes);
          if (digest !== entry.sha256.toLowerCase()) {
            throw new ReplayLoadError("unreadable", path, "it is unlike its index: its SHA-256 is not the one the index holds");
          }
        }
      }
      try {
        return JSON.parse(new TextDecoder().decode(bytes));
      } catch {
        throw new ReplayLoadError("unreadable", path, "it is not JSON");
      }
    })();
    // A failed load is not kept, so that a later ask can try again
    request.catch(() => cache.delete(path));
    cache.set(path, request);
    return request;
  };
  return { json };
}

/** Read a file that must hold a list once it is asked for. */
async function list(load: { json(path: string): Promise<unknown> }, path: string, what: string): Promise<Record<string, unknown>[]> {
  const raw = await load.json(path);
  if (!Array.isArray(raw)) throw notAList(path, what);
  return raw as Record<string, unknown>[];
}

function format1(checked: CheckedManifest, manifest: ReplayManifest, manifestUrl: URL, fetch: Fetch): ReplaySource {
  const { ticks, world: worldFiles, index } = checked;
  const load = loader(
    fetch,
    manifestUrl,
    index ? (path) => index.find((entry: IndexEntry) => entry.path === path) : () => null,
  );
  const listed = index ? new Set(index.map((entry: IndexEntry) => entry.path)) : null;
  const within = (tick: number): boolean => tick >= ticks.min && tick <= ticks.max;

  const world = async (tick: number): Promise<RawWorld> => {
    if (!within(tick)) {
      throw new ReplayLoadError("not-found", String(tick), `tick ${tick} is not in this replay`);
    }
    const path = fill(worldFiles.pattern, { tick });
    const raw = await load.json(path);
    if (!isRecord(raw) || !isRecord(raw.agents) || typeof raw.tick !== "number") {
      throw new ReplayLoadError("unreadable", path, "the world of the tick is not as the viewer reads it");
    }
    if (raw.tick !== tick) {
      // Nothing of another tick stands in for this one
      throw new ReplayLoadError("unreadable", path, `it holds tick ${raw.tick}, not tick ${tick}`);
    }
    return raw as unknown as RawWorld;
  };

  const agent = async (id: number, tick: number): Promise<RawAgent | null> => {
    const range = checked.agentTicks.get(String(id));
    if (!range || tick < range.first || tick > range.last) return null;
    if (!checked.agents) {
      throw new ReplayLoadError("unreadable", "manifest.json", "its index of agent files is missing");
    }
    const chunk = checked.agents.chunk_ticks || 50;
    const start = range.first + Math.floor((tick - range.first) / chunk) * chunk;
    const end = Math.min(start + chunk - 1, range.last);
    const path = fill(checked.agents.pattern, { agent: id, start, end });
    const raw = await load.json(path);
    if (!isRecord(raw)) {
      throw new ReplayLoadError("unreadable", path, "the agent's record is not as the viewer reads it");
    }
    const record = raw[String(tick)];
    return isRecord(record) ? record : null;
  };

  const events = async (tick: number): Promise<RawEvent[]> => {
    if (!checked.events || !within(tick)) return [];
    const path = fill(checked.events.pattern, { tick });
    const { first_tick: first, last_tick: last } = checked.events;
    // The index says which ticks have a file: a tick without one had no events, and a file the index lists must be there
    const hasFile = listed ? listed.has(path) : first !== null && last !== null && tick >= first && tick <= last;
    if (!hasFile) return [];
    try {
      const events = (await list(load, path, "events")) as RawEvent[];
      const other = events.find((event) => !isRecord(event) || event.tick !== tick);
      if (other !== undefined) {
        throw new ReplayLoadError("unreadable", path, `it holds an event of tick ${String(isRecord(other) ? other.tick : "?")}, not tick ${tick}`);
      }
      return events;
    } catch (error) {
      // Without an index a file that is not there cannot be told from a tick that had no events
      if (listed === null && kindOfProblem(error) === "not-found") return [];
      throw error;
    }
  };

  const chronicle = async (): Promise<RawChronicleEntry[]> =>
    checked.chronicle ? ((await list(load, checked.chronicle.path, "chronicle entries")) as RawChronicleEntry[]) : [];

  const conversations = async (id: number): Promise<RawMessage[]> =>
    checked.conversations && checked.conversations.agents.includes(id)
      ? ((await list(load, fill(checked.conversations.pattern, { agent: id }), "messages")) as RawMessage[])
      : [];

  return {
    formatVersion: 1,
    provenanceKnown: true,
    manifestUrl: manifestUrl.href,
    info: infoOf(manifest),
    manifest,
    ticks,
    grid: checked.grid,
    ruleThreshold: checked.ruleThreshold,
    agentTicks: (id) => checked.agentTicks.get(String(id)) ?? null,
    world,
    agent,
    events,
    chronicle,
    conversations,
    prefetch: (tick) => {
      if (!within(tick)) return;
      void world(tick).catch(() => undefined);
      void events(tick).catch(() => undefined);
    },
    ready: Promise.resolve(),
    integrity: index && subtle ? "digest" : index ? "bytes" : "unchecked",
  };
}

async function legacy(metadata: LegacyMetadata, manifestUrl: URL, fetch: Fetch): Promise<ReplaySource> {
  const load = loader(fetch, manifestUrl);
  const chunksOf = (value: unknown): LegacyChunk[] =>
    Array.isArray(value)
      ? value.filter((chunk): chunk is LegacyChunk => isRecord(chunk) && finite(chunk.start_tick) && finite(chunk.end_tick) && typeof chunk.file === "string")
      : [];
  const snapshots = chunksOf(metadata.snapshot_chunks);
  const eventChunks = chunksOf(metadata.event_chunks);
  const inRange = (chunks: LegacyChunk[], tick: number) => chunks.find((chunk) => tick >= chunk.start_tick && tick <= chunk.end_tick);
  // One file of the older layout holds many ticks; it is read once, scanned
  // for the agents it records, and a failed read is not kept
  const files = new Map<string, Promise<unknown>>();
  const file = (name: string): Promise<unknown> => {
    let promise = files.get(name);
    if (!promise) {
      promise = load.json(name).then((whole) => {
        scan(whole);
        return whole;
      });
      promise.catch(() => files.delete(name));
      files.set(name, promise);
    }
    return promise;
  };
  if (snapshots.length === 0) {
    throw new ReplayLoadError("unreadable", manifestUrl.pathname.split("/").pop() ?? manifestUrl.href, "its snapshot chunks are not as the viewer reads them");
  }
  const ticks: TickRange = {
    min: metadata.min_tick,
    max: metadata.max_tick,
    snapshots: finite(metadata.total_ticks) ? metadata.total_ticks : metadata.max_tick - metadata.min_tick + 1,
  };
  const within = (tick: number): boolean => tick >= ticks.min && tick <= ticks.max;
  // The older layout says nothing of when an agent was alive: every snapshot
  // says, and each file is scanned for it once it has been read, at open or
  // when a view asks for a tick of it
  const firstLast = new Map<string, { first: number; last: number }>();
  const scan = (whole: unknown): void => {
    if (!isRecord(whole)) return;
    for (const [key, snapshot] of Object.entries(whole)) {
      if (!/^\d+$/.test(key) || !isRecord(snapshot) || !isRecord(snapshot.agents)) continue;
      for (const id of Object.keys(snapshot.agents)) {
        const range = firstLast.get(id);
        if (range) {
          range.first = Math.min(range.first, Number(key));
          range.last = Math.max(range.last, Number(key));
        } else {
          firstLast.set(id, { first: Number(key), last: Number(key) });
        }
      }
    }
  };

  const world = async (tick: number): Promise<RawWorld> => {
    const chunk = inRange(snapshots, tick);
    if (!chunk || !within(tick)) {
      throw new ReplayLoadError("not-found", String(tick), `tick ${tick} is not in this replay`);
    }
    const whole = await file(chunk.file);
    if (!isRecord(whole)) {
      throw new ReplayLoadError("unreadable", chunk.file, "it is not a file of snapshots");
    }
    const raw = whole[String(tick)];
    if (raw === undefined) {
      // A tick missing between its neighbours, which the run did not record
      throw new ReplayLoadError("not-found", chunk.file, `tick ${tick} is not in it`);
    }
    if (!isRecord(raw) || !isRecord(raw.agents)) {
      throw new ReplayLoadError("unreadable", chunk.file, "the world of the tick is not as the viewer reads it");
    }
    if (raw.tick !== tick) {
      throw new ReplayLoadError("unreadable", chunk.file, `it holds tick ${String(raw.tick)}, not tick ${tick}`);
    }
    return raw as unknown as RawWorld;
  };

  // One events file holds many ticks; the loader reads it once, whatever ticks are asked for
  const eventFile = (name: string): Promise<RawEvent[]> =>
    list(load, name, "events").then((raw) => {
      if (raw.some((event) => !isRecord(event) || typeof event.tick !== "number")) {
        throw new ReplayLoadError("unreadable", name, "an event in it is not as the viewer reads it");
      }
      return raw as RawEvent[];
    });
  const events = async (tick: number): Promise<RawEvent[]> => {
    const chunk = inRange(eventChunks, tick);
    return chunk ? (await eventFile(chunk.file)).filter((event) => event.tick === tick) : [];
  };

  let messages: Promise<RawMessage[]> | null = null;
  const allMessages = (): Promise<RawMessage[]> => {
    if (!messages) {
      messages = list(load, "messages.json", "messages")
        .then((raw) => {
          if (raw.some((message) => !isRecord(message))) {
            throw new ReplayLoadError("unreadable", "messages.json", "a message in it is not as the viewer reads it");
          }
          return raw as RawMessage[];
        })
        .catch((error: unknown) => {
          if (kindOfProblem(error) === "not-found") return [];
          throw error;
        });
    }
    return messages;
  };

  // The files are read together as soon as the package is open, and each that
  // fails is tried once more: a first tick claimed from the files that did
  // answer would be wrong while one is missing. One that fails again is left
  // out, and is scanned when a view first asks for a tick of it. A view need
  // not wait for this to show a tick; `ready` says when it is done.
  const readAll = async (): Promise<void> => {
    const failed = await Promise.all(
      [...new Set(snapshots.map((chunk) => chunk.file))].map(async (name) => {
        try {
          await file(name);
          return null;
        } catch {
          return name;
        }
      }),
    );
    await Promise.all(failed.filter((name): name is string => name !== null).map((name) => file(name).catch(() => null)));
  };
  const ready = readAll();
  const size = (said: unknown, asRecorded: unknown): number | null => (finite(said) ? said : finite(asRecorded) ? asRecorded : null);
  const width = size(metadata.grid_width, undefined);
  const height = size(metadata.grid_height, undefined);
  const grid =
    width !== null && height !== null
      ? { width, height }
      : // The metadata says no size: the last snapshot does, once its file is read
        await file(inRange(snapshots, ticks.max)?.file ?? "").then(
          (last) => {
            const snapshot = isRecord(last) ? last[String(ticks.max)] : null;
            const w = size(metadata.grid_width, isRecord(snapshot) ? snapshot.grid_width : undefined);
            const h = size(metadata.grid_height, isRecord(snapshot) ? snapshot.grid_height : undefined);
            return w !== null && h !== null ? { width: w, height: h } : null;
          },
          () => null,
        );

  const conversations = async (id: number): Promise<RawMessage[]> => {
    const all = await allMessages();
    const alive = firstLast.get(String(id));
    // A message to all reaches every agent alive at its tick
    const heard = (message: RawMessage) =>
      message.receiver_id === -1 && alive !== undefined && typeof message.tick === "number" && message.tick >= alive.first && message.tick <= alive.last;
    return all.filter((m) => m.sender_id === id || m.receiver_id === id || heard(m));
  };

  return {
    formatVersion: 0,
    provenanceKnown: false,
    manifestUrl: manifestUrl.href,
    info: legacyInfo(metadata),
    manifest: null,
    ticks,
    grid,
    ruleThreshold: null,
    agentTicks: (id) => firstLast.get(String(id)) ?? null,
    world,
    agent: async (id, tick) => (await world(tick)).agents[String(id)] ?? null,
    events,
    chronicle: async () => {
      try {
        return (await list(load, "chronicle.json", "chronicle entries")) as RawChronicleEntry[];
      } catch (error) {
        if (kindOfProblem(error) === "not-found") return [];
        throw error;
      }
    },
    conversations,
    prefetch: (tick) => {
      if (!within(tick)) return;
      void world(tick).catch(() => undefined);
      void events(tick).catch(() => undefined);
    },
    ready,
    integrity: "unchecked",
  };
}

export interface OpenOptions {
  /** The fetch to use; the page's by default. A test passes its own. */
  fetch?: Fetch;
  /** The page's address, for a `replay` relative to it. */
  base?: string;
}

// The manifest is asked for afresh every time, so that a corrected package is seen
const AFRESH = { cache: "no-cache" } as RequestInit;

/**
 * Open a replay at its address: a manifest's own, the older layout's metadata
 * file, or a package's directory. Of a versioned package only the manifest is
 * read until a view asks for more.
 */
export async function openReplaySource(replay: string, options: OpenOptions = {}): Promise<ReplaySource> {
  const url = resolveReplayUrl(replay, options.base);
  const fetch = options.fetch ?? globalThis.fetch;
  if (!fetch) {
    throw new ReplayLoadError("network", url.href, "nothing here can fetch it");
  }
  const namesAManifest = /\/(manifest|metadata)\.json$/.test(url.pathname);
  const directory = namesAManifest ? new URL(".", url) : url;
  const names = namesAManifest ? [url.pathname.slice(directory.pathname.length)] : ["manifest.json", "metadata.json"];
  const load = loader(fetch, directory);

  let raw: unknown;
  let name = names[0];
  let firstMissing: ReplayLoadError | null = null;
  for (const candidate of names) {
    try {
      raw = await load.json(candidate, AFRESH);
      name = candidate;
      break;
    } catch (error) {
      // Only a file that is not there moves on to the older layout's name
      if (kindOfProblem(error) !== "not-found") throw error;
      firstMissing ??= error as ReplayLoadError;
    }
  }
  if (raw === undefined) throw firstMissing;
  const manifestUrl = new URL(name, directory);
  const read = readManifest(raw, name);
  return read.version === 1 ? format1(read.checked, read.manifest, manifestUrl, fetch) : legacy(read.metadata, manifestUrl, fetch);
}
