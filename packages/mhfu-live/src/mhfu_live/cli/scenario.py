# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu scenario`: carry a scenario file out in a lane, check it offline, run a suite, tend its
cached states.

    mhfu scenario check scenarios/*.toml
    mhfu scenario run scenarios/example.toml --lane 2 --out runs/example
    mhfu scenario run scenarios/port_fights.toml --port ports/zinogre.toml --lane 2 --seed 3
    mhfu scenario start scenarios/em_vhook_rule.toml --lane 3
    mhfu scenario suite smoke --lanes 4,5
    mhfu scenario states --list
    mhfu scenario states --prune

`check` names each good file's tiers: A when `mhfu-sim scenario` can run it too, B in a lane.
`run` exits 0 for a pass, 1 a fail, 2 an invalid run (it measured nothing) and 3 an error; `suite`
0 when every file passed, 1 otherwise, 3 when it could not start. Every run's evidence
(result.json, screenshots of a failure) is in `--out`, which may not lie in a git work tree that
does not ignore it.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.scenario import Scenario, ScenarioError, load, tiers
from ppsspp_debug import Lane

from mhfu_live.cli.live import launcher, launcher_args
from mhfu_live.scenario import cache, run, suite
from mhfu_live.session import Launcher

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

__all__ = ["register"]

ERROR_EXIT = 3


def register(sub: Subparsers) -> None:
    """Add `mhfu scenario`."""
    parser = sub.add_parser("scenario", help="run, check and tend in-game scenario files")
    modes = parser.add_subparsers(dest="mode", required=True, metavar="MODE")

    command = modes.add_parser("check", help="offline: the schema, every name, the build paths")
    command.add_argument("files", nargs="+", type=Path)
    command.add_argument("--root", type=Path, help="the modkit checkout (default: here)")
    command.set_defaults(run=check)

    command = modes.add_parser("run", help="run one file in a lane")
    command.add_argument("file", type=Path)
    command.add_argument("--out", type=Path, help="default: ~/.cache/modkit/scenarios/runs/...")
    command.add_argument("--root", type=Path, help="the modkit checkout (default: here)")
    command.add_argument("--cold", action="store_true", help="a cold boot over a cached state")
    command.add_argument("--repeat", type=int, default=1, help="at least this many runs")
    command.add_argument("--seed", type=int, help="pin the game's random streams to this seed")
    command.add_argument(
        "--port",
        type=Path,
        help="a port manifest: the file's port = true monster is that port (else the native host)",
    )
    launcher_args(command)
    command.set_defaults(run=run_command)

    command = modes.add_parser("start", help="bring a lane to a file's start, then leave it up")
    command.add_argument("file", type=Path)
    command.add_argument("--root", type=Path, help="the modkit checkout (default: here)")
    command.add_argument("--cold", action="store_true", help="a cold boot over a cached state")
    command.add_argument("--port", type=Path, help="a port manifest, as for `run`")
    launcher_args(command)
    command.set_defaults(run=start_command)

    command = modes.add_parser("suite", help="run every file of a suite over lanes")
    command.add_argument("name", choices=suite.SUITES)
    command.add_argument(
        "--lanes", type=lane_numbers, default=(4, 5), help="comma separated (default: 4,5)"
    )
    command.add_argument(
        "--docker", action="store_true", help="PPSSPP in the modkit container, not lanes"
    )
    command.add_argument("--only", help="only the scenario of this name")
    command.add_argument("--out", type=Path, help="default: ~/.cache/modkit/scenarios/suites/...")
    command.add_argument(
        "--directory", type=Path, default=Path("scenarios"), help="default: scenarios"
    )
    command.set_defaults(run=suite_command)

    command = modes.add_parser("states", help="the cached start states")
    command.add_argument("--list", action="store_true", help="list them (the default)")
    command.add_argument("--prune", action="store_true", help="delete the least recently used")
    launcher_args(command, paths=False)
    command.set_defaults(run=states)


def check(args: argparse.Namespace) -> int:
    bad = 0
    for path in args.files:
        try:
            scenario = load(path)
        except ScenarioError as error:
            problems = [str(error)]
        else:
            problems = run.check(scenario, args.root)
            if not problems:
                print(f"{path}: {tier(scenario)}")
        for problem in problems:
            print(f"{path}: {problem}", file=sys.stderr)
        bad += bool(problems)
    return int(bad > 0)


def tier(scenario: Scenario) -> str:
    """Which tiers can run `scenario`, with what keeps it out of the simulator."""
    reasons = tiers.sim_problems(scenario)
    if not reasons:
        return "tiers A and B"
    return "tier B; not in the simulator: " + ", ".join(
        dict.fromkeys(reason.split(":", 1)[0] for reason in reasons)
    )


def default_out(kind: str, name: str) -> Path:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return cache.cache_root() / kind / name / stamp


def lane_numbers(text: str) -> tuple[int, ...]:
    """`4,5` -> (4, 5)."""
    try:
        return tuple(int(part) for part in text.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"lanes are numbers, comma separated: {text!r}") from error


def run_command(args: argparse.Namespace) -> int:
    chosen = launcher(args)
    out = args.out or default_out("runs", args.file.stem)
    try:
        if chosen.lane is None:
            return _run(args, out)
        with Lane(chosen.lane).lock():
            return _run(args, out)
    except BlockingIOError:
        print(f"mhfu scenario: lane {chosen.lane} is in use", file=sys.stderr)
    except (ScenarioError, ValueError, ConnectionError, RuntimeError, OSError) as error:
        print(f"mhfu scenario: {error}", file=sys.stderr)
    return ERROR_EXIT


def start_command(args: argparse.Namespace) -> int:
    chosen = launcher(args)
    if chosen.lane is None:
        print("mhfu scenario start: --lane N (a lane stays up for the driver)", file=sys.stderr)
        return ERROR_EXIT
    try:
        with Lane(chosen.lane).lock():
            started = run.start_file(
                args.file,
                lane=chosen.lane,
                cold=args.cold,
                launcher=chosen,
                root=args.root,
                port=args.port,
            )
    except BlockingIOError:
        print(f"mhfu scenario: lane {chosen.lane} is in use", file=sys.stderr)
        return ERROR_EXIT
    except (ScenarioError, ValueError, ConnectionError, RuntimeError, OSError) as error:
        print(f"mhfu scenario: {error}", file=sys.stderr)
        return ERROR_EXIT
    took = f"{started.mode} start, {started.ready_seconds:.0f} s"
    print(f"{args.file.stem}: lane {chosen.lane} up ({took})")
    return 0


def _run(args: argparse.Namespace, out: Path) -> int:
    result = run.run_file(
        args.file,
        lane=args.lane,
        out=out,
        cold=args.cold,
        repeat=args.repeat,
        seed=args.seed,
        launcher=launcher(args),
        root=args.root,
        port=args.port,
    )
    guards = "".join(f"\n  {guard.guard}: {guard.reason}" for guard in result.guards)
    print(f"{result.scenario.name}: {result.verdict} ({result.start.mode} start){guards}")
    for check_result in result.checks:
        print(f"  {check_result.verdict:12} {check_result.name}")
    print(f"result: {out / 'result.json'}")
    return result.exit_code


def suite_command(args: argparse.Namespace) -> int:
    base = Launcher.from_env()
    if args.docker:
        base = dataclasses.replace(base, docker=True)
    lanes: list[int | None] = [None] if base.docker else list(args.lanes)
    out = args.out or default_out("suites", args.name)
    try:
        summary = suite.run_suite(
            args.name, directory=args.directory, lanes=lanes, out=out, only=args.only, launcher=base
        )
    except (suite.SuiteBusy, ScenarioError, LookupError, ValueError) as error:
        print(f"mhfu scenario: {error}", file=sys.stderr)
        return ERROR_EXIT
    print(summary.table())
    print(f"summary: {out / 'summary.json'}")
    return summary.exit_code


def states(args: argparse.Namespace) -> int:
    directory = cache.state_dir(launcher(args))
    if args.prune:
        for entry in cache.prune(directory, cache.CAP_BYTES):
            print(f"pruned {entry.key}")
    for entry in cache.entries(directory):
        sidecar = cache.read_sidecar(directory, entry.key)
        what = f"{sidecar.scenario} framework {sidecar.framework}" if sidecar else "no sidecar"
        print(f"{entry.key[:16]}  {entry.size / 1e6:6.1f} MB  {what}")
    return 0
