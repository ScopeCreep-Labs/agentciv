/**
 * The view's address in the URL (docs/replay-viewer.md): what a link says,
 * what is made of what it says, and the iframe snippet. Pure functions, so
 * they run under Node and are tested there.
 */

export type Panel = "inspector" | "spotlight" | "chronicle" | "rules";
export type FeedFilter = "reasoning" | "conversation" | "building" | "watcher" | "all";
export type Theme = "light" | "dark" | "system";

export interface ViewState {
  /** The manifest's address; the older layout's metadata.json is accepted too. */
  replay: string | null;
  tick: number | null;
  /** An agent's number, which never changes; never its name. */
  agent: number | null;
  /** A tile, for the structure standing on it. */
  structure: { x: number; y: number } | null;
  panel: Panel;
  filter: FeedFilter;
  autoplay: boolean;
  /** Ticks a second. */
  speed: number;
  embed: boolean;
  theme: Theme;
}

export const DEFAULT_VIEW: Readonly<ViewState> = Object.freeze({
  replay: null,
  tick: null,
  agent: null,
  structure: null,
  panel: "spotlight",
  filter: "all",
  autoplay: false,
  speed: 1,
  embed: false,
  theme: "light",
});

export const SPEED_RANGE = [0.25, 16] as const;
const PANELS: Panel[] = ["inspector", "spotlight", "chronicle", "rules"];
const FILTERS: FeedFilter[] = ["reasoning", "conversation", "building", "watcher", "all"];
const THEMES: Theme[] = ["light", "dark", "system"];

/** What the package knows, so that the view can be checked against the run. */
export interface Known {
  minTick: number;
  maxTick: number;
  agentTicks(id: number): { first: number; last: number } | null;
  structureAt(x: number, y: number, tick: number): boolean;
}

export interface ParsedView {
  view: ViewState;
  /** What was wrong in the URL, each with the parameter as given and what was done. */
  reports: string[];
}

/** The parameters as given, their values decoded, the first of any name kept. */
function entries(search: string): [string, string][] {
  return [...new URLSearchParams(search).entries()];
}

const isInteger = (value: string): value is `${number}` => /^-?\d+$/.test(value);
/**
 * A speed as a decimal number written in digits, with its sign: not `0x10`,
 * `1e1` or whitespace, which `Number` would take. Longer than any speed is
 * not read at all, so that a very long value costs nothing to refuse.
 */
const isDecimal = (value: string): boolean => value.length <= 16 && /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(value);

/** Read the view from a query string. What is wrong is replaced and reported, never crashed on. */
export function parseViewParams(search: string, known?: Known): ParsedView {
  const given = new Map<string, string>();
  for (const [key, value] of entries(search)) if (!given.has(key)) given.set(key, value);
  const reports: string[] = [];
  const view: ViewState = { ...DEFAULT_VIEW };

  const replay = given.get("replay");
  if (replay?.trim()) view.replay = replay.trim();

  const tick = given.get("tick");
  if (tick !== undefined) {
    if (!isInteger(tick)) {
      reports.push(`tick=${tick} is not a whole number; ${known ? "the last tick is shown" : "the default is used"}.`);
    } else {
      let value = Number(tick);
      if (known && (value < known.minTick || value > known.maxTick)) {
        const nearest = value < known.minTick ? known.minTick : known.maxTick;
        reports.push(`tick=${tick} is outside this replay, ticks ${known.minTick} to ${known.maxTick}; tick ${nearest} is shown.`);
        value = nearest;
      }
      view.tick = value;
    }
  }
  if (view.tick === null && known) view.tick = known.maxTick;
  const atTick = view.tick ?? 0;

  const agent = given.get("agent");
  if (agent !== undefined) {
    if (!isInteger(agent)) {
      reports.push(`agent=${agent} is not an agent's number; no agent is selected.`);
    } else {
      const range = known ? known.agentTicks(Number(agent)) : { first: 0, last: Infinity };
      if (range === null) {
        reports.push(`agent=${agent} is not in this replay; no agent is selected.`);
      } else if (atTick < range.first) {
        reports.push(
          `agent=${agent} did not exist at tick ${atTick}; nothing is selected (it first appears at tick ${range.first}).`,
        );
      } else if (atTick > range.last) {
        reports.push(`agent=${agent} was last recorded at tick ${range.last}; nothing is selected.`);
      } else {
        view.agent = Number(agent);
      }
    }
  }

  const structure = given.get("structure");
  if (structure !== undefined) {
    const parts = structure.split(",");
    if (parts.length !== 2 || !parts.every(isInteger)) {
      reports.push(`structure=${structure} is not a tile as x,y; no structure is selected.`);
    } else {
      const tile = { x: Number(parts[0]), y: Number(parts[1]) };
      if (known && !known.structureAt(tile.x, tile.y, atTick)) {
        reports.push(`structure=${structure} was not standing at tick ${atTick}; no structure is selected.`);
      } else {
        view.structure = tile;
        if (view.agent !== null) {
          reports.push(`agent=${agent} and structure=${structure} were both given; the structure is selected.`);
          view.agent = null;
        }
      }
    }
  }

  const oneOf = <T extends string>(key: string, allowed: readonly T[], into: keyof ViewState, label: string) => {
    const value = given.get(key);
    if (value === undefined) return;
    if ((allowed as readonly string[]).includes(value)) {
      (view as unknown as Record<string, unknown>)[into] = value;
    } else {
      reports.push(`${key}=${value} is not ${label}; ${String(DEFAULT_VIEW[into])} is used.`);
    }
  };
  oneOf("panel", PANELS, "panel", "one of " + PANELS.join(", "));
  oneOf("filter", FILTERS, "filter", "one of " + FILTERS.join(", "));
  oneOf("theme", THEMES, "theme", "one of " + THEMES.join(", "));
  for (const key of ["autoplay", "embed"] as const) {
    const value = given.get(key);
    if (value === undefined) continue;
    if (value === "true" || value === "false") {
      view[key] = value === "true";
    } else {
      reports.push(`${key}=${value} is not true or false; false is used.`);
    }
  }
  const speed = given.get("speed");
  if (speed !== undefined) {
    const value = Number(speed);
    if (!isDecimal(speed)) {
      reports.push(`speed=${speed} is not a number; ${DEFAULT_VIEW.speed} is used.`);
    } else if (value < SPEED_RANGE[0] || value > SPEED_RANGE[1]) {
      const nearest = value < SPEED_RANGE[0] ? SPEED_RANGE[0] : SPEED_RANGE[1];
      reports.push(`speed=${speed} is outside ${SPEED_RANGE[0]} to ${SPEED_RANGE[1]}; ${nearest} is used.`);
      view.speed = nearest;
    } else {
      view.speed = value;
    }
  }
  return { view, reports };
}

function paramsOf(view: ViewState, embed: "drop" | "snippet" | "keep"): URLSearchParams {
  const params = new URLSearchParams();
  if (view.replay) params.set("replay", view.replay);
  if (view.tick !== null) params.set("tick", String(view.tick));
  if (view.structure) params.set("structure", `${view.structure.x},${view.structure.y}`);
  else if (view.agent !== null) params.set("agent", String(view.agent));
  if (view.panel !== DEFAULT_VIEW.panel) params.set("panel", view.panel);
  if (view.filter !== DEFAULT_VIEW.filter) params.set("filter", view.filter);
  if (embed === "snippet") {
    // An embed's snippet says whether it plays, whatever the default
    params.set("embed", "true");
    params.set("autoplay", String(view.autoplay));
  } else {
    // A page that is an embed keeps saying so in its own address; a link to it does not
    if (embed === "keep" && view.embed) params.set("embed", "true");
    if (view.autoplay) params.set("autoplay", "true");
  }
  if (view.speed !== DEFAULT_VIEW.speed) params.set("speed", String(view.speed));
  if (view.theme !== DEFAULT_VIEW.theme) params.set("theme", view.theme);
  return params;
}

/** The viewer's own page, as a whole http or https address without credentials: a link or a snippet is built on it. */
function page(pageUrl: string): URL {
  let url: URL;
  try {
    url = new URL(pageUrl);
  } catch {
    throw new Error(`The viewer's page is needed as a whole address, and "${pageUrl}" is not one.`);
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error(`The viewer's page is needed as an http or https address, and "${pageUrl}" is not one.`);
  }
  url.username = "";
  url.password = "";
  return url;
}

/**
 * A link to a page that restores the view. It opens the full viewer: the embed
 * flag is never carried; save with `keepEmbed`, for an embed's own address,
 * which must keep saying what it is as the view changes.
 */
export function buildViewUrl(pageUrl: string, view: ViewState, options: { keepEmbed?: boolean } = {}): string {
  const url = page(pageUrl);
  url.search = paramsOf(view, options.keepEmbed ? "keep" : "drop").toString();
  url.hash = "";
  return url.href;
}

export interface EmbedOptions {
  /** The replay's title, for the iframe's title. */
  title: string;
  /** The viewer's height in CSS pixels, as it stands when the snippet is asked for. */
  height: number;
}

export const DEFAULT_EMBED_HEIGHT = 400;
/** A height beyond any page is no measurement. */
const MOST_EMBED_HEIGHT = 20000;

/** Text inside an attribute of the snippet: as text, never as markup. */
function attribute(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** The iframe that embeds the view in a page. */
export function buildEmbedCode(viewerUrl: string, view: ViewState, options: EmbedOptions): string {
  const url = page(viewerUrl);
  // A height that is not a size falls back to the one the page starts at
  const rounded = Math.round(options.height);
  const height = Number.isFinite(rounded) && rounded > 0 && rounded <= MOST_EMBED_HEIGHT ? rounded : DEFAULT_EMBED_HEIGHT;
  url.search = paramsOf(view, "snippet").toString();
  url.hash = "";
  const tick = view.tick === null ? "" : String(view.tick);
  const where = view.structure
    ? `the structure at [${view.structure.x}, ${view.structure.y}]${tick && `, tick ${tick}`}`
    : view.agent !== null
      ? `Agent ${view.agent}${tick && ` at tick ${tick}`}`
      : tick
        ? `tick ${tick}`
        : "the last tick";
  return [
    "<iframe",
    `  src="${attribute(url.href)}"`,
    `  title="${attribute(`${options.title}: ${where}`)}"`,
    '  width="100%"',
    `  height="${height}"`,
    '  loading="lazy"',
    // So that the embed can copy a link or a snippet of its own from inside the frame
    '  allow="clipboard-write"',
    "  allowfullscreen>",
    "</iframe>",
  ].join("\n");
}
