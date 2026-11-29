# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `mhfu` command. Each module in this package adds its subcommands through `register`."""

from __future__ import annotations

import argparse
import sys
from importlib import import_module
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    Subparsers: TypeAlias = argparse._SubParsersAction[argparse.ArgumentParser]

COMMAND_GROUP = "mhfu.commands"


def parser() -> argparse.ArgumentParser:
    arg_parser = argparse.ArgumentParser(
        prog="mhfu", description="Monster Hunter Freedom Unite (EU)."
    )
    sub = arg_parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    seen: set[str] = set()
    for entry in sorted(entry_points(group=COMMAND_GROUP), key=lambda point: point.name):
        if entry.name in seen:
            raise ValueError(f"command {entry.name!r} is declared twice")
        seen.add(entry.name)
        import_module(entry.value).register(sub)
    return arg_parser


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return int(args.run(args) or 0)
    except (FileNotFoundError, ValueError) as error:
        print(f"mhfu {args.command}: {error}", file=sys.stderr)
        return 1
