# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`scorecard show` and `scorecard check`: read a port scorecard where the studio is not
installed."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from ..rating.markdown import markdown
from ..rating.model import RatingError, load_scorecard

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register", "run_check", "run_show"]


def register(sub: Subparsers) -> None:
    """Adds `scorecard show` and `scorecard check`."""
    parser = sub.add_parser("scorecard", help="read a port scorecard")
    commands = parser.add_subparsers(dest="scorecard_command", required=True, metavar="COMMAND")
    show = commands.add_parser("show", help="print a scorecard as Markdown")
    show.add_argument("card", type=Path, help="a scorecard.json")
    show.set_defaults(run=run_show)
    check = commands.add_parser("check", help="check scorecards against the schema")
    check.add_argument("cards", type=Path, nargs="+", help="scorecard.json files")
    check.set_defaults(run=run_check)


def run_show(args: argparse.Namespace) -> int:
    """Prints the card as Markdown."""
    print(markdown(load_scorecard(args.card)), end="")
    return 0


def run_check(args: argparse.Namespace) -> int:
    """Loads every card; 1 when one does not load, each problem on stderr."""
    failed = 0
    for path in args.cards:
        try:
            load_scorecard(path)
        except (RatingError, FileNotFoundError) as error:
            print(error, file=sys.stderr)
            failed += 1
        else:
            print(f"ok {path}")
    return 1 if failed else 0
