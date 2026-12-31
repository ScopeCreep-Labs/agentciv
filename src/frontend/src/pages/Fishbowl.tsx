/**
 * Fishbowl — full-screen visualization of the AI civilisation.
 *
 * When a replay package sits at /replay_data/, it is shown through the same
 * replay viewer the standalone page uses, playing from its first tick as the
 * page always has; otherwise the page follows a live run over the socket.
 * All child components read the same context regardless of the mode.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useSimulation } from "../simulation/context";
import { SimulationProvider } from "../simulation/SimulationProvider";
import { ReplayProblem, ReplayViewer } from "../replay/ReplayViewer";
import { kindOfProblem, ReplayLoadError } from "../replay/manifest";
import { openReplaySource, type ReplaySource } from "../replay/source";
import FishbowlLayout from "../components/fishbowl/FishbowlLayout";
import { FishbowlGuideButton, FishbowlGuideOverlay } from "../components/fishbowl/FishbowlGuide";

// ---------------------------------------------------------------------------
// Colours
// ---------------------------------------------------------------------------

const C = {
  cream: "#FEFCF6",
  warmWhite: "#FFFAF0",
  ink: "#2D2A24",
  inkMuted: "#8C8578",
  border: "#E8E2D6",
  sky: "#5B9BD5",
  sage: "#6B9B7B",
  gold: "#C5962B",
  rose: "#C88B93",
};

// ---------------------------------------------------------------------------
// Top bar (internal to Fishbowl)
// ---------------------------------------------------------------------------

function FishbowlTopBar({
  onToggleGuide,
  isReplay,
}: {
  onToggleGuide: () => void;
  isReplay: boolean;
}) {
  const { currentTick, latestTick, worldState, connectionStatus, isLive } = useSimulation();
  const agentCount = worldState?.agents.length ?? 0;

  // Replay mode: show tick progress. Live mode: show connection status.
  let statusColor: string;
  let statusLabel: string;

  if (isReplay) {
    statusColor = C.gold;
    statusLabel = `Replay · tick ${currentTick} / ${latestTick}`;
  } else if (isLive) {
    statusColor = connectionStatus === "connected" ? C.sage
      : connectionStatus === "reconnecting" ? C.gold : C.rose;
    statusLabel = connectionStatus === "connected" ? "Live"
      : connectionStatus === "reconnecting" ? "Reconnecting..." : "Disconnected";
  } else {
    statusColor = C.sky;
    statusLabel = `Tick ${currentTick}`;
  }

  return (
    <header
      className="flex h-10 shrink-0 items-center justify-between border-b px-4"
      style={{ background: C.warmWhite, borderColor: C.border }}
    >
      {/* Left: Logo */}
      <Link
        to="/"
        className="text-sm font-semibold"
        style={{ fontFamily: "Lora, Georgia, serif", color: C.ink }}
      >
        AgentCiv
      </Link>

      {/* Centre: Stats */}
      <div className="flex items-center gap-4">
        <Stat label="Tick" value={String(currentTick)} />
        <Stat label="Agents" value={String(agentCount)} />
        <div className="flex items-center gap-1.5">
          <span
            className="inline-block h-2 w-2 rounded-full"
            style={{ background: statusColor }}
            title={statusLabel}
          />
          <span className="text-[10px]" style={{ color: C.inkMuted }}>
            {statusLabel}
          </span>
        </div>
      </div>

      {/* Right: Guide + Back link */}
      <div className="flex items-center gap-3">
        <FishbowlGuideButton onClick={onToggleGuide} />
        <Link
          to="/"
          className="text-xs font-medium transition-colors hover:underline"
          style={{ color: C.sky }}
        >
          Back to site
        </Link>
      </div>
    </header>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-[10px] font-medium uppercase tracking-wider" style={{ color: C.inkMuted }}>
        {label}
      </span>
      <span className="text-xs font-semibold tabular-nums" style={{ color: C.ink }}>
        {value}
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page wrapper
// ---------------------------------------------------------------------------

function FishbowlInner({ isReplay, source }: { isReplay: boolean; source: ReplaySource | null }) {
  const [showGuide, setShowGuide] = useState(() => {
    try {
      return !localStorage.getItem("fishbowl-guide-seen");
    } catch {
      return false;
    }
  });

  const closeGuide = () => {
    setShowGuide(false);
    try {
      localStorage.setItem("fishbowl-guide-seen", "1");
    } catch {
      // localStorage unavailable
    }
  };

  return (
    <div className="flex h-screen flex-col" style={{ background: C.cream }}>
      {source ? (
        <ReplayViewer
          source={source}
          initial={{ tick: source.ticks.min, autoplay: true }}
          header={<FishbowlTopBar onToggleGuide={() => setShowGuide((v) => !v)} isReplay />}
        />
      ) : (
        <SimulationProvider>
          <FishbowlTopBar onToggleGuide={() => setShowGuide((v) => !v)} isReplay={false} />
          <div className="relative flex-1 min-h-0">
            <FishbowlLayout />
          </div>
        </SimulationProvider>
      )}
      {showGuide && <FishbowlGuideOverlay onClose={closeGuide} />}
    </div>
  );
}

export default function Fishbowl() {
  const [mode, setMode] = useState<{ replay: ReplaySource } | { live: true } | { unreadable: ReplayLoadError } | null>(null);

  // A replay package at /replay_data/ is shown, the older layout or the
  // versioned one; with none there the page is live. A package that is there
  // and cannot be read is said so, not passed over as if it were not.
  useEffect(() => {
    let stale = false;
    openReplaySource("/replay_data/", { base: window.location.href })
      .then((source) => {
        if (!stale) setMode({ replay: source });
      })
      .catch((error: unknown) => {
        if (stale) return;
        setMode(
          kindOfProblem(error) === "not-found"
            ? { live: true }
            : {
                unreadable:
                  error instanceof ReplayLoadError
                    ? error
                    : new ReplayLoadError("network", "/replay_data/", "it could not be opened"),
              },
        );
      });
    return () => {
      stale = true;
    };
  }, []);

  if (!mode) {
    return (
      <div
        className="flex h-screen items-center justify-center"
        style={{ background: C.cream, color: C.inkMuted }}
      >
        <p className="text-sm">Loading fishbowl...</p>
      </div>
    );
  }

  if ("unreadable" in mode) {
    return (
      <div className="flex h-screen flex-col" style={{ background: C.cream }}>
        <ReplayProblem error={mode.unreadable} />
      </div>
    );
  }
  return "replay" in mode ? <FishbowlInner isReplay source={mode.replay} /> : <FishbowlInner isReplay={false} source={null} />;
}
