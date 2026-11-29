# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu clips`: play a big monster's executor entries one at a time and read what each body
part plays (`mhfu_live.clips`).

    mhfu-port inject ports/zinogre.toml           # the port on the lane's stick (MHFU_LANE)
    mhfu clips ride zinogre                       # bridge and rider deployed, cold boot to quest
    mhfu clips play 100
    mhfu-port slots zinogre.bin --manifest ports/zinogre.toml -o slots.csv
    mhfu clips sweep --expect slots.csv --out sweep.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from collections.abc import Iterable
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from ppsspp_debug import DebuggerError

from mhfu_live import clips
from mhfu_live.cli.live import launcher, launcher_args
from mhfu_live.rig import Rig

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

FIELDS = (
    "entry",
    "part",
    "taken",
    "stream",
    "slot",
    "held",
    "frames",
    "speed",
    "moved",
    "kicked",
    "waited",
    "pair",
    "tries",
    "verdict",
)


def register(sub: Subparsers) -> None:
    played = sub.add_parser("clips", help="play executor entries and read each body part's clip")
    cmds = played.add_subparsers(dest="clips_command", required=True, metavar="COMMAND")

    command_parser = cmds.add_parser(
        "ride", help="deploy a port's rider and bridge, cold boot into the quest"
    )
    launcher_args(command_parser)
    command_parser.add_argument("name", help="the port, as `mhfu-port inject` placed it")
    command_parser.add_argument("--pac", help="its file in the inject directory (default NAME.bin)")
    command_parser.add_argument("--host", type=int, default=clips.TIGREX, help="species it rides")
    command_parser.add_argument(
        "--replace", type=int, default=clips.GIADROME, help="species it replaces"
    )
    command_parser.add_argument("--quest", default="Giadrome", help="substring of the quest's name")
    command_parser.add_argument("--rank", type=int, default=1, help="0 = 1 star ...")
    command_parser.set_defaults(run=ride)

    command_parser = cmds.add_parser(
        "play", help="hold one entry and print what each body part plays"
    )
    _common(command_parser)
    command_parser.add_argument("entry", type=int)
    command_parser.add_argument(
        "--hold", action="store_true", help="keep the hold (`mhfu clips release`)"
    )
    command_parser.set_defaults(run=play)

    command_parser = cmds.add_parser(
        "sweep", help="play entries in turn and check each part's clip"
    )
    _common(command_parser)
    command_parser.add_argument(
        "entries", nargs="*", help="N or N-M; default --expect's, else the pack's"
    )
    command_parser.add_argument("--expect", type=Path, help="`mhfu-port slots` CSV of the build")
    command_parser.add_argument("--out", type=Path, help="one CSV row per entry and part")
    command_parser.set_defaults(run=sweep)

    command_parser = cmds.add_parser("release", help="end a hold")
    _common(command_parser)
    command_parser.set_defaults(run=release)


def _common(command_parser: argparse.ArgumentParser) -> None:
    launcher_args(command_parser)
    command_parser.add_argument(
        "--slot", type=int, help="the monster's registry slot (default the first)"
    )
    command_parser.add_argument(
        "--kick", type=float, default=2.0, help="seconds before restarting the action"
    )
    command_parser.add_argument(
        "--timeout", type=float, default=6.0, help="seconds to wait for a dispatch"
    )


def entries(words: Iterable[str]) -> list[int]:
    """`N` and `N-M` words."""
    out: list[int] = []
    for word in words:
        low, _, high = word.partition("-")
        out.extend(range(int(low), int(high or low) + 1))
    return out


def _fail(args: argparse.Namespace, error: Exception) -> int:
    print(f"mhfu clips {args.clips_command}: {error}", file=sys.stderr)
    return 1


def ride(args: argparse.Namespace) -> int:
    start = time.monotonic()

    def log(message: str) -> None:
        print(f"[{time.monotonic() - start:6.1f}s] {message}", flush=True)

    try:
        rig = clips.ride(
            args.name,
            pac=args.pac,
            host=args.host,
            replace=(args.replace,),
            quest=args.quest,
            rank=args.rank,
            launcher=launcher(args),
            log=log,
        )
        with rig:
            slot, monster = clips.monster(rig.session)
            log(f"{monster.name} in registry slot {slot} at 0x{monster.base:08X}; bridge up")
    except (ConnectionError, DebuggerError, LookupError, RuntimeError, TimeoutError) as error:
        return _fail(args, error)
    return 0


def _rows(played: clips.Played, expect: clips.Expect | None) -> list[list[object]]:
    bad = "; ".join(clips.verdict(played, expect)) or "ok"
    return [
        [
            played.entry,
            part.part,
            int(part.taken),
            part.asked[0],
            part.asked[1],
            " ".join(f"{stream}:{slot}" for stream, slot in part.held),
            f"{part.end:g}",
            f"{part.speed:g}",
            int(part.moved),
            int(played.kicked),
            f"{played.waited:.1f}",
            "{},{}".format(*played.pair),
            played.tries,
            bad,
        ]
        for part in played.parts
    ]


def play(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            session = rig.session
            played = clips.play(
                session, args.entry, slot=args.slot, kick_after=args.kick, timeout=args.timeout
            )
            if not args.hold:
                clips.release(session, args.slot)
    except (ConnectionError, DebuggerError, LookupError, TimeoutError, ValueError) as error:
        return _fail(args, error)
    how = "after restarting the action" if played.kicked else "on its own"
    took = f"dispatched in {played.waited:.1f} s {how}" if played.dispatched else "NOT dispatched"
    print(f"entry {played.entry}: {took}")
    for part in played.parts:
        plays = (
            " / ".join(f"stream {stream} slot {slot}" for stream, slot in part.held)
            or "a clip outside the pack"
        )
        if not part.taken:
            note = "; not dispatched to this part"
        elif part.empty:
            note = f"; stream {part.asked[0]} slot {part.asked[1]} is empty"
        else:
            note = (
                ""
                if part.resolved
                else f"; the resolver names stream {part.asked[0]} slot {part.asked[1]}"
            )
        state = "moving" if part.moved else "standing"
        print(
            f"  part {part.part}: {plays}, {part.end:g} frames at speed {part.speed:g}, "
            f"{state}{note}"
        )
    return (
        0 if played.dispatched and all(part.resolved for part in played.parts if part.taken) else 1
    )


def sweep(args: argparse.Namespace) -> int:
    expect = clips.read_expect(args.expect) if args.expect else {}
    good = bad = 0
    try:
        with ExitStack() as stack:
            out = None
            if args.out:
                out = csv.writer(stack.enter_context(args.out.open("w", newline="")))
                out.writerow(FIELDS)
            rig = stack.enter_context(Rig.attach(launcher(args)))
            session = rig.session
            todo = entries(args.entries) or sorted(expect)
            if not todo:
                _, monster = clips.monster(session, args.slot)
                todo = clips.Pack.read(session.mem, monster.action_table).entries()
            print(f"{len(todo)} entries, about {len(todo) * 3 // 60 + 1} min", flush=True)
            played = clips.sweep(
                session, todo, slot=args.slot, kick_after=args.kick, timeout=args.timeout
            )
            for played_entry in played:
                wrong = clips.verdict(played_entry, expect.get(played_entry.entry))
                good, bad = good + (not wrong), bad + bool(wrong)
                frames = "/".join(f"{part.end:g}" for part in played_entry.parts)
                where = " ".join(
                    f"{stream}:{slot}"
                    for part in played_entry.parts
                    for stream, slot in part.held[:1]
                )
                tries = f" (try {played_entry.tries})" if played_entry.tries > 1 else ""
                say = "; ".join(wrong) or "ok"
                print(f"{played_entry.entry:4d}  {frames:<14} {where:<16} {say}{tries}", flush=True)
                if out:
                    out.writerows(_rows(played_entry, expect.get(played_entry.entry)))
    except KeyboardInterrupt:
        print("interrupted")
    except (ConnectionError, DebuggerError, LookupError, TimeoutError, ValueError) as error:
        return _fail(args, error)
    print(f"{good}/{good + bad} entries right on every part")
    return 0 if not bad else 1


def release(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            acked = clips.release(rig.session, args.slot)
    except (ConnectionError, DebuggerError, LookupError) as error:
        return _fail(args, error)
    print("released" if acked else "no ack: the game is paused or cli_bridge.lua is not loaded")
    return 0 if acked else 1
