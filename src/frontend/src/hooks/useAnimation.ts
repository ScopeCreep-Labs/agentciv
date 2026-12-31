/**
 * Animation frames for the canvas.
 *
 * The loop draws while something is in motion: the glide from the previous
 * tick to this one (progress 0 to 1 over `tickInterval`), or whatever the
 * caller says is still moving or being interacted with. When nothing is, it
 * stops, and the last frame stays on the canvas; the next tick or the
 * caller's `wake` starts it again. Off screen, or in a hidden tab, it stops
 * entirely and draws nothing until seen again.
 */

import { useCallback, useEffect, useRef, type RefObject } from "react";

export interface AnimationOptions {
  /** Whether anything besides the glide is in motion, or the user is interacting: the loop runs while so. */
  busy?: () => boolean;
  /** The element watched: when it leaves the viewport, or its tab is hidden, nothing is drawn. */
  element?: RefObject<Element | null>;
}

export function useAnimation(callback: (progress: number) => void, tickInterval: number, options: AnimationOptions = {}) {
  const rafRef = useRef(0);
  const tickStartRef = useRef(performance.now());
  const callbackRef = useRef(callback);
  callbackRef.current = callback;
  const intervalRef = useRef(tickInterval);
  intervalRef.current = tickInterval;
  const busyRef = useRef(options.busy);
  busyRef.current = options.busy;
  const runningRef = useRef(false);
  // Two causes of not being seen, kept apart: the element off screen, and the
  // tab hidden. Seen is both at once, and only a change in that starts or
  // stops the loop: a tab shown again while its element is still off screen
  // must not start it.
  const onScreenRef = useRef(true);
  const tabVisibleRef = useRef(document.visibilityState === "visible");
  const seenRef = useRef(onScreenRef.current && tabVisibleRef.current);

  const stop = useCallback(() => {
    runningRef.current = false;
    cancelAnimationFrame(rafRef.current);
  }, []);

  const loop = useCallback(() => {
    if (!runningRef.current) return;
    const elapsed = performance.now() - tickStartRef.current;
    const progress = Math.min(elapsed / intervalRef.current, 1.0);
    callbackRef.current(progress);
    if (progress < 1.0 || busyRef.current?.()) {
      rafRef.current = requestAnimationFrame(loop);
    } else {
      // Idle: the frame just drawn stays until something moves again
      runningRef.current = false;
    }
  }, []);

  /** Start the loop if it is stopped and the canvas is seen. */
  const wake = useCallback(() => {
    if (!seenRef.current || runningRef.current) return;
    runningRef.current = true;
    rafRef.current = requestAnimationFrame(loop);
  }, [loop]);

  /** Call this when a new tick arrives to reset the interpolation clock. */
  const resetProgress = useCallback(() => {
    tickStartRef.current = performance.now();
    wake();
  }, [wake]);

  useEffect(() => {
    wake();
    return stop;
  }, [wake, stop]);

  // Seen or not: an IntersectionObserver on the element, and the tab's visibility
  useEffect(() => {
    const settle = () => {
      const seen = onScreenRef.current && tabVisibleRef.current;
      if (seen === seenRef.current) return;
      seenRef.current = seen;
      if (seen) wake();
      else stop();
    };
    const onVisibility = () => {
      tabVisibleRef.current = document.visibilityState === "visible";
      settle();
    };
    document.addEventListener("visibilitychange", onVisibility);
    let observer: IntersectionObserver | null = null;
    const element = options.element?.current;
    if (element && typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        ([entry]) => {
          onScreenRef.current = entry.isIntersecting;
          settle();
        },
        { threshold: 0 },
      );
      observer.observe(element);
    }
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      observer?.disconnect();
    };
  }, [options.element, wake, stop]);

  return { resetProgress, wake };
}
