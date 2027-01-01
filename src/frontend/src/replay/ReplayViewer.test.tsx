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
import { flush, renderForTest, stubObservers } from "./renderForTest";
import { ViewBoundary } from "./Boundary";
import { useSimulation } from "../simulation/context";

stubObservers();

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

const tickShown = (container: HTMLElement, within = "") =>
  container.querySelector(`${within} [aria-label="Timeline"]`)?.getAttribute("aria-valuenow");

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
