# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `mhfu-port` command. Each module in this package adds its subcommands through `register`."""

from __future__ import annotations

import argparse
import pkgutil
import sys
from importlib import import_module
from typing import TYPE_CHECKING, TypeAlias

from mhfu.em.script.check import Finding

if TYPE_CHECKING:
    Subparsers: TypeAlias = argparse._SubParsersAction[argparse.ArgumentParser]


def finding_line(finding: Finding) -> str:
    """A finding as one line: `warning P3_X item: text`."""
    where = f" {finding.item}" if finding.item else ""
    return f"{finding.level:7} {finding.code}{where}: {finding.text}"


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mhfu-port", description="Port MHP3rd monsters into MHFU (EU)."
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in sorted(module.name for module in pkgutil.iter_modules(__path__)):
        import_module(f"{__name__}.{module}").register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return int(args.run(args) or 0)
    except (FileNotFoundError, ValueError) as error:
        print(f"mhfu-port {args.command}: {error}", file=sys.stderr)
        return 1
