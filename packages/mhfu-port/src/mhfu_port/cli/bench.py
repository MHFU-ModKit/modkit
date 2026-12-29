# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port bench`: a port's moves against the original's, from one snapshot of each game."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ppsspp_debug.snapshot import Snapshot

from .. import data, manifest
from ..bench import Bench, Level, Rules, Verdict, default_rules

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["as_data", "describe", "register", "run", "summary"]


def register(sub: Subparsers) -> None:
    """Adds `bench`."""
    parser = sub.add_parser(
        "bench",
        help="play the port's moves and the original's from snapshots of both games and compare",
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("original", type=Path, help="folder of the MHP3rd snapshot")
    parser.add_argument("port", type=Path, help="folder of the MHFU snapshot, of this build")
    parser.add_argument(
        "--pairs", nargs="+", metavar="MAIN,SUB", help="only these donor pairs (default: all)"
    )
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write every gap here")
    parser.add_argument("--jobs", type=int, default=4, help="replays at a time (default: 4)")
    data.add_arguments(parser)
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    """Prints each pair's verdict; 1 when one is wrong in a way the manifest does not name."""
    rules = default_rules()
    bench = Bench.open(
        manifest.load(args.manifest),
        data.from_arguments(args),
        Snapshot(args.original),
        Snapshot(args.port),
        rules,
    )
    known = bench.pairs()
    pairs = [manifest.pair_of(text) for text in args.pairs] if args.pairs else known
    if unknown := [pair for pair in pairs if pair not in known]:
        raise ValueError(f"not a pair the bench covers: {unknown}")
    verdicts = []
    for verdict in bench.run(pairs, args.jobs):
        print(describe(verdict, rules), flush=True)
        verdicts.append(verdict)
    for pair, why in bench.skipped.items():
        print(f"{_name(pair)}  skipped: {why}")
    print(summary(verdicts))
    if args.json:
        args.json.write_text(json.dumps([as_data(one) for one in verdicts], indent=1) + "\n")
    return int(any(verdict.failed for verdict in verdicts))


def _name(pair: manifest.Pair) -> str:
    return f"{pair[0]},{pair[1]}".ljust(6)


def describe(verdict: Verdict, rules: Rules) -> str:
    """One line a pair: how it plays, then each measure that shows where it is largest."""
    out = [f"{_name(verdict.pair)}  {verdict.level.name.lower():7}"]
    shown = [name for name, level in verdict.levels.items() if level is not Level.SAME]
    for measure in sorted(shown, key=lambda name: -verdict.levels[name]):
        gap, situation = verdict.worst(measure)
        text = f"{measure} {gap.value:.3g} {rules.limits[measure].unit}"
        if gap.clip is not None:
            text += f" in clip {gap.clip}"
        text += f" at {situation.bearing:g}" + (" the other way up" if situation.stance else "")
        if measure in verdict.wrong:
            text += " (named)" if measure in verdict.named else " WRONG"
        out.append(text)
    if verdict.outdated:
        out.append(f"its deviation names {', '.join(sorted(verdict.outdated))}: not wrong any more")
    return "  ".join(out).rstrip()


def summary(verdicts: Iterable[Verdict]) -> str:
    """How many pairs play how."""
    verdicts = list(verdicts)
    count = Counter(verdict.level for verdict in verdicts)
    named = sum(verdict.level is Level.WRONG and not verdict.failed for verdict in verdicts)
    parts = [f"{count[level]} {level.name.lower()}" for level in Level]
    return f"{len(verdicts)} pairs: {', '.join(parts)}" + (f" ({named} named)" if named else "")


def as_data(verdict: Verdict) -> dict[str, Any]:
    """A verdict for JSON: every gap in every situation."""
    return {
        "pair": list(verdict.pair),
        "level": verdict.level.name.lower(),
        "wrong": sorted(verdict.wrong),
        "named": sorted(verdict.named),
        "situations": [
            {
                "bearing": situation.bearing,
                "stance": situation.stance,
                "distance": situation.distance,
                "gaps": {gap.measure: {"value": gap.value, "clip": gap.clip} for gap in gaps},
            }
            for situation, gaps in verdict.gaps.items()
        ],
    }
