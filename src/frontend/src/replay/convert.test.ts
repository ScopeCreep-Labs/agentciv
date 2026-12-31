/**
 * Tests for turning a package's records into what the components read.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import { agentDetail, agentSummary, chronicleOf, snapshotToWorldState } from "./convert";
import type { RawChronicleEntry, RawWorld } from "./manifest";

const agent = (id: number, tick: number, extra: Record<string, unknown> = {}) => ({
  id,
  position: { x: id, y: tick },
  wellbeing: 0.75,
  curiosity: 0.25,
  needs: { levels: { water: 1, food: 0.2, material: 0.8 } },
  capabilities: {
    perception_range: 2,
    base_perception_range: 5,
    movement_speed: 1,
    base_movement_speed: 1,
    memory_capacity: 100,
    base_memory_capacity: 100,
  },
  goals: ["Find water"],
  plan: ["look", "move"],
  inventory: ["water", "food", 7],
  specialisations: ["gatherer"],
  memories: [{ tick, summary: "Step", importance: 0.6, access_count: 0 }, "not a memory"],
  relationships: { 2: { interaction_count: 3, positive_count: 2, negative_count: 1, last_interaction_tick: 4, is_bonded: true } },
  activity_counts: { gather: 5 },
  known_recipes: ["bread"],
  age: tick,
  alive_since_tick: 0,
  current_action: { type: "move", direction: [1, 0], reasoning: "thirsty" },
  name: id === 0 ? "Birch" : null,
  ...extra,
});

const world = (tick: number, agents: Record<string, unknown>, extra: Record<string, unknown> = {}): RawWorld =>
  ({
    tick,
    grid_width: 2,
    grid_height: 2,
    tiles: [
      [{ terrain: "plain", resources: [], structures: [] }, { terrain: "plain", resources: [], structures: [] }],
      [
        { terrain: "plain", resources: [], structures: [{ type: "shelter", health: 1, custom_name: null }] },
        { terrain: "plain", resources: [], structures: [{ type: "marker", health: 1, custom_name: "Sign" }] },
      ],
    ],
    agents,
    collective_rules: [],
    discovered_recipes: [],
    ...extra,
  }) as RawWorld;

test("a tick's world file becomes the state the fishbowl shows, with its own figures", () => {
  const state = snapshotToWorldState(
    world(3, { 0: agent(0, 3), 1: agent(1, 3) }, { collective_rules: [{ rule_id: 0, established: true }, { rule_id: 1, established: false }], discovered_recipes: ["a"] }),
  );
  assert.equal(state.tick, 3);
  assert.deepEqual([state.grid_width, state.grid_height], [2, 2]);
  assert.deepEqual(state.agents.map((a) => a.id), [0, 1]);
  assert.equal(state.stats.total_agents, 2);
  assert.equal(state.stats.total_structures, 2);
  assert.equal(state.stats.total_innovations, 1, "a structure with a name of its own");
  assert.equal(state.stats.total_recipes, 1);
  assert.equal(state.stats.total_rules, 2);
  assert.equal(state.stats.established_rules, 1);
  assert.equal(state.stats.total_specialised_agents, 2);
  assert.equal(state.stats.uptime_ticks, 3);
  assert.equal(state.tiles[1][1].structures[0].custom_name, "Sign");
});

test("an agent's summary carries what the map and the lists read, and its name where it gave itself one", () => {
  const summary = agentSummary(agent(0, 4));
  assert.deepEqual(summary.position, { x: 0, y: 4 });
  assert.equal(summary.wellbeing, 0.75);
  assert.equal(summary.degradation_ratio, (5 - 2) / (5 - 1), "how far its perception has fallen from its base");
  assert.equal(summary.needs_critical, true, "food under the threshold");
  assert.equal(summary.inventory_count, 3, "as the record holds it");
  assert.deepEqual(summary.goals, ["Find water"]);
  assert.equal(summary.current_action_type, "move");
  assert.equal(summary.name, "Birch");
  assert.equal(agentSummary(agent(1, 4)).name, null);
  assert.equal(agentSummary(agent(1, 4, { current_action: null })).current_action_type, null);
  // Where a record says less, nothing is read into it
  const bare = agentSummary({ id: 9 });
  assert.equal(bare.wellbeing, 0.5, "the fishbowl's long-standing reading of a missing value");
  assert.equal(bare.degradation_ratio, 0);
  assert.equal(bare.needs_critical, false);
  assert.deepEqual(bare.specialisations, []);
  // Where a record gives its perception but not the base, no loss is claimed
  const noBase = agentSummary({ id: 9, capabilities: { perception_range: 3 } });
  assert.equal(noBase.degradation_ratio, 0);
  assert.ok(Number.isNaN(agentDetail({ id: 9, capabilities: { perception_range: 3 } }).capabilities.base_perception_range));
  assert.equal(agentDetail({ id: 9 }).memories.length, 0);
});

test("an agent's whole record becomes the inspector's detail", () => {
  const detail = agentDetail(agent(0, 4));
  assert.equal(detail.id, 0);
  assert.equal(detail.name, "Birch");
  assert.deepEqual(detail.needs.levels, { water: 1, food: 0.2, material: 0.8 });
  assert.equal(detail.capabilities.perception_range, 2);
  assert.deepEqual(detail.memories, [{ tick: 4, summary: "Step", importance: 0.6, access_count: 0 }], "only what is a memory");
  assert.deepEqual(detail.plan, ["look", "move"]);
  assert.deepEqual(detail.inventory, ["water", "food"]);
  assert.deepEqual(detail.relationships, [{ agent_id: 2, interaction_count: 3, positive_count: 2, negative_count: 1, last_interaction_tick: 4, is_bonded: true }]);
  assert.deepEqual(detail.activity_counts, { gather: 5 });
  assert.deepEqual(detail.known_recipes, ["bread"]);
  assert.equal(detail.alive_since_tick, 0);
  assert.deepEqual(detail.current_action, {
    type: "move",
    direction: [1, 0],
    resource_type: null,
    message: null,
    target_agent_id: null,
    goal: null,
    plan_steps: null,
    structure_type: null,
    marker_message: null,
    compose_targets: null,
    innovation_description: null,
    rule_text: null,
    rule_id: null,
    reasoning: "thirsty",
    problem: null,
  });
  assert.equal(agentDetail({ id: 1 }).current_action, null);
  assert.deepEqual(agentDetail({ id: 1 }).relationships, []);
});

test("the chronicle's milestones and narratives are read up to the tick, in the order of their ticks, and no further", () => {
  // As a chronicle file can hold them: not in the order of their ticks
  const entries: RawChronicleEntry[] = [
    { type: "narrative", tick: 4, timestamp: 5, data: {} },
    { type: "milestone", tick: 4, timestamp: 4, data: { commentary: "No name given" } },
    { type: "narrative", tick: 2, timestamp: 1, data: { text: "Two met." } },
    { type: "milestone", tick: 1, timestamp: 2, data: { name: "First words", commentary: "Hello." } },
    { type: "tick_report", tick: 1, timestamp: 3, data: { population: 4 } },
    { type: "milestone", tick: "x", timestamp: 6, data: {} },
  ];
  assert.deepEqual(chronicleOf(entries, 3), {
    milestones: [{ tick: 1, name: "First words", commentary: "Hello." }],
    narratives: [{ tick: 2, text: "Two met." }],
  });
  assert.deepEqual(chronicleOf(entries, 4), {
    milestones: [
      { tick: 1, name: "First words", commentary: "Hello." },
      { tick: 4, name: "Milestone", commentary: "No name given" },
    ],
    narratives: [
      { tick: 2, text: "Two met." },
      { tick: 4, text: "" },
    ],
  });
  assert.deepEqual(chronicleOf([], 4), { milestones: [], narratives: [] });
});
