/**
 * The replay viewer: a package opened from a source or an address, shown
 * through the fishbowl's layout under the replay provider. It takes
 * everything as props and reads no address itself; the page around it (the
 * site's fishbowl, the standalone page, an embed) owns the URL.
 */

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import FishbowlLayout from "../components/fishbowl/FishbowlLayout";
import { ReplayLoadError } from "./manifest";
import type { FeedFilter } from "./params";
import { openReplaySource, type ReplaySource } from "./source";
import { type ReplayInitial, type ReplayView, ReplayProvider } from "../hooks/useReplayEngine";
import { useSimulation } from "../simulation/context";
import { ViewBoundary } from "./Boundary";

/** The view to start from, once the package is open and its run can be asked about. */
export interface Prepared {
  initial: ReplayInitial;
  /** The feed's filter as the page knows it. */
  filter?: FeedFilter;
  /** What the page's address asked that was not taken, in words. */
  reports?: string[];
  /** What the page changed in its own address because it was not taken. */
  corrected?: "autoplay";
}

export interface ReplayViewerProps {
  /** An opened source; or the package's address, opened here. */
  source?: ReplaySource;
  replay?: string;
  /** The page's address without its query, for a `replay` relative to it; it must not change with the view. */
  base?: string;
  /** The view to start from, where the package needs no asking. */
  initial?: ReplayInitial;
  /** The view to start from, worked out from the package once it is open: what the address asked, checked against the run. */
  prepare?: (source: ReplaySource) => Prepared | Promise<Prepared>;
  onViewChange?: (view: ReplayView) => void;
  onOpened?: (source: ReplaySource) => void;
  /** What the address asked that was not taken, once known, and what was corrected in the address for it. */
  onReports?: (reports: string[], corrected?: "autoplay") => void;
  /** What the page shows above the fishbowl, inside the provider: a site's bar or a toolbar. */
  header?: ReactNode;
}

const asProblem = (error: unknown, path: string): ReplayLoadError =>
  error instanceof ReplayLoadError ? error : new ReplayLoadError("network", path, "it could not be opened");

/** Why a package could not be opened at all, in words. */
export function ReplayProblem({ error }: { error: ReplayLoadError }) {
  return (
    <div role="alert" className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center" style={{ color: "#5C5648" }}>
      <p className="text-sm font-semibold" style={{ fontFamily: "Lora, Georgia, serif", color: "#2D2A24" }}>
        This replay could not be opened.
      </p>
      <p className="max-w-xl text-sm" data-testid="replay-problem">
        {error.message}
      </p>
    </div>
  );
}

/** What could not be read while the view carries on, in words, until it is dismissed or the next read succeeds. */
export function ReplayProblemBar() {
  const { problem } = useSimulation();
  // Dismissed by its words: the same failure read again at the next tick is not
  // news; once a read succeeds, a failure is news again
  const [dismissed, setDismissed] = useState<string | null>(null);
  useEffect(() => {
    if (problem === null) setDismissed(null);
  }, [problem]);
  if (!problem || problem.message === dismissed) return null;
  return (
    <div
      role="status"
      className="flex shrink-0 items-start gap-3 border-b px-4 py-1.5 text-xs"
      style={{ background: "#FDF6E3", borderColor: "#E8D59A", color: "#5C5648" }}
      data-testid="replay-problem-bar"
    >
      <span className="flex-1">{problem.message}</span>
      <button
        onClick={() => setDismissed(problem.message)}
        className="shrink-0 rounded px-1.5 py-0.5 text-xs font-medium hover:bg-[#F3EDE0]"
        aria-label="Dismiss"
      >
        Dismiss
      </button>
    </div>
  );
}

/** What the fishbowl could not draw for a tick: said, with the way to another tick kept. */
export function FishbowlFailed() {
  const { currentTick, firstTick, latestTick, seekToTick } = useSimulation();
  return (
    <div role="alert" className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center" style={{ color: "#5C5648" }} data-testid="fishbowl-failed">
      <p className="text-sm font-semibold" style={{ fontFamily: "Lora, Georgia, serif", color: "#2D2A24" }}>
        This tick could not be drawn.
      </p>
      <p className="text-sm">Something in this tick's records is not as the viewer draws it. Another tick can be shown with the buttons below.</p>
      <div className="flex gap-2">
        <button
          onClick={() => void seekToTick(currentTick - 1)}
          disabled={currentTick <= firstTick}
          className="rounded-md px-3 py-1 text-xs font-medium disabled:opacity-40"
          style={{ background: "#FFFAF0", border: "1px solid #E8E2D6", color: "#2D2A24" }}
        >
          Previous tick
        </button>
        <button
          onClick={() => void seekToTick(currentTick + 1)}
          disabled={currentTick >= latestTick}
          className="rounded-md px-3 py-1 text-xs font-medium disabled:opacity-40"
          style={{ background: "#FFFAF0", border: "1px solid #E8E2D6", color: "#2D2A24" }}
        >
          Next tick
        </button>
      </div>
    </div>
  );
}

function GuardedFishbowl({ filter, onFilterChange }: { filter: FeedFilter; onFilterChange: (filter: FeedFilter | null) => void }) {
  const { currentTick, feedEvents } = useSimulation();
  // Another try on another tick, and once the feed of the new tick has arrived: the feed of the
  // tick that failed stays on show for a moment after the tick changes
  const resetKey = `${currentTick}:${feedEvents[feedEvents.length - 1]?.feedId ?? ""}`;
  return (
    <ViewBoundary resetKey={resetKey} fallback={() => <FishbowlFailed />} what="The fishbowl for this tick">
      <FishbowlLayout initialFilter={filter} onFilterChange={onFilterChange} />
    </ViewBoundary>
  );
}

interface Opened {
  source: ReplaySource;
  prepared: Prepared;
  // Each package opened gets its own number, so that a new one mounts a new provider with nothing of the old
  id: number;
}

export function ReplayViewer({
  source: given,
  replay,
  base,
  initial,
  prepare,
  onViewChange,
  onOpened,
  onReports,
  header,
}: ReplayViewerProps) {
  const nextId = useRef(0);
  const [state, setState] = useState<{ opened: Opened | null; problem: ReplayLoadError | null }>({
    opened: null,
    problem: null,
  });
  const stateRef = useRef(state);
  stateRef.current = state;
  // Counts settlements, so that one still awaiting a world file cannot land after a newer one
  const settleSeq = useRef(0);
  // The view as the provider last reported it, so that a change of filter can be reported with it
  const latest = useRef<ReplayView>({ tick: initial?.tick ?? null, agent: initial?.agent ?? null, structure: initial?.structure ?? null });

  const settle = useCallback(
    async (source: ReplaySource) => {
      const seq = ++settleSeq.current;
      let prepared: Prepared;
      try {
        prepared = (await prepare?.(source)) ?? { initial: initial ?? {} };
      } catch (error) {
        if (seq === settleSeq.current) setState({ opened: null, problem: asProblem(error, "the replay") });
        return;
      }
      if (seq !== settleSeq.current) return;
      onOpened?.(source);
      onReports?.(prepared.reports ?? [], prepared.corrected);
      setState({ opened: { source, prepared, id: ++nextId.current }, problem: null });
    },
    [prepare, initial, onOpened, onReports],
  );

  useEffect(() => {
    if (given) {
      // The source it already holds is not opened again
      if (stateRef.current.opened?.source !== given) void settle(given);
      return;
    }
    if (!replay) {
      setState({
        opened: null,
        problem: new ReplayLoadError("unreadable", "the replay address", "no replay is linked: pass ?replay=<the address of a package>"),
      });
      return;
    }
    let stale = false;
    openReplaySource(replay, { base })
      .then((source) => (stale ? undefined : settle(source)))
      .catch((error: unknown) => {
        if (stale) return;
        setState({ opened: null, problem: asProblem(error, "the replay address") });
      });
    return () => {
      stale = true;
    };
  }, [given, replay, base, settle]);

  const report = useCallback(
    (view: Partial<ReplayView>) => {
      // The provider tells of the tick, the selection and the panel; a filter change adds to that
      latest.current = { ...latest.current, ...view };
      onViewChange?.(latest.current);
    },
    [onViewChange],
  );
  const withFilter = useCallback(
    (filter: FeedFilter | null) => {
      // A mix of filters is not something an address can say
      if (filter !== null) report({ filter });
    },
    [report],
  );

  const { opened, problem } = state;
  if (problem) return <ReplayProblem error={problem} />;
  if (!opened) {
    return (
      <div className="flex h-full items-center justify-center" style={{ color: "#8C8578" }} role="status">
        <p className="text-sm">Loading replay…</p>
      </div>
    );
  }
  return (
    <ReplayProvider key={opened.id} source={opened.source} initial={opened.prepared.initial} onViewChange={report}>
      <div className="flex h-full min-h-0 flex-col" data-testid="replay-viewer">
        {header}
        <div className="relative flex min-h-0 flex-1 flex-col">
          <ReplayProblemBar />
          <div className="relative min-h-0 flex-1">
            <GuardedFishbowl filter={opened.prepared.filter ?? "all"} onFilterChange={withFilter} />
          </div>
        </div>
      </div>
    </ReplayProvider>
  );
}
