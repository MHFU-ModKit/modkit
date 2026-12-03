# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-sim run MOD.lua` loads a mod into a `World` and prints the framework log;
`mhfu-sim scenario FILE` runs a scenario file in one and prints the verdict."""

import argparse
import sys
from pathlib import Path

from mhfu.scenario import EXIT_CODES, ScenarioError, dumps_result
from mhfu.structs import Screen

from mhfu_sim.scenario import SimRefused, run_file
from mhfu_sim.world import SimCrash, SimError, World

EXIT_REFUSED = 4
"""A scenario tier A cannot run; 0 to 3 are the verdicts of `mhfu.scenario.EXIT_CODES`."""
SCREENS = {screen.name.lower().replace("_", "-"): screen for screen in Screen}


def main(argv: list[str] | None = None) -> int:
    """The command line; 1 when the mod fails to load or the sim stops it."""
    parser = argparse.ArgumentParser(prog="mhfu-sim", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="load a mod, tick it and print the log")
    run.add_argument("mod", type=Path)
    run.add_argument("--seconds", type=float, default=10.0, help="time to run (default 10)")
    run.add_argument("--screen", choices=SCREENS, default="in-area", help="SCREEN_STATE")
    scenario = commands.add_parser("scenario", help="run a scenario file and print the verdict")
    scenario.add_argument("file", type=Path)
    scenario.add_argument("--root", type=Path, default=None, help="build paths start here (cwd)")
    scenario.add_argument("--json", type=Path, default=None, help="write the result JSON here")
    args = parser.parse_args(argv)
    if args.command == "scenario":
        return _scenario(args.file, args.root, args.json)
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


def _scenario(path: Path, root: Path | None, json_path: Path | None) -> int:
    try:
        result = run_file(path, root=root)
    except SimRefused as refused:
        print(refused, file=sys.stderr)
        return EXIT_REFUSED
    except (ScenarioError, OSError) as error:
        print(error, file=sys.stderr)
        return EXIT_CODES["error"]
    print(f"{result.scenario.name}: {result.verdict}")
    for guard in result.guards:
        print(f"  guard {guard.guard}: {guard.reason}")
    for check in result.checks:
        evidence = check.evidence
        print(f"  {check.verdict:12} {check.name}  (value {evidence.value}, {evidence.expected})")
    if json_path is not None:
        json_path.write_text(dumps_result(result), encoding="utf-8")
    return result.exit_code
