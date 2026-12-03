# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Tier A: a scenario file run in the simulator, its checks judged by `mhfu.scenario`.

    result = run_file("scenarios/probe.toml", root=Path("."))     # raises SimRefused if tier A
    sys.exit(result.exit_code)                                    # cannot run the file

`mhfu.scenario.tiers.sim_problems` says what the simulator cannot run; what it can is the mods,
the spawned monsters, the player's cells, the log and what the mods write to memory. Time is
exact and the run is deterministic, so `repeat` runs once.
"""

import hashlib
import math
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any

from mhfu import addresses
from mhfu.scenario import (
    Expression,
    GuardTrip,
    Result,
    Sample,
    Scenario,
    Scope,
    compute_metrics,
    evaluate,
    load,
    metric_scope,
    run_verdict,
)
from mhfu.scenario.model import Step
from mhfu.scenario.result import (
    BuildRef,
    ClockRef,
    EmulatorRef,
    GuardReport,
    ScenarioRef,
    StartRef,
)
from mhfu.scenario.tiers import sim_problems
from mhfu.structs import BigMonster, Entity, Game, Player, Screen

from mhfu_sim.world import SimCrash, SimError, World

PLAYER_HEALTH = 100
"""The simulated hunter's health, and what `player.health = "max"` sets."""
SUMMON_DISTANCE = 600.0
"""Where a `summon` step puts a monster: the live rig's default."""
FAULTS = ("exec entry not original", "compile FAILED")
"""Log lines that make a run an `error` (guard G4)."""
UNREADABLE = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError)
"""What reading an expression raises when a value is not there; the sample holds None."""
SCREENS = {"village": Screen.VILLAGE, "quest": Screen.IN_AREA}
"""The screen each `start.until` runs on."""


class SimRefused(ValueError):
    """A scenario tier A cannot run; the message lists `sim_problems`."""


@dataclass
class _Run:
    """One run's world and what the scenario bound to it."""

    scenario: Scenario
    world: World
    monsters: dict[str, BigMonster] = field(default_factory=dict)
    trips: list[GuardTrip] = field(default_factory=list)

    @property
    def game(self) -> Game:
        return Game(self.world.memory)

    @property
    def player(self) -> Player:
        return self.game.player

    def trip(self, guard: str, reason: str) -> None:
        if guard not in (trip.guard for trip in self.trips):
            self.trips.append(GuardTrip(guard, reason))

    def scope(self, now: float, metrics: Mapping[str, Any] | None = None) -> Scope:
        metric = None if metrics is None else metric_scope(metrics)
        return Scope(self.world.memory, now, self.monsters, None, metric)


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _place(entity: Entity, east: float, north: float) -> None:
    height = entity.position[1]
    entity.position = entity.translation = (east, height, north)


def _bearing(player: Player, bearing: float | None) -> float:
    return player.facing if bearing is None else math.radians(bearing)


def _summon(run: _Run, label: str, distance: float | None, bearing: float | None) -> None:
    player_east, _, player_north = run.player.position
    angle = _bearing(run.player, bearing)
    reach = SUMMON_DISTANCE if distance is None else distance
    _place(
        run.monsters[label],
        player_east + reach * math.sin(angle),
        player_north + reach * math.cos(angle),
    )


def _face(player: Player, degrees: float) -> None:
    rotation = list(player.rotation)
    rotation[8], rotation[10] = math.sin(math.radians(degrees)), math.cos(math.radians(degrees))
    player.rotation = tuple(rotation)


def _setup_player(run: _Run) -> None:
    config = run.scenario.player
    player = run.player
    player.vtable = addresses.PLAYER_QUEST_VTABLE
    health = PLAYER_HEALTH if config.health in (None, "max") else int(config.health or 0)
    player.health = player.max_hp = health
    if config.position is not None:
        _place(player, *config.position)
    if config.facing is not None:
        _face(player, config.facing)
    if config.weapon is not None:
        run.game.weapon_drawn = int(config.weapon == "drawn")


def _setup_monsters(run: _Run) -> None:
    for monster in run.scenario.monster:
        entity = run.world.spawn(monster.species)
        run.monsters[monster.label] = BigMonster(run.world.memory, entity.base)
        if monster.summon is not None:
            _summon(run, monster.label, monster.summon.distance, monster.summon.bearing)


def _first_label(scenario: Scenario, args: list[Any]) -> str:
    return args[0] if args else scenario.monster[0].label


def _teleport(run: _Run, args: list[Any]) -> None:
    _place(run.player, float(args[0]), float(args[1]))


def _summon_step(run: _Run, args: list[Any]) -> None:
    _summon(run, _first_label(run.scenario, args), None, None)


def _nothing(_run: _Run, _args: list[Any]) -> None:
    """`hold` and `speed`: the simulator has no AI to hold and no clock rate to change."""


ACTIONS: dict[str, Callable[[_Run, list[Any]], None]] = {
    "teleport": _teleport,
    "summon": _summon_step,
    "hold": _nothing,
    "speed": _nothing,
}
"""The `rig` actions by name: the ones in `tiers.SIM_ACTIONS`."""


def _play(run: _Run, step: Step) -> None:
    if step.rig is not None:
        ACTIONS[step.rig](run, step.args)
        return
    target, _, name = (step.write or "").partition(".")
    setattr(run.player if target == "player" else run.monsters[target], name, step.value)


def _step_times(step: Step, seconds: float) -> list[float]:
    if step.at is not None:
        return [step.at]
    every = step.every or seconds
    last = seconds if step.until is None else step.until
    return [round(every * index, 9) for index in range(1, int(last / every + 1e-9) + 1)]


def _timeline(scenario: Scenario) -> list[tuple[float, int, int]]:
    """(time, 0 for a step or 1 for a sample, index) in the order they happen."""
    seconds, rate = scenario.run.seconds, scenario.run.sample_hz
    events = [
        (moment, 1, index)
        for index, moment in enumerate(
            round(count / rate, 9) for count in range(int(seconds * rate + 1e-9) + 1)
        )
    ]
    for index, step in enumerate(scenario.step):
        events += [(moment, 0, index) for moment in _step_times(step, seconds)]
    return sorted(events)


def _read(expression: Expression, scope: Scope) -> Any:
    try:
        return expression.evaluate(scope)
    except UNREADABLE:
        return None


def _watch(run: _Run, start_area: int) -> None:
    if run.player.health == 0:
        run.trip("G1", "the player's health reached 0")
    if run.scenario.run.area == "start" and run.game.area_index != start_area:
        run.trip("G2", f"area_index left {start_area}")


def _sample(run: _Run, expressions: Mapping[str, Expression], now: float) -> Sample:
    scope = run.scope(now)
    return Sample(now, {text: _read(expression, scope) for text, expression in expressions.items()})


def _changes(samples: list[Sample], text: str) -> int:
    values = [sample.values[text] for sample in samples if sample.values.get(text) is not None]
    return sum(old != new for old, new in zip(values, values[1:], strict=False))


def _counts(scenario: Scenario, log: list[str], samples: list[Sample]) -> dict[str, int | None]:
    return {
        source.key: (
            sum(re.search(source.log or "", line) is not None for line in log)
            if source.kind == "log"
            else _changes(samples, source.changes or "")
        )
        for source in scenario.sources()
    }


def _drive(run: _Run) -> list[Sample]:
    """Advance the world through the timeline: steps, then the sample at the same instant."""
    scenario = run.scenario
    expressions = {text: Expression(text, scenario.context()) for text in scenario.sampled()}
    start_area, samples, elapsed = run.game.area_index, [], 0
    try:
        for moment, kind, index in _timeline(scenario):
            target = round(moment * 1000)
            run.world.advance((target - elapsed) / 1000)
            elapsed = target
            if kind == 0:
                _play(run, scenario.step[index])
            else:
                samples.append(_sample(run, expressions, moment))
                _watch(run, start_area)
    except (SimError, SimCrash) as error:
        run.trip("G4", f"{type(error).__name__}: {error}")
    return samples


def _stage(scenario: Scenario, root: Path, folder: Path) -> list[Path]:
    """The build's mods in `folder` and its libraries in `folder/lib`, as on the stick."""
    (folder / "lib").mkdir()
    for library in scenario.build.libs:
        shutil.copy(root / library, folder / "lib" / Path(library).name)
    staged = []
    for mod in scenario.build.mods:
        staged.append(Path(shutil.copy(root / mod, folder / Path(mod).name)))
    return staged


def _build_ref(scenario: Scenario, root: Path) -> BuildRef:
    paths = [*scenario.build.mods, *scenario.build.libs]
    return BuildRef(
        manifest={path: _file_hash(root / path) for path in paths},
        modules={name: version(name) for name in ("mhfu", "mhfu-sim")},
    )


def _simulate(scenario: Scenario, root: Path) -> tuple[_Run, list[Sample]]:
    run = _Run(scenario, World())
    run.world.screen = SCREENS[scenario.start.until]
    _setup_player(run)
    _setup_monsters(run)
    with tempfile.TemporaryDirectory() as folder:
        for mod in _stage(scenario, root, Path(folder)):
            try:
                if not run.world.load(mod):
                    run.trip("G4", f"{mod.name} did not load")
            except (SimError, SimCrash) as error:
                run.trip("G4", f"{mod.name}: {type(error).__name__}: {error}")
    samples = _drive(run) if not run.trips else []
    return run, samples


def run_file(path: str | Path, *, root: Path | None = None) -> Result:
    """Run the scenario at `path` in a `World`; build paths are relative to `root` (default: the
    working directory). SimRefused when tier A cannot run it, ScenarioError when it is not one."""
    path, root = Path(path), root or Path.cwd()
    scenario = load(path)
    reasons = sim_problems(scenario)
    if reasons:
        raise SimRefused(f"{path} needs a game, not the simulator:\n" + "\n".join(reasons))
    began = time.perf_counter()
    run, samples = _simulate(scenario, root)
    log = run.world.log
    counts = _counts(scenario, log, samples)
    metrics = compute_metrics(scenario, samples, counts)
    expressions = {
        text: Expression(text, scenario.context(at_end=True)) for text in scenario.at_end()
    }
    scope = run.scope(scenario.run.seconds, metrics)
    final = {text: _read(expression, scope) for text, expression in expressions.items()}
    checks = evaluate(scenario, samples, counts, final)
    for line in log:
        if any(fault in line for fault in FAULTS):
            run.trip("G4", line)
    return Result(
        scenario=ScenarioRef(str(path), _file_hash(path), scenario.name),
        build=_build_ref(scenario, root),
        emulator=EmulatorRef("sim"),
        save_sha256="",
        start=StartRef("cold", "", 0.0),
        clock=ClockRef(scenario.run.seconds, time.perf_counter() - began, scenario.run.speed),
        verdict=run_verdict(checks, run.trips),
        guards=[GuardReport(trip.guard, trip.reason) for trip in run.trips],
        checks=checks,
        metrics=metrics,
        counts=counts,
        log=log,
    )
