/**
 * @vitest-environment jsdom
 *
 * Tests for the viewer as a page mounts it: what it says when a package
 * cannot be opened or a file cannot be read, that recorded text stays text,
 * and that the panel and the filter asked for are the first shown.
 */

import { type ReactElement } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplayViewer, type ReplayViewerProps } from "./ReplayViewer";
import { open, package_v1, served } from "./fixtures";
import { renderForTest, stubObservers } from "./renderForTest";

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
  const rendered = await mount(<ReplayViewer source={source} initial={{ tick: 0, agent: 0 }} initialPanel="inspector" />);
  await rendered.wait(() => rendered.text().includes("could not be read"), "the failure said");
  expect(rendered.text()).toContain("Agent 0's record could not be read");
  expect(rendered.text()).not.toContain("Age:");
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
  // Playing from a later tick: an earlier tick's milestone in the gathered feed is not celebrated
  const later = await mount(<ReplayViewer source={await open(package_v1())} initial={{ tick: 2, autoplay: true, speed: 0.25 }} />);
  await later.wait(() => tickShown(later.container) === "2", "tick 2 shown");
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
  await rendered.flush();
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
