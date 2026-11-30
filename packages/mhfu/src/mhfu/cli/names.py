# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu names build|show|coverage`: names for EU's code from the MHP2G decomp."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import names, symbols
from ..files import Extracted, em_label
from ..names.decomp import Decomp
from . import arguments

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["Decomp", "Extracted", "names", "register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("names", help="names for EU's code from the MHP2G decomp")
    cmd = parser.add_subparsers(dest="names_command", required=True, metavar="COMMAND")

    build_parser = cmd.add_parser("build", help="match JP's code to EU's and write the names table")
    build_parser.add_argument("--data", type=Path, help="extracted MHFU EU (default: $MHFU_DATA)")
    build_parser.add_argument("--jp", type=Path, help="extracted MHP2G (default: $MHP2G_DATA)")
    build_parser.add_argument(
        "--decomp", type=Path, help="mhp2g-decomp checkout (default: $MHP2G_DECOMP)"
    )
    build_parser.add_argument(
        "-o", "--output", type=Path, help="default: $MHFU_NAMES, else in ~/.cache/modkit"
    )
    build_parser.set_defaults(run=build)

    show_parser = cmd.add_parser(
        "show", help="what an address is called, or the names holding TEXT"
    )
    show_parser.add_argument("what", metavar="ADDR|TEXT")
    show_parser.set_defaults(run=show)

    coverage_parser = cmd.add_parser(
        "coverage", help="what the table names, by module and of em calls"
    )
    coverage_parser.add_argument(
        "--data", type=Path, help="extracted MHFU EU (default: $MHFU_DATA)"
    )
    coverage_parser.add_argument(
        "--em", type=int, default=75, help="the species whose outbound calls count"
    )
    coverage_parser.set_defaults(run=coverage)


def build(args: argparse.Namespace) -> int:
    table = names.build(
        Extracted.find(args.data),
        Extracted.find(args.jp, env="MHP2G_DATA"),
        Decomp.find(args.decomp),
        lambda step: print(step, file=sys.stderr),
    )
    path = names.write(table, args.output)
    print(f"{len(table['names'])} names, {len(table['functions'])} functions -> {path}")
    return 0


def show(args: argparse.Namespace) -> int:
    table = _table()
    try:
        address = arguments.address(args.what)
    except argparse.ArgumentTypeError:
        found = [
            (key, entry)
            for kind in ("names", "data")
            for key, entry in table.get(kind, {}).items()
            if args.what in entry["name"] or args.what in entry["symbol"]
        ]
        for key, entry in sorted(found):
            print(
                f"{key}  {entry['name']}  (JP {entry['jp']} {entry['module']}, "
                f"{entry.get('how', 'data')})"
            )
        return 0 if found else 1
    key = f"0x{address:08X}"
    if own := symbols.own(address):
        print(f"{key}  {own}  (addresses.toml)")
    for kind in ("names", "data", "functions"):
        if entry := table.get(kind, {}).get(key):
            print(f"{key}  {kind}: " + json.dumps(entry))
            return 0
    return 0 if own else 1


def coverage(args: argparse.Namespace) -> int:
    table, game = _table(), Extracted.find(args.data)
    head = f"{'module':<10} {'JP fns':>7} {'EU fns':>7} {'matched':>8} {'named':>6} {'mapped':>7}"
    print(head)
    for module, counts in table["coverage"].items():
        if module in names.MODULES:
            matched = sum(counts["matched"].values())
            print(
                f"{module:<10} {counts['jp_functions']:>7} {counts['eu_functions']:>7} "
                f"{matched:>8} "
                f"{counts['named']:>6} {counts['named_mapped']:>7}"
            )
    calls = table["coverage"]["calls"]
    print(
        "call sites of same-code pairs: "
        + ", ".join(f"{count} {key}" for key, count in calls.items())
    )
    targets = names.outbound(game.species_overlay(args.em))
    sites = sum(targets.values())
    print(f"{em_label(args.em)} outbound: {len(targets)} targets, {sites} call sites")
    known = {int(key, 16) for key in table["names"]}
    matched = {int(key, 16) for key in table["functions"]}
    rows: list[tuple[str, Callable[[int], object]]] = [
        ("addresses.toml", symbols.own),
        ("names table", known.__contains__),
        ("either", lambda address: symbols.own(address) or address in known),
        ("matched to JP", matched.__contains__),
    ]
    for label, has in rows:
        hit = [target for target in targets if has(target)]
        share = sum(targets[target] for target in hit) / sites if sites else 0.0
        print(f"  {label:<15} {len(hit):>4} targets {share:>6.1%} of sites")
    return 0


def _table() -> dict[str, Any]:
    path = symbols.names_path()
    if not path.exists():
        raise FileNotFoundError(f"no names table at {path}: run `mhfu names build`")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data
