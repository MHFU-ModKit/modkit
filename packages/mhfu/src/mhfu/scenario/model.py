# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A scenario file: what goes on the stick, how the run starts, what is set up, what is
sampled and what must hold (`scenarios/*.toml`).

    scenario = model.load("scenarios/example.toml")     # checked: raises ScenarioError
    scenario.sampled()                                  # every expression the sampler evaluates
    model.dumps(scenario)                               # the normal form; load -> dumps is stable

`load` and `loads` check structure and then every name offline (`problems`): expression names
against the views, species against SPECIES_IDS, keys against addresses.toml, step actions against
`names.ACTIONS`. Nothing here touches a game or an emulator; the runner reads it.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import tomli_w

from mhfu import addresses, codec
from mhfu.scenario import expr, names
from mhfu.structs import species_id

__all__ = [
    "SAMPLE",
    "SCHEMA",
    "STEP",
    "Build",
    "Control",
    "Expect",
    "Metric",
    "Monster",
    "Player",
    "Record",
    "Rng",
    "Run",
    "Scenario",
    "ScenarioError",
    "Source",
    "Start",
    "Step",
    "Summon",
    "dumps",
    "load",
    "loads",
    "problems",
]

SCHEMA = 1
STEP, SAMPLE = 0, 1
"""The kinds of a timeline entry; at one instant the steps come before the sample."""
_NAME = re.compile(r"[a-z0-9][a-z0-9_]*\Z")
_PASS = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)\Z")


class ScenarioError(ValueError):
    """A file that is no scenario, or one whose names do not resolve."""


@dataclass(frozen=True)
class Build:
    """What goes on the stick; the cache key covers every byte of it."""

    prx: str = "checkout"
    """"checkout", "none" (the game alone) or a path."""
    mods: list[str] = field(default_factory=list)
    libs: list[str] = field(default_factory=list)
    ports: list[str] = field(default_factory=list)
    """Port manifests, each built and placed with the port runtime, the bridge and a rider mod
    that defines the port."""
    replaces: list[str] = field(default_factory=list)
    """Who those ports, and a `--port`, take the place of: species names or numbers."""
    brains: list[str] = field(default_factory=list)
    bridge: bool = False
    port_assets: list[str] = field(default_factory=list)
    """Port manifests built and placed with the runtime alone, for a mod of `mods` that defines
    the port itself: a rider would replace its `port.define`."""
    native_mods: list[str] = field(default_factory=list)
    """Mods staged only when the run has no `--port`: what puts the native host where a port would
    ride (a `[[monster]]` with `port = true`)."""


@dataclass(frozen=True)
class Start:
    """The prefix a cached state holds; the keys of `mhfu go-on-quest`."""

    board: Literal["elder", "hall"] = "elder"
    rank: int = 0
    quest: str = ""
    until: Literal["village", "quest"] = "quest"
    language: str = "english"
    state: str | None = None
    """An existing state instead of the keys above; `prx = "none"` only."""
    point: str | None = None
    """A point of the document `[player] map` names: once the quest is reached, the hunter is taken
    there and the start is cached from it."""


@dataclass(frozen=True)
class Player:
    """Applied after the start, every run."""

    health: int | Literal["max"] | None = None
    pin: list[Literal["health", "clock", "sharpness"]] = field(default_factory=list)
    cull_small: bool = False
    position: list[float] | None = None
    """x, z, onto the floor; or `point` of the map document in `map_dir`."""
    point: str | None = None
    map_dir: str | None = field(default=None, metadata={"key": "map"})
    facing: float | None = None
    weapon: Literal["sheathed", "drawn"] | None = None


@dataclass(frozen=True)
class Summon:
    """One write (`Rig.summon`); there is no per-tick monster pin."""

    distance: float | None = None
    bearing: float | None = None


@dataclass(frozen=True)
class Monster:
    """A big monster expressions name by `label`; the quest or a port must load its species."""

    label: str
    species: str
    summon: Summon | None = None
    hold: bool = False
    port: bool = False
    """A port rides this one: the build's (`ports` or `port_assets`, one), else the one the run is
    given (`--port`); without a port `species` is the native host that stands in for it. At most
    one."""


@dataclass(frozen=True)
class Rng:
    """A seed written after the start."""

    seed: int


@dataclass(frozen=True)
class Run:
    """How long and how fast a run goes, how often it samples, and what it tolerates."""

    seconds: float = 60.0
    """Emulated."""
    speed: int | Literal["fast"] = 100
    """Percent of real time."""
    sample_hz: float = 5.0
    lockstep: bool = False
    """Frame by frame from the start's state loaded with the CPU stopped, setup included, so two
    runs sample alike; no `player.point` or `goto` step, which run the game themselves."""
    repeat: int = 1
    pass_rule: str = field(default="all", metadata={"key": "pass"})
    """"all", or "k/n" with n equal to `repeat`."""
    cold: bool = False
    death: Literal["invalid", "allowed"] = "invalid"
    area: Literal["start", "free"] = "start"


@dataclass(frozen=True)
class Record:
    """What a run keeps: screenshots, films and rewind checkpoints."""

    shots_every: float = 1.0
    shots_keep: int = 10
    film: list[list[float]] = field(default_factory=list)
    """`[t0, t1]` windows filmed every run."""
    checkpoints: float = 0.0
    """Seconds between rewind checkpoints; 0 is off."""
    series: list[str] = field(default_factory=list)
    """Expressions written to `series.jsonl` at every sample."""
    census: str | None = None
    """A monster label: its hit census (`mhfu_live.hits`) is written to `census.json`, and its
    hits on the hunter count for a `hits` source."""


@dataclass(frozen=True)
class Step:
    """One action at `at` emulated seconds, or every `every` until `until`."""

    at: float | None = None
    every: float | None = None
    until: float | None = None
    rig: str | None = None
    args: list[Any] = field(default_factory=list)
    press: str | None = None
    frames: int | None = None
    write: str | None = None
    value: int | float | None = None

    def times(self, seconds: float) -> list[float]:
        """The emulated seconds this step fires at in a run of `seconds`."""
        if self.at is not None:
            return [self.at]
        every = self.every or seconds
        last = seconds if self.until is None else self.until
        return [round(every * index, 9) for index in range(1, int(last / every + 1e-9) + 1)]


@dataclass(frozen=True)
class Source:
    """What a count counts: exactly one of the event sources."""

    log: str | None = None
    """A regex over the new lines of framework.log."""
    executes: str | None = None
    """An addresses.toml key or an address."""
    writes: str | None = None
    """`label.field`, `player.field`."""
    monster_events: str | None = None
    """A MONSTER_EVENT_KIND name, of the monster `label`; needs `bridge`."""
    label: str | None = None
    hits: Literal["hunter"] | None = None
    changes: str | None = None
    """An expression; counts the samples where it changes."""

    @property
    def kind(self) -> str:
        """The source kind this sets; "" when it sets none or several."""
        kinds = [kind for kind in names.SOURCE_KINDS if getattr(self, kind) is not None]
        return kinds[0] if len(kinds) == 1 else ""

    @property
    def key(self) -> str:
        """The name the runner reports this source's count under; "" for no single source."""
        if not self.kind:
            return ""
        detail = [getattr(self, self.kind), self.label if self.kind == "monster_events" else None]
        return ":".join([self.kind, *(str(part) for part in detail if part is not None)])


@dataclass(frozen=True, kw_only=True)
class Control(Source):
    """A count that shows the instrument could fire: at least `minimum` of the source."""

    minimum: int = field(metadata={"key": "min"})


@dataclass(frozen=True)
class Metric:
    """A number the run reports; exactly one of `value`, `first_true` and `count`."""

    name: str
    value: str | None = None
    first_true: str | None = None
    count: Source | None = None

    @property
    def kind(self) -> Literal["value", "number"]:
        return "value" if self.value is not None else "number"


@dataclass(frozen=True)
class Expect:
    """A check; exactly one of the six kinds, with that kind's modifiers."""

    name: str
    always: str | None = None
    never: str | None = None
    eventually: str | None = None
    holds: str | None = None
    at_end: str | None = None
    count: Source | None = None
    within: float | None = None
    for_seconds: float | None = field(default=None, metadata={"key": "for"})
    after: float | None = None
    before: float | None = None
    minimum: int | None = field(default=None, metadata={"key": "min"})
    maximum: int | None = field(default=None, metadata={"key": "max"})
    control: Control | None = None

    @property
    def kind(self) -> str:
        """The check kind this sets; "" when it sets none or several."""
        kinds = [kind for kind in names.CHECK_KINDS if getattr(self, kind) is not None]
        return kinds[0] if len(kinds) == 1 else ""

    @property
    def expression(self) -> str | None:
        """The sampled expression of an expression kind; None for a count."""
        value = getattr(self, self.kind, None) if self.kind else None
        return value if isinstance(value, str) else None


@dataclass(frozen=True)
class Scenario:
    """A scenario file: build, start, setup, steps, metrics and checks."""

    schema: int
    name: str
    doc: str = ""
    suites: list[Literal["smoke"]] = field(default_factory=list)
    build: Build = field(default_factory=Build)
    start: Start = field(default_factory=Start)
    player: Player = field(default_factory=Player)
    monster: list[Monster] = field(default_factory=list)
    rng: Rng | None = None
    run: Run = field(default_factory=Run)
    record: Record = field(default_factory=Record)
    step: list[Step] = field(default_factory=list)
    metric: list[Metric] = field(default_factory=list)
    expect: list[Expect] = field(default_factory=list)

    @property
    def labels(self) -> frozenset[str]:
        return frozenset(monster.label for monster in self.monster)

    @property
    def has_framework(self) -> bool:
        return self.build.prx != "none"

    @property
    def port_label(self) -> str | None:
        """The label of the `port = true` monster, if any."""
        return next((monster.label for monster in self.monster if monster.port), None)

    @property
    def takes_port(self) -> bool:
        """Whether a run may be given `--port`: a `port = true` monster the build has none for."""
        return self.port_label is not None and not (self.build.ports or self.build.port_assets)

    def context(self, *, at_end: bool = False) -> expr.Context:
        """The names an expression of this scenario may use."""
        metrics = tuple((item.name, item.kind) for item in self.metric) if at_end else None
        return expr.Context(self.labels, self.has_framework, metrics)

    def timeline(self) -> list[tuple[float, int, int]]:
        """(time, STEP or SAMPLE, index of the step or sample) in the order they happen."""
        seconds, rate = self.run.seconds, self.run.sample_hz
        samples = (round(count / rate, 9) for count in range(int(seconds * rate + 1e-9) + 1))
        events = [(moment, SAMPLE, index) for index, moment in enumerate(samples)]
        for index, step in enumerate(self.step):
            events += [(moment, STEP, index) for moment in step.times(seconds)]
        return sorted(events)

    def sampled(self) -> list[str]:
        """Every expression text the sampler evaluates each sample, once, in file order.

        The at_end expressions are evaluated once, after the metrics; they are `at_end`.
        """
        texts = [
            *(item.value for item in self.metric),
            *(item.first_true for item in self.metric),
            *(item.expression for item in self.expect if item.kind != "at_end"),
            *(source.changes for source in self.sources()),
            *self.record.series,
        ]
        return list(dict.fromkeys(text for text in texts if text is not None))

    def at_end(self) -> list[str]:
        """The expressions of the `at_end` checks."""
        return list(dict.fromkeys(item.at_end for item in self.expect if item.at_end is not None))

    def sources(self) -> list[Source]:
        """Every event source the scenario counts, controls included, once."""
        found: list[Source] = [item.count for item in self.metric if item.count is not None]
        found += [item.count for item in self.expect if item.count is not None]
        found += [item.control for item in self.expect if item.control is not None]
        return list(dict.fromkeys(found))


def problems(scenario: Scenario) -> list[str]:
    """Every reason `scenario` is wrong, offline; empty when it passes."""
    found: list[str] = []
    _header(scenario, found)
    _start(scenario, found)
    _setup(scenario, found)
    _run(scenario, found)
    _record(scenario, found)
    _steps(scenario, found)
    _metrics(scenario, found)
    _expects(scenario, found)
    _sources(scenario, found)
    return found


def _header(scenario: Scenario, found: list[str]) -> None:
    if scenario.schema != SCHEMA:
        found.append(f"schema {scenario.schema}: this reader knows {SCHEMA}")
    if not _NAME.match(scenario.name):
        found.append(f"name {scenario.name!r}: lower case letters, digits and _ only")
    if not scenario.build.prx.strip():
        found.append('build.prx: "checkout", "none" or a path')
    for manifest in sorted(set(scenario.build.ports) & set(scenario.build.port_assets)):
        found.append(f"build: {manifest} in ports and in port_assets: with a rider or without")
    if not scenario.expect:
        found.append("no [[expect]]: a run that checks nothing measures nothing")


def _start(scenario: Scenario, found: list[str]) -> None:
    start = scenario.start
    if start.rank < 0:
        found.append("start.rank is not negative")
    if start.state is not None and scenario.has_framework:
        found.append('start.state is a framework-free state: it needs build.prx = "none"')
    if start.point is not None:
        if scenario.player.map_dir is None:
            found.append("start.point names a point of a map document: set player.map")
        if start.until != "quest" or start.state is not None:
            found.append('start.point goes with until = "quest" and no start.state')
    if start.state is None and start.until == "quest" and not start.quest:
        found.append('start.quest names the quest (until = "quest")')


def _setup(scenario: Scenario, found: list[str]) -> None:
    player = scenario.player
    if player.position is not None and len(player.position) != 2:
        found.append("player.position is [x, z]")
    if player.position is not None and player.point is not None:
        found.append("player.position and player.point are two ways to say one thing")
    if player.point is not None and player.map_dir is None:
        found.append("player.point and player.map go together")
    if player.map_dir is not None and player.point is None and scenario.start.point is None:
        found.append("player.map goes with player.point or start.point")
    if isinstance(player.health, int) and player.health <= 0:
        found.append('player.health is a positive number or "max"')
    labels: set[str] = set()
    for monster in scenario.monster:
        where = f"monster {monster.label!r}"
        if not names.is_label(monster.label):
            found.append(f"{where}: not a usable name (an identifier no expression name owns)")
        if monster.label in labels:
            found.append(f"{where}: label used twice")
        labels.add(monster.label)
        if monster.species not in names.species_names():
            found.append(f"{where}: species {monster.species!r} is not in SPECIES_IDS")
    if scenario.rng is not None and scenario.rng.seed < 0:
        found.append("rng.seed is not negative")
    if sum(monster.port for monster in scenario.monster) > 1:
        found.append("monster: at most one port = true")
    if scenario.build.replaces and not (scenario.build.ports or scenario.takes_port):
        found.append("build.replaces goes with a port the run defines: build.ports or --port")
    for word in scenario.build.replaces:
        try:
            species_id(word)
        except ValueError as error:
            found.append(f"build.replaces: {error}")
    ridden = len(scenario.build.ports) + len(scenario.build.port_assets)
    if scenario.port_label is not None and ridden > 1:
        found.append(f"monster port = true is one port: the build has {ridden}")
    if scenario.build.native_mods and not scenario.takes_port:
        found.append(
            "build.native_mods goes with a monster that has port = true and no port in the build"
        )


def _run(scenario: Scenario, found: list[str]) -> None:
    run, record = scenario.run, scenario.record
    if run.seconds <= 0 or run.sample_hz <= 0 or run.repeat < 1:
        found.append("run: seconds and sample_hz are positive, repeat at least 1")
    if isinstance(run.speed, int) and run.speed < 1:
        found.append('run.speed is a percentage of at least 1 or "fast"')
    match = _PASS.match(run.pass_rule)
    if run.pass_rule != "all" and not (
        match and int(match[2]) == run.repeat and int(match[1]) <= run.repeat
    ):
        found.append(f'run.pass {run.pass_rule!r}: "all" or "k/n" with n equal to repeat')
    walks = scenario.player.point is not None or any(step.rig == "goto" for step in scenario.step)
    if run.lockstep and walks:
        found.append(
            "run.lockstep sets up with the CPU stopped: player.point and goto run the game"
        )
    if record.shots_every <= 0 or record.shots_keep < 0 or record.checkpoints < 0:
        found.append("record: shots_every is positive, shots_keep and checkpoints not negative")
    for window in record.film:
        if len(window) != 2 or not 0 <= window[0] < window[1] <= run.seconds:
            found.append(f"record.film {window}: [t0, t1] inside the run")


def _record(scenario: Scenario, found: list[str]) -> None:
    for text in scenario.record.series:
        _expression(text, scenario.context(), "record.series", found)
    if scenario.record.census is not None and scenario.record.census not in scenario.labels:
        found.append(f"record.census {scenario.record.census!r} is not a monster label")


def _steps(scenario: Scenario, found: list[str]) -> None:
    for index, step in enumerate(scenario.step):
        where = f"step[{index}]"
        _timing(step, scenario.run.seconds, where, found)
        actions = [name for name in ("rig", "press", "write") if getattr(step, name) is not None]
        if len(actions) != 1:
            found.append(f"{where}: exactly one of rig, press and write")
        if step.rig is not None:
            _rig(step, scenario.labels, where, found)
        if (step.args and step.rig is None) or (step.frames is not None) != (
            step.press is not None
        ):
            found.append(f"{where}: args go with rig, frames with press")
        if step.press is not None and step.press not in names.BUTTONS:
            found.append(f"{where}: press {step.press!r} is not a button")
        if step.frames is not None and step.frames < 1:
            found.append(f"{where}: frames is at least 1")
        if step.write is not None:
            _write(step, scenario.labels, where, found)
        elif step.value is not None:
            found.append(f"{where}: value goes with write")


def _timing(step: Step, seconds: float, where: str, found: list[str]) -> None:
    if (step.at is None) == (step.every is None):
        found.append(f"{where}: exactly one of at and every")
    if step.until is not None and step.every is None:
        found.append(f"{where}: until goes with every")
    if step.every is not None and step.every <= 0:
        found.append(f"{where}: every is positive")
    last = step.until if step.until is not None else step.at
    if last is not None and not 0 <= last <= seconds:
        found.append(f"{where}: {last} is outside the run (0 to {seconds})")


def _rig(step: Step, labels: frozenset[str], where: str, found: list[str]) -> None:
    spec = names.ACTIONS.get(step.rig or "")
    if spec is None:
        found.append(f"{where}: rig {step.rig!r} is none of {', '.join(names.ACTIONS)}")
        return
    if not spec.least <= len(step.args) <= spec.most:
        found.append(f"{where}: {step.rig} takes {spec.least} to {spec.most} arguments")
    elif spec.monster_at is not None and len(step.args) > spec.monster_at:
        label = step.args[spec.monster_at]
        if label not in labels:
            found.append(f"{where}: argument {spec.monster_at} {label!r} is not a monster label")


def _write(step: Step, labels: frozenset[str], where: str, found: list[str]) -> None:
    if step.value is None:
        found.append(f"{where}: write needs a value")
    target, _, name = (step.write or "").partition(".")
    if target != "player" and target not in labels:
        found.append(f"{where}: write {step.write!r} names no monster or player")
        return
    view = names.MONSTER_VIEW if target in labels else names.VIEWS[target]
    if name not in names.writable(view):
        found.append(f"{where}: {name!r} is not a writable field of {view.__name__}")
    elif target in labels and step.every is not None:
        found.append(f"{where}: a big monster is written once, not every {step.every} s")


def _expression(text: str | None, context: expr.Context, where: str, found: list[str]) -> None:
    if text is not None:
        found.extend(f"{where}: {reason}" for reason in expr.problems(text, context))


def _metrics(scenario: Scenario, found: list[str]) -> None:
    seen: set[str] = set()
    for item in scenario.metric:
        where = f"metric {item.name!r}"
        if not re.fullmatch(r"[a-z][a-z0-9_]*", item.name) or item.name in seen:
            found.append(f"{where}: a name of lower case letters, digits and _, used once")
        seen.add(item.name)
        if sum(part is not None for part in (item.value, item.first_true, item.count)) != 1:
            found.append(f"{where}: exactly one of value, first_true and count")
        _expression(item.value, scenario.context(), where, found)
        _expression(item.first_true, scenario.context(), where, found)


def _expects(scenario: Scenario, found: list[str]) -> None:
    seen: set[str] = set()
    for item in scenario.expect:
        where = f"expect {item.name!r}"
        if not item.name or item.name in seen:
            found.append(f"{where}: a name, used once")
        seen.add(item.name)
        if not item.kind:
            found.append(f"{where}: exactly one of {', '.join(names.CHECK_KINDS)}")
            continue
        _expression(item.expression, scenario.context(at_end=item.kind == "at_end"), where, found)
        _modifiers(item, where, found)


def _modifiers(item: Expect, where: str, found: list[str]) -> None:
    if (item.within is None) == (item.kind == "eventually"):
        found.append(f"{where}: within goes with eventually, and eventually needs it")
    if (item.for_seconds is None) == (item.kind == "holds"):
        found.append(f"{where}: for goes with holds, and holds needs it")
    if item.kind == "at_end" and (item.after is not None or item.before is not None):
        found.append(f"{where}: at_end reads the last sample, it has no window")
    if item.after is not None and item.before is not None and item.after >= item.before:
        found.append(f"{where}: after is before before")
    bounds = item.minimum is not None or item.maximum is not None
    if item.kind == "count":
        if not bounds:
            found.append(f"{where}: a count needs min or max")
        if item.maximum == 0 and item.control is None:
            found.append(f"{where}: a count with max = 0 needs a control that can fire")
    elif bounds or item.control is not None:
        found.append(f"{where}: min, max and control go with count")


def _sources(scenario: Scenario, found: list[str]) -> None:
    sources = scenario.sources()
    if sum(source.kind == "writes" for source in sources) > names.MAX_WRITE_SOURCES:
        found.append(f"at most {names.MAX_WRITE_SOURCES} writes sources: each slows the game")
    for source in sources:
        where = f"count {source.key or source}"
        if not source.kind:
            found.append(f"{where}: exactly one of {', '.join(names.SOURCE_KINDS)}")
        else:
            _source(source, scenario, where, found)


def _source(source: Source, scenario: Scenario, where: str, found: list[str]) -> None:
    kind = source.kind
    if kind == "log":
        try:
            re.compile(source.log or "")
        except re.error as error:
            found.append(f"{where}: not a regex: {error}")
    elif kind == "executes":
        text = source.executes or ""
        if text not in names.address_keys() and not re.fullmatch(r"0x[0-9A-Fa-f]{8}", text):
            found.append(f"{where}: neither an addresses.toml key nor a 0x address")
    elif kind == "writes":
        _write_target(source.writes or "", scenario, where, found)
    elif kind == "monster_events":
        if source.monster_events not in addresses.MONSTER_EVENT_KIND.names:
            found.append(f"{where}: no such MONSTER_EVENT_KIND")
        if source.label not in scenario.labels:
            found.append(f"{where}: label is a [[monster]] label")
        if not scenario.build.bridge:
            found.append(f"{where}: monster events need build.bridge")
    elif kind == "changes":
        _expression(source.changes, scenario.context(), where, found)
    if source.label is not None and kind != "monster_events":
        found.append(f"{where}: label goes with monster_events")


def _write_target(target: str, scenario: Scenario, where: str, found: list[str]) -> None:
    root, _, name = target.partition(".")
    if root != "player" and root not in scenario.labels:
        found.append(f"{where}: {target!r} names no monster or player")
        return
    view = names.MONSTER_VIEW if root in scenario.labels else names.VIEWS[root]
    if name not in names.attributes(view):
        found.append(f"{where}: {name!r} is not a field of {view.__name__}")


def loads(text: str) -> Scenario:
    """A checked scenario from TOML text; raises ScenarioError listing every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ScenarioError(f"not TOML: {error}") from error
    found: list[str] = []
    scenario = codec.decode(Scenario, data, "scenario", found)
    if scenario is not None:
        found += problems(scenario)
    if found:
        raise ScenarioError("\n".join(found))
    assert scenario is not None
    return scenario


def load(path: str | Path) -> Scenario:
    """`loads` of a file; the error names the file."""
    try:
        return loads(Path(path).read_text(encoding="utf-8"))
    except ScenarioError as error:
        raise ScenarioError(f"{path}:\n{error}") from error


def dumps(scenario: Scenario) -> str:
    """The normal form: fields in declaration order, defaults left out."""
    return tomli_w.dumps(codec.encode(scenario))
