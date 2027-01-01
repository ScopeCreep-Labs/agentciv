/**
 * The about panel: what the package says of the run, every figure with where
 * it comes from (recorded where, derived how, supplied by the operator, or
 * not recorded and why), so that nothing shown is mistaken for more than it
 * is. For the older layout, which holds a name and little else, the panel
 * says that it records nothing of the rest, rather than filling in. It reads
 * nothing itself: the page hands it the source.
 */

import { type ReactNode } from "react";
import type { CommitWindow, Field, ReplayInfo } from "../replay/manifest";
import { isRecord } from "../replay/manifest";
import type { ReplaySource } from "../replay/source";
import { useDialog } from "./useDialog";

const C = {
  cream: "#FEFCF6",
  warmWhite: "#FFFAF0",
  border: "#E8E2D6",
  ink: "#2D2A24",
  inkLight: "#5C5648",
  inkMuted: "#8C8578",
  sky: "#5B9BD5",
};

/** A figure as the manifest holds it: its value, and under it where the value comes from. */
function Figure({ label, field, render }: { label: string; field: Field<unknown> | null | undefined; render?: (value: unknown) => ReactNode }) {
  return (
    <div className="mb-3">
      <dt className="text-[10px] font-medium uppercase tracking-wider" style={{ color: C.inkMuted }}>
        {label}
      </dt>
      <dd className="text-sm" style={{ color: C.ink }}>
        {field === null || field === undefined ? (
          <span style={{ color: C.inkMuted }}>nothing in the package says</span>
        ) : !isRecord(field) ? (
          <span style={{ color: C.inkMuted }}>not written as the format writes a field: {String(field)}</span>
        ) : "reason" in field ? (
          <span style={{ color: C.inkMuted }}>not recorded: {field.reason}</span>
        ) : render ? (
          render(field.value)
        ) : (
          String(field.value)
        )}
      </dd>
      {field && isRecord(field) && "source" in field && (
        <dd className="text-[11px]" style={{ color: C.inkMuted }}>
          {String(field.source)}
        </dd>
      )}
    </div>
  );
}

/** The older layout's word for most of what the format asks: nothing, said so. */
function OlderLayout({ what = "this" }: { what?: string }) {
  return <div className="mb-3 text-sm" style={{ color: C.inkMuted }}>The older layout records nothing of {what}.</div>;
}

function List({ items, render }: { items: Record<string, unknown>[]; render: (item: Record<string, unknown>) => ReactNode }) {
  if (items.length === 0) return <span style={{ color: C.inkMuted }}>none recorded</span>;
  return (
    <ul className="list-disc space-y-1 pl-5">
      {items.map((item, index) => (
        <li key={index}>
          {render(item)}
          {typeof item.source === "string" && <span style={{ color: C.inkMuted }}> ({item.source})</span>}
        </li>
      ))}
    </ul>
  );
}

const seconds = (value: unknown): string => {
  if (typeof value !== "number") return String(value);
  const minutes = Math.round(value / 60);
  if (minutes < 60) return `${value.toLocaleString("en-US", { maximumFractionDigits: 1 })} s (${minutes} min)`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min (${value.toLocaleString("en-US")} s)`;
};

const link = (value: unknown) => (
  <a href={String(value)} target="_blank" rel="noopener noreferrer" style={{ color: C.sky }}>
    {String(value)}
  </a>
);

export interface AboutPanelProps {
  source: ReplaySource;
  info: ReplayInfo;
  /** What the page's address asked that was not taken, in words. */
  reports: string[];
  onClose: () => void;
}

export default function AboutPanel({ source, info, reports, onClose }: AboutPanelProps) {
  useDialog(onClose);

  const older = source.formatVersion === 0;
  const models = info.models && "provider" in info.models ? info.models : null;
  const ticksSource = `recorded: ${older ? "metadata.json" : "the snapshots"}`;
  // Each end of the window named, or its absence said: a run made before a repository's first commit has none before it
  const window = (w: CommitWindow) => {
    const ends =
      w.before && w.after
        ? `between ${w.before} and ${w.after}`
        : w.before
          ? `after ${w.before}, with no later commit`
          : w.after
            ? `before ${w.after}, with no earlier commit`
            : "with no commit of the repository around it";
    return `not recorded; the run was made ${ends}${w.during.length ? `, with ${w.during.length} commits during it` : ""}`;
  };
  const integrity = older
    ? "The files are not checked: this package has no index (the older layout)."
    : source.integrity === "digest"
      ? "Each file is checked against the package's index as it loads, by its SHA-256 and its byte count."
      : source.integrity === "bytes"
        ? "Each file is checked against the package's index by its byte count only: this page is not on a secure context, where the browser offers a digest."
        : "The files are not checked: this package has no index.";
  const sections: { title: string; body: ReactNode }[] = [
    {
      title: "The run",
      body: (
        <dl>
          <Figure label="Title" field={info.titleField} />
          <Figure label="Identifier" field={info.idField} />
          {older ? (
            <>
              <dt className="text-[10px] font-medium uppercase tracking-wider" style={{ color: C.inkMuted }}>
                When
              </dt>
              <OlderLayout what="when the run was made, how long it took, or in what pieces" />
            </>
          ) : (
            <>
              <Figure label="Started" field={info.started} />
              <Figure label="Completed" field={info.completed} />
              <Figure label="Running time" field={info.runningSeconds} render={seconds} />
              <Figure label="Wall time" field={info.wallSeconds} render={seconds} />
              <Figure
                label="Segments"
                field={info.segments.length ? { value: info.segments, source: "derived: the run log" } : { value: null, reason: "no run log was kept" }}
                render={(value) => (
                  <List
                    items={value as Record<string, unknown>[]}
                    render={(s) =>
                      `ticks ${String(s.from_tick ?? "?")} to ${String(s.to_tick ?? "?")}: ${seconds(s.seconds)}${s.ended ? "" : ", not closed by the log"}`
                    }
                  />
                )}
              />
            </>
          )}
          <Figure
            label="Ticks"
            field={{
              value: `${source.ticks.min} to ${source.ticks.max}`,
              source: `${ticksSource}; ${source.ticks.snapshots} snapshots`,
            }}
          />
        </dl>
      ),
    },
    older
      ? {
          title: "What ran it",
          body: <OlderLayout what="the models, the seed, the engine's version, the commit, or the repository" />,
        }
      : {
          title: "What ran it",
          body: (
            <dl>
              <Figure
                label="Models"
                field={models ? { value: models as unknown, source: "recorded: config.yaml" } : (info.models as Field<unknown> | null)}
                render={(value) => {
                  const m = value as { provider: Field<unknown>; backends: Record<string, { model_name?: string }>; agents_assigned: Record<string, unknown> };
                  return (
                    <>
                      <div>
                        provider{" "}
                        {"reason" in m.provider ? (
                          <span style={{ color: C.inkMuted }}>not recorded: {m.provider.reason}</span>
                        ) : (
                          String(m.provider.value)
                        )}
                        {"source" in m.provider && <span style={{ color: C.inkMuted }}> ({m.provider.source})</span>}
                      </div>
                      {Object.entries(m.backends).map(([name, backend]) => (
                        <div key={name}>
                          {name}: {String(backend?.model_name ?? JSON.stringify(backend))}
                        </div>
                      ))}
                      {Object.keys(m.agents_assigned).length > 0 && <div>agents assigned to backends: {JSON.stringify(m.agents_assigned)}</div>}
                    </>
                  );
                }}
              />
              <Figure label="Seed" field={info.seed} />
              <Figure label="Engine version" field={info.engineVersion} />
              <Figure label="Commit" field={info.commit} />
              <Figure
                label="Where the run sits in the repository's history"
                field={info.commitWindow}
                render={(value) => window(value as CommitWindow)}
              />
              <Figure label="Repository" field={info.repositoryUrl} render={link} />
              <Figure label="Upstream" field={info.upstreamUrl} render={link} />
            </dl>
          ),
        },
    older ? (
      { title: "What was done to it, and what is wrong with it", body: <OlderLayout what="interventions, anomalies, limitations, or anything the format asks for" /> }
    ) : (
      {
        title: "What was done to it, and what is wrong with it",
        body: (
          <dl>
            <Figure
              label="Interventions"
              field={{ value: info.interventions, source: "the source of each is named" }}
              render={(value) => (
                <List items={value as Record<string, unknown>[]} render={(i) => `tick ${String(i.tick)}: ${String(i.what)}${i.at ? `, at ${String(i.at)}` : ""}`} />
              )}
            />
            <Figure
              label="Anomalies"
              field={{ value: info.anomalies, source: "the source of each is named" }}
              render={(value) => (
                <List
                  items={value as Record<string, unknown>[]}
                  render={(a) =>
                    `${String(a.kind)}${Array.isArray(a.ticks) ? ` (ticks ${(a.ticks as number[]).join(", ")})` : ""}: ${String(a.note ?? a.reason ?? "")}`
                  }
                />
              )}
            />
            <Figure
              label="Limitations"
              field={{ value: info.limitations, source: "the source of each is named" }}
              render={(value) => <List items={value as Record<string, unknown>[]} render={(l) => String(l.text)} />}
            />
            <Figure
              label="Not recorded"
              field={{ value: info.unavailable, source: "written by this export" }}
              render={(value) =>
                (value as { field: string; reason: string }[]).length === 0 ? (
                  <span style={{ color: C.inkMuted }}>nothing the format asks for is missing</span>
                ) : (
                  <List
                    items={(value as { field: string; reason: string }[]).map((u) => ({ ...u }))}
                    render={(u) => `${String(u.field)}: ${String(u.reason)}`}
                  />
                )
              }
            />
          </dl>
        ),
      }
    ),
    {
      title: "The package",
      body: (
        <dl>
          {older ? (
            <Figure
              label="Format"
              field={{
                value: "the older layout (metadata.json): it declares no format, and this viewer reads it as version 0",
                source: "the viewer's reading of the file's shape",
              }}
            />
          ) : (
            <>
              <Figure label="Format" field={{ value: `agentciv-replay, version ${info.formatVersion}`, source: "declared by the manifest" }} />
              <Figure
                label="Made by"
                field={info.generated ? { value: info.generated, source: "written by this export" } : null}
                render={(value) => {
                  const g = value as Record<string, Field<string>>;
                  const one = (f: Field<string> | undefined) => (f?.value ?? `not recorded: ${f?.reason ?? ""}`);
                  return (
                    <div>
                      {String(g.by)}, version {one(g.exporter_version as Field<string> | undefined)}, at commit{" "}
                      {one(g.exporter_commit as Field<string> | undefined)}, on {String(g.at)}
                    </div>
                  );
                }}
              />
            </>
          )}
          <Figure label="Integrity" field={{ value: integrity, source: "derived: what this page can do" }} />
          <Figure
            label="Figures worked out by the viewer"
            field={{
              value: "Every figure above says where it comes from. Those the viewer works out itself, from the files of a tick, are: an agent's capability (how far its perception has fallen), whether its needs are critical, the population counts, the share of agents accepting a rule, and a movement between two ticks.",
              source: "derived by this viewer from the records of the tick",
            }}
          />
          <Figure
            label="Theme"
            field={{
              value: "This viewer is light. A dark theme is reserved for a later change; a link asking for dark or system shows light, as the documentation says.",
              source: "this viewer",
            }}
          />
        </dl>
      ),
    },
  ];
  if (reports.length > 0) {
    sections.push({
      title: "What the address asked that was not taken",
      body: (
        <ul className="list-disc space-y-1 pl-5">
          {reports.map((report, index) => (
            <li key={index}>{report}</li>
          ))}
        </ul>
      ),
    });
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="About this replay"
      className="absolute inset-0 z-30 flex items-start justify-center overflow-y-auto p-4"
      style={{ background: "rgba(45, 42, 36, 0.35)" }}
      data-testid="about-panel"
    >
      <div className="w-full max-w-2xl rounded-lg shadow-xl" style={{ background: C.cream, border: `1px solid ${C.border}` }}>
        <div className="sticky top-0 flex items-center justify-between border-b px-5 py-3" style={{ background: C.warmWhite, borderColor: C.border }}>
          <h2 className="text-base font-semibold" style={{ fontFamily: "Lora, Georgia, serif", color: C.ink }}>
            About this replay
          </h2>
          <button
            onClick={onClose}
            autoFocus
            className="flex h-8 w-8 items-center justify-center rounded-full text-lg"
            style={{ color: C.inkMuted, background: "#FDF6E3" }}
            aria-label="Close"
          >
            ×
          </button>
        </div>
        <div className="max-h-[calc(100vh-6rem)] overflow-y-auto px-5 py-4">
          {sections.map((section) => (
            <section key={section.title} className="mb-5">
              <h3 className="mb-2 text-sm font-semibold" style={{ color: C.inkLight, fontFamily: "Lora, Georgia, serif" }}>
                {section.title}
              </h3>
              {section.body}
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}
