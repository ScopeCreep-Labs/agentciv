/**
 * A watcher's tick report as the feed and the chronicle read it. The engine
 * writes each section as an object. A section may also arrive as JSON text,
 * and is read the same; whatever is neither is nothing to read, and nothing
 * is made up in its place.
 */

import { isRecord } from "../../replay/manifest";

/** One section of a tick report as an object, or nothing when it holds none. */
export function sectionOf(value: unknown): Record<string, unknown> {
  if (isRecord(value)) return value;
  if (typeof value === "string") {
    try {
      const parsed: unknown = JSON.parse(value);
      return isRecord(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }
  return {};
}

/** A count as a record holds it: a whole number from zero up; anything else is no count. */
export const counted = (value: unknown): number | null =>
  typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;

/** A count with its noun, one of them or more; nothing where there is no count. */
export function named(value: unknown, singular: string, plural: string): string | null {
  const amount = counted(value);
  return amount === null ? null : `${amount} ${amount === 1 ? singular : plural}`;
}

/** The feed's one line for a tick report: what it counted, each by its number; nothing is made up to fill it. */
export function tickReportLine(report: Record<string, unknown>): string {
  const population = counted(sectionOf(report.population).total);
  const structures = counted(sectionOf(report.structures).total);
  const messages = counted(sectionOf(report.communication).messages_sent);
  const parts = [
    population !== null && named(population, "agent", "agents"),
    structures !== null && structures > 0 && named(structures, "structure", "structures"),
    messages !== null && messages > 0 && named(messages, "message", "messages"),
  ].filter((part): part is string => part !== false && part !== null);
  return parts.length ? `Tick report: ${parts.join(", ")}` : "Tick report: nothing to count";
}
