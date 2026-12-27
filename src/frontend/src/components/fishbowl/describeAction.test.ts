/**
 * Tests for saying an action in words. Run with `npm test` from src/frontend:
 * Node runs these files as they are, with the types taken out.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import type { ActionSchema } from "../../types";
import { describeAction } from "./describeAction.ts";

const action = (fields: Partial<ActionSchema>): ActionSchema => ({
  type: "wait",
  direction: null,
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
  reasoning: "",
  problem: null,
  ...fields,
});

test("an action is said in words", () => {
  const said: [Partial<ActionSchema>, string][] = [
    [{ type: "gather", resource_type: "water" }, "gather water"],
    [{ type: "consume", resource_type: "food" }, "consume food"],
    [{ type: "store", resource_type: "material" }, "store material"],
    [{ type: "move", direction: [1, 0] }, "move east"],
    [{ type: "move", direction: [1, -1] }, "move north-east"],
    [{ type: "move", direction: [-1, 1] }, "move south-west"],
    [{ type: "move", direction: null }, "move"],
    [{ type: "give", resource_type: "water", target_agent_id: 5 }, "give water to Agent 5"],
    [
      { type: "communicate", message: "I found water.", target_agent_id: 5 },
      "say to Agent 5: “I found water.”",
    ],
    [
      { type: "communicate", message: "Hello!\nAre you there?", target_agent_id: -1 },
      "say to everyone nearby: “Hello! Are you there?”",
    ],
    [{ type: "build", structure_type: "path" }, "build path"],
    [{ type: "build", structure_type: "communication_beacon" }, "build communication beacon"],
    [
      { type: "build", structure_type: "marker", marker_message: "Water to the north" },
      "build a marker: “Water to the north”",
    ],
    [{ type: "accept_rule", rule_id: 0 }, "accept rule #0"],
    [{ type: "ignore_rule", rule_id: 3 }, "ignore rule #3"],
    [{ type: "propose_rule", rule_text: "Share water." }, "propose a rule: “Share water.”" ],
    [
      { type: "propose_innovation", innovation_description: "A rain catcher" },
      "propose an innovation: “A rain catcher”",
    ],
    [{ type: "compose", compose_targets: ["shelter", "storage"] }, "combine shelter and storage"],
    [{ type: "wait", problem: "There is no Agent 99." }, "wait: There is no Agent 99."],
    [{ type: "wait" }, "wait"],
    [{ type: "read_marker" }, "read marker"],
  ];

  for (const [fields, expected] of said) {
    assert.equal(describeAction(action(fields)), expected);
  }
});

test("an action that could not be carried out says so, whatever its type", () => {
  const problem = "You tried to speak but your message could not be understood.";
  const stuck = action({ type: "communicate", problem });

  assert.equal(describeAction(stuck), `communicate — not carried out: ${problem}`);
});

test("a talk with no words recorded does not pretend to be a broadcast", () => {
  assert.equal(
    describeAction(action({ type: "communicate", message: "  " })),
    "say something to everyone nearby, with no words recorded",
  );
  assert.equal(
    describeAction(action({ type: "communicate", message: null, target_agent_id: 5 })),
    "say something to Agent 5, with no words recorded",
  );
});

test("long words are shortened, and marked as shortened", () => {
  const said = describeAction(
    action({ type: "communicate", message: "x".repeat(200), target_agent_id: 2 }),
  );

  assert.ok(said.startsWith("say to Agent 2: “"));
  assert.ok(said.endsWith("…”"));
  assert.ok(said.length < 100);
});
