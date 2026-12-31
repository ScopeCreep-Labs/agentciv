/**
 * @vitest-environment jsdom
 *
 * Tests for the canvas's frames: drawn while something is in motion, then
 * waiting; nothing while off screen or in a hidden tab.
 */

import { expect, test, vi } from "vitest";
import { useRef } from "react";
import { useAnimation } from "./useAnimation";
import { flush, renderForTest, type StubbedObservers, stubObservers } from "../replay/renderForTest";

type Faked = NonNullable<NonNullable<Parameters<typeof vi.useFakeTimers>[0]>["toFake"]>;
const FRAMES = ["requestAnimationFrame", "cancelAnimationFrame", "setTimeout", "clearTimeout", "Date", "performance"] as Faked;

async function mount(busy?: () => boolean): Promise<{ frames: () => number; wake: () => void; reset: () => void; unmount: () => void; seen: StubbedObservers["seen"]; last: () => number }> {
  const observers = stubObservers();
  let frames = 0;
  let last = Number.NaN;
  function Canvas() {
    const ref = useRef<HTMLDivElement>(null);
    const { resetProgress, wake } = useAnimation(
      (progress) => {
        frames += 1;
        last = progress;
      },
      100,
      { busy, element: ref },
    );
    return (
      <div ref={ref}>
        <button onClick={resetProgress}>reset</button>
        <button onClick={wake}>wake</button>
      </div>
    );
  }
  const rendered = await renderForTest(<Canvas />);
  return {
    frames: () => frames,
    wake: async () => rendered.click(rendered.container.querySelectorAll("button")[1]),
    reset: async () => rendered.click(rendered.container.querySelectorAll("button")[0]),
    unmount: () => rendered.unmount(),
    seen: observers.seen,
    last: () => last,
  };
}

/** Let frames run for a while of virtual time. */
async function forMs(ms: number) {
  await vi.advanceTimersByTimeAsync(ms);
  await flush();
}

test("frames are drawn until the glide ends, and then the canvas waits", async () => {
  vi.useFakeTimers({ toFake: FRAMES });
  const { frames, last, unmount } = await mount();
  await forMs(1000);
  const drawn = frames();
  // A frame every 16 ms of the glide's 100 ms, and none after it; the last frame is the glide's end, whole
  expect(drawn).toBeGreaterThanOrEqual(6);
  expect(drawn).toBeLessThanOrEqual(8);
  expect(last()).toBe(1);
  await forMs(2000);
  expect(frames()).toBe(drawn);
  unmount();
  vi.useRealTimers();
});

test("what is still moving keeps the frames coming, and a tick resets the glide", async () => {
  vi.useFakeTimers({ toFake: FRAMES });
  let moving = true;
  const { frames, reset, unmount } = await mount(() => moving);
  await forMs(1000);
  const drawn = frames();
  await forMs(500);
  expect(frames()).toBeGreaterThan(drawn);
  moving = false;
  await forMs(500);
  const stopped = frames();
  await forMs(500);
  expect(frames()).toBe(stopped);
  await reset();
  await forMs(500);
  // A new tick is a whole glide again, not one frame of a finished one
  expect(frames() - stopped).toBeGreaterThanOrEqual(6);
  unmount();
  vi.useRealTimers();
});

test("off screen, or in a hidden tab, nothing is drawn; seen again, the glide goes on", async () => {
  vi.useFakeTimers({ toFake: FRAMES });
  let moving = true;
  const { frames, seen, reset, unmount } = await mount(() => moving);
  await forMs(300);
  seen(false);
  await forMs(300);
  const offScreen = frames();
  await forMs(1000);
  expect(frames()).toBe(offScreen);
  // Not even for a new tick
  await reset();
  await forMs(300);
  expect(frames()).toBe(offScreen);
  // Nor for a tab hidden and shown while the element is still off screen
  Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  await forMs(300);
  expect(frames()).toBe(offScreen);
  seen(true);
  await forMs(300);
  expect(frames()).toBeGreaterThan(offScreen);

  Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  await forMs(300);
  const hidden = frames();
  await forMs(1000);
  expect(frames()).toBe(hidden);
  Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  await forMs(300);
  expect(frames()).toBeGreaterThan(hidden);
  unmount();
  vi.useRealTimers();
});
