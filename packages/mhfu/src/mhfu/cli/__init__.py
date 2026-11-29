# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `mhfu` command. Each module in this package adds its subcommands through `register`."""

from __future__ import annotations

import argparse
import pkgutil
import sys
from importlib import import_module
from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    Subparsers: TypeAlias = argparse._SubParsersAction[argparse.ArgumentParser]


def parser() -> argparse.ArgumentParser:
    arg_parser = argparse.ArgumentParser(
        prog="mhfu", description="Monster Hunter Freedom Unite (EU)."
    )
    sub = arg_parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in sorted(module_info.name for module_info in pkgutil.iter_modules(__path__)):
        import_module(f"{__name__}.{module}").register(sub)
    return arg_parser


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return int(args.run(args) or 0)
    except (FileNotFoundError, ValueError) as error:
        print(f"mhfu {args.command}: {error}", file=sys.stderr)
        return 1
