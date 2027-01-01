/**
 * The standalone replay page: the viewer under its toolbar, with the run's
 * address in the page's own URL. It reads the address once the package is
 * open (so that what the address asks can be checked against the run), keeps
 * the address current as the view changes, and offers the about panel, a
 * link to the view, an embed of it, and the full replay in a new tab. It is
 * the whole document: no site navigation, in or out of an embed.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type Prepared, ReplayViewer } from "../replay/ReplayViewer";
import {
  buildEmbedCode,
  buildViewUrl,
  DEFAULT_EMBED_HEIGHT,
  DEFAULT_VIEW,
  type Known,
  parseViewParams,
  type ViewState,
} from "../replay/params";
import type { ReplaySource } from "../replay/source";
import type { ReplayView } from "../hooks/useReplayEngine";
import AboutPanel from "./AboutPanel";
import ViewerToolbar from "./ViewerToolbar";
import { useDialog } from "./useDialog";
import { ViewBoundary } from "../replay/Boundary";

const C = {
  cream: "#FEFCF6",
  inkMuted: "#8C8578",
  ink: "#2D2A24",
  sky: "#5B9BD5",
};

/** What the page shows when no replay is linked: how to link one. */
export function NoReplayLinked() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center" role="status" data-testid="no-replay">
      <h1 className="text-lg font-semibold" style={{ fontFamily: "Lora, Georgia, serif", color: C.ink }}>
        No replay is linked
      </h1>
      <p className="max-w-xl text-sm leading-relaxed" style={{ color: "#5C5648" }}>
        Open this page with <code className="rounded bg-[#F3EDE0] px-1">?replay=&lt;address of a package&gt;</code>, the address of a package directory, its
        <code className="rounded bg-[#F3EDE0] px-1"> manifest.json</code>, or an older layout's <code className="rounded bg-[#F3EDE0] px-1">metadata.json</code>.
        The rest of the view can follow in the address:
      </p>
      <p className="max-w-2xl text-xs leading-relaxed" style={{ color: C.inkMuted }}>
        <code>tick</code> (the last by default), <code>agent</code> (its number), <code>structure</code> (a tile as x,y), <code>panel</code> (inspector, spotlight,
        chronicle, rules), <code>filter</code> (reasoning, conversation, building, watcher, all), <code>autoplay</code>, <code>speed</code> (0.25 to 16),{" "}
        <code>embed</code>, <code>theme</code>.
      </p>
      <p className="max-w-2xl text-xs" style={{ color: C.inkMuted }}>
        For example: <code>?replay=/runs/pilot-001/manifest.json&amp;tick=26&amp;agent=4&amp;panel=inspector</code>
      </p>
    </div>
  );
}

/** In an embed, what the address asked that was not taken: one brief, dismissible line. */
export function ReportsLine({ reports, onAbout }: { reports: string[]; onAbout: () => void }) {
  const [dismissed, setDismissed] = useState(false);
  if (dismissed || reports.length === 0) return null;
  return (
    <div
      role="status"
      className="flex items-start gap-3 border-b px-4 py-1.5 text-xs"
      style={{ background: "#FDF6E3", borderColor: "#E8D59A", color: "#5C5648" }}
      data-testid="reports-line"
    >
      <span className="flex-1">
        {reports[0]}
        {reports.length > 1 && ` (+${reports.length - 1} more)`}
      </span>
      <button onClick={onAbout} className="shrink-0 rounded px-1.5 py-0.5 text-xs font-medium hover:bg-[#F3EDE0]">
        About
      </button>
      <button onClick={() => setDismissed(true)} className="shrink-0 rounded px-1.5 py-0.5 text-xs font-medium hover:bg-[#F3EDE0]" aria-label="Dismiss">
        Dismiss
      </button>
    </div>
  );
}

/** Text the clipboard would not take, laid out to be selected and copied by hand. */
function ToCopyByHand({ text, onClose }: { text: string; onClose: () => void }) {
  useDialog(onClose);
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="To copy by hand"
      className="absolute inset-0 z-40 flex items-center justify-center p-4"
      style={{ background: "rgba(45, 42, 36, 0.35)" }}
      data-testid="copy-by-hand"
    >
      <div className="flex w-full max-w-2xl flex-col gap-2 rounded-lg p-4" style={{ background: C.cream }}>
        <p className="text-sm" style={{ color: "#5C5648" }}>
          The browser would not let this page use the clipboard. Select the text and copy it.
        </p>
        <textarea
          autoFocus
          readOnly
          value={text}
          rows={6}
          onFocus={(e) => e.currentTarget.select()}
          className="w-full rounded border p-2 text-xs"
          style={{ borderColor: "#E8E2D6" }}
        />
        <button onClick={onClose} className="self-end rounded-md px-2 py-1 text-xs font-medium hover:bg-[#F3EDE0]" style={{ color: C.ink }}>
          Close
        </button>
      </div>
    </div>
  );
}

/** When the about panel itself cannot be shown: said, with the way back kept. */
function PanelFailed({ onClose }: { onClose: () => void }) {
  useDialog(onClose);
  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label="About this replay"
      className="absolute inset-0 z-30 flex items-start justify-center p-4"
      style={{ background: "rgba(45, 42, 36, 0.35)" }}
      data-testid="about-failed"
    >
      <div className="flex w-full max-w-2xl flex-col gap-2 rounded-lg p-4" style={{ background: C.cream, border: "1px solid #E8E2D6" }}>
        <p className="text-sm font-semibold" style={{ fontFamily: "Lora, Georgia, serif", color: C.ink }}>
          The about panel could not be shown.
        </p>
        <p className="text-sm" style={{ color: "#5C5648" }}>
          Something in what the package says of the run is not as the viewer reads it. The replay itself is not affected.
        </p>
        <button onClick={onClose} autoFocus className="self-end rounded-md px-2 py-1 text-xs font-medium hover:bg-[#F3EDE0]" style={{ color: C.ink }}>
          Close
        </button>
      </div>
    </div>
  );
}

export default function ReplayApp() {
  const [search, setSearch] = useState(() => window.location.search);
  const [reports, setReports] = useState<string[]>([]);
  const [about, setAbout] = useState(false);
  const [copied, setCopied] = useState<"link" | "embed" | null>(null);
  const [byHand, setByHand] = useState<string | null>(null);
  const [source, setSource] = useState<ReplaySource | null>(null);
  // What the address says now: the replay, and whether this is an embed
  const asked = useMemo(() => parseViewParams(search).view, [search]);
  // The address the page was opened with, kept as it was: what it asked is
  // settled once, when the package is open, and not again as the view moves
  const openedWith = useRef(search);
  // The page's own address, without its query: what a relative `replay` is taken from. Taken once,
  // since the query follows the view and a changing base would open the package again at every tick
  const page = useMemo(() => document.baseURI.split(/[?#]/)[0], []);
  const copiedTimer = useRef<number | null>(null);

  useEffect(() => {
    if (reports.length > 0) console.info("The replay's address asked, and was not given:\n" + reports.map((r) => `- ${r}`).join("\n"));
  }, [reports]);

  // The view to start from: what the address asked, checked against the run now that it is open
  const prepare = useCallback(
    async (opened: ReplaySource): Promise<Prepared> => {
      // The older layout learns when each agent was alive from its files, as they are read
      if (opened.formatVersion === 0) await opened.ready;
      const known: Known = {
        minTick: opened.ticks.min,
        maxTick: opened.ticks.max,
        agentTicks: (id) => opened.agentTicks(id),
        structureAt: () => true,
      };
      const parsed = parseViewParams(openedWith.current, known);
      const said = [...parsed.reports];
      const view = parsed.view;
      const tick = view.tick ?? opened.ticks.max;
      if (view.structure) {
        // Whether a structure stood on the tile at the tick: the world file of the tick says
        const { x, y } = view.structure;
        try {
          const world = await opened.world(tick);
          const tile = (world.tiles as unknown as { structures?: unknown }[][] | undefined)?.[x]?.[y];
          if (!Array.isArray(tile?.structures) || !(tile.structures as { health?: unknown }[]).some((s) => typeof s?.health === "number" && s.health > 0)) {
            said.push(`structure=${x},${y} was not standing at tick ${tick}; no structure is selected.`);
            view.structure = null;
          }
        } catch {
          // The viewer's own bar says what could not be read; the page carries on
          said.push(`structure=${x},${y} could not be checked against tick ${tick}, which could not be read; no structure is selected.`);
          view.structure = null;
        }
      }
      let corrected: "autoplay" | undefined;
      if (parseViewParams(openedWith.current).view.embed && view.autoplay) {
        said.push("autoplay=true is not taken in an embed: it starts paused.");
        view.autoplay = false;
        corrected = "autoplay";
      }
      return {
        initial: { tick, agent: view.agent, structure: view.structure, panel: view.panel, autoplay: view.autoplay, speed: view.speed },
        filter: view.filter,
        reports: said,
        corrected,
      };
    },
    [],
  );

  // What the address asked and was not given is kept; and where what was
  // not given was the play itself, the address stops asking for it
  const tookReports = useCallback((given: string[], corrected?: "autoplay") => {
    setReports(given);
    if (corrected === "autoplay") {
      const url = new URL(window.location.href);
      url.searchParams.delete("autoplay");
      window.history.replaceState(null, "", url);
      setSearch(url.search);
    }
  }, []);

  // The address follows the view
  const onViewChange = useCallback((view: ReplayView) => {
    const current = parseViewParams(window.location.search).view;
    const next: ViewState = {
      ...current,
      tick: view.tick,
      agent: view.agent,
      structure: view.structure,
      panel: view.panel ?? current.panel,
      filter: view.filter ?? current.filter,
      speed: view.speed ?? current.speed,
    };
    // The page's own address keeps what the page is (an embed stays one); a link out of it does not
    const url = buildViewUrl(window.location.href, next, { keepEmbed: true });
    if (url !== window.location.href) {
      window.history.replaceState(null, "", url);
      setSearch(new URL(url).search);
    }
  }, []);

  const currentView = useCallback((): ViewState & { replay: string | null } => {
    const view = parseViewParams(window.location.search).view;
    return { ...DEFAULT_VIEW, ...view };
  }, []);

  const pageAddress = useCallback(() => {
    const url = new URL(window.location.href);
    url.search = "";
    url.hash = "";
    return url.href;
  }, []);

  const copy = useCallback(
    async (what: "link" | "embed") => {
      const view = currentView();
      const text =
        what === "link"
          ? buildViewUrl(window.location.href, { ...view, embed: false })
          : buildEmbedCode(
              pageAddress(),
              { ...view, embed: true },
              { title: source?.info.title ?? "Replay", height: document.getElementById("root")?.clientHeight || DEFAULT_EMBED_HEIGHT },
            );
      let taken = true;
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        // A clipboard the browser would not let it have: the text is laid out to be copied by hand
        taken = false;
        setByHand(text);
      }
      setCopied(taken ? what : null);
      if (taken) {
        if (copiedTimer.current !== null) window.clearTimeout(copiedTimer.current);
        copiedTimer.current = window.setTimeout(() => setCopied(null), 2000);
      }
    },
    [currentView, pageAddress, source],
  );

  const closeAbout = useCallback(() => setAbout(false), []);
  const closeByHand = useCallback(() => setByHand(null), []);

  const openOutside = useCallback(() => {
    const url = buildViewUrl(window.location.href, { ...currentView(), embed: false });
    window.open(url, "_blank", "noopener,noreferrer");
  }, [currentView]);

  useEffect(() => {
    document.documentElement.dataset.embed = asked.embed ? "true" : "false";
    document.documentElement.dataset.theme = asked.theme;
  }, [asked.embed, asked.theme]);

  return (
    <div className="relative flex h-full min-h-0 flex-col" style={{ background: C.cream }} data-testid="replay-app" data-embed={asked.embed ? "true" : "false"}>
      {/* While a dialog is open, the viewer behind it is out of reach of the keyboard and of pointers */}
      <div className="flex min-h-0 flex-1 flex-col" inert={about || byHand !== null} data-testid="viewer-holder">
        {!asked.replay ? (
          <NoReplayLinked />
        ) : (
          <ReplayViewer
            replay={asked.replay}
            base={page}
            prepare={prepare}
            onViewChange={onViewChange}
            onOpened={setSource}
            onReports={tookReports}
            header={
              <ViewerToolbar
                onAbout={() => setAbout(true)}
                onOpenOutside={openOutside}
                onCopyLink={() => void copy("link")}
                onCopyEmbed={() => void copy("embed")}
                copied={copied}
              />
            }
          />
        )}
      </div>
      {asked.embed && (
        <div className="pointer-events-none absolute top-10 right-0 left-0 flex justify-center" inert={about || byHand !== null} data-testid="reports-holder">
          <div className="pointer-events-auto">
            <ReportsLine reports={reports} onAbout={() => setAbout(true)} />
          </div>
        </div>
      )}
      {about && source && (
        <ViewBoundary what="The about panel" fallback={() => <PanelFailed onClose={closeAbout} />}>
          <AboutPanel source={source} info={source.info} reports={reports} onClose={closeAbout} />
        </ViewBoundary>
      )}
      {byHand !== null && <ToCopyByHand text={byHand} onClose={closeByHand} />}
    </div>
  );
}
