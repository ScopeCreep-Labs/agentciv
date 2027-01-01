"""Generate the synthetic sample: a run written by a script, exported by the real exporter.

For the repository's examples and tests, and for trying the viewer without a
recorded run. The run is made with the engine's own records: a world from
``generate_world``, snapshots through ``save_tick_snapshot``, events on an
``EventBus`` written by the engine's appender, the watcher's tick report from
the engine's own aggregation, a chronicle, a configuration and a run log. It
is exported by the same exporter as a recorded run, so what comes out is what
a run gives. No model ran: every word an agent says was written here, by
template, and the package's title, identifier and limitations say so.

Usage::

    python3 scripts/generate_test_replay.py                          # the older layout, where the site reads it
    python3 scripts/generate_test_replay.py --format 1 --output DIR  # a package
    python3 scripts/generate_test_replay.py --examples               # the repository's sample, examples/replay/data/sample

The default is the older layout in ``src/frontend/public/replay_data/``,
where the site's pages read a replay, as it always was. A package is the
viewer's own format, with the manifest that says what the sample is.

The run is the same for a seed, so the package a seed gives is the same every
time but for when it was written and from which commit; a test compares the
committed sample with what the script writes.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import random
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import SimulationConfig
from src.engine.environment import create_new_agent, generate_world
from src.engine.persistence import append_bus_events, append_messages, save_tick_snapshot
from src.replay.errors import ExportError
from src.replay.legacy import LegacyExportError, export_legacy
from src.replay.package import ExportOptions, export_package, resolve_run
from src.types import (
    Action,
    ActionType,
    BusEvent,
    BusEventType,
    CollectiveRule,
    EventBus,
    MemoryEntry,
    Message,
    Position,
    Structure,
    StructureType,
)
from src.watcher.chronicle import Chronicle
from src.watcher.tick_report import generate_tick_report

COMMAND = "scripts/generate_test_replay.py"
SAMPLE_ID = "synthetic-sample"
# The older layout has a name and nothing else to say what a replay is
SAMPLE_NAME = "Synthetic sample: written by a script, not recorded from any model"
# Where the repository's sample records that it lives: this repository, and the upstream beside it
EXAMPLE_REPOSITORY_URL = "https://github.com/ScopeCreep-Labs/agentciv"
EXAMPLE_UPSTREAM_URL = "https://github.com/agentciv/agentciv"

# The run is written as if it had been made over an hour and a half of an
# invented afternoon, before this repository's first commit: fifty minutes, a
# half-hour stopped, and twenty more
BASE = 1764600000.0  # 2025-12-01T14:40:00Z
TICK_SECONDS = 150  # a tick, as in a run where each agent waits for a model
RESUME_PAUSE = 1800  # the time between the first segment's last tick and the second's first
TURN_SECONDS = 22  # an agent's turn; the turns run one after another
SEED = 20261227
TICKS = 20
GRID = 8
AGENTS = 5
ARRIVAL_TICK = 12  # a newcomer arrives with this tick
RESUME_TICK = 12  # the run log tells of a resume from this tick
RESOURCES = ("water", "food", "material")


class SampleError(Exception):
    """What the script refuses, in words."""


def at(tick: int, offset: float = 0.0) -> float:
    """A moment of the run. The clock is stopped between the segments: a tick from the resume on is a pause later."""
    return BASE + tick * TICK_SECONDS + (RESUME_PAUSE if tick >= RESUME_TICK else 0) + offset


def stamp(moment: float) -> str:
    """A moment as the engine's run log stamps a line: the date, the time, no zone."""
    return datetime.fromtimestamp(moment, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def sample_title(ticks: int) -> str:
    return f"Synthetic sample: {ticks} ticks written by a script, not recorded from any model"


def sample_limitations(seed: int) -> list[str]:
    """What the package says of itself, shown by the viewer's about panel."""
    return [
        (
            "Synthetic: every event, word, structure and rule in this package was written by "
            f"{COMMAND} from templates, and each tick report was computed by the engine from that "
            "invented world. No model ran, and nothing here is evidence of anything."
        ),
        (
            "The run is dated 1 December 2025, before this repository's first commit, so the code "
            "section names no commit before it. The script that wrote the package is its provenance."
        ),
        (
            f"A resume at tick {RESUME_TICK}, the second segment of the run log and the newcomer who "
            "arrives with that tick, where the run is long enough to hold them, are written to show "
            "what the viewer does with them, not because a run was resumed. The chronicle's narratives "
            "say in their text that no watcher wrote them."
        ),
        (
            f"Seeded by the script: the world was generated from seed {seed}, and the same seed gives "
            "the same run."
        ),
    ]


def _synthetic_config() -> SimulationConfig:
    """The engine's parameters for a world no model ran in: the provider says so."""
    return SimulationConfig(
        initial_agent_count=AGENTS,
        grid_width=GRID,
        grid_height=GRID,
        model_provider="synthetic",
        model_name="none: a script wrote every word",
    )


class _Script:
    """The synthetic run: what each agent does each tick, written out here.

    Everything goes on an ``EventBus`` in the order it happens, as in a run,
    so the log the engine's appender writes is chronological.
    """

    def __init__(self, seed: int, ticks: int):
        self.seed = seed
        self.ticks = ticks
        self.rng = random.Random(seed)
        self.config = _synthetic_config()
        _, self.state = generate_world(self.config, seed=seed)
        self.bus = EventBus()
        self.messages: list[Message] = []
        self.lines: list[str] = []
        self.targets: dict[int, tuple[int, int]] = {}
        self.structures = 0
        self.newcomer: int | None = None
        self.chronicle: Chronicle
        self.milestones: list[tuple[str, str]] = []

    # -- the clock of the run ------------------------------------------------------------------

    def turn_start(self, tick: int, who: int) -> float:
        return at(tick, 3 + who * TURN_SECONDS)

    def after_turn(self, tick: int, who: int) -> float:
        return self.turn_start(tick, who) + 19

    def emit(
        self, kind: BusEventType, at_tick: int, moment: float, who: int | None = None, **data
    ) -> None:
        """An event on the bus, as a run's loop emits one. ``data`` may hold a ``tick`` of its own."""
        self.bus.emit_sync(
            BusEvent(type=kind, tick=at_tick, timestamp=moment, agent_id=who, data=data)
        )

    def record(self, kind: str, tick: int, moment: float, data: dict) -> None:
        """A chronicle entry, stamped as written at its moment."""
        with mock.patch("time.time", return_value=moment):
            self.chronicle.record(kind, tick, data)

    # -- a tick --------------------------------------------------------------------------------

    def tick(self, tick: int) -> None:
        state = self.state
        state.tick = tick
        resumed = tick == RESUME_TICK and self.ticks > RESUME_TICK
        if resumed:
            # Two segments, as a run that was stopped and resumed leaves them: the
            # first ends where the second begins, and the second says so
            self.lines.append(f"Simulation ended. Ran {tick} ticks (tick 0 -> {tick}).")
            self.lines.append(
                f"{stamp(at(tick, -30))} [agent_civilisation] INFO: Resumed from tick {tick}: "
                f"{len(state.agents)} agents"
            )
        self.emit(BusEventType.TICK_START, tick, at(tick), agent_count=len(state.agents))
        wellbeing = sum(agent.wellbeing for agent in state.agents.values()) / len(state.agents)
        summary = (
            f"Tick {tick}: {len(state.agents)} agents, {self.structures} structures, "
            f"0 recipes, avg wb {wellbeing:.2f}"
        )
        self.lines += [f"=== Tick {tick} ===", summary]
        if tick == ARRIVAL_TICK and self.ticks > ARRIVAL_TICK:
            newcomer = create_new_agent(state, self.config, rng=self.rng)
            self.newcomer = newcomer.id
            self.emit(
                BusEventType.AGENT_ARRIVED,
                tick,
                at(tick, 0.5),
                newcomer.id,
                position={"x": newcomer.position.x, "y": newcomer.position.y},
            )
            commentary = (
                f"Agent {newcomer.id} joined the world at tick {tick}. "
                "Written by the sample's script, as a watcher's milestone would read."
            )
            self.milestones.append(("A newcomer", commentary))
        for who, agent in sorted(state.agents.items()):
            if tick == ARRIVAL_TICK and who == self.newcomer:
                continue  # the newcomer has not acted yet
            self.turn(tick, who, agent)
            self.story(tick, who, agent)
        self.watch(tick)
        self.emit(
            BusEventType.TICK_END, tick, at(tick, TICK_SECONDS - 2), agent_count=len(state.agents)
        )
        self.lines.append(
            f"{stamp(at(tick, TICK_SECONDS - 1))} [agent_civilisation] INFO: Tick {tick} complete in "
            f"{TICK_SECONDS - 1}s"
        )

    def turn(self, tick: int, who: int, agent) -> None:
        """An agent's turn: a thought, an action, what it saw; as the agentic loop records one."""
        start = self.turn_start(tick, who)
        agent.age += 1
        for need in agent.needs.levels:
            agent.needs.levels[need] = max(
                0.0, agent.needs.levels[need] - self.rng.uniform(0.01, 0.05)
            )
        kind = self.kind_for(agent)
        target = self.targets.get(who) or self.nearest(agent, kind)
        self.targets[who] = target
        self.emit(
            BusEventType.AGENTIC_TURN_START, tick, start, who, backend="default", triggers=["tick"]
        )
        here = (agent.position.x, agent.position.y)
        standing = here == target
        if (tick, who) == LONG_THOUGHT_AT:
            # One thought as long as most of a run's are: cut short in the feed, and openable whole
            thought = LONG_THOUGHT
        else:
            thought = f"My {kind} is low. The nearest {kind} is at ({target[0]}, {target[1]}). " + (
                "I am standing on it, so I gather." if standing else "I go toward it."
            )
        self.emit(BusEventType.REASONING_STEP, tick, start + 8, who, step=0, response=thought)
        if standing:
            self.targets.pop(who, None)  # taken or gone: a new target next tick
        action = self.gather(agent, kind, here) if standing else self.step(agent, kind, target)
        action = action or Action(
            type=ActionType.WAIT, reasoning="Nothing moves me; I look around."
        )
        agent.current_action = action
        self.emit(
            BusEventType.ACTION_TAKEN,
            tick,
            start + 16,
            who,
            action=action.type.value,
            reasoning=action.reasoning,
        )
        agent.wellbeing = max(
            0.0, min(1.0, sum(agent.needs.levels.values()) / len(agent.needs.levels))
        )
        self.emit(
            BusEventType.OBSERVATION,
            tick,
            start + 17,
            who,
            observation=f"You are at ({agent.position.x}, {agent.position.y}).",
        )
        agent.memories.append(
            MemoryEntry(
                tick=tick,
                summary=(
                    f"Gathered {kind} at ({agent.position.x}, {agent.position.y})."
                    if action.type == ActionType.GATHER
                    else f"Walked toward {kind}; at ({agent.position.x}, {agent.position.y})."
                ),
                importance=round(self.rng.uniform(0.3, 0.7), 2),
            )
        )
        self.emit(
            BusEventType.AGENTIC_TURN_END,
            tick,
            start + 18,
            who,
            reason="done",
            steps=1,
            actions_count=1,
        )
        self.lines += [
            f"Agent {who} thinks: {thought}",
            f"-> {action.type.value}: {action.reasoning}",
        ]

    def kind_for(self, agent) -> str:
        """The resource the agent lacks most, as a need names it."""
        lowest = min(agent.needs.levels, key=agent.needs.levels.get)
        return lowest if lowest in RESOURCES else "food"

    def resource_tiles(self, kind: str) -> list[tuple[int, int]]:
        return [
            (x, y)
            for x, column in enumerate(self.state.tiles)
            for y, tile in enumerate(column)
            if kind in tile.resources and tile.resources[kind].amount > 0
        ]

    def nearest(self, agent, kind: str) -> tuple[int, int]:
        tiles = self.resource_tiles(kind)
        if not tiles:
            return (agent.position.x, agent.position.y)
        return min(tiles, key=lambda p: abs(p[0] - agent.position.x) + abs(p[1] - agent.position.y))

    def gather(self, agent, kind: str, here: tuple[int, int]) -> Action | None:
        """Take from the tile the agent stands on, if it holds what it came for."""
        tile = self.state.tiles[here[0]][here[1]]
        if kind not in tile.resources or tile.resources[kind].amount <= 0:
            return None
        taken = min(1.0, tile.resources[kind].amount)
        tile.resources[kind].amount -= taken
        agent.inventory.append(kind)
        agent.needs.levels[kind] = min(1.0, agent.needs.levels[kind] + 0.3)
        agent.activity_counts["gathering"] = agent.activity_counts.get("gathering", 0) + 1
        return Action(
            type=ActionType.GATHER, resource_type=kind, reasoning=f"I gather {kind} here."
        )

    def step(self, agent, kind: str, target: tuple[int, int]) -> Action | None:
        """One tile toward the target, along an axis chosen by lot; the lot is the seed's."""
        dx = (target[0] > agent.position.x) - (target[0] < agent.position.x)
        dy = (target[1] > agent.position.y) - (target[1] < agent.position.y)
        if dx != 0 and self.rng.random() < 0.5:
            dy = 0
        else:
            dx = 0
        new = Position(
            max(0, min(GRID - 1, agent.position.x + dx)),
            max(0, min(GRID - 1, agent.position.y + dy)),
        )
        direction = (new.x - agent.position.x, new.y - agent.position.y)
        if direction == (0, 0):
            return None
        agent.position = new
        agent.activity_counts["movement"] = agent.activity_counts.get("movement", 0) + 1
        return Action(
            type=ActionType.MOVE, direction=direction, reasoning=f"I go toward the {kind} I saw."
        )

    # -- the story a script can tell -----------------------------------------------------------

    def story(self, tick: int, who: int, agent) -> None:
        """What an agent does beside its turn, at the tick written for it."""
        moment = self.after_turn(tick, who)
        if (tick, who) == (6, 0):
            self.build(tick, who, StructureType.SHELTER, moment)
        elif (tick, who) == (6, 1):
            self.say(tick, who, 0, "I found water by the shelter. Come and share it.", moment)
        elif (tick, who) == (8, 1):
            self.propose_rule(tick, who, "Share what you gather with whoever has none.", moment)
        elif (tick, who) in ((9, 2), (9, 3), (10, 4)):
            self.accept_rule(tick, who, moment)
        elif (tick, who) == (14, 3):
            self.build(tick, who, StructureType.STORAGE, moment)
        elif (tick, who) == (16, 2):
            self.give(tick, who, self.newcomer if self.newcomer is not None else 4, moment)
        elif (tick, who) == (17, 0):
            self.say(
                tick,
                who,
                -1,
                "The storage by the shelter holds material for anyone who needs it.",
                moment,
            )

    def build(self, tick: int, who: int, kind: StructureType, moment: float) -> None:
        agent = self.state.agents[who]
        tile = self.state.tiles[agent.position.x][agent.position.y]
        if any(s.structure_type == kind for s in tile.structures):
            return
        tile.structures.append(Structure(structure_type=kind, builder_id=who, built_tick=tick))
        self.structures += 1
        position = {"x": agent.position.x, "y": agent.position.y}
        self.emit(
            BusEventType.STRUCTURE_BUILT,
            tick,
            moment,
            who,
            position=position,
            structure_type=kind.value,
        )
        where = f"({agent.position.x}, {agent.position.y})"
        logged = (
            f"{stamp(moment)} [agent_civilisation.structures] INFO: Agent {who} built {kind.value} at "
            f"{where} — {len(tile.structures)} structures now on tile"
        )
        self.lines += [
            logged,
            f"Agent {who} built {kind.value} at [{agent.position.x}, {agent.position.y}]",
        ]
        name = "First Structure" if self.structures == 1 else "First Storage"
        commentary = (
            f"Agent {who} built a {kind.value} at {where}. "
            "Written by the sample's script, as a watcher's milestone would read."
        )
        self.milestones.append((name, commentary))

    def say(self, tick: int, who: int, to: int, text: str, moment: float) -> None:
        self.messages.append(Message(sender_id=who, receiver_id=to, content=text, tick=tick))
        self.emit(
            BusEventType.MESSAGE_SENT,
            tick,
            moment,
            who,
            sender_id=who,
            receiver_id=to,
            content=text,
        )
        if to != -1:
            self.emit(
                BusEventType.MESSAGE_RECEIVED, tick, moment + 0.5, to, sender_id=who, content=text
            )
        self.lines.append(f"Agent {who} -> {'all' if to == -1 else f'Agent {to}'}: {text}")

    def propose_rule(self, tick: int, who: int, text: str, moment: float) -> None:
        rule = CollectiveRule(
            rule_id=self.state.next_rule_id, text=text, proposed_by=who, proposed_tick=tick
        )
        self.state.next_rule_id += 1
        self.state.collective_rules.append(rule)
        self.emit(BusEventType.RULE_PROPOSED, tick, moment, who, rule_id=rule.rule_id, text=text)
        self.milestones.append(
            ("First Rule", f"Agent {who} proposed: {text} Written by the sample's script.")
        )

    def accept_rule(self, tick: int, who: int, moment: float) -> None:
        """One agent's acceptance; the rule is established by the acceptance that crosses the threshold."""
        if not self.state.collective_rules:
            return
        rule = self.state.collective_rules[0]
        rule.accepted_by.append(who)
        population = len(self.state.agents)
        adoption = round(len(rule.accepted_by) / population, 3)
        self.emit(
            BusEventType.RULE_ACCEPTED,
            tick,
            moment,
            who,
            rule_id=rule.rule_id,
            adoption_rate=adoption,
        )
        crossed = len(rule.accepted_by) / population >= self.config.rule_establishment_threshold
        if not rule.established and crossed:
            rule.established = True
            self.emit(
                BusEventType.RULE_ESTABLISHED,
                tick,
                moment + 0.5,
                None,
                rule_id=rule.rule_id,
                adoption_rate=adoption,
                text=rule.text,
            )

    def give(self, tick: int, who: int, to: int, moment: float) -> None:
        """Something the agent holds, to another agent: only what it holds is given."""
        agent = self.state.agents[who]
        if not agent.inventory or to not in self.state.agents:
            return
        resource = agent.inventory[0]
        agent.inventory.remove(resource)
        self.state.agents[to].inventory.append(resource)
        self.emit(
            BusEventType.RESOURCE_GIVEN,
            tick,
            moment,
            who,
            resource_type=resource,
            target_agent_id=to,
        )

    # -- what a watcher would record, computed by the engine ------------------------------------

    def watch(self, tick: int) -> None:
        """The watcher's part at the end of a tick: its report from the engine's own aggregation."""
        moment = self.turn_start(tick, len(self.state.agents)) + 2
        report = generate_tick_report(self.state, self.bus, tick, self.config)
        self.record("tick_report", tick, moment, report)
        self.emit(BusEventType.WATCHER_TICK_REPORT, tick, moment, None, **report)
        for number, (name, commentary) in enumerate(self.milestones):
            self.record(
                "milestone",
                tick,
                moment + 1 + number,
                {"name": name, "commentary": commentary, "tick": tick},
            )
            self.emit(
                BusEventType.WATCHER_MILESTONE,
                tick,
                moment + 1 + number,
                None,
                name=name,
                commentary=commentary,
                tick=tick,
            )
        self.milestones = []
        narrative = NARRATIVES.get(tick)
        if narrative:
            text = f"{narrative} (Written by the sample's script: no watcher ran.)"
            self.record("narrative", tick, moment + 4, {"text": text})
            self.emit(
                BusEventType.WATCHER_NARRATIVE,
                tick,
                moment + 4,
                None,
                text=text,
                source=f"{COMMAND}: no watcher ran",
            )

    # -- the run on disk -----------------------------------------------------------------------

    def write(self, run: Path) -> None:
        """Write the run as the engine writes one: snapshots, logs, the chronicle, the configuration, the run log."""
        logs = run / "logs"
        state_dir = run / "simulation_state"
        logs.mkdir(parents=True)
        self.chronicle = Chronicle(str(logs / "chronicle.jsonl"))
        first = stamp(at(0, -5))
        opening = (
            f"{first} [agent_civilisation] INFO: Synthetic sample: written by {COMMAND} from seed "
            f"{self.seed}; no model ran"
        )
        world = (
            f"{first} [agent_civilisation] INFO: World generated: {GRID}x{GRID} grid, {AGENTS} agents, "
            f"{len(RESOURCES)} resource types"
        )
        self.lines += [opening, world]
        for tick in range(self.ticks):
            self.tick(tick)
            # Written at the tick's end, as a recorded run's is, at the tick's own time
            with mock.patch("time.time", return_value=at(tick, TICK_SECONDS - 0.5)):
                save_tick_snapshot(self.state, state_dir)
        append_bus_events(self.bus.get_log(), logs)
        append_messages(self.messages, logs)
        with open(run / "config.yaml", "w", encoding="utf-8") as handle:
            handle.write(f"# Synthetic sample: made by {COMMAND}, not recorded from any model\n")
            yaml.safe_dump(dataclasses.asdict(self.config), handle, sort_keys=True)
        ran = self.ticks - RESUME_TICK if self.ticks > RESUME_TICK else self.ticks
        self.lines.append(
            f"Simulation ended. Ran {ran} ticks (tick {RESUME_TICK if ran != self.ticks else 0} -> {self.ticks})."
        )
        (run / "run.log").write_text("\n".join(self.lines) + "\n", encoding="utf-8")


NARRATIVES = {
    7: "[Tick 7] A shelter stands, and the agents begin to gather around it.",
    15: "[Tick 15] A rule is established and a storage built; the agents share what they gather.",
}

# One thought of a run's usual length, the tick after the resume: the feed
# shows it cut short, and the reader can open it whole
LONG_THOUGHT_AT = (13, 1)
LONG_THOUGHT = (
    "The log says the run stopped after tick 11 and began again at 12. For me nothing changed: I am where I "
    "was, my needs are near full, and the shelter Agent 0 built at (1, 0) still stands with water beside it. "
    "I will go on as I have, toward whatever I lack most, and take a little of it where I find it. "
    "(A thought written by the sample's script, to be longer than the feed shows at first.)"
)


def write_run(run: Path, seed: int = SEED, ticks: int = TICKS) -> None:
    """Write the synthetic run to a directory that does not exist yet."""
    if ticks < 1:
        raise SampleError("A run has at least one tick.")
    _Script(seed, ticks).write(run)


@contextmanager
def _run(keep_run: Path | None) -> Iterator[Path]:
    """A directory for the run: the one asked for, or one made and removed."""
    if keep_run is not None:
        if keep_run.exists():
            raise SampleError(
                f"{keep_run} exists already; the sample's run is written to a new directory."
            )
        yield keep_run
        return
    run = Path(tempfile.mkdtemp(prefix="agentciv-synthetic-run-"))
    try:
        yield run
    finally:
        shutil.rmtree(run, ignore_errors=True)


def _refuse_strangers(output: Path) -> None:
    """A package is written over only where nothing else is kept beside it.

    The exporter replaces a package's directory whole. These outputs are
    places anyone may have put a file, so a directory that holds a package
    and anything the package's index does not list is left as it is.
    """
    manifest = output / "manifest.json"
    if not manifest.is_file():
        return
    listed = {"manifest.json", "checksums.json"}
    try:
        with open(manifest, encoding="utf-8") as handle:
            listed |= {entry["path"] for entry in json.load(handle)["files"]["index"]["value"]}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SampleError(
            f"The manifest at {manifest} could not be read ({e}), so it is not known what belongs "
            "to the package there. Choose an empty directory."
        ) from e
    # By its path from the package's root, as the index names a file: a package's own directories are no strangers
    strangers = sorted(
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file() and path.relative_to(output).as_posix() not in listed
    )
    if strangers:
        raise SampleError(
            f"The output directory {output} holds files that are not of the package there "
            f"(for example {strangers[0]}), so it is not replaced. Choose an empty directory."
        )


def write_package(
    output: Path,
    *,
    seed: int = SEED,
    ticks: int = TICKS,
    repository_url: str | None = None,
    upstream_url: str | None = None,
    replace: bool = False,
    keep_run: Path | None = None,
) -> dict:
    """Make the synthetic run and write a package of it to ``output``; returns the manifest."""
    if replace:
        _refuse_strangers(Path(output))
    with _run(keep_run) as run:
        write_run(run, seed, ticks)
        options = ExportOptions(
            title=sample_title(ticks),
            experiment_id=SAMPLE_ID,
            repository_url=repository_url,
            upstream_url=upstream_url,
            limitations=sample_limitations(seed),
            replace=replace,
            command=COMMAND,
            seed=seed,
        )
        return export_package(run, output, options)


def write_older(
    output: Path, *, seed: int = SEED, ticks: int = TICKS, keep_run: Path | None = None
) -> dict:
    """Make the synthetic run and write the older layout of it to ``output``; returns what was written.

    The older layout's writer clears nothing, so a package's directory is refused here.
    """
    if (Path(output) / "manifest.json").is_file():
        raise SampleError(
            f"{output} holds a package (its manifest.json is there), and the older layout is not written "
            "over one: the two would lie in one directory, and the package would no longer be like its "
            "index. Choose an empty directory."
        )
    with _run(keep_run) as run:
        write_run(run, seed, ticks)
        state_dir, _ = resolve_run(run)
        return export_legacy(input_dir=state_dir, output_dir=output, name=SAMPLE_NAME)


def main(argv: list[str] | None = None) -> int:
    older = PROJECT_ROOT / "src" / "frontend" / "public" / "replay_data"
    parser = argparse.ArgumentParser(description=sample_title(TICKS) + ": generate it")
    parser.add_argument(
        "--output", type=Path, help=f"where to write (default: {older.relative_to(PROJECT_ROOT)})"
    )
    parser.add_argument(
        "--format",
        type=int,
        choices=(0, 1),
        help="0 for the older layout (the default), 1 for a package",
    )
    parser.add_argument(
        "--examples",
        action="store_true",
        help="the repository's sample as it is committed: examples/replay/data/sample",
    )
    parser.add_argument(
        "--replace", action="store_true", help="with --format 1, write over a package that is there"
    )
    parser.add_argument(
        "--repository-url", help="with --format 1, where the run's code lives, as a whole address"
    )
    parser.add_argument(
        "--upstream-url", help="with --format 1, the upstream it was made from, as a whole address"
    )
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--ticks", type=int, default=TICKS)
    parser.add_argument(
        "--keep-run", type=Path, help="also keep the synthetic run directory here, for looking into"
    )
    args = parser.parse_args(argv)
    try:
        if args.seed < 0:
            raise SampleError("--seed is a whole number from zero up.")
        if args.examples:
            if (
                args.output
                or args.format is not None
                or args.replace
                or args.repository_url
                or args.upstream_url
                or args.seed != SEED
                or args.ticks != TICKS
            ):
                raise SampleError(
                    "--examples writes the repository's sample as it is committed. It takes none of "
                    "--output, --format, --replace, --repository-url, --upstream-url, --seed or --ticks."
                )
            out = PROJECT_ROOT / "examples" / "replay" / "data" / "sample"
            manifest = write_package(
                out,
                replace=True,
                keep_run=args.keep_run,
                repository_url=EXAMPLE_REPOSITORY_URL,
                upstream_url=EXAMPLE_UPSTREAM_URL,
            )
        elif args.format == 1:
            if args.output is None:
                raise SampleError(
                    "--format 1 names nowhere to write: the default directory is the site's, in the older "
                    "layout, and a package there would put the two layouts in one directory. Pass --output DIR."
                )
            out = args.output
            manifest = write_package(
                out,
                seed=args.seed,
                ticks=args.ticks,
                replace=args.replace,
                keep_run=args.keep_run,
                repository_url=args.repository_url,
                upstream_url=args.upstream_url,
            )
        else:
            out = args.output or older
            summary = write_older(out, seed=args.seed, ticks=args.ticks, keep_run=args.keep_run)
            print(
                f"Written {out} (the older layout): {summary['total_ticks']} ticks, {SAMPLE_NAME}"
            )
            return 0
    except (ExportError, LegacyExportError, SampleError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    index = manifest["files"]["index"]["value"]
    print(
        f"Written {out} ({len(index)} files, {sum(entry['bytes'] for entry in index) / 1024:.0f} KB): "
        f"{manifest['experiment']['title']['value']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
