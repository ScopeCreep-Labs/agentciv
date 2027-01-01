/**
 * The repository's sample package, examples/replay/data/sample, as a static
 * server serves it: every file's bytes as they are on disk, the package's own
 * manifest and index. It is what the examples embed, so it opens as a package
 * must, whole and checked against its index, and says what it is.
 */

import assert from "node:assert/strict";
import { test } from "vitest";
import { SAMPLE, servedFromDisk } from "./onDisk.test-support";
import { ReplayLoadError } from "./manifest";
import { openReplaySource } from "./source";

const MANIFEST = "https://example.org/examples/replay/data/sample/manifest.json";

test("the repository's sample opens from disk, every file checked against its own index, and says it is synthetic", async () => {
  const { fetch } = servedFromDisk(SAMPLE);
  const source = await openReplaySource(MANIFEST, { fetch });
  await source.ready;

  assert.equal(source.formatVersion, 1);
  assert.equal(source.provenanceKnown, true);
  assert.equal(source.integrity, "digest");
  assert.match(source.info.title, /^Synthetic sample: 20 ticks written by a script/);
  assert.deepEqual(source.ticks, { min: 0, max: 19, snapshots: 20 });
  assert.deepEqual(source.grid, { width: 8, height: 8 });
  assert.deepEqual(source.agentTicks(5), { first: 12, last: 19 });
  assert.deepEqual(source.agentTicks(0), { first: 0, last: 19 });
  assert.equal(source.agentTicks(6), null);
  assert.equal("5" in (await source.world(11)).agents, false, "the newcomer is not in the tick-11 world");
  assert.equal("5" in (await source.world(12)).agents, true, "and is in the tick-12 world");
  assert.ok((await source.events(6)).some((event) => event.type === "structure_built"));
  assert.equal(source.info.interventions.length, 1);
  assert.equal(source.info.interventions[0].tick, 12);
  // The seed only the script can know is supplied; the engine's version and the commit are no one's to know
  assert.deepEqual(source.info.seed, { value: 20261227, source: "supplied by the operator" });
  assert.deepEqual(source.manifest?.unavailable.map((item: { field: string }) => item.field).sort(), [
    "source.commit",
    "source.engine_version",
  ]);
  const limitations = source.info.limitations.map((item: { text: string }) => item.text).join(" ");
  assert.match(limitations, /No model ran/);
  assert.match(limitations, /scripts\/generate_test_replay\.py/);
  assert.match(String((source.manifest?.models as { provider?: { value?: string } })?.provider?.value), /synthetic/);
});

test("every file the index lists is read as the viewer asks for it, whole, and nothing else is asked for", async () => {
  const { fetch, asked } = servedFromDisk(SAMPLE);
  const source = await openReplaySource(MANIFEST, { fetch });
  await source.ready;
  const index = source.manifest?.files.index;
  assert.ok(index && "value" in index, "the sample has an index");
  const listed = (index as { value: { path: string }[] }).value.map((entry) => entry.path);

  for (let tick = source.ticks.min; tick <= source.ticks.max; tick++) {
    const world = await source.world(tick);
    assert.equal(world.tick, tick);
    assert.ok((await source.events(tick)).length > 0, `tick ${tick} has events`);
  }
  for (let id = 0; id <= 5; id++) {
    const ticks = source.agentTicks(id);
    assert.ok(ticks, `agent ${id} is in the replay`);
    for (let tick = ticks.first; tick <= ticks.last; tick++) {
      const agent = await source.agent(id, tick);
      assert.ok(agent, `agent ${id} at tick ${tick}`);
    }
    assert.ok((await source.conversations(id)).length >= 0);
  }
  assert.ok((await source.chronicle()).length >= 20);

  const wanted = new Set(asked);
  assert.deepEqual([...wanted].sort(), ["manifest.json", ...listed].sort());
  assert.equal(asked.length, wanted.size, "no file is asked for twice");
});

test("a file of the sample changed after it was indexed is refused as unlike its index", async () => {
  const { fetch: fromDisk } = servedFromDisk(SAMPLE);
  const changed: typeof fromDisk = async (input, init) => {
    const response = await fromDisk(input, init);
    if (!String(input).endsWith("world/tick_000006.json")) return response;
    return new Response((await response.text()) + " ", { status: 200, headers: { "content-type": "application/json" } });
  };
  const source = await openReplaySource(MANIFEST, { fetch: changed });
  await source.ready;
  await assert.rejects(source.world(6), (error: unknown) => error instanceof ReplayLoadError && /unlike its index/.test(error.message));
  assert.ok(await source.world(5), "the other files are still read");
});
