/**
 * Rendering under jsdom for the tests: a root in the document, actions
 * wrapped in React's act, and a wait that flushes between looks.
 */

import { act, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";

// React's act: it warns on every update outside it, and flags those a test misses, only when told it is under test
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export interface Rendered {
  container: HTMLElement;
  text: () => string;
  /** Wait until the page holds what a test expects, flushing as it goes; say what, on a timeout. */
  wait: (predicate: () => boolean, what: string, timeout?: number) => Promise<void>;
  click: (element: Element) => Promise<void>;
  /** A key pressed on an element, as the keyboard would reach it. */
  press: (element: Element, key: string) => Promise<void>;
  flush: () => Promise<void>;
  unmount: () => Promise<void>;
}

/** Let what is pending land: a macrotask that survives the fake timers a test may run. */
export const flush = async (): Promise<void> => {
  await act(async () => {
    await new Promise<void>((resolve) => {
      const set = (globalThis as { setImmediate?: (callback: () => void) => void }).setImmediate;
      if (set) set(resolve);
      else setTimeout(resolve, 0);
    });
  });
};

export async function renderForTest(element: ReactElement): Promise<Rendered> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root: Root = createRoot(container);
  await act(async () => {
    root.render(element);
  });
  const rendered: Rendered = {
    container,
    text: () => container.textContent ?? "",
    wait: async (predicate, what, timeout = 3000) => {
      // Not Date: a test may put the clock forward
      const end = performance.now() + timeout;
      while (!predicate()) {
        if (performance.now() > end) {
          throw new Error(`Timed out waiting for ${what}; the page held: ${rendered.text().slice(0, 600)}`);
        }
        await rendered.flush();
      }
    },
    click: async (target) => {
      await act(async () => {
        target.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
      });
    },
    press: async (target, key) => {
      await act(async () => {
        target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
      });
    },
    flush,
    unmount: async () => {
      await act(async () => root.unmount());
      container.remove();
    },
  };
  return rendered;
}

/** What jsdom has no implementation of: observers that never fire. */
export function stubObservers(): void {
  class Observer {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = Observer;
  (globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver = Observer;
}

export function buttonNamed(container: HTMLElement, name: string): HTMLButtonElement {
  const byLabel = [...container.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim() === name);
  if (!byLabel) throw new Error(`No button named "${name}"; the page held: ${(container.textContent ?? "").slice(0, 400)}`);
  return byLabel as HTMLButtonElement;
}
