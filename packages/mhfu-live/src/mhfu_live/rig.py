# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A live experiment set up without a human: the game booted fast or loaded from a savestate,
the player and a big monster put where the test needs them, the player kept alive.

    with Rig.open(state=6) as rig:    # MHFU_LANE's PPSSPP_STATE/ULES01213_1.01_6.ppst
        rig.teleport(6400, 7800)
        tigrex = rig.summon(distance=600)
        with rig.pin_hp(cull=True):
            rig.hold()                # its AI script waits; reactions still play
            rig.aim(44)               # the tail tip straight ahead, then press triangle
            ...

Every write to a monster here is one-shot: a big monster maintained per tick stops fighting.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING

from mhfu import addresses
from mhfu.files import Extracted
from mhfu.memory import Unmapped
from mhfu.points import Vec3
from mhfu.scenario.names import SUMMON_DISTANCE
from mhfu.structs import DRAW_GATE, BigMonster
from mhfu.writes import Pushed
from mhfu_ai_script import brainfile, build
from PIL import Image, ImageDraw, ImageFont
from ppsspp_debug import DebuggerError, Disconnected, Lane, find_debuggers

from mhfu_live import boot, quests, route, script_push, survival
from mhfu_live import stick as stick_module
from mhfu_live.session import Launcher, Session
from mhfu_live.teleport import OffFloor, floor, loaded_player, teleport

if TYPE_CHECKING:
    from mhfu.points import Point

    from mhfu_live import navigation

__all__ = [
    "AIM_DISTANCE",
    "HOLD",
    "Rig",
    "SHEET_COLUMNS",
    "aim",
    "big_monsters",
    "film",
    "hold",
    "pin_hp",
    "running",
    "shot",
    "state_file",
    "summon",
]

Log = Callable[[str], None]

GAME_VERSION = "1.01"
"""The disc version PPSSPP puts in a savestate's name, after GAME_ID."""
TURN = 0x10000
"""ENTITY.YAW units in a full turn."""
AIM_DISTANCE = 170.0
"""From the player to the bone `aim` puts ahead: a weapon's first swing reaches it."""
HOLD = 0x7FFF
"""ENTITY.SCRIPT_WAIT `hold` writes: AI frames, ~18 minutes."""
SETTLE = 0.3
"""Seconds for the pose to follow a monster's turned YAW."""
BEARING_STEP = 30.0
"""Degrees a summon turns when the floor ends along its bearing."""
DRAWN_FOR = 0.5
"""Seconds SKIP_DRAW must stay clear before a summon counts as drawn."""
SHEET_COLUMNS = 6
"""Frames across a film's contact sheet."""


def running(launcher: Launcher) -> bool:
    """An emulator runs in the lane, the container, or on this machine outside a lane."""
    if launcher.docker:
        return launcher.docker_emulator().running()
    if launcher.lane is not None:
        return bool(Lane(launcher.lane).debuggers())
    return bool(find_debuggers())


def state_file(slot: int, lane: int) -> Path:
    """Savestate slot `slot` on a lane's memory stick (the PPSSPP menu numbers it slot + 1)."""
    return Lane(lane).stick / "PPSSPP_STATE" / f"{addresses.GAME_ID}_{GAME_VERSION}_{slot}.ppst"


def big_monsters(session: Session) -> list[BigMonster]:
    """Registry entities of a quest target species or a known big-monster class."""
    targets = session.game.quest.target_species - {0}
    return [
        BigMonster(session.mem, monster.base)
        for monster in session.game.monsters().values()
        if survival.is_big(monster, targets)
    ]


def _first(session: Session, monster: BigMonster | None) -> BigMonster:
    if monster is not None:
        return monster
    found = big_monsters(session)
    if not found:
        raise LookupError("no big monster in the entity registry")
    return found[0]


@dataclass(frozen=True)
class Summoned:
    monster: BigMonster
    position: Vec3
    distance: float
    """From the player, in x and z."""
    drawn: bool
    """VISIBILITY_GATE drew it for DRAWN_FOR seconds."""


def summon(
    session: Session,
    monster: BigMonster | None = None,
    *,
    distance: float = SUMMON_DISTANCE,
    bearing: float | None = None,
    timeout: float = 3.0,
) -> Summoned:
    """Move a big monster (the first by default) `distance` from the player, facing the player.

    `bearing` is degrees in the game's atan2(dx, dz), by default the way the player faces;
    where the floor ends along it the bearing turns in BEARING_STEP steps. One relocation and
    one visibility fix (ENTITY.SECTION, DRAW_GATE), then the draw is read back from memory.
    """
    player = loaded_player(session)
    monster = _first(session, monster)
    player_x, player_y, player_z = player.position
    ground = floor(session)
    start = math.degrees(player.facing) if bearing is None else bearing
    for step in range(int(360 / BEARING_STEP)):
        turn = (step + 1) // 2 * BEARING_STEP * (1 if step % 2 else -1)
        angle = math.radians(start + turn)
        x, z = player_x + distance * math.sin(angle), player_z + distance * math.cos(angle)
        y = ground.height(x, z, near=player_y)
        if y is not None:
            break
    else:
        raise OffFloor(f"no floor {distance:.0f} from the player in any direction")
    monster.position = (x, y, z)
    monster.yaw = round(math.atan2(player_x - x, player_z - z) / math.tau * TURN) % TURN
    area = session.game.area_index
    if monster.section != area:
        monster.section = area
    flags = monster.flags
    if not flags & DRAW_GATE:
        monster.flags = flags | DRAW_GATE
    drawn = _drawn(session, monster, timeout)
    return Summoned(monster, (x, y, z), math.hypot(x - player_x, z - player_z), drawn)


def _drawn(session: Session, monster: BigMonster, timeout: float) -> bool:
    try:
        session.wait(lambda: session.holds(lambda: monster.drawn, DRAWN_FOR), timeout, "the draw")
    except TimeoutError:
        return False
    return True


def hold(session: Session, monster: BigMonster | None = None) -> BigMonster:
    """Stop a big monster's AI script choosing its next move (the first by default).

    It ends what it is doing and waits in a hub; its reactions (flinch, break, tail cut) still
    play, and the first one ends the hold: the reaction zeroes SCRIPT_WAIT.
    """
    monster = _first(session, monster)
    monster.script_wait = HOLD
    return monster


def aim(
    session: Session,
    bone: int,
    monster: BigMonster | None = None,
    *,
    distance: float = AIM_DISTANCE,
    turn: bool = True,
) -> Vec3:
    """Put the player `distance` before a big monster's `bone`, facing it.

    A teleport keeps the player's facing, so the bone ends up straight ahead; it lands on the
    floor nearest the monster's height, not a ledge above it. With `turn` the monster is turned
    first so the bone is on the player's side of its body (a tail end-on).
    """
    player, monster = loaded_player(session), _first(session, monster)
    facing = player.facing
    if turn:
        monster_x, _, monster_z = monster.position
        bone_x, _, bone_z = monster.joint(bone)
        miss = facing + math.pi - math.atan2(bone_x - monster_x, bone_z - monster_z)
        monster.yaw = (monster.yaw + round(miss / math.tau * TURN)) % TURN
        session.sleep(SETTLE)
    bone_x, _, bone_z = monster.joint(bone)
    return teleport(
        session,
        bone_x - distance * math.sin(facing),
        bone_z - distance * math.cos(facing),
        monster.position[1],
    )


def pin_hp(
    session: Session, health: int | None = None, *, tick: float = 0.5, cull: bool = False
) -> survival.Guard:
    """A Guard holding the player's HP (the maximum by default) and the quest clock, and with
    `cull` no small monster in the player's section; enter it to start, leave it to stop. Big
    monsters stay free to attack."""
    pinned = loaded_player(session).max_hp if health is None else health
    return survival.Guard(session, health=pinned, calm_monsters=False, cull_small=cull, tick=tick)


# After a launch with a state, memory is read only with the CPU stopped: PPSSPP deadlocks on a
# read that waits for the CPU to stop while the queued load reinitialises memory, which it does
# when the state's memory size is not the boot's (a plugin.ini `memory =` line).


def _paused(session: Session) -> bool:
    """Stopped the CPU; False while PPSSPP says it has not started."""
    try:
        session.client.pause()
    except DebuggerError as error:
        if error.message != "CPU not started":
            raise
        return False
    return True


def _loaded(session: Session) -> bool:
    """The player is in memory; False while memory is not up."""
    try:
        return session.game.player.loaded
    except Unmapped:
        return False


class Rig:
    """A game set up for an experiment, and cleaned up after: its pins stopped, the game's own
    rate back if it fast-forwarded.

    The emulator keeps running unless `stop_on_exit`, so the next rig attaches in a second.
    """

    def __init__(self, session: Session, launcher: Launcher | None = None) -> None:
        self.session = session
        self.launcher = launcher or Launcher.from_env()
        self.guards: list[survival.Guard] = []
        self.fast = False

    @classmethod
    def open(
        cls,
        launcher: Launcher | None = None,
        *,
        state: int | str | Path | None = None,
        quest: str | None = None,
        rank: int | str = 0,
        fast: bool = True,
        stop_on_exit: bool = False,
        log: Log | None = None,
    ) -> Rig:
        """The game in `launcher`'s lane: loaded from `state` (a slot on the lane's stick, or a
        path), cold booted into `quest` at `rank`, or as it runs (started if it does not).

        A state loads into a running game in a fraction of a second, and relaunches it when the
        load fails. A cold boot fast-forwards up to the base camp; plugins load only on one.
        """
        launcher = launcher or Launcher.from_env()
        if state is not None and quest is not None:
            raise ValueError("a state or a quest, not both")
        if quest is not None:
            rig = cls(Session.launch(launcher, cold=True, stop_on_exit=stop_on_exit), launcher)
            try:
                with boot.fast_forward(rig.session, fast):
                    boot.to_village(rig.session)
                    quests.take(rig.session, rank, quest, log=log)
            except BaseException:
                rig.close()
                raise
            return rig
        if state is None:
            return cls(Session.launch(launcher, stop_on_exit=stop_on_exit), launcher)
        path = cls.state_path(launcher, state)
        if running(launcher):
            rig = cls(Session.launch(launcher, stop_on_exit=stop_on_exit), launcher)
            try:
                rig.load(path)
                return rig
            except (DebuggerError, TimeoutError):
                rig.session.close()
        session = Session.launch(launcher, state=path, stop_on_exit=stop_on_exit)
        try:
            session.wait(lambda: _paused(session), 10.0, "the CPU to stop")
            try:
                session.wait(lambda: _loaded(session), 30.0, "the player after the load")
            finally:
                session.client.resume()
        except BaseException:
            session.close()
            raise
        return cls(session, launcher)

    @classmethod
    def attach(cls, launcher: Launcher | None = None) -> Rig:
        """The game already running in `launcher`'s lane; never starts one."""
        launcher = launcher or Launcher.from_env()
        if not running(launcher):
            where = f"lane {launcher.lane}" if launcher.lane is not None else "this machine"
            raise ConnectionError(f"no game running in {where}")
        return cls(Session.launch(launcher), launcher)

    @staticmethod
    def state_path(launcher: Launcher, state: int | str | Path) -> Path:
        """A slot number (needs a lane) or a path, as the emulator sees it."""
        if isinstance(state, Path) or not str(state).isdigit():
            return Path(str(state))
        if launcher.lane is None:
            raise ValueError("a savestate slot needs a lane; give a path")
        return state_file(int(state), launcher.lane)

    def load(self, state: int | str | Path) -> None:
        """Load a savestate into the running game; a framework plugin stops until a cold boot."""
        self.session.client.load_state(self.state_path(self.launcher, state))
        self.session.wait(
            lambda: self.session.game.player.loaded, 10.0, "the player after the load"
        )

    def save(self, state: int | str | Path) -> Path:
        path = self.state_path(self.launcher, state)
        self.session.client.save_state(path)
        return path

    def speed(self, *, fast: bool = False) -> bool:
        """Fast-forward, or the game's own rate; False on a PPSSPP that cannot."""
        done = boot.set_fast(self.session, fast)
        self.fast = fast and done
        return done

    def teleport(self, x: float, z: float, near: float | None = None) -> Vec3:
        return teleport(self.session, x, z, near)

    def summon(
        self,
        monster: BigMonster | None = None,
        *,
        distance: float = SUMMON_DISTANCE,
        bearing: float | None = None,
    ) -> Summoned:
        return summon(self.session, monster, distance=distance, bearing=bearing)

    def hold(self, monster: BigMonster | None = None) -> BigMonster:
        return hold(self.session, monster)

    def aim(
        self,
        bone: int,
        monster: BigMonster | None = None,
        *,
        distance: float = AIM_DISTANCE,
        turn: bool = True,
    ) -> Vec3:
        return aim(self.session, bone, monster, distance=distance, turn=turn)

    def pin_hp(
        self, health: int | None = None, *, tick: float = 0.5, cull: bool = False
    ) -> survival.Guard:
        """`pin_hp`, stopped with the rig if it is still running."""
        guard = pin_hp(self.session, health, tick=tick, cull=cull)
        self.guards.append(guard)
        return guard

    def pin(
        self,
        what: Collection[str] = ("health", "clock"),
        *,
        cull: bool = False,
        tick: float = 0.5,
    ) -> survival.Guard:
        """A Guard to enter, holding `what` ("health" at the maximum, "clock", "sharpness") and
        with `cull` no small monster; stopped with the rig."""
        held = set(what)
        guard = survival.Guard(
            self.session,
            health=loaded_player(self.session).max_hp if "health" in held else None,
            timer="clock" in held,
            sharpness="sharpness" in held,
            calm_monsters=False,
            cull_small=cull,
            tick=tick,
        )
        self.guards.append(guard)
        return guard

    def rewrite_mod(self, name: str, replacement: str | Path) -> Path:
        """Copy the file `replacement` over the mod `name` (relative to the mods directory) on
        this launcher's stick: new content and its own modification time, so the framework's
        hot reload picks it up."""
        relative = f"{stick_module.MODS_DIR}/{name}"
        data = Path(replacement).read_bytes()
        stick_module.install(self.launcher.stick(), {relative: data}, exclusive=False)
        return stick_module.framework_dir(self.launcher.stick()) / relative

    def push_brain(self, brain_file: str | Path, *, timeout: float = script_push.TIMEOUT) -> Pushed:
        """`mhfu brain push --doc`: the brain file's row built and put into the running game."""
        document = brainfile.load(Path(brain_file))
        built = build.compile(document, Extracted.find(None), document.overlay)
        if built.image is None:
            raise ValueError(f"{brain_file}: the build has errors, so there is nothing to push")
        return script_push.push(self.session, built.program, built.image, timeout=timeout)

    def close(self) -> None:
        for guard in self.guards:
            guard.__exit__(None, None, None)
        if self.fast:
            with suppress(Disconnected):
                boot.set_fast(self.session, False)
        self.session.close()

    def __enter__(self) -> Rig:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def goto(self, point: Point, plan: route.Map, log: Log | None = None) -> Vec3:
        """`route.goto`: the hunter on the floor at `point`, one area change away at most."""
        return route.goto(self.session, point, plan, log)

    def walk(
        self, point: Point, plan: route.Map, climbs: Sequence[Point] = (), log: Log | None = None
    ) -> navigation.Walk:
        """`route.walk`: walked to `point`, exit to exit, taking the ledges in `climbs`."""
        return route.walk(self.session, point, plan, climbs, log=log)

    def shot(self, path: str | Path, scale: int = 1) -> Path:
        return shot(self.session, path, scale)

    def film(
        self,
        folder: str | Path,
        seconds: float,
        fps: float,
        *,
        scale: int = 1,
        columns: int = SHEET_COLUMNS,
    ) -> Film:
        return film(self.session, folder, seconds, fps, scale=scale, columns=columns)


def shot(session: Session, path: str | Path, scale: int = 1) -> Path:
    """The frame on screen as a PNG at `path`, while the game runs: at most `scale` times
    480x272, 0 for the render size. PPSSPP on this machine or in a lane; the modkit's build."""
    out = Path(path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    session.client.save_screenshot(out, scale)
    return out


@dataclass(frozen=True)
class Film:
    frames: list[Path]
    times: list[float]
    """Seconds from the first frame, when each was asked for."""
    costs: list[float]
    """Seconds each shot took to answer."""
    speed: float
    """The game's speed as a multiple of real time over PPSSPP's last whole second of rates:
    the last second of filming, in a film of 2 s or more."""
    sheet: Path

    @property
    def fps(self) -> float:
        """Frames per second achieved."""
        span = self.times[-1] - self.times[0] if len(self.times) > 1 else 0.0
        return (len(self.times) - 1) / span if span else 0.0


def film(
    session: Session,
    folder: str | Path,
    seconds: float,
    fps: float,
    *,
    scale: int = 1,
    columns: int = SHEET_COLUMNS,
) -> Film:
    """`seconds` of shots `1 / fps` apart in `folder` (0000.png, ...), and sheet.png of them all.

    A shot answering late skips the slots that pass meanwhile; `Film.fps` is the rate achieved.
    """
    if seconds <= 0 or fps <= 0:
        raise ValueError("a film needs seconds and fps above 0")
    out = Path(folder).resolve()
    out.mkdir(parents=True, exist_ok=True)
    frames: list[Path] = []
    times: list[float] = []
    costs: list[float] = []
    start, slot = session.now(), 0
    while (due := slot / fps) < seconds:
        if (wait := start + due - session.now()) > 0:
            session.sleep(wait)
        asked = session.now()
        frames.append(shot(session, out / f"{len(frames):04d}.png", scale))
        times.append(asked - start)
        costs.append(session.now() - asked)
        slot = max(slot + 1, round((session.now() - start) * fps))
    speed = session.client.frame_stats().speed
    labels = [f"{index}  {timestamp:.2f}s" for index, timestamp in enumerate(times)]
    sheet = contact_sheet(frames, out / "sheet.png", labels, columns)
    return Film(frames, times, costs, speed, sheet)


def contact_sheet(
    frames: Sequence[Path], out: Path, labels: Sequence[str], columns: int = SHEET_COLUMNS
) -> Path:
    """`frames` in rows of `columns` on one PNG, each labelled in its top left corner."""
    images: list[Image.Image] = []
    for frame in frames:
        with Image.open(frame) as opened:
            images.append(opened.convert("RGB"))
    width, height = images[0].size
    gap = 2
    cols = min(columns, len(images))
    rows = math.ceil(len(images) / cols)
    sheet = Image.new("RGB", (cols * (width + gap) - gap, rows * (height + gap) - gap))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=max(12, height // 12))
    for index, (image, label) in enumerate(zip(images, labels, strict=True)):
        x, y = index % cols * (width + gap), index // cols * (height + gap)
        sheet.paste(image, (x, y))
        left, top, right, bottom = draw.textbbox((x + 4, y + 3), label, font=font)
        draw.rectangle((left - 3, top - 2, right + 3, bottom + 2), fill="black")
        draw.text((x + 4, y + 3), label, fill="white", font=font)
    sheet.save(out)
    return out
