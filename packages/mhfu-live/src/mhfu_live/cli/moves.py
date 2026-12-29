# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu move`: a big monster plays an executor entry as a move of its own, through the
framework's move player (`mhfu_live.moves`), and what came of it.

    make -C framework                              # the PRX with the move player
    mhfu move ride zinogre                         # it, the bridge and the port; cold boot
    mhfu move play 46 --attack 6@56                # stamp_right_claw, attack 6 at frame 56
    mhfu move play 46 --attack 6@56-90             # ... ended at frame 90
    mhfu move play 46 --attack 6@56 --repeat 10    # a soak
    mhfu move play 20 --curve zinogre --walls      # the dash, its turn on YAW, ended by a wall
    mhfu move play 9 --turn fixed --total 90 --frames 50
    mhfu move ride zinogre --brain                 # with its manifest's moves and rules
    mhfu move play --own stamp                     # the riding port's own move, by name
    mhfu move play --own howl --force              # ... at once, even during the notice
    mhfu move watch --repeat 5                     # the next moves its rules or brain play
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import checkout, inject
from ppsspp_debug import DebuggerError, Lane

from mhfu_live import clips, hits, moves
from mhfu_live.cli.live import RIG_ERRORS, fail, game_if_any, launcher, launcher_args, timed_log
from mhfu_live.rig import Rig

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

    from mhfu_live.session import Session

__all__ = ["register", "report"]

LOG = "PLUGINS/mhfu_framework/framework.log"


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("move", help="play an executor entry as a big monster's own move")
    cmds = parser.add_subparsers(dest="move_command", required=True, metavar="COMMAND")

    command_parser = cmds.add_parser(
        "ride", help="deploy the PRX, the bridge and a port; cold boot to quest"
    )
    launcher_args(command_parser)
    command_parser.add_argument("name", help="the port, as `mhfu-port inject` placed it")
    command_parser.add_argument(
        "--prx", type=Path, help="the framework (default: the checkout's build)"
    )
    command_parser.add_argument("--quest", default="Giadrome", help="substring of the quest's name")
    command_parser.add_argument("--rank", type=int, default=1, help="0 = 1 star ...")
    command_parser.add_argument(
        "--brain", action="store_true", help="keep the port's manifest moves, claims and rules"
    )
    command_parser.set_defaults(run=ride)

    command_parser = cmds.add_parser(
        "play", help="play a move and report every part, attack and HP write"
    )
    launcher_args(command_parser)
    command_parser.add_argument("entry", type=int, nargs="?", help="executor entry: the clip")
    command_parser.add_argument(
        "--own", metavar="NAME", help="the riding port's own move instead of an entry"
    )
    command_parser.add_argument(
        "--force", action="store_true", help="play while the monster's notice runs, not after"
    )
    command_parser.add_argument(
        "--attack", action="append", default=[], metavar="ID@FRAME[-END]", type=_attack
    )
    command_parser.add_argument(
        "--carrier",
        type=_ints,
        default=(0, 2),
        metavar="MAIN,SUB",
        help="the pair it rides: a hub of the species (default em75's; em01's is 0,17)",
    )
    command_parser.add_argument(
        "--data",
        type=Path,
        help="extracted game (default: $MHFU_DATA); an --attack of any species but em75 needs it",
    )
    command_parser.add_argument(
        "--back", type=_ints, metavar="MAIN,SUB[,MODE]", help="entered at the end"
    )
    command_parser.add_argument(
        "--length", type=int, default=0, help="AI frames; default the clip's"
    )
    command_parser.add_argument(
        "--start", type=int, default=0, help="clip frame the clip starts at"
    )
    command_parser.add_argument("--stop", type=int, default=0, help="clip frame the move ends at")
    command_parser.add_argument(
        "--skip", action="store_true", help="no host AI step while the clip plays"
    )
    command_parser.add_argument(
        "--part", type=int, default=0, help="body part whose cursor times attacks"
    )
    command_parser.add_argument(
        "--host-attacks", action="store_true", help="keep the host entry's own attacks and effects"
    )
    command_parser.add_argument(
        "--slot", type=int, help="the monster's registry slot (default the first)"
    )
    command_parser.add_argument(
        "--after", type=float, default=8.0, help="seconds watched after the end"
    )
    command_parser.add_argument(
        "--hp", type=int, help="set the hunter's HP and its caps to this first"
    )
    command_parser.add_argument("--repeat", type=int, default=1, help="moves in a row")
    command_parser.add_argument(
        "--curve", metavar="PORT", help="YAW follows the entry's turn from PORT's clips module"
    )
    command_parser.add_argument(
        "--turn", choices=moves.TURNS, default="still", help="a turn on top of it"
    )
    command_parser.add_argument(
        "--rate", type=int, default=64, help="hunter, away: YAW units an AI frame"
    )
    command_parser.add_argument(
        "--total", type=float, default=0.0, help="fixed: degrees, the way YAW grows"
    )
    command_parser.add_argument(
        "--frames", type=int, default=1, help="fixed: AI frames to spread it over"
    )
    command_parser.add_argument("--walls", action="store_true", help="a wall ahead ends the move")
    command_parser.add_argument(
        "--dir", type=float, default=0.0, help="degrees of the travel against YAW"
    )
    command_parser.add_argument("--stuck", type=_ints, default=(0, 6, 1), metavar="MAIN,SUB,MODE")
    command_parser.add_argument(
        "--window",
        type=_ints,
        default=(0, 0),
        metavar="FROM,TO",
        help="clip frames hunter, away turn",
    )
    command_parser.set_defaults(run=play)

    command_parser = cmds.add_parser("watch", help="report the next moves something else plays")
    launcher_args(command_parser)
    command_parser.add_argument(
        "--slot", type=int, help="the monster's registry slot (default the first)"
    )
    command_parser.add_argument(
        "--after", type=float, default=3.0, help="seconds watched after each end"
    )
    command_parser.add_argument(
        "--timeout", type=float, default=60.0, help="seconds to wait for each start"
    )
    command_parser.add_argument("--repeat", type=int, default=1, help="moves to watch")
    command_parser.set_defaults(run=watch)

    command_parser = cmds.add_parser("stop", help="end the running move")
    launcher_args(command_parser)
    command_parser.add_argument("--slot", type=int)
    command_parser.set_defaults(run=stop)


def _attack(word: str) -> moves.Attack:
    """ID@FRAME or ID@FRAME-END."""
    id_, _, frames = word.partition("@")
    frame, _, end = frames.partition("-")
    return moves.Attack(int(id_), int(frame), int(end) if end else None)


def _ints(word: str) -> tuple[int, ...]:
    return tuple(int(piece) for piece in word.split(","))


def ride(args: argparse.Namespace) -> int:
    log = timed_log()
    try:
        rig = clips.ride(
            args.name,
            quest=args.quest,
            rank=args.rank,
            launcher=launcher(args),
            log=log,
            prx=args.prx or checkout.framework_prx(),
            brain=args.brain,
        )
        with rig:
            slot, monster = clips.monster(rig.session)
            log(f"{monster.name} in registry slot {slot} at 0x{monster.base:08X}; bridge up")
    except RIG_ERRORS as error:
        return fail(f"move {args.move_command}", error)
    return 0


def _log_size(args: argparse.Namespace) -> int | None:
    lane = launcher(args).lane
    path = Lane(lane).stick / LOG if lane is not None else None
    return path.stat().st_size if path and path.is_file() else None


def report(played: moves.Played) -> list[str]:
    """What a played move says, one line per finding."""
    move = played.move
    turned = ((played.yaw - played.yaw0 + 0x8000) & 0xFFFF) - 0x8000
    out = [
        f"entry {move.entry}: {played.reason} after {played.frames} AI frames, then "
        f"({played.end_pair[0]},"
        f"{played.end_pair[1]}); {played.skipped} host steps skipped; "
        f"end at {played.end_time:.2f} s",
        f"  YAW 0x{played.yaw0:04X} -> 0x{played.yaw:04X}, turned "
        f"{turned * 360 / moves.FULL_TURN:.1f}"
        f" degrees (curve {len(played.steer.curve)} keys, {played.steer.turn})",
    ]
    for part in played.parts:
        held = (
            " / ".join(f"{stream}:{slot}" for stream, slot in part.held)
            or "a clip outside the pack"
        )
        ok = "played to its end" if part.played else "NOT played through"
        out.append(
            f"  part {part.part}: {held} (asked {part.asked[0]}:{part.asked[1]}), "
            f"peak {part.peak:g} of {part.end:g}: {ok}"
        )
    for spawn, launch in zip(played.spawns, played.move.attacks, strict=False):
        name = f"{type(launch).__name__.lower()} {spawn.id}@{spawn.frame}"
        name += f"-{spawn.end}" if spawn.end else ""
        if spawn.spawned is None:
            out.append(f"  {name}: never spawned")
            continue
        ended = ""
        if spawn.ended is not None:
            how = {0: "it had ended itself", 0xFF: "no longer ours"}.get(spawn.ended_state, "ended")
            ended = f"; at AI frame {spawn.ended}: {how}"
        out.append(
            f"  {name}: AI frame {spawn.spawned}, cursor {spawn.cursor:g}, node "
            f"0x{spawn.node:08X}{ended}"
        )
    for hit, drop in played.damage():
        late = [
            f"AI frame {hit.frame}, {hit.frame - spawn.spawned:+d} from the spawn"
            for spawn in played.spawns
            if spawn.spawned is not None
        ]
        out.append(
            f"  hunter -{drop} HP at {hit.time:.2f} s, phase {hit.phase:g}, pair {hit.pair}, "
            f"pc 0x{hit.pc:08X} ra 0x{hit.ra:08X}" + (f"; {late[0]}" if late else "")
        )
    after = [f"{seconds:.2f}s {main_id},{sub_id}" for seconds, (main_id, sub_id) in played.pairs]
    out.append("  pairs: " + "  ".join(after))
    later = [
        (hit.time - played.end_time, damage)
        for hit, damage in played.damage()
        if hit.time > played.end_time
    ]
    if later:
        out.append(f"  first hit after the end: {later[0][0]:.2f} s, -{later[0][1]} HP")
    return out


def _start(
    args: argparse.Namespace, session: Session, move: moves.Move, steer: moves.Steer
) -> moves.Played:
    if not args.own:
        if move.attacks:
            _, monster = clips.monster(session, args.slot)
            aim = hits.target(monster.vtable, game_if_any(args.data))
            move = replace(move, spawner=aim.spawner)
        return moves.play(session, move, slot=args.slot, after=args.after, steer=steer)

    def ask() -> None:
        if not moves.play_own(session, args.own, args.slot, args.force):
            raise LookupError(f"no port rides the monster, or it has no own move {args.own!r}")

    return moves.watch(session, ask, slot=args.slot, after=args.after)


def play(args: argparse.Namespace) -> int:
    if (args.entry is None) == (args.own is None):
        return fail(f"move {args.move_command}", ValueError("give an entry or --own NAME"))
    back = tuple(args.back) + (0,) * (3 - len(args.back)) if args.back else None
    move = moves.Move(
        args.entry or 0,
        tuple(args.attack),
        (args.carrier[0], args.carrier[1]),
        (back[0], back[1], back[2]) if back else None,
        args.length,
        args.skip,
        args.part,
        host_attacks=args.host_attacks,
        force=args.force,
        start=args.start,
        stop=args.stop,
    )
    curve: tuple[int, ...] = ()
    if args.curve:
        lane = launcher(args).lane
        stick = Lane(lane).stick if lane is not None else None
        module = inject.memstick(stick) / inject.MODS_SUBDIR / inject.LIB
        module /= inject.port_module(args.curve, "turns")
        curve = moves.turns_of(module.read_text(encoding="utf-8")).get(args.entry, ())
    steer = moves.Steer(
        curve,
        args.turn,
        args.rate,
        args.total,
        args.frames,
        args.walls,
        args.dir,
        (args.stuck[0], args.stuck[1], args.stuck[2]),
        (args.window[0], args.window[1]),
    )
    ends: dict[str, int] = {}
    size = _log_size(args)
    try:
        with Rig.attach(launcher(args)) as rig:
            session = rig.session
            for attempt in range(1, args.repeat + 1):
                if args.hp:
                    player = session.game.player
                    player.hp_cap, player.max_hp, player.health = args.hp, args.hp, args.hp
                played = _start(args, session, move, steer)
                ends[played.reason] = ends.get(played.reason, 0) + 1
                if args.repeat > 1:
                    print(f"--- move {attempt}/{args.repeat}")
                print("\n".join(report(played)), flush=True)
    except RIG_ERRORS as error:
        return fail(f"move {args.move_command}", error)
    grew = _log_size(args)
    if args.repeat > 1:
        print("ends: " + ", ".join(f"{kind} x{count}" for kind, count in sorted(ends.items())))
    if size is not None and grew is not None:
        print(f"framework.log {size} -> {grew} bytes")
    return 0


def watch(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            for attempt in range(1, args.repeat + 1):
                watched = moves.watch(
                    rig.session,
                    lambda: None,
                    slot=args.slot,
                    after=args.after,
                    timeout=args.timeout,
                )
                if args.repeat > 1:
                    print(f"--- move {attempt}/{args.repeat}")
                print("\n".join(report(watched)), flush=True)
    except RIG_ERRORS as error:
        return fail(f"move {args.move_command}", error)
    return 0


def stop(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            acked = moves.stop(rig.session, args.slot)
    except (ConnectionError, DebuggerError, LookupError) as error:
        return fail(f"move {args.move_command}", error)
    print("stopped" if acked else "no ack: the game is paused or cli_bridge.lua is not loaded")
    return 0 if acked else 1
