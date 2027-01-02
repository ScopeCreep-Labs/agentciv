/**
 * Structures' upkeep as the feed shows it. A structure taking a resource is
 * recorded once per structure per tick (`maintenance_consumed`, no agent): in
 * a long run hundreds a tick, all at the tick's end, which filled the feed
 * and pushed what the agents did out of it. So the feed carries one counted
 * line per tick instead, and the records are left as they are.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import { type FeedEvent, feedEventOf } from "./context";
import { addTaking, type Upkeep, foldFeed, isBookend, isUpkeep } from "./upkeep";

const upkeepEvents = (tick: number, resource: string, count: number): FeedEvent[] =>
  Array.from({ length: count }, (_, i) =>
    feedEventOf(
      {
        type: "maintenance_consumed",
        tick,
        timestamp: tick,
        agent_id: null,
        data: { structure_type: "path", position: { x: 1, y: 2 }, resource_type: resource },
      },
      `u-${tick}-${i}`,
    ),
  );
const thought = (tick: number, i: number): FeedEvent =>
  feedEventOf({ type: "reasoning_step", tick, timestamp: tick, agent_id: 0, data: { response: "I think" } }, `r-${tick}-${i}`);

test("a tick's upkeep events leave the feed as one line per tick, counted by resource; the tick's other events stay as they were", () => {
  const events = [thought(1, 0), thought(1, 1), ...upkeepEvents(1, "material", 2), ...upkeepEvents(1, "water", 1), thought(2, 0), ...upkeepEvents(2, "material", 3)];

  const { kept, upkeep } = foldFeed(events);

  assert.deepEqual(
    kept.map((ev) => ev.feedId),
    ["r-1-0", "r-1-1", "r-2-0"],
  );
  // The resources by their names, wherever the takings came in
  assert.deepEqual(upkeep, [
    { tick: 1, takings: 3, byResource: { material: 2, water: 1 } },
    { tick: 2, takings: 3, byResource: { material: 3 } },
  ]);
});

test("the bookends of a tick and of a turn are left out too, so that every line the feed holds is one to read", () => {
  const bookends: FeedEvent[] = (["tick_start", "tick_end", "agentic_turn_start", "agentic_turn_end"] as const).map((type, i) =>
    feedEventOf({ type, tick: 4, timestamp: 4, agent_id: type.startsWith("agentic") ? 0 : null, data: {} }, `b-${i}`),
  );
  const { kept } = foldFeed([...bookends.slice(0, 2), thought(4, 0), ...bookends.slice(2)]);
  assert.deepEqual(
    kept.map((ev) => ev.feedId),
    ["r-4-0"],
  );
  for (const type of ["tick_start", "tick_end", "agentic_turn_start", "agentic_turn_end"]) assert.equal(isBookend(type), true);
  assert.equal(isBookend("reasoning_step"), false);
});

test("a feed without upkeep is unchanged, and one of upkeep alone is emptied but for its line", () => {
  assert.deepEqual(foldFeed([thought(0, 0), thought(1, 0)]), { kept: [thought(0, 0), thought(1, 0)], upkeep: [] });
  const only = upkeepEvents(3, "food", 4);
  assert.deepEqual(foldFeed(only), { kept: [], upkeep: [{ tick: 3, takings: 4, byResource: { food: 4 } }] });
});

test("a taking whose resource is not recorded is counted, under nothing", () => {
  const [odd] = upkeepEvents(5, "material", 1);
  const { upkeep } = foldFeed([{ ...odd, data: { structure_type: "shelter" } }]);
  assert.deepEqual(upkeep, [{ tick: 5, takings: 1, byResource: {} }]);
});

test("a tick's line grows taking by taking, as a live run brings them, and never repeats a tick", () => {
  let upkeep: Upkeep[] = [];
  upkeep = addTaking(upkeep, 7, "material");
  upkeep = addTaking(upkeep, 7, "material");
  upkeep = addTaking(upkeep, 7, "water");
  upkeep = addTaking(upkeep, 8, "food");
  assert.deepEqual(upkeep, [
    { tick: 7, takings: 3, byResource: { material: 2, water: 1 } },
    { tick: 8, takings: 1, byResource: { food: 1 } },
  ]);
  // The earlier lines fall away only beyond what a feed can show: 200 events, a tick with a line at least one
  for (let tick = 9; tick < 300; tick++) upkeep = addTaking(upkeep, tick, "material");
  assert.equal(upkeep.length, 200);
  assert.equal(upkeep[0].tick, 100);
  assert.equal(upkeep[199].tick, 299);
});

test("only upkeep is upkeep", () => {
  assert.equal(isUpkeep("maintenance_consumed"), true);
  for (const type of ["resource_consumed", "structure_decayed", "tick_end", ""]) assert.equal(isUpkeep(type), false);
});
