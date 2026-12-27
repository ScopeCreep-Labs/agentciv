/**
 * useIsClipped — whether an element is cut by its line clamp.
 *
 * Measured rather than guessed from the length of the text, because whether
 * a text overflows depends on the width of the panel it is shown in. Pass
 * `open` as true while the element is shown without its clamp.
 */

import { useLayoutEffect, useState, type RefObject } from "react";

export function useIsClipped(
  ref: RefObject<HTMLElement | null>,
  text: string,
  open: boolean,
): boolean {
  const [clipped, setClipped] = useState(false);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || open) return;
    const check = () => setClipped(el.scrollHeight > el.clientHeight + 1);
    check();
    const observer = new ResizeObserver(check);
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref, text, open]);

  return clipped;
}
