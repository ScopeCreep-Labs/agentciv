/**
 * RulesPanel — the collective rules of the civilisation, and how each vote
 * stands.
 *
 * Sits in the bottom-right panel alongside the inspector, spotlight and
 * chronicle (tabbed). In live mode it reads /api/rules, and reads it again
 * whenever a rule is proposed or voted on. In replay mode the rules are those
 * of the snapshot of the tick on show.
 *
 * A rule is counted against every agent in the world, not only those who
 * have voted: it is established once enough of all agents have accepted it.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { fetchConfig, fetchRules } from "../../api/client";
import { useSimulation } from "../../hooks/useSimulation";
import type {
  AgentSummary,
  CollectiveRuleSchema,
  RuleListResponse,
} from "../../types";
import { BusEventType } from "../../types";

// ---------------------------------------------------------------------------
// Colours
// ---------------------------------------------------------------------------

const C = {
  ink: "#2D2A24",
  inkLight: "#5C5648",
  border: "#E8E2D6",
  warmWhite: "#FFFAF0",
  sky: "#5B9BD5",
  sage: "#6B9B7B",
  sagePale: "#E8F2EC",
  rose: "#C88B93",
  rosePale: "#F5E8EB",
  gold: "#C5962B",
  goldPale: "#FDF6E3",
  // Darker than the tints above, so that words in them can be read
  sageInk: "#3F6B50",
  roseInk: "#9A5560",
  goldInk: "#8A6516",
};

type Tone = "sage" | "gold" | "rose";

const TONE: Record<Tone, { bar: string; pale: string; text: string }> = {
  sage: { bar: C.sage, pale: C.sagePale, text: C.sageInk },
  gold: { bar: C.gold, pale: C.goldPale, text: C.goldInk },
  rose: { bar: C.rose, pale: C.rosePale, text: C.roseInk },
};

// ---------------------------------------------------------------------------
// How a rule stands
// ---------------------------------------------------------------------------

type Vote = "accepted" | "ignored" | "undecided";

interface Standing {
  /** Agents that accepted the rule. */
  accepted: number[];
  /** Agents that ignored it. An agent that has ignored cannot accept later. */
  ignored: number[];
  /** Agents that have not voted either way. */
  undecided: number[];
  /** Acceptances that establish a rule in this world; null when the share needed is unknown. */
  target: number | null;
  /** Further acceptances that would establish the rule. */
  more: number | null;
  /** False once too few agents are left to vote for the rule ever to be established. */
  canPass: boolean | null;
}

/** Acceptances that establish a rule when a share of every agent must accept it. */
function votesToEstablish(population: number, threshold: number): number {
  return Math.ceil(threshold * population - 1e-9);
}

function standingOf(
  rule: CollectiveRuleSchema,
  agents: AgentSummary[],
  threshold: number | null,
): Standing {
  const accepted = new Set(rule.accepted_by);
  const ignored = new Set(rule.ignored_by);
  const undecided = agents
    .map((a) => a.id)
    .filter((id) => !accepted.has(id) && !ignored.has(id));
  const target = threshold == null ? null : votesToEstablish(agents.length, threshold);
  const more = target == null ? null : Math.max(0, target - accepted.size);
  return {
    accepted: [...rule.accepted_by],
    ignored: [...rule.ignored_by],
    undecided,
    target,
    more,
    canPass: more == null ? null : more <= undecided.length,
  };
}

function statusOf(
  rule: CollectiveRuleSchema,
  standing: Standing,
): { label: string; tone: Tone } {
  if (rule.established) return { label: "Established", tone: "sage" };
  if (standing.canPass === false) return { label: "Cannot pass", tone: "rose" };
  return { label: "Voting", tone: "gold" };
}

function agents(n: number): string {
  return `${n} ${n === 1 ? "agent" : "agents"}`;
}

/** The vote in words, counted against every agent in the world. */
function tallyOf(rule: CollectiveRuleSchema, standing: Standing): string {
  const everyone =
    standing.accepted.length + standing.ignored.length + standing.undecided.length;
  const have = (n: number) => (n === 1 ? "has" : "have");
  const parts = [
    `${standing.accepted.length} of ${everyone} agents ${have(standing.accepted.length)} accepted it`,
  ];
  if (standing.ignored.length > 0) {
    parts.push(`${agents(standing.ignored.length)} ${have(standing.ignored.length)} ignored it`);
  }
  if (standing.undecided.length > 0) {
    parts.push(`${agents(standing.undecided.length)} ${have(standing.undecided.length)} not voted`);
  }
  const votes = parts.join(", ");
  if (rule.established || standing.more == null) return `${votes}.`;
  if (standing.canPass === false) {
    const left = `${agents(standing.undecided.length)} ${standing.undecided.length === 1 ? "is" : "are"} left to vote`;
    return `${votes}. It needs ${standing.more} more, and only ${left}.`;
  }
  const further =
    standing.more === 1 ? "One more acceptance" : `${standing.more} more acceptances`;
  return `${votes}. ${further} will establish it.`;
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const VOTE_STYLE: Record<Vote, { label: string; mark: string; text: string; chip: string; said: string }> =
  {
    accepted: { label: "Accepted", mark: "\u2713", text: C.sageInk, chip: C.sagePale, said: "accepted it" },
    ignored: { label: "Ignored", mark: "\u2715", text: C.roseInk, chip: C.rosePale, said: "ignored it" },
    undecided: { label: "Not voted", mark: "\u2013", text: C.inkLight, chip: "transparent", said: "has not voted" },
  };

/** One row of a vote: who accepted, ignored or has not voted. */
function VoteRow({
  vote,
  ids,
  onSelectAgent,
}: {
  vote: Vote;
  ids: number[];
  onSelectAgent: (id: number) => void;
}) {
  const style = VOTE_STYLE[vote];
  return (
    <div className="mt-1 flex items-start gap-1.5 text-[11px]">
      <span className="w-[4.5rem] shrink-0 font-medium" style={{ color: style.text }}>
        {style.mark} {style.label}
      </span>
      {ids.length === 0 ? (
        <span style={{ color: C.inkLight }}>none</span>
      ) : (
        <span className="flex min-w-0 flex-wrap gap-1">
          {ids.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => onSelectAgent(id)}
              aria-label={`Agent ${id} ${style.said}. Show this agent`}
              title={`Agent ${id} ${style.said}`}
              className="rounded px-1.5 font-semibold focus-visible:outline-2 focus-visible:outline-offset-1"
              style={{
                minHeight: 24,
                minWidth: 24,
                color: C.ink,
                background: style.chip,
                outlineColor: C.sky,
              }}
            >
              {id}
            </button>
          ))}
        </span>
      )}
    </div>
  );
}

function RuleCard({
  rule,
  agents,
  standing,
  expanded,
  onToggleExpanded,
  onSelectAgent,
}: {
  rule: CollectiveRuleSchema;
  agents: AgentSummary[];
  standing: Standing;
  expanded: boolean;
  onToggleExpanded: () => void;
  onSelectAgent: (id: number) => void;
}) {
  const status = statusOf(rule, standing);
  const tone = TONE[status.tone];
  const textId = `rule-text-${rule.rule_id}`;

  // The rule is shown in three lines until opened. Whether it overflows
  // depends on the width of the panel, so it is measured rather than guessed
  // from the length of the text.
  const textRef = useRef<HTMLParagraphElement>(null);
  const [isClipped, setIsClipped] = useState(false);
  useLayoutEffect(() => {
    const el = textRef.current;
    if (!el || expanded) return;
    const check = () => setIsClipped(el.scrollHeight > el.clientHeight + 1);
    check();
    const observer = new ResizeObserver(check);
    observer.observe(el);
    return () => observer.disconnect();
  }, [rule.text, expanded]);

  const population = agents.length;
  const share = (n: number) => `${(100 * n) / Math.max(1, population)}%`;

  return (
    <div
      className="rounded-lg px-3 py-2"
      style={{
        border: `1px solid ${C.border}`,
        borderLeft: `3px solid ${tone.bar}`,
        background: C.warmWhite,
      }}
    >
      <div className="flex items-center gap-2">
        <span
          className="shrink-0 text-[10px] font-medium uppercase tracking-wider"
          style={{ color: C.inkLight }}
        >
          Rule #{rule.rule_id}
        </span>
        <span className="min-w-0 truncate text-[11px]" style={{ color: C.inkLight }}>
          proposed by Agent {rule.proposed_by} in tick {rule.proposed_tick}
        </span>
        <span
          className="ml-auto shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold"
          style={{ background: tone.pale, color: tone.text }}
        >
          {status.label}
        </span>
      </div>

      <p
        ref={textRef}
        id={textId}
        className={`mt-1.5 text-xs leading-relaxed ${expanded ? "" : "line-clamp-3"}`}
        style={{ color: C.ink, fontFamily: "Lora, Georgia, serif" }}
      >
        &ldquo;{rule.text}&rdquo;
      </p>
      {(expanded || isClipped) && (
        <button
          type="button"
          onClick={onToggleExpanded}
          aria-expanded={expanded}
          aria-controls={textId}
          className="mt-0.5 text-[11px] font-medium underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-1"
          style={{ color: C.inkLight, outlineColor: C.sky }}
        >
          {expanded ? "Show less" : "Read the whole rule"}
        </button>
      )}

      {/* The vote against every agent: accepted, ignored, not voted */}
      <div
        className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full"
        style={{ background: C.border }}
        aria-hidden="true"
      >
        <div className="flex h-full">
          <div style={{ width: share(standing.accepted.length), background: C.sage }} />
          <div style={{ width: share(standing.ignored.length), background: C.rose }} />
        </div>
      </div>
      <p className="mt-1.5 text-xs leading-relaxed" style={{ color: C.inkLight }}>
        {tallyOf(rule, standing)}
      </p>
      {/* Established on fewer votes than the count in use asks for: say so */}
      {rule.established &&
        standing.target != null &&
        standing.accepted.length < standing.target && (
          <p className="mt-1 text-xs leading-relaxed" style={{ color: C.goldInk }}>
            Only {standing.accepted.length} of {population} agents have accepted it, where a rule
            now needs {standing.target}. The simulation still counts it as established.
          </p>
        )}

      <div className="mt-1.5">
        <VoteRow vote="accepted" ids={standing.accepted} onSelectAgent={onSelectAgent} />
        <VoteRow vote="ignored" ids={standing.ignored} onSelectAgent={onSelectAgent} />
        <VoteRow vote="undecided" ids={standing.undecided} onSelectAgent={onSelectAgent} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function RulesPanel() {
  const {
    worldState,
    currentTick,
    isLive,
    feedEvents,
    rulesProvider,
    ruleThreshold,
    selectAgent,
  } = useSimulation();
  const [rules, setRules] = useState<RuleListResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [configThreshold, setConfigThreshold] = useState<number | null>(null);
  const [rulesEnabled, setRulesEnabled] = useState<boolean | null>(null);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const agents = worldState?.agents ?? [];
  const population = agents.length;
  const threshold = rulesProvider ? (ruleThreshold ?? null) : configThreshold;

  // A vote changes the standing of a rule. Ignoring one emits no event of its
  // own, only the action, so that is watched for too.
  const lastVoteEventId = useMemo(() => {
    for (let i = feedEvents.length - 1; i >= 0; i--) {
      const ev = feedEvents[i];
      if (
        ev.type === BusEventType.RULE_PROPOSED ||
        ev.type === BusEventType.RULE_ACCEPTED ||
        ev.type === BusEventType.RULE_ESTABLISHED ||
        (ev.type === BusEventType.ACTION_TAKEN &&
          (ev.data.action === "accept_rule" || ev.data.action === "ignore_rule"))
      ) {
        return ev.feedId;
      }
    }
    return null;
  }, [feedEvents]);

  useEffect(() => {
    if (rulesProvider) {
      setRules(rulesProvider(currentTick));
      return;
    }
    let stale = false;
    fetchRules()
      .then((res) => {
        if (stale) return;
        setRules(res);
        setFailed(false);
      })
      .catch(() => {
        if (!stale) setFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [rulesProvider, currentTick, lastVoteEventId]);

  // The share of all agents that establishes a rule, and whether rules are
  // part of this world at all, come from the configuration
  useEffect(() => {
    if (rulesProvider) return;
    let stale = false;
    fetchConfig()
      .then((config) => {
        if (stale) return;
        setConfigThreshold(config.rule_establishment_threshold);
        setRulesEnabled(config.enable_collective_rules);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [rulesProvider]);

  const toggleExpanded = useCallback(
    (ruleId: number) => setExpandedId((open) => (open === ruleId ? null : ruleId)),
    [],
  );

  // Newest first: the rule being voted on now is at the top
  const ordered = useMemo(
    () => (rules ? [...rules.rules].sort((a, b) => b.rule_id - a.rule_id) : []),
    [rules],
  );
  const established = ordered.filter((r) => r.established).length;

  let howEstablished: ReactNode = null;
  if (threshold != null && population > 0) {
    const target = votesToEstablish(population, threshold);
    howEstablished =
      threshold >= 1
        ? "A rule is established once every agent has accepted it."
        : `A rule is established once ${Math.round(threshold * 100)}% of all ${population} agents have accepted it: ${target} of ${population} here.`;
  }

  let body: ReactNode;
  if (!rules) {
    body = (
      <p className="text-xs leading-relaxed" style={{ color: C.inkLight }}>
        {failed
          ? "The rules could not be read. They are read again when something happens."
          : "Reading the rules\u2026"}
      </p>
    );
  } else if (rulesEnabled === false) {
    body = (
      <p className="text-xs leading-relaxed" style={{ color: C.inkLight }}>
        Collective rules are not part of this world.
      </p>
    );
  } else if (ordered.length === 0) {
    body = (
      <p className="text-xs leading-relaxed" style={{ color: C.inkLight }}>
        No rule has been proposed yet. An agent proposes one with PROPOSE_RULE, and the others
        vote with ACCEPT_RULE or IGNORE_RULE.
      </p>
    );
  } else {
    body = ordered.map((rule) => (
      <RuleCard
        key={rule.rule_id}
        rule={rule}
        agents={agents}
        standing={standingOf(rule, agents, threshold)}
        expanded={expandedId === rule.rule_id}
        onToggleExpanded={() => toggleExpanded(rule.rule_id)}
        onSelectAgent={selectAgent}
      />
    ));
  }

  return (
    <div className="flex h-full flex-col" style={{ background: C.warmWhite }}>
      <div className="shrink-0 border-b px-3 py-2" style={{ borderColor: C.border }}>
        <div className="flex items-baseline justify-between gap-2">
          <h3
            className="text-sm font-semibold"
            style={{ color: C.ink, fontFamily: "Lora, Georgia, serif" }}
          >
            Rules
          </h3>
          {ordered.length > 0 && (
            <span className="text-xs" style={{ color: C.inkLight }}>
              {ordered.length} proposed {"\u00B7"} {established} established
            </span>
          )}
        </div>
        {howEstablished && (
          <p className="mt-0.5 text-xs leading-relaxed" style={{ color: C.inkLight }}>
            {howEstablished}
          </p>
        )}
        {!isLive && !rulesProvider && (
          <p className="mt-0.5 text-xs leading-relaxed" style={{ color: C.inkLight }}>
            Votes as they stand now, not as they stood in tick {currentTick}.
          </p>
        )}
      </div>
      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 py-2">
        {body}
      </div>
    </div>
  );
}
