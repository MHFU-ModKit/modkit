# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Run a scenario file in a lane: build, key, start, setup, sample, verdict.

    result = run_file("scenarios/example.toml", lane=2, out=Path("runs/example"))
    key = cache_key(scenario, stick)          # what the start's cached state is filed under
    sys.exit(result.exit_code)

One function per phase. `stage` makes the build's tree and `mhfu_live.stick.install` writes it;
`start` decides between a cached state and a cold boot from the evidence of each load; `setup`
puts the player and the monsters where the file says; `Execution` samples once per timeline
sample, in one pause, fires the steps at their emulated times and watches the guards. A run
that measured nothing is `invalid`, never `pass` or `fail`. A file with a `port = true` monster
runs the port `--port` names (`run_file(..., port=...)`), else the native host in its place.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from mhfu import addresses, blocks, checkout, codec, inject, points
from mhfu.files import Extracted, em_label
from mhfu.scenario import model, names, verdict
from mhfu.scenario.expr import Expression, Scope, metric_scope
from mhfu.scenario.result import (
    BuildRef,
    ClockRef,
    EmulatorRef,
    FrameworkRef,
    GuardReport,
    Result,
    ScenarioRef,
    StartRef,
    dumps_result,
)
from mhfu.stage import map_manager
from mhfu.structs import (
    SPECIES_IDS,
    BigMonster,
    EmMoves,
    FrameworkStatus,
    MoveState,
    Player,
    Screen,
    port_monsters,
    species_id,
)
from mhfu_ai_script import brainfile, build
from mhfu_ai_script import stick as brain_stick
from ppsspp_debug import DebuggerError, Disconnected, Unsupported
from ui_driver.outdir import outside_repos

from mhfu_live import boot, clips, hits, moves, quests, route, survival, timecontrol
from mhfu_live import framework as framework_status
from mhfu_live import stick as stick_module
from mhfu_live.rig import Rig, big_monsters
from mhfu_live.scenario import cache
from mhfu_live.scenario.sources import LogTail, Sources
from mhfu_live.session import Launcher, Session

__all__ = [
    "CENSUS_FILE",
    "SERIES_FILE",
    "RunError",
    "built_port",
    "builder_digest",
    "cache_key",
    "check",
    "port_facts",
    "run_file",
    "stage",
    "start_file",
]

ALIVE_WAIT = 1.0
"""Wall seconds between the two framework readings that tell a live framework from a dead one."""
MIN_BEAT_SPAN = 2.0
"""Emulated seconds a framework thread may stand still before guard G3 trips."""
BIND_TIMEOUT = 30.0
"""Wall seconds a labelled monster has to be in the registry after the start."""
FRAMES_PER_SECOND = 60
FILM_FPS = 4.0
FILM_DIR = "film"
SHOTS_DIR = "shots"
SERIES_FILE = "series.jsonl"
"""One JSON line per sample: the time and the `[record] series` expressions' values."""
CENSUS_FILE = "census.json"
"""The `[record] census` monster's hit census (`hits.Census.to_json`)."""
WALL_PER_EMULATED = 2.0
"""A run ends at `seconds * WALL_PER_EMULATED + WALL_SLACK` wall seconds whatever the clock says."""
WALL_SLACK = 60.0
SETUP_TICK = 0.5
PERIODIC = tuple(name for name in addresses.FW_THREAD.names if name != "lua_exec")
"""The framework threads that beat on a timer; `lua_exec` beats per request served."""


class RunError(RuntimeError):
    """A run that could not be set up or carried on: the verdict is `error`."""


# --- offline ---


def resolve(name: str, root: Path) -> Path:
    """A path of the scenario file: absolute, or under `root` (the modkit checkout)."""
    path = Path(name).expanduser()
    return path if path.is_absolute() else root / path


def check(scenario: model.Scenario, root: Path | None = None) -> list[str]:
    """What the model leaves to the runner: the start's rank and language, and every build path
    exists. Empty when the runner can carry the file out."""
    root = Path.cwd() if root is None else root
    found: list[str] = []
    start = scenario.start
    if start.state is None and not 0 <= start.rank < len(quests.RANKS):
        found.append(f"start.rank {start.rank}: 0 to {len(quests.RANKS) - 1}")
    if start.language not in boot.LANGUAGES:
        found.append(f"start.language {start.language!r}: one of {', '.join(boot.LANGUAGES)}")
    if start.state is not None and not resolve(start.state, root).is_file():
        found.append(f"start.state {start.state}: no such file")
    build_spec = scenario.build
    wanted = {
        "mods": build_spec.mods,
        "libs": build_spec.libs,
        "ports": build_spec.ports,
        "port_assets": build_spec.port_assets,
        "brains": build_spec.brains,
        "native_mods": build_spec.native_mods,
    }
    if build_spec.prx not in ("checkout", "none"):
        wanted["prx"] = [build_spec.prx]
    for kind, paths in wanted.items():
        found += [
            f"build.{kind}: no file {path} under {root}"
            for path in paths
            if not resolve(path, root).is_file()
        ]
    staged = {Path(name).name for name in build_spec.mods}
    for index, step in enumerate(scenario.step):
        if step.rig == "rewrite_mod" and len(step.args) == 2:
            if Path(str(step.args[0])).name not in staged:
                found.append(f"step[{index}]: {step.args[0]} is not a mod of build.mods")
            if not resolve(str(step.args[1]), root).is_file():
                found.append(f"step[{index}]: no replacement {step.args[1]} under {root}")
        if step.rig == "push_brain" and not resolve(str(step.args[0]), root).is_file():
            found.append(f"step[{index}]: no brain file {step.args[0]} under {root}")
    found += _unmarked_ports(scenario, root)
    if scenario.player.map_dir is not None:
        try:
            known = points_of(scenario, root)
        except RunError as error:
            found.append(str(error))
        else:
            for kind, name in (
                ("player.point", scenario.player.point),
                ("start.point", start.point),
            ):
                if name is not None and name not in known:
                    found.append(f"{kind} {name!r}: no such point in {scenario.player.map_dir}")
    return found


def _unmarked_ports(scenario: model.Scenario, root: Path) -> list[str]:
    """A monster of the Tigrex's species beside a port of `build.ports` on it, with no
    `port = true`: the port's monster goes by another number. With `port_assets` a mod says who
    comes."""
    if scenario.port_label is not None:
        return []
    family = addresses.OWN_SPECIES_FAMILY
    hosted = []
    for name in scenario.build.ports:
        path = resolve(name, root)
        if path.is_file():
            port = tomllib.loads(path.read_text(encoding="utf-8")).get("port", {})
            hosted += [name] if port.get("host_species") == family else []
    return [
        f"monster {monster.label!r}: {monster.species} is the host of {hosted[0]}, whose monster "
        "goes by another number: set port = true"
        for monster in scenario.monster
        if hosted and SPECIES_IDS.get(family) == monster.species
    ]


# --- build ---


NO_PORT = "--port needs a [[monster]] with port = true and no port in [build]"
PORT_REPORT = "port.json"
"""The facts `mhfu-port inject --report` writes beside a built port's directories."""
INJECT_DIR = inject.INJECT_SUBDIR.rpartition("/")[2]
"""A built port's model PAC."""
BRAIN_DIR = inject.BRAIN_SUBDIR.rpartition("/")[2]
"""A built port's brain container, when its manifest has a `[brain]`."""


def _run_inject(manifest: Path, built: Path) -> None:
    """`mhfu-port inject` into `built` (`inject/`, `mods/lib/`, the report), in a subprocess: the
    runner is MIT, the port builder GPL."""
    code = "import sys; from mhfu_port.cli import main; sys.exit(main(sys.argv[1:]))"
    command = [
        sys.executable,
        "-c",
        code,
        "inject",
        str(manifest),
        "--dir",
        str(built / INJECT_DIR),
        "--lib",
        str(built / stick_module.MODS_DIR / inject.LIB),
        "--report",
        str(built / PORT_REPORT),
        "--no-mod",
    ]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode:
        raise RunError(
            f"mhfu-port inject {manifest}: {(done.stderr or done.stdout).strip()[-400:]}"
        )


BUILDER_PACKAGES = ("mhfu", "mhfu_port", "mhfu_ai_script", "mhp_formats")
"""The packages a built port depends on; their sources are part of its cache key."""
DATA_ENV = ("MHFU_DATA", "MHP3RD_DATA", "MHFZ_DATA", "MHFZ_UNPACKED")


def builder_digest() -> str:
    """sha256 over the builder's sources and the game-data roots, so a port is rebuilt when either
    changes. The sources are found and read, never imported (mhfu_port is GPL)."""
    digest = hashlib.sha256()
    for package in BUILDER_PACKAGES:
        spec = importlib.util.find_spec(package)
        for folder in sorted(spec.submodule_search_locations or ()) if spec else ():
            for path in sorted(Path(folder).rglob("*.py")):
                digest.update(path.relative_to(folder).as_posix().encode())
                digest.update(path.read_bytes())
    for variable in DATA_ENV:
        digest.update(str(Path(os.environ.get(variable, "")).expanduser().resolve()).encode())
    return digest.hexdigest()


def built_port(manifest: Path) -> Path:
    """A port built once per manifest, builder and game data: its `inject/`, `mods/lib/` and
    report, in the cache. Two runs may build it at once: the first one done files it."""
    key = _sha256(manifest.read_bytes() + builder_digest().encode())
    built = cache.cache_root() / "ports" / key
    if not built.is_dir():
        built.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f"{key}.", dir=built.parent) as folder:
            fresh = Path(folder) / "port"
            (fresh / INJECT_DIR).mkdir(parents=True)
            (fresh / stick_module.MODS_DIR / inject.LIB).mkdir(parents=True)
            _run_inject(manifest, fresh)
            try:
                fresh.rename(built)
            except OSError:
                if not built.is_dir():
                    raise
    return built


def port_facts(manifest: Path) -> inject.PortFacts:
    """What riding the built port of `manifest` needs: its name, PAC and host species."""
    problems: list[str] = []
    report = built_port(manifest) / PORT_REPORT
    facts = codec.from_json(
        inject.PortFacts, report.read_text(encoding="utf-8"), "port report", problems
    )
    if facts is None:
        raise RunError(f"{manifest}: {'; '.join(problems)}")
    return facts


def _stage_port(
    manifest: Path, top: Path, *, rider: bool, replaces: Sequence[str] = ()
) -> dict[str, bytes]:
    """Put a built port into the staged `top`; the bridge, runtime and rider that ride it, or
    without `rider` the runtime alone."""
    built = built_port(manifest)
    shutil.copytree(built / INJECT_DIR, top / INJECT_DIR, dirs_exist_ok=True)
    if (built / BRAIN_DIR).is_dir():
        shutil.copytree(built / BRAIN_DIR, top / BRAIN_DIR, dirs_exist_ok=True)
    lib = Path(stick_module.MODS_DIR) / inject.LIB
    shutil.copytree(built / lib, top / lib, dirs_exist_ok=True)
    if not rider:
        return clips.runtime_file()
    facts = port_facts(manifest)
    victims = [species_id(word) for word in replaces]
    return clips.port_files(facts.name, facts.pac, facts.host_species, victims, facts.moves)


def _ship_brain(path: Path, stick_root: Path) -> int:
    """A brain file built as `mhfu brain deploy --doc` does, onto the staging stick; its em
    overlay."""
    try:
        brain_file = brainfile.load(path)
        built = build.compile(brain_file, Extracted.find(None), brain_file.overlay)
    except (FileNotFoundError, ValueError) as error:
        raise RunError(f"brain {path}: {error}") from error
    if built.container is None:
        raise RunError(f"brain {path}: the build has errors, so there is no container")
    brain_stick.ship(built, stick_root)
    return brain_file.overlay


def _ship_brains(paths: Sequence[Path], stick_root: Path) -> None:
    """Each brain file onto the staging stick; RunError for a second one of an em overlay."""
    shipped: dict[int, Path] = {}
    for path in paths:
        overlay = _ship_brain(path, stick_root)
        if overlay in shipped:
            other = shipped[overlay]
            raise RunError(f"brain {path}: {em_label(overlay)} has {other} in this build too")
        shipped[overlay] = path


def stage(
    scenario: model.Scenario, root: Path, work: Path, port: Path | None = None
) -> dict[str, bytes]:
    """The tree the build puts on the stick, as `mhfu_live.stick.install` takes it.

    Ports and brains are built into `work` (rebuilt each time); every other file is read from
    `root`, the modkit checkout. A `port = true` monster rides `port` (a manifest path), or
    without one the build's `native_mods` stand in for it. A port brings its brain container when
    its manifest has a `[brain]`.
    """
    spec = scenario.build
    shutil.rmtree(work, ignore_errors=True)
    stick_root = work / "PSP"
    top = stick_module.framework_dir(stick_root)
    for directory in stick_module.MANAGED_DIRS:
        (top / directory).mkdir(parents=True)
    (top / stick_module.MODS_DIR / inject.LIB).mkdir(parents=True, exist_ok=True)
    tree: dict[str, bytes] = {}
    mods = PurePosixPath(stick_module.MODS_DIR)
    try:
        if spec.prx != "none":
            prx = (
                root / "framework/build" / checkout.PRX_NAME
                if spec.prx == "checkout"
                else resolve(spec.prx, root)
            )
            tree[checkout.PRX_NAME] = prx.read_bytes()
            tree[stick_module.PLUGIN_INI] = (
                root / "framework" / stick_module.PLUGIN_INI
            ).read_bytes()
        for name in spec.mods:
            tree[str(mods / Path(name).name)] = resolve(name, root).read_bytes()
        for name in spec.libs:
            tree[str(mods / inject.LIB / Path(name).name)] = resolve(name, root).read_bytes()
        if spec.bridge:
            tree |= clips.bridge_file()
        riders = [resolve(name, root) for name in spec.ports]
        for manifest in riders:
            tree.update(_stage_port(manifest, top, rider=True, replaces=spec.replaces))
        for manifest in map(lambda name: resolve(name, root), spec.port_assets):
            tree.update(_stage_port(manifest, top, rider=False))
        if port is not None:
            riders.append(resolve(str(port), root))
            tree.update(_stage_port(riders[-1], top, rider=True, replaces=spec.replaces))
        else:
            for name in spec.native_mods:
                tree[str(mods / Path(name).name)] = resolve(name, root).read_bytes()
        _ship_brains([resolve(name, root) for name in spec.brains], stick_root)
    except FileNotFoundError as error:
        raise RunError(f"build: {error}") from error
    return tree | stick_module.read_tree(top)


def work_dir(scenario: model.Scenario, port: Path | None = None, lane: int | None = None) -> Path:
    """Where the scenario's build is staged: one directory per port and lane, so runs of one file
    on two lanes do not stage over each other."""
    parts = [
        scenario.name,
        *([port.stem] if port else []),
        *([f"lane{lane}"] if lane is not None else []),
    ]
    return cache.cache_root() / "build" / ".".join(parts)


def points_of(scenario: model.Scenario, root: Path) -> dict[str, points.Point]:
    """The points of the document `[player] map` names, by name; empty without one."""
    if scenario.player.map_dir is None:
        return {}
    try:
        found = points.load(resolve(scenario.player.map_dir, root))
    except (OSError, points.PointError) as error:
        raise RunError(f"player.map {scenario.player.map_dir}: {error}") from error
    return {point.name: point for point in found}


def start_point(scenario: model.Scenario, root: Path) -> points.Point | None:
    """The point the start takes the hunter to (`start.point`), if any."""
    name = scenario.start.point
    if name is None:
        return None
    try:
        return points_of(scenario, root)[name]
    except KeyError:
        raise RunError(f"start.point {name!r} is no point of player.map") from None


def _key_of(
    scenario: model.Scenario,
    manifest: Mapping[str, str],
    stick: Path,
    launcher: Launcher,
    root: Path,
) -> str:
    return cache.key(
        manifest,
        scenario.start,
        cache.save_digest(stick),
        cache.emulator_identity(launcher),
        "docker" if launcher.docker else "local",
        start_point(scenario, root),
    )


def cache_key(
    scenario: model.Scenario,
    stick: Path,
    *,
    launcher: Launcher | None = None,
    root: Path | None = None,
    port: Path | None = None,
) -> str:
    """What the scenario's start is filed under: the staged tree (with `port` riding), the start
    (with the point it goes to), `stick`'s save, the emulator build and the launcher kind (see
    `cache.key`)."""
    root = Path.cwd() if root is None else root
    launcher = launcher or Launcher.from_env()
    tree = stage(scenario, root, work_dir(scenario, port, launcher.lane), port)
    return _key_of(scenario, stick_module.manifest(tree), stick, launcher, root)


# --- start ---


@dataclass
class Started:
    """A game at the start's prefix."""

    rig: Rig
    mode: Literal["state", "cold"]
    key: str
    ready_seconds: float
    state: Path
    """The state the game is at, as the emulator sees it: loaded, or saved by the cold boot."""
    fallback: str | None = None


def framework_log(launcher: Launcher) -> Path:
    """The log every boot of the launcher's stick appends to."""
    return stick_module.framework_dir(launcher.stick()) / "framework.log"


def alive(session: Session) -> tuple[bool, str]:
    """Whether the framework's beats advance over ALIVE_WAIT seconds (guard G3, at the start):
    every periodic thread must; `lua_exec` beats per request, so it may stand still."""
    first = framework_status.status(session.mem)
    if first is None:
        return False, "no framework status block"
    session.sleep(ALIVE_WAIT)
    second = framework_status.status(session.mem)
    if second is None or not second.current:
        return False, "the status block went away or is of another layout"
    stuck = [name for name in framework_status.stalled(first, second) if name in PERIODIC]
    return (False, f"beats stand still: {', '.join(stuck)}") if stuck else (True, "")


def _take_to(rig: Rig, target: points.Point) -> None:
    """Take the hunter from the camp to `target` by the engine's own area change (`route.goto`,
    or `route.walk` when more than one change away); RunError unless the area is then its stage."""
    plan = route.Map.live(rig.session, Extracted.find(None))
    stage = plan.local(target.stage)
    if len(plan.path(map_manager(rig.session.mem).stage, stage)) > 1:
        rig.walk(target, plan)
    else:
        rig.goto(target, plan)
    if (area := rig.session.game.area_index) != stage:
        raise RunError(f"start.point {target.name!r}: area {area}, not st{stage:03d}")


def _cold(
    scenario: model.Scenario,
    launcher: Launcher,
    name: str,
    prx_sha256: str | None,
    log: Callable[[str], None],
    root: Path,
) -> tuple[Rig, float]:
    began = time.monotonic()
    boot_log = LogTail(framework_log(launcher))
    session = Session.launch(launcher, cold=True, stop_on_exit=False)
    rig = Rig(session, launcher)
    try:
        spec = scenario.start
        with boot.fast_forward(session, True):
            quests.go_on_quest(
                session,
                until=spec.until,
                board=spec.board,
                rank=spec.rank,
                quest=spec.quest or None,
                language=spec.language,
                log=log,
            )
        if (target := start_point(scenario, root)) is not None:
            _take_to(rig, target)
            log(f"at {target.name}, area {session.game.area_index}")
        if scenario.has_framework:
            ok, reason = alive(session)
            if not ok:
                raise RunError(f"the framework is dead after a cold boot: {reason}")
            if faults := [line.strip() for line in boot_log.read() if names.is_fault(line)]:
                raise RunError(f"the build is not in the game: {'; '.join(faults)}")
    except BaseException:
        rig.close()
        raise
    ready = time.monotonic() - began
    directory = cache.state_dir(launcher)
    directory.mkdir(parents=True, exist_ok=True)
    rig.save(launcher.seen(cache.state_path(directory, name)))
    cache.write_sidecar(
        directory,
        cache.Sidecar(
            name,
            scenario.name,
            prx_sha256,
            "alive" if scenario.has_framework else "none",
            ready_seconds=ready,
        ),
    )
    cache.prune(directory)
    return rig, ready


def start(
    scenario: model.Scenario,
    launcher: Launcher,
    name: str,
    prx_sha256: str | None,
    *,
    cold: bool,
    root: Path,
    log: Callable[[str], None] = lambda _: None,
) -> Started:
    """The game at the start's prefix: a state the file names, the cached state of key `name`, or
    a cold boot that saves one. A cached state is used only when its sidecar agrees with the
    deployed PRX and the framework is alive after loading it; else the run falls back to cold,
    and a state whose framework died is marked so."""
    began = time.monotonic()
    if scenario.start.state is not None:
        given = launcher.seen(resolve(scenario.start.state, root))
        rig = Rig.open(launcher, state=given)
        return Started(rig, "state", name, time.monotonic() - began, given)
    directory = cache.state_dir(launcher)
    sidecar = cache.read_sidecar(directory, name)
    path = cache.state_path(directory, name)
    seen = launcher.seen(path)
    fallback: str | None = "forced cold boot" if cold else None
    if fallback is None and not path.is_file():
        fallback = "no cached state"
    elif fallback is None and sidecar is None:
        fallback = "the cached state has no sidecar"
    elif fallback is None and sidecar is not None and sidecar.framework == "dead":
        fallback = f"framework does not survive a load: {sidecar.reason}"
    elif fallback is None and sidecar is not None and sidecar.prx_sha256 != prx_sha256:
        fallback = "the state was saved with another PRX build"
    if fallback is None:
        rig = Rig.open(launcher, state=seen)
        if not scenario.has_framework:
            cache.touch(directory, name)
            return Started(rig, "state", name, time.monotonic() - began, seen)
        ok, reason = alive(rig.session)
        if ok:
            cache.touch(directory, name)
            return Started(rig, "state", name, time.monotonic() - began, seen)
        rig.close()
        assert sidecar is not None
        cache.write_sidecar(
            directory, dataclasses.replace(sidecar, framework="dead", reason=reason)
        )
        fallback = f"framework does not survive a load: {reason}"
    rig, ready = _cold(scenario, launcher, name, prx_sha256, log, root)
    return Started(rig, "cold", name, ready, seen, fallback)


def _build(
    scenario: model.Scenario, launcher: Launcher, root: Path, port: Path | None
) -> tuple[Mapping[str, str], str]:
    """The scenario's build staged and installed on the stick: its manifest, and the key its
    start's cached state is filed under."""
    stick_path = launcher.stick()
    tree = stage(scenario, root, work_dir(scenario, port, launcher.lane), port)
    manifest = stick_module.install(stick_path, tree)
    return manifest, _key_of(scenario, manifest, stick_path, launcher, root)


def start_file(
    path: str | Path,
    *,
    lane: int,
    cold: bool = False,
    launcher: Launcher | None = None,
    root: Path | None = None,
    port: Path | None = None,
    log: Callable[[str], None] = lambda _: None,
) -> Started:
    """The file's build, start and setup in `lane`, then the lane stays up: no sources, no run.

    A task that needs a game takes over from here (a studio on `MHFU_LANE`). Raises
    `model.ScenarioError` for a file that does not check, `RunError` for a start that fails.
    """
    root = Path.cwd() if root is None else root
    scenario = model.load(path)
    if found := check(scenario, root):
        raise model.ScenarioError("\n".join(found))
    if port is not None and not scenario.takes_port:
        raise model.ScenarioError(f"{path}: {NO_PORT}")
    launcher = dataclasses.replace(launcher or Launcher.from_env(), lane=lane)
    if routes_over_exits(scenario):
        Extracted.find(None)  # a missing extracted game fails here, not a minute into a boot
    manifest, name = _build(scenario, launcher, root, port)
    started = start(
        scenario,
        launcher,
        name,
        manifest.get(checkout.PRX_NAME),
        cold=cold or scenario.run.cold,
        root=root,
        log=log,
    )
    try:
        setup(_world(started.rig, scenario, root, port))
    finally:
        started.rig.close()  # the emulator keeps running
    return started


# --- setup and steps ---


@dataclass
class World:
    """What a run's steps and samples act on."""

    rig: Rig
    scenario: model.Scenario
    root: Path
    monsters: dict[str, BigMonster] = field(default_factory=dict)
    _plan: route.Map | None = None
    _points: dict[str, points.Point] | None = None
    port_species: int | None = None
    """The host species of the port a run rides: its `port = true` monster binds as
    `port_monsters` says."""

    @property
    def session(self) -> Session:
        return self.rig.session

    def monster(self, label: str) -> BigMonster:
        return self.monsters[label]

    def point(self, name: str) -> points.Point:
        if self._points is None:
            self._points = points_of(self.scenario, self.root)
        if name not in self._points:
            raise RunError(f"no point {name!r} in the player's map")
        return self._points[name]

    def plan(self) -> route.Map:
        if self._plan is None:
            self._plan = route.Map.live(self.session, Extracted.find(None))
        return self._plan


def _world(rig: Rig, scenario: model.Scenario, root: Path, port: Path | None) -> World:
    """A run's `World`, knowing the host of the port it rides: `port`, else the build's."""
    ridden = [str(port)] if port else [*scenario.build.ports, *scenario.build.port_assets]
    species = None
    if scenario.port_label is not None and ridden:
        species = port_facts(resolve(ridden[0], root)).host_species
    return World(rig, scenario, root, port_species=species)


def _bind(world: World) -> None:
    """Bind each `[[monster]]` label to the big monster of its species, waiting for a port's."""
    ids = {name: number for number, name in SPECIES_IDS.items()}
    for monster in world.scenario.monster:
        species = ids[monster.species]
        ported = False
        if monster.port and world.port_species is not None:
            species, ported = world.port_species, True

        def found(species: int = species, ported: bool = ported) -> BigMonster | None:
            taken = {bound.base for bound in world.monsters.values()}
            present = big_monsters(world.session)
            if ported:
                wanted = port_monsters(present, species)
            else:
                wanted = [candidate for candidate in present if candidate.species == species]
            return next((one for one in wanted if one.base not in taken), None)

        try:
            bound = world.session.wait(
                found, BIND_TIMEOUT, f"no {monster.species} for {monster.label!r}"
            )
        except TimeoutError as error:
            raise RunError(str(error)) from error
        if bound is not None:
            world.monsters[monster.label] = bound


def setup(world: World) -> None:
    """`[player]` of the file applied to the started game, and its monsters bound."""
    rig, scenario = world.rig, world.scenario
    spec = scenario.player
    player = world.session.game.player
    if spec.position is not None:
        rig.teleport(*spec.position)
    elif spec.point is not None:
        rig.goto(world.point(spec.point), world.plan())
    if spec.facing is not None:
        player.yaw = round(spec.facing / 360.0 * 0x10000) % 0x10000
    if spec.weapon is not None:
        world.session.game.weapon_drawn = int(spec.weapon == "drawn")
    if spec.health is not None:
        player.health = player.max_hp if spec.health == "max" else spec.health
    _bind(world)


def begin(world: World, seed: int | None) -> None:
    """The file's own acts at t = 0, `[[monster]]` summons and holds, `[rng]` and `[run] speed`:
    the sources are armed by then, so they count what the acts cause."""
    rig, scenario = world.rig, world.scenario
    for monster in scenario.monster:
        bound = world.monster(monster.label)
        if monster.summon is not None:
            rig.summon(
                bound,
                distance=monster.summon.distance or names.SUMMON_DISTANCE,
                bearing=monster.summon.bearing,
            )
        if monster.hold:
            rig.hold(bound)
    chosen = seed if seed is not None else (scenario.rng.seed if scenario.rng else None)
    if chosen is not None:
        timecontrol.pin_rng(world.session, chosen)
    speed = scenario.run.speed
    if speed == "fast":
        rig.speed(fast=True)
    else:
        with suppress(Unsupported):  # stock PPSSPP runs at its own rate
            world.session.client.set_speed(int(speed))


def _percent(world: World, args: list[Any]) -> None:
    if not args:
        world.rig.speed(fast=False)
    elif args[0] == "fast":
        world.rig.speed(fast=True)
    else:
        world.session.client.set_speed(int(args[0]))


def _monster_or_none(world: World, args: list[Any], index: int) -> BigMonster | None:
    return world.monster(args[index]) if len(args) > index else None


ACTIONS: dict[str, Callable[[World, list[Any]], object]] = {
    "teleport": lambda world, args: world.rig.teleport(*args),
    "summon": lambda world, args: world.rig.summon(_monster_or_none(world, args, 0)),
    "hold": lambda world, args: world.rig.hold(_monster_or_none(world, args, 0)),
    "aim": lambda world, args: world.rig.aim(args[0], _monster_or_none(world, args, 1)),
    "goto": lambda world, args: world.rig.goto(world.point(args[0]), world.plan()),
    "speed": _percent,
    "rewrite_mod": lambda world, args: world.rig.rewrite_mod(args[0], resolve(args[1], world.root)),
    "push_brain": lambda world, args: world.rig.push_brain(resolve(args[0], world.root)),
}
"""Each `names.ACTIONS` step action: what the runner calls on the `Rig`."""


def _write(world: World, target: str, value: float) -> None:
    root, _, name = target.partition(".")
    view: Any = (
        Player(world.session.mem, world.session.game.player.base)
        if root == "player"
        else world.monster(root)
    )
    setattr(view, name, value)


def fire(world: World, step: model.Step, lockstep: timecontrol.Frames | None) -> bool:
    """Carry out one step; True when it may have moved the area (`goto`)."""
    if step.rig is not None:
        ACTIONS[step.rig](world, list(step.args))
        return step.rig == "goto"
    if step.write is not None:
        _write(world, step.write, step.value or 0)
        return False
    button, frames = step.press or "", step.frames or 1
    if lockstep is not None:
        world.session.client.hold(button)  # type: ignore[arg-type]
        lockstep.step(frames)
        world.session.client.release(button)  # type: ignore[arg-type]
    else:
        with boot.own_speed(world.session):
            world.session.press(button, frames)  # type: ignore[arg-type]
    return False


# --- the run ---


def status_fields(status: FrameworkStatus | None) -> dict[str, Any] | None:
    """A status block as plain data, for the result."""
    if status is None:
        return None
    return {name: getattr(status, name) for name in sorted(names.attributes(FrameworkStatus))}


@dataclass
class Execution:
    """The run phase: the timeline of samples and steps, and the guards."""

    world: World
    sources: Sources
    out: Path
    status_at: int | None
    samples: list[verdict.Sample] = field(default_factory=list)
    trips: list[verdict.GuardTrip] = field(default_factory=list)
    shots: list[Path] = field(default_factory=list)
    films: list[threading.Thread] = field(default_factory=list)
    final_status: FrameworkStatus | None = None
    final_values: dict[str, Any] = field(default_factory=dict)
    emulated: float = 0.0
    held: list[survival.Guard] = field(default_factory=list)
    """Guards whose writes the run makes at each frame-seam stop, a lockstep run's."""

    def __post_init__(self) -> None:
        scenario = self.world.scenario
        context = scenario.context()
        self.expressions = {text: Expression(text, context) for text in scenario.sampled()}
        self.start_area = self.world.session.game.area_index
        self.area = self.start_area
        self.gone: set[str] = set()
        self.reference: tuple[float, FrameworkStatus] | None = None
        self.moves: MoveState | None = None
        self.own: EmMoves | None = None
        self._reads = {
            name: any(
                re.search(rf"\b{name}\b", text) for text in [*self.expressions, *scenario.at_end()]
            )
            for name in ("moves", "own")
        }
        self.bind_views()

    def trip(self, guard: str, reason: str) -> None:
        if all(known.guard != guard for known in self.trips):
            self.trips.append(verdict.GuardTrip(guard, reason))

    @property
    def stopped(self) -> bool:
        """A tripped guard that makes the run something other than a measurement."""
        return any(verdict.GUARDS[trip.guard].verdict != "inconclusive" for trip in self.trips)

    def bind_views(self) -> None:
        """The framework blocks the file's expressions read, once found: the move player's through
        the bridge, em_vhook's by its magic. A sample that comes first finds them later."""
        session = self.world.session
        if self._reads["moves"] and self.moves is None:
            self.moves = moves.published(session)
        if self._reads["own"] and self.own is None:
            self.own = blocks.own_registry(session.mem)

    def scope(self, time_now: float, status: FrameworkStatus | None, extra: object = None) -> Scope:
        return Scope(
            self.world.session.mem,
            time_now,
            self.world.monsters,
            status,
            extra,
            self.moves,
            self.own,
        )

    def read_status(self) -> FrameworkStatus | None:
        if self.status_at is None:
            return None
        return framework_status.read(self.world.session.mem, self.status_at)

    def sample(self, moment: float, now: float | None = None) -> None:
        """One sample at emulated `moment`: every expression, the guards, the sources. `now` is
        the emulated time measured, later than `moment` while the timeline catches up after a
        step that overran."""
        game = self.world.session.game
        status = self.read_status()
        if self._reads["moves"] and self.moves is None:
            self.moves = moves.published(self.world.session)
        scope = self.scope(moment, status)
        registry = set(game.registry)
        for label, monster in self.world.monsters.items():
            if monster.base not in registry and label not in self.gone:
                self.gone.add(label)
                self.trip("G6", f"{label} left the registry at {moment:.1f} s")
        values: dict[str, Any] = {}
        for text, expression in self.expressions.items():
            if any(re.search(rf"\b{re.escape(label)}\b", text) for label in self.gone):
                values[text] = None
                continue
            try:
                values[text] = expression.evaluate(scope)
            except (DebuggerError, Disconnected, TimeoutError):
                raise
            except Exception:  # noqa: BLE001 - what an expression reads that is gone is no sample
                values[text] = None
        self.samples.append(verdict.Sample(moment, values))
        self.sources.observe(values)
        self.guards(moment, status, moment if now is None else now)
        self.final_status = status

    def guards(self, moment: float, status: FrameworkStatus | None, now: float) -> None:
        run, game = self.world.scenario.run, self.world.session.game
        if run.death != "allowed" and (game.player.health == 0 or game.screen_state == Screen.CART):
            self.trip("G1", f"the hunter died at {moment:.1f} s")
        if run.area != "free" and game.area_index != self.area:
            self.trip("G2", f"area {self.area} became {game.area_index} at {moment:.1f} s")
        if status is not None:
            self.beats(now, status)

    def beats(self, now: float, status: FrameworkStatus) -> None:
        """G3 over measured time: samples that catch up after a long step lie close together."""
        if not status.current:
            self.trip("G3", "the status block is of another layout")
            return
        if self.reference is None:
            self.reference = (now, status)
        span = now - self.reference[0]
        if span >= MIN_BEAT_SPAN:
            stuck = [
                name
                for name in framework_status.stalled(self.reference[1], status)
                if name in PERIODIC
            ]
            if stuck:
                self.trip("G3", f"no beat of {', '.join(stuck)} in {span:.1f} s")
            self.reference = (now, status)

    def poll_sources(self) -> None:
        self.sources.poll()
        for line in self.sources.log_lines:
            if names.is_fault(line):
                self.trip("G4", line.strip())

    def run(self, frames: timecontrol.Frames | None) -> float:
        """Drive the timeline; the emulated seconds it covered."""
        scenario, session = self.world.scenario, self.world.session
        origin = session.emulated()
        deadline = time.monotonic() + scenario.run.seconds * WALL_PER_EMULATED + WALL_SLACK
        record, checkpoints = scenario.record, self.checkpoints(origin)
        next_shot = record.shots_every
        started: set[int] = set()
        moment = 0.0
        for moment, kind, index in scenario.timeline():
            now = self.advance(origin, moment, frames, deadline)
            if kind == model.STEP:
                if fire(self.world, scenario.step[index], frames):
                    self.area = session.game.area_index
            else:
                if frames is None:
                    with session.client.paused():
                        self.sample(moment, now)
                else:
                    self.sample(moment, now)
                self.poll_sources()
                if checkpoints is not None:
                    checkpoints.tick()
            if moment >= next_shot and record.shots_keep:
                self.shoot(moment)
                next_shot = moment + record.shots_every
            self.film(moment, started)
            if self.stopped:
                break
        self.emulated = session.emulated() - origin
        return max(moment, self.emulated)

    def checkpoints(self, origin: float) -> timecontrol.Checkpoints | None:
        every = self.world.scenario.record.checkpoints
        if not every:
            return None
        return timecontrol.Checkpoints(self.world.session, self.out / "checkpoints", every=every)

    def advance(
        self, origin: float, moment: float, frames: timecontrol.Frames | None, deadline: float
    ) -> float:
        """Let the game run until `moment` emulated seconds after `origin`; the seconds since
        `origin` it then measures, past `moment` after a step that overran."""
        session = self.world.session
        while (now := session.emulated() - origin) < moment - 1e-6:
            if time.monotonic() > deadline:
                raise RunError(f"the run took longer than the wall limit at {now:.1f} s")
            if frames is not None:
                for guard in self.held:
                    guard.once(now)
                frames.step(max(1, round((moment - now) * FRAMES_PER_SECOND)))
                continue
            rate = self.rate()
            session.sleep(max(0.01, 0.8 * (moment - now) / rate))
        return now

    def rate(self) -> float:
        speed = self.world.scenario.run.speed
        return 8.0 if speed == "fast" else max(int(speed), 1) / 100.0

    def shoot(self, moment: float) -> None:
        path = self.out / SHOTS_DIR / f"{len(self.shots):04d}-{moment:.1f}s.png"
        self.shots.append(self.world.rig.shot(path))
        while len(self.shots) > self.world.scenario.record.shots_keep:
            self.shots.pop(0).unlink(missing_ok=True)

    def film(self, moment: float, started: set[int]) -> None:
        for index, (first, last) in enumerate(self.world.scenario.record.film):
            if index not in started and moment >= first:
                started.add(index)
                folder = self.out / FILM_DIR / f"{index:02d}"
                worker = threading.Thread(
                    target=self.world.rig.film,
                    args=(folder, last - first, FILM_FPS),
                    name="mhfu-film",
                    daemon=True,
                )
                worker.start()
                self.films.append(worker)


# --- one run, and the file ---


def _modules() -> dict[str, str]:
    found = {}
    for name in ("mhfu", "mhfu-live", "ppsspp-debug"):
        try:
            found[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return found


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _relative(paths: Sequence[Path], out: Path) -> list[str]:
    return [path.relative_to(out).as_posix() for path in paths if path.exists()]


@dataclass
class Outcome:
    """What a run found, as far as it got."""

    started: Started | None = None
    first: FrameworkStatus | None = None
    last: FrameworkStatus | None = None
    trips: list[verdict.GuardTrip] = field(default_factory=list)
    checks: list[verdict.CheckResult] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    counts: dict[str, int | None] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    shots: list[str] = field(default_factory=list)
    """Screenshots of the run; kept only when it does not pass."""
    emulated: float = 0.0
    series_sha256: str = ""
    census: hits.Census | None = None
    error: bool = False
    """The run raised before it could judge: the verdict is `error`."""


def _lockstep(world: World, started: Started | None, stack: ExitStack) -> timecontrol.Frames:
    """The CPU stopped on the start's state loaded again, so setup, the file's acts and the
    guards' writes land before the first frame the run steps, alike in every run."""
    if started is None:
        raise RunError("a lockstep run needs the state it started from")
    stack.callback(world.session.client.resume)  # after the seam's breakpoint is gone
    frames = stack.enter_context(timecontrol.Frames(world.session))
    world.rig.load(started.state)
    return frames


def _execute(
    world: World, launcher: Launcher, out: Path, seed: int | None, outcome: Outcome
) -> None:
    """Setup, then the run phase, then the verdicts, into `outcome`."""
    scenario, session = world.scenario, world.session
    address = framework_status.locate(session.mem) if scenario.has_framework else None
    if scenario.has_framework and address is None:
        raise RunError("no framework status block after the start")
    log_file = framework_log(launcher)
    with ExitStack() as stepped:
        frames = _lockstep(world, outcome.started, stepped) if scenario.run.lockstep else None
        setup(world)
        if address is not None:
            outcome.first = framework_status.read(session.mem, address)
        spec = scenario.player
        if spec.pin or spec.cull_small:
            world.rig.pin(spec.pin, cull=spec.cull_small)
        held = world.rig.guards if frames is not None else []
        with Sources(session, scenario, log_file, world.monsters) as sources, ExitStack() as stack:
            execution = Execution(world, sources, out, address, held=held)
            if frames is None:
                for guard in world.rig.guards:
                    stack.enter_context(guard)
            begin(world, seed)
            try:
                execution.run(frames)
            finally:  # a debugger failure mid-run still reports how far it got
                outcome.emulated = execution.samples[-1].time if execution.samples else 0.0
                outcome.shots = _relative(execution.shots, out)
            sources.poll()
            outcome.counts, outcome.log = sources.counts(), sources.log_lines
            outcome.census = sources.census()
            outcome.log += [f"census: {warning}" for warning in sources.census_warnings]
    metrics = verdict.compute_metrics(scenario, execution.samples, outcome.counts)
    scope = execution.scope(execution.emulated, execution.final_status, metric_scope(metrics))
    final = {
        text: Expression(text, scenario.context(at_end=True)).evaluate(scope)
        for text in scenario.at_end()
    }
    for thread in execution.films:
        thread.join()
    outcome.metrics = metrics
    outcome.checks = verdict.evaluate(scenario, execution.samples, outcome.counts, final)
    outcome.trips = list(execution.trips)
    outcome.last, outcome.emulated = execution.final_status, execution.emulated
    outcome.shots = _relative(execution.shots, out)
    outcome.artifacts = _relative(sorted((out / FILM_DIR).glob("*")), out)
    outcome.artifacts += _write_records(scenario, execution.samples, outcome.census, out)
    outcome.series_sha256 = verdict.series_sha256(execution.samples)


def _write_records(
    scenario: model.Scenario,
    samples: Sequence[verdict.Sample],
    census: hits.Census | None,
    out: Path,
) -> list[str]:
    """`series.jsonl` (a line per sample) and `census.json` of the `[record]` table, into `out`;
    the file names written."""
    written = []
    if scenario.record.series:
        rows = (
            {"t": sample.time, **{text: sample.values.get(text) for text in scenario.record.series}}
            for sample in samples
        )
        lines = (json.dumps(row, default=repr) for row in rows)
        (out / SERIES_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(SERIES_FILE)
    if census is not None:
        document = {"label": scenario.record.census, **census.to_json()}
        (out / CENSUS_FILE).write_text(json.dumps(document), encoding="utf-8")
        written.append(CENSUS_FILE)
    return written


def _debugger_state(started: Started | None) -> str:
    """Where the CPU stands after a debugger failure, for the log: stepping, pc, breakpoints."""
    if started is None:
        return "debugger state: no session"
    try:
        client = started.rig.session.client
        status = client.status()
        stops = [hex(stop.address) for stop in client.breakpoints()]
    except (DebuggerError, Disconnected, TimeoutError) as error:
        return f"debugger state: unreadable ({error})"
    return (
        f"debugger state: stepping {status.stepping}, pc {status.pc or 0:#x}, breakpoints {stops}"
    )


@dataclass(frozen=True)
class Context:
    """What a run's result records about the run's inputs."""

    scenario: model.Scenario
    source: Path
    launcher: Launcher
    name: str
    manifest: Mapping[str, str]
    emulator: tuple[str, str]
    began: float


def _one_run(
    scenario: model.Scenario,
    source: Path,
    launcher: Launcher,
    root: Path,
    out: Path,
    *,
    cold: bool,
    seed: int | None,
    port: Path | None,
) -> Result:
    """One run of the scenario; a failure to measure is in the result, never raised."""
    began = time.monotonic()
    notes: list[str] = []
    manifest, name = _build(scenario, launcher, root, port)
    emulator = cache.emulator_identity(launcher)
    context = Context(scenario, source, launcher, name, manifest, emulator, began)
    outcome = Outcome()
    try:
        outcome.started = start(
            scenario,
            launcher,
            name,
            manifest.get(checkout.PRX_NAME),
            cold=cold,
            root=root,
            log=notes.append,
        )
        world = _world(outcome.started.rig, scenario, root, port)
        _execute(world, launcher, out, seed, outcome)
    except (DebuggerError, Disconnected, TimeoutError) as error:
        notes.append(f"debugger: {error}")
        notes.append(_debugger_state(outcome.started))
        outcome.trips = [verdict.GuardTrip("G5", str(error))]
        launcher.stop()  # the lane restarts before its next run
    except (RunError, LookupError, RuntimeError, ValueError, OSError) as error:
        notes.append(f"{type(error).__name__}: {error}")
        outcome.error = True
    finally:
        if outcome.started is not None:
            outcome.started.rig.close()
    result = _result(context, outcome, notes)
    if result.verdict == "pass":
        shutil.rmtree(out / SHOTS_DIR, ignore_errors=True)  # kept for a run that does not pass
    return result


def _result(context: Context, outcome: Outcome, notes: list[str]) -> Result:
    """The Result of a run: `error` for one that raised, else the verdict of checks and guards."""
    scenario, launcher, started = context.scenario, context.launcher, outcome.started
    run_verdict = "error" if outcome.error else verdict.run_verdict(outcome.checks, outcome.trips)
    return Result(
        scenario=ScenarioRef(
            str(context.source), _sha256(context.source.read_bytes()), scenario.name
        ),
        build=BuildRef(dict(context.manifest), context.manifest.get(checkout.PRX_NAME), _modules()),
        emulator=EmulatorRef(
            "docker" if launcher.docker else "local",
            launcher.lane,
            context.emulator[0],
            context.emulator[1],
        ),
        save_sha256=cache.save_digest(launcher.stick()),
        start=StartRef(
            started.mode if started else "cold",
            context.name,
            started.ready_seconds if started else 0.0,
            started.fallback if started else None,
        ),
        clock=ClockRef(outcome.emulated, time.monotonic() - context.began, scenario.run.speed),
        verdict=run_verdict,
        guards=[GuardReport(trip.guard, trip.reason) for trip in outcome.trips],
        checks=outcome.checks,
        metrics=outcome.metrics,
        counts=outcome.counts,
        framework=FrameworkRef(status_fields(outcome.first), status_fields(outcome.last)),
        log=[*notes, *outcome.log],
        artifacts=outcome.artifacts + ([] if run_verdict == "pass" else outcome.shots),
        series_sha256=outcome.series_sha256,
    )


def routes_over_exits(scenario: model.Scenario) -> bool:
    """A start point, a player point or a `goto` step: routes read from the extracted game."""
    return (
        scenario.start.point is not None
        or scenario.player.point is not None
        or any(step.rig == "goto" for step in scenario.step)
    )


def run_file(
    path: str | Path,
    *,
    lane: int | None,
    out: Path,
    cold: bool = False,
    repeat: int = 1,
    seed: int | None = None,
    launcher: Launcher | None = None,
    root: Path | None = None,
    port: Path | None = None,
) -> Result:
    """Run the scenario at `path` in `lane` (or `launcher`'s emulator), writing `result.json` to
    `out`; with more than one run, each run's to `out/run-N/` and the verdict is the file's
    `pass` rule over them, the metrics staying per run.

    `port` is a port manifest: the file's `port = true` monster is that port, built once and
    ridden; without it the file runs the native host. A file with no such monster takes no port.

    `repeat` is a minimum: a file's own `repeat` applies too. `cold` and the file's `cold` force a
    cold boot. Raises `model.ScenarioError` for a file that does not check; the offline checks the
    model leaves to the runner are `check`.
    """
    root = Path.cwd() if root is None else root
    scenario = model.load(path)
    if found := check(scenario, root):
        raise model.ScenarioError("\n".join(found))
    if port is not None and not scenario.takes_port:
        raise model.ScenarioError(f"{path}: {NO_PORT}")
    if port is not None and not resolve(str(port), root).is_file():
        raise model.ScenarioError(f"port {port}: no such manifest under {root}")
    base = launcher or Launcher.from_env()
    launcher = dataclasses.replace(base, lane=lane) if lane is not None else base
    if routes_over_exits(scenario):
        Extracted.find(None)  # a missing extracted game fails here, not a minute into a boot
    if launcher.docker and scenario.record.checkpoints:
        raise ValueError(
            "checkpoints need a directory the emulator and this process share: not docker"
        )
    out = outside_repos(out)
    runs = max(repeat, scenario.run.repeat)
    source = Path(path)
    results: list[Result] = []
    for number in range(1, runs + 1):
        run_out = out if runs == 1 else out / f"run-{number}"
        run_out.mkdir(parents=True, exist_ok=True)
        result = _one_run(
            scenario,
            source,
            launcher,
            root,
            run_out,
            cold=cold or scenario.run.cold,
            seed=seed,
            port=port,
        )
        (run_out / "result.json").write_text(dumps_result(result), encoding="utf-8")
        results.append(result)
        if result.verdict == "error":
            break
    final = results[-1]
    if runs > 1:
        final = dataclasses.replace(
            final,
            verdict=verdict.aggregate([each.verdict for each in results], scenario.run.pass_rule),
            artifacts=[f"run-{index}/result.json" for index in range(1, len(results) + 1)],
        )
        (out / "result.json").write_text(dumps_result(final), encoding="utf-8")
    if final.verdict == "pass" and scenario.record.checkpoints:
        shutil.rmtree(out / "checkpoints", ignore_errors=True)
    return final
