/**
 * The replay provider: a simulation's state, actions and records, read from a
 * replay package through a ReplaySource, tick by tick. It fills the same
 * context as the live provider, so every fishbowl component serves both.
 *
 * Nothing of a later tick stands in for the one shown, and nothing is read
 * from the package before a view asks for it, beyond the next tick's files
 * while the current one is shown.
 */

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AgentDetailResponse,
  BusEventSchema,
  CollectiveRuleSchema,
  InteractionListResponse,
  Position,
  RuleListResponse,
  WorldStateResponse,
} from "../types";
import { type FeedEvent, SimulationContext, type SimulationContextValue, feedEventOf } from "../simulation/context";
import { foldFeed, type Upkeep, UPKEEP_LINES } from "../simulation/upkeep";
import { type FeedFilter, type Panel, SPEED_RANGE } from "../replay/params";
import type { BottomPanel } from "../simulation/context";
import { type RawChronicleEntry, type RawWorld, ReplayLoadError } from "../replay/manifest";
import type { ReplaySource } from "../replay/source";
import { agentDetail, chronicleOf, snapshotToWorldState } from "../replay/convert";

export interface ReplayInitial {
  /** The tick to show first; the last tick where not said. */
  tick?: number;
  agent?: number | null;
  structure?: Position | null;
  panel?: Panel;
  autoplay?: boolean;
  /** Ticks a second, within SPEED_RANGE. */
  speed?: number;
}

/** What a page needs to keep its address current. */
export interface ReplayView {
  tick: number | null;
  agent: number | null;
  structure: Position | null;
  panel?: Panel;
  filter?: FeedFilter;
  speed?: number;
}

export interface ReplayProviderProps {
  source: ReplaySource;
  initial?: ReplayInitial;
  onViewChange?: (view: ReplayView) => void;
  children: ReactNode;
}

const MAX_FEED = 200;
/** How many ticks' events a seek gathers for the feed. */
const FEED_TICKS = 10;

const clampSpeed = (speed: number): number =>
  Number.isFinite(speed) ? Math.min(SPEED_RANGE[1], Math.max(SPEED_RANGE[0], speed)) : 1;

const asProblem = (error: unknown): ReplayLoadError | null =>
  error instanceof ReplayLoadError ? error : new ReplayLoadError("network", "the replay", "it could not be read");

export function ReplayProvider({ source, initial = {}, onViewChange, children }: ReplayProviderProps) {
  const min = source.ticks.min;
  const max = source.ticks.max;
  const clamp = useCallback((tick: number) => Math.max(min, Math.min(max, tick)), [min, max]);

  const [worldState, setWorldState] = useState<WorldStateResponse | null>(null);
  const [prevWorldState, setPrevWorldState] = useState<WorldStateResponse | null>(null);
  const worldRef = useRef<WorldStateResponse | null>(null);
  // Counts the worlds shown, so that one shown again is a new one to the play's timer
  const [shown, setShown] = useState(0);
  const [selectedAgentId, setSelectedAgentId] = useState<number | null>(initial.agent ?? null);
  const [selectedTile, setSelectedTile] = useState<Position | null>(initial.structure ?? null);
  const [panel, setPanel] = useState<BottomPanel>((initial.panel ?? "spotlight") as BottomPanel);
  const selectionRef = useRef<{ agent: number | null; structure: Position | null }>({
    agent: initial.agent ?? null,
    structure: initial.structure ?? null,
  });
  const [feedEvents, setFeedEvents] = useState<FeedEvent[]>([]);
  // Structures' upkeep per tick, counted from the events the feed does not list
  const [upkeep, setUpkeep] = useState<Upkeep[]>([]);
  const [playing, setPlaying] = useState(initial.autoplay ?? false);
  // Read when a tick lands, not when the timer was armed: a pause during a load holds it
  const playingRef = useRef(playing);
  playingRef.current = playing;
  const [speed, setSpeedState] = useState(clampSpeed(initial.speed ?? 1));
  const [readProblem, setReadProblem] = useState<ReplayLoadError | null>(null);
  const [chronicleProblem, setChronicleProblem] = useState<ReplayLoadError | null>(null);
  const [chronicle, setChronicle] = useState<RawChronicleEntry[]>([]);

  const startTick = clamp(initial.tick ?? max);
  const currentTickRef = useRef<number>(startTick);
  // Counts seeks, so that overlapping loads resolve in the order they were
  // made: the latest seek wins, and a seek made while playback is loading a
  // tick is not undone by that tick arriving late
  const seekSeqRef = useRef(0);
  const converted = useRef(new Map<number, WorldStateResponse>());
  const rulesByTick = useRef(new Map<number, CollectiveRuleSchema[]>());
  const onViewChangeRef = useRef(onViewChange);
  onViewChangeRef.current = onViewChange;

  const currentTick = worldState?.tick ?? startTick;

  const report = useCallback((extra: { panel?: Panel; speed?: number } = {}) => {
    onViewChangeRef.current?.({
      tick: currentTickRef.current,
      agent: selectionRef.current.agent,
      structure: selectionRef.current.structure,
      ...extra,
    });
  }, []);

  // ----- the chronicle, once -----------------------------------------------
  useEffect(() => {
    let stale = false;
    source
      .chronicle()
      .then((entries) => {
        if (!stale) setChronicle(entries);
      })
      .catch((error: unknown) => {
        if (!stale) setChronicleProblem(asProblem(error));
      });
    return () => {
      stale = true;
    };
  }, [source]);

  // ----- a tick's world --------------------------------------------------------
  const loadTick = useCallback(
    async (tick: number): Promise<WorldStateResponse> => {
      const cached = converted.current.get(tick);
      if (cached) return cached;
      const raw: RawWorld = await source.world(tick);
      rulesByTick.current.set(tick, Array.isArray(raw.collective_rules) ? (raw.collective_rules as CollectiveRuleSchema[]) : []);
      const ws = snapshotToWorldState(raw);
      converted.current.set(tick, ws);
      return ws;
    },
    [source],
  );

  /** Show a tick's world as the current one; everything else about the view is left as it is. */
  const show = useCallback(
    (ws: WorldStateResponse) => {
      setPrevWorldState(worldRef.current);
      worldRef.current = ws;
      setWorldState(ws);
      currentTickRef.current = ws.tick;
      setShown((n) => n + 1);
      setReadProblem(null);
      report();
    },
    [report],
  );

  const eventsOf = useCallback(
    async (tick: number): Promise<FeedEvent[]> => {
      const events = await source.events(tick);
      // An event's id says which tick and which place in it: the same event has
      // the same id however often a seek rebuilds the feed, so what has been
      // seen can be told from what is new
      return events.map((e, i) => feedEventOf(e as unknown as BusEventSchema, `rf-${tick}-${i}`));
    },
    [source],
  );

  // The events of the ticks up to one, gathered together for the feed
  const eventsUpTo = useCallback(
    async (tick: number): Promise<FeedEvent[]> => {
      const from = Math.max(min, tick - FEED_TICKS + 1);
      const byTick = await Promise.all(Array.from({ length: tick - from + 1 }, (_, i) => eventsOf(from + i)));
      return byTick.flat();
    },
    [eventsOf, min],
  );

  // ----- seeking ---------------------------------------------------------------
  const seekToTick = useCallback(
    async (tick: number) => {
      const target = clamp(tick);
      const seq = ++seekSeqRef.current;
      try {
        const ws = await loadTick(target);
        // A newer seek has superseded this one
        if (seq !== seekSeqRef.current) return;
        show(ws);
        source.prefetch(target + 1);
        // Upkeep is counted per tick and the bookends left out: the feed's lines are all to be read
        const { kept, upkeep: taken } = foldFeed(await eventsUpTo(target));
        if (seq !== seekSeqRef.current) return;
        const shown = kept.slice(-MAX_FEED);
        setFeedEvents(shown);
        setUpkeep(taken.filter((line) => shown.some((ev) => ev.tick === line.tick)));
      } catch (error) {
        // A tick that cannot be read leaves the view where it is, stops the play, and says so
        if (seq === seekSeqRef.current) {
          setReadProblem(asProblem(error));
          setPlaying(false);
        }
      }
    },
    [clamp, loadTick, show, source, eventsUpTo],
  );

  // The first tick
  useEffect(() => {
    void seekToTick(startTick);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source]);

  // ----- playing: the next tick is asked for once the current one has been shown whole --
  // The timer is armed by a world being shown, never before the first one is,
  // and re-armed by each world since, whatever tick it is: a seek that lands
  // on the tick already shown carries the play on too
  useEffect(() => {
    if (!playing || !worldState) return;
    const next = currentTickRef.current + 1;
    if (next > max) {
      setPlaying(false);
      return;
    }
    const seq = seekSeqRef.current;
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const ws = await loadTick(next);
          if (!playingRef.current || seq !== seekSeqRef.current || currentTickRef.current !== next - 1) return;
          show(ws);
          source.prefetch(next + 1);
          const { kept, upkeep: taken } = foldFeed(await eventsOf(next));
          if (seq !== seekSeqRef.current) return;
          if (kept.length > 0 || taken.length > 0) {
            setFeedEvents((prev) => [...prev, ...kept].slice(-MAX_FEED));
            // The tick's line, in place of any older line for the tick; no more lines than a feed can show
            setUpkeep((prev) => [...prev.filter((line) => line.tick !== next), ...taken].slice(-UPKEEP_LINES));
          }
        } catch (error) {
          // A tick that cannot be read stops the play, and says so
          if (seq === seekSeqRef.current) {
            setReadProblem(asProblem(error));
            setPlaying(false);
          }
        }
      })();
    }, 1000 / speed);
    return () => clearTimeout(timer);
  }, [playing, speed, worldState, shown, max, loadTick, show, source, eventsOf]);

  // ----- public actions --------------------------------------------------------
  // One selection at a time: an agent, or a tile while no agent is selected
  const selectAgent = useCallback(
    (id: number | null) => {
      setSelectedAgentId(id);
      if (id != null) {
        setSelectedTile(null);
        selectionRef.current = { agent: id, structure: null };
      } else {
        selectionRef.current = { ...selectionRef.current, agent: null };
      }
      report();
    },
    [report],
  );

  const selectTile = useCallback(
    (pos: Position | null) => {
      setSelectedTile(pos);
      if (pos != null) {
        setSelectedAgentId(null);
        selectionRef.current = { agent: null, structure: pos };
      } else {
        selectionRef.current = { ...selectionRef.current, structure: null };
      }
      report();
    },
    [report],
  );

  const goLive = useCallback(() => {
    // In replay mode, "go live" means jump to the end and start playing
    void seekToTick(max);
    setPlaying(true);
  }, [seekToTick, max]);

  const togglePlayPause = useCallback(() => setPlaying((p) => !p), []);
  const selectPanel = useCallback(
    (next: BottomPanel) => {
      setPanel(next);
      report({ panel: next as Panel });
    },
    [report],
  );
  const setSpeed = useCallback(
    (value: number) => {
      const speed = clampSpeed(value);
      setSpeedState(speed);
      report({ speed });
    },
    [report],
  );

  // ----- what the inspector reads from the package ------------------------------
  // The inspector's reads. Null is an absence (the agent is not alive at the
  // tick shown, or never spoke); a file that cannot be read is rejected, and
  // said, so that a failure is never taken for an absence
  const readFailing = async <T,>(read: () => Promise<T>): Promise<T> => {
    try {
      return await read();
    } catch (error) {
      // Said once: the same failure, read again, is not news, and a provider that
      // re-rendered on it would be asked again, without end
      const problem = asProblem(error);
      if (problem) setReadProblem((prev) => (prev?.message === problem.message ? prev : problem));
      throw error;
    }
  };

  const loadAgentDetail = useCallback(
    async (id: number): Promise<AgentDetailResponse | null> => {
      const tick = currentTickRef.current;
      const range = source.agentTicks(id);
      // Not alive at the tick shown: nothing stands in from another tick
      if (range && (tick < range.first || tick > range.last)) return null;
      const whole = await readFailing(() => source.agent(id, tick));
      return whole ? agentDetail(whole) : null;
    },
    [source],
  );

  const loadInteractions = useCallback(
    async (id: number, partnerId?: number): Promise<InteractionListResponse | null> => {
      const tick = currentTickRef.current;
      const messages = await readFailing(() => source.conversations(id));
      // Only what was said up to the tick shown, and, where a partner is asked for, with them
      const exchanged = messages.filter(
        (m) => typeof m.tick === "number" && m.tick <= tick && (partnerId === undefined || m.sender_id === partnerId || m.receiver_id === partnerId),
      );
      return { agent_id: id, messages: exchanged as InteractionListResponse["messages"] };
    },
    [source],
  );

  const rulesProvider = useCallback(
    (tick: number): RuleListResponse | null => {
      const rules = rulesByTick.current.get(tick);
      return rules ? { rules, total: rules.length, established_count: rules.filter((r) => r.established).length } : null;
    },
    [],
  );

  const { milestones, narratives } = useMemo(() => chronicleOf(chronicle, currentTick), [chronicle, currentTick]);

  // ----- context value ----------------------------------------------------------
  const value: SimulationContextValue = {
    worldState,
    prevWorldState,
    selectedAgentId,
    selectAgent,
    selectedTile,
    selectTile,
    isLive: false, // replay is never "live"
    currentTick,
    firstTick: min,
    latestTick: max,
    seekToTick,
    goLive,
    connectionStatus: "connected", // always "connected" in replay
    feedEvents,
    upkeep,
    tickInterval: 1000 / speed,
    speed,
    setSpeed,
    playing,
    togglePlayPause,
    rulesProvider,
    ruleThreshold: source.ruleThreshold ?? undefined,
    milestones,
    narratives,
    loadAgentDetail,
    loadInteractions,
    panel,
    selectPanel,
    replayInfo: source.info,
    // The latest failure to read is said first; one that failed at open stays behind it
    problem: readProblem ?? chronicleProblem,
  };

  return <SimulationContext.Provider value={value}>{children}</SimulationContext.Provider>;
}
