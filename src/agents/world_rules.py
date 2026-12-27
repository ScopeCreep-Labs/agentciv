"""What the prompt says of the world's rules, with the world's own numbers in it.

Two blocks of fixed text, the same for every agent at every tick: how to
act, and how the world responds. Each sentence was checked against the code
that implements its mechanic, and what it says is read from the
configuration or computed with the engine's own functions, so that it is
true of the world the agent is in: a sentence whose mechanic is switched
off, or whose number the configuration does not hold, is left out rather
than said, and a sentence whose shape changes with the configuration is
built from that shape. The agent is also told where what it knows comes
from, since these rules are given and the rest is seen, heard or said.
"""

from __future__ import annotations

from src.agents.specialisation import _get_tier
from src.config import SimulationConfig
from src.engine.structures import get_path_cost_multiplier, get_shelter_degradation_multiplier
from src.types import Capabilities, Position, Structure, StructureType, TerrainType, Tile

ACTIONS_TITLE = "HOW THE WORLD WORKS (given to every agent alike):"
RESPONSE_TITLE = "MORE OF HOW THE WORLD WORKS — given to every agent alike, like the rules above:"
MEMORY_TITLE = (
    "YOUR MEMORY — records of what happened to you and of what others said to you "
    "(another agent's words are what they said, not what is true):"
)
SOURCES = (
    "WHERE WHAT YOU KNOW COMES FROM: the rules above are given, and are true however things "
    "seem. The descriptions of structures agents invented are what was said of them, and may be "
    "wrong. What you perceive, and the records in your memory of what happened to you, are what "
    "you saw and did. What another agent says is what they said: it may be wrong. What you make "
    "of any of it is yours."
)


def _and(names: list[str]) -> str:
    """A short list as words: "water", "water and food", "water, food and material"."""
    if len(names) < 2:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _percent(share: float) -> str:
    """A share as a percentage in words: 2%, 0.5%, 60%."""
    return f"{share * 100:g}%"


def _cost(config: SimulationConfig, kind: str) -> str:
    """What a structure takes to build, as the configuration has it."""
    return " + ".join(config.structures.get(kind, {}).get("requires", []))


def _strength(config: SimulationConfig, kind: str) -> float:
    return config.structures.get(kind, {}).get("effect_strength", 0.5)


def _tile_of(kind: str, count: int) -> Tile:
    """A plain tile holding ``count`` healthy structures of a kind."""
    tile = Tile(position=Position(0, 0), terrain=TerrainType.PLAIN)
    tile.structures = [
        Structure(structure_type=StructureType(kind), builder_id=0, built_tick=0, health=1.0)
        for _ in range(count)
    ]
    return tile


def _multiplier(config: SimulationConfig, kind: str, count: int) -> float:
    """The engine's own multiplier for ``count`` structures of a kind on a tile."""
    tile = _tile_of(kind, count)
    if kind == "shelter":
        return get_shelter_degradation_multiplier(tile, config)
    return get_path_cost_multiplier(tile, config)


def _halves_or_cuts(config: SimulationConfig, kind: str, what: str) -> str:
    """What one structure does to what it multiplies, in the engine's own terms.

    The engine's multiplier for one structure, floor included, read rather
    than assumed: at the default strength it halves; at another it cuts by
    the share the engine takes.
    """
    one = _multiplier(config, kind, 1)
    if one == 0.5:
        return f"halves {what}"
    return f"cuts {what} by {_percent(1 - one)}"


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _stacking(config: SimulationConfig, kind: str) -> str:
    """What further structures of a kind on one tile add, from the engine's own multipliers.

    "A second shelter on the tile helps less than the first, a third less
    still, a fourth less still; from the fifth on, none" at the default
    strength. At another strength the curve is another, and only what holds
    of it is said.
    """
    curve = [_multiplier(config, kind, count) for count in range(25)]
    # What the second, the third and each further structure adds
    adds = [round(curve[i - 1] - curve[i], 9) for i in range(1, len(curve))]
    if adds[1] <= 0:
        return f"A second {kind} on the tile helps not at all"
    head = "A second {} on the tile helps {} the first".format(
        kind, "less than" if adds[1] < adds[0] else "as much as"
    )
    if adds[2] <= 0:
        return f"{head}, and a third not at all"
    parts = [head, "a third less still" if adds[2] < adds[1] else "a third as much"]
    if adds[3] <= 0:
        return ", ".join(parts) + ", and a fourth not at all"
    parts.append("a fourth less still" if adds[3] < adds[2] else "a fourth as much")
    first_none = next((n for n in range(4, len(adds)) if adds[n] <= 0), None)
    if first_none is None:
        tail = "each one after that less still"
    elif first_none == 4:
        tail = "from the fifth on, none"
    else:
        tail = f"from the {_ordinal(first_none + 1)} on, none"
    return ", ".join(parts) + "; " + tail


def _repair(config: SimulationConfig) -> str:
    """What one repair does."""
    if config.repair_health_restore >= 1.0:
        return "restore the most damaged structure on your tile to full health"
    return f"restore {config.repair_health_restore:g} health to the most damaged structure on your tile"


def _marker_decay(config: SimulationConfig) -> str:
    """How a marker's decay compares with the other kinds', from the configuration."""
    marker = config.structures.get("marker", {}).get("decay_rate", 0.0)
    others = [
        config.structures.get(kind, {}).get("decay_rate", 0.0)
        for kind in ("shelter", "storage", "path")
    ]
    sooner = sum(1 for rate in others if marker > rate)
    if sooner == len(others):
        return ", sooner than the others"
    if sooner == 2:
        return ", sooner than most"
    if sooner == 1:
        return ", sooner than one of them"
    return ""


def _wait(config: SimulationConfig, tools: bool) -> str:
    if tools:
        return (
            "- WAIT if you want to stay put. A turn runs up to "
            f"{config.max_steps_per_agentic_turn} steps and ends by itself."
        )
    return "- WAIT if you want to stay put, DONE to end your turn."


def action_rules(
    config: SimulationConfig,
    tools: bool,
    recipe_lines: list[str] | None = None,
    named: bool = False,
) -> list[str]:
    """The lines of the block on actions, the known recipes' lines under BUILD.

    Each line whose action a configuration can switch off is said only where
    it is on. The command by which an agent gives itself a name is listed
    only while it is nameless: once named, it can do nothing more.
    """
    lines = [
        (
            "- GATHER adds one unit of a resource to your inventory (you can carry "
            f"{config.agent_carry_capacity}), and only from the tile you're standing on: if the "
            'resource is nearby, MOVE there first (e.g. "gather water"). If that tile\'s own '
            "resource is gone, a storage on this tile holding some gives it instead."
        ),
        '- CONSUME resources from inventory to restore needs (e.g. "consume food").',
        "- BUILD structures if you have the required resources in your inventory:",
        (
            f"  * Shelter ({_cost(config, 'shelter')}) — while any of your needs is below "
            f"{Capabilities.DEGRADATION_THRESHOLD:g}, "
            + _halves_or_cuts(
                config,
                "shelter",
                "how fast your capabilities degrade when you stand on its tile",
            )
            + f". {_stacking(config, 'shelter')}."
        ),
        (
            f"  * Storage ({_cost(config, 'storage')}) — stores resources on this tile for anyone "
            "to access later."
        ),
        (
            f"  * Marker ({_cost(config, 'marker')}) — holds a short message, given when it is "
            "built; others see it when they can see the tile. It decays like any structure"
            f"{_marker_decay(config)}."
        ),
        (
            f"  * Path ({_cost(config, 'path')}) — "
            + _halves_or_cuts(config, "path", "the cost of entering this tile")
            + ", so rough ground is entered more surely."
        ),
        (
            f"- REPAIR — spend 1 material from your inventory to {_repair(config)}. Keeps "
            "infrastructure alive."
        ),
        (
            "- GIVE resource to Agent N — transfer a resource from your inventory to a nearby "
            'agent (e.g. "give water to Agent 5"). You must be within communication range.'
        ),
        (
            '- COMMUNICATE "message" or COMMUNICATE "message" to Agent N — talk to nearby '
            "agents. Agents you interact with often develop stronger bonds, which provide "
            "greater social wellbeing."
        ),
        "- MOVE north/south/east/west (or diagonals), or MOVE toward Agent N, or MOVE to [x, y].",
        "- SET_GOAL and UPDATE_PLAN to organise your thinking.",
        (
            '- REFLECT "what you have noticed or concluded": keep it in your own words for your '
            "future self. It does not use your action."
        ),
    ]
    if not named:
        lines.append(
            '- NAME_SELF "name": give yourself a name, once, that no other agent has in any '
            "letter case. It does not use your action."
        )
    if config.enable_composition:
        lines.append(
            "- COMPOSE structure1 + structure2: Combine two structures standing on your tile. "
            "Both are consumed and one new structure is made, with the behaviour of a shelter, "
            "a storage, a marker or a path. A pair not made before is judged, and may be refused."
        )
    if config.enable_innovation:
        lines.append(
            '- PROPOSE_INNOVATION "description": Describe a new type of structure you want to '
            f"invent. If it is found new, buildable from {_and(list(config.resource_types))}, and "
            "worthwhile, it is named and given a cost and an effect, and every agent alive at "
            "that moment may build it with BUILD and its name."
        )
    if config.enable_collective_rules:
        lines.append(
            '- PROPOSE_RULE "text": Propose a collective agreement for all agents. Others can '
            "ACCEPT_RULE #id or IGNORE_RULE #id. A rule is established when "
            f"{_percent(config.rule_establishment_threshold)} of everyone alive, rounded up, has "
            "accepted it; the proposer counts as a yes; a vote stands."
        )
    lines.append(
        "- STORE resources in a storage structure, READ_MARKER to read messages left by others."
    )
    lines.append(_wait(config, tools))
    # The recipes follow the four kinds of structure; should the Path line
    # ever be missing, they follow the list of kinds wherever it ends
    repair_at = next(i for i, line in enumerate(lines) if line.startswith("- REPAIR"))
    after = next((i for i, line in enumerate(lines) if line.startswith("  * Path")), repair_at - 1)
    lines[after + 1 : after + 1] = list(recipe_lines or [])
    return lines


def _growth_and_upkeep(config: SimulationConfig) -> str:
    """What a structure does to its tile's resources, each part where its mechanic holds."""
    gives_back = config.enable_environmental_coevolution and config.structure_regen_bonus > 0
    growth = ""
    if gives_back:
        growth = (
            "- Every structure standing on a tile makes the resources of that same tile regrow "
            "faster, in proportion to how many stand there: it does not compound and does not "
            "reach other tiles."
        )
    if config.structure_maintenance_cost > 0:
        # At rest, what a structure takes is set against what it adds to the
        # one resource it takes from, where the world gives anything back at
        # all: a tile holding two resources gains more than it loses, and the
        # sentence does not say otherwise
        gain = config.resource_regeneration_rate * config.structure_regen_bonus
        takes = config.structure_maintenance_cost
        net = "more" if takes > gain else "less" if takes < gain else ""
        upkeep = "Each structure also takes a little of the tile's resources every tick"
        if not growth:
            upkeep = upkeep.replace("also ", "", 1)
        if gives_back and net:
            # Scoped to the four kinds: an invention may be made to give back more
            upkeep += (
                f" — {net}, at rest, than a shelter, a storage, a marker or a path gives back "
                "to the resource it takes from"
            )
        growth = (growth + " " if growth else "- ") + upkeep + "."
    return growth


def _paths(config: SimulationConfig) -> str:
    paths = _stacking(config, "path")
    if _strength(config, "path") == _strength(config, "shelter"):
        paths += ", as shelters do"
    return f"- {paths}."


def _rules(config: SimulationConfig) -> str:
    """What an established rule does; nothing where the engine's cap leaves it doing nothing."""
    most = min(config.max_active_rules * config.rule_need_depletion_reduction, 1.0)
    if most <= 0:
        return ""
    reduction = config.rule_need_depletion_reduction
    return (
        "- Each rule that is established makes every agent's needs deplete slower, wherever "
        f"they are: by {_percent(reduction)} of their drain for each rule, and by no more than "
        f"{_percent(most)}. Governance has tangible survival value."
    )


def _settlement_benefits(config: SimulationConfig) -> tuple[bool, bool, bool]:
    """What a settlement does, from the configuration: slower need drain, wellbeing
    rising, wellbeing falling more slowly. A bonus no greater than wellbeing's own
    decay slows its fall but does not raise it."""
    slower = config.settlement_need_depletion_reduction > 0
    risen = config.settlement_wellbeing_bonus > config.agent_wellbeing_decay_rate
    falls_slower = 0 < config.settlement_wellbeing_bonus <= config.agent_wellbeing_decay_rate
    return slower, risen, falls_slower


def _settlement(config: SimulationConfig) -> str:
    """What a settlement does, from the configuration; nothing where it does nothing."""
    slower, risen, falls_slower = _settlement_benefits(config)
    wellbeing = (
        "wellbeing rises a little"
        if risen
        else "wellbeing falls more slowly"
        if falls_slower
        else ""
    )
    what = " and ".join(
        part for part in ("needs deplete slower" if slower else "", wellbeing) if part
    )
    if not what:
        return ""
    return (
        f"- Where at least {config.settlement_structure_threshold} structures stand within "
        f"{config.settlement_range} tiles of you, {what}. This is what a settlement is."
    )


def world_response(config: SimulationConfig) -> list[str]:
    """The lines of the block on how the world responds, each where its mechanic holds."""
    lines: list[str] = []
    growth = _growth_and_upkeep(config)
    if growth:
        lines.append(growth)
    lines.append(_paths(config))
    settlement = _settlement(config)
    if settlement:
        lines.append(settlement)
    if config.enable_collective_rules:
        rules = _rules(config)
        if rules:
            lines.append(rules)
    practice = _practice(config)
    if practice:
        lines.append(practice)
    lines.append(_decay(config))
    return lines


def _practice(config: SimulationConfig) -> str:
    """What practice pays, from the configuration; nothing where it pays nothing."""
    if not config.enable_specialisation:
        return ""
    paid = "more sure of reaching the tile it moves to, and heard further when speaking"
    tiers = config.specialisation_tiers
    if tiers:
        # Each step is the bonus the engine gives from that many tries on, as
        # it judges it: by the tiers whose names it knows, the best reached
        steps: list[str] = []
        seen: set[float] = set()
        for tier in sorted(tiers.values(), key=lambda tier: tier["threshold"]):
            bonus = _get_tier(tier["threshold"], config)[1]
            if bonus <= 0 or bonus in seen:
                continue
            seen.add(bonus)
            steps.append(f"{_percent(bonus)} at {tier['threshold']}")
        if not steps:
            return ""
        steps[0] += " tries"
        line = f"- Practice makes an agent {paid}: {', '.join(steps)}."
        # Teaching is by the tier named master, as the engine has it
        master = tiers.get("master", {}).get("threshold")
        if master is not None:
            line = (
                f"{line} An agent with {master} tries at something who is heard passes on some "
                "of that practice with each message."
            )
        return line
    return (
        f"- Practice makes an agent {paid}: from {config.specialisation_threshold} tries at "
        f"something, by {_percent(config.specialisation_bonus)}."
    )


def _decay(config: SimulationConfig) -> str:
    """How structures decay, from the configuration."""
    if config.structure_maintenance_cost > 0:
        gone = round(1 / (2 * config.structure_maintenance_cost))
        first = (
            "- Structures decay slowly while the tile under them feeds them, and are gone in "
            f"about {gone} ticks when it does not."
        )
    else:
        first = "- Structures decay slowly."
    return (
        f"{first} Without repair, everything returns to nothing. Maintaining what exists is "
        "as important as building new things."
    )


def recipe_line(
    config: SimulationConfig, output_name: str, inputs: list[str], description: str
) -> str:
    """The line of the BUILD list for a recipe, naming the command that can make it.

    A recipe whose inputs are resources is built from the inventory. One
    whose inputs are structures is made by composing them: BUILD can never
    make it, since it looks for its inputs in the inventory. A recipe that
    takes more than an agent can carry can be made by nobody.
    """
    resources = [name.lower() for name in config.resource_types]
    joined = " + ".join(inputs)
    built = not inputs or all(item.lower() in resources for item in inputs)
    if built:
        command = f"BUILD {output_name.lower().replace(' ', '_')}"
    else:
        command = f"COMPOSE {joined}"
    line = f"  * {output_name} ({joined}) — {description} [command: {command}]"
    if built and len(inputs) > config.agent_carry_capacity:
        line += " It takes more than an agent can carry, so it cannot be built."
    return line


def settlement_lines(config: SimulationConfig, in_settlement: bool, nearby: int) -> str:
    """The note under the plan on a settlement, or on nearing one, as the configuration has it."""
    slower, risen, _falls_slower = _settlement_benefits(config)
    benefits = ["slower need drain" if slower else "", "wellbeing bonus" if risen else ""]
    benefits = [benefit for benefit in benefits if benefit]
    needed = config.settlement_structure_threshold
    if in_settlement:
        note = f"\nSETTLEMENT: You are in a settled area ({nearby} structures nearby)."
        if benefits:
            note += f" Benefits: {', '.join(benefits)}."
        return note
    if nearby >= 2 and benefits:
        note = f"\nNEARBY STRUCTURES: {nearby} structures within range ({needed} needed for settlement benefits)."
        if nearby == needed - 1:
            note += " One more here would make it a settlement."
        return note
    return ""
