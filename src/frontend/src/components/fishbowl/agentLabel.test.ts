/**
 * Tests for an agent's label. Run with `npm test` from src/frontend: Node runs
 * these files as they are, with the types taken out.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentSummary } from "../../types";
import { agentLabel } from "./agentLabel.ts";

const agent = (fields: Partial<AgentSummary>): AgentSummary => ({
  id: 7,
  position: { x: 1, y: 1 },
  wellbeing: 0.5,
  curiosity: 0.5,
  degradation_ratio: 0,
  specialisations: [],
  goals: [],
  age: 10,
  current_action_type: null,
  inventory_count: 0,
  needs_critical: false,
  name: null,
  ...fields,
});

test("an agent that gave itself a name is labelled by it", () => {
  assert.equal(agentLabel(agent({ name: "Ash", specialisations: ["gathering"] })), "Ash");
});

test("a nameless agent is labelled as before", () => {
  assert.equal(agentLabel(agent({ specialisations: ["gathering"] })), "Gatherer");
  assert.equal(agentLabel(agent({ needs_critical: true })), "Struggling");
  assert.equal(agentLabel(agent({})), null);
});

test("an agent of a recording made before names is labelled as before", () => {
  const { name: _dropped, ...older } = agent({ name: "Ash" });
  assert.equal(agentLabel(older as AgentSummary), null);
});
