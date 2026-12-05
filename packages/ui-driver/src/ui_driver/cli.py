# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`ui-driver`: one request to an app that serves a session directory, from the shell."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ui_driver import report, runner, tasks
from ui_driver.client import Client
from ui_driver.outline import outline
from ui_driver.protocol import METHODS, DriverError, load_transcript

WAIT = 30.0
"""Seconds a command waits for an app that is still starting."""
TARGETS = """\
A target is a path ("studio/menu_file/save"), a ref from the tree ("w42") or a query
({"within": PATH, "role": "button", "text": "Save"}). An item is its text, its index or
[row, column]. Points are [x, y] inside the target. Every action waits until the app is idle
(`timeout`, default 10 s) and replies with `idle` and `events`: errors, modal, popup, message,
changed.
"""


def epilog() -> str:
    """The methods and their parameters (PARAMS is a JSON object), then how to name things."""
    rows = [
        f"  {name} {{{', '.join(method.params)}}}\n      {method.about}"
        for name, method in METHODS.items()
    ]
    return "methods:\n" + "\n".join(rows) + "\n\n" + TARGETS


def parser() -> argparse.ArgumentParser:
    """The `ui-driver` command line: `call` and `tree`, with every method in its help."""
    top = argparse.ArgumentParser(
        prog="ui-driver",
        description="Drive an app that serves a session directory (studio open --agent DIR).",
        epilog=epilog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND")
    call = commands.add_parser("call", help="send one request; prints the reply as JSON")
    call.add_argument("session", type=Path, help="the app's session directory")
    _wait_option(call)
    call.add_argument("method", choices=sorted(METHODS), metavar="METHOD")
    call.add_argument("params", nargs="?", default="{}", help="a JSON object (default {})")
    call.set_defaults(run=_call)
    tree = commands.add_parser("tree", help="the controls on screen")
    tree.add_argument("session", type=Path, help="the app's session directory")
    _wait_option(tree)
    tree.add_argument("--root", help="a path or ref to start at")
    tree.add_argument("--depth", type=int, help="levels below the root")
    tree.add_argument("--all", action="store_true", help="hidden controls too")
    tree.add_argument(
        "--outline", action="store_true", help="one line per control, its target first, indented"
    )
    tree.set_defaults(run=_tree)
    _task_commands(commands)
    return top


def _task_commands(commands: Any) -> None:
    check = commands.add_parser("check", help="task files: schema, requests, paths in the names")
    check.add_argument("files", nargs="+", type=Path, help="task files")
    check.add_argument("--names", type=Path, help="a names golden (default: the app's own)")
    check.set_defaults(run=_check)
    run = commands.add_parser("run", help="start a task's app, then replay its steps")
    run.add_argument("task", type=Path)
    run.add_argument("--session", type=Path, required=True, help="the session directory to make")
    run.add_argument("--no-steps", action="store_true", help="start the app and leave it up")
    run.add_argument("--lane", type=int, help="the lane of a live task")
    run.add_argument("--root", type=Path, help="the modkit checkout (default: found from here)")
    run.set_defaults(run=_run)
    done = commands.add_parser("report", help="metrics and success checks of a finished run")
    done.add_argument("session", type=Path, help="the app's session directory")
    done.add_argument("--task", type=Path, required=True)
    done.add_argument("--out", type=Path, required=True, help="where the report and evidence go")
    done.add_argument("--lane", type=int, help="the lane of a live task")
    done.add_argument("--port", type=int, help="the port a game.serve helper printed")
    done.add_argument("--root", type=Path, help="the modkit checkout (default: found from here)")
    done.set_defaults(run=_report)


def _wait_option(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--wait",
        type=float,
        default=WAIT,
        metavar="S",
        help=f"seconds to wait for a starting app's ready.json (default {WAIT:g})",
    )


def _client(args: argparse.Namespace) -> Client:
    return Client.session(args.session, timeout=args.wait)


def _print_error(error: DriverError) -> int:
    print(json.dumps({"error": error.payload()}, indent=1), file=sys.stderr)
    return 1


def _call(args: argparse.Namespace) -> int:
    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as error:
        raise ValueError(f"PARAMS is not JSON: {error}") from None
    if not isinstance(params, dict):
        raise ValueError("PARAMS is a JSON object")
    with _client(args) as client:
        message = client.raw(args.method, params)
    message.pop("jsonrpc", None)
    message.pop("id", None)
    print(json.dumps(message, indent=1, ensure_ascii=False))
    return 1 if "error" in message else 0


def _tree(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {"all": args.all}
    if args.root is not None:
        params["root"] = args.root
    if args.depth is not None:
        params["depth"] = args.depth
    with _client(args) as client:
        try:
            nodes = client.call("tree", params).result
        except DriverError as error:
            return _print_error(error)
    print(outline(nodes) if args.outline else json.dumps(nodes, indent=1, ensure_ascii=False))
    return 0


def _root(args: argparse.Namespace) -> Path:
    """The modkit checkout: `--root`, else the nearest folder up from here with the registry."""
    if args.root is not None:
        return Path(args.root).resolve()
    here = Path.cwd().resolve()
    return next(
        (each for each in (here, *here.parents) if (each / "release-please-config.json").is_file()),
        here,
    )


def _check(args: argparse.Namespace) -> int:
    bad = 0
    for path in args.files:
        try:
            task = tasks.load(path)
            golden = args.names or tasks.golden_of(path)
            names = tasks.load_names(golden) if golden else None
            found = tasks.problems(task, names)
        except tasks.TaskError as error:
            found = [str(error)]
        for problem in found:
            print(f"{path}: {problem}", file=sys.stderr)
        if not found:
            print(
                f"{path}: ok ({len(task.step)} steps" + ("" if names else ", paths unchecked") + ")"
            )
        bad += bool(found)
    return int(bad > 0)


def _run(args: argparse.Namespace) -> int:
    root = _root(args)
    task = tasks.load(args.task)
    golden = tasks.golden_of(args.task)
    if found := tasks.problems(task, tasks.load_names(golden) if golden else None):
        raise ValueError("; ".join(found))
    try:
        run = runner.start(task, args.session, root=root, lane=args.lane)
    except runner.RunError as error:
        raise ValueError(str(error)) from None
    if args.no_steps:
        print(f"{task.name}: serving {args.session} (pid {run.process.pid})")
        return 0
    try:
        outcome = runner.replay(task, args.session, root=root, lane=args.lane, port=run.port)
        numbers = report.metrics(load_transcript(args.session / "transcript.jsonl"))
    finally:
        run.stop()  # after the count: the quit is no part of the path
    print(
        f"{task.name}: {outcome.sent} of {len(task.step)} steps sent; {numbers.actions} actions, "
        f"{numbers.lookups} lookups, {numbers.seconds:.0f} s"
    )
    if outcome.failed:
        print(f"  failed: {outcome.failed}")
    for check in outcome.checks:
        print(f"  {'ok  ' if check.ok else 'FAIL'} {check.label} {check.detail}".rstrip())
    return 0 if outcome.ok else 1


def _report(args: argparse.Namespace) -> int:
    task = tasks.load(args.task)
    got = report.report(
        args.session, task, args.out, root=_root(args), lane=args.lane, port=args.port
    )
    print(got.json(), end="")
    return 0 if got.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Runs one `ui-driver` command; 1 on an error reply, 2 when the app cannot be reached."""
    args = parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (ValueError, TimeoutError, ConnectionError, OSError) as error:
        print(f"ui-driver {args.command}: {error}", file=sys.stderr)
        return 2
