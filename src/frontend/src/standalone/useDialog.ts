/**
 * What a dialog of this page owes a keyboard: Escape closes it, and when it
 * closes, by Escape or by its button, focus goes back to whatever opened it.
 */

import { useEffect, useRef } from "react";

export function useDialog(onClose: () => void) {
  const opener = useRef(document.activeElement as HTMLElement | null);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      // A browser that does not focus a button on a click leaves nothing to go back to
      opener.current?.focus();
    };
  }, [onClose]);
}
