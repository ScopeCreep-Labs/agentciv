/**
 * Turning a package's records into what the fishbowl's components read:
 * a tick's world file into the state the map and the panels show, an agent's
 * record into the inspector's detail, and the chronicle into milestones and
 * narratives up to a tick. Pure functions over what was recorded: what a
 * record does not hold is left empty or at the engine's own base, as the
 * fishbowl has always read it, and nothing is worked out beyond the shares
 * the map draws (which are derived, and labelled so where shown).
 */

import type {
  ActionSchema,
  AgentDetailResponse,
  AgentSummary,
  MilestoneSchema,
  NarrativeSchema,
  StatsResponse,
  TileSchema,
  WorldStateResponse,
} from "../types";
import type { RawAgent, RawChronicleEntry, RawWorld } from "./manifest";

const DEGRADATION_THRESHOLD = 0.3; // matches Capabilities.DEGRADATION_THRESHOLD

type Capabilities = {
  perception_range: number;
  base_perception_range: number;
  movement_speed: number;
  base_movement_speed: number;
  memory_capacity: number;
  base_memory_capacity: number;
};

const record = (value: unknown): Record<string, unknown> | null =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const number = (value: unknown, fallback: number): number => (typeof value === "number" && Number.isFinite(value) ? value : fallback);
const text = (value: unknown): string | null => (typeof value === "string" ? value : null);
const strings = (value: unknown): string[] => list(value).filter((item): item is string => typeof item === "string");

/** An agent's capabilities as its record holds them; where it gives no base perception, none is stood in. */
function capabilitiesOf(agent: Record<string, unknown>): Capabilities {
  const caps = record(agent.capabilities) ?? {};
  const n = (key: string): number => (typeof caps[key] === "number" ? (caps[key] as number) : Number.NaN);
  return {
    perception_range: n("perception_range"),
    base_perception_range: n("base_perception_range"),
    movement_speed: n("movement_speed"),
    base_movement_speed: n("base_movement_speed"),
    memory_capacity: n("memory_capacity"),
    base_memory_capacity: n("base_memory_capacity"),
  };
}

/** How far an agent's perception has fallen from what it had: 0 whole, 1 gone; 0 where the record does not say. */
function degradationOf(caps: Capabilities): number {
  const total = caps.base_perception_range - 1;
  const lost = caps.base_perception_range - caps.perception_range;
  return total > 0 && Number.isFinite(lost) && Number.isFinite(caps.base_perception_range) ? Math.min(1, Math.max(0, lost / total)) : 0;
}

function needsCritical(agent: Record<string, unknown>): boolean {
  const needs = record(agent.needs);
  const levels = needs ? record(needs.levels) : null;
  return levels ? Object.values(levels).some((v) => typeof v === "number" && v < DEGRADATION_THRESHOLD) : false;
}

/** An agent's summary as the map and the lists read it, from its record of the tick. */
export function agentSummary(agent: Record<string, unknown>): AgentSummary {
  const position = record(agent.position);
  const caps = capabilitiesOf(agent);
  const currentAction = record(agent.current_action);
  return {
    id: agent.id as number,
    position: { x: position?.x as number, y: position?.y as number },
    wellbeing: number(agent.wellbeing, 0.5),
    curiosity: number(agent.curiosity, 0.5),
    degradation_ratio: degradationOf(caps),
    specialisations: strings(agent.specialisations),
    goals: strings(agent.goals),
    age: number(agent.age, 0),
    current_action_type: text(currentAction?.type) ?? null,
    inventory_count: list(agent.inventory).length,
    needs_critical: needsCritical(agent),
    name: text(agent.name),
  };
}

/** A tick's world file as the state the fishbowl shows. */
export function snapshotToWorldState(raw: RawWorld): WorldStateResponse {
  const tiles = (Array.isArray(raw.tiles) ? raw.tiles : []) as TileSchema[][];
  const agents = Object.values(raw.agents).map(agentSummary);

  let totalStructures = 0;
  let totalInnovations = 0;
  for (const column of tiles) {
    if (!Array.isArray(column)) continue;
    for (const tile of column) {
      const structures = Array.isArray(tile?.structures) ? tile.structures : [];
      totalStructures += structures.length;
      for (const s of structures) {
        if (s.custom_name) totalInnovations++;
      }
    }
  }

  const recipes = list(raw.discovered_recipes);
  const rules = list(raw.collective_rules);
  const established = rules.filter((r) => record(r)?.established === true).length;
  const specialised = agents.filter((a) => a.specialisations.length > 0).length;
  const tick = number(raw.tick, 0);

  const stats: StatsResponse = {
    current_tick: tick,
    total_agents: agents.length,
    total_structures: totalStructures,
    total_innovations: totalInnovations,
    total_compositions: 0,
    total_recipes: recipes.length,
    total_rules: rules.length,
    established_rules: established,
    total_milestones: 0,
    total_specialised_agents: specialised,
    uptime_ticks: tick,
  };

  return {
    tick,
    grid_width: number(raw.grid_width, 0),
    grid_height: number(raw.grid_height, 0),
    tiles,
    agents,
    stats,
  };
}

/** An agent's whole record as the inspector reads it. */
export function agentDetail(agent: RawAgent): AgentDetailResponse {
  const summary = agentSummary(agent);
  const caps = capabilitiesOf(agent);
  const needs = record(agent.needs);
  const levels = (needs && record(needs.levels)) || {};
  const inventory = strings(agent.inventory);
  const memories = list(agent.memories)
    .map((m) => record(m))
    .filter((m): m is Record<string, unknown> => m !== null)
    .map((m) => ({
      tick: number(m.tick, 0),
      summary: text(m.summary) ?? "",
      importance: number(m.importance, 0),
      access_count: number(m.access_count, 0),
    }));
  const currentAction = record(agent.current_action);

  let action: ActionSchema | null = null;
  if (currentAction) {
    const field = (name: string) => currentAction[name] ?? null;
    action = {
      type: text(currentAction.type) ?? "idle",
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
      reasoning: text(currentAction.reasoning) ?? "",
      problem: field("problem") as string | null,
    };
  }

  const rawRelationships = record(agent.relationships);
  const relationships = rawRelationships
    ? Object.entries(rawRelationships).map(([aid, rel]) => {
        const r = record(rel) ?? {};
        return {
          agent_id: Number(aid),
          interaction_count: number(r.interaction_count, 0),
          positive_count: number(r.positive_count, 0),
          negative_count: number(r.negative_count, 0),
          last_interaction_tick: number(r.last_interaction_tick, 0),
          is_bonded: r.is_bonded === true,
        };
      })
    : [];

  return {
    ...summary,
    needs: { levels: levels as Record<string, number> },
    capabilities: { ...caps, degradation_ratio: summary.degradation_ratio },
    memories,
    plan: strings(agent.plan),
    inventory,
    activity_counts: Object.fromEntries(
      Object.entries(record(agent.activity_counts) ?? {}).filter((entry): entry is [string, number] => typeof entry[1] === "number"),
    ),
    known_recipes: strings(agent.known_recipes),
    relationships,
    current_action: action,
    alive_since_tick: number(agent.alive_since_tick, 0),
  };
}

/** The chronicle's milestones and narratives up to a tick, in the order of their ticks; nothing from a later tick. */
export function chronicleOf(entries: RawChronicleEntry[], upToTick: number): { milestones: MilestoneSchema[]; narratives: NarrativeSchema[] } {
  const milestones: MilestoneSchema[] = [];
  const narratives: NarrativeSchema[] = [];
  const inOrder = entries
    .map((entry, index) => ({ entry, index }))
    .filter(({ entry }) => typeof entry.tick === "number" && entry.tick <= upToTick)
    .sort((a, b) => (a.entry.tick as number) - (b.entry.tick as number) || a.index - b.index);
  for (const { entry } of inOrder) {
    const data = record(entry.data) ?? {};
    if (entry.type === "milestone") {
      milestones.push({ tick: entry.tick as number, name: text(data.name) ?? "Milestone", commentary: text(data.commentary) ?? "" });
    } else if (entry.type === "narrative") {
      narratives.push({ tick: entry.tick as number, text: text(data.text) ?? "" });
    }
  }
  return { milestones, narratives };
}
