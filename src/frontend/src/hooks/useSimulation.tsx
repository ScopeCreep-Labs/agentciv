/**
 * Simulation state context & hook.
 *
 * Provides the WorldStateResponse (current + previous for animation
 * interpolation), selected agent tracking, live/historical mode, and
 * WebSocket connection status to all Fishbowl components.
 */

import {
  createContext,
  useContext,
  useState,
  useRef,
  useCallback,
  useEffect,
  type ReactNode,
} from "react";
import type {
  WorldStateResponse,
  BusEventSchema,
  AgentDetailResponse,
  Position,
  RuleListResponse,
} from "../types";
import { BusEventType } from "../types";
import { fetchState, fetchHistoryState } from "../api/client";
import { useWebSocket, type ConnectionStatus } from "../api/websocket";

// ---------------------------------------------------------------------------
// Feed event (enriched BusEvent used by LiveFeed)
// ---------------------------------------------------------------------------

export interface FeedEvent extends BusEventSchema {
  /** Unique id for React keys. */
  feedId: string;
}

// ---------------------------------------------------------------------------
// Context shape
// ---------------------------------------------------------------------------

/** How often, at most, the live view refetches the state while events arrive. */
const LIVE_REFRESH_MS = 1000;

/** How long a move takes to animate in live mode, however long a tick is. */
const LIVE_GLIDE_MS = 700;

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
  latestTick: number;
  seekToTick: (tick: number) => void;
  goLive: () => void;
  connectionStatus: ConnectionStatus;
  feedEvents: FeedEvent[];
  /** Milliseconds between ticks — used by animation system. */
  tickInterval: number;
  /** Optional provider for agent detail data (used in replay mode). */
  agentDetailProvider?: (id: number) => AgentDetailResponse | null;
  /** Whether the replay is currently playing (undefined in live mode). */
  playing?: boolean;
  /** Toggle play/pause (only available in replay mode). */
  togglePlayPause?: () => void;
  /** Optional provider for the rules of a tick (used in replay mode). */
  rulesProvider?: (tick: number) => RuleListResponse | null;
  /** Share of all agents who must accept a rule to establish it, when known. */
  ruleThreshold?: number;
}

export const SimulationContext = createContext<SimulationContextValue | null>(null);

// ---------------------------------------------------------------------------
// Provider
// ---------------------------------------------------------------------------

const MAX_FEED = 200;
let feedCounter = 0;

export function SimulationProvider({ children }: { children: ReactNode }) {
  // ----- core state --------------------------------------------------------
  const [worldState, setWorldState] = useState<WorldStateResponse | null>(null);
  const [prevWorldState, setPrevWorldState] = useState<WorldStateResponse | null>(null);
  const [selectedAgentId, setSelectedAgentId] = useState<number | null>(null);
  const [selectedTile, setSelectedTile] = useState<Position | null>(null);
  const [isLive, setIsLive] = useState(true);
  const [feedEvents, setFeedEvents] = useState<FeedEvent[]>([]);
  const latestTickRef = useRef(0);
  const [latestTick, setLatestTick] = useState(0);
  const currentTick = worldState?.tick ?? 0;
  // Read when a response lands, not when it was requested
  const isLiveRef = useRef(isLive);
  isLiveRef.current = isLive;
  // Counts seeks and returns to live, so a late response cannot undo a newer one
  const viewSeqRef = useRef(0);

  // Estimated tick interval (default 5s, refined from observation)
  const [tickInterval, setTickInterval] = useState(5000);
  const lastTickTimeRef = useRef<number>(0);

  // ----- initial fetch -----------------------------------------------------
  useEffect(() => {
    fetchState()
      .then((state) => {
        setWorldState(state);
        setPrevWorldState(state);
        latestTickRef.current = state.tick;
        setLatestTick(state.tick);
      })
      .catch(() => {
        // Backend not reachable yet — that's fine, WS will trigger refresh
      });
  }, []);

  // ----- keeping the live view current --------------------------------------
  // A tick can run for minutes and agents move several times inside it, so
  // the state is fetched again as events arrive, at most this often. The map
  // is then drawn with a short glide: the animation lasts the tick interval,
  // which would stretch every move over minutes.
  const lastRefreshRef = useRef(0);
  const refreshTimerRef = useRef<number | null>(null);

  const refreshLiveState = useCallback(() => {
    fetchState()
      .then((state) => {
        // The view may have moved to a historical tick while this loaded
        if (!isLiveRef.current) return;
        setWorldState((prev) => {
          setPrevWorldState(prev ?? state);
          return state;
        });
      })
      .catch(() => {
        // Transient failure: the next event or tick end fetches again
      });
  }, []);

  const refreshSoon = useCallback(() => {
    const wait = LIVE_REFRESH_MS - (performance.now() - lastRefreshRef.current);
    if (wait <= 0) {
      lastRefreshRef.current = performance.now();
      refreshLiveState();
    } else if (refreshTimerRef.current === null) {
      // Too soon for another: one more once the interval has passed
      refreshTimerRef.current = window.setTimeout(() => {
        refreshTimerRef.current = null;
        lastRefreshRef.current = performance.now();
        refreshLiveState();
      }, wait);
    }
  }, [refreshLiveState]);

  useEffect(
    () => () => {
      if (refreshTimerRef.current !== null) window.clearTimeout(refreshTimerRef.current);
    },
    [],
  );

  // ----- WebSocket event handler -------------------------------------------
  const onEvent = useCallback(
    (event: BusEventSchema) => {
      // Always accumulate feed events (even in historical mode, for context)
      if (isLive) {
        const feedEvent: FeedEvent = {
          ...event,
          feedId: `fe-${++feedCounter}`,
        };
        setFeedEvents((prev) => {
          const next = [...prev, feedEvent];
          return next.length > MAX_FEED ? next.slice(next.length - MAX_FEED) : next;
        });
      }

      if (event.type === BusEventType.TICK_END) {
        const now = performance.now();
        if (lastTickTimeRef.current > 0) {
          const elapsed = now - lastTickTimeRef.current;
          // Smooth the estimate
          setTickInterval((prev) => prev * 0.7 + elapsed * 0.3);
        }
        lastTickTimeRef.current = now;

        // The event names the tick that has just been processed. Ticks on the
        // timeline follow the state, which is one ahead: the latest tick that
        // has a state is the one the simulation is now in.
        const latest = event.tick + 1;
        latestTickRef.current = latest;
        setLatestTick(latest);

        if (isLive) {
          lastRefreshRef.current = performance.now();
          refreshLiveState();
        }
      } else if (isLive) {
        // Anything else that happens may have moved an agent or changed the
        // world, and the next tick end can be minutes away
        refreshSoon();
      }
    },
    [isLive, refreshLiveState, refreshSoon],
  );

  const { status: connectionStatus } = useWebSocket({ onEvent, enabled: true });

  // ----- public actions ----------------------------------------------------
  // One selection at a time: an agent, or a tile while no agent is selected
  const selectAgent = useCallback((id: number | null) => {
    setSelectedAgentId(id);
    if (id != null) setSelectedTile(null);
  }, []);

  const selectTile = useCallback((pos: Position | null) => {
    setSelectedTile(pos);
    if (pos != null) setSelectedAgentId(null);
  }, []);

  const seekToTick = useCallback(
    (tick: number) => {
      // Leave the live feed only once a historical state has arrived, and only
      // if nothing newer has happened since. The backend keeps a single
      // checkpoint, so most earlier ticks have none, and a seek that cannot be
      // served must not stop the view following the run.
      const seq = ++viewSeqRef.current;
      fetchHistoryState(tick)
        .then((state) => {
          if (seq !== viewSeqRef.current) return;
          setIsLive(false);
          setWorldState((prev) => {
            setPrevWorldState(prev);
            return state;
          });
        })
        .catch(() => {
          // No state for that tick: leave the view as it is
        });
    },
    [],
  );

  const goLive = useCallback(() => {
    // A seek still in flight must not pull the view back off the live feed
    viewSeqRef.current += 1;
    setIsLive(true);
    fetchState()
      .then((state) => {
        setPrevWorldState(state);
        setWorldState(state);
      })
      .catch(() => {
        // ignore
      });
  }, []);

  // ----- context value -----------------------------------------------------
  const value: SimulationContextValue = {
    worldState,
    prevWorldState,
    selectedAgentId,
    selectAgent,
    selectedTile,
    selectTile,
    isLive,
    currentTick,
    latestTick,
    seekToTick,
    goLive,
    connectionStatus,
    feedEvents,
    // A move takes less than a second to animate, however long a tick is
    tickInterval: isLive ? Math.min(tickInterval, LIVE_GLIDE_MS) : tickInterval,
  };

  return (
    <SimulationContext.Provider value={value}>
      {children}
    </SimulationContext.Provider>
  );
}

// ---------------------------------------------------------------------------
// Consumer hook
// ---------------------------------------------------------------------------

export function useSimulation(): SimulationContextValue {
  const ctx = useContext(SimulationContext);
  if (!ctx) {
    throw new Error("useSimulation must be used within <SimulationProvider>");
  }
  return ctx;
}
