# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu rig`: set up a live experiment in a running game (`mhfu_live.rig`).

    mhfu rig load 6 --lane 1          # savestate slot 6 of lane 1's stick, or a path
    mhfu rig where
    mhfu rig teleport 6400 7800
    mhfu rig summon --distance 500
    mhfu rig pin --seconds 60 --cull                  # and no small monster in the section
    mhfu rig hold                                     # its AI script waits; reactions play
    mhfu rig aim 44                                   # the player before that bone, facing it
    mhfu rig speed fast
    mhfu rig points --map maps/snow                   # the named points of a map document
    mhfu rig goto wall --map maps/snow                # one area change, then onto the floor
    mhfu rig walk camp_gate wall --map maps/snow      # walked, exit to exit
    mhfu rig shot shots/now.png                       # the frame on screen, the game running on
    mhfu rig film shots/charge --seconds 3 --fps 10   # 0000.png ... and sheet.png of them all

A cold boot into a quest is `mhfu go-on-quest`, which fast-forwards too. A map document is the
studio's (`map.toml` or its folder), by default `MHFU_MAP`.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import points as map_points
from mhfu.files import Extracted
from mhfu.points import Point
from mhfu.stage import NotLoaded, map_manager
from mhfu.structs import BigMonster
from ppsspp_debug import DebuggerError, Unsupported

from mhfu_live import boot, navigation, route, survival
from mhfu_live.cli.live import launcher, launcher_args
from mhfu_live.rig import AIM_DISTANCE, SHEET_COLUMNS, Rig, big_monsters
from mhfu_live.teleport import OffFloor, floor

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("rig", help="set up a live experiment: load, teleport, summon, pin HP")
    cmds = parser.add_subparsers(dest="rig_command", required=True, metavar="COMMAND")

    def command(name: str, help: str) -> argparse.ArgumentParser:
        command_parser = cmds.add_parser(name, help=help)
        launcher_args(command_parser)
        return command_parser

    command_parser = command("load", "load a savestate: into the running game, else at launch")
    command_parser.add_argument("state", help="slot number on the lane's stick, or a path")
    command_parser.set_defaults(run=load)
    command_parser = command("save", "save a savestate")
    command_parser.add_argument("state", help="slot number on the lane's stick, or a path")
    command_parser.set_defaults(run=save)
    command("where", "the stage, the player and the floor below, the big monsters").set_defaults(
        run=where
    )
    command_parser = command("teleport", "put the player on the floor at x, z of this stage")
    command_parser.add_argument("x", type=float)
    command_parser.add_argument("z", type=float)
    command_parser.add_argument(
        "--near", type=float, help="of several floors there, the one nearest this y"
    )
    command_parser.set_defaults(run=teleport)
    command_parser = command(
        "summon", "move a big monster next to the player and check it is drawn"
    )
    command_parser.add_argument("--distance", type=float, default=600.0)
    command_parser.add_argument(
        "--bearing", type=float, help="degrees; default the way the player faces"
    )
    _slot_arg(command_parser)
    command_parser.set_defaults(run=summon)
    command_parser = command(
        "hold", "stop a big monster's AI script choosing; its next reaction ends it"
    )
    _slot_arg(command_parser)
    command_parser.set_defaults(run=hold)
    command_parser = command("aim", "put the player before a big monster's bone, facing it")
    command_parser.add_argument("bone", type=int)
    command_parser.add_argument("--distance", type=float, default=AIM_DISTANCE)
    command_parser.add_argument(
        "--no-turn", dest="turn", action="store_false", help="leave the monster's yaw"
    )
    _slot_arg(command_parser)
    command_parser.set_defaults(run=aim)
    command_parser = command("pin", "hold the player's HP and the quest clock until ctrl-c")
    command_parser.add_argument("--hp", type=int, help="default: the maximum")
    command_parser.add_argument("--seconds", type=float, help="stop after this long")
    _cull_arg(command_parser)
    command_parser.set_defaults(run=pin)
    command_parser = command("speed", "fast-forward, or the game's own rate")
    command_parser.add_argument("speed", choices=("fast", "normal"))
    command_parser.set_defaults(run=speed)
    command_parser = cmds.add_parser("points", help="the named points of a map document")
    _map_args(command_parser)
    command_parser.set_defaults(run=points)
    command_parser = command(
        "goto", "put the player at a named point, changing area first if need be"
    )
    command_parser.add_argument("point", nargs="?", help="a point's name in the map document")
    command_parser.add_argument(
        "--at", nargs=4, type=float, metavar=("STAGE", "X", "Y", "Z"), help="or here"
    )
    _map_args(command_parser)
    command_parser.set_defaults(run=goto)
    command_parser = command("walk", "walk the player to named points in turn, exit to exit")
    command_parser.add_argument(
        "point", nargs="+", help="points' names in the map document, in order"
    )
    command_parser.add_argument(
        "--no-guard", dest="guard", action="store_false", help="leave HP and the clock"
    )
    command_parser.add_argument(
        "--calm", action="store_true", help="also calm big monsters (their sight stays zero after)"
    )
    _cull_arg(command_parser)
    _map_args(command_parser)
    command_parser.set_defaults(run=walk)
    command_parser = command("shot", "the frame on screen to a PNG, while the game runs")
    command_parser.add_argument("path", type=Path)
    _scale_arg(command_parser)
    command_parser.set_defaults(run=shot)
    command_parser = command("film", "the frames on screen to PNGs, and a contact sheet of them")
    command_parser.add_argument("folder", type=Path)
    command_parser.add_argument("--seconds", type=float, default=3.0)
    command_parser.add_argument("--fps", type=float, default=10.0)
    command_parser.add_argument(
        "--columns", type=int, default=SHEET_COLUMNS, help="frames across the sheet"
    )
    _scale_arg(command_parser)
    command_parser.set_defaults(run=film)


def _slot_arg(command_parser: argparse.ArgumentParser) -> None:
    command_parser.add_argument(
        "--slot", type=int, help="its entity-registry slot; default the first"
    )


def _cull_arg(command_parser: argparse.ArgumentParser) -> None:
    command_parser.add_argument(
        "--cull", action="store_true", help="hold small monsters' HP at 0 in the player's section"
    )


def _monster(rig: Rig, slot: int | None) -> BigMonster | None:
    """The big monster in registry `slot`; None (the first) without one."""
    if slot is None:
        return None
    found = {monster.base: monster for monster in big_monsters(rig.session)}
    base = rig.session.game.registry[slot]
    if base not in found:
        raise LookupError(f"slot {slot} holds no big monster")
    return found[base]


def _fail(args: argparse.Namespace, error: Exception) -> int:
    print(f"mhfu rig {args.rig_command}: {error}", file=sys.stderr)
    return 1


def load(args: argparse.Namespace) -> int:
    try:
        with Rig.open(launcher(args), state=args.state) as rig:
            print(f"loaded {Rig.state_path(rig.launcher, args.state)}")
    except (ConnectionError, DebuggerError, RuntimeError, TimeoutError) as error:
        return _fail(args, error)
    return 0


def save(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            print(f"saved {rig.save(args.state)}")
    except (ConnectionError, DebuggerError) as error:
        return _fail(args, error)
    return 0


def where(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            session = rig.session
            game, player = session.game, session.game.player
            stage = map_manager(session.mem).stage
            print(f"stage st{stage:03d}, area {game.area_index}, screen {game.screen_state}")
            if not player.loaded:
                print("no player: loading or on a menu")
                return 0
            x, y, z = player.position
            try:
                under = floor(session).height(x, z, near=y)
            except NotLoaded as error:
                under = None
                print(f"floor: {error}")
            ground = f"{under:.1f}" if under is not None else "none"
            print(
                f"player ({x:.0f}, {y:.1f}, {z:.0f}) facing {math.degrees(player.facing):.0f}, "
                f"HP {player.health}/{player.max_hp}, floor {ground}"
            )
            for monster in big_monsters(session):
                monster_x, monster_y, monster_z = monster.position
                distance = math.hypot(monster_x - x, monster_z - z)
                print(
                    f"{monster.name} 0x{monster.base:08X} ({monster_x:.0f}, {monster_y:.0f}, "
                    f"{monster_z:.0f}), {distance:.0f} away, "
                    f"section {monster.section}, {'drawn' if monster.drawn else 'not drawn'}"
                )
    except ConnectionError as error:
        return _fail(args, error)
    return 0


def teleport(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            x, y, z = rig.teleport(args.x, args.z, args.near)
    except (ConnectionError, OffFloor, NotLoaded, RuntimeError) as error:
        return _fail(args, error)
    print(f"player -> ({x:.0f}, {y:.1f}, {z:.0f})")
    return 0


def summon(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            got = rig.summon(_monster(rig, args.slot), distance=args.distance, bearing=args.bearing)
            name = got.monster.name
    except (ConnectionError, LookupError, OffFloor, NotLoaded, RuntimeError) as error:
        return _fail(args, error)
    x, y, z = got.position
    drawn = "drawn" if got.drawn else "NOT drawn"
    print(f"{name} -> ({x:.0f}, {y:.0f}, {z:.0f}), {got.distance:.0f} away, {drawn}")
    return 0 if got.drawn else 1


def hold(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            monster = rig.hold(_monster(rig, args.slot))
            print(f"{monster.name} held: its AI script waits {monster.script_wait} AI frames")
    except (ConnectionError, LookupError, RuntimeError) as error:
        return _fail(args, error)
    return 0


def aim(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            x, y, z = rig.aim(
                args.bone, _monster(rig, args.slot), distance=args.distance, turn=args.turn
            )
    except (ConnectionError, LookupError, OffFloor, NotLoaded, RuntimeError) as error:
        return _fail(args, error)
    print(f"player -> ({x:.0f}, {y:.1f}, {z:.0f}), bone {args.bone} {args.distance:.0f} ahead")
    return 0


def pin(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig, rig.pin_hp(args.hp, cull=args.cull) as guard:
            print(f"HP pinned at {guard.health}; ctrl-c stops", flush=True)
            end = time.monotonic() + (args.seconds if args.seconds is not None else math.inf)
            try:
                while time.monotonic() < end:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
    except (ConnectionError, RuntimeError) as error:
        return _fail(args, error)
    print(guard.report())
    return 0


def speed(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(
            launcher(args)
        ).session as session:  # not the rig, which would undo a fast-forward
            if not boot.set_fast(session, args.speed == "fast"):
                return _fail(args, RuntimeError("this PPSSPP cannot; the modkit's build can"))
    except ConnectionError as error:
        return _fail(args, error)
    return 0


def _map_args(command_parser: argparse.ArgumentParser) -> None:
    command_parser.add_argument(
        "--map", type=Path, help="map document, map.toml or its folder (MHFU_MAP)"
    )
    command_parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")


def _points(args: argparse.Namespace) -> list[Point]:
    where = args.map or os.environ.get("MHFU_MAP")
    if where is None:
        raise FileNotFoundError("no map document: pass --map or set MHFU_MAP")
    return map_points.load(where)


def points(args: argparse.Namespace) -> int:
    try:
        found = _points(args)
    except (OSError, map_points.PointError) as error:
        return _fail(args, error)
    for point in found:
        x, y, z = point.position
        kind = f"climb {point.heading:.0f}" if point.kind == "climb" else point.kind
        note = f"  {point.note}" if point.note else ""
        print(f"{point.name:<20} st{point.stage:03d} ({x:.0f}, {y:.0f}, {z:.0f}) {kind}{note}")
    return 0


def _plan(rig: Rig, args: argparse.Namespace) -> route.Map:
    return route.Map.live(rig.session, Extracted.find(args.data))


def goto(args: argparse.Namespace) -> int:
    try:
        if args.at is not None:
            stage, x, y, z = args.at
            point = Point("--at", int(stage), (x, y, z))
        elif args.point is not None:
            point = map_points.find(_points(args), args.point)
        else:
            return _fail(args, ValueError("name a point or give --at"))
        with Rig.attach(launcher(args)) as rig:
            x, y, z = rig.goto(point, _plan(rig, args), log=print)
    except (
        OSError,
        KeyError,
        LookupError,
        map_points.PointError,
        RuntimeError,
        DebuggerError,
    ) as error:
        return _fail(args, error)
    print(f"player -> ({x:.0f}, {y:.1f}, {z:.0f})")
    return 0


def walk(args: argparse.Namespace) -> int:
    start = time.monotonic()

    def log(line: str) -> None:
        print(f"[{time.monotonic() - start:5.1f}s] {line}", flush=True)

    try:
        known = _points(args)
        targets = [map_points.find(known, name) for name in args.point]
        climbs = [climb_point for climb_point in known if climb_point.kind == "climb"]
        with Rig.attach(launcher(args)) as rig, ExitStack() as guard:
            if args.guard or args.calm or args.cull:
                guard.enter_context(
                    survival.Guard(rig.session, calm_monsters=args.calm, cull_small=args.cull)
                )
            plan = _plan(rig, args)
            for point in targets:
                log(f"to {point.name}")
                result = rig.walk(point, plan, climbs, log=log)
                if not result.reached:
                    log(f"{point.name}: {result.reason}, {result.remaining:.0f} short")
                    return 1
            pose = navigation.pose(rig.session)
            x, y, z = pose.x, pose.y, pose.z
    except (
        OSError,
        KeyError,
        LookupError,
        map_points.PointError,
        RuntimeError,
        DebuggerError,
    ) as error:
        return _fail(args, error)
    log(f"at ({x:.0f}, {y:.0f}, {z:.0f})")
    return 0


def _scale_arg(command_parser: argparse.ArgumentParser) -> None:
    command_parser.add_argument(
        "--scale", type=int, default=1, help="at most this many times 480x272; 0: render size"
    )


_NO_SHOTS = "this PPSSPP cannot; the modkit's build can (ppsspp/build.sh)"


def shot(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            print(rig.shot(args.path, args.scale))
    except Unsupported:
        return _fail(args, RuntimeError(_NO_SHOTS))
    except (ConnectionError, DebuggerError, TimeoutError) as error:
        return _fail(args, error)
    return 0


def film(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            got = rig.film(
                args.folder, args.seconds, args.fps, scale=args.scale, columns=args.columns
            )
    except Unsupported:
        return _fail(args, RuntimeError(_NO_SHOTS))
    except (ConnectionError, DebuggerError, TimeoutError, ValueError) as error:
        return _fail(args, error)
    millis = sorted(1000 * cost for cost in got.costs)
    print(
        f"{len(got.frames)} frames at {got.fps:.1f} fps, a shot {millis[len(millis) // 2]:.0f} ms "
        f"(max {millis[-1]:.0f}), the game at {got.speed:.2f}x"
    )
    print(got.sheet)
    return 0
