/**
 * @vitest-environment jsdom
 *
 * Tests for the viewer as a page mounts it: what it says when a package
 * cannot be opened or a file cannot be read, that recorded text stays text,
 * and that the panel and the filter asked for are the first shown.
 */

import { type ReactElement, useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplayViewer, type ReplayViewerProps } from "./ReplayViewer";
import { open, package_v1, served } from "./fixtures";
import { type Rendered, flush, renderForTest, stubObservers } from "./renderForTest";
import { ViewBoundary } from "./Boundary";
import { useSimulation } from "../simulation/context";
import { BusEventType } from "../types";

stubObservers();

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

const tickShown = (container: HTMLElement, within = "") =>
  container.querySelector(`${within} [aria-label="Timeline"]`)?.getAttribute("aria-valuenow");
/** The feed's rows, the empty state ("Waiting for events..."), which is a child of the list too, left out. */
const feedRows = (rendered: Rendered) =>
  [...rendered.container.querySelectorAll("[data-testid='feed'] > div")]
    .filter((row) => !row.textContent?.includes("Waiting for events"))
    .map((row) => row.textContent?.replace(/\s+/g, " ").trim() ?? "");

async function mount(element: ReactElement) {
  const rendered = await renderForTest(element);
  return rendered;
}

test("a package of a format the viewer does not know is refused in words", async () => {
  const files = package_v1();
  files["manifest.json"] = { ...(files["manifest.json"] as object), format: "someone-elses-replay" };
  vi.stubGlobal("fetch", served(files).fetch);
  const rendered = await mount(<ReplayViewer replay="/data/pilot-001/" base="https://example.com/replay/" />);
  await rendered.wait(() => rendered.container.querySelector('[role="alert"]') !== null, "the refusal");
  expect(rendered.container.querySelector('[data-testid="replay-problem"]')?.textContent).toMatch(
    /it says it is someone-elses-replay version 1, and this viewer reads agentciv-replay version 1 \(manifest\.json\)/,
  );
  expect(rendered.text()).toMatch(/could not be opened/);
  expect(rendered.container.querySelector('[data-testid="replay-viewer"]')).toBeNull();
});

test("a package that is not there is named, not shown as an empty viewer", async () => {
  vi.stubGlobal("fetch", served({}).fetch);
  const rendered = await mount(<ReplayViewer replay="https://example.com/data/nowhere/" />);
  await rendered.wait(() => rendered.container.querySelector('[role="alert"]') !== null, "the refusal");
  expect(rendered.text()).toMatch(/there is no such file \(manifest\.json\)/);
});

test("without a replay linked, the page says how to link one", async () => {
  const rendered = await mount(<ReplayViewer />);
  await rendered.wait(() => rendered.container.querySelector('[role="alert"]') !== null, "the words");
  expect(rendered.text()).toMatch(/no replay is linked: pass \?replay=/);
});

test("a tick whose file is missing is named while the view carries on, until dismissed", async () => {
  const files = package_v1();
  delete files["world/tick_000002.json"];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 1 }} />);
  await rendered.wait(() => tickShown(rendered.container) === "1", "tick 1 shown");
  const latest = [...rendered.container.querySelectorAll("button")].find((b) => b.textContent?.includes("LATEST"));
  expect(latest).toBeTruthy();
  await rendered.click(latest as Element);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="replay-problem-bar"]') !== null, "the problem bar");
  const bar = rendered.container.querySelector('[data-testid="replay-problem-bar"]');
  expect(bar?.textContent).toMatch(/world\/tick_000002\.json/);
  expect(tickShown(rendered.container)).toBe("1");
  await rendered.click(bar?.querySelector("button") as Element);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="replay-problem-bar"]') === null, "the bar gone");
  expect(tickShown(rendered.container)).toBe("1");
});

test("a dismissed failure is said again after a good read", async () => {
  const files = package_v1();
  delete files["world/tick_000002.json"];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 0 }} />);
  await rendered.wait(() => tickShown(rendered.container) === "0", "tick 0 shown");
  const bar = () => rendered.container.querySelector('[data-testid="replay-problem-bar"]');
  const timeline = () => rendered.container.querySelector('[aria-label="Timeline"]') as Element;
  await rendered.press(timeline(), "End");
  await rendered.wait(() => bar() !== null, "the failure said");
  await rendered.click(bar()?.querySelector("button") as Element);
  await rendered.wait(() => bar() === null, "dismissed");
  await rendered.press(timeline(), "Home");
  await rendered.wait(() => tickShown(rendered.container) === "0", "a good read");
  await rendered.press(timeline(), "End");
  await rendered.wait(() => bar() !== null, "said again");
});

test("a later failure to read is said after an earlier one was dismissed", async () => {
  const files = package_v1();
  delete files["chronicle.json"];
  delete files["world/tick_000002.json"];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 1 }} />);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="replay-problem-bar"]') !== null, "the chronicle's problem");
  const bar = () => rendered.container.querySelector('[data-testid="replay-problem-bar"]');
  expect(bar()?.textContent).toMatch(/chronicle\.json/);
  await rendered.click(bar()?.querySelector("button") as Element);
  await rendered.wait(() => bar() === null, "dismissed");
  const latest = [...rendered.container.querySelectorAll("button")].find((b) => b.textContent?.includes("LATEST")) as Element;
  await rendered.click(latest);
  await rendered.wait(() => bar() !== null, "the world's problem");
  expect(bar()?.textContent).toMatch(/world\/tick_000002\.json/);
});

test("the inspector keeps no record of another tick when the agent's file cannot be read", async () => {
  const files = package_v1();
  delete files["agents/0/chunk_000000_000002.json"];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 0, agent: 0, panel: "inspector" }} />);
  await rendered.wait(() => rendered.text().includes("could not be read"), "the failure said");
  expect(rendered.text()).toContain("Agent 0's record could not be read");
  expect(rendered.text()).not.toContain("Age:");
});

test("an event without its data is drawn in the feed as the record allows, not thrown on", async () => {
  const files = package_v1();
  files["events/tick_000002.json"] = [{ type: "message_sent", tick: 2, agent_id: 0 }, { type: "reasoning_step", tick: 2, agent_id: 1 }];
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("Agent 0 → all:"), "the message without its data, to all as the record leaves it");
  expect(rendered.text()).toContain("Agent 1: thinking...");
  expect(rendered.container.querySelector('[data-testid="fishbowl-failed"]')).toBeNull();
});

test("recorded text with markup in it is shown as text, never as markup", async () => {
  const files = package_v1();
  files["events/tick_000002.json"] = [
    {
      type: "reasoning_step",
      tick: 2,
      timestamp: 3,
      agent_id: 0,
      data: { step: 0, response: '<img src=x onerror="alert(1)"><script>alert(2)</script>' },
    },
    { type: "message_sent", tick: 2, timestamp: 4, agent_id: 1, data: { receiver_id: 0, content: '<b onclick="alert(3)">hi</b>' } },
  ];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("<script>alert(2)</script>"), "the thought in the feed");
  expect(rendered.container.querySelector("img")).toBeNull();
  expect(rendered.container.querySelector("script")).toBeNull();
  expect(rendered.container.querySelector("b")).toBeNull();
  expect(rendered.container.querySelector("[onclick]")).toBeNull();
  expect(rendered.text()).toContain('<img src=x onerror="alert(1)">');
});

test("in a replay a milestone is celebrated as its tick arrives in play, not when a paused view is taken to it", async () => {
  const source = await open(package_v1());
  const overlay = (container: HTMLElement) => container.querySelector(".pointer-events-auto.absolute.inset-0.z-20");
  // Paused: neither the tick shown first nor one sought to celebrates
  const paused = await mount(<ReplayViewer source={source} initial={{ tick: 0 }} />);
  await paused.wait(() => tickShown(paused.container) === "0", "tick 0 shown");
  await paused.flush();
  expect(overlay(paused.container)).toBeNull();
  await paused.press(paused.container.querySelector('[aria-label="Timeline"]') as Element, "End");
  await paused.wait(() => tickShown(paused.container) === "2", "tick 2 shown");
  await paused.flush();
  expect(overlay(paused.container)).toBeNull();
  // Playing: the first tick's milestone, once, and not again on a seek back to the same tick
  const playing = await mount(<ReplayViewer source={await open(package_v1())} initial={{ tick:0, autoplay: true, speed: 0.25 }} />);
  await playing.wait(() => overlay(playing.container) !== null, "the celebration at tick 0");
  expect(overlay(playing.container)?.textContent).toContain("First contact");
  await playing.click(overlay(playing.container)?.querySelector("button") as Element);
  await playing.wait(() => overlay(playing.container) === null, "dismissed");
  await playing.press(playing.container.querySelector('[aria-label="Timeline"]') as Element, "Home");
  await playing.flush();
  expect(overlay(playing.container)).toBeNull();
  // Playing from tick 1: the milestone of tick 0, gathered into the feed, is not celebrated, at rest or as the play goes on
  const later = await mount(<ReplayViewer source={await open(package_v1())} initial={{ tick: 1, autoplay: true, speed: 16 }} />);
  await later.wait(() => tickShown(later.container) === "1", "tick 1 shown");
  await later.flush();
  expect(overlay(later.container)).toBeNull();
  await later.wait(() => tickShown(later.container) === "2", "played on to tick 2");
  await later.flush();
  expect(overlay(later.container)).toBeNull();
});

test("a thought or a message cut short in the feed opens whole, as recorded, and closes again", async () => {
  const files = package_v1();
  const longThought = "T".repeat(300) + "<b>as written</b>";
  const longMessage = "M".repeat(150);
  files["events/tick_000002.json"] = [
    { type: "reasoning_step", tick: 2, timestamp: 3, agent_id: 0, data: { step: 0, response: longThought } },
    { type: "message_sent", tick: 2, timestamp: 4, agent_id: 1, data: { receiver_id: 0, content: longMessage } },
  ];
  const source = await open(files);
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("TTT"), "the feed");
  const toggles = () => [...rendered.container.querySelectorAll("button")].filter((b) => /^(Show whole|Show less)$/.test(b.textContent ?? ""));
  expect(toggles()).toHaveLength(2);
  expect(rendered.text()).not.toContain(longThought);
  expect(rendered.text()).toContain("...");
  await rendered.click(toggles()[0]);
  await rendered.wait(() => rendered.text().includes(longThought), "the whole thought");
  expect(toggles()[0].textContent).toBe("Show less");
  expect(toggles()[0].getAttribute("aria-expanded")).toBe("true");
  await rendered.click(toggles()[0]);
  await rendered.wait(() => !rendered.text().includes(longThought), "cut short again");
  await rendered.click(toggles()[1]);
  await rendered.wait(() => rendered.text().includes(longMessage), "the whole message");
  // Both open at once, each its own
  await rendered.click(toggles()[0]);
  await rendered.wait(() => rendered.text().includes(longThought) && rendered.text().includes(longMessage), "both whole");
  expect(toggles().every((b) => b.textContent === "Show less")).toBe(true);
  expect(rendered.container.querySelector("b")).toBeNull();
  // Each button names the text it opens
  const controls = toggles().map((b) => b.getAttribute("aria-controls"));
  expect(new Set(controls).size).toBe(2);
  expect(controls.every((id) => rendered.container.querySelector(`[id="${id}"]`) !== null)).toBe(true);
  // An entry gone from the feed and gathered again is closed, as the record is met afresh
  const timeline = () => rendered.container.querySelector('[aria-label="Timeline"]') as Element;
  await rendered.press(timeline(), "Home");
  await rendered.wait(() => tickShown(rendered.container) === "0", "tick 0");
  await rendered.press(timeline(), "End");
  await rendered.wait(() => tickShown(rendered.container) === "2" && toggles().length === 2, "tick 2 again");
  expect(toggles().every((b) => b.textContent === "Show whole")).toBe(true);
});

test("a source given is mounted once, and the page is told of the view once", async () => {
  const views: { tick?: number | null }[] = [];
  const rendered = await mount(<ReplayViewer source={await open(package_v1())} initial={{ tick: 0 }} onViewChange={(v) => views.push(v)} />);
  await rendered.wait(() => tickShown(rendered.container) === "0", "tick 0 shown");
  // Told of it at least once; and, after a few turns in which the tick's world lands, still only once
  await rendered.wait(() => views.some((v) => v.tick === 0), "the page told of tick 0");
  for (let turns = 0; turns < 5; turns++) await rendered.flush();
  expect(views.filter((v) => v.tick === 0)).toHaveLength(1);
});

test("two viewers on one page, each over its own source, show their own tick", async () => {
  const [a, b] = await Promise.all([open(package_v1()), open(package_v1())]);
  const rendered = await mount(
    <div>
      <div data-testid="a">
        <ReplayViewer source={a} initial={{ tick: 0 }} />
      </div>
      <div data-testid="b">
        <ReplayViewer source={b} initial={{ tick: 2 }} />
      </div>
    </div>,
  );
  await rendered.wait(() => tickShown(rendered.container, '[data-testid="a"]') === "0" && tickShown(rendered.container, '[data-testid="b"]') === "2", "both at their ticks");
  expect(tickShown(rendered.container, '[data-testid="a"]')).toBe("0");
  expect(tickShown(rendered.container, '[data-testid="b"]')).toBe("2");
});

test("a tick the fishbowl cannot draw is said, and another tick is another try", async () => {
  function Thrower(): never {
    throw new Error("a world file unlike any the viewer draws");
  }
  function Host() {
    const [tick, setTick] = useState(1);
    return (
      <>
        <ViewBoundary resetKey={tick} what="a part" fallback={() => <span data-testid="failed">said</span>}>
          {tick === 1 ? <Thrower /> : <span data-testid="drawn">drawn</span>}
        </ViewBoundary>
        <button onClick={() => setTick(2)}>next tick</button>
      </>
    );
  }
  const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
  try {
    const rendered = await renderForTest(<Host />);
    await rendered.wait(() => rendered.container.querySelector('[data-testid="failed"]') !== null, "the words");
    expect(rendered.text()).toContain("said");
    expect(error.mock.calls.some((call) => String(call[0]).startsWith("a part could not be drawn:"))).toBe(true);
    // Another tick: drawn again
    await rendered.click([...rendered.container.querySelectorAll("button")].find((b) => b.textContent === "next tick") as Element);
    await rendered.wait(() => rendered.container.querySelector('[data-testid="drawn"]') !== null, "drawn for the next tick");
    expect(rendered.container.querySelector('[data-testid="failed"]')).toBeNull();
    await rendered.unmount();
  } finally {
    error.mockRestore();
  }
});

test("a package whose preparation is still awaiting a file when the address changes does not land over the newer one", async () => {
  const a = package_v1();
  const b = package_v1();
  (b["manifest.json"] as { experiment: { title: unknown } }).experiment.title = { value: "Package B", source: "supplied by the operator" };
  const serveA = served(a, "https://example.com/a/");
  const serveB = served(b, "https://example.com/b/");
  const fetch = async (input: string | URL, init?: RequestInit) =>
    String(input).includes("/a/") ? serveA.fetch(input, init) : serveB.fetch(input, init);
  vi.stubGlobal("fetch", fetch);
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  function Title() {
    const { replayInfo } = useSimulation();
    return <span data-testid="title">{replayInfo?.title}</span>;
  }
  function Host() {
    const [which, setWhich] = useState<"a" | "b">("a");
    return (
      <>
        <ReplayViewer
          replay={`https://example.com/${which}/manifest.json`}
          prepare={async (source) => {
            if (source.manifestUrl.includes("/a/")) await gate;
            return { initial: { tick: 0 } };
          }}
          header={<Title />}
        />
        <button onClick={() => setWhich("b")}>switch</button>
      </>
    );
  }
  const rendered = await renderForTest(<Host />);
  try {
    await rendered.click([...rendered.container.querySelectorAll("button")].find((b) => b.textContent === "switch") as Element);
    await rendered.wait(() => rendered.text().includes("Package B"), "package B shown");
    release();
    await flush();
    await flush();
    expect(rendered.text()).toContain("Package B");
    expect(rendered.text()).not.toContain("Pilot <b>one</b>");
  } finally {
    await rendered.unmount();
  }
});

const tickReports = () => {
  const files = package_v1();
  // A section as the engine writes it, an object; and as JSON text, should one arrive so
  files["events/tick_000001.json"] = [
    {
      type: "watcher_tick_report",
      tick: 1,
      agent_id: null,
      data: { tick: 1, population: '{"total": 1}', structures: '{"total": 1}', communication: '{"messages_sent": 0}' },
    },
  ];
  files["events/tick_000002.json"] = [
    {
      type: "watcher_tick_report",
      tick: 2,
      agent_id: null,
      data: { tick: 2, population: { total: 2 }, structures: { total: 1 }, communication: { messages_sent: 1 } },
    },
  ];
  return files;
};

test("a watcher's tick report is a line of its figures in the feed, read as the run wrote it", async () => {
  const rendered = await mount(<ReplayViewer source={await open(tickReports())} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("Tick report: 2 agents, 1 structure, 1 message"), "the report of tick 2, one line");
  expect(rendered.text()).not.toContain("watcher_tick_report");
});

test("the chronicle lists each tick report by the figures it holds, as objects or as JSON text", async () => {
  const rendered = await mount(<ReplayViewer source={await open(tickReports())} initial={{ tick: 2, panel: "chronicle" }} />);
  await rendered.wait(() => rendered.text().includes("2 agents · 1 message · 1 structure"), "the reports of both ticks");
  expect(rendered.text()).toMatch(/1 agent · 1 structure/);
  expect(rendered.text()).not.toContain("? agents");
});


test("the feed shows a tick's upkeep as one counted line after the tick's events, never one line per taking", async () => {
  const files = package_v1();
  files["events/tick_000002.json"] = [
    { type: "reasoning_step", tick: 2, timestamp: 2, agent_id: 0, data: { response: "A first thought before the upkeep" } },
    { type: "maintenance_consumed", tick: 2, timestamp: 2.1, agent_id: null, data: { structure_type: "shelter", resource_type: "material" } },
    { type: "reasoning_step", tick: 2, timestamp: 2.2, agent_id: 0, data: { response: "A second thought, still before the last upkeep" } },
    ...Array.from({ length: 6 }, (_, i) => ({ type: "maintenance_consumed", tick: 2, timestamp: 2.3, agent_id: null, data: { structure_type: "shelter", resource_type: i < 4 ? "material" : "food" } })),
    // The tick's own bookend, which the feed hides: the line is placed by what the feed shows
    { type: "tick_end", tick: 2, timestamp: 3, agent_id: null, data: { tick: 2 } },
  ];
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("Upkeep taken by structures in tick 2: 7"), "the counted line");
  const text = rendered.text();
  expect(text).toContain("food ×2, material ×5 · counted from the tick's events");
  expect(text).not.toContain("maintenance_consumed");
  expect(text.match(/Upkeep taken by structures/g)).toHaveLength(1);
  // Once, after the tick's last shown event, though the upkeep came between the thoughts too
  expect(text.indexOf("A second thought, still before the last upkeep")).toBeLessThan(text.indexOf("Upkeep taken by structures in tick 2"));
  await rendered.unmount();

  // The filter is the page's to set, as its address says it
  const reasoning = await mount(<ReplayViewer source={await open(files)} prepare={() => ({ initial: { tick: 2 }, filter: "reasoning" })} />);
  await reasoning.wait(() => reasoning.text().includes("A second thought, still before the last upkeep"), "the thought under its filter");
  expect(reasoning.text()).not.toContain("Upkeep taken by structures");
  await reasoning.unmount();
});

test("the feed hides an agent's turn bookends, as it hides a tick's, and says a change of wellbeing in words", async () => {
  const files = package_v1();
  files["events/tick_000002.json"] = [
    { type: "agentic_turn_start", tick: 2, timestamp: 2, agent_id: 0, data: { backend: "default", triggers: ["tick"] } },
    { type: "reasoning_step", tick: 2, timestamp: 2, agent_id: 0, data: { response: "A thought between the bookends" } },
    // As the engine records a decay: three decimals, 0.005 a tick, which a rounded line would flatten
    { type: "wellbeing_changed", tick: 2, timestamp: 2, agent_id: 5, data: { old: 1.0, new: 0.995, cause: "decay" } },
    { type: "wellbeing_changed", tick: 2, timestamp: 2, agent_id: 1, data: { old: 0.4, new: 0.62, cause: "interaction" } },
    { type: "agentic_turn_end", tick: 2, timestamp: 2, agent_id: 0, data: { reason: "step_cap", steps: 4, actions_count: 4 } },
  ];
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("A thought between the bookends"), "the thought");
  const text = rendered.text();
  expect(text).not.toContain("agentic_turn_start");
  expect(text).not.toContain("agentic_turn_end");
  expect(text).toContain("Agent 5's wellbeing fell from 1 to 0.995 (decay)");
  expect(text).toContain("Agent 1's wellbeing rose from 0.4 to 0.62 (interaction)");
  await rendered.unmount();
});

test("every event type the engine records is said in words in the feed: none is shown as its type's name", async () => {
  const hidden = new Set(["tick_start", "tick_end", "agentic_turn_start", "agentic_turn_end", "maintenance_consumed"]);
  // One event of each type, with the fields the engine writes where the line would read them
  const sample: Record<string, Record<string, unknown>> = {
    reasoning_step: { response: "A thought" },
    action_taken: { action: "read_marker", reasoning: "A marker was here" },
    observation: { observation: "You are at (1, 1)." },
    message_sent: { receiver_id: 1, content: "Hello there" },
    message_received: { sender_id: 0, content: "Hello there" },
    goal_set: { goal: "Build a shelter" },
    goal_completed: { goal: "Build a shelter" },
    plan_updated: { plan: ["gather", "build"] },
    agent_named: { name: "Roof" },
    structure_built: { position: { x: 1, y: 1 }, structure_type: "shelter", custom_name: null, custom_description: null },
    // As the engine writes these two: a composition that failed names what it tried; a structure
    // decay was the end of names who built it, and has no health left to give
    structure_decayed: { position: { x: 1, y: 1 }, structure_type: "shelter", builder_id: 3 },
    structure_discovered: { position: { x: 1, y: 1 }, structure_type: "shelter" },
    composition_discovered: { output_name: "brick", description: "Clay and fire" },
    composition_failed: { inputs: ["clay", "water"] },
    innovation_succeeded: { name: "kiln", description: "A hot house" },
    innovation_failed: { description: "It collapsed" },
    specialisation_gained: { activity: "gathering", count: 12 },
    resource_stored: { resource_type: "material", position: { x: 4, y: 0 } },
    resource_consumed: { resource_type: "water" },
    resource_given: { resource_type: "material", target_agent_id: 2 },
    marker_read: { position: { x: 14, y: 0 } },
    structure_repaired: { structure_type: "marker", custom_name: null, position: { x: 14, y: 0 }, health: 1.0 },
    rule_proposed: { rule_id: 0, text: "Share what you gather" },
    rule_accepted: { rule_id: 0, adoption_rate: 0.6 },
    rule_established: { rule_id: 0, text: "Share what you gather", adoption_rate: 0.6 },
    wellbeing_changed: { old: 1.0, new: 0.995, cause: "decay" },
    environmental_shift: { severity: "drought" },
    needs_critical: { need: "food", level: 0.286 },
    agent_arrived: { position: { x: 13, y: 7 } },
    agent_gathered: { resource_type: "food", amount: 1 },
    agent_moved: { to: { x: 2, y: 1 } },
    crowding_effect: { tile: { x: 1, y: 1 }, factor: 0.8 },
    degradation_changed: { old: 0.1, new: 0.2 },
    deterministic_action: { action: "wait", reasoning: "Nothing left to do" },
    watcher_tick_report: { tick: 2, population: { total: 2 }, structures: { total: 1 }, communication: { messages_sent: 1 } },
    watcher_narrative: { text: "[Tick 2] Two agents met.", source: "chronicler" },
    watcher_milestone: { name: "First words", commentary: "Two met.", tick: 2 },
  };
  // What each line says for its sample: the words, and every figure and place the record holds
  const said: Record<string, string> = {
    reasoning_step: "Agent 1: A thought",
    action_taken: "Agent 1: read marker",
    observation: "Agent 1 observed: You are at (1, 1).",
    message_sent: "Agent 1 → Agent 1: Hello there",
    message_received: "Agent 1 received message",
    goal_set: "Agent 1 set goal: Build a shelter",
    goal_completed: "Agent 1 completed goal: Build a shelter",
    plan_updated: "Agent 1 updated plan",
    agent_named: "Agent 1 gave itself the name Roof",
    structure_built: "Agent 1 built shelter",
    structure_decayed: "A shelter at (1, 1) built by Agent 3 was lost to decay",
    structure_discovered: "A shelter was discovered at (1, 1)",
    composition_discovered: "Agent 1 discovered composition: brick",
    composition_failed: "Agent 1: a composition from clay and water failed",
    innovation_succeeded: "Agent 1 innovated: kiln",
    innovation_failed: "Agent 1 innovation attempt failed",
    specialisation_gained: "Agent 1 specialised in gathering",
    resource_stored: "Agent 1 stored material at (4, 0)",
    resource_consumed: "Agent 1 consumed water",
    resource_given: "Agent 1 gave material to Agent 2",
    marker_read: "Agent 1 read a marker at (14, 0)",
    structure_repaired: "Agent 1 repaired marker at (14, 0), health 1",
    rule_proposed: "Agent 1 proposed rule 0: Share what you gather",
    rule_accepted: "Agent 1 accepted rule 0 (adoption rate 0.6)",
    rule_established: "Rule 0 established (adoption rate 0.6): Share what you gather",
    wellbeing_changed: "Agent 1's wellbeing fell from 1 to 0.995 (decay)",
    environmental_shift: "An environmental shift (drought)",
    needs_critical: "Agent 1's food is critical (0.286)",
    agent_arrived: "Agent 1 arrived at (13, 7)",
    agent_gathered: "Agent 1 gathered food 1",
    agent_moved: "Agent 1 moved to (2, 1)",
    crowding_effect: "Crowding at (1, 1) (×0.8)",
    degradation_changed: "Agent 1's degradation changed from 0.1 to 0.2",
    deterministic_action: "Agent 1: wait, by the engine",
    watcher_tick_report: "Tick report: 2 agents, 1 structure, 1 message",
    watcher_narrative: "[Tick 2] Two agents met.",
    watcher_milestone: "Milestone: First words",
  };
  // Every type the frontend names, and every type a run has been seen to write: their union
  const types = [...new Set([...Object.values(BusEventType), ...Object.keys(sample)])].filter((type) => !hidden.has(type));
  expect(Object.keys(sample).sort()).toEqual([...types].sort());
  expect(Object.keys(said).sort()).toEqual([...types].sort());
  const files = package_v1();
  files["events/tick_000002.json"] = types.map((type, i) => ({ type, tick: 2, timestamp: 2 + i / 100, agent_id: 1, data: sample[type] }));
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("A thought"), "the feed");
  const rows = feedRows(rendered);
  expect(rows.length).toBeGreaterThan(types.length - 6);
  const raw = types.filter((type) => rows.some((row) => new RegExp(`: ${type}\\b`).test(row)));
  expect(raw).toEqual([]);
  // Each said with what it holds; a type missing its words, or dropping a figure or a place, is named
  const unsaid = types.filter((type) => !rows.some((row) => row.includes(said[type])));
  expect(unsaid).toEqual([]);
  await rendered.unmount();

  // The settlement's doings are building events: under that filter they show, and not under reasoning
  const building = ["structure_repaired", "resource_given", "marker_read", "rule_proposed", "rule_accepted", "rule_established", "resource_stored", "resource_consumed", "structure_decayed"];
  const under = async (filter: "building" | "reasoning") => {
    const shown = await mount(<ReplayViewer source={await open(files)} prepare={() => ({ initial: { tick: 2 }, filter })} />);
    await shown.wait(() => feedRows(shown).length > 0, "the feed's rows under its filter");
    const text = shown.text();
    await shown.unmount();
    return text;
  };
  const built = await under("building");
  const thought = await under("reasoning");
  for (const type of building) {
    expect(built).toContain(said[type]);
    expect(thought).not.toContain(said[type]);
  }
});

test("a rule's text, cut short in the feed as a thought is, opens whole as recorded", async () => {
  const files = package_v1();
  const text = "Rule " + "Share what you gather with whoever has none. ".repeat(8);
  files["events/tick_000002.json"] = [{ type: "rule_proposed", tick: 2, timestamp: 2, agent_id: 1, data: { rule_id: 0, text } }];
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("proposed rule 0: Rule Share"), "the rule, cut short");
  expect(rendered.text()).not.toContain(text);
  const row = [...rendered.container.querySelectorAll("[data-testid='feed'] > div")].find((r) => r.textContent?.includes("proposed rule 0")) as HTMLElement;
  await rendered.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Show whole") as Element);
  expect(rendered.text()).toContain(`proposed rule 0: ${text}`);
  await rendered.click([...row.querySelectorAll("button")].find((b) => b.textContent === "Show less") as Element);
  expect(rendered.text()).not.toContain(text);
  await rendered.unmount();
});

test("the upkeep line follows the last event the feed shows, not the last it holds, when a filter hides that one", async () => {
  const files = package_v1();
  files["events/tick_000002.json"] = [
    { type: "reasoning_step", tick: 2, timestamp: 2, agent_id: 0, data: { response: "The thought before the upkeep" } },
    ...Array.from({ length: 3 }, () => ({ type: "maintenance_consumed", tick: 2, timestamp: 2.1, agent_id: null, data: { resource_type: "food" } })),
    { type: "message_sent", tick: 2, timestamp: 2.2, agent_id: 0, data: { receiver_id: -1, content: "The last event, which a filter will hide" } },
  ];
  const rendered = await mount(<ReplayViewer source={await open(files)} initial={{ tick: 2 }} />);
  await rendered.wait(() => rendered.text().includes("The last event, which a filter will hide"), "the whole feed");
  // Conversations off: the message goes, and the line is placed after the thought, the last event shown
  // The feed's own chip, not a tab of the inspector that shares the word
  await rendered.click(
    [...rendered.container.querySelectorAll("button.rounded-full")].find((b) => b.textContent === "Conversations") as Element,
  );
  // The spotlight shows the message whatever the feed's filter: the feed's rows are what is asked
  await rendered.wait(() => feedRows(rendered).every((row) => !row.includes("The last event, which a filter will hide")), "the message gone from the feed");
  const rows = feedRows(rendered);
  expect(rows.filter((row) => row.includes("Upkeep taken by structures in tick 2: 3"))).toHaveLength(1);
  expect(rows[rows.length - 1]).toContain("Upkeep taken by structures in tick 2: 3");
  expect(rows[rows.length - 2]).toContain("The thought before the upkeep");
  await rendered.unmount();
});
