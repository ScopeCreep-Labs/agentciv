/**
 * The fishbowl's boundary, through the page: a tick the layout cannot draw is
 * said with the way to another tick, and that tick draws again, even while
 * the failed tick's feed is still on show.
 *
 * @vitest-environment jsdom
 */

import { afterEach, expect, test, vi } from "vitest";

// What the mocked layout fails on, set by each test: the ticks it cannot draw, and whether the
// feed of those ticks fails it too (as the feed of the failed tick stays on show after a seek)
const fails = vi.hoisted(() => ({ ticks: [2], inFeed: true }));

// A layout that draws nothing but its tick, and throws for the ticks set above
vi.mock("../components/fishbowl/FishbowlLayout", () => ({
  default: function Layout() {
    const { currentTick, feedEvents } = MockContext.useSimulation();
    if (fails.ticks.includes(currentTick) || (fails.inFeed && feedEvents.some((e: { tick: number }) => fails.ticks.includes(e.tick)))) {
      throw new Error("a record the layout cannot draw");
    }
    return <p data-testid="drawn">drawn for tick {currentTick}</p>;
  },
}));
import * as MockContext from "../simulation/context";
import ReplayApp from "./ReplayApp";
import { package_v1, PILOT, served } from "../replay/fixtures";
import { type Rendered, renderForTest, stubObservers } from "../replay/renderForTest";

const mounted: Rendered[] = [];
afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

test("a tick the fishbowl cannot draw is said with a way to another tick, which draws again", async () => {
  stubObservers();
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  vi.spyOn(console, "info").mockImplementation(() => undefined);
  vi.stubGlobal("fetch", served(package_v1()).fetch);
  window.history.replaceState(null, "", `/?replay=${encodeURIComponent(PILOT)}&tick=1`);
  const rendered = await renderForTest(<ReplayApp />);
  mounted.push(rendered);
  const failed = () => rendered.container.querySelector('[data-testid="fishbowl-failed"]') !== null;
  const drawn = () => rendered.container.querySelector('[data-testid="drawn"]')?.textContent ?? "";
  await rendered.wait(() => drawn() === "drawn for tick 1", "tick 1 drawn");
  expect(failed()).toBe(false);

  // To the last tick, where the layout throws: the scrubber is part of the layout, which is
  // mocked away, so the toolbar's play is the way on
  await rendered.click([...rendered.container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === "Play") as Element);
  await rendered.wait(failed, "the words for the tick that cannot be drawn");
  expect(rendered.text()).toContain("Something in this tick's records is not as the viewer draws it");
  expect(console.error).toHaveBeenCalledWith("The fishbowl for this tick could not be drawn:", expect.any(Error), expect.anything());
  // At the last tick there is no next tick, and the way back works
  const button = (name: string) => [...rendered.container.querySelectorAll("button")].find((b) => b.textContent === name) as HTMLButtonElement;
  expect(button("Next tick").disabled).toBe(true);
  expect(button("Previous tick").disabled).toBe(false);
  expect(rendered.container.querySelector('[data-testid="viewer-toolbar"]')).not.toBeNull();

  await rendered.click(button("Previous tick"));
  await rendered.wait(() => !failed() && drawn() === "drawn for tick 1", "tick 1 drawn again, once its own feed has arrived");
  expect(new URL(window.location.href).searchParams.get("tick")).toBe("1");
});

test("from a tick that cannot be drawn, short of the end, the way on is the next tick", async () => {
  fails.ticks = [1];
  fails.inFeed = false;
  try {
    stubObservers();
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    vi.spyOn(console, "info").mockImplementation(() => undefined);
    vi.stubGlobal("fetch", served(package_v1()).fetch);
    // Opened paused on the tick that cannot be drawn: the play would go on by itself, and the
    // button must be what moves the view
    window.history.replaceState(null, "", `/?replay=${encodeURIComponent(PILOT)}&tick=1`);
    const rendered = await renderForTest(<ReplayApp />);
    mounted.push(rendered);
    const failed = () => rendered.container.querySelector('[data-testid="fishbowl-failed"]') !== null;
    const drawn = () => rendered.container.querySelector('[data-testid="drawn"]')?.textContent ?? "";
    await rendered.wait(failed, "tick 1 cannot be drawn");
    expect([...rendered.container.querySelectorAll("button")].some((b) => b.getAttribute("aria-label") === "Play")).toBe(true);
    const button = (name: string) => [...rendered.container.querySelectorAll("button")].find((b) => b.textContent === name) as HTMLButtonElement;
    expect(button("Previous tick").disabled).toBe(false);
    expect(button("Next tick").disabled).toBe(false);
    await rendered.click(button("Next tick"));
    await rendered.wait(() => !failed() && drawn() === "drawn for tick 2", "tick 2 drawn");
    expect(new URL(window.location.href).searchParams.get("tick")).toBe("2");
  } finally {
    fails.ticks = [2];
    fails.inFeed = true;
  }
});
