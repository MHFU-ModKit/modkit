# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu moveset`, `mhfu phases`, `mhfu chain`: what a big monster's overlay does per action,
what ends each action, and what comes after it."""

from __future__ import annotations

import argparse
import collections
from pathlib import Path
from typing import TYPE_CHECKING

from .. import files
from ..em import phases
from ..em.chain import Chain, Edge
from ..em.moveset import Moveset

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "moveset", help="a big monster's (main, sub) pairs, handlers, animations"
    )
    parser.add_argument("species", type=int, help="overlay species (em number)")
    parser.add_argument("--main", type=int, help="only this main state")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=moveset)

    parser = sub.add_parser("phases", help="what ends each of a big monster's actions")
    parser.add_argument("species", type=int, help="overlay species (em number)")
    parser.add_argument("--main", type=int, help="only this main state")
    parser.add_argument("--budget", action="store_true", help="budget-gated actions: who owns it")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=phases_)

    parser = sub.add_parser("chain", help="which pair a big monster's action hands off to")
    parser.add_argument("species", type=int, help="overlay species (em number)")
    parser.add_argument(
        "pair", type=int, nargs="*", metavar="MAIN SUB", help="one pair, every edge"
    )
    parser.add_argument("--as", dest="as_species", type=int, help="species byte (default: its own)")
    parser.add_argument("--brain", action="store_true", help="enter calls outside the handlers")
    parser.add_argument("--enter", action="store_true", help="enter(main, id) -> pair, per main")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=chain)


def _moveset(args: argparse.Namespace) -> Moveset:
    if args.species not in files.EM_SPECIES:
        raise ValueError(f"no big-monster overlay for species {args.species}")
    return Moveset(files.Extracted.find(args.data).species_overlay(args.species))


def moveset(args: argparse.Namespace) -> int:
    moveset_info = _moveset(args)
    if moveset_info.tick is None:
        print(f"{moveset_info.ovl.name}: no switch on the main state")
        return 1
    print(f"{moveset_info.ovl.name}: action tick 0x{moveset_info.tick_entry:08X}")
    for main_id, main in sorted(moveset_info.mains.items()):
        if args.main is not None and main_id != args.main:
            continue
        subs = "no sub switch" if main.switch is None else f"{len(main.switch.targets)} subs"
        print(f"main {main_id}: 0x{main.dispatcher:08X}  {subs}")
        for (pair_main_id, sub), pair in sorted(moveset_info.pairs.items()):
            if pair_main_id != main_id:
                continue
            if pair.handler is None:
                print(f"  ({main_id},{sub:3d})  inline at 0x{pair.case:08X}")
                continue
            anim = moveset_info.animations(pair)
            ids = ",".join(map(str, anim.ids)) + (",computed" if anim.computed else "")
            given = " ".join(f"{key}={value}" for key, value in pair.args.items())
            print(
                f"  ({main_id},{sub:3d})  0x{pair.handler:08X}  anim {ids or '-'}  {given}".rstrip()
            )
    return 0


def phases_(args: argparse.Namespace) -> int:
    moveset_info = _moveset(args)
    counts: collections.Counter[str] = collections.Counter()
    for (main_id, sub), pair in sorted(moveset_info.pairs.items()):
        if pair.handler is None or (args.main is not None and main_id != args.main):
            continue
        gate = phases.gates(moveset_info.code, pair.handler)
        counts[gate.ends_on] += 1
        if args.budget:
            if gate.ends_on == "budget":
                seeds = phases.budget_seeds(moveset_info.code, pair.handler)
                owner = f"phase 0 seeds {list(seeds)}" if seeds else "a post-hook owns it"
                print(f"  ({main_id},{sub:3d})  0x{pair.handler:08X}  {owner}")
            continue
        frames = ",".join("?" if frame is None else f"{frame:g}" for frame in gate.reached) or "-"
        crosses = ",".join("?" if frame is None else f"{frame:g}" for frame in gate.crosses) or "-"
        print(
            f"  ({main_id},{sub:3d})  0x{pair.handler:08X}  {gate.ends_on:11s}  reached {frames}"
            f"  crosses {crosses}  clip {gate.clip_done}  budget {gate.budget}"
        )
    if not args.budget:
        print("  " + ", ".join(f"{count} {kind}" for kind, count in counts.most_common()))
    return 0


def _edge(edge: Edge) -> str:
    targets = (
        "(computed)"
        if edge.computed
        else " ".join(f"({main_id},{sub_id})" for main_id, sub_id in edge.targets) or "nothing"
    )
    call = f"{edge.kind}({edge.main},{edge.id},{edge.mode})"
    via = " via " + ",".join(f"0x{address:08X}" for address in edge.via) if edge.via else ""
    guards = f"  [{' & '.join(edge.guards)}]" if edge.guards else ""
    if edge.alts:
        guards += "  (or " + " / ".join(" & ".join(alternative) for alternative in edge.alts) + ")"
    return f"{call} -> {targets}{via}{guards}  @0x{edge.site:08X}"


def chain(args: argparse.Namespace) -> int:
    moveset_info = _moveset(args)
    handoffs = Chain(moveset_info, args.as_species)
    if args.enter:
        for main, rows in sorted(handoffs.enter.table().items()):
            for sub_id, targets in sorted(rows.items()):
                shown = (
                    "(computed)" if targets is None else " ".join(map(str, targets)) or "nothing"
                )
                print(f"  enter({main},{sub_id:3d}) -> {shown}")
        return 0
    if args.brain:
        for handler, edges in handoffs.brain.items():
            print(f"0x{handler:08X}: {len(edges)} edge(s)")
            for edge in edges:
                print("    " + _edge(edge))
        return 0
    if args.pair:
        if len(args.pair) != 2:
            raise ValueError("a pair is MAIN SUB")
        link = handoffs.pairs.get((args.pair[0], args.pair[1]))
        if link is None:
            print(f"({args.pair[0]},{args.pair[1]}) has no handler")
            return 1
        print(f"({args.pair[0]},{args.pair[1]}) handler 0x{link.handler:08X}")
        for edge in link.next:
            print("    " + _edge(edge))
        return 0
    handed = sum(1 for link in handoffs.pairs.values() if link.next)
    print(
        f"{moveset_info.ovl.name}: {len(handoffs.pairs)} pairs with a handler, {handed} hand off; "
        "enter-action "
        f"{'-' if handoffs.enter.function is None else f'0x{handoffs.enter.function:08X}'}"
    )
    for (main_id, sub), link in sorted(handoffs.pairs.items()):
        if not link.next:
            continue
        succ = sorted({target for edge in link.next for target in edge.targets})
        computed = sum(1 for edge in link.next if edge.computed)
        extra = f"  +{computed} computed" if computed else ""
        print(
            f"  ({main_id},{sub:3d}) -> "
            f"{' '.join(f'({next_main},{next_sub})' for next_main, next_sub in succ) or '-'}{extra}"
        )
    return 0
