/**
 * @vitest-environment jsdom
 *
 * Tests for the replay provider over a source: the tick shown is the record
 * of its tick, nothing of another tick stands in, a tick is shown whole before
 * the next is asked for, and what cannot be read is said.
 */

import { useEffect, useState } from "react";
import { act } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplayProvider, type ReplayInitial } from "../hooks/useReplayEngine";
import { useSimulation } from "../simulation/context";
import { type Files, open, package_legacy, package_v1, PILOT, served } from "./fixtures";
import { openReplaySource, type ReplaySource } from "./source";
import { flush, type Rendered, renderForTest, stubObservers } from "./renderForTest";
import AgentInspector from "../components/fishbowl/AgentInspector";
import WorldCanvas from "../components/fishbowl/WorldCanvas";

const mounted: Rendered[] = [];
afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** The view as a test reads it, and the actions a page has. */
function Probe({ load }: { load?: number }) {
  const c = useSimulation();
  const [detail, setDetail] = useState<{ id: number; memories: unknown[] } | null | "unread" | "failed">("unread");
  const [messages, setMessages] = useState<string[] | null>(null);
  useEffect(() => {
    if (load === undefined) return;
    setDetail("unread");
    void c.loadAgentDetail(load).then(
      (d) => setDetail(d ? { id: d.id, memories: d.memories } : null),
      () => setDetail("failed"),
    );
  }, [c, load]);
  // Read again when the tick changes or the source changes, not at every render of the provider
  const { currentTick: shownTick, loadInteractions } = c;
  useEffect(() => {
    setMessages(null);
    void loadInteractions(0).then(
      (all) => setMessages((all?.messages ?? []).map((m) => `${m.tick}:${m.content}`)),
      () => setMessages(["failed"]),
    );
  }, [shownTick, loadInteractions]);
  return (
    <>
      <pre data-testid="probe">
        {JSON.stringify({
          tick: c.currentTick,
          agents: c.worldState?.agents.map((a) => a.id) ?? null,
          structures: c.worldState?.stats.total_structures ?? null,
          rules: c.rulesProvider?.(c.currentTick)?.rules.map((r) => r.established) ?? null,
          milestones: c.milestones.map((m) => `${m.tick}:${m.name}`),
          narratives: c.narratives.length,
          selected: c.selectedAgentId,
          tile: c.selectedTile,
          feed: c.feedEvents.length,
          upkeep: c.upkeep,
          playing: c.playing,
          speed: c.speed,
          problem: c.problem?.message ?? null,
          threshold: c.ruleThreshold ?? null,
          title: c.replayInfo?.title ?? null,
          tickInterval: c.tickInterval,
          latest: c.latestTick,
          ...(load === undefined ? {} : { detail }),
          messages,
        })}
      </pre>
      <button onClick={() => void c.loadInteractions(0, 1).then((m) => setMessages((m?.messages ?? []).map((x) => `${x.tick}:${x.content}`)))}>with 1</button>
      <button onClick={() => void c.loadInteractions(0, 2).then((m) => setMessages((m?.messages ?? []).map((x) => `${x.tick}:${x.content}`)))}>with 2</button>
      <button onClick={() => void c.seekToTick(0)}>to 0</button>
      <button onClick={() => void c.seekToTick(1)}>to 1</button>
      <button onClick={() => void c.seekToTick(2)}>to 2</button>
      <button onClick={() => c.selectAgent(1)}>select 1</button>
      <button onClick={() => c.selectTile({ x: 1, y: 1 })}>select tile</button>
      <button onClick={() => c.setSpeed?.(99)}>fast</button>
      <button onClick={() => c.setSpeed?.(0.01)}>slow</button>
      <button onClick={() => c.setSpeed?.(8)}>twice</button>
      <button onClick={() => c.togglePlayPause?.()}>play</button>
    </>
  );
}

function Select({ id }: { id: number }) {
  const { selectAgent } = useSimulation();
  return <button onClick={() => selectAgent(id)}>select {id}</button>;
}

type Read = () => Record<string, unknown>;
const reader = (rendered: Rendered): Read => () => JSON.parse(rendered.container.querySelector("pre")?.textContent ?? "{}");
const button = (rendered: Rendered, label: string) =>
  [...rendered.container.querySelectorAll("button")].find((b) => b.textContent === label) as Element;
const messagesOf = (read: Read) => read().messages as string[] | null | undefined;

async function mount(source: ReplaySource, initial: ReplayInitial, load?: number): Promise<{ rendered: Rendered; read: Read }> {
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={initial}>
      <Probe load={load} />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  return { rendered, read: reader(rendered) };
}

// Shown, not merely the tick the view falls back to before its first world lands
const tickIs = (read: Read, tick: number) => () => read().agents !== null && read().tick === tick;

test("the tick shown first is the one asked for, with its own agents, structures, rules and chronicle, and nothing of another tick", async () => {
  const { fetch, asked } = served(package_v1());
  const { rendered, read } = await mount(await openReplaySource(PILOT, { fetch }), { tick: 0 });
  // Each tick waited for with its feed, which lands after its world
  await rendered.wait(() => read().agents !== null && read().feed === 2, "the first tick, with its feed");
  expect(asked).toContain("world/tick_000001.json");
  expect(asked).not.toContain("world/tick_000002.json");
  expect(asked.some((p) => p.startsWith("agents/"))).toBe(false);
  expect(read()).toEqual({
    tick: 0,
    agents: [0],
    structures: 0,
    rules: [],
    milestones: [],
    narratives: 0,
    selected: null,
    tile: null,
    feed: 2,
    upkeep: [],
    playing: false,
    speed: 1,
    problem: null,
    threshold: 0.6,
    title: "Pilot <b>one</b>",
    tickInterval: 1000,
    latest: 2,
    messages: [],
  });

  await rendered.click(button(rendered, "to 2"));
  await rendered.wait(() => tickIs(read, 2) && read().feed === 3, "tick 2, with its feed");
  expect(read().agents).toEqual([0, 1]);
  expect(read().structures).toEqual(2);
  expect(read().rules).toEqual([true]);
  expect(read().milestones).toEqual(["1:First words", "2:First rule"]);
  expect(read().feed).toEqual(3);

  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => tickIs(read, 0) && read().feed === 2, "back to tick 0, with its feed");
  expect(read().agents).toEqual([0]);
  expect(read().structures).toEqual(0);
  expect(read().rules).toEqual([]);
  expect(read().milestones).toEqual([]);
  expect(read().feed).toEqual(2);
});

test("the first tick is the last one where none is asked for, and the feed holds the events up to it", async () => {
  const { rendered, read } = await mount(await open(package_v1()), {});
  // The feed of the tick lands after its world: both are waited for
  await rendered.wait(() => tickIs(read, 2) && read().feed === 3, "the last tick, with the events up to it");
  expect(read().feed).toEqual(3);
  expect(read().playing).toEqual(false);
  expect(read().problem).toBeNull();
});

test("an agent born later is absent before its tick, and its record is read as it stood at the tick shown", async () => {
  const before = await mount(await open(package_v1()), { tick: 0 }, 1);
  await before.rendered.wait(() => before.read().detail !== "unread", "the answer for tick 0");
  expect(before.read().detail).toBeNull();
  expect(before.read().problem).toBeNull();
  const later = await mount(await open(package_v1()), { tick: 1 }, 1);
  await later.rendered.wait(() => later.read().detail !== "unread", "the answer for tick 1");
  expect(later.read().detail).toEqual({ id: 1, memories: [{ tick: 1, summary: "Step of tick 1", importance: 0.6, access_count: 0 }] });
});

test("a tick whose file cannot be read leaves the view where it is and says so, and the next good read clears it", async () => {
  const files = package_v1();
  delete files["world/tick_000002.json"];
  const { rendered, read } = await mount(await open(files), { tick: 1 });
  await rendered.wait(tickIs(read, 1), "tick 1");
  await rendered.click(button(rendered, "to 2"));
  await rendered.wait(() => read().problem !== null, "the problem");
  expect(read().tick).toBe(1);
  expect(read().problem).toMatch(/world\/tick_000002\.json/);
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => read().tick === 0 && read().problem === null, "tick 0 with the problem cleared");
});

test("while playing, a tick is shown whole before the next is asked for", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { rendered, read } = await mount(await open(package_v1()), { tick: 0, autoplay: true, speed: 1 });
  await rendered.wait(tickIs(read, 0), "tick 0 shown");
  await advance(999);
  expect(read().tick).toBe(0);
  await advance(1);
  await rendered.wait(tickIs(read, 1), "tick 1");
  await advance(1000);
  await rendered.wait(tickIs(read, 2), "tick 2");
  await advance(3000);
  await flush();
  expect(read().tick).toBe(2);
  expect(read().playing).toBe(false);
  expect(read().problem).toBeNull();
  expect(read().feed).toBe(3);
});

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await flush();
}

/**
 * Real turns for what a landing then does, once its body is read.
 */
async function settle(turns = 8) {
  for (let turn = 0; turn < turns; turn++) await flush();
}

/**
 * A package whose file `delayed` answers after `ms` of the fake clock, and a
 * way of knowing when the viewer has dealt with it: `landed()` returns once
 * its bytes have been delivered to the viewer, a check of them against the
 * package's index has been completed after that (a digest the browser works
 * out off the thread, in its own time), none is still being worked out, and
 * a few turns have passed for what the landing then does. The watching
 * begins as soon as the package is made: the whole landing can happen inside
 * an advance of the fake clock, and no number of turns after it guarantees
 * that it has, since the body and the digest are read over tasks the fake
 * clock does not own.
 */
function withDelayedBody(files: Files, delayed: string, ms: number) {
  let delivered = false;
  const subtle = globalThis.crypto.subtle;
  const digest = subtle.digest.bind(subtle);
  let checking = 0;
  let checkedAfterDelivery = 0;
  const spy = vi.spyOn(subtle, "digest").mockImplementation(async (algorithm, data) => {
    checking += 1;
    try {
      const hash = await digest(algorithm, data);
      if (delivered) checkedAfterDelivery += 1;
      return hash;
    } finally {
      checking -= 1;
    }
  });
  const { fetch: fromMemory, asked } = served(files, "https://example.com/data/pilot-001/", { [delayed]: ms });
  const fetch = async (input: string | URL, init?: RequestInit) => {
    const response = await fromMemory(input, init);
    if (!String(input).endsWith(delayed)) return response;
    const bytes = await response.arrayBuffer();
    const wrapped = new Response(bytes, { status: response.status, headers: response.headers });
    const arrayBuffer = wrapped.arrayBuffer.bind(wrapped);
    wrapped.arrayBuffer = async () => {
      const given = await arrayBuffer();
      delivered = true;
      return given;
    };
    return wrapped;
  };
  const landed = async () => {
    try {
      // The bytes delivered, a check completed since, and none still being worked out; or, where
      // no check is made at all, enough turns to be sure none will be
      for (let turns = 0; (!delivered || checkedAfterDelivery === 0 || checking > 0) && turns < 500; turns++) await flush();
    } finally {
      spy.mockRestore();
    }
    await settle();
  };
  return { fetch, asked, landed };
}

test("the speed is kept within its range, and sets the time a tick is shown for", async () => {
  const { rendered, read } = await mount(await open(package_v1()), { tick: 1 });
  await rendered.wait(tickIs(read, 1), "tick 1");
  await rendered.click(button(rendered, "fast"));
  await rendered.wait(() => read().speed === 16, "the most");
  expect(read().tickInterval).toBe(62.5);
  await rendered.click(button(rendered, "slow"));
  await rendered.wait(() => read().speed === 0.25, "the least");
  expect(read().tickInterval).toBe(4000);
});

test("two providers over two sources on one page share nothing", async () => {
  const { fetch } = served(package_v1());
  const sources = await Promise.all([openReplaySource(PILOT, { fetch }), openReplaySource(PILOT, { fetch })]);
  expect(sources[0]).not.toBe(sources[1]);
  const a = await mount(sources[0], { tick: 0 });
  const b = await mount(sources[1], { tick: 2 });
  await a.rendered.wait(() => tickIs(a.read, 0) && a.read().feed === 2, "a at 0, with its feed");
  await b.rendered.wait(() => tickIs(b.read, 2) && b.read().feed === 3, "b at 2, with its feed");
  await a.rendered.click(button(a.rendered, "select 1"));
  await a.rendered.wait(() => a.read().selected === 1, "an agent selected in a");
  expect(b.read().selected).toBeNull();
  expect(b.read().tick).toBe(2);
  expect(a.read().feed).toBe(2);
  expect(b.read().feed).toBe(3);
});

test("a selection is one at a time, and the page is told of the view", async () => {
  const views: unknown[] = [];
  const source = await open(package_v1());
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 1 }} onViewChange={(view) => views.push(view)}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(tickIs(read, 1), "tick 1");
  await rendered.click(button(rendered, "select 1"));
  await rendered.wait(() => read().selected === 1, "agent 1");
  await rendered.click(button(rendered, "select tile"));
  await rendered.wait(() => read().tile !== null, "the tile");
  expect(read().selected).toBeNull();
  expect(views[views.length - 1]).toEqual({ tick: 1, agent: null, structure: { x: 1, y: 1 } });
  expect(views[0]).toEqual({ tick: 1, agent: null, structure: null });
  await rendered.click(button(rendered, "select 1"));
  await rendered.wait(() => read().selected === 1 && read().tile === null, "the agent, and no tile");
});

test("the older layout is read the same way", async () => {
  const { fetch } = served(package_legacy(), "https://example.com/replay_data/");
  const source = await openReplaySource("https://example.com/replay_data/", { fetch });
  await source.ready;
  const { rendered, read } = await mount(source, { tick: 2 }, 2);
  await rendered.wait(tickIs(read, 2), "tick 2");
  expect(read().agents).toEqual([0, 1, 2]);
  expect(read().title).toBe("Test Civilisation");
  expect(read().threshold).toBeNull();
  await rendered.wait(() => read().detail !== "unread", "the record");
  expect(read().detail).toMatchObject({ id: 2 });
});

test("the inspector's messages are those said up to the tick shown, with the partner asked for", async () => {
  const { rendered, read } = await mount(await open(package_v1()), { tick: 0 });
  await rendered.wait(() => Array.isArray(read().messages), "the messages at tick 0");
  expect(read().messages).toEqual([]);
  await rendered.click(button(rendered, "to 2"));
  await rendered.wait(() => read().tick === 2 && read().messages !== null, "the messages at tick 2");
  expect(read().messages).toEqual(["2:Hello", "2:To seven"]);
  await rendered.click(button(rendered, "with 1"));
  await rendered.wait(() => messagesOf(read)?.length === 1 && messagesOf(read)?.[0] === "2:Hello", "with agent 1, alone");
  await rendered.click(button(rendered, "with 2"));
  await rendered.wait(() => Array.isArray(messagesOf(read)) && messagesOf(read)?.length === 0, "with agent 2, who was told nothing");
});

test("a seek's feed holds the events up to its tick and not the next tick's", async () => {
  const { rendered, read } = await mount(await open(package_v1()), { tick: 0 });
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  // Tick 1 has no events of its own: its feed is tick 0's, without tick 2's
  await rendered.click(button(rendered, "to 1"));
  await rendered.wait(tickIs(read, 1), "tick 1");
  expect(read().feed).toBe(2);
});

test("an agent's file that cannot be read is said, and not taken for an absence", async () => {
  const files = package_v1();
  delete files["agents/0/chunk_000000_000002.json"];
  const { rendered, read } = await mount(await open(files), { tick: 0 }, 0);
  // Both are said together: which agents were asked for, and how the asking went
  await rendered.wait(() => read().detail === "failed" && read().agents !== null, "the failure, and for whom");
  expect(read().agents).toEqual([0]);
  expect(read().problem).toMatch(/agents\/0\/chunk_000000_000002\.json/);
});

test("under autoplay the first tick is shown before any other, after its own whole interval", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { fetch } = served(package_v1(), "https://example.com/data/pilot-001/", { "world/tick_000000.json": 1200 });
  const views: number[] = [];
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0, autoplay: true, speed: 1 }} onViewChange={(v) => views.push(v.tick ?? -1)}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await advance(1100);
  expect(read().agents).toBeNull();
  await advance(100);
  await rendered.wait(() => read().agents !== null, "the first tick, once its file is in");
  expect(read().tick).toBe(0);
  await advance(999);
  expect(read().tick).toBe(0);
  await advance(1);
  await rendered.wait(tickIs(read, 1), "tick 1");
  await advance(1000);
  await rendered.wait(tickIs(read, 2), "tick 2");
  expect(views.filter((t, i) => i === 0 || t !== views[i - 1])).toEqual([0, 1, 2]);
});

test("a seek that cannot be read while playing stops the play; a seek to the tick shown carries it on", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const files = package_v1();
  delete files["world/tick_000002.json"];
  const { rendered, read } = await mount(await open(files), { tick: 0, autoplay: true, speed: 1 });
  await rendered.wait(() => read().agents !== null && read().tick === 0, "tick 0 shown");
  await rendered.click(button(rendered, "to 2"));
  await rendered.wait(() => read().playing === false && read().problem !== null, "the play stopped by the failed seek");
  expect(read().problem).toMatch(/world\/tick_000002\.json/);
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => read().tick === 0 && read().problem === null, "back at tick 0");
  await rendered.click(button(rendered, "play"));
  await advance(1000);
  await rendered.wait(tickIs(read, 1), "tick 1 after a whole interval");
  await rendered.click(button(rendered, "to 2"));
  await rendered.wait(() => read().playing === false && read().problem !== null, "the failed seek stops it again");
  await advance(2000);
  expect(read().tick).toBe(1);
});

test("a seek to the tick already shown, while playing, carries the play on", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { rendered, read } = await mount(await open(package_v1()), { tick: 0, autoplay: true, speed: 1 });
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => read().playing === true, "still playing");
  await advance(1000);
  await rendered.wait(tickIs(read, 1), "tick 1");
});

test("a seek made while an earlier one is still loading does not let the earlier one's tick show", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { fetch, landed } = withDelayedBody(package_v1(), "world/tick_000002.json", 500);
  const views: number[] = [];
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0 }} onViewChange={(v) => views.push(v.tick ?? -1)}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  await rendered.click(button(rendered, "to 2"));
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => read().tick === 0 && read().feed === 2, "tick 0 again, at once");
  await advance(600);
  await landed();
  expect(read().tick).toBe(0);
  expect(views).not.toContain(2);
});

test("a change of speed while a tick is loading does not show that tick twice", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { fetch } = served(package_v1(), "https://example.com/data/pilot-001/", { "world/tick_000002.json": 300 });
  const views: number[] = [];
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0, autoplay: true, speed: 1 }} onViewChange={(v) => views.push(v.tick ?? -1)}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  await advance(1000);
  await rendered.wait(tickIs(read, 1), "tick 1, its next tick's file now loading for 300 ms");
  // Two changes of speed while tick 2 is loading, each arming the timer again for the same tick
  await advance(50);
  await rendered.click(button(rendered, "fast"));
  await advance(100);
  await rendered.click(button(rendered, "twice"));
  await advance(300);
  await rendered.wait(() => tickIs(read, 2) && read().feed === 3, "tick 2, with its feed");
  await advance(2000);
  await settle();
  expect(read().tick).toBe(2);
  expect(read().feed).toBe(3);
  expect(views.filter((t) => t === 2)).toHaveLength(1);
});

test("a seek made while the play is still gathering a tick's events does not mix them into the feed", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  // The next tick's files are fetched while the current one is shown; its events take longer than that
  const { fetch, landed } = withDelayedBody(package_v1(), "events/tick_000002.json", 1500);
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 1, autoplay: true, speed: 1 }}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(() => read().agents !== null && read().tick === 1, "tick 1 shown");
  await advance(1000);
  await rendered.wait(tickIs(read, 2), "tick 2 shown, its events still gathering");
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => read().tick === 0 && read().feed === 2, "tick 0, with its own events alone");
  // The superseded tick's events have landed, body and check and all: the feed still holds tick 0's alone
  await advance(700);
  await landed();
  expect(read().feed).toBe(2);
});

test("the inspector shows no other agent's record when the newly selected agent's file cannot be read", async () => {
  stubObservers();
  let refuse = true;
  const { fetch: serve } = served(package_v1());
  const fetch: typeof serve = async (input, init) =>
    refuse && String(input).endsWith("agents/1/chunk_000001_000002.json") ? new Response("", { status: 503 }) : serve(input, init);
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 2, agent: 0 }}>
      <AgentInspector />
      <Select id={1} />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  await rendered.wait(() => rendered.text().includes("Age:"), "agent 0's record");
  expect(rendered.text()).toContain("Agent 0");
  await rendered.click(button(rendered, "select 1"));
  await rendered.wait(() => rendered.text().includes("could not be read"), "the failure said in place of the record");
  expect(rendered.text()).not.toContain("Age:");
});

test("a pause while the next tick is loading holds it", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const { fetch, landed } = withDelayedBody(package_v1(), "world/tick_000001.json", 1500);
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0, autoplay: true, speed: 1 }}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  await advance(1100);
  expect(read().tick).toBe(0);
  await rendered.click(button(rendered, "play"));
  await rendered.wait(() => read().playing === false, "paused");
  // Past the landing of the delayed file whenever it set out (at the tick's own seeking, or before,
  // prefetched), its body read, and what that landing then does
  await advance(3000);
  await landed();
  expect(read().tick).toBe(0);
});

test("the inspector keeps no other agent's messages when the selected agent's conversations cannot be read, and names an absence as one", async () => {
  stubObservers();
  const files = package_v1();
  delete files["conversations/agent-1.json"];
  delete files["chronicle.json"];
  const manifest = files["manifest.json"] as { files: { conversations: { value: { agents: number[] } } } };
  manifest.files.conversations.value.agents = [0, 1];
  const source = await open(files);
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 2, agent: 0 }}>
      <AgentInspector />
      <Select id={1} />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  await rendered.wait(() => rendered.text().includes("Agent 0"), "agent 0's record");
  const tab = (name: string) => [...rendered.container.querySelectorAll("button")].find((b) => b.textContent?.trim() === name) as Element;
  await rendered.click(tab("Messages"));
  await rendered.wait(() => rendered.text().includes("Hello"), "agent 0's messages");
  await rendered.click(button(rendered, "select 1"));
  await rendered.wait(() => rendered.text().includes("Agent 1") && !rendered.text().includes("Hello"), "agent 1, with no messages of agent 0's under it");
  expect(rendered.text()).toContain("No interactions yet.");
  // An agent not yet born is absent, not unreadable, whatever else failed to read
  const absent = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0, agent: 1 }}>
      <AgentInspector />
    </ReplayProvider>,
  );
  mounted.push(absent);
  await absent.wait(() => absent.text().includes("not in this replay at tick 0"), "the absence in words");
  expect(absent.text()).not.toContain("could not be read");
});

test("a failure is not still said after the agent is found absent at another tick", async () => {
  stubObservers();
  let refuse = true;
  const { fetch: serve } = served(package_v1());
  const fetch: typeof serve = async (input, init) =>
    refuse && String(input).endsWith("agents/1/chunk_000001_000002.json") ? new Response("", { status: 503 }) : serve(input, init);
  const source = await openReplaySource(PILOT, { fetch });
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 1, agent: 1 }}>
      <AgentInspector />
      <Seek tick={0} />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  await rendered.wait(() => rendered.text().includes("could not be read"), "the failure said");
  await rendered.click(button(rendered, "seek 0"));
  await rendered.wait(() => rendered.text().includes("not in this replay at tick 0"), "the absence, in its own words");
  expect(rendered.text()).not.toContain("could not be read");
});

function Seek({ tick }: { tick: number }) {
  const { seekToTick } = useSimulation();
  return <button onClick={() => void seekToTick(tick)}>seek {tick}</button>;
}

test("on the map a tap selects what is under the finger, a drag pans, a second finger changes nothing, and the canvas takes the pointer and no touch scroll", async () => {
  stubObservers();
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(400);
  // jsdom refuses a capture of a pointer it does not know: the canvas's calls are watched, not made
  const captured: number[] = [];
  const released: number[] = [];
  vi.spyOn(Element.prototype, "setPointerCapture").mockImplementation((id: number) => {
    captured.push(id);
  });
  vi.spyOn(Element.prototype, "releasePointerCapture").mockImplementation((id: number) => {
    released.push(id);
  });
  const source = await open(package_v1());
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0 }}>
      <WorldCanvas />
      <Probe />
      <Seek tick={2} />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  const canvas = rendered.container.querySelector("canvas") as HTMLCanvasElement;
  const map = rendered.container.querySelector("[data-camera]") as HTMLElement;
  const camera = () => JSON.parse(map.dataset.camera ?? "{}") as { zoom: number; offsetX: number; offsetY: number };
  canvas.getBoundingClientRect = () => ({ left: 0, top: 0, width: 400, height: 400, right: 400, bottom: 400, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
  expect(canvas.style.touchAction).toBe("none");
  // The camera fits the 4 by 4 world into 400 px: zoom 3, 56 px of margin; agent 0 stands at tile (0, 0)
  expect(camera()).toEqual({ zoom: 3, offsetX: 56, offsetY: 56 });
  const pointer = (type: string, x: number, y: number, primary = true) =>
    canvas.dispatchEvent(
      new PointerEvent(type, {
        clientX: x,
        clientY: y,
        bubbles: true,
        cancelable: true,
        pointerId: primary ? 1 : 2,
        pointerType: "touch",
        isPrimary: primary,
        buttons: type === "pointerup" ? 0 : 1,
      }),
    );
  const act = (await import("react")).act;

  // A tap on the agent selects it, and only it
  await act(async () => {
    pointer("pointerdown", 92, 92);
    pointer("pointerup", 92, 92);
  });
  await rendered.wait(() => read().selected === 0, "agent 0 selected by a tap");
  expect(read().tile).toBeNull();
  expect(captured).toEqual([1]);
  expect(released).toEqual([1]);

  // A drag on empty ground pans the view by the drag, and the selection stands
  await act(async () => {
    pointer("pointerdown", 200, 200);
    pointer("pointermove", 250, 250);
    pointer("pointermove", 300, 300);
    expect(map.dataset.dragging).toBe("true");
    pointer("pointerup", 300, 300);
  });
  expect(camera()).toEqual({ zoom: 3, offsetX: 156, offsetY: 156 });
  expect(map.dataset.dragging).toBe("false");
  expect(read().selected).toBe(0);
  // The world moved with the finger: agent 0 now stands 100 px over
  await act(async () => {
    pointer("pointerdown", 192, 192);
    pointer("pointerup", 192, 192);
  });
  await flush();
  expect(read().selected).toBe(0);
  // A tap on empty ground, off the world, selects nothing and no tile
  await act(async () => {
    pointer("pointerdown", 380, 380);
    pointer("pointerup", 380, 380);
  });
  await rendered.wait(() => read().selected === null && read().tile === null, "nothing selected");

  // A second finger, while the first is down, changes nothing
  const before = camera();
  await act(async () => {
    pointer("pointerdown", 100, 100);
    pointer("pointerdown", 220, 220, false);
    pointer("pointermove", 260, 260, false);
    expect(camera()).toEqual(before);
    pointer("pointerup", 260, 260, false);
    expect(map.dataset.dragging).toBe("true");
    pointer("pointermove", 110, 110);
    pointer("pointerup", 110, 110);
  });
  expect(camera()).toEqual({ zoom: 3, offsetX: before.offsetX + 10, offsetY: before.offsetY + 10 });
  expect(map.dataset.dragging).toBe("false");

  // A release that ends no drag of the canvas's is no tap: nothing near the last drag's start is selected
  await rendered.click(button(rendered, "select 1"));
  await rendered.wait(() => read().selected === 1, "agent 1 selected from the feed");
  await act(async () => {
    pointer("pointerup", 101, 100);
  });
  await flush();
  expect(read().selected).toBe(1);

  // The buttons: zoom within the wheel's bounds, and back to the fitted view
  const zoomButton = (name: string) => [...rendered.container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === name) as Element;
  // About the centre of what is shown (the canvas is 400 by 400 in this test)
  const beforeZoom = camera();
  await rendered.click(zoomButton("Zoom in"));
  expect(camera()).toEqual({ zoom: 4.5, offsetX: 200 - (200 - beforeZoom.offsetX) * 1.5, offsetY: 200 - (200 - beforeZoom.offsetY) * 1.5 });
  for (let i = 0; i < 30; i++) await rendered.click(zoomButton("Zoom in"));
  expect(camera().zoom).toBe(10);
  for (let i = 0; i < 60; i++) await rendered.click(zoomButton("Zoom out"));
  expect(camera().zoom).toBe(0.3);
  await rendered.click(zoomButton("Fit to view"));
  expect(camera()).toEqual({ zoom: 3, offsetX: 56, offsetY: 56 });

  // At tick 2 a shelter stands at (1, 1): a tap on it selects its tile
  await rendered.click(button(rendered, "seek 2"));
  await rendered.wait(tickIs(read, 2), "tick 2");
  await act(async () => {
    pointer("pointerdown", 164, 164);
    pointer("pointerup", 164, 164);
  });
  await rendered.wait(() => read().tile !== null, "the shelter's tile");
  expect(read().tile).toEqual({ x: 1, y: 1 });
  expect(read().selected).toBeNull();
});


test("a tick's many upkeep events leave what the agents did in the feed, as one counted line per tick", async () => {
  const files = package_v1();
  // A tick with no events file had none; the others' counts are what the feed holds besides tick 2
  const others = [0, 1].map((tick) => ((files[`events/tick_${String(tick).padStart(6, "0")}.json`] as unknown[] | undefined)?.length ?? 0));
  // After the tick's five thoughts, as the engine orders them: 250 takings by structures, none of them an agent's
  const thoughts = Array.from({ length: 5 }, (_, i) => ({ type: "reasoning_step", tick: 2, timestamp: 2, agent_id: i % 2, data: { response: `Thought ${i}` } }));
  const takings = Array.from({ length: 250 }, (_, i) => ({
    type: "maintenance_consumed",
    tick: 2,
    timestamp: 2,
    agent_id: null,
    data: { structure_type: "path", position: { x: 1, y: 1 }, resource_type: i < 200 ? "material" : "water" },
  }));
  files["events/tick_000002.json"] = [...thoughts, ...takings];
  const { rendered, read } = await mount(await open(files), { tick: 2 });
  await rendered.wait(() => tickIs(read, 2) && read().feed === others[0] + others[1] + 5, "tick 2 with every other event of the feed, and none of the upkeep");
  expect(read().upkeep).toEqual([{ tick: 2, takings: 250, byResource: { material: 200, water: 50 } }]);
});


test("playing over ticks with upkeep counts one line per tick, and a seek and play again neither loses nor doubles one", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  const files = package_v1();
  for (const tick of [0, 1, 2]) {
    files[`events/tick_${String(tick).padStart(6, "0")}.json`] = [
      { type: "reasoning_step", tick, timestamp: tick, agent_id: 0, data: { response: `Thought of tick ${tick}` } },
      ...Array.from({ length: 250 + tick }, () => ({ type: "maintenance_consumed", tick, timestamp: tick, agent_id: null, data: { resource_type: "water" } })),
    ];
  }
  const source = await open(files);
  const rendered = await renderForTest(
    <ReplayProvider source={source} initial={{ tick: 0, autoplay: true, speed: 16 }}>
      <Probe />
    </ReplayProvider>,
  );
  mounted.push(rendered);
  const read = reader(rendered);
  const lines = () => (read().upkeep as { tick: number; takings: number }[]).map((line) => `${line.tick}:${line.takings}`);
  await rendered.wait(() => read().agents !== null, "tick 0 shown");
  expect(lines()).toEqual(["0:250"]);
  // A step of the fake clock shows at most one more tick (the timer for the next is armed by a
  // render, which an act's scope ends before), so the play is advanced a step at a time
  const playToTheEnd = async (what: string) => {
    for (let steps = 0; steps < 60 && !(tickIs(read, 2)() && read().playing === false); steps++) await advance(100);
    await rendered.wait(() => tickIs(read, 2)() && read().feed === 3 && read().playing === false, what);
  };
  await playToTheEnd("played to the last tick, its three thoughts in the feed");
  expect(lines()).toEqual(["0:250", "1:251", "2:252"]);
  // Back, and over again: each tick's line in place, none twice
  await rendered.click(button(rendered, "to 0"));
  await rendered.wait(() => tickIs(read, 0)() && read().feed === 1, "back at tick 0");
  expect(lines()).toEqual(["0:250"]);
  await rendered.click(button(rendered, "play"));
  await playToTheEnd("played to the last tick again");
  expect(lines()).toEqual(["0:250", "1:251", "2:252"]);
});
