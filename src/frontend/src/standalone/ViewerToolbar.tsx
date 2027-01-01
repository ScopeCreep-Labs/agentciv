/**
 * The viewer's toolbar: playback, the tick of the total, the speed, the four
 * panels, and the page's own acts (about, open in a new tab, copy a link,
 * copy an embed). It reads the simulation's context, so it sits inside the
 * provider; the page hands it what only the page knows.
 */

import { useSimulation } from "../simulation/context";
import { SPEED_RANGE } from "../replay/params";

const C = {
  warmWhite: "#FFFAF0",
  border: "#E8E2D6",
  ink: "#2D2A24",
  inkMuted: "#8C8578",
  sky: "#5B9BD5",
};

/** The speeds a viewer offers, in ticks a second. */
const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16];

const PANELS = [
  ["inspector", "Inspector"],
  ["spotlight", "Spotlight"],
  ["chronicle", "Chronicle"],
  ["rules", "Rules"],
] as const;

export interface ViewerToolbarProps {
  onAbout: () => void;
  /** Open the full replay, as it stands, in a new tab. */
  onOpenOutside: () => void;
  onCopyLink: () => void;
  onCopyEmbed: () => void;
  /** What was just copied, so the button can say so for a moment. */
  copied: "link" | "embed" | null;
}

export default function ViewerToolbar({ onAbout, onOpenOutside, onCopyLink, onCopyEmbed, copied }: ViewerToolbarProps) {
  const { playing, togglePlayPause, currentTick, latestTick, speed, setSpeed, panel, selectPanel, replayInfo } = useSimulation();
  const button = "shrink-0 rounded-md px-2 py-1 text-xs font-medium transition-colors hover:bg-[#F3EDE0]";
  return (
    <div
      role="group"
      aria-label="Replay controls"
      className="flex h-10 shrink-0 items-center gap-1 overflow-x-auto border-b px-2 [scrollbar-width:none]"
      style={{ background: C.warmWhite, borderColor: C.border, color: C.ink }}
      data-testid="viewer-toolbar"
    >
      <button
        onClick={togglePlayPause}
        className={button}
        style={{ width: 28, height: 28, padding: 0 }}
        aria-label={playing ? "Pause" : "Play"}
        title={playing ? "Pause" : "Play"}
      >
        {playing ? (
          <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor" aria-hidden="true">
            <rect x="2" y="1" width="4" height="12" rx="1" />
            <rect x="8" y="1" width="4" height="12" rx="1" />
          </svg>
        ) : (
          <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor" aria-hidden="true">
            <path d="M3 1.5v11l9-5.5L3 1.5z" />
          </svg>
        )}
      </button>
      <span className="shrink-0 text-xs tabular-nums" style={{ color: C.inkMuted }} data-testid="tick-of-total">
        {currentTick} / {latestTick}
      </span>
      <select
        value={String(speed ?? 1)}
        onChange={(e) => setSpeed?.(Number(e.target.value))}
        className="shrink-0 rounded-md border-0 bg-transparent py-0.5 text-xs tabular-nums focus:outline-none focus-visible:ring-2 focus-visible:ring-[#5B9BD5]"
        style={{ color: C.ink }}
        aria-label="Speed, ticks a second"
      >
        {[...new Set([...SPEEDS, speed ?? 1])].filter((s) => s >= SPEED_RANGE[0] && s <= SPEED_RANGE[1]).sort((a, b) => a - b).map((s) => (
          <option key={s} value={String(s)}>
            {s}×
          </option>
        ))}
      </select>
      <span className="mx-1 hidden h-5 w-px shrink-0 md:inline-block" style={{ background: C.border }} />
      {PANELS.map(([key, label]) => (
        <button
          key={key}
          onClick={() => selectPanel(key)}
          className={`${button} ${panel === key ? "font-semibold" : "opacity-70"}`}
          aria-pressed={panel === key}
          style={panel === key ? { boxShadow: `inset 0 -2px 0 ${C.sky}` } : undefined}
        >
          {label}
        </button>
      ))}
      <span className="mx-1 hidden h-5 w-px shrink-0 md:inline-block" style={{ background: C.border }} />
      <button onClick={onAbout} className={button}>
        About
      </button>
      <button onClick={onOpenOutside} className={button}>
        Open in a new tab
      </button>
      <button onClick={onCopyLink} className={button}>
        {copied === "link" ? "Copied" : "Copy link"}
      </button>
      <button onClick={onCopyEmbed} className={button}>
        {copied === "embed" ? "Copied" : "Copy embed"}
      </button>
      <span role="status" className="sr-only">
        {copied ? `The ${copied} is copied.` : ""}
      </span>
      {replayInfo && (
        <span className="ml-2 hidden min-w-0 truncate text-xs lg:inline-block" style={{ color: C.inkMuted }} title={replayInfo.title}>
          {replayInfo.title}
        </span>
      )}
    </div>
  );
}
