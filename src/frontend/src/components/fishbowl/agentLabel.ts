/**
 * An agent's label on the map and in its tooltip, in a few words.
 */

import type { AgentSummary } from "../../types";

/**
 * By the name the agent gave itself where it has one, and otherwise by what
 * can be read of its state: the number is always shown beside it.
 */
export function agentLabel(agent: AgentSummary): string | null {
  if (agent.name) return agent.name;
  if (agent.specialisations.length > 0) {
    const s = agent.specialisations[0].toLowerCase();
    if (s.includes("gather")) return "Gatherer";
    if (s.includes("build")) return "Builder";
    if (s.includes("communicat") || s.includes("social")) return "Diplomat";
    if (s.includes("compos")) return "Alchemist";
    if (s.includes("innovat")) return "Inventor";
    if (s.includes("explor") || s.includes("move")) return "Scout";
    return "Specialist";
  }
  if (agent.needs_critical) return "Struggling";
  if ((agent.curiosity ?? 0) > 0.8) return "Curious";
  if (agent.wellbeing > 0.8 && agent.degradation_ratio < 0.2) return "Thriving";
  if (agent.degradation_ratio > 0.6) return "Fading";
  return null;
}
