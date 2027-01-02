/**
 * LiveFeed — scrolling real-time event stream.
 *
 * Events arrive via the SimulationContext (populated by WebSocket).
 * Four visual categories: Reasoning, Conversations, Building, Chronicler.
 * Clicking an agent ID selects it on the canvas + opens Inspector.
 */

import { useState, useRef, useEffect, useCallback, useId } from "react";
import { useSimulation, type FeedEvent } from "../../simulation/context";
import type { FeedFilter } from "../../replay/params";
import { BusEventType } from "../../types";
import { tickReportLine } from "./tickReport";
import type { Upkeep } from "../../simulation/upkeep";

// ---------------------------------------------------------------------------
// Event categorisation
// ---------------------------------------------------------------------------

type EventCategory = "reasoning" | "conversation" | "building" | "watcher";

/** How much of a thought or a message the feed shows before it is cut short. */
export const THOUGHT_CHARS = 200;
export const MESSAGE_CHARS = 120;

function categorise(type: string): EventCategory {
  switch (type) {
    case BusEventType.REASONING_STEP:
    case BusEventType.GOAL_SET:
    case BusEventType.GOAL_COMPLETED:
    case BusEventType.PLAN_UPDATED:
    case BusEventType.AGENT_NAMED:
    case BusEventType.ACTION_TAKEN:
    case BusEventType.OBSERVATION:
      return "reasoning";

    case BusEventType.MESSAGE_SENT:
    case BusEventType.MESSAGE_RECEIVED:
      return "conversation";

    case BusEventType.STRUCTURE_BUILT:
    case BusEventType.STRUCTURE_DISCOVERED:
    case BusEventType.COMPOSITION_DISCOVERED:
    case BusEventType.COMPOSITION_FAILED:
    case BusEventType.INNOVATION_SUCCEEDED:
    case BusEventType.INNOVATION_FAILED:
    case BusEventType.SPECIALISATION_GAINED:
    case BusEventType.RESOURCE_STORED:
    case BusEventType.RESOURCE_CONSUMED:
    case BusEventType.RESOURCE_GIVEN:
    case BusEventType.MARKER_READ:
    case BusEventType.STRUCTURE_REPAIRED:
    case BusEventType.STRUCTURE_DECAYED:
    case BusEventType.RULE_PROPOSED:
    case BusEventType.RULE_ACCEPTED:
    case BusEventType.RULE_ESTABLISHED:
      return "building";

    case BusEventType.WATCHER_NARRATIVE:
    case BusEventType.WATCHER_MILESTONE:
    case BusEventType.WATCHER_TICK_REPORT:
      return "watcher";

    default:
      return "reasoning";
  }
}

const CATEGORY_STYLES: Record<
  EventCategory,
  { bg: string; icon: string; accent: string }
> = {
  reasoning: {
    bg: "bg-[#FEFCF6]",
    icon: "\uD83D\uDCAD", // thought bubble
    accent: "text-[#8C8578]",
  },
  conversation: {
    bg: "bg-[#E3F0FA]",
    icon: "\uD83D\uDCAC", // speech
    accent: "text-[#5B9BD5]",
  },
  building: {
    bg: "bg-[#FDF6E3]",
    icon: "\uD83D\uDD28", // hammer
    accent: "text-[#C5962B]",
  },
  watcher: {
    bg: "bg-[#E8F2EC]",
    icon: "\uD83D\uDCDC", // scroll
    accent: "text-[#6B9B7B]",
  },
};

// ---------------------------------------------------------------------------
// Format event into display text
// ---------------------------------------------------------------------------

/** A place as the engine records it: `at (x, y)`, or nothing where the record holds none. */
const atPosition = (position: unknown): string => {
  const place = position as { x?: unknown; y?: unknown } | undefined;
  return place && typeof place.x === "number" && typeof place.y === "number" ? ` at (${place.x}, ${place.y})` : "";
};
/** A resource as it is named, or a plain word where the record holds none. */
const resourceOf = (value: unknown): string => (typeof value === "string" && value ? value : "a resource");
/** A structure as it is named: its own name if it was given one, else its kind. */
const structureOf = (kind: unknown, name: unknown): string =>
  typeof name === "string" && name ? name : typeof kind === "string" && kind ? kind : "structure";

/** An event as a line or two of the feed; `cut` says a thought, a message or a rule was cut short, and `whole` asks for all of it. */
export interface FeedLine {
  primary: string;
  secondary?: string;
  cut?: boolean;
}

/** A recorded text cut to what the feed shows at first, or whole; `cut` says it was cut. */
function wholeText(text: string, whole: boolean): { shown: string; cut: boolean } {
  const cut = text.length > THOUGHT_CHARS;
  return { cut, shown: cut && !whole ? text.slice(0, THOUGHT_CHARS - 3) + "..." : text };
}

function formatEvent(ev: FeedEvent, whole = false): FeedLine {
  // An event without its data is a record the viewer names by drawing the rest
  const d = (ev.data ?? {}) as Record<string, unknown>;
  const agentPrefix = ev.agent_id != null ? `Agent ${ev.agent_id}` : "";

  switch (ev.type) {
    case BusEventType.REASONING_STEP: {
      // The agentic loop emits the agent's full inner monologue in data.response
      const thought = (d.response as string) ?? (d.summary as string) ?? (d.reasoning as string) ?? "thinking...";
      // Cut short in the feed, and openable whole, as recorded
      const cut = thought.length > THOUGHT_CHARS;
      const shown = cut && !whole ? thought.slice(0, THOUGHT_CHARS - 3) + "..." : thought;
      return {
        primary: `${agentPrefix}: ${shown}`,
        cut,
      };
    }
    case BusEventType.GOAL_SET:
      return { primary: `${agentPrefix} set goal: ${d.goal as string ?? ""}` };
    case BusEventType.GOAL_COMPLETED:
      return { primary: `${agentPrefix} completed goal: ${d.goal as string ?? ""}` };
    case BusEventType.PLAN_UPDATED:
      return { primary: `${agentPrefix} updated plan` };
    case BusEventType.AGENT_NAMED:
      return { primary: `${agentPrefix} gave itself the name ${d.name as string ?? ""}` };
    case BusEventType.ACTION_TAKEN:
      return {
        // The action as the engine names it, with its words parted: "read marker", not "read_marker"
        primary: `${agentPrefix}: ${String((d.action as string) ?? (d.action_type as string) ?? "acted").replace(/_/g, " ")}`,
        secondary: d.reasoning as string | undefined,
      };
    case BusEventType.OBSERVATION:
      return { primary: `${agentPrefix} observed: ${(d.observation as string) ?? (d.summary as string) ?? ""}` };

    case BusEventType.MESSAGE_SENT: {
      const receiver = d.receiver_id != null ? `Agent ${d.receiver_id}` : "all";
      const content = (d.content as string) ?? (d.message as string) ?? "";
      const cut = content.length > MESSAGE_CHARS;
      const shown = cut && !whole ? content.slice(0, MESSAGE_CHARS - 3) + "..." : content;
      return { primary: `${agentPrefix} \u2192 ${receiver}: ${shown}`, cut };
    }
    case BusEventType.MESSAGE_RECEIVED:
      return { primary: `${agentPrefix} received message` };

    case BusEventType.STRUCTURE_BUILT: {
      const stype = (d.structure_type as string) ?? "structure";
      const cname = d.custom_name as string | undefined;
      return {
        primary: `${agentPrefix} built ${cname ?? stype}`,
        secondary: d.custom_description as string | undefined,
      };
    }
    case BusEventType.COMPOSITION_DISCOVERED:
      return {
        primary: `${agentPrefix} discovered composition: ${(d.output_name as string) ?? "new recipe"}`,
      };
    case BusEventType.INNOVATION_SUCCEEDED:
      return {
        primary: `${agentPrefix} innovated: ${(d.name as string) ?? (d.custom_name as string) ?? "something new"}`,
        secondary: d.description as string | undefined,
      };
    case BusEventType.INNOVATION_FAILED:
      return { primary: `${agentPrefix} innovation attempt failed` };
    case BusEventType.SPECIALISATION_GAINED:
      return {
        primary: `${agentPrefix} specialised in ${(d.activity as string) ?? "an activity"}`,
      };

    case BusEventType.WELLBEING_CHANGED: {
      // As the engine records it, to the decimal it records: the wellbeing before and after,
      // and what moved it. A figure rounded here would read "fell from 0.5 to 0.5" four hundred
      // times in a run, a decay of 0.005 a tick
      const moved =
        typeof d.old === "number" && typeof d.new === "number"
          ? `${agentPrefix}'s wellbeing ${d.new > d.old ? "rose" : d.new < d.old ? "fell" : "held"} from ${d.old} to ${d.new}`
          : `${agentPrefix}'s wellbeing changed`;
      // The compact line has one line only: the cause goes into it
      return { primary: typeof d.cause === "string" ? `${moved} (${d.cause})` : moved };
    }
    case BusEventType.WATCHER_NARRATIVE:
      return { primary: (d.text as string) ?? (d.narrative as string) ?? "" };
    case BusEventType.WATCHER_MILESTONE:
      return {
        primary: `Milestone: ${(d.name as string) ?? ""}`,
        secondary: d.commentary as string | undefined,
      };
    case BusEventType.WATCHER_TICK_REPORT:
      // The watcher's figures for the tick, as it recorded them, in a line
      return { primary: tickReportLine(d) };

    // --- The rest of what a run records, each said with what it holds: never its type's name ---
    case BusEventType.RESOURCE_STORED:
      return { primary: `${agentPrefix} stored ${resourceOf(d.resource_type)}${atPosition(d.position)}` };
    case BusEventType.RESOURCE_CONSUMED:
      return { primary: `${agentPrefix} consumed ${resourceOf(d.resource_type)}` };
    case BusEventType.RESOURCE_GIVEN:
      return {
        primary: `${agentPrefix} gave ${resourceOf(d.resource_type)} to ${
          typeof d.target_agent_id === "number" ? `Agent ${d.target_agent_id}` : "another agent"
        }`,
      };
    case BusEventType.MARKER_READ:
      return { primary: `${agentPrefix} read a marker${atPosition(d.position)}` };
    case BusEventType.STRUCTURE_REPAIRED:
      return {
        primary: `${agentPrefix} repaired ${structureOf(d.structure_type, d.custom_name)}${atPosition(d.position)}${
          typeof d.health === "number" ? `, health ${d.health}` : ""
        }`,
      };
    case BusEventType.STRUCTURE_DECAYED:
      // The engine's event is for a structure that decay was the end of
      return {
        primary: `A ${structureOf(d.structure_type, d.custom_name)}${atPosition(d.position)}${
          typeof d.builder_id === "number" ? ` built by Agent ${d.builder_id}` : ""
        } was lost to decay`,
      };
    case BusEventType.STRUCTURE_DISCOVERED:
      return { primary: `A ${structureOf(d.structure_type, d.custom_name)} was discovered${atPosition(d.position)}` };
    case BusEventType.COMPOSITION_FAILED:
      return {
        primary: `${agentPrefix}: a composition${
          Array.isArray(d.inputs) && d.inputs.length > 0 ? ` from ${d.inputs.filter((x) => typeof x === "string").join(" and ")}` : ""
        } failed`,
      };
    case BusEventType.RULE_PROPOSED:
    case BusEventType.RULE_ESTABLISHED: {
      const text = wholeText(String(d.text ?? ""), whole);
      const head =
        ev.type === BusEventType.RULE_ESTABLISHED ? `Rule ${d.rule_id} established` : `${agentPrefix} proposed rule ${d.rule_id}`;
      return {
        primary: `${head}${typeof d.adoption_rate === "number" ? ` (adoption rate ${d.adoption_rate})` : ""}: ${text.shown}`,
        cut: text.cut,
      };
    }
    case BusEventType.RULE_ACCEPTED:
      return {
        primary: `${agentPrefix} accepted rule ${d.rule_id}${typeof d.adoption_rate === "number" ? ` (adoption rate ${d.adoption_rate})` : ""}`,
      };
    case BusEventType.ENVIRONMENTAL_SHIFT:
      return { primary: `An environmental shift${typeof d.severity === "string" ? ` (${d.severity})` : ""}` };
    case BusEventType.NEEDS_CRITICAL:
      return {
        primary: `${agentPrefix}'s ${typeof d.need === "string" ? d.need : "need"} is critical${
          typeof d.level === "number" ? ` (${d.level})` : ""
        }`,
      };
    case BusEventType.AGENT_ARRIVED:
      return { primary: `${agentPrefix} arrived${atPosition(d.position)}` };
    case BusEventType.AGENT_GATHERED:
      return { primary: `${agentPrefix} gathered ${resourceOf(d.resource_type)}${typeof d.amount === "number" ? ` ${d.amount}` : ""}` };
    case BusEventType.AGENT_MOVED: {
      const to = d.to as { x?: unknown; y?: unknown } | undefined;
      return { primary: `${agentPrefix} moved${to && typeof to.x === "number" && typeof to.y === "number" ? ` to (${to.x}, ${to.y})` : ""}` };
    }
    case BusEventType.CROWDING_EFFECT:
      return { primary: `Crowding${atPosition(d.tile ?? d.position)}${typeof d.factor === "number" ? ` (×${d.factor})` : ""}` };
    case BusEventType.DEGRADATION_CHANGED:
      return {
        primary:
          typeof d.old === "number" && typeof d.new === "number"
            ? `${agentPrefix}'s degradation changed from ${d.old} to ${d.new}`
            : `${agentPrefix}'s degradation changed`,
      };
    case BusEventType.DETERMINISTIC_ACTION:
      return { primary: `${agentPrefix}: ${String(d.action ?? "acted")}, by the engine` };

    default:
      return { primary: `${agentPrefix}: ${ev.type}` };
  }
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

type Filters = Record<EventCategory, boolean>;

/** The four filters as a page's address says them: all, or one of the four. */
function filtersOf(filter: FeedFilter): Filters {
  return {
    reasoning: filter === "all" || filter === "reasoning",
    conversation: filter === "all" || filter === "conversation",
    building: filter === "all" || filter === "building",
    watcher: filter === "all" || filter === "watcher",
  };
}

/** What a page's address can say of the four filters: all, one, or null for a mix. */
export function filterOf(filters: Filters): FeedFilter | null {
  const on = (Object.keys(filters) as EventCategory[]).filter((cat) => filters[cat]);
  if (on.length === 4) return "all";
  return on.length === 1 ? on[0] : null;
}

/** A tick's upkeep, counted: what structures took, in one line where the events would be hundreds. */
function UpkeepLine({ upkeep }: { upkeep: Upkeep }) {
  // By their names, as the replay counts them, so that a line reads the same from either provider
  const parts = Object.entries(upkeep.byResource)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([resource, count]) => `${resource} ×${count}`);
  return (
    <div
      className="mb-1.5 flex items-start gap-1.5 rounded-lg px-2.5 py-1.5 text-xs leading-relaxed"
      style={{ background: CATEGORY_STYLES.building.bg }}
      data-testid="upkeep-line"
    >
      <span className="mt-0.5 shrink-0 text-[10px]" style={{ color: CATEGORY_STYLES.building.accent }} aria-hidden="true">
        {CATEGORY_STYLES.building.icon}
      </span>
      {/* A figure the viewer counted, not an event: its tick is named, and so is how it was made */}
      <span className="min-w-0 flex-1" style={{ color: "#5C5648" }}>
        Upkeep taken by structures in tick {upkeep.tick}: {upkeep.takings}
        {parts.length > 0 && ` · ${parts.join(", ")}`} · {"counted from the tick's events"}
      </span>
      <span className="shrink-0 text-[10px]" style={{ color: "#BBA88D" }}>
        t{upkeep.tick}
      </span>
    </div>
  );
}

/** One line of the feed: an event as recorded, or a tick's upkeep as counted. */
type Line = { key: string; event: FeedEvent } | { key: string; upkeep: Upkeep };

export interface LiveFeedProps {
  initialFilter?: FeedFilter;
  onFilterChange?: (filter: FeedFilter | null) => void;
}

export default function LiveFeed({ initialFilter = "all", onFilterChange }: LiveFeedProps) {
  const { feedEvents, upkeep, selectAgent } = useSimulation();

  // The entries opened whole, by event; one gone from the feed is forgotten
  const [open, setOpen] = useState<Set<string>>(new Set());
  useEffect(() => {
    setOpen((prev) => {
      const kept = new Set(feedEvents.map((ev) => ev.feedId));
      const next = new Set([...prev].filter((id) => kept.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [feedEvents]);
  const wholeId = useId();
  const toggleOpen = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  // Filter state
  const [filters, setFilters] = useState<Filters>(filtersOf(initialFilter));

  // Auto-scroll
  const scrollRef = useRef<HTMLDivElement>(null);
  const [userScrolledUp, setUserScrolledUp] = useState(false);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const isAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
    setUserScrolledUp(!isAtBottom);
  }, []);

  // Auto-scroll to bottom when new events arrive (if not scrolled up)
  useEffect(() => {
    if (!userScrolledUp && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [feedEvents, userScrolledUp]);

  const scrollToLatest = useCallback(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      setUserScrolledUp(false);
    }
  }, []);

  const toggleFilter = (cat: EventCategory) => {
    const next: Filters = { ...filters, [cat]: !filters[cat] };
    setFilters(next);
    onFilterChange?.(filterOf(next));
  };

  // Filter events (hide tick_start/tick_end and an agent's turn bookends — infrastructure, not interesting)
  const filtered = feedEvents.filter((ev) => {
    if (ev.type === BusEventType.TICK_START || ev.type === BusEventType.TICK_END ||
        ev.type === "TICK_START" || ev.type === "TICK_END" ||
        ev.type === BusEventType.AGENTIC_TURN_START || ev.type === BusEventType.AGENTIC_TURN_END) return false;
    const cat = categorise(ev.type);
    return filters[cat];
  });

  // Structures' upkeep, counted per tick: one line after the last event shown of each tick that had any
  const lines: Line[] = filtered.flatMap((ev, i) => {
    const taken = filtered[i + 1]?.tick !== ev.tick && filters.building ? upkeep.find((line) => line.tick === ev.tick) : undefined;
    return taken ? [{ key: ev.feedId, event: ev }, { key: `upkeep-${ev.tick}`, upkeep: taken }] : [{ key: ev.feedId, event: ev }];
  });

  const handleAgentClick = (agentId: number) => {
    selectAgent(agentId);
  };

  return (
    <div className="flex h-full flex-col" style={{ background: "#FFFAF0" }}>
      {/* Header + Filter toggles: the chips wrap onto another line where the panel is too narrow for one */}
      <div className="flex flex-wrap items-center gap-1.5 border-b px-3 py-2" style={{ borderColor: "#E8E2D6" }}>
        <span
          className="mr-2 text-xs font-semibold"
          style={{ color: "#2D2A24", fontFamily: "Lora, Georgia, serif" }}
        >
          Event Feed
        </span>
        <span className="mr-1 text-[10px] font-medium" style={{ color: "#8C8578" }}>
          Filter:
        </span>
        {(
          [
            ["reasoning", "Reasoning"],
            ["conversation", "Conversations"],
            ["building", "Building"],
            ["watcher", "Chronicler"],
          ] as [EventCategory, string][]
        ).map(([cat, label]) => (
          <button
            key={cat}
            onClick={() => toggleFilter(cat)}
            className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium transition-all ${
              filters[cat]
                ? `${CATEGORY_STYLES[cat].bg} ${CATEGORY_STYLES[cat].accent} ring-1 ring-current/20`
                : "bg-transparent text-[#8C8578] opacity-50"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Event list */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto px-3 py-2"
        data-testid="feed"
      >
        {filtered.length === 0 && (
          <div className="py-8 text-center text-sm" style={{ color: "#8C8578" }}>
            Waiting for events...
          </div>
        )}
        {lines.map((line) => {
          if ("upkeep" in line) return <UpkeepLine key={line.key} upkeep={line.upkeep} />;
          const ev = line.event;
          const cat = categorise(ev.type);
          const style = CATEGORY_STYLES[cat];
          const isWhole = open.has(ev.feedId);
          const { primary, secondary, cut } = formatEvent(ev, isWhole);
          const openWhole = cut ? (
            <button
              onClick={() => toggleOpen(ev.feedId)}
              className="mt-0.5 min-h-6 py-1 text-xs font-medium underline-offset-2 hover:underline"
              style={{ color: "#5C5648" }}
              aria-expanded={isWhole}
              aria-controls={`${wholeId}-${ev.feedId}`}
              aria-label={isWhole ? "Show less" : "Show whole"}
            >
              {isWhole ? "Show less" : "Show whole"}
            </button>
          ) : null;
          const isMilestone = ev.type === BusEventType.WATCHER_MILESTONE;
          const isConversation = cat === "conversation";
          const isNotableBuilding =
            ev.type === BusEventType.STRUCTURE_BUILT ||
            ev.type === BusEventType.INNOVATION_SUCCEEDED ||
            ev.type === BusEventType.COMPOSITION_DISCOVERED;

          // --- Milestone: big prominent card ---
          if (isMilestone) {
            return (
              <div
                key={ev.feedId}
                className="mb-2 rounded-lg px-3 py-2.5 animate-[fadeIn_0.3s_ease]"
                style={{
                  background: "#FDF6E3",
                  borderLeft: "3px solid #C5962B",
                  boxShadow: "0 1px 3px rgba(197, 150, 43, 0.15)",
                }}
              >
                <div className="flex items-start gap-2">
                  <span className="mt-0.5 shrink-0 text-sm">{"\uD83C\uDFC6"}</span>
                  <div className="min-w-0 flex-1">
                    <span className="text-sm font-semibold" style={{ color: "#C5962B" }}>
                      <AgentIdLinks text={primary} onAgentClick={handleAgentClick} />
                    </span>
                    {secondary && (
                      <div className="mt-1 text-xs leading-relaxed" style={{ color: "#5C5648" }}>
                        {secondary}
                      </div>
                    )}
                  </div>
                  <span className="shrink-0 text-[10px] font-medium" style={{ color: "#C5962B" }}>
                    t{ev.tick}
                  </span>
                </div>
              </div>
            );
          }

          // --- Conversation: more prominent ---
          if (isConversation) {
            return (
              <div
                key={ev.feedId}
                className="mb-1.5 rounded-lg px-3 py-2 animate-[fadeIn_0.3s_ease]"
                style={{ background: "#E3F0FA" }}
              >
                <div className="flex items-start gap-1.5">
                  <span className="mt-0.5 shrink-0 text-xs">{"\uD83D\uDCAC"}</span>
                  <div className="min-w-0 flex-1" id={cut ? `${wholeId}-${ev.feedId}` : undefined}>
                    <span className="text-xs font-medium" style={{ color: "#5B9BD5" }}>
                      <AgentIdLinks text={primary} onAgentClick={handleAgentClick} />
                    </span>
                    {secondary && (
                      <div className="mt-0.5 text-[11px]" style={{ color: "#8C8578" }}>
                        {secondary}
                      </div>
                    )}
                    {openWhole}
                  </div>
                  <span className="shrink-0 text-[10px]" style={{ color: "#BBA88D" }}>
                    t{ev.tick}
                  </span>
                </div>
              </div>
            );
          }

          // --- Building / Innovation: medium prominence ---
          if (isNotableBuilding) {
            return (
              <div
                key={ev.feedId}
                className="mb-1.5 rounded-lg px-3 py-2 animate-[fadeIn_0.3s_ease]"
                style={{ background: "#FDF6E3", borderLeft: "2px solid #E8D59A" }}
              >
                <div className="flex items-start gap-1.5">
                  <span className="mt-0.5 shrink-0 text-xs">{style.icon}</span>
                  <div className="min-w-0 flex-1">
                    <span className="text-xs font-medium" style={{ color: "#C5962B" }}>
                      <AgentIdLinks text={primary} onAgentClick={handleAgentClick} />
                    </span>
                    {secondary && (
                      <div className="mt-0.5 text-[11px]" style={{ color: "#8C8578" }}>
                        {secondary}
                      </div>
                    )}
                  </div>
                  <span className="shrink-0 text-[10px]" style={{ color: "#BBA88D" }}>
                    t{ev.tick}
                  </span>
                </div>
              </div>
            );
          }

          // --- Default: reasoning / other (compact) ---
          return (
            <div
              key={ev.feedId}
              className={`mb-1 rounded-lg px-2.5 py-1 text-xs leading-relaxed animate-[fadeIn_0.3s_ease] ${style.bg}`}
            >
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5 shrink-0 text-[10px]">{style.icon}</span>
                <div className="min-w-0 flex-1" id={cut ? `${wholeId}-${ev.feedId}` : undefined}>
                  <span className="italic" style={{ color: "#8C8578" }}>
                    <AgentIdLinks text={primary} onAgentClick={handleAgentClick} />
                  </span>
                  {openWhole}
                </div>
                <span className="shrink-0 text-[10px]" style={{ color: "#BBA88D" }}>
                  t{ev.tick}
                </span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Scroll-to-latest button */}
      {userScrolledUp && (
        <button
          onClick={scrollToLatest}
          className="absolute bottom-2 left-1/2 -translate-x-1/2 rounded-full px-3 py-1 text-xs font-medium shadow-md transition-all hover:shadow-lg"
          style={{
            background: "#5B9BD5",
            color: "#fff",
          }}
        >
          Scroll to latest
        </button>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// AgentIdLinks: makes "Agent 5" clickable
// ---------------------------------------------------------------------------

function AgentIdLinks({
  text,
  onAgentClick,
}: {
  text: string;
  onAgentClick: (id: number) => void;
}) {
  // Match "Agent N" patterns
  const parts = text.split(/(Agent \d+)/g);
  return (
    <>
      {parts.map((part, i) => {
        const match = part.match(/^Agent (\d+)$/);
        if (match) {
          const id = parseInt(match[1], 10);
          return (
            <button
              key={i}
              onClick={(e) => {
                e.stopPropagation();
                onAgentClick(id);
              }}
              className="font-semibold underline decoration-dotted underline-offset-2 hover:decoration-solid"
              style={{ color: "#5B9BD5" }}
            >
              Agent {id}
            </button>
          );
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}
