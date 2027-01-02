/**
 * What the feed lists, as the providers gather it. Two kinds of recorded
 * event are not listed as they stand, and the records are not touched:
 *
 * - a structure taking its upkeep is recorded once per structure per tick
 *   (`maintenance_consumed`, with no agent): in a long run hundreds a tick,
 *   all at the tick's end, which filled the feed and pushed what the agents
 *   did out of it. The feed carries one counted line per tick instead,
 *   placed after the tick's other events and labelled as counted;
 * - the bookends of a tick and of an agent's turn are the engine's
 *   bookkeeping, and would only have taken the feed's lines to say nothing.
 *
 * A counted line is a figure the viewer works out, never a record. Nothing
 * here touches a document.
 */

import { type FeedEvent } from "./context";
import { BusEventType } from "../types";

/** One tick's upkeep, counted from its events: a figure the viewer works out, never a record. */
export interface Upkeep {
  tick: number;
  takings: number;
  byResource: Record<string, number>;
}

/**
 * The most lines of upkeep kept: a feed holds 200 events, and a tick with a
 * line has at least one of them listed, so a line can never fall away while
 * the events of its tick are still in the feed.
 */
export const UPKEEP_LINES = 200;

const BOOKENDS: ReadonlySet<string> = new Set<string>([
  BusEventType.TICK_START,
  BusEventType.TICK_END,
  BusEventType.AGENTIC_TURN_START,
  BusEventType.AGENTIC_TURN_END,
]);

export const isUpkeep = (type: string): boolean => type === BusEventType.MAINTENANCE_CONSUMED;
export const isBookend = (type: string): boolean => BOOKENDS.has(type);

function take(line: Upkeep, resource: unknown): void {
  line.takings += 1;
  // A taking whose resource is not recorded is counted, under nothing
  if (typeof resource === "string" && resource) line.byResource[resource] = (line.byResource[resource] ?? 0) + 1;
}

/** The resources in a line by their names, so that a tick's line reads the same wherever it is counted. */
function sorted(line: Upkeep): Upkeep {
  return { ...line, byResource: Object.fromEntries(Object.entries(line.byResource).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) };
}

/** A feed's events as it lists them, and one line of upkeep per tick, in the order of the ticks. */
export function foldFeed(events: FeedEvent[]): { kept: FeedEvent[]; upkeep: Upkeep[] } {
  const kept: FeedEvent[] = [];
  const upkeep: Upkeep[] = [];
  const byTick = new Map<number, Upkeep>();
  for (const ev of events) {
    if (isBookend(ev.type)) continue;
    if (!isUpkeep(ev.type)) {
      kept.push(ev);
      continue;
    }
    let line = byTick.get(ev.tick);
    if (!line) {
      line = { tick: ev.tick, takings: 0, byResource: {} };
      byTick.set(ev.tick, line);
      upkeep.push(line);
    }
    take(line, ev.data?.resource_type);
  }
  return { kept, upkeep: upkeep.map(sorted) };
}

/** One more taking as a live run brings it: in its tick's line, a new line for a new tick, and no more lines than a feed can show. */
export function addTaking(lines: Upkeep[], tick: number, resource: unknown): Upkeep[] {
  const next = lines.map((line) => ({ ...line, byResource: { ...line.byResource } }));
  let line = next.find((entry) => entry.tick === tick);
  if (!line) {
    line = { tick, takings: 0, byResource: {} };
    next.push(line);
  }
  take(line, resource);
  return next.length > UPKEEP_LINES ? next.slice(next.length - UPKEEP_LINES) : next;
}
