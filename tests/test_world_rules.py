"""Tests that what the prompt says of the world is true, and says where it comes from."""

import inspect
import re
from itertools import pairwise
from pathlib import Path

import pytest

from src.agents.agentic_loop import AgenticLoop
from src.agents.innovation import register_innovation
from src.agents.llm import LLMClient
from src.agents.world_rules import _stacking, recipe_line
from src.config import SimulationConfig
from src.engine.composition import _apply_recipe
from src.engine.environment import create_new_agent, generate_world
from src.engine.feedback import apply_maintenance, effective_regeneration_rate
from src.engine.structures import (
    get_path_cost_multiplier,
    get_shelter_degradation_multiplier,
    repair_structure,
)
from src.engine.tick import TickEngine
from src.types import (
    Capabilities,
    DiscoveredRecipe,
    EventBus,
    Position,
    Resource,
    Structure,
    StructureType,
    TerrainType,
    Tile,
)

# What the prompt says with the default configuration, sentence by sentence
GATHER = (
    "- GATHER adds one unit of a resource to your inventory (you can carry 3), and only from the "
    "tile you're standing on: if the resource is nearby, MOVE there first (e.g. "
    '"gather water"). If that tile\'s own resource is gone, a storage on this tile holding '
    "some gives it instead."
)
SHELTER = (
    "* Shelter (water + material) — while any of your needs is below 0.3, halves how fast your "
    "capabilities degrade when you stand on its tile. A second shelter on the tile helps less "
    "than the first, a third less still, a fourth less still; from the fifth on, none."
)
STORAGE = "* Storage (food + material) — stores resources on this tile for anyone to access later."
MARKER = (
    "* Marker (material) — holds a short message, given when it is built; others see it when "
    "they can see the tile. It decays like any structure, sooner than the others."
)
PATH = (
    "* Path (material + material) — halves the cost of entering this tile, so rough ground is "
    "entered more surely."
)
REPAIR = (
    "- REPAIR — spend 1 material from your inventory to restore the most damaged structure on "
    "your tile to full health. Keeps infrastructure alive."
)
COMPOSE = (
    "- COMPOSE structure1 + structure2: Combine two structures standing on your tile. Both are "
    "consumed and one new structure is made, with the behaviour of a shelter, a storage, a "
    "marker or a path. A pair not made before is judged, and may be refused."
)
INNOVATE = (
    '- PROPOSE_INNOVATION "description": Describe a new type of structure you want to invent. '
    "If it is found new, buildable from water, food and material, and worthwhile, it is named "
    "and given a cost and an effect, and every agent alive at that moment may build it with "
    "BUILD and its name."
)
RULE = (
    '- PROPOSE_RULE "text": Propose a collective agreement for all agents. Others can '
    "ACCEPT_RULE #id or IGNORE_RULE #id. A rule is established when 60% of everyone alive, "
    "rounded up, has accepted it; the proposer counts as a yes; a vote stands."
)
WAIT_TOOLS = "- WAIT if you want to stay put. A turn runs up to 4 steps and ends by itself."
WAIT_WORDS = "- WAIT if you want to stay put, DONE to end your turn."
REGROWTH = (
    "- Every structure standing on a tile makes the resources of that same tile regrow faster, "
    "in proportion to how many stand there: it does not compound and does not reach other "
    "tiles. Each structure also takes a little of the tile's resources every tick — more, at "
    "rest, than a shelter, a storage, a marker or a path gives back to the resource it takes "
    "from."
)
STACKING = (
    "- A second path on the tile helps less than the first, a third less still, a fourth less "
    "still; from the fifth on, none, as shelters do."
)
SETTLEMENT_RULE = (
    "- Where at least 4 structures stand within 2 tiles of you, needs deplete slower and "
    "wellbeing rises a little. This is what a settlement is."
)
RULE_BENEFIT = (
    "- Each rule that is established makes every agent's needs deplete slower, wherever they "
    "are: by 2% of their drain for each rule, and by no more than 10%. Governance has tangible "
    "survival value."
)
PRACTICE = (
    "- Practice makes an agent more sure of reaching the tile it moves to, and heard further "
    "when speaking: 5% at 10 tries, 15% at 20, 30% at 40, 50% at 60. An agent with 60 tries at "
    "something who is heard passes on some of that practice with each message."
)
DECAY = (
    "- Structures decay slowly while the tile under them feeds them, and are gone in about 50 "
    "ticks when it does not. Without repair, everything returns to nothing. Maintaining what "
    "exists is as important as building new things."
)
SOURCES = (
    "WHERE WHAT YOU KNOW COMES FROM: the rules above are given, and are true however things "
    "seem. The descriptions of structures agents invented are what was said of them, and may be "
    "wrong. What you perceive, and the records in your memory of what happened to you, are what "
    "you saw and did. What another agent says is what they said: it may be wrong. What you make "
    "of any of it is yours."
)
MEMORY_HEADING = (
    "YOUR MEMORY — records of what happened to you and of what others said to you "
    "(another agent's words are what they said, not what is true):"
)
ADVICE = (
    "IMPORTANT: You learn by DOING, not just thinking. Take a physical action every step — "
    "gather, move, build, communicate, explore. If unsure, gather resources or move toward "
    "another agent. Reflection is valuable, but act on your reflections."
)
CORRECTED = (GATHER, SHELTER, MARKER, PATH, REPAIR, COMPOSE, INNOVATE, RULE)
CORRECTED_WORLD = (REGROWTH, STACKING, SETTLEMENT_RULE, RULE_BENEFIT, PRACTICE, DECAY)
UNTOUCHED = (
    '- CONSUME resources from inventory to restore needs (e.g. "consume food").',
    STORAGE,
    "- GIVE resource to Agent N — transfer a resource from your inventory to a nearby agent "
    + '(e.g. "give water to Agent 5"). You must be within communication range.',
    '- COMMUNICATE "message" or COMMUNICATE "message" to Agent N — talk to nearby agents. '
    + "Agents you interact with often develop stronger bonds, which provide greater social "
    + "wellbeing.",
    "- MOVE north/south/east/west (or diagonals), or MOVE toward Agent N, or MOVE to [x, y].",
    "- SET_GOAL and UPDATE_PLAN to organise your thinking.",
    "- STORE resources in a storage structure, READ_MARKER to read messages left by others.",
)
GONE_FROM_ACTIONS = (
    "compound their protective effect",
    "persistent message",
    "faster to cross",
    "unique properties",
    "everyone can learn",
)
GONE_FROM_THE_WORLD = ("compounding benefits", "compound their speed", "Multiple shelters")


def _config(**fields):
    return SimulationConfig(initial_agent_count=4, grid_width=9, grid_height=9, **fields)


def _prompt(config=None, tools=True, **context_changes):
    """The prompt as built for a fresh agent, with changes to its context."""
    config = config or _config()
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    agent = world_state.agents[0]
    context = loop._build_context(agent, [], world, world_state)
    context.update(context_changes)
    return loop._build_agentic_prompt(agent, context, 0, tools=tools)


def _blocks(prompt):
    """The given rules, from the first title to the paragraph on sources."""
    return prompt[
        prompt.index("HOW THE WORLD WORKS") : prompt.index("WHERE WHAT YOU KNOW COMES FROM")
    ]


# --- The actions ------------------------------------------------------------------------


@pytest.mark.parametrize("line", CORRECTED + UNTOUCHED)
def test_each_sentence_of_the_actions_is_in_the_prompt(line):
    assert line in _prompt()


@pytest.mark.parametrize("gone", GONE_FROM_ACTIONS)
def test_the_old_wording_of_a_false_sentence_is_gone(gone):
    assert gone not in _prompt()


def test_what_the_author_wrote_that_was_true_is_still_there():
    prompt = _prompt()

    said = "and only from the tile you're standing on: if the resource is nearby, MOVE there first"
    assert said in prompt
    assert "Governance has tangible survival value." in prompt


def test_with_tools_the_turn_is_said_to_end_by_itself_and_done_is_not_spoken_of():
    prompt = _prompt(tools=True)

    assert WAIT_TOOLS in prompt
    assert "DONE" not in _blocks(prompt)


def test_without_tools_done_is_spoken_of_as_before():
    assert WAIT_WORDS in _prompt(tools=False)


# --- The world's response ----------------------------------------------------------------


@pytest.mark.parametrize("line", CORRECTED_WORLD)
def test_each_sentence_of_the_worlds_response_is_in_the_prompt(line):
    assert line in _prompt()


@pytest.mark.parametrize("gone", GONE_FROM_THE_WORLD)
def test_the_old_wording_of_the_worlds_response_is_gone(gone):
    assert gone not in _blocks(_prompt())


def test_the_settlement_lines_do_not_overstate():
    inside = _prompt(in_settlement=True, nearby_structure_count=5)
    two = _prompt(nearby_structure_count=2)
    three = _prompt(nearby_structure_count=3)

    assert (
        "SETTLEMENT: You are in a settled area (5 structures nearby). "
        "Benefits: slower need drain, wellbeing bonus."
    ) in inside
    assert "NEARBY STRUCTURES: 2 structures within range (4 needed for settlement benefits)." in two
    assert (
        "NEARBY STRUCTURES: 3 structures within range (4 needed for settlement benefits). "
        "One more here would make it a settlement."
    ) in three
    assert "would create a settlement" not in two + three


def test_recipe_lines_name_the_command_that_can_make_the_recipe():
    config = _config()
    world, world_state = generate_world(config)
    world_state.discovered_recipes = [
        DiscoveredRecipe(
            inputs=["material", "water"],
            output_name="Rain Cistern",
            output_description="collects water",
            discovered_by=0,
            discovered_tick=1,
        ),
        DiscoveredRecipe(
            inputs=["path", "shelter"],
            output_name="Waystation",
            output_description="a resting place on a road",
            discovered_by=1,
            discovered_tick=2,
        ),
    ]
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    agent = world_state.agents[0]
    agent.known_recipes = ["Rain Cistern", "Waystation"]
    context = loop._build_context(agent, [], world, world_state)

    prompt = loop._build_agentic_prompt(agent, context, 0, tools=True)

    built = "* Rain Cistern (material + water) — collects water [command: BUILD rain_cistern]"
    waystation = "* Waystation (path + shelter) — a resting place on a road "
    assert built in prompt
    assert waystation + "[command: COMPOSE path + shelter]" in prompt
    assert "[command: BUILD waystation]" not in prompt
    # The recipes follow the four kinds of structure, under BUILD
    after_path = prompt.index("  * Path (material + material)")
    assert after_path < prompt.index(built) < prompt.index("- REPAIR — spend 1 material")


def test_a_recipe_is_named_by_the_kinds_of_its_inputs_in_any_case_and_by_the_world_s_resources():
    config = _config()
    config.resource_types = ["water", "food", "material", "stone"]

    built = recipe_line(config, "Stone Lamp", ["Stone", "material"], "a light")
    composed = recipe_line(config, "Waystation", ["path", "shelter"], "a resting place")
    nameless = recipe_line(config, "Oddity", [], "nobody knows what it takes")

    assert built == "  * Stone Lamp (Stone + material) — a light [command: BUILD stone_lamp]"
    assert composed.endswith("[command: COMPOSE path + shelter]")
    assert nameless == "  * Oddity () — nobody knows what it takes [command: BUILD oddity]"

    # What an invention may be built from is the world's own list of resources
    assert "buildable from water, food, material and stone, and worthwhile" in _prompt(config)


def test_a_recipe_that_takes_more_than_an_agent_can_carry_is_said_to_be_unbuildable():
    config = _config(agent_carry_capacity=3)

    line = recipe_line(config, "Feast", ["water", "food", "material", "material"], "a meal")

    assert line == (
        "  * Feast (water + food + material + material) — a meal [command: BUILD feast]"
        " It takes more than an agent can carry, so it cannot be built."
    )
    assert recipe_line(config, "Duo", ["water", "food"], "a drink").endswith("[command: BUILD duo]")


# --- Where it comes from -----------------------------------------------------------------


def test_the_fixed_text_is_titled_as_given_to_every_agent():
    prompt = _prompt()

    assert "HOW THE WORLD WORKS (given to every agent alike):" in prompt
    assert (
        "MORE OF HOW THE WORLD WORKS — given to every agent alike, like the rules above:" in prompt
    )
    assert "YOU'VE NOTICED" not in prompt
    assert SOURCES in prompt
    assert MEMORY_HEADING in prompt


def test_what_agents_invented_is_not_vouched_for():
    # The descriptions come from a judge model; in the run, 7 of 14 contradicted
    # the mechanic the code applies
    prompt = _prompt()

    said = (
        "The descriptions of structures agents invented are what was said of them, "
        "and may be wrong."
    )
    assert said in prompt
    assert SOURCES in prompt


def test_nothing_is_said_of_material_on_its_own():
    blocks = _blocks(_prompt())

    assert not re.search(
        r"material\s+(regenerat|does not|never|grows|regrows)", blocks, re.IGNORECASE
    )
    assert not re.search(
        r"\b(regrows?|regenerates?)\b[^.]*"
        r"\b(on (their|its) own|by (themselves|itself)|with time)\b",
        blocks,
        re.IGNORECASE,
    )
    assert "regenerat" not in blocks.replace("faster regrowth", "")


def test_the_authors_advice_is_untouched():
    prompt = _prompt()

    assert ADVICE in prompt
    assert "Maintaining what exists is as important as building new things." in prompt


# --- The numbers are the world's ----------------------------------------------------------


def test_the_numbers_in_the_prompt_are_the_configurations():
    config = _config(agent_carry_capacity=5, max_steps_per_agentic_turn=2)
    config.structures["shelter"]["effect_strength"] = 0.4
    config.structures["path"]["effect_strength"] = 0.3
    config.structures["shelter"]["requires"] = ["water", "stone"]
    config.structures["marker"]["decay_rate"] = 0.0001
    config.repair_health_restore = 0.5
    config.rule_establishment_threshold = 0.75
    config.rule_need_depletion_reduction = 0.03
    config.max_active_rules = 4
    config.settlement_structure_threshold = 6
    config.settlement_range = 3
    config.structure_maintenance_cost = 0.025
    config.specialisation_tiers = {
        "novice": {"threshold": 5, "bonus": 0.1},
        "master": {"threshold": 40, "bonus": 0.5},
    }

    prompt = _prompt(config)

    for said in (
        "(you can carry 5)",
        "A turn runs up to 2 steps and ends by itself.",
        (
            "cuts how fast your capabilities degrade when you stand on its tile by 60%. "
            "A second shelter on the tile helps less than the first, and a third not at all."
        ),
        "cuts the cost of entering this tile by 70%",
        "- A second path on the tile helps less than the first, and a third not at all.",
        "* Shelter (water + stone)",
        "restore 0.5 health to the most damaged structure on your tile",
        "A rule is established when 75% of everyone alive, rounded up",
        "by 3% of their drain for each rule, and by no more than 12%",
        "Where at least 6 structures stand within 3 tiles of you",
        "10% at 5 tries, 50% at 40",
        "An agent with 40 tries at something who is heard",
        "are gone in about 20 ticks when it does not",
        "more, at rest, than a shelter, a storage, a marker or a path gives back",
    ):
        assert said in prompt, said


def test_a_marker_slowest_to_decay_is_not_said_to_decay_sooner():
    config = _config()
    config.structures["marker"]["decay_rate"] = 0.0001

    marker = next(line for line in _blocks(_prompt(config)).splitlines() if "* Marker (" in line)

    assert marker.endswith("It decays like any structure.")
    # Faster than a shelter and a storage, slower than a path
    config.structures["marker"]["decay_rate"] = 0.0015
    config.structures["path"]["decay_rate"] = 0.002
    marker = next(line for line in _blocks(_prompt(config)).splitlines() if "* Marker (" in line)
    assert marker.endswith("It decays like any structure, sooner than most.")


def test_the_default_numbers_are_read_from_the_default_configuration():
    config = _config()

    prompt = _prompt(config)

    tiers = sorted(config.specialisation_tiers.values(), key=lambda tier: tier["threshold"])
    most = min(config.max_active_rules * config.rule_need_depletion_reduction, 1.0)
    for said in (
        f"(you can carry {config.agent_carry_capacity})",
        f"below {Capabilities.DEGRADATION_THRESHOLD:g}",
        f"A turn runs up to {config.max_steps_per_agentic_turn} steps",
        f"{tiers[-1]['bonus']:.0%} at {tiers[-1]['threshold']}",
        f"An agent with {tiers[-1]['threshold']} tries at something",
        f"by {config.rule_need_depletion_reduction:.0%} of their drain for each rule",
        f"no more than {most:.0%}",
        (
            f"Where at least {config.settlement_structure_threshold} structures stand within "
            f"{config.settlement_range} tiles of you"
        ),
    ):
        assert said in prompt, said
    assert f"{tiers[0]['bonus']:.0%} at {tiers[0]['threshold']} tries" in prompt


# --- Each sentence is said only where its mechanic holds -----------------------------------


def test_upkeep_taken_against_growth_is_said_whichever_way_it_falls():
    less = _config(structure_maintenance_cost=0.005)
    line = next(x for x in _blocks(_prompt(less)).splitlines() if x.startswith("- Every structure"))

    assert " — less, at rest, than a shelter, a storage, a marker or a path gives back" in line

    same = _config(structure_maintenance_cost=0.0075)
    line = next(x for x in _blocks(_prompt(same)).splitlines() if x.startswith("- Every structure"))
    assert "at rest" not in line and "takes a little" in line


def test_no_growth_bonus_leaves_out_the_sentence_on_regrowth():
    config = _config(structure_regen_bonus=0.0)
    blocks = _blocks(_prompt(config))

    assert "regrow faster" not in blocks
    assert "- Structures decay slowly while the tile under them feeds them" in blocks


def test_without_the_world_answering_to_what_is_built_only_upkeep_is_said():
    config = _config(enable_environmental_coevolution=False)
    blocks = _blocks(_prompt(config))

    assert "regrow faster" not in blocks
    # Nothing is given back in that world, and nothing is said to be
    assert "- Each structure takes a little of the tile's resources every tick." in blocks
    assert "gives back" not in blocks


def test_on_a_tile_with_two_resources_the_fed_one_loses_and_the_tile_gains():
    # Why the sentence is scoped to the resource a structure takes from
    config = _config()
    tile = _tile([StructureType.SHELTER], water=0.5)
    tile.resources["food"] = Resource("food", 0.5, 1.0, 0.05)

    added = effective_regeneration_rate(tile.resources["water"], tile, config)
    added -= config.resource_regeneration_rate

    # To the one resource a structure takes from, it gives back less than it takes
    assert added < config.structure_maintenance_cost
    # Yet the tile's resources, taken together, gain more from it than they lose
    assert len(tile.resources) * added > config.structure_maintenance_cost


def test_only_a_storage_holding_the_resource_gives_it():
    from src.engine.structures import retrieve_from_storage

    holding = Structure(
        structure_type=StructureType.STORAGE, builder_id=0, built_tick=0, health=1.0
    )
    holding.stored_resources["water"] = 1.0
    other = Structure(structure_type=StructureType.STORAGE, builder_id=0, built_tick=0, health=1.0)
    other.stored_resources["food"] = 1.0

    with_water, with_food = _tile(), _tile()
    with_water.structures.append(holding)
    with_food.structures.append(other)

    assert retrieve_from_storage(with_water, "water")
    assert not retrieve_from_storage(with_food, "water")


def test_the_shipped_presets_are_spoken_of_as_they_are(tmp_path):
    root = Path(__file__).resolve().parents[1]

    primordial = _blocks(_prompt(SimulationConfig.from_yaml(root / "src/presets/primordial.yaml")))
    assert "COMPOSE structure1" not in primordial
    assert "PROPOSE_INNOVATION" not in primordial
    assert "PROPOSE_RULE" not in primordial
    assert "Each rule that is established" not in primordial
    assert "Practice makes an agent" not in primordial
    assert "regrow faster" not in primordial
    assert "- Each structure takes a little of the tile's resources every tick" in primordial

    minimal = _blocks(_prompt(SimulationConfig.from_yaml(root / "src/presets/minimal.yaml")))
    assert "COMPOSE structure1" not in minimal
    assert "PROPOSE_RULE" not in minimal
    assert "Each rule that is established" not in minimal
    assert "Practice makes an agent" not in minimal
    assert 'PROPOSE_INNOVATION "description"' in minimal
    assert "regrow faster" in minimal


def test_what_further_shelters_add_is_computed_not_assumed():
    config = _config()

    said = []
    for strength in (0.4, 0.45, 0.5, 0.6):
        config.structures["shelter"]["effect_strength"] = strength
        sentence = _stacking(config, "shelter")
        line = next(x for x in _blocks(_prompt(config)).splitlines() if "* Shelter (" in x)
        assert line.endswith(". " + sentence + ".")
        said.append(sentence)

    assert said[0] == (
        "A second shelter on the tile helps less than the first, and a third not at all"
    )
    assert said[1] == (
        "A second shelter on the tile helps less than the first, a third less still, "
        "and a fourth not at all"
    )
    assert said[2] == (
        "A second shelter on the tile helps less than the first, a third less still, "
        "a fourth less still; from the fifth on, none"
    )
    # At three fifths no shelter ever adds nothing: the floor is never reached
    assert said[3] == (
        "A second shelter on the tile helps less than the first, a third less still, "
        "a fourth less still; each one after that less still"
    )
    multipliers = [
        get_shelter_degradation_multiplier(_tile([StructureType.SHELTER] * n), config)
        for n in range(9)
    ]
    assert multipliers[8] > 0.1 and multipliers[8] < multipliers[7]


def test_a_cut_is_the_engine_s_with_its_floor():
    config = _config()
    config.structures["shelter"]["effect_strength"] = 0.05

    line = next(x for x in _blocks(_prompt(config)).splitlines() if "* Shelter (" in x)

    # The engine floors the multiplier at a tenth: the cut is 90%, not 95%
    assert "cuts how fast your capabilities degrade when you stand on its tile by 90%" in line
    assert "A second shelter on the tile helps not at all." in line
    assert get_shelter_degradation_multiplier(_tile([StructureType.SHELTER]), config) == 0.1


def test_nothing_is_said_of_what_a_configuration_makes_zero():
    config = _config(rule_need_depletion_reduction=0.0, settlement_wellbeing_bonus=0.0)

    blocks = _blocks(_prompt(config))

    assert "Each rule that is established" not in blocks
    settlement = "- Where at least 4 structures stand within 2 tiles of you, needs deplete slower."
    assert settlement + " This is what a settlement is." in blocks


def test_a_small_share_is_not_rounded_to_nothing():
    config = _config(rule_need_depletion_reduction=0.005)

    assert "by 0.5% of their drain for each rule, and by no more than 2.5%" in _prompt(config)


def test_a_compose_command_is_read_with_a_name_as_the_agent_sees_it_spelled():
    config = _config()
    _world, world_state = generate_world(config)
    world_state.discovered_recipes = [
        DiscoveredRecipe(
            inputs=["path", "shelter"],
            output_name="Surveyor's Lookout",
            output_description="a high place",
            discovered_by=0,
            discovered_tick=0,
        )
    ]
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]
    from src.types import ActionType

    for words in ("compose marker + surveyor's_lookout", "COMPOSE Marker + Surveyor's Lookout"):
        actions = loop._parse_agentic_response(words, agent, world_state)
        assert [(a.type, a.compose_targets) for a in actions] == [
            (ActionType.COMPOSE, ["marker", "surveyor's_lookout"])
        ], words
    # A name the world does not know is still a compose, and the agent is answered
    unknown = loop._parse_agentic_response("compose marker + nothing_here", agent, world_state)
    assert [(a.type, a.compose_targets) for a in unknown] == [
        (ActionType.COMPOSE, ["marker", "nothing_here"])
    ]


def test_no_rule_benefit_is_said_where_the_cap_leaves_rules_doing_nothing():
    config = _config(max_active_rules=0)

    assert "Each rule that is established" not in _blocks(_prompt(config))


def test_a_settlement_is_said_to_do_what_the_configuration_has_it_do():
    default = _prompt(in_settlement=True, nearby_structure_count=5)
    assert "Benefits: slower need drain, wellbeing bonus." in default

    # A bonus below wellbeing's own decay slows its fall and does not raise it
    slight = _config(settlement_wellbeing_bonus=0.002)
    blocks = _blocks(_prompt(slight))
    assert (
        "needs deplete slower and wellbeing falls more slowly. This is what a settlement is."
        in blocks
    )
    assert "Benefits: slower need drain." in _prompt(
        slight, in_settlement=True, nearby_structure_count=5
    )

    nothing = _config(settlement_need_depletion_reduction=0.0, settlement_wellbeing_bonus=0.0)
    assert "settlement is" not in _blocks(_prompt(nothing))
    assert "SETTLEMENT" not in _prompt(
        nothing, in_settlement=True, nearby_structure_count=5
    ).replace("SETTLEMENT: You are in a settled area (5 structures nearby).", "")
    assert "NEARBY STRUCTURES" not in _prompt(nothing, nearby_structure_count=3)


def test_no_upkeep_leaves_out_what_upkeep_does():
    config = _config(structure_maintenance_cost=0.0)
    blocks = _blocks(_prompt(config))

    assert "takes a little of the tile's resources" not in blocks
    assert "- Structures decay slowly. Without repair, everything returns to nothing." in blocks


def test_practice_is_not_spoken_of_where_it_pays_nothing():
    blocks = _blocks(_prompt(_config(enable_specialisation=False)))

    assert "Practice makes an agent" not in blocks


def test_practice_without_tiers_is_the_legacy_bonus_in_words():
    config = _config(specialisation_tiers={}, specialisation_threshold=30, specialisation_bonus=0.2)
    blocks = _blocks(_prompt(config))

    assert (
        "- Practice makes an agent more sure of reaching the tile it moves to, and heard further "
        "when speaking: from 30 tries at something, by 20%." in blocks
    )
    assert "passes on some of that practice" not in blocks


def test_the_steps_of_practice_are_the_bonuses_the_engine_gives():
    from src.agents.specialisation import _get_tier

    # A tier of a name the engine does not know is listed in the configuration and never applied
    oddly = _config(
        specialisation_tiers={
            "apprentice": {"threshold": 10, "bonus": 0.05},
            "master": {"threshold": 60, "bonus": 0.5},
        }
    )
    blocks = _blocks(_prompt(oddly))
    said = (
        "- Practice makes an agent more sure of reaching the tile it moves to, and heard further "
        "when speaking: 50% at 60 tries."
    )
    assert said in blocks
    assert _get_tier(10, oddly) == (None, 0.0)

    # A later tier with a smaller bonus is no step
    falling = _config(
        specialisation_tiers={
            "expert": {"threshold": 40, "bonus": 0.3},
            "master": {"threshold": 60, "bonus": 0.2},
        }
    )
    assert "30% at 40 tries." in _blocks(_prompt(falling))
    assert "20% at 60" not in _blocks(_prompt(falling))


def test_teaching_is_spoken_of_only_where_the_engine_has_a_master_tier():
    no_master = _config(
        specialisation_tiers={
            "novice": {"threshold": 5, "bonus": 0.1},
            "expert": {"threshold": 100, "bonus": 0.6},
        }
    )
    blocks = _blocks(_prompt(no_master))

    assert "10% at 5 tries, 60% at 100" in blocks
    assert "passes on some of that practice" not in blocks

    with_master = _config(
        specialisation_tiers={
            "novice": {"threshold": 5, "bonus": 0.1},
            "master": {"threshold": 40, "bonus": 0.6},
        }
    )
    assert "An agent with 40 tries at something who is heard" in _blocks(_prompt(with_master))


# --- Each corrected sentence against the code that implements it --------------------------


def _tile(structures=(), water=None):
    tile = Tile(position=Position(0, 0), terrain=TerrainType.PLAIN)
    for kind in structures:
        tile.structures.append(
            Structure(structure_type=kind, builder_id=0, built_tick=0, health=1.0)
        )
    if water is not None:
        tile.resources["water"] = Resource("water", water, 1.0, 0.05)
    return tile


def test_shelters_and_paths_help_less_and_less_and_then_not_at_all():
    config = _config()
    shelters = [
        get_shelter_degradation_multiplier(_tile([StructureType.SHELTER] * n), config)
        for n in range(6)
    ]
    paths = [get_path_cost_multiplier(_tile([StructureType.PATH] * n), config) for n in range(6)]

    # One halves; each further helps less; the fifth not at all
    assert shelters[1] == 0.5 and paths[1] == 0.5
    for curve in (shelters, paths):
        steps = [a - b for a, b in pairwise(curve)]
        assert steps[0] == 0.5 and steps[1] == 0.25 and steps[2] == 0.125
        assert curve[5] == curve[4]


def test_a_shelter_matters_only_while_a_need_is_low_and_then_halves_the_degradation():
    config = _config()

    def after_one_tick(sheltered):
        world, world_state = generate_world(config)
        engine = TickEngine(world, world_state, config, event_bus=EventBus())
        agent = world_state.agents[0]
        if sheltered:
            world.get_tile(agent.position.x, agent.position.y).structures.append(
                Structure(
                    structure_type=StructureType.SHELTER, builder_id=1, built_tick=0, health=1.0
                )
            )
        return agent, engine

    bare, engine = after_one_tick(False)
    bare.needs.levels["water"] = 0.2
    sheltered, engine_sheltered = after_one_tick(True)
    sheltered.needs.levels["water"] = 0.2
    whole, engine_whole = after_one_tick(True)
    whole.needs.levels["water"] = 0.9
    whole.wellbeing, whole.curiosity = 0.6, 0.6
    start = bare.capabilities.perception_range

    for agent, their_engine in (
        (bare, engine),
        (sheltered, engine_sheltered),
        (whole, engine_whole),
    ):
        their_engine._apply_capability_dynamics(agent)

    gap = start - Capabilities.MIN_PERCEPTION_RANGE
    assert bare.capabilities.perception_range == pytest.approx(
        start - gap * config.agent_degradation_rate
    )
    assert sheltered.capabilities.perception_range == pytest.approx(
        start - gap * config.agent_degradation_rate * 0.5
    )
    # All needs above the threshold: nothing degrades, shelter or not
    assert whole.capabilities.perception_range == start


def test_a_marker_is_seen_with_the_tile_and_its_message_is_its_own():
    from src.engine.structures import describe_structures

    tile = _tile()
    tile.structures.append(
        Structure(
            structure_type=StructureType.MARKER,
            builder_id=3,
            built_tick=0,
            health=1.0,
            message="North is dry",
        )
    )

    (line,) = describe_structures(tile, 0)

    assert 'message: "North is dry"' in line


def test_one_repair_restores_a_structure_to_full_health():
    config = _config()
    agent = generate_world(config)[1].agents[0]
    agent.inventory = ["material"]
    damaged = Structure(
        structure_type=StructureType.SHELTER, builder_id=1, built_tick=0, health=0.2
    )
    tile = _tile()
    tile.structures.append(damaged)

    assert repair_structure(agent, tile, config) is damaged

    assert damaged.health == 1.0
    assert agent.inventory == []


def test_a_composition_consumes_both_inputs_and_makes_one_structure():
    config = _config()
    _world, world_state = generate_world(config)
    path = Structure(structure_type=StructureType.PATH, builder_id=0, built_tick=0, health=1.0)
    shelter = Structure(
        structure_type=StructureType.SHELTER, builder_id=0, built_tick=0, health=1.0
    )
    tile = _tile()
    tile.structures += [path, shelter]
    recipe = DiscoveredRecipe(
        inputs=["path", "shelter"],
        output_name="Waystation",
        output_description="a resting place",
        discovered_by=0,
        discovered_tick=0,
        effect_type="shelter",
    )

    _apply_recipe(world_state.agents[0], recipe, [path, shelter], tile, world_state)

    assert path not in tile.structures and shelter not in tile.structures
    assert [s.custom_name for s in tile.structures] == ["Waystation"]


def test_build_works_for_a_recipe_of_resources_and_never_for_one_of_structures():
    config = _config()
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    agent = world_state.agents[0]
    agent.inventory = ["water", "material"]
    world_state.discovered_recipes = [
        DiscoveredRecipe(
            inputs=["material", "water"],
            output_name="Rain Cistern",
            output_description="collects water",
            discovered_by=0,
            discovered_tick=0,
        ),
        DiscoveredRecipe(
            inputs=["path", "shelter"],
            output_name="Waystation",
            output_description="a resting place",
            discovered_by=1,
            discovered_tick=0,
            effect_type="shelter",
        ),
    ]
    from src.types import Action, ActionType

    built = loop._execute_build(
        agent,
        Action(type=ActionType.BUILD, structure_type="rain_cistern"),
        world,
        world_state,
    )
    not_built = loop._execute_build(
        agent,
        Action(type=ActionType.BUILD, structure_type="waystation"),
        world,
        world_state,
    )

    assert built is True and agent.inventory == []
    assert not_built is False


def test_structures_make_their_own_tiles_resources_regrow_faster():
    config = _config()

    def rate(tile):
        return effective_regeneration_rate(tile.resources["water"], tile, config)

    bare = _tile(water=0.5)
    with_one = _tile([StructureType.SHELTER], water=0.5)
    with_two = _tile([StructureType.SHELTER] * 2, water=0.5)
    base, one, two = rate(bare), rate(with_one), rate(with_two)

    assert one > base
    assert two - one == pytest.approx(one - base)  # the same amount for each: linear
    # The rate of a tile is worked from that tile alone
    assert list(inspect.signature(effective_regeneration_rate).parameters) == [
        "resource",
        "tile",
        "config",
    ]


def test_each_structure_takes_from_the_tile_each_tick():
    config = _config()
    with_one = _tile([StructureType.SHELTER], water=0.5)

    apply_maintenance([[with_one]], config)

    assert with_one.resources["water"].amount == pytest.approx(
        0.5 - config.structure_maintenance_cost
    )


def test_a_structure_starves_where_the_tile_never_feeds_it_and_lives_on_one_used_up():
    config = _config()
    decay = config.structures["marker"]["decay_rate"]

    def fifty_ticks(tile, regenerate):
        for _ in range(50):
            # The tick's order: regrowth, then upkeep, then decay
            if regenerate and tile.resources:
                for resource in tile.resources.values():
                    grown = effective_regeneration_rate(resource, tile, config)
                    resource.amount = min(1.0, resource.amount + grown)
            apply_maintenance([[tile]], config)
            tile.structures[0].health -= decay
        return tile.structures[0].health

    never_fed = fifty_ticks(_tile([StructureType.MARKER]), regenerate=True)
    # Gathered to nothing, under the heaviest gathering pressure there is
    used_up = _tile([StructureType.MARKER], water=0.0)
    used_up.resources["water"].gathering_pressure = 1.0
    fed_again = fifty_ticks(used_up, regenerate=True)

    assert never_fed <= 0
    assert fed_again >= 0.89


def test_a_recipe_is_told_to_the_agents_alive_and_not_to_one_that_arrives_later():
    config = _config()
    _world, world_state = generate_world(config)

    register_innovation(
        world_state.agents[0], "Rain Cistern", "collects water", ["water", "material"], world_state
    )

    assert all("Rain Cistern" in agent.known_recipes for agent in world_state.agents.values())
    # The engine's own newcomer arrives knowing nothing and is not told
    latecomer = create_new_agent(world_state, config)
    assert latecomer.id not in (0, 1, 2, 3)
    assert latecomer.known_recipes == []


def test_a_compose_command_is_read_with_a_name_that_holds_an_apostrophe():
    config = _config()
    _world, world_state = generate_world(config)
    world_state.discovered_recipes = [
        DiscoveredRecipe(
            inputs=["path", "shelter"],
            output_name="Surveyor's Lookout",
            output_description="a high place",
            discovered_by=0,
            discovered_tick=0,
        )
    ]
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    agent = world_state.agents[0]
    from src.types import ActionType

    actions = loop._parse_agentic_response(
        "compose marker + surveyor's_lookout", agent, world_state
    )

    assert [(a.type, a.compose_targets) for a in actions] == [
        (ActionType.COMPOSE, ["marker", "surveyor's_lookout"])
    ]


def test_practice_pays_in_reach_for_a_speaker_of_sixty_tries_and_not_for_a_new_one():
    config = _config()
    _world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    speaker, hearer = world_state.agents[0], world_state.agents[1]
    speaker.position, hearer.position = Position(4, 4), Position(4, 7)
    from src.types import Action, ActionType

    word = Action(
        type=ActionType.COMMUNICATE, message="The spring is north", target_agent_id=hearer.id
    )
    fresh = loop._execute_communicate(speaker, word, world_state)
    speaker.activity_counts["communication"] = 60
    practised = loop._execute_communicate(speaker, word, world_state)

    assert "out of earshot" in fresh
    assert practised == ""
    assert hearer.messages_heard == 0 and speaker.messages_heard == 1
