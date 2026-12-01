# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-sim run MOD.lua`: load a mod into a `World`, run it and print the framework log."""

import argparse
import sys
from pathlib import Path

from mhfu.structs import Screen

from mhfu_sim.world import SimCrash, SimError, World

SCREENS = {screen.name.lower().replace("_", "-"): screen for screen in Screen}


def main(argv: list[str] | None = None) -> int:
    """The command line; 1 when the mod fails to load or the sim stops it."""
    parser = argparse.ArgumentParser(prog="mhfu-sim", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="load a mod, tick it and print the log")
    run.add_argument("mod", type=Path)
    run.add_argument("--seconds", type=float, default=10.0, help="time to run (default 10)")
    run.add_argument("--screen", choices=SCREENS, default="in-area", help="SCREEN_STATE")
    args = parser.parse_args(argv)
    world = World()
    world.screen = SCREENS[args.screen]
    try:
        loaded = world.load(args.mod)
        if loaded:
            world.advance(args.seconds)
        stopped = ""
    except (SimError, SimCrash) as error:
        loaded, stopped = False, f"mhfu-sim: {type(error).__name__}: {error}"
    for line in world.log:
        print(line)
    if stopped:
        print(stopped, file=sys.stderr)
    return 0 if loaded else 1
