/**
 * The replay viewer: a package opened from a source or an address, shown
 * through the fishbowl's layout under the replay provider. It takes
 * everything as props and reads no address itself; the page around it (the
 * site's fishbowl, the standalone page, an embed) owns the URL.
 */

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import FishbowlLayout, { type BottomTab } from "../components/fishbowl/FishbowlLayout";
import { ReplayLoadError } from "./manifest";
import type { FeedFilter, Panel } from "./params";
import { openReplaySource, type ReplaySource } from "./source";
import { type ReplayInitial, type ReplayView, ReplayProvider } from "../hooks/useReplayEngine";
import { useSimulation } from "../simulation/context";

export interface ReplayViewerProps {
  /** An opened source; or the package's address, opened here. */
  source?: ReplaySource;
  replay?: string;
  /** The page's address, for a `replay` relative to it. */
  base?: string;
  initial?: ReplayInitial;
  initialPanel?: Panel;
  initialFilter?: FeedFilter;
  onViewChange?: (view: ReplayView) => void;
  /** What the page shows above the fishbowl, inside the provider: a site's bar or an embed's toolbar. */
  header?: ReactNode;
}

const PANELS: Record<BottomTab, Panel> = { inspector: "inspector", spotlight: "spotlight", chronicle: "chronicle", rules: "rules" };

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

export function ReplayViewer({
  source: given,
  replay,
  base,
  initial,
  initialPanel = "spotlight",
  initialFilter = "all",
  onViewChange,
  header,
}: ReplayViewerProps) {
  // Each package opened gets its own number, so that a new one mounts a new provider with nothing of the old
  const openedId = useRef(0);
  const [opened, setOpened] = useState<{ source?: ReplaySource; problem?: ReplayLoadError; id: number }>(
    given ? { source: given, id: ++openedId.current } : { id: ++openedId.current },
  );
  const openedRef = useRef(opened);
  openedRef.current = opened;
  // The view as the provider last reported it, so that a change of panel or filter can be reported with it
  const latest = useRef<ReplayView>({ tick: initial?.tick ?? null, agent: initial?.agent ?? null, structure: initial?.structure ?? null });
  const report = useCallback(
    (view: Partial<ReplayView>) => {
      // The provider tells of the tick and the selection; a panel or filter change adds to that
      latest.current = { ...latest.current, ...view };
      onViewChange?.(latest.current);
    },
    [onViewChange],
  );
  const withPanel = useCallback(
    (panel: Panel) => report({ panel }),
    [report],
  );
  const withFilter = useCallback(
    (filter: FeedFilter | null) => {
      // A mix of filters is not something an address can say
      if (filter !== null) report({ filter });
    },
    [report],
  );

  useEffect(() => {
    if (given) {
      // The source it already holds is not opened again
      if (openedRef.current.source !== given) setOpened({ source: given, id: ++openedId.current });
      return;
    }
    if (!replay) {
      setOpened({
        problem: new ReplayLoadError("unreadable", "the replay address", "no replay is linked: pass ?replay=<the address of a package>"),
        id: ++openedId.current,
      });
      return;
    }
    let stale = false;
    openReplaySource(replay, { base })
      .then((source) => {
        if (!stale) setOpened({ source, id: ++openedId.current });
      })
      .catch((error: unknown) => {
        if (stale) return;
        setOpened({
          problem: error instanceof ReplayLoadError ? error : new ReplayLoadError("network", "the replay address", "it could not be opened"),
          id: ++openedId.current,
        });
      });
    return () => {
      stale = true;
    };
  }, [given, replay, base]);

  if (opened.problem) return <ReplayProblem error={opened.problem} />;
  if (!opened.source) {
    return (
      <div className="flex h-full items-center justify-center" style={{ color: "#8C8578" }} role="status">
        <p className="text-sm">Loading replay…</p>
      </div>
    );
  }
  return (
    <ReplayProvider key={opened.id} source={opened.source} initial={initial} onViewChange={report}>
      <div className="flex h-full min-h-0 flex-col" data-testid="replay-viewer">
        {header}
        <div className="relative flex min-h-0 flex-1 flex-col">
          <ReplayProblemBar />
          <div className="relative min-h-0 flex-1">
            <FishbowlLayout
              initialPanel={initialPanel}
              onPanelChange={(tab) => withPanel(PANELS[tab])}
              initialFilter={initialFilter}
              onFilterChange={withFilter}
            />
          </div>
        </div>
      </div>
    </ReplayProvider>
  );
}
