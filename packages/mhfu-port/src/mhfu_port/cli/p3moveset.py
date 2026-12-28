# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`p3moveset`: an MHP3rd em overlay's (main, sub) pairs and the clips they play."""

from __future__ import annotations

import argparse
import csv
import sys
from collections.abc import Iterable
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from mhfu.files import Extracted
from mhfu.overlay import Overlay

from ..p3moveset import Moveset, Pair, Pairs
from ..p3species import Species

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["COLUMNS", "register"]

COLUMNS = ("main", "sub", "kind", "handler", "clips", "computed", "next", "attacks", "rewrites")


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("p3moveset", help="an MHP3rd em overlay's (main, sub) pairs, as CSV")
    parser.add_argument(
        "id", type=int, nargs="?", help="MHP3rd monster id (23 Brute Tigrex, 40 Zinogre)"
    )
    parser.add_argument("--slot", type=int, default=0, help="overlay slot: 0 for m0, 1 for m1, ...")
    parser.add_argument("--overlay", type=Path, help="an em overlay file, instead of a monster id")
    parser.add_argument("--p3rd-data", type=Path, help="extracted MHP3rd (default: $MHP3RD_DATA)")
    parser.add_argument("-o", "--out", type=Path, help="CSV file (default: stdout)")
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    moveset = Moveset(_overlay(args), args.id)
    if not moveset.pairs:
        raise ValueError(f"{moveset.ovl.name} has no action tick: is it an MHP3rd em overlay?")
    with args.out.open("w", newline="") if args.out else nullcontext(sys.stdout) as out:
        write(moveset, out)
    pairs = moveset.pairs.values()
    print(
        f"{len(pairs)} pairs, {sum(bool(pair.clips) for pair in pairs)} play clips, "
        f"{sum(pair.computed for pair in pairs)} with an id this walk cannot resolve; "
        f"{len(moveset.sites) - len(moveset.orphans)} of {len(moveset.sites)} play calls reached, "
        f"{len(moveset.translator)} pairs the translator rewrites",
        file=sys.stderr,
    )
    return 0


def _overlay(args: argparse.Namespace) -> Overlay:
    if (args.id is None) == (args.overlay is None):
        raise ValueError("give a monster id or --overlay FILE")
    if args.overlay is not None:
        return Overlay.from_path(args.overlay)
    extracted = Extracted.find(args.p3rd_data, env="MHP3RD_DATA")
    slots = Species.read(extracted).slots.get(args.id, ())
    if args.slot >= len(slots):
        raise ValueError(f"id {args.id} has {len(slots)} slots, not {args.slot + 1}")
    return extracted.overlay(slots[args.slot].file)


def write(moveset: Moveset, out: TextIO) -> None:
    """One row per pair: the clips and the pairs entered, space-separated."""
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for pair in moveset.pairs.values():
        writer.writerow(_row(pair, moveset.translator.get((pair.main, pair.sub), ())))


def _row(pair: Pair, rewrites: Iterable[Pairs]) -> tuple[object, ...]:
    return (
        pair.main,
        pair.sub,
        pair.kind,
        "" if pair.handler is None else f"0x{pair.handler:08X}",
        " ".join(map(str, pair.clips)),
        "yes" if pair.computed else "",
        _pairs(pair.next),
        " ".join(
            ":".join("?" if value is None else str(value) for value in attack)
            for attack in pair.attacks
        ),
        _pairs(sorted(rewrites)),
    )


def _pairs(pairs: Iterable[Pairs]) -> str:
    return " ".join(f"{main}:{sub}" for main, sub in pairs)
