# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port own`: the own moves a manifest's `[brain.pairs] ... = "own"` derives from the donor,
and what the derivation could not carry over."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Collection, Iterator, Mapping
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.findings import Finding

from .. import data, donors, manifest, moves, p3motion, sequence
from ..brain import own

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["describe", "register", "say"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "own", help="list the own moves a manifest's [brain.pairs] derive from the donor"
    )
    parser.add_argument("manifest", type=Path)
    data.add_arguments(parser)
    parser.set_defaults(run=run)


def say(finding: Finding) -> None:
    """A finding on stderr, for the commands that build with derived moves."""
    print(finding, file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    port_manifest = manifest.load(args.manifest)
    if port_manifest.brain is None:
        raise ValueError(f"{args.manifest} has no [brain] table")
    donor = donors.of_port(port_manifest)
    prepared, findings = donor.derived(port_manifest, data.from_arguments(args))
    out, brought = prepared.manifest, prepared.brought
    records = () if brought is None else brought.labels
    pairs = own.pairs(out.brain) if out.brain else []
    slots = moves.slots(out)
    total = sum(move.played for move in out.moves.values())
    print(
        f"own {port_manifest.port.name}: "
        f"{donors.game(port_manifest.source.game).name} {port_manifest.brain.donor}, "
        f"{len(pairs)} pairs, "
        f"{total} own moves of {manifest.OWN_MOVES}"
    )
    listed: dict[str, str] = {}  # each move listed so far, with the head that listed it
    for pair in pairs:
        head = manifest.own_name(pair)
        print(f"{pair[0]},{pair[1]}", end="")
        if head in port_manifest.moves:
            print(f"  {head}: the manifest's own move")
            continue
        played = len(sequence.reach(out, head) & slots.keys())
        print(f"  {head}" + (f" + {played - 1} more" if played > 1 else ""))
        for line in listing(out, slots, head, listed, records):
            print(line)
    errors = [finding for finding in findings if finding.level == "error"]
    for finding in findings:
        print(finding)
    return 1 if errors else 0


def listing(
    out: manifest.Manifest,
    slots: Mapping[str, int],
    head: str,
    listed: dict[str, str],
    records: Collection[str] = (),
) -> Iterator[str]:
    """`head` and what can play after it, each described once: a move that `listed` holds is named
    with the head that listed it, and nothing after it. `records` as in `describe`."""
    todo = [head]
    while todo:
        name = todo.pop(0)
        if name not in out.moves:
            continue
        move, earlier = out.moves[name], listed.get(name)
        if move.pick is None:
            yield describe(out, name, slots.get(name), earlier, records)
        else:
            arcs = ", ".join(f"{low}-{high} {variant}" for low, high, variant in move.pick)
            then = "" if move.after is None else f", then {move.after}"
            yield f"  {name}: picks by the target's bearing, in 256ths of a turn: {arcs}{then}"
        if earlier is None:
            listed[name] = head
            variants = dict.fromkeys(variant for _, _, variant in move.pick or ())
            todo = [*variants, *([] if move.after is None else [move.after]), *todo]


def turning(swing: manifest.Swing) -> str:
    """A turn in words; empty for the clip's own or none."""
    where = "" if swing.window is None else f" in frames {swing.window[0]}-{swing.window[1]}"
    if swing.turn in ("hunter", "away"):
        side = "to" if swing.turn == "hunter" else "away from"
        where += {"turns": "", "stands": " once it plays", "only": " while it blends in"}[
            swing.hold
        ]
        return f"turns {side} the target at {swing.rate or 'the host charge'}{where}"
    if swing.turn == "fixed":
        return f"turns {swing.angle:g} degrees{where}"
    return f"turns to the target {swing.path}" if swing.turn == "aim" else ""


def describe(
    port_manifest: manifest.Manifest,
    name: str,
    slot: int | None,
    shared: str | None = None,
    records: Collection[str] = (),
) -> str:
    """One derived move: its slot, clip, frames, length, steer and motion by code, the pair it comes
    from, then its attacks. `shared` is the head of an earlier chain that already holds it,
    `records` what the port's own attack records are called."""
    move = port_manifest.moves[name]
    clip = port_manifest.clips[move.clip] if move.clip is not None else None
    head = f"  {name} (slot {slot})  clip {clip.id if clip else move.anim} {move.clip}"
    if move.start or move.stop:
        head += f"  frames {move.start}-{move.stop or 'end'}"
    if move.length is not None:
        head += f"  {move.length} AI frames"
    if move.blend:
        head += f"  blends in over {move.blend} AI frames"
    if move.steer.settles:
        head += "  turns out what the move before it left"
    if move.steer.slides:
        head += " and slides"
    head += "".join(f"  {text}" for swing in move.steer.swings if (text := turning(swing)))
    for frame, percent in move.speeds or ():
        head += f"  {percent}% speed from frame {frame}"
    if move.code_turn:
        steps = (after - before for before, after in pairwise([0, *move.code_turn]))
        head += f"  code turn {sum(map(p3motion.signed16, steps)) * 360 / 65536:+.0f} degrees"
    if move.travel:
        x, z = move.travel[-1]
        head += f"  travels {x:g}, {z:g} over {len(move.travel)} samples"
    if move.lunge is not None:
        head += f"  lunges {move.lunge.base:g} to {move.lunge.base + move.lunge.range:g}"
    if clip is not None and clip.lift is not None:
        head += f"  rises {max(clip.lift, key=abs):+g}"
    if move.near is not None:
        frames = "/".join(map(str, move.near.frames))
        head += f"  ends at frame {frames} with the target nearer than {move.near.distance}"
    if move.label:
        head += f"  ({move.label})"
    if shared is not None:
        head += f"  shared with {shared}"
    lines = [head]
    for attack in move.attacks:
        whose = "own" if attack.label in records else "host"
        frames = f"frames {attack.frame}-{attack.end}"
        lines.append(f"      {attack.label} -> {whose} record {attack.id}, {frames}")
    return "\n".join(lines)
