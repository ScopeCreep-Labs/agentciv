/**
 * @vitest-environment jsdom
 *
 * Tests for the map's frames and its own state, under a hand-made context a
 * test changes: what wakes the canvas once it waits, whose hover it takes,
 * and what it keeps in motion after a tick or a seek.
 */

import { act, useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import WorldCanvas, { keptOnScreen } from "./WorldCanvas";
import { type FeedEvent, SimulationContext, type SimulationContextValue } from "../../simulation/context";
import type { ReplayInfo } from "../../replay/manifest";
import { type Rendered, renderForTest, type StubbedObservers, stubObservers } from "../../replay/renderForTest";

type Faked = NonNullable<NonNullable<Parameters<typeof vi.useFakeTimers>[0]>["toFake"]>;
const FRAMES = ["requestAnimationFrame", "cancelAnimationFrame", "setTimeout", "clearTimeout", "Date", "performance"] as Faked;

const mounted: Rendered[] = [];
afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const structure = { structure_type: "shelter", builder_id: 0, built_tick: 1, health: 1, message: null, stored_resources: {}, capacity: 3, custom_name: null, custom_description: null, composed_from: null };
const tiles = Array.from({ length: 4 }, (_, x) =>
  Array.from({ length: 4 }, (_, y) => ({
    position: { x, y },
    terrain: "plain",
    resources: {},
    structures: x === 1 && y === 1 ? [structure] : [],
  })),
);
const agent = (id: number) => ({
  id,
  position: { x: id, y: 0 },
  wellbeing: 1,
  curiosity: 0.2,
  degradation_ratio: 0,
  specialisations: [],
  goals: [],
  age: 3,
  current_action_type: null,
  inventory_count: 0,
  needs_critical: false,
  name: null,
});
const stats = {
  total_agents: 1,
  total_structures: 1,
  total_innovations: 0,
  total_compositions: 0,
  total_recipes: 0,
  total_rules: 0,
  established_rules: 0,
  total_milestones: 0,
  total_specialised_agents: 0,
  uptime_ticks: 0,
};
const worldAt = (tick: number) => ({ tick, grid_width: 4, grid_height: 4, tiles, agents: [agent(0)], stats: { ...stats, current_tick: tick } });
const replay = { formatVersion: 1, title: "T" } as unknown as ReplayInfo;
const said = (tick: number): FeedEvent => ({
  type: "message_sent",
  tick,
  timestamp: tick,
  agent_id: 0,
  data: { receiver_id: 1, content: "hi" },
  feedId: `rf-${tick}-0`,
});

function valueOf(overrides: Partial<SimulationContextValue>): SimulationContextValue {
  return {
    worldState: worldAt(0),
    prevWorldState: null,
    selectedAgentId: null,
    selectAgent: () => undefined,
    selectedTile: null,
    selectTile: () => undefined,
    isLive: false,
    currentTick: 0,
    latestTick: 3,
    seekToTick: () => undefined,
    goLive: () => undefined,
    connectionStatus: "connected",
    feedEvents: [],
    tickInterval: 1000,
    milestones: [],
    narratives: [],
    loadAgentDetail: async () => null,
    loadInteractions: async () => null,
    replayInfo: replay,
    ...overrides,
  } as SimulationContextValue;
}

/** A 2D context that records what is asked of it and measures a character at five pixels: jsdom's canvas has none. */
function recordingContext() {
  const asked: { name: string; args: unknown[] }[] = [];
  const context = new Proxy({} as Record<string, unknown>, {
    get: (target, name: string) =>
      name === "measureText"
        ? (text: string) => ({ width: String(text).length * 5 })
        : name in target
          ? target[name]
          : (...args: unknown[]) => (asked.push({ name, args }), context),
    set: (target, name: string, value) => (target[name] = value, true),
  });
  return { asked, context: context as unknown as CanvasRenderingContext2D };
}
/** A broadcast by an agent, as the feed gives it. */
const broadcast = (id: number, content: string): FeedEvent => ({
  ...said(0),
  agent_id: id,
  data: { receiver_id: -1, content },
  feedId: `rf-0-${id}`,
});
/** Where a bubble's text was drawn, once per text: its centre in world units. */
function bubblesDrawn(asked: { name: string; args: unknown[] }[], ...texts: string[]) {
  return [
    ...new Map(
      asked
        .filter((call) => call.name === "fillText" && texts.includes(call.args[0] as string))
        .map((call) => [call.args[0] as string, call.args.slice(1) as number[]]),
    ).entries(),
  ];
}

/** The map on a canvas `size` pixels square (400 by default), or `[wide, high]`, fed the context's value. */
async function mountMap(initial: Partial<SimulationContextValue>, size: number | [number, number] = 400) {
  vi.useFakeTimers({ toFake: FRAMES });
  const observers = stubObservers();
  const [wide, high] = Array.isArray(size) ? size : [size, size];
  const width = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(wide);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(high);
  const frames = vi.spyOn(globalThis, "requestAnimationFrame");
  let set: (next: Partial<SimulationContextValue>) => void = () => undefined;
  function Host() {
    const [value, setValue] = useState<SimulationContextValue>(() => valueOf(initial));
    set = (next) => setValue((prev) => ({ ...prev, ...next }) as SimulationContextValue);
    return (
      <SimulationContext.Provider value={value}>
        <WorldCanvas />
      </SimulationContext.Provider>
    );
  }
  const rendered = await renderForTest(<Host />);
  mounted.push(rendered);
  const map = () => rendered.container.querySelector("[data-camera]") as HTMLElement;
  const canvas = () => rendered.container.querySelector("canvas") as HTMLCanvasElement;
  /** Longer than the glide and than the longest thing in motion. */
  const settle = async () => {
    for (let i = 0; i < 60; i++) await vi.advanceTimersByTimeAsync(100);
  };
  const change = (next: Partial<SimulationContextValue>) =>
    act(async () => {
      set(next);
    });
  // A press or a move carries its button down, a release not: as a pointer sends them
  const pointer = (type: string, x: number, y: number, pointerType = "mouse") =>
    act(async () => {
      canvas().dispatchEvent(
        new PointerEvent(type, { clientX: x, clientY: y, bubbles: true, pointerId: 1, pointerType, isPrimary: true, buttons: type === "pointerup" ? 0 : 1 }),
      );
    });
  return {
    rendered,
    map,
    canvas,
    frames,
    settle,
    change,
    pointer,
    observers,
    width,
    motion: () => Number(map().dataset.motion),
  };
}

test("the canvas waits once nothing moves; a sizing, a selection made away from it, or the pointer wakes it", async () => {
  const { frames, settle, observers, map, change, pointer } = await mountMap({});
  await settle();
  const idle = frames.mock.calls.length;
  await vi.advanceTimersByTimeAsync(500);
  expect(frames.mock.calls.length).toBe(idle);
  // A sizing clears the bitmap: the map is drawn again, and, nothing moving, waits again at once
  observers.resize();
  await vi.advanceTimersByTimeAsync(100);
  expect(frames.mock.calls.length - idle).toBeGreaterThanOrEqual(1);
  expect(frames.mock.calls.length - idle).toBeLessThanOrEqual(3);
  expect(map().dataset.camera).toBe(JSON.stringify({ zoom: 3, offsetX: 56, offsetY: 56 }));
  // A selection made away from the map is drawn
  const afterResize = frames.mock.calls.length;
  await change({ selectedAgentId: 0 });
  await vi.advanceTimersByTimeAsync(100);
  expect(frames.mock.calls.length).toBeGreaterThan(afterResize);
  // The pointer, for as long as it moves and a moment after
  await settle();
  const quiet = frames.mock.calls.length;
  await pointer("pointermove", 200, 200);
  await vi.advanceTimersByTimeAsync(100);
  expect(frames.mock.calls.length - quiet).toBeGreaterThan(3);
});

test("a pen hovers as a mouse does, and a finger does not", async () => {
  const { map, pointer } = await mountMap({});
  // Agent 0 stands at tile (0, 0): screen (92, 92) with the fitted camera
  await pointer("pointermove", 92, 92, "pen");
  expect(map().style.cursor).toBe("pointer");
  await pointer("pointermove", 92, 92, "touch");
  expect(map().style.cursor).toBe("grab");
  await pointer("pointermove", 92, 92, "mouse");
  expect(map().style.cursor).toBe("pointer");
});

test("a step forward in play keeps what is in motion until it fades; a seek leaves it behind and draws only the shown tick's", async () => {
  // A message puts a line and a bubble in motion: two things per message, until they expire
  const { motion, change } = await mountMap({ feedEvents: [said(0)] });
  expect(motion()).toBe(2);
  await change({ currentTick: 1, worldState: worldAt(1), prevWorldState: worldAt(0), feedEvents: [said(0), said(1)] });
  expect(motion()).toBe(4);
  await change({ currentTick: 3, worldState: worldAt(3), prevWorldState: worldAt(1), feedEvents: [said(0), said(1), said(3)] });
  expect(motion()).toBe(2);
  await change({ currentTick: 1, worldState: worldAt(1), prevWorldState: worldAt(3), feedEvents: [said(0), said(1)] });
  expect(motion()).toBe(2);
  // A single step back is a seek too: tick 1's messages are left behind, and tick 0's are drawn
  await change({ currentTick: 0, worldState: worldAt(0), prevWorldState: worldAt(1), feedEvents: [said(0)] });
  expect(motion()).toBe(2);
});

test("a drag ends when its pointer is cancelled or leaves, and a release that ends no drag is no tap", async () => {
  const { map, canvas, pointer } = await mountMap({});
  await pointer("pointerdown", 200, 200, "touch");
  expect(map().dataset.dragging).toBe("true");
  await pointer("pointercancel", 200, 200, "touch");
  expect(map().dataset.dragging).toBe("false");
  // A move with no button held: the release happened where the canvas could not see it
  await pointer("pointerdown", 200, 200, "touch");
  await act(async () => {
    canvas().dispatchEvent(new PointerEvent("pointermove", { clientX: 210, clientY: 200, bubbles: true, pointerId: 1, pointerType: "touch", isPrimary: true, buttons: 0 }));
  });
  expect(map().dataset.dragging).toBe("false");
  await pointer("pointerdown", 200, 200, "touch");
  expect(map().dataset.dragging).toBe("true");
  // Leaving is told, to React, by a pointer going out of the canvas to another element
  await act(async () => {
    canvas().dispatchEvent(new PointerEvent("pointerout", { bubbles: true, relatedTarget: document.body, pointerId: 1, pointerType: "touch", isPrimary: true }));
  });
  expect(map().dataset.dragging).toBe("false");
  // A release that ends no drag is no tap: nothing is selected
  await pointer("pointerup", 92, 92, "touch");
  expect(map().dataset.dragging).toBe("false");
});

test("a world refreshed within its tick, as a live run does, is drawn; and what has expired is no longer in motion", async () => {
  const { frames, settle, change, motion } = await mountMap({ feedEvents: [said(0)] });
  await settle();
  expect(motion()).toBe(0);
  const idle = frames.mock.calls.length;
  await change({ worldState: { ...worldAt(0), agents: [{ ...agent(0), position: { x: 2, y: 2 } }] }, prevWorldState: worldAt(0) });
  await vi.advanceTimersByTimeAsync(50);
  expect(frames.mock.calls.length).toBeGreaterThan(idle);
});

test("a feed rebuilt around the same events draws nothing twice", async () => {
  const { change, motion } = await mountMap({ feedEvents: [said(0)] });
  expect(motion()).toBe(2);
  // A seek landing on the tick shown rebuilds the feed with the same events, by their ids
  await change({ feedEvents: [said(0)] });
  expect(motion()).toBe(2);
});

test("mounted in a hidden tab, nothing is drawn until the tab is shown", async () => {
  Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
  const { frames, settle } = await mountMap({});
  await settle();
  expect(frames.mock.calls.length).toBe(0);
  Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await vi.advanceTimersByTimeAsync(50);
  expect(frames.mock.calls.length).toBeGreaterThan(0);
  Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
});

test("the world is fitted to a canvas sized again while the user has not moved the view, and left alone once they have", async () => {
  const { rendered, map, width, observers, settle, pointer } = await mountMap({});
  await settle();
  const camera = () => JSON.parse(map().dataset.camera ?? "{}");
  expect(camera()).toEqual({ zoom: 3, offsetX: 56, offsetY: 56 });
  width.mockReturnValue(500);
  observers.resize();
  await vi.advanceTimersByTimeAsync(50);
  expect(camera()).toEqual({ zoom: 3, offsetX: 106, offsetY: 56 });
  // The user drags: from now on a sizing does not move the view
  await pointer("pointerdown", 200, 200, "touch");
  await pointer("pointermove", 260, 200, "touch");
  await pointer("pointerup", 260, 200, "touch");
  expect(camera()).toEqual({ zoom: 3, offsetX: 166, offsetY: 56 });
  width.mockReturnValue(600);
  observers.resize();
  await vi.advanceTimersByTimeAsync(50);
  expect(camera()).toEqual({ zoom: 3, offsetX: 166, offsetY: 56 });
  // Back to the fitted view: from then on a sizing fits again
  const fit = [...rendered.container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === "Fit to view") as HTMLButtonElement;
  await act(async () => {
    fit.click();
  });
  expect(camera()).toEqual({ zoom: 3, offsetX: 156, offsetY: 56 });
  width.mockReturnValue(700);
  observers.resize();
  await vi.advanceTimersByTimeAsync(50);
  expect(camera()).toEqual({ zoom: 3, offsetX: 206, offsetY: 56 });
});

test("a wheel, a double-click or a zoom button is the user's move, and a tap's jitter is not", async () => {
  const { rendered, map, canvas, width, observers, settle, pointer } = await mountMap({});
  await settle();
  const camera = () => JSON.parse(map().dataset.camera ?? "{}");
  const refit = async (w: number) => {
    width.mockReturnValue(w);
    observers.resize();
    await vi.advanceTimersByTimeAsync(50);
  };
  const fittedAt = (w: number) => ({ zoom: 3, offsetX: (w - 96 * 3) / 2, offsetY: 56 });
  const button = (name: string) => [...rendered.container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === name) as HTMLButtonElement;
  const fire = (event: Event) =>
    act(async () => {
      canvas().dispatchEvent(event);
    });

  // A tap's jitter: the view is fitted again at the next sizing
  await pointer("pointerdown", 200, 200, "touch");
  await pointer("pointermove", 202, 201, "touch");
  await pointer("pointerup", 202, 201, "touch");
  await refit(500);
  expect(camera()).toEqual(fittedAt(500));

  // The wheel
  await fire(new WheelEvent("wheel", { deltaY: -100, clientX: 200, clientY: 200, bubbles: true, cancelable: true }));
  const afterWheel = camera();
  await refit(600);
  expect(camera()).toEqual(afterWheel);
  // Back to the fitted view, then a double-click
  await act(async () => {
    button("Fit to view").click();
  });
  await fire(new MouseEvent("dblclick", { clientX: 200, clientY: 200, bubbles: true }));
  const afterDouble = camera();
  await refit(700);
  expect(camera()).toEqual(afterDouble);
  // Back, then a zoom button
  await act(async () => {
    button("Fit to view").click();
  });
  await act(async () => {
    button("Zoom out").click();
  });
  const afterButton = camera();
  await refit(800);
  expect(camera()).toEqual(afterButton);
});

test("a world that arrives before its canvas has a size is fitted when the canvas first has one", async () => {
  vi.useFakeTimers({ toFake: FRAMES });
  // The observer's first call sizes the canvas to nothing, as an embed mounted hidden would
  const observers = stubObservers();
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(0);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(0);
  const frames = vi.spyOn(globalThis, "requestAnimationFrame");
  function Host() {
    return (
      <SimulationContext.Provider value={valueOf({})}>
        <WorldCanvas />
      </SimulationContext.Provider>
    );
  }
  const rendered = await renderForTest(<Host />);
  mounted.push(rendered);
  const map = () => rendered.container.querySelector("[data-camera]") as HTMLElement;
  const camera = () => JSON.parse(map().dataset.camera ?? "{}");
  expect(camera()).toEqual({ zoom: 1, offsetX: 0, offsetY: 0 });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(400);
  observers.resize();
  await vi.advanceTimersByTimeAsync(50);
  expect(camera()).toEqual({ zoom: 3, offsetX: 56, offsetY: 56 });
  void frames;
});

test("in an embed the map shows no welcome hint, and a world file with fewer tiles than it says is drawn, not thrown", async () => {
  document.documentElement.dataset.embed = "true";
  try {
    const { rendered, settle } = await mountMap({});
    await settle();
    expect([...rendered.container.querySelectorAll("button")].some((b) => b.textContent === "Got it")).toBe(false);
  } finally {
    delete document.documentElement.dataset.embed;
  }
  // A run cut short: the world says 4 by 4 and holds two columns of two
  const short = { ...worldAt(0), tiles: tiles.slice(0, 2).map((column) => column.slice(0, 2)) };
  const { rendered: cut, settle } = await mountMap({ worldState: short, prevWorldState: null });
  await settle();
  expect(cut.container.querySelector('[data-testid="fishbowl-failed"]')).toBeNull();
  expect(cut.container.querySelector('[data-camera]')?.getAttribute("data-camera")).toContain('"zoom":3');
});

test("a thought bubble by the edge of a narrow canvas starts where it is drawn whole, and where it fits, where it was", () => {
  // A canvas 320 pixels wide, showing the world from x = 0: four hundred units of it, at 0.8
  const view = { zoom: 0.8, offset: 0, pixels: 320 };
  // Centred on an agent thirty units from the left edge, a bubble 120 wide would start at -30: it starts two pixels in
  expect(keptOnScreen(30, 120, view)).toBe(2.5);
  // Centred where it fits, it is not moved
  expect(keptOnScreen(200, 120, view)).toBe(140);
  // By the right edge, its right side stops two pixels short of the canvas's
  expect(keptOnScreen(390, 120, view)).toBe(277.5);
  // Wider than all that is on screen: drawn from the left edge
  expect(keptOnScreen(200, 500, view)).toBe(2.5);
  // Panned forty pixels right: the world's left edge is now off screen at x = 50
  const panned = { zoom: 0.8, offset: -40, pixels: 320 };
  expect(keptOnScreen(70, 120, panned)).toBe(52.5);
  expect(keptOnScreen(400, 120, panned)).toBe(277.5 + 50);
});


test("a thought bubble by either edge of a narrow canvas is drawn whole inside it, and under its agent where there is no room above", async () => {
  const { asked, context } = recordingContext();
  // Two agents in the canvas's top row, at its left and right, each with something to say
  const left = "abcdefghijklmn";
  const right = "opqrstuvwxyz";
  const says = broadcast;
  const { settle, map, pointer, change } = await mountMap({ worldState: { ...worldAt(0), agents: [agent(0), agent(3)] }, feedEvents: [] }, 320);
  // The harness answers null for a context once for all, to keep jsdom quiet; this test gives one that records, after it
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as unknown as CanvasRenderingContext2D);
  await settle();
  // The map is dragged up until its top row lies at the canvas's top edge, where nothing fits above an agent
  await pointer("pointerdown", 160, 200);
  await pointer("pointermove", 160, 140);
  await pointer("pointerup", 160, 140);
  await change({ feedEvents: [says(0, left), says(3, right)] });
  await settle();

  const camera = JSON.parse(map().dataset.camera ?? "{}");
  expect(camera.offsetY).toBeLessThan(15);
  const placed = bubblesDrawn(asked, left, right);
  expect(placed.map(([text]) => text).sort()).toEqual([left, right]);
  for (const [text, [x, y]] of placed) {
    // A bubble is its text and a padding of four pixels either side, drawn in world units under the camera's scale and shift
    const box = text.length * 5 + 8 / camera.zoom;
    // Ten pixels of type and the same padding, in world units
    const boxHeight = 10 / camera.zoom + 8 / camera.zoom;
    const from = (x - box / 2) * camera.zoom + camera.offsetX;
    const to = (x + box / 2) * camera.zoom + camera.offsetX;
    // Never nearer an edge than two pixels, and each of the two moved in from the edge it would have left
    expect(from).toBeGreaterThanOrEqual(1.5);
    expect(to).toBeLessThanOrEqual(318.5);
    if (text === left) expect(from).toBeCloseTo(2, 0);
    if (text === right) expect(to).toBeCloseTo(318, 0);
    // No room above an agent whose centre is twelve units down the world and whose circle is nine across:
    // the bubble is under it, its own top edge below the agent (a bubble merely pushed to the top margin
    // would sit at twelve and a half)
    expect(y - boxHeight / 2).toBeGreaterThan(12 + 9);
  }
});



/**
 * The map on a canvas of `size`, zoomed in to `zoomTo` at least, then panned until the agent's
 * centre is drawn `agentAt` pixels down the canvas. (A bubble's gap and height are fixed in
 * pixels; only the agent's circle grows with the zoom.)
 */
async function shortZoomedMap(size: [number, number], zoomTo: number, agentAt: number) {
  const { rendered, settle, map, pointer, change } = await mountMap({ worldState: worldAt(0), feedEvents: [] }, size);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(recordingContext().context);
  // The zoom buttons zoom about the canvas's centre, which jsdom's empty rectangle would put at the world's origin
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    width: size[0],
    height: size[1],
    top: 0,
    left: 0,
    right: size[0],
    bottom: size[1],
    x: 0,
    y: 0,
    toJSON: () => ({}),
  } as DOMRect);
  await settle();
  const cameraOf = () => JSON.parse(map().dataset.camera ?? "{}");
  // Zoomed in, a press and a frame at a time (the camera is described by a frame)
  const zoomIn = [...rendered.container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === "Zoom in") as HTMLButtonElement;
  expect(cameraOf().zoom).toBeGreaterThan(0);
  const presses = Math.ceil(Math.log(zoomTo / cameraOf().zoom) / Math.log(1.5));
  for (let i = 0; i < presses; i++) {
    await rendered.click(zoomIn);
    await vi.advanceTimersByTimeAsync(50);
  }
  expect(cameraOf().zoom).toBeGreaterThanOrEqual(zoomTo);
  expect(cameraOf().zoom).toBeLessThan(zoomTo * 1.5);
  // Panned, a drag at a time, until the agent is where the case needs it
  const agentY = () => 12 * cameraOf().zoom + cameraOf().offsetY;
  for (let drags = 0; drags < 4 && Math.abs(agentY() - agentAt) > 1; drags++) {
    const by = agentAt - agentY();
    await pointer("pointerdown", 160, 80);
    await pointer("pointermove", 160, 80 + by);
    await pointer("pointerup", 160, 80 + by);
  }
  expect(Math.abs(agentY() - agentAt)).toBeLessThan(1);
  return { settle, change, cameraOf, agentY };
}

test("a bubble with room neither above nor under its agent, the canvas too short for either, is kept whole at its top edge", async () => {
  const { asked, context } = recordingContext();
  const words = "abcdefghijklmn";
  // The agent about the middle of a canvas 120 high, zoomed well in: with its circle, the gap and
  // the bubble, some sixty-four pixels are needed above it, or under it, and there are sixty
  const { settle, change, cameraOf } = await shortZoomedMap([320, 120], 4.5, 60);
  vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(context);
  await change({ feedEvents: [broadcast(0, words)] });
  await settle();

  const camera = cameraOf();
  const drawn = bubblesDrawn(asked, words);
  expect(drawn.length).toBe(1);
  const boxHeight = 18 / camera.zoom;
  for (const [, [, y]] of drawn) {
    const top = (y - boxHeight / 2) * camera.zoom + camera.offsetY;
    const bottom = (y + boxHeight / 2) * camera.zoom + camera.offsetY;
    // Whole, on the canvas's top edge: under the agent it would leave the bottom, so it is kept above, at the margin
    expect(top).toBeCloseTo(2, 0);
    expect(bottom).toBeLessThanOrEqual(118.5);
  }
});

test("a bubble under an agent that is itself just off the top edge is not put there, cut: it is kept whole at the top edge", async () => {
  const { asked, context } = recordingContext();
  const words = "abcdefghijklmn";
  // The agent's centre thirty-five pixels above a canvas 160 high: still drawn, and under it the
  // bubble's top would be off the canvas too
  const { settle, change, cameraOf } = await shortZoomedMap([320, 160], 2.5, -35);
  vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(context);
  await change({ feedEvents: [broadcast(0, words)] });
  await settle();

  const camera = cameraOf();
  const drawn = bubblesDrawn(asked, words);
  expect(drawn.length).toBe(1);
  const boxHeight = 18 / camera.zoom;
  for (const [, [, y]] of drawn) {
    const top = (y - boxHeight / 2) * camera.zoom + camera.offsetY;
    const bottom = (y + boxHeight / 2) * camera.zoom + camera.offsetY;
    expect(top).toBeCloseTo(2, 0);
    expect(bottom).toBeLessThanOrEqual(158.5);
  }
});
