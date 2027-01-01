/**
 * A boundary for a part of the viewer: when what it shows cannot be drawn,
 * the part says so in words and the rest of the viewer carries on (REQ-V5).
 * A new `resetKey` is another try.
 */

import { Component, type ErrorInfo, type ReactNode } from "react";

export interface ViewBoundaryProps {
  /** What to show instead when the part fails: the words, and any way out. */
  fallback: () => ReactNode;
  /** Another value is another try. */
  resetKey?: unknown;
  /** Said to the console with the error, once per failure. */
  what: string;
  children: ReactNode;
}

export class ViewBoundary extends Component<ViewBoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`${this.props.what} could not be drawn:`, error, info.componentStack);
  }

  componentDidUpdate(previous: ViewBoundaryProps) {
    if (previous.resetKey !== this.props.resetKey && this.state.failed) this.setState({ failed: false });
  }

  render() {
    return this.state.failed ? this.props.fallback() : this.props.children;
  }
}
