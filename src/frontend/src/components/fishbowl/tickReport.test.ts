/**
 * A watcher's tick report as the feed and the chronicle read it. The engine
 * writes each section of a report as an object; one may also arrive as JSON
 * text, and is read the same.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import { counted, sectionOf, tickReportLine } from "./tickReport";

const asText = {
  tick: 6,
  population: '{"total": 5, "avg_wellbeing": 0.94, "avg_degradation_ratio": 0.0}',
  structures: '{"count_by_type": {"shelter": 1}, "total": 1, "custom_named": 0, "built_this_tick": 1}',
  communication: '{"messages_sent": 1, "unique_pairs": 1, "broadcasts": 0}',
};
const asObjects = {
  tick: 6,
  population: { total: 5, avg_wellbeing: 0.94, avg_degradation_ratio: 0.0 },
  structures: { count_by_type: { shelter: 1 }, total: 1, custom_named: 0, built_this_tick: 1 },
  communication: { messages_sent: 1, unique_pairs: 1, broadcasts: 0 },
};

test("a section is read the same as the object the engine writes or as JSON text", () => {
  assert.deepEqual(sectionOf(asText.population), { total: 5, avg_wellbeing: 0.94, avg_degradation_ratio: 0.0 });
  assert.deepEqual(sectionOf(asObjects.population), { total: 5, avg_wellbeing: 0.94, avg_degradation_ratio: 0.0 });
  assert.deepEqual(sectionOf(asText.structures), asObjects.structures);
  // What is not a section is nothing to read, and never a crash
  assert.deepEqual(sectionOf("not json"), {});
  assert.deepEqual(sectionOf('"a string of json"'), {});
  assert.deepEqual(sectionOf(null), {});
  assert.deepEqual(sectionOf(5), {});
  assert.deepEqual(sectionOf([1]), {});
  assert.deepEqual(sectionOf(undefined), {});
});

test("the feed's line for a tick report counts what was counted, each by its number, and says so when nothing was", () => {
  assert.equal(tickReportLine(asText), "Tick report: 5 agents, 1 structure, 1 message");
  assert.equal(tickReportLine(asObjects), "Tick report: 5 agents, 1 structure, 1 message");
  assert.equal(tickReportLine({ population: { total: 3 }, structures: { total: 0 }, communication: { messages_sent: 0 } }), "Tick report: 3 agents");
  assert.equal(tickReportLine({ population: { total: 12 }, structures: { total: 4 }, communication: { messages_sent: 2 } }), "Tick report: 12 agents, 4 structures, 2 messages");
  assert.equal(tickReportLine({}), "Tick report: nothing to count");
  // A figure that is not a whole number from zero up is not shown as one
  assert.equal(tickReportLine({ population: { total: "5" }, structures: { total: 1.5 } }), "Tick report: nothing to count");
  assert.equal(tickReportLine({ population: { total: -3 }, structures: { total: -1 } }), "Tick report: nothing to count");
  assert.equal(counted(-1), null);
  // Figures a report does not hold are left out, not made zero
  assert.equal(tickReportLine({ population: { total: 2 } }), "Tick report: 2 agents");
});
