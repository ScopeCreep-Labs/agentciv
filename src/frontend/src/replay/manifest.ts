/**
 * The replay package's manifest (docs/replay-format.md): its shape in
 * TypeScript, the check that a viewer can read it, and the older layout's
 * `metadata.json` held in the same words. Nothing here fetches anything or
 * touches a document, so it runs under Node and is tested there.
 */

/** A field of the manifest: a value and where it came from, or no value and why. */
export type Field<T> = { value: T; source: string } | { value: null; reason: string };

export const FORMAT = "agentciv-replay";
export const FORMAT_VERSION = 1;

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The value of a field, or undefined where the field is missing or has no value. */
export function fieldValue<T = unknown>(field: unknown): T | undefined {
  return isRecord(field) && "value" in field && field.value !== null ? (field.value as T) : undefined;
}

export interface TickRange {
  min: number;
  max: number;
  snapshots: number;
}

/** The models a run used, as its config says: the provider, each backend, and which agents were given which. */
export interface ModelSet {
  provider: Field<unknown>;
  backends: Record<string, unknown>;
  agents_assigned: Record<string, unknown>;
}

/** Where the run sits in the repository's history: the nearest thing to a commit it can have. */
export interface CommitWindow {
  before: string | null;
  after: string | null;
  during: string[];
}

export interface WorldFiles {
  pattern: string;
  first_tick: number;
  last_tick: number;
  count: number;
}

export interface EventFiles {
  pattern: string;
  first_tick: number | null;
  last_tick: number | null;
  files: number;
  count: number;
  dropped: number;
  from: string;
}

export interface AgentFiles {
  pattern: string;
  chunk_ticks: number;
}

export interface ConversationFiles {
  pattern: string;
  agents: number[];
  dropped: number;
}

/** One file of the package, as the index lists it. */
export interface IndexEntry {
  path: string;
  bytes: number;
  sha256: string;
  /** When the snapshot was written, where that is known. */
  written_at?: string;
  written_from?: string;
}

export interface ReplayManifest {
  format?: string;
  format_version?: number;
  experiment?: { id?: Field<string>; title?: Field<string> };
  time?: { started?: Field<string>; completed?: Field<string> };
  ticks?: Field<TickRange>;
  runtime?: { running_seconds?: Field<number>; wall_seconds?: Field<number>; segments?: unknown[] };
  source?: Record<string, Field<unknown>>;
  models?: ModelSet | { value: null; reason: string };
  seed?: Field<unknown>;
  config?: Field<Record<string, unknown>>;
  config_keys_left_out?: Field<string[]>;
  interventions?: Record<string, unknown>[];
  anomalies?: Record<string, unknown>[];
  limitations?: Record<string, unknown>[];
  reviewed_findings?: Record<string, unknown>[];
  viewer?: {
    grid?: Field<{ width: number; height: number }>;
    rule_establishment_threshold?: Field<number>;
    agents?: Record<string, { first_tick: number; last_tick: number }>;
  };
  files?: {
    world?: Field<Partial<WorldFiles>>;
    events?: Field<Partial<EventFiles>>;
    agents?: Field<Partial<AgentFiles>>;
    conversations?: Field<Partial<ConversationFiles>>;
    chronicle?: Field<{ path?: string; entries?: number }>;
    index?: Field<unknown>;
    checksums?: Field<unknown>;
    [key: string]: Field<unknown> | undefined;
  };
  unavailable?: { field: string; reason: string }[];
  generated?: Record<string, unknown>;
  [key: string]: unknown;
}

/** The older layout's `metadata.json` (format 0), as the first exporter wrote it. */
export interface LegacyChunk {
  name?: string;
  start_tick: number;
  end_tick: number;
  file: string;
}

export interface LegacyMetadata {
  name?: string;
  min_tick: number;
  max_tick: number;
  grid_width?: number;
  grid_height?: number;
  snapshot_chunks: LegacyChunk[];
  event_chunks?: LegacyChunk[];
  [key: string]: unknown;
}

// --- The records a package holds -------------------------------------------------------

/** A world file: the tick's snapshot without what only an agent's own file holds. */
export interface RawWorld {
  tick: number;
  grid_width: number;
  grid_height: number;
  tiles: unknown;
  agents: Record<string, Record<string, unknown>>;
  collective_rules?: unknown[];
  discovered_recipes?: unknown[];
  [key: string]: unknown;
}

export type RawAgent = Record<string, unknown>;
export type RawEvent = { type: string; tick: number; agent_id?: number; data?: Record<string, unknown>; [key: string]: unknown };
export type RawMessage = { tick?: number; sender_id?: number; receiver_id?: number; content?: string; [key: string]: unknown };
export type RawChronicleEntry = Record<string, unknown>;

// --- What a viewer needs of the manifest, checked --------------------------------------

export interface CheckedManifest {
  ticks: TickRange;
  world: WorldFiles;
  events: EventFiles | null;
  agents: AgentFiles | null;
  conversations: ConversationFiles | null;
  chronicle: { path: string; entries: number | null } | null;
  /** Every file of the package, where the manifest lists them; the list is what tells a tick without events from a file that is missing. */
  index: IndexEntry[] | null;
  /** The world's size as the last snapshot says it, or null where that is not recorded. */
  grid: { width: number; height: number } | null;
  ruleThreshold: number | null;
  /** Each agent's first and last tick, keyed as the manifest keys them. */
  agentTicks: Map<string, { first: number; last: number }>;
}

/** What the about panel and the headers show of the run, as the manifest has it. */
export interface ReplayInfo {
  formatVersion: number;
  /** The run's title as a word to show, with the viewer's own stand-in where none is recorded. */
  title: string;
  /** The title and the identifier as the package holds them, with where each comes from or why it is not recorded. */
  titleField: Field<string>;
  idField: Field<string>;
  id: string | null;
  started: Field<string> | null;
  completed: Field<string> | null;
  runningSeconds: Field<number> | null;
  wallSeconds: Field<number> | null;
  segments: Record<string, unknown>[];
  repositoryUrl: Field<string> | null;
  upstreamUrl: Field<string> | null;
  engineVersion: Field<string> | null;
  commit: Field<string> | null;
  commitWindow: Field<CommitWindow> | null;
  models: ModelSet | { value: null; reason: string } | null;
  seed: Field<unknown> | null;
  config: Field<Record<string, unknown>> | null;
  configKeysLeftOut: Field<string[]> | null;
  interventions: Record<string, unknown>[];
  anomalies: Record<string, unknown>[];
  limitations: Record<string, unknown>[];
  reviewedFindings: Record<string, unknown>[];
  unavailable: { field: string; reason: string }[];
  generated: Record<string, unknown> | null;
}

// --- Errors ----------------------------------------------------------------------------

export type ProblemKind = "not-found" | "incompatible" | "unreadable" | "network";

/** Why a package could not be read, in words, with the file it is about; never with what the file held. */
export class ReplayLoadError extends Error {
  readonly kind: ProblemKind;
  readonly path: string;

  constructor(kind: ProblemKind, path: string, said: string) {
    super(`The replay could not be read: ${said} (${path}).`);
    this.name = "ReplayLoadError";
    this.kind = kind;
    this.path = path;
  }
}

export function kindOfProblem(error: unknown): ProblemKind | null {
  return error instanceof ReplayLoadError ? error.kind : null;
}

// --- Reading the manifest ---------------------------------------------------------------

export type ReadManifest =
  | { version: 1; manifest: ReplayManifest; checked: CheckedManifest }
  | { version: 0; metadata: LegacyMetadata };

const number = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

function missing(what: string, where: string): ReplayLoadError {
  return new ReplayLoadError("unreadable", where, `its ${what} is missing`);
}

function need<T>(value: unknown, what: string, where: string): T {
  if (value === undefined || value === null) throw missing(what, where);
  return value as T;
}

/** Whether a document is the older layout's `metadata.json`: no format said, and its own three things there. */
function isLegacyMetadata(raw: unknown): raw is LegacyMetadata {
  return (
    isRecord(raw) &&
    raw.format === undefined &&
    raw.format_version === undefined &&
    number(raw.min_tick) &&
    number(raw.max_tick) &&
    Array.isArray(raw.snapshot_chunks)
  );
}

/** A file's name from the manifest's pattern: `{tick}`, zero-padded as `{tick:06d}`. */
export function fill(pattern: string, values: Record<string, number>): string {
  return pattern.replace(/\{(\w+)(?::0(\d+)d)?\}/g, (_match, key: string, width?: string) => {
    if (!(key in values)) {
      throw new ReplayLoadError("unreadable", pattern, `the pattern asks for {${key}}, which is not known`);
    }
    return width ? String(values[key]).padStart(Number(width), "0") : String(values[key]);
  });
}

const PLACEHOLDER = /\{(\w+)(?::0\d+d)?\}/g;

/** Whether a pattern names exactly the files the viewer will ask for: each of these keys, and nothing it cannot fill. */
function readable(pattern: string, keys: string[], what: string, where: string): void {
  const named = [...pattern.matchAll(PLACEHOLDER)].map((match) => match[1]);
  const leftover = pattern.replace(PLACEHOLDER, "");
  if (/[{}]/.test(leftover) || named.length !== keys.length || keys.some((key) => !named.includes(key))) {
    throw new ReplayLoadError(
      "unreadable",
      where,
      `the pattern of its ${what} is not one the viewer can read: it names {${named.join("}, {") || "nothing"}} and the viewer asks for {${keys.join("}, {")}}`,
    );
  }
}

function field<T>(value: unknown, what: string, where: string): Field<T> {
  if (!isRecord(value) || !("value" in value)) throw missing(what, where);
  return value as unknown as Field<T>;
}

function withValue<T>(value: unknown, what: string, where: string): T {
  const got = field<T>(value, what, where);
  if (got.value === null) throw new ReplayLoadError("unreadable", where, `its ${what} is not recorded: ${(got as { reason: string }).reason}`);
  return got.value;
}

/** Check a manifest of format 1 against what a viewer needs of it. */
function checkManifest(raw: unknown, where = "manifest.json"): CheckedManifest {
  if (!isRecord(raw)) {
    throw new ReplayLoadError("unreadable", where, "it is not a manifest");
  }
  const manifest = raw as ReplayManifest;
  const ticks = withValue<TickRange>(manifest.ticks, "tick range", where);
  if (!isRecord(ticks) || !number(ticks.min) || !number(ticks.max) || !number(ticks.snapshots) || ticks.min > ticks.max) {
    throw new ReplayLoadError("unreadable", where, "its tick range is not as the viewer reads it");
  }
  const files = need<NonNullable<ReplayManifest["files"]>>(manifest.files, "index of files", where);

  const world = withValue<Partial<WorldFiles>>(files.world, "world files", where);
  if (typeof world.pattern !== "string" || !number(world.first_tick) || !number(world.last_tick)) {
    throw new ReplayLoadError("unreadable", where, "its world files are not as the viewer reads them");
  }
  readable(world.pattern, ["tick"], "world files", where);

  const eventsValue = fieldValue<Partial<EventFiles>>(files.events);
  const events = eventsValue && typeof eventsValue.pattern === "string" ? (eventsValue as EventFiles) : null;
  if (events) readable(events.pattern, ["tick"], "events files", where);

  const agentsValue = fieldValue<Partial<AgentFiles>>(files.agents);
  const agents = agentsValue && typeof agentsValue.pattern === "string" && number(agentsValue.chunk_ticks) ? (agentsValue as AgentFiles) : null;
  if (agents) readable(agents.pattern, ["agent", "start", "end"], "agent files", where);

  const conversationsValue = fieldValue<Partial<ConversationFiles>>(files.conversations);
  const conversations =
    conversationsValue && typeof conversationsValue.pattern === "string" && Array.isArray(conversationsValue.agents)
      ? (conversationsValue as ConversationFiles)
      : null;
  if (conversations) readable(conversations.pattern, ["agent"], "conversation files", where);

  const chronicleValue = fieldValue<{ path?: string; entries?: number }>(files.chronicle);
  const chronicle = chronicleValue && typeof chronicleValue.path === "string" ? { path: chronicleValue.path, entries: chronicleValue.entries ?? null } : null;

  const indexValue = fieldValue<unknown>(files.index);
  const index = Array.isArray(indexValue)
    ? indexValue.filter((entry): entry is IndexEntry => isRecord(entry) && typeof entry.path === "string")
    : null;

  const viewer = manifest.viewer ?? {};
  const gridValue = fieldValue<{ width: number; height: number }>(viewer.grid);
  const grid = gridValue && number(gridValue.width) && number(gridValue.height) ? gridValue : null;
  const agentTicks = new Map<string, { first: number; last: number }>();
  for (const [id, range] of Object.entries(viewer.agents ?? {})) {
    if (isRecord(range) && number(range.first_tick) && number(range.last_tick)) {
      agentTicks.set(id, { first: range.first_tick, last: range.last_tick });
    }
  }

  return {
    ticks: ticks as TickRange,
    world: world as WorldFiles,
    events,
    agents,
    conversations,
    chronicle,
    index,
    grid,
    ruleThreshold: fieldValue<number>(viewer.rule_establishment_threshold) ?? null,
    agentTicks,
  };
}

/** What a document says it is: a manifest of the version this viewer reads, or the older layout. */
export function readManifest(raw: unknown, where = "manifest.json"): ReadManifest {
  if (!isRecord(raw)) {
    throw new ReplayLoadError("unreadable", where, "it is not a manifest");
  }
  const saidFormat = raw.format !== undefined || raw.format_version !== undefined;
  if (!saidFormat) {
    if (isLegacyMetadata(raw)) return { version: 0, metadata: raw };
    throw new ReplayLoadError("incompatible", where, "it does not say its format, and is not the older layout");
  }
  if (raw.format !== FORMAT) {
    const said = raw.format === undefined ? `no format, only version ${String(raw.format_version)}` : `${String(raw.format)} version ${String(raw.format_version)}`;
    throw new ReplayLoadError("incompatible", where, `it says it is ${said}, and this viewer reads ${FORMAT} version ${FORMAT_VERSION}`);
  }
  if (typeof raw.format_version !== "number") {
    throw new ReplayLoadError("incompatible", where, `its version is not written as a number (${String(raw.format_version)}), and this viewer reads version ${FORMAT_VERSION}`);
  }
  if (raw.format_version !== FORMAT_VERSION) {
    throw new ReplayLoadError("incompatible", where, `it is version ${raw.format_version} of ${FORMAT}, and this viewer reads version ${FORMAT_VERSION}`);
  }
  const manifest = raw as ReplayManifest;
  return { version: 1, manifest, checked: checkManifest(manifest, where) };
}

/** What the about panel shows of a package of format 1, read as it was written. */
export function infoOf(manifest: ReplayManifest): ReplayInfo {
  const experiment = manifest.experiment ?? {};
  const time = manifest.time ?? {};
  const runtime = manifest.runtime ?? {};
  const source = manifest.source ?? {};
  return {
    formatVersion: 1,
    title: fieldValue<string>(experiment.title) ?? "Untitled replay",
    titleField: experiment.title ?? { value: null, reason: "the export recorded no title" },
    idField: experiment.id ?? { value: null, reason: "the export recorded no identifier" },
    id: fieldValue<string>(experiment.id) ?? null,
    started: time.started ?? null,
    completed: time.completed ?? null,
    runningSeconds: runtime.running_seconds ?? null,
    wallSeconds: runtime.wall_seconds ?? null,
    segments: Array.isArray(runtime.segments) ? (runtime.segments as Record<string, unknown>[]) : [],
    repositoryUrl: (source.repository_url as Field<string> | undefined) ?? null,
    upstreamUrl: (source.upstream_url as Field<string> | undefined) ?? null,
    engineVersion: (source.engine_version as Field<string> | undefined) ?? null,
    commit: (source.commit as Field<string> | undefined) ?? null,
    commitWindow: (source.commit_window as Field<CommitWindow> | undefined) ?? null,
    models: manifest.models ?? null,
    seed: manifest.seed ?? null,
    config: manifest.config ?? null,
    configKeysLeftOut: manifest.config_keys_left_out ?? null,
    interventions: manifest.interventions ?? [],
    anomalies: manifest.anomalies ?? [],
    limitations: manifest.limitations ?? [],
    reviewedFindings: manifest.reviewed_findings ?? [],
    unavailable: manifest.unavailable ?? [],
    generated: manifest.generated ?? null,
  };
}

/** The older layout says nothing of where the run came from, and nothing is claimed. */
export function legacyInfo(metadata: LegacyMetadata): ReplayInfo {
  return {
    formatVersion: 0,
    title: metadata.name || "Untitled replay",
    titleField:
      typeof metadata.name === "string" && metadata.name
        ? { value: metadata.name, source: "recorded: metadata.json's name" }
        : { value: null, reason: "the older layout's metadata names no run" },
    idField: { value: null, reason: "the older layout records no identifier" },
    id: null,
    started: null,
    completed: null,
    runningSeconds: null,
    wallSeconds: null,
    segments: [],
    repositoryUrl: null,
    upstreamUrl: null,
    engineVersion: null,
    commit: null,
    commitWindow: null,
    models: null,
    seed: null,
    config: null,
    configKeysLeftOut: null,
    interventions: [],
    anomalies: [],
    limitations: [],
    reviewedFindings: [],
    unavailable: [],
    generated: null,
  };
}
