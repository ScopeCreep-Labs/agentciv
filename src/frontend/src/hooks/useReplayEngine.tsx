/**
 * Replay engine — provides the same SimulationContextValue interface
 * as the live SimulationProvider, but powered by pre-recorded static
 * JSON data instead of a WebSocket + REST API.
 *
 * To a consumer component, there is zero difference between live and replay.
 * Agents glide, events appear in the feed, the inspector works, the
 * timeline scrubs. The only visible difference is the status indicator
 * shows "Replay · tick N/M" instead of "Connected".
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
  AgentSummary,
  AgentDetailResponse,
  ActionSchema,
  TileSchema,
  StatsResponse,
  BusEventSchema,
  Position,
  RuleListResponse,
} from "../types";
import type { ConnectionStatus } from "../api/websocket";
import { SimulationContext, type SimulationContextValue, type FeedEvent } from "./useSimulation";

// ---------------------------------------------------------------------------
// Replay metadata (loaded from /replay_data/metadata.json)
// ---------------------------------------------------------------------------

interface ChunkIndex {
  name: string;
  start_tick: number;
  end_tick: number;
  file: string;
}

interface ReplayMetadata {
  name: string;
  min_tick: number;
  max_tick: number;
  total_ticks: number;
  agent_count: number;
  grid_width: number;
  grid_height: number;
  chunk_size: number;
  snapshot_chunks: ChunkIndex[];
  event_chunks: ChunkIndex[];
}

// ---------------------------------------------------------------------------
// Raw snapshot → WorldStateResponse transformer
// ---------------------------------------------------------------------------

const DEGRADATION_THRESHOLD = 0.3; // matches Capabilities.DEGRADATION_THRESHOLD

/** Transform a raw per-tick snapshot (backend format) into WorldStateResponse. */
function snapshotToWorldState(raw: Record<string, unknown>): WorldStateResponse {
  const tick = raw.tick as number;
  const gw = raw.grid_width as number;
  const gh = raw.grid_height as number;

  // Tiles stay as the backend sends them: one array per column, so tiles[x][y]
  // is the tile at (x, y). The canvas reads them the same way.
  const rawTiles = raw.tiles as TileSchema[][];
  const tiles: TileSchema[][] = rawTiles;

  // Agents: dict keyed by string id → array of AgentSummary
  const rawAgents = raw.agents as Record<string, Record<string, unknown>>;
  const agents: AgentSummary[] = [];

  for (const agent of Object.values(rawAgents)) {
    const pos = agent.position as { x: number; y: number };
    const caps = agent.capabilities as {
      perception_range: number;
      base_perception_range: number;
      movement_speed: number;
      base_movement_speed: number;
      memory_capacity: number;
      base_memory_capacity: number;
    };
    const needs = agent.needs as { levels: Record<string, number> };
    const inventory = (agent.inventory as string[]) || [];
    const currentAction = agent.current_action as { type: string } | null;

    // Compute degradation_ratio
    const minPerc = 1;
    const basePerc = caps.base_perception_range || 5;
    const totalRange = basePerc - minPerc;
    const currentLoss = basePerc - caps.perception_range;
    const degradation = totalRange > 0
      ? Math.min(1, Math.max(0, currentLoss / totalRange))
      : 0;

    // needs_critical: any level below threshold
    const needsCritical = Object.values(needs.levels).some(
      (v) => v < DEGRADATION_THRESHOLD,
    );

    agents.push({
      id: agent.id as number,
      position: { x: pos.x, y: pos.y },
      wellbeing: (agent.wellbeing as number) ?? 0.5,
      curiosity: (agent.curiosity as number) ?? 0.5,
      degradation_ratio: degradation,
      specialisations: (agent.specialisations as string[]) || [],
      goals: (agent.goals as string[]) || [],
      age: (agent.age as number) ?? 0,
      current_action_type: currentAction?.type ?? null,
      inventory_count: inventory.length,
      needs_critical: needsCritical,
      name: (agent.name as string | null) ?? null,
    });
  }

  // Compute stats
  let totalStructures = 0;
  let totalInnovations = 0;
  for (const col of rawTiles) {
    for (const tile of col) {
      totalStructures += tile.structures.length;
      for (const s of tile.structures) {
        if (s.custom_name) totalInnovations++;
      }
    }
  }

  const recipes = (raw.discovered_recipes as unknown[]) || [];
  const rules = (raw.collective_rules as Array<{ established?: boolean }>) || [];
  const establishedRules = rules.filter((r) => r.established).length;
  const specialisedAgents = agents.filter((a) => a.specialisations.length > 0).length;

  const stats: StatsResponse = {
    current_tick: tick,
    total_agents: agents.length,
    total_structures: totalStructures,
    total_innovations: totalInnovations,
    total_compositions: 0,
    total_recipes: recipes.length,
    total_rules: rules.length,
    established_rules: establishedRules,
    total_milestones: 0,
    total_specialised_agents: specialisedAgents,
    uptime_ticks: tick,
  };

  return { tick, grid_width: gw, grid_height: gh, tiles, agents, stats };
}

// ---------------------------------------------------------------------------
// Chunk cache
// ---------------------------------------------------------------------------

type SnapshotChunk = Record<string, Record<string, unknown>>; // tick → raw snapshot
type EventChunk = BusEventSchema[];

// One load per chunk: the promise is cached as soon as it starts, so the
// several ticks of one chunk that a seek asks for share a single request
const snapshotCache = new Map<string, Promise<SnapshotChunk>>();
const eventCache = new Map<string, Promise<EventChunk>>();

function loadChunk<T>(
  cache: Map<string, Promise<T>>,
  chunk: ChunkIndex,
  kind: string,
): Promise<T> {
  const inFlight = cache.get(chunk.name);
  if (inFlight) return inFlight;

  const request = fetch(`/replay_data/${chunk.file}`).then(async (res) => {
    if (!res.ok) {
      throw new Error(`The ${kind} chunk ${chunk.file} could not be loaded (${res.status}).`);
    }
    return (await res.json()) as T;
  });
  cache.set(chunk.name, request);
  // A failed load is not kept, so that a later seek can try again
  request.catch(() => cache.delete(chunk.name));
  return request;
}

function loadSnapshotChunk(chunk: ChunkIndex): Promise<SnapshotChunk> {
  return loadChunk(snapshotCache, chunk, "snapshot");
}

function loadEventChunk(chunk: ChunkIndex): Promise<EventChunk> {
  return loadChunk(eventCache, chunk, "event");
}

function findChunk(tick: number, chunks: ChunkIndex[]): ChunkIndex | null {
  return chunks.find((c) => tick >= c.start_tick && tick <= c.end_tick) ?? null;
}

// ---------------------------------------------------------------------------
// Provider
// ---------------------------------------------------------------------------

const MAX_FEED = 200;
let replayFeedCounter = 0;

export function ReplayProvider({ children }: { children: ReactNode }) {
  const [metadata, setMetadata] = useState<ReplayMetadata | null>(null);
  const [worldState, setWorldState] = useState<WorldStateResponse | null>(null);
  const [prevWorldState, setPrevWorldState] = useState<WorldStateResponse | null>(null);
  const [selectedAgentId, setSelectedAgentId] = useState<number | null>(null);
  const [selectedTile, setSelectedTile] = useState<Position | null>(null);
  const [feedEvents, setFeedEvents] = useState<FeedEvent[]>([]);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(1); // ticks per second
  const currentTickRef = useRef(0);
  const playIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const currentTick = worldState?.tick ?? 0;
  const latestTick = metadata?.max_tick ?? 0;

  // Converted snapshot cache (avoid re-transforming)
  const convertedCache = useRef(new Map<number, WorldStateResponse>());

  // Raw agents for the tick on show (used by agentDetailProvider)
  const rawAgentsRef = useRef<Record<string, Record<string, unknown>>>({});
  // Raw agents by tick, so the ones on show are the ones of the tick that was
  // applied last, even when other ticks finished loading after it
  const rawAgentsByTick = useRef(
    new Map<number, Record<string, Record<string, unknown>>>(),
  );
  // The rules as they stood at each tick that has been loaded (for rulesProvider)
  const rawRulesByTick = useRef(new Map<number, RuleListResponse["rules"]>());

  // ----- Load metadata on mount -----------------------------------------------
  useEffect(() => {
    fetch("/replay_data/metadata.json")
      .then((r) => r.json())
      .then((m: ReplayMetadata) => {
        setMetadata(m);
        // Load the first tick
        loadTick(m.min_tick, m).then((ws) => {
          if (ws) {
            setWorldState(ws);
            setPrevWorldState(ws);
            currentTickRef.current = m.min_tick;
          }
        });
      })
      .catch((err) => {
        console.error("Failed to load replay metadata:", err);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ----- Load a specific tick's world state -----------------------------------
  const loadTick = useCallback(
    async (
      tick: number,
      meta: ReplayMetadata | null,
    ): Promise<WorldStateResponse | null> => {
      const m = meta ?? metadata;
      if (!m) return null;

      // Check converted cache
      const cached = convertedCache.current.get(tick);
      if (cached) return cached;

      const chunk = findChunk(tick, m.snapshot_chunks);
      if (!chunk) return null;

      const data = await loadSnapshotChunk(chunk);
      const raw = data[String(tick)];
      if (!raw) return null;

      // Store raw agents for agentDetailProvider
      const rawAgents = raw.agents as Record<string, Record<string, unknown>>;
      if (rawAgents) {
        rawAgentsRef.current = rawAgents;
        rawAgentsByTick.current.set(tick, rawAgents);
      }
      const rawRules = raw.collective_rules as RuleListResponse["rules"] | undefined;
      if (rawRules) rawRulesByTick.current.set(tick, rawRules);

      const ws = snapshotToWorldState(raw);
      convertedCache.current.set(tick, ws);

      // Keep cache bounded (last 200 ticks)
      if (convertedCache.current.size > 200) {
        const oldest = convertedCache.current.keys().next().value;
        if (oldest !== undefined) convertedCache.current.delete(oldest);
      }

      return ws;
    },
    [metadata],
  );

  // ----- Load events for a tick -----------------------------------------------
  const loadEventsForTick = useCallback(
    async (tick: number): Promise<BusEventSchema[]> => {
      if (!metadata) return [];
      const chunk = findChunk(tick, metadata.event_chunks);
      if (!chunk) return [];
      const events = await loadEventChunk(chunk);
      return events.filter((e) => e.tick === tick);
    },
    [metadata],
  );

  // Counts seeks, so that overlapping loads resolve in the order they were
  // made: the latest seek wins, and a seek made while autoplay is loading a
  // tick is not undone by that tick arriving late
  const seekSeqRef = useRef(0);

  const applyRawAgents = useCallback((tick: number) => {
    const raw = rawAgentsByTick.current.get(tick);
    if (raw) rawAgentsRef.current = raw;
  }, []);

  // ----- Rules provider (the rules as they stood at a tick) -------------------
  const rulesProvider = useCallback(
    (tick: number): RuleListResponse | null => {
      const rules = rawRulesByTick.current.get(tick);
      if (!rules) return null;
      return {
        rules,
        total: rules.length,
        established_count: rules.filter((r) => r.established).length,
      };
    },
    [],
  );

  // ----- Advance to next tick -------------------------------------------------
  const advanceTick = useCallback(async () => {
    if (!metadata) return;
    const from = currentTickRef.current;
    const nextTick = from + 1;
    if (nextTick > metadata.max_tick) {
      // Reached the end — stop playing
      setPlaying(false);
      return;
    }
    const seq = seekSeqRef.current;

    try {
      const ws = await loadTick(nextTick, null);
      // A seek made while this tick was loading decides the view instead
      if (!ws || currentTickRef.current !== from) return;

      // Update world state with animation support
      setWorldState((prev) => {
        setPrevWorldState(prev);
        return ws;
      });
      currentTickRef.current = nextTick;
      applyRawAgents(nextTick);

      // Add events for this tick to the feed
      const tickEvents = await loadEventsForTick(nextTick);
      if (seq !== seekSeqRef.current) return;
      if (tickEvents.length > 0) {
        const feedItems: FeedEvent[] = tickEvents.map((e) => ({
          ...e,
          feedId: `rf-${++replayFeedCounter}`,
        }));
        setFeedEvents((prev) => {
          const next = [...prev, ...feedItems];
          return next.length > MAX_FEED ? next.slice(next.length - MAX_FEED) : next;
        });
      }
    } catch {
      // A chunk that cannot be loaded leaves the view where it is
    }
  }, [metadata, loadTick, loadEventsForTick, applyRawAgents]);

  // ----- Auto-play timer ------------------------------------------------------
  useEffect(() => {
    if (playIntervalRef.current) {
      clearInterval(playIntervalRef.current);
      playIntervalRef.current = null;
    }

    if (playing && metadata) {
      const ms = Math.max(100, 1000 / speed);
      playIntervalRef.current = setInterval(() => {
        advanceTick();
      }, ms);
    }

    return () => {
      if (playIntervalRef.current) {
        clearInterval(playIntervalRef.current);
      }
    };
  }, [playing, speed, metadata, advanceTick]);

  // ----- Public actions -------------------------------------------------------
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
    async (tick: number) => {
      if (!metadata) return;
      const seq = ++seekSeqRef.current;
      const clamped = Math.max(metadata.min_tick, Math.min(metadata.max_tick, tick));

      try {
        const ws = await loadTick(clamped, null);
        // A newer seek, or a return to the end, has superseded this one
        if (!ws || seq !== seekSeqRef.current) return;

        setWorldState((prev) => {
          setPrevWorldState(prev);
          return ws;
        });
        currentTickRef.current = clamped;
        applyRawAgents(clamped);

        // Load events up to this tick (last ~50 events for context)
        const events: BusEventSchema[] = [];
        const startTick = Math.max(metadata.min_tick, clamped - 10);
        for (let t = startTick; t <= clamped; t++) {
          const tickEvents = await loadEventsForTick(t);
          events.push(...tickEvents);
        }
        if (seq !== seekSeqRef.current) return;
        const feedItems: FeedEvent[] = events.slice(-MAX_FEED).map((e) => ({
          ...e,
          feedId: `rf-${++replayFeedCounter}`,
        }));
        setFeedEvents(feedItems);
      } catch {
        // A chunk that cannot be loaded leaves the view where it is
      }
    },
    [metadata, loadTick, loadEventsForTick, applyRawAgents],
  );

  const goLive = useCallback(() => {
    // In replay mode, "go live" means jump to the end and start playing
    if (!metadata) return;
    seekToTick(metadata.max_tick);
    setPlaying(true);
  }, [metadata, seekToTick]);

  // ----- Agent detail provider (converts raw snapshot agent → AgentDetailResponse) --
  const agentDetailProvider = useCallback(
    (id: number): AgentDetailResponse | null => {
      const rawAgents = rawAgentsRef.current;
      const agent = rawAgents[String(id)];
      if (!agent) return null;

      const pos = agent.position as { x: number; y: number };
      const caps = agent.capabilities as {
        perception_range: number;
        base_perception_range: number;
        movement_speed: number;
        base_movement_speed: number;
        memory_capacity: number;
        base_memory_capacity: number;
      };
      const needs = agent.needs as { levels: Record<string, number> };
      const inventory = (agent.inventory as string[]) || [];
      const currentAction = agent.current_action as Record<string, unknown> | null;
      const memories = (agent.memories as Array<{
        tick: number;
        summary: string;
        importance: number;
        access_count: number;
      }>) || [];

      // Compute degradation_ratio (same logic as snapshotToWorldState)
      const minPerc = 1;
      const basePerc = caps.base_perception_range || 5;
      const totalRange = basePerc - minPerc;
      const currentLoss = basePerc - caps.perception_range;
      const degradation = totalRange > 0
        ? Math.min(1, Math.max(0, currentLoss / totalRange))
        : 0;

      const needsCritical = Object.values(needs.levels).some(
        (v) => v < DEGRADATION_THRESHOLD,
      );

      // Build ActionSchema from raw current_action
      let actionSchema: ActionSchema | null = null;
      if (currentAction) {
        const field = (name: string) => currentAction[name] ?? null;
        actionSchema = {
          type: (currentAction.type as string) ?? "idle",
          direction: field("direction") as [number, number] | null,
          resource_type: field("resource_type") as string | null,
          message: field("message") as string | null,
          target_agent_id: field("target_agent_id") as number | null,
          goal: field("goal") as string | null,
          plan_steps: field("plan_steps") as string[] | null,
          structure_type: field("structure_type") as string | null,
          marker_message: field("marker_message") as string | null,
          compose_targets: field("compose_targets") as string[] | null,
          innovation_description: field("innovation_description") as string | null,
          rule_text: field("rule_text") as string | null,
          rule_id: field("rule_id") as number | null,
          reasoning: (currentAction.reasoning as string) ?? "",
          problem: field("problem") as string | null,
        };
      }

      return {
        id: agent.id as number,
        position: { x: pos.x, y: pos.y },
        wellbeing: (agent.wellbeing as number) ?? 0.5,
        curiosity: (agent.curiosity as number) ?? 0.5,
        degradation_ratio: degradation,
        specialisations: (agent.specialisations as string[]) || [],
        goals: (agent.goals as string[]) || [],
        age: (agent.age as number) ?? 0,
        current_action_type: actionSchema?.type ?? null,
        inventory_count: inventory.length,
        needs_critical: needsCritical,
        name: (agent.name as string | null) ?? null,
        needs: { levels: needs.levels },
        capabilities: {
          perception_range: caps.perception_range,
          movement_speed: caps.movement_speed,
          memory_capacity: caps.memory_capacity,
          base_perception_range: caps.base_perception_range,
          base_movement_speed: caps.base_movement_speed,
          base_memory_capacity: caps.base_memory_capacity,
          degradation_ratio: degradation,
        },
        memories,
        plan: (agent.plan as string[]) || [],
        inventory,
        activity_counts: (agent.activity_counts as Record<string, number>) || {},
        known_recipes: (agent.known_recipes as string[]) || [],
        relationships: (() => {
          const rawRels = agent.relationships as Record<string, {
            interaction_count: number;
            positive_count: number;
            negative_count: number;
            last_interaction_tick: number;
            is_bonded: boolean;
          }> | undefined;
          if (!rawRels) return [];
          return Object.entries(rawRels).map(([aid, rel]) => ({
            agent_id: Number(aid),
            interaction_count: rel.interaction_count ?? 0,
            positive_count: rel.positive_count ?? 0,
            negative_count: rel.negative_count ?? 0,
            last_interaction_tick: rel.last_interaction_tick ?? 0,
            is_bonded: rel.is_bonded ?? false,
          }));
        })(),
        current_action: actionSchema,
        alive_since_tick: (agent.alive_since_tick as number) ?? 0,
      };
    },
    [],
  );

  // ----- Play/pause toggle ----------------------------------------------------
  const togglePlayPause = useCallback(() => {
    setPlaying((p) => !p);
  }, []);

  // ----- Tick interval for animation system -----------------------------------
  const tickInterval = speed > 0 ? 1000 / speed : 1000;

  // ----- Context value (same interface as SimulationProvider) -----------------
  const value: SimulationContextValue = {
    worldState,
    prevWorldState,
    selectedAgentId,
    selectAgent,
    selectedTile,
    selectTile,
    isLive: false, // replay is never "live"
    currentTick,
    latestTick,
    seekToTick,
    goLive,
    connectionStatus: "connected" as ConnectionStatus, // always "connected" in replay
    feedEvents,
    tickInterval,
    agentDetailProvider,
    rulesProvider,
    playing,
    togglePlayPause,
  };

  return (
    <SimulationContext.Provider value={value}>
      {children}
    </SimulationContext.Provider>
  );
}

// Consumer components use useSimulation() — it reads from SimulationContext
// which this ReplayProvider populates. No separate hook needed.
