/**
 * What an agent did, in a few words: for the inspector's Current Action.
 */

import type { ActionSchema } from "../../types";

// Where a step goes by its sign, as the tool definitions have it: north is a
// step of -1 in y
const WAYS: Record<string, string> = {
  "0,-1": "north",
  "0,1": "south",
  "1,0": "east",
  "-1,0": "west",
  "1,-1": "north-east",
  "-1,-1": "north-west",
  "1,1": "south-east",
  "-1,1": "south-west",
};

const VERB: Record<string, string> = {
  gather: "gather",
  consume: "consume",
  store: "store",
};

// The engine keeps the name of a discovered structure with underscores
const readable = (name: string): string => name.replace(/_/g, " ");

const inOneLine = (text: string | null | undefined): string =>
  (text ?? "").replace(/\s+/g, " ").trim();

function spoken(text: string | null | undefined, limit: number): string {
  const words = inOneLine(text);
  const shown = words.length > limit ? `${words.slice(0, limit - 1).trimEnd()}…` : words;
  return `“${shown}”`;
}

function addressed(id: number | null | undefined): string {
  // -1 is a broadcast
  return id == null || id < 0 ? "everyone nearby" : `Agent ${id}`;
}

/** The action in words: what was done, to what, to whom, and why not if it was not. */
export function describeAction(action: ActionSchema): string {
  // An action that could not be carried out as written says so, whatever its type
  if (action.problem && action.type !== "wait") {
    return `${readable(action.type)} — not carried out: ${action.problem}`;
  }

  const resource = action.resource_type;
  switch (action.type) {
    case "move": {
      if (!action.direction) return "move";
      const sign = action.direction.join(",");
      return `move ${WAYS[sign] ?? sign}`;
    }
    case "gather":
    case "consume":
    case "store":
      return resource ? `${VERB[action.type]} ${resource}` : VERB[action.type];
    case "give":
      return `give ${resource ?? "a resource"} to ${addressed(action.target_agent_id)}`;
    case "communicate":
      // A recording made before the reason was saved may hold a talk with no words
      return inOneLine(action.message)
        ? `say to ${addressed(action.target_agent_id)}: ${spoken(action.message, 80)}`
        : `say something to ${addressed(action.target_agent_id)}, with no words recorded`;
    case "build":
      return action.structure_type === "marker"
        ? `build a marker: ${spoken(action.marker_message, 80)}`
        : `build ${action.structure_type ? readable(action.structure_type) : "something"}`;
    case "accept_rule":
      return action.rule_id == null ? "accept a rule" : `accept rule #${action.rule_id}`;
    case "ignore_rule":
      return action.rule_id == null ? "ignore a rule" : `ignore rule #${action.rule_id}`;
    case "propose_rule":
      return `propose a rule: ${spoken(action.rule_text, 120)}`;
    case "propose_innovation":
      return `propose an innovation: ${spoken(action.innovation_description, 120)}`;
    case "compose": {
      const parts = (action.compose_targets ?? []).map(readable);
      const joined =
        parts.length > 1
          ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`
          : (parts[0] ?? "structures");
      return `combine ${joined}`;
    }
    case "wait":
      return action.problem ? `wait: ${action.problem}` : "wait";
    case "set_goal":
      return `set a goal: ${spoken(action.goal, 120)}`;
    case "update_plan":
      return "change the plan";
    default:
      return readable(action.type);
  }
}
