# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu events`: the framework's monster events in the running game (`mhfu_live.monster_events`):
the notice, combat entered and left, flinches, part breaks and the tail cut, one line each.

    mhfu move ride zinogre          # the framework, the bridge and a port; cold boot
    mhfu events                     # what the ring still holds
    mhfu events --follow 60         # and what happens in the next minute
    mhfu events --state             # each big monster now: noticed, in combat, its notice
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from ppsspp_debug import DebuggerError

from mhfu_live import monster_events
from mhfu_live.cli.live import launcher, launcher_args
from mhfu_live.rig import Rig, big_monsters

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "events", help="a big monster's notice, combat, flinches, breaks, tail cut"
    )
    launcher_args(parser)
    parser.add_argument(
        "--follow", type=float, metavar="SECONDS", help="then print new ones this long"
    )
    parser.add_argument("--state", action="store_true", help="each big monster's state instead")
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    try:
        with Rig.attach(launcher(args)) as rig:
            if args.state:
                for monster in big_monsters(rig.session):
                    state = monster_events.state(rig.session.mem, monster.base)
                    print(f"0x{monster.base:08X} {state}")
                return 0
            _, found = monster_events.read(rig.session.mem)
            for event in found:
                print(event)
            if args.follow:
                for event in monster_events.follow(rig.session, args.follow):
                    print(event, flush=True)
    except (ConnectionError, DebuggerError) as error:
        print(f"mhfu events: {error}", file=sys.stderr)
        return 1
    return 0
