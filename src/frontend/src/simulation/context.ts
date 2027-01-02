/**
 * The simulation's state and actions, as every fishbowl component reads them.
 *
 * A provider fills it: the live one (`SimulationProvider`) from the API and
 * the socket, the replay one (`ReplayProvider`, in hooks/useReplayEngine) from
 * a package. The components know neither, so the same map, inspectors,
 * timeline and feed serve the site, the standalone page and every embed.
 *
 * Nothing here imports the live client: the types are imported as types only,
 * and are gone by the time this is built.
 */

import { createContext, useContext } from "react";
import type { Upkeep } from "./upkeep";
import type {
  AgentDetailResponse,
  BusEventSchema,
  InteractionListResponse,
  MilestoneSchema,
  NarrativeSchema,
  Position,
  RuleListResponse,
  WorldStateResponse,
} from "../types";
import type { ConnectionStatus } from "../api/websocket";
import type { ReplayInfo, ReplayLoadError } from "../replay/manifest";

export type BottomPanel = "inspector" | "spotlight" | "chronicle" | "rules";

// ---------------------------------------------------------------------------
// Feed event (enriched BusEvent used by LiveFeed)
// ---------------------------------------------------------------------------

export interface FeedEvent extends BusEventSchema {
  /** Unique id for React keys. */
  feedId: string;
}

/**
 * An event as the feed and the panels read it. Its `data` is a record: empty
 * where the record holds none, so that a malformed event is drawn as the
 * record allows instead of taking the viewer down. Nothing else is touched.
 */
export function feedEventOf(event: BusEventSchema, feedId: string): FeedEvent {
  return { ...event, data: event.data && typeof event.data === "object" ? event.data : {}, feedId };
}

// ---------------------------------------------------------------------------
// Context shape
// ---------------------------------------------------------------------------

export interface SimulationContextValue {
  worldState: WorldStateResponse | null;
  prevWorldState: WorldStateResponse | null;
  selectedAgentId: number | null;
  selectAgent: (id: number | null) => void;
  /** The tile whose structures are selected on the map; set only while no agent is. */
  selectedTile: Position | null;
  selectTile: (pos: Position | null) => void;
  isLive: boolean;
  currentTick: number;
  /** The first tick the run holds, and the last; a seek outside them is brought to its nearest end. */
  firstTick: number;
  latestTick: number;
  seekToTick: (tick: number) => void;
  goLive: () => void;
  connectionStatus: ConnectionStatus;
  feedEvents: FeedEvent[];
  /**
   * Structures' upkeep per tick in the feed, counted from the upkeep events
   * the feed does not list one by one (`simulation/upkeep.ts`): a figure the
   * viewer works out, never a record.
   */
  upkeep: Upkeep[];
  /** Milliseconds between ticks — used by animation system. */
  tickInterval: number;
  /** The replay's speed in ticks a second, whether it is playing, and the toggle; undefined live. */
  speed?: number;
  setSpeed?: (speed: number) => void;
  playing?: boolean;
  togglePlayPause?: () => void;
  /** The rules as the provider has them: by tick in a replay, the latest ones live. */
  rulesProvider?: (tick: number) => RuleListResponse | null;
  /** Live, when the rules could not be read from the API; they are read again when something happens. */
  rulesFailed?: boolean;
  /** The share of all agents who must accept a rule to establish it, and whether rules are part of this world, where known. */
  ruleThreshold?: number;
  rulesEnabled?: boolean;
  /** The chronicle's milestones and narratives up to the current tick. */
  milestones: MilestoneSchema[];
  narratives: NarrativeSchema[];
  /** An agent's whole record as it stands at the current tick, or null where there is none. */
  loadAgentDetail: (id: number) => Promise<AgentDetailResponse | null>;
  /** An agent's messages with one partner, or with everyone; null where none can be read. */
  loadInteractions: (id: number, partnerId?: number) => Promise<InteractionListResponse | null>;
  /** What the package says of the run, for the about panel; undefined live. */
  replayInfo?: ReplayInfo;
  /** The panel shown under the feed, and the way to change it: the page, a toolbar and the tabs share it. */
  panel: BottomPanel;
  selectPanel: (panel: BottomPanel) => void;
  /** What could not be read of the replay, in words, while it stands; null when all is well. */
  problem?: ReplayLoadError | null;
}

export const SimulationContext = createContext<SimulationContextValue | null>(null);

// ---------------------------------------------------------------------------
// Consumer hook
// ---------------------------------------------------------------------------

export function useSimulation(): SimulationContextValue {
  const ctx = useContext(SimulationContext);
  if (!ctx) {
    throw new Error("useSimulation must be used within a provider");
  }
  return ctx;
}
