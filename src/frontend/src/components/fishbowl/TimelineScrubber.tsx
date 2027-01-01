/**
 * TimelineScrubber — thin horizontal bar at the bottom of the fishbowl.
 *
 * Shows: tick range, draggable handle, milestone markers, LIVE indicator.
 * Dragging to a historical tick fetches that state. "LIVE" returns to real-time.
 */

import { useState, useRef, useCallback, useEffect } from "react";
import { useSimulation } from "../../simulation/context";
import { SPEED_RANGE } from "../../replay/params";

// ---------------------------------------------------------------------------
// Colours
// ---------------------------------------------------------------------------

const C = {
  ink: "#2D2A24",
  inkMuted: "#8C8578",
  gold: "#C5962B",
  goldLight: "#E8D59A",
  sage: "#6B9B7B",
  sky: "#5B9BD5",
  border: "#E8E2D6",
  warmWhite: "#FFFAF0",
  cream: "#FEFCF6",
};

/** Ticks are numbered from here. */
const MIN_TICK = 0;

/** The speeds a viewer offers, in ticks a second. */
const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16];

export default function TimelineScrubber() {
  const { currentTick, latestTick, isLive, seekToTick, goLive, playing, togglePlayPause, speed, setSpeed, milestones } =
    useSimulation();
  const trackRef = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);
  const [hoverTick, setHoverTick] = useState<number | null>(null);

  const maxTick = Math.max(latestTick, 1);
  const progress = maxTick > 0 ? currentTick / maxTick : 0;

  // Convert pixel position to tick
  const posToTick = useCallback(
    (clientX: number) => {
      const track = trackRef.current;
      if (!track) return 0;
      const rect = track.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      return Math.round(ratio * maxTick);
    },
    [maxTick],
  );

  const handleMouseMove = useCallback(
    (e: React.MouseEvent) => {
      setHoverTick(posToTick(e.clientX));
    },
    [posToTick],
  );

  // The drag in progress, if any, so it can also be ended from here
  const stopDragRef = useRef<(() => void) | null>(null);

  // Press on the track to seek, keep seeking while the pointer moves anywhere on
  // the page, and stop when it is released. The listeners go on in this handler,
  // so a release can never arrive before they are listening. A release that
  // never arrives (the window lost focus mid-drag) is caught by the blur
  // listener, and by a move with no button held.
  const handleMouseDown = useCallback(
    (e: React.MouseEvent) => {
      if (e.button !== 0) return;
      stopDragRef.current?.();
      let tick = posToTick(e.clientX);
      const move = (ev: MouseEvent) => {
        if (ev.buttons === 0) {
          stop();
          return;
        }
        const next = posToTick(ev.clientX);
        if (next === tick) return;
        tick = next;
        seekToTick(tick);
      };
      const stop = (ev?: MouseEvent) => {
        if (ev && ev.button !== 0) return;
        stopDragRef.current = null;
        setDragging(false);
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", stop);
        window.removeEventListener("blur", onBlur);
      };
      const onBlur = () => stop();
      stopDragRef.current = stop;
      setDragging(true);
      if (tick !== currentTick) {
        seekToTick(tick);
      }
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", stop);
      window.addEventListener("blur", onBlur);
    },
    [posToTick, currentTick, seekToTick],
  );

  // A drag still open when the scrubber goes away ends here
  useEffect(() => () => stopDragRef.current?.(), []);

  // The track is a slider: arrow keys step one tick, Home and End go to the ends
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      const step =
        e.key === "ArrowLeft" || e.key === "ArrowDown"
          ? -1
          : e.key === "ArrowRight" || e.key === "ArrowUp"
            ? 1
            : 0;
      if (step !== 0) {
        e.preventDefault();
        seekToTick(Math.max(MIN_TICK, Math.min(maxTick, currentTick + step)));
      } else if (e.key === "Home" || e.key === "End") {
        e.preventDefault();
        seekToTick(e.key === "Home" ? MIN_TICK : maxTick);
      }
    },
    [currentTick, maxTick, seekToTick],
  );

  return (
    <div
      className="flex h-10 items-center gap-2 border-t px-3 sm:gap-3 sm:px-4"
      style={{ background: C.warmWhite, borderColor: C.border }}
    >
      {/* Play/Pause (replay mode only) */}
      {togglePlayPause && (
        <button
          onClick={togglePlayPause}
          className="flex shrink-0 items-center justify-center rounded-md transition-colors hover:bg-[#F3EDE0]"
          style={{ width: 28, height: 28, color: C.ink }}
          aria-label={playing ? "Pause" : "Play"}
          title={playing ? "Pause" : "Play"}
        >
          {playing ? (
            <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor">
              <rect x="2" y="1" width="4" height="12" rx="1" />
              <rect x="8" y="1" width="4" height="12" rx="1" />
            </svg>
          ) : (
            <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor">
              <path d="M3 1.5v11l9-5.5L3 1.5z" />
            </svg>
          )}
        </button>
      )}

      {/* Speed (replay mode only) */}
      {speed !== undefined && setSpeed && (
        <label className="flex shrink-0 items-center gap-1 text-[10px] font-medium" style={{ color: C.inkMuted }}>
          <span className="sr-only">Speed</span>
          <select
            value={String(speed)}
            onChange={(e) => setSpeed(Number(e.target.value))}
            className="rounded-md border-0 bg-transparent py-0.5 text-[11px] font-medium tabular-nums focus:outline-none"
            style={{ color: C.ink }}
            aria-label="Speed, ticks a second"
          >
            {[...new Set([...SPEEDS, speed])].filter((s) => s >= SPEED_RANGE[0] && s <= SPEED_RANGE[1]).sort((a, b) => a - b).map((s) => (
              <option key={s} value={String(s)}>
                {s}×
              </option>
            ))}
          </select>
        </label>
      )}

      {/* The first tick's label: hidden on a narrow canvas, where the track needs the room to be scrubbed at all */}
      <span className="hidden shrink-0 text-[10px] font-medium tabular-nums sm:inline" style={{ color: C.inkMuted }}>
        Tick {MIN_TICK}
      </span>

      {/* Track */}
      <div
        ref={trackRef}
        role="slider"
        tabIndex={0}
        aria-label="Timeline"
        aria-valuemin={MIN_TICK}
        aria-valuemax={Math.max(maxTick, currentTick)}
        aria-valuenow={currentTick}
        aria-valuetext={`Tick ${currentTick}`}
        onKeyDown={handleKeyDown}
        className="relative flex-1 select-none"
        style={{ height: 20 }}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseLeave={() => setHoverTick(null)}
      >
        {/* Track background */}
        <div
          className="absolute top-1/2 left-0 right-0 -translate-y-1/2 rounded-full"
          style={{ height: 4, background: C.border }}
        />

        {/* Filled portion */}
        <div
          className="absolute top-1/2 left-0 -translate-y-1/2 rounded-full transition-[width] duration-200"
          style={{
            height: 4,
            width: `${progress * 100}%`,
            background: isLive ? C.sage : C.sky,
          }}
        />

        {/* Milestone markers */}
        {milestones.map((m, i) => {
          const mPos = maxTick > 0 ? (m.tick / maxTick) * 100 : 0;
          return (
            <div
              key={i}
              className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full"
              style={{
                left: `${mPos}%`,
                width: 6,
                height: 6,
                background: C.gold,
                border: `1px solid ${C.goldLight}`,
              }}
              title={`${m.name} (tick ${m.tick})`}
            />
          );
        })}

        {/* Handle */}
        <div
          className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full shadow-sm transition-[left] duration-200"
          style={{
            left: `${progress * 100}%`,
            width: 14,
            height: 14,
            background: isLive ? C.sage : C.sky,
            border: `2px solid ${C.warmWhite}`,
          }}
        />

        {/* Hover tooltip */}
        {hoverTick != null && !dragging && (
          <div
            className="absolute -top-6 -translate-x-1/2 rounded px-1.5 py-0.5 text-[10px] font-medium shadow-sm"
            style={{
              left: `${(hoverTick / maxTick) * 100}%`,
              background: C.warmWhite,
              color: C.inkMuted,
              border: `1px solid ${C.border}`,
            }}
          >
            tick {hoverTick}
          </div>
        )}
      </div>

      {/* The last tick's label: hidden on a narrow canvas, for the track */}
      <span className="hidden shrink-0 text-[10px] font-medium tabular-nums sm:inline" style={{ color: C.inkMuted }}>
        Tick {latestTick}
      </span>

      {/* LIVE button */}
      <button
        onClick={goLive}
        className={`flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold transition-all ${
          isLive
            ? "shadow-sm"
            : "opacity-70 hover:opacity-100"
        }`}
        style={{
          background: isLive ? C.sage : "transparent",
          color: isLive ? "#fff" : C.sage,
          border: isLive ? "none" : `1px solid ${C.sage}`,
        }}
      >
        {/* Pulsing green dot */}
        <span
          className={`inline-block h-2 w-2 rounded-full ${isLive ? "animate-pulse" : ""}`}
          style={{
            background: isLive ? "#86EFAC" : C.inkMuted,
          }}
        />
        {isLive ? "LIVE" : "LATEST"}
      </button>
    </div>
  );
}
