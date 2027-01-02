/**
 * The live simulation provider: the current state from the API, kept current
 * by the socket's events, and the chronicle, the rules, an agent's record and
 * its interactions from the API as the components once fetched them. It is
 * the only place on the fishbowl that imports the live client.
 */

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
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
import { BusEventType } from "../types";
import {
  fetchAgent,
  fetchAgentInteractions,
  fetchConfig,
  fetchHistoryState,
  fetchMilestones,
  fetchNarratives,
  fetchRules,
  fetchState,
} from "../api/client";
import { useWebSocket, type ConnectionStatus } from "../api/websocket";
import { type BottomPanel, type FeedEvent, feedEventOf, SimulationContext, type SimulationContextValue } from "./context";
import { addTaking, isBookend, isUpkeep, type Upkeep } from "./upkeep";

/** How often, at most, the live view refetches the state while events arrive. */
const LIVE_REFRESH_MS = 1000;

/** How long a move takes to animate in live mode, however long a tick is. */
const LIVE_GLIDE_MS = 700;

const MAX_FEED = 200;

export function SimulationProvider({ children }: { children: ReactNode }) {
  // ----- core state --------------------------------------------------------
  const [worldState, setWorldState] = useState<WorldStateResponse | null>(null);
  const [prevWorldState, setPrevWorldState] = useState<WorldStateResponse | null>(null);
  const [selectedAgentId, setSelectedAgentId] = useState<number | null>(null);
  const [selectedTile, setSelectedTile] = useState<Position | null>(null);
  const [panel, setPanel] = useState<BottomPanel>("spotlight");
  const [isLive, setIsLive] = useState(true);
  const [feedEvents, setFeedEvents] = useState<FeedEvent[]>([]);
  // Structures' upkeep per tick, counted as its events arrive instead of being listed
  const [upkeep, setUpkeep] = useState<Upkeep[]>([]);
  const latestTickRef = useRef(0);
  const [latestTick, setLatestTick] = useState(0);
  const currentTick = worldState?.tick ?? 0;
  // Read when a response lands, not when it was requested
  const isLiveRef = useRef(isLive);
  isLiveRef.current = isLive;
  // Counts seeks and returns to live, so a late response cannot undo a newer one
  const viewSeqRef = useRef(0);
  const feedCounterRef = useRef(0);

  // Estimated tick interval (default 5s, refined from observation)
  const [tickInterval, setTickInterval] = useState(5000);
  const lastTickTimeRef = useRef<number>(0);

  // ----- chronicle, rules and configuration, as the components once fetched them
  const [milestones, setMilestones] = useState<MilestoneSchema[]>([]);
  const [narratives, setNarratives] = useState<NarrativeSchema[]>([]);
  const [rules, setRules] = useState<RuleListResponse | null>(null);
  const [rulesFailed, setRulesFailed] = useState(false);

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
    fetchMilestones()
      .then((res) => setMilestones(res.milestones))
      .catch(() => {});
    fetchNarratives()
      .then((res) => setNarratives(res.narratives))
      .catch(() => {});
    fetchRules()
      .then((res) => {
        setRules(res);
        setRulesFailed(false);
      })
      .catch(() => setRulesFailed(true));
  }, []);

  // The configuration says what share establishes a rule and whether rules
  // are part of this world at all
  const [config, setConfig] = useState<{ threshold?: number; enabled?: boolean }>({});
  useEffect(() => {
    fetchConfig()
      .then((c) => setConfig({ threshold: c.rule_establishment_threshold, enabled: c.enable_collective_rules }))
      .catch(() => {});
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

  // The chronicle grows as the run goes, and the rules change with votes
  const refreshChronicle = useCallback(() => {
    fetchMilestones()
      .then((res) => setMilestones(res.milestones))
      .catch(() => {});
    fetchNarratives()
      .then((res) => setNarratives(res.narratives))
      .catch(() => {});
  }, []);

  // ----- WebSocket event handler -------------------------------------------
  const onEvent = useCallback(
    (event: BusEventSchema) => {
      // Always accumulate feed events (even in historical mode, for context)
      if (isLive) {
        if (isUpkeep(event.type)) {
          // Counted for its tick, not listed: one line where hundreds would be
          setUpkeep((prev) => addTaking(prev, event.tick, event.data?.resource_type));
        } else if (isBookend(event.type)) {
          // The engine's bookkeeping, which the feed does not list
        } else {
          const feedEvent: FeedEvent = feedEventOf(event, `fe-${++feedCounterRef.current}`);
          setFeedEvents((prev) => {
            const next = [...prev, feedEvent];
            return next.length > MAX_FEED ? next.slice(next.length - MAX_FEED) : next;
          });
        }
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
        refreshChronicle();
        fetchRules()
          .then((res) => {
            setRules(res);
            setRulesFailed(false);
          })
          .catch(() => setRulesFailed(true));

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
    [isLive, refreshLiveState, refreshSoon, refreshChronicle],
  );

  const { status: connectionStatus } = useWebSocket({ onEvent, enabled: true });

  // A vote changes the standing of a rule, and ignoring one emits no event
  // of its own beyond the action
  const lastVoteEventId = (() => {
    for (let i = feedEvents.length - 1; i >= 0; i--) {
      const ev = feedEvents[i];
      if (
        ev.type === BusEventType.RULE_PROPOSED ||
        ev.type === BusEventType.RULE_ACCEPTED ||
        ev.type === BusEventType.RULE_ESTABLISHED ||
        (ev.type === BusEventType.ACTION_TAKEN &&
          (ev.data.action === "accept_rule" || ev.data.action === "ignore_rule"))
      ) {
        return ev.feedId;
      }
    }
    return null;
  })();
  useEffect(() => {
    if (lastVoteEventId === null) return;
    let stale = false;
    fetchRules()
      .then((res) => {
        if (stale) return;
        setRules(res);
        setRulesFailed(false);
      })
      .catch(() => {
        if (!stale) setRulesFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [lastVoteEventId]);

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

  // ----- what the components read from the API -----------------------------
  // A failed read rejects, and the component keeps what it had; null is an absence
  const loadAgentDetail = useCallback((id: number): Promise<AgentDetailResponse | null> => fetchAgent(id), []);

  const loadInteractions = useCallback(
    (id: number, partnerId?: number): Promise<InteractionListResponse | null> => fetchAgentInteractions(id, partnerId),
    [],
  );

  // ----- context value -----------------------------------------------------
  const rulesProvider = useCallback(() => rules, [rules]);
  const value: SimulationContextValue = {
    worldState,
    prevWorldState,
    selectedAgentId,
    selectAgent,
    selectedTile,
    selectTile,
    isLive,
    currentTick,
    firstTick: 0,
    latestTick,
    seekToTick,
    goLive,
    connectionStatus,
    feedEvents,
    upkeep,
    // A move takes less than a second to animate, however long a tick is
    tickInterval: isLive ? Math.min(tickInterval, LIVE_GLIDE_MS) : tickInterval,
    rulesProvider,
    rulesFailed,
    ruleThreshold: config.threshold,
    rulesEnabled: config.enabled,
    milestones,
    narratives,
    loadAgentDetail,
    loadInteractions,
    problem: null,
    panel,
    selectPanel: setPanel,
  };

  return <SimulationContext.Provider value={value}>{children}</SimulationContext.Provider>;
}
