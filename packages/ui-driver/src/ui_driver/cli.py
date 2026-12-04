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

from ui_driver.client import Client
from ui_driver.outline import outline
from ui_driver.protocol import METHODS, DriverError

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
    tree.add_argument("--outline", action="store_true", help="one line per control, indented")
    tree.set_defaults(run=_tree)
    return top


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


def main(argv: Sequence[str] | None = None) -> int:
    """Runs one `ui-driver` command; 1 on an error reply, 2 when the app cannot be reached."""
    args = parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (ValueError, TimeoutError, ConnectionError, OSError) as error:
        print(f"ui-driver {args.command}: {error}", file=sys.stderr)
        return 2
