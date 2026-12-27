"""Maslow hierarchy of intrinsic drives for Agent Civilisation.

Agents have 8 levels of drives that unlock progressively as lower
needs are met. Higher drives are presented as FELT STATES — descriptive
text in the agent prompt, not numbers. The agent decides what to do
about each feeling. This is how civilisation emerges without prescription.

Levels:
  1. Survival          — water, food, material (always active)
  2. Safety/Planning   — future anxiety, reserves, stability
  3. Social Belonging  — group identity, loneliness, shared purpose
  4. Esteem            — achievement, recognition, status
  5. Cognitive         — curiosity, understanding, teaching
  6. Creative          — building, innovating, composing
  7. Self-Actualisation — purpose, meaning, legacy
  8. Transcendence     — collective purpose, mentoring, leaving something for others
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.agents.specialisation import actions_practised, attempts_of
from src.types import AgentState, Capabilities, WorldState
from src.config import SimulationConfig


# ---------------------------------------------------------------------------
# Maslow level computation
# ---------------------------------------------------------------------------

def compute_maslow_level(agent: AgentState, config: SimulationConfig) -> int:
    """Determine the highest active Maslow level (1-8).

    Each level requires the previous level to be met. The thresholds
    are deliberately lenient — the point is to make drives FELT, not
    to create a grind.
    """
    # Level 1: Always active
    level = 1

    # Level 2: Safety — survival stable for 2+ ticks
    if agent.ticks_survival_stable < 2:
        return level
    level = 2

    # Level 3: Social — wellbeing above 0.3 (some social contact)
    if agent.wellbeing < 0.3:
        return level
    level = 3

    # Level 4: Esteem — at least 2 relationships formed
    if len(agent.relationships) < 2:
        return level
    level = 4

    # Level 5: Cognitive — curiosity above 0.2 (some exploration done)
    if agent.curiosity < 0.2:
        return level
    level = 5

    # Level 6: Creative — visited 8+ unique tiles (knows the world enough to shape it)
    if len(agent.visited_tiles) < 8:
        return level
    level = 6

    # Level 7: Self-actualisation — built at least 1 structure
    if agent.structures_built_count < 1:
        return level
    level = 7

    # Level 8: Transcendence — proposed an innovation or established a rule
    if not agent.innovations_proposed and agent.rules_established_count < 1:
        return level
    level = 8

    return level


# ---------------------------------------------------------------------------
# Wellbeing ceiling — agents can't reach max wellbeing without higher drives
# ---------------------------------------------------------------------------

# Maps maslow level to the maximum wellbeing achievable at that level.
# This is the mechanic that breaks the 0.93 plateau.
MASLOW_WELLBEING_CEILING = {
    1: 0.45,   # Survival only — you're alive but unfulfilled
    2: 0.55,   # Safety met — a bit more settled
    3: 0.65,   # Social belonging — connected but not accomplished
    4: 0.75,   # Esteem — recognised but haven't created
    5: 0.80,   # Cognitive — curious and exploring
    6: 0.88,   # Creative — actively building and shaping the world
    7: 0.95,   # Self-actualised — purposeful
    8: 1.00,   # Transcendence — full flourishing
}


def apply_wellbeing_ceiling(agent: AgentState) -> None:
    """Hard-cap wellbeing at the Maslow ceiling for the agent's current level.

    This is the core mechanic that prevents the contentment plateau.
    Without higher drives satisfied, wellbeing simply cannot exceed
    the ceiling — creating genuine restlessness and motivation.
    """
    ceiling = MASLOW_WELLBEING_CEILING.get(agent.maslow_level, 1.0)
    if agent.wellbeing > ceiling:
        agent.wellbeing = ceiling


# ---------------------------------------------------------------------------
# Survival stability tracking
# ---------------------------------------------------------------------------

def update_survival_stability(agent: AgentState) -> None:
    """Update consecutive ticks of survival stability.

    Called once per tick. Increments if all needs > 0.4, resets otherwise.
    """
    all_stable = all(v > 0.4 for v in agent.needs.levels.values())
    if all_stable:
        agent.ticks_survival_stable += 1
    else:
        agent.ticks_survival_stable = 0


# ---------------------------------------------------------------------------
# Drive tracking after actions
# ---------------------------------------------------------------------------

def update_drive_tracking(agent: AgentState, action_type: str) -> None:
    """Update drive-related tracking fields after an action.

    Called after each action execution. Maintains the recent_actions
    list (last 20 actions) for novelty computation.
    """
    agent.recent_actions.append(action_type)
    # Keep only last 20 actions
    if len(agent.recent_actions) > 20:
        agent.recent_actions = agent.recent_actions[-20:]


# ---------------------------------------------------------------------------
# Inner Life prompt generation — the core of the drive system
# ---------------------------------------------------------------------------

def is_agent_in_settlement(agent: AgentState, config: SimulationConfig, world_state: "WorldState | None" = None) -> bool:
    """Check if agent is in a settlement area (enough structures nearby)."""
    if world_state is None:
        return False
    from src.engine.structures import is_in_settlement
    return is_in_settlement(agent.position, world_state.tiles, config)


def _above_most(
    agent: AgentState, activity: str, count: int, world_state: WorldState | None
) -> bool:
    """Whether the agent's count of an activity is above more than half of the others'."""
    if world_state is None:
        return False
    others = [
        other.activity_counts.get(activity, 0)
        for other_id, other in world_state.agents.items()
        if other_id != agent.id
    ]
    return sum(1 for other_count in others if other_count < count) > len(others) / 2


# The inner life speaks of repetition from this Maslow level (the block below)
REPETITION_TOLD_AT_LEVEL = 6


def _attempted(agent: AgentState, world_state: WorldState | None) -> set[str]:
    """What the agent has certainly attempted, whatever came of it.

    Only a record can say it: the kinds of action attempted, the last twenty
    actions, an accepted innovation, a rule proposed. A count of activity
    cannot, being raised by a lesson as well as by an attempt.
    """
    attempted = set(agent.actions_tried) | set(agent.recent_actions)
    if agent.innovations_proposed:
        attempted.add("propose_innovation")
    if world_state is not None and any(
        rule.proposed_by == agent.id for rule in world_state.collective_rules
    ):
        attempted.add("propose_rule")
    return attempted


def _tried(agent: AgentState, world_state: WorldState | None) -> set[str]:
    """What the agent may have tried, whatever came of it.

    An attempt for certain, and anything counted: a count keeps an action
    off a list of what was never tried, and proves no more than that.
    """
    return _attempted(agent, world_state) | actions_practised(agent)


def _never_tried(
    agent: AgentState, config: SimulationConfig, world_state: WorldState | None
) -> list[str]:
    """The actions the agent has never attempted, as far as the engine can tell.

    Nothing where it cannot tell: an action whose attempts are not recorded
    on their own is left out rather than named as untried.
    """
    all_possible = {
        "gather",
        "move",
        "communicate",
        "build",
        "store",
        "compose",
        "propose_innovation",
        "propose_rule",
    }
    # Whether the agent ever proposed a rule is known from the world's
    # rules, or from its record of attempts, and otherwise not at all
    rule_attempts_known = (
        world_state is not None and config.enable_collective_rules
    ) or bool(agent.actions_tried)
    if not rule_attempts_known:
        all_possible.discard("propose_rule")
    never_tried = all_possible - _tried(agent, world_state)
    if never_tried and (agent.actions_tried or agent.activity_counts):
        return sorted(never_tried)
    return []


def repetition_seen(agent: AgentState) -> list[str] | None:
    """The kinds of action among the agent's last ten, when they are repetitive.

    Repetitive as it always was: at least one action, and at most three kinds.
    """
    if not agent.recent_actions:
        return None
    kinds = sorted(set(agent.recent_actions[-10:]))
    return kinds if len(kinds) <= 3 else None


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


@dataclass
class Telling:
    """What one turn has told the agent of its repetitive actions."""

    notice: str | None = None  # the notice of repetition, if one was given
    other: list[str] = field(default_factory=list)  # an acknowledgement, or an ending
    kinds: list[str] = field(default_factory=list)  # the kinds the notice named
    ended: bool = False  # whether the other line says a stretch has ended

    @property
    def lines(self) -> list[str]:
        return ([self.notice] if self.notice is not None else []) + list(self.other)

    def as_shown_at(self, agent: AgentState) -> list[str]:
        """The lines as they stand at a step of the turn.

        The notice is withheld at a step at which the agent's own action
        earlier in the turn has made it false: once its last ten actions no
        longer hold the kinds the notice named. That covers a list of actions
        never tried too, since an action so named was in none of the last ten,
        and taking it changes the kinds. An ending is withheld in the same
        case, since the actions are repetitive again; an acknowledgement is
        history and stays. What is withheld is said again at the next turn.
        """
        if self.kinds and repetition_seen(agent) != self.kinds:
            return [line for line in self.lines if line != self.notice]
        if self.ended and repetition_seen(agent) is not None:
            return []
        return self.lines


def tell_of_repetition(
    agent: AgentState,
    config: SimulationConfig,
    world_state: WorldState | None,
    remember: bool = True,
) -> Telling:
    """What the engine tells the agent of its repetitive actions, once a turn.

    This is the one place the inner life writes to the agent: what it has
    been told, so that nothing is said as new that it has heard before. After
    the call the agent holds the stretch as seen at this turn. With
    ``remember`` false nothing is written, and the lines are those it would
    be told now. Below the level at which the inner life speaks of repetition
    nothing is told and nothing remembered, since the agent would not see it.
    Nothing here calls repetition good or bad.
    """
    if agent.maslow_level < REPETITION_TOLD_AT_LEVEL:
        return Telling()
    tick = world_state.tick if world_state is not None else None
    if world_state is None:
        remember = False
    first = agent.repetition_first_tick
    first_kinds = agent.repetition_first_kinds
    told = agent.repetition_notices
    kinds_seen = agent.repetition_kinds
    untried_at_notice = agent.untried_at_notice
    notice: str | None = None
    other: list[str] = []
    ended = False

    def forget() -> None:
        nonlocal first, first_kinds, told, kinds_seen, untried_at_notice
        first, first_kinds, told, kinds_seen, untried_at_notice = None, [], 0, [], []

    # Something named as never tried has been tried since: said once, and it
    # ends the stretch, with no notice on the turn of the change
    newly = [action for action in untried_at_notice if action in _attempted(agent, world_state)]
    if newly:
        other.append(f"Since you were told, you have tried: {', '.join(newly)}.")
        forget()
    else:
        kinds = repetition_seen(agent)
        if kinds is not None:
            untried = _never_tried(agent, config, world_state)
            if first is None:
                notice = f"Your recent actions have been repetitive: {', '.join(kinds)}."
            else:
                notice = (
                    f"Your recent actions have been repetitive: {', '.join(kinds)}, "
                    f"since tick {first}. You have been told this {_times(told)} before."
                )
            if untried:
                notice += f" You have never tried: {', '.join(untried)}."
            if first is None:
                first, first_kinds = tick, kinds
            told += 1
            kinds_seen = kinds
            # What any notice of the stretch named stays named until it is
            # tried: a count may take it off a later list, and it is still
            # owed its acknowledgement
            untried_at_notice = sorted(set(untried_at_notice) | set(untried))
        elif first is not None:
            # The stretch has ended, and the agent had been told of it
            ended = True
            if kinds_seen == first_kinds:
                other.append(
                    "Your recent actions are no longer repetitive: "
                    f"{', '.join(kinds_seen)} had repeated since tick {first}."
                )
            else:
                other.append(
                    "Your recent actions are no longer repetitive: they had repeated "
                    f"since tick {first}, of late in {', '.join(kinds_seen)}."
                )
            forget()

    if remember:
        agent.repetition_first_tick = first
        agent.repetition_first_kinds = first_kinds
        agent.repetition_notices = told
        agent.repetition_kinds = kinds_seen
        agent.untried_at_notice = untried_at_notice
    return Telling(notice=notice, other=other, kinds=kinds_seen, ended=ended)


def format_inner_life(
    agent: AgentState,
    config: SimulationConfig,
    world_state: WorldState | None = None,
    told: Telling | None = None,
) -> str:
    """Format the 'Inner Life' section of the agent prompt.

    Returns descriptive felt-state text for all active drives. Higher
    drives only appear when the agent has unlocked that Maslow level.
    The text is evocative, not prescriptive — it describes what the
    agent FEELS, not what it should DO.
    """
    lines: list[str] = []
    level = agent.maslow_level

    # --- Level 2: Safety / Planning ---
    if level >= 2:
        has_reserves = len(agent.inventory) > 0
        has_shelter = False
        if world_state:
            tile = world_state.tiles[agent.position.x][agent.position.y]
            has_shelter = any(
                s.structure_type.value == "shelter" and s.health > 0
                for s in tile.structures
            )

        if not has_reserves and not has_shelter:
            lines.append(
                "You are fed and watered for now. But you have nothing saved — "
                "no reserves in your inventory, no shelter overhead. "
                "If the resources on this tile deplete or your needs spike, you have nothing to fall back on."
            )
        elif not has_shelter:
            lines.append(
                "You have some resources in reserve. But there is no shelter here — "
                "nothing to slow your degradation if times get hard."
            )

    # --- Level 3: Social Belonging ---
    if level >= 3:
        # Settlement awareness
        in_settlement = is_agent_in_settlement(agent, config, world_state)

        # Check for group vs solitude
        nearby_count = len(agent.agents_in_perception)
        if nearby_count == 0:
            lines.append(
                "You are alone. No other agent is within reach. "
                "No one can hear you, help you, or know if you are struggling."
            )
        elif in_settlement:
            lines.append(
                "You are in a settled area — structures cluster around you, "
                "built by the work of many hands. This place has become something more "
                "than raw wilderness. It feels like home."
            )
        elif nearby_count >= 2:
            # Check if they have shared creation
            if agent.structures_built_count == 0:
                familiar_ids = [
                    aid for aid in agent.agents_in_perception
                    if aid in agent.relationships
                    and agent.relationships[aid].interaction_count >= 3
                ]
                if familiar_ids:
                    agents_str = " and ".join(f"Agent {aid}" for aid in familiar_ids[:3])
                    lines.append(
                        f"You have been near {agents_str} for a while now. You talk, you share this space. "
                        f"But you have built nothing together — no shared home, no shared project. "
                        f"Is this a group, or just agents who happen to be nearby?"
                    )

    # --- Level 4: Esteem ---
    if level >= 4:
        if agent.structures_built_count == 0 and not agent.innovations_proposed:
            lines.append(
                "What have you accomplished beyond survival? You have gathered and eaten. "
                "Every agent does this. Nothing distinguishes what you have done from what anyone else has done."
            )
        # Recognition
        # Simple proxy: if agent has specialisations, they have some status
        if not agent.specialisations and agent.structures_built_count == 0:
            lines.append(
                "No other agent has ever referenced anything you have done. "
                "You are known to others only as someone who gathers and eats."
            )

    # --- Level 5: Cognitive ---
    if level >= 5:
        # Exploration coverage
        total_tiles = config.grid_width * config.grid_height
        explored_pct = len(agent.visited_tiles) / total_tiles * 100
        if explored_pct < 30:
            lines.append(
                f"You have explored {explored_pct:.0f}% of the world you could reach. "
                f"There are tiles you have never visited, resources you have never seen."
            )

        # Teaching drive
        if agent.specialisations and agent.activity_counts:
            top_activity = max(agent.activity_counts, key=agent.activity_counts.get)
            count = agent.activity_counts[top_activity]
            if count >= 10:
                # The count is a score of practice: the agent's own attempts
                # and three for each lesson it was given. "Done N times" is
                # said only from a count of its own attempts; better than most,
                # only where its count is above more than half of the others'
                if agent.actions_done is None:
                    done = f"Your practice at '{top_activity}' counts {count}"
                else:
                    own = attempts_of(agent, top_activity)
                    done = f"You have done '{top_activity}' {own} times"
                    taught = agent.lessons_received.get(top_activity, 0)
                    if taught:
                        done += f" and been taught it {taught} time{'s' if taught != 1 else ''}"
                if _above_most(agent, top_activity, count, world_state):
                    done += " — you understand it better than most"
                # What is said of sharing is what the engine knows for certain:
                # a lesson given, a message of the agent's that someone heard,
                # a recorded attempt to speak. Being spoken to is none of
                # these, and a count of communication may be a master's lesson
                # as much as the agent's own attempt, so where that is all
                # there is, nothing is said of speaking.
                attempted = set(agent.actions_tried) | set(agent.recent_actions)
                speech_unknown = bool(agent.activity_counts.get("communication"))
                if agent.lessons_taught.get(top_activity):
                    lines.append(f"{done}, and you have taught it to others.")
                elif agent.messages_heard:
                    lines.append(
                        f"{done}. You have spoken with others, "
                        "but you have not taught this to anyone."
                    )
                elif "communicate" in attempted:
                    lines.append(
                        f"{done}. You have tried to speak with others, "
                        "but you have not taught this to anyone."
                    )
                elif speech_unknown:
                    lines.append(f"{done}, and you have not taught this to anyone.")
                else:
                    lines.append(f"{done}. But you have never shared this knowledge with anyone.")

    # --- Level 6: Creative ---
    if level >= 6:
        if agent.structures_built_count == 0:
            lines.append(
                "You have seen enough of this world to know it could be shaped. "
                "The raw materials are there. Your hands itch to make something — "
                "something that didn't exist before, something that says you were here. "
                "You have never built anything."
            )
        elif agent.structures_built_count < 3:
            lines.append(
                f"You have built {agent.structures_built_count} structure{'s' if agent.structures_built_count > 1 else ''}. "
                f"The act of creation felt meaningful. There is more you could make."
            )

        # Novelty — action repetition: what this turn has told the agent, as
        # it stands at this step
        lines.extend(
            told.as_shown_at(agent)
            if told is not None
            else tell_of_repetition(agent, config, world_state, remember=False).lines
        )

    # --- Level 7: Self-Actualisation ---
    if level >= 7:
        if not agent.innovations_proposed:
            lines.append(
                "You have built with what exists. But you feel a pull toward creating "
                "something truly new — something that has never existed in this world before. "
                "What would you invent if you could invent anything?"
            )
        if not agent.goals:
            lines.append(
                "You have survived, you have built. But to what end? "
                "What is your purpose here? What are you working toward?"
            )

    # --- Level 8: Transcendence ---
    if level >= 8:
        lines.append(
            "You have created, innovated, and been recognised. "
            "But what about the others? What could all of you build together "
            "that none of you could build alone? What would you leave behind "
            "for agents who come after you?"
        )

    if not lines:
        # Survival mode — no higher drives active yet
        return "Your focus is on immediate survival. Higher concerns feel distant."

    return "\n\n".join(lines)
