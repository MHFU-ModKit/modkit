# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port splice`: a manifest's `[brain]` translated into its host's AI script, as findings,
source or a brain file."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import addresses
from mhfu.em.script import brainfile, source
from mhfu.em.script import vars as script_vars
from mhfu.em.script.budget import LIMIT
from mhfu.em.script.build import Built, lift_row
from mhfu.em.script.check import Finding

from .. import data, manifest, moves
from ..brain import charge, fatigue, own, p3, splice
from . import finding_line

if TYPE_CHECKING:
    from . import Subparsers


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "splice", help="translate a manifest's [brain] into its host's AI script, and vet it"
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--source", action="store_true", help="print the new and edited routines as MHFU source"
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        help="write the host row's edits as a brain file (for `mhfu brain push|deploy --doc`), "
        "with each own move's pair named; it holds code translated from the game: keep it in the "
        "workspace, never in a repo",
    )
    data.add_arguments(parser)
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    port_manifest = manifest.load(args.manifest)
    brain_spec = port_manifest.brain
    if brain_spec is None:
        raise ValueError(f"{args.manifest} has no [brain] table")
    games = data.from_arguments(args)
    port_manifest, derived = own.expand(port_manifest, games)
    row = port_manifest.port.host_species
    host = lift_row(games.mhfu, row, row)
    overlay = games.mhfu.species_overlay(row)
    survey = script_vars.survey(host, overlay)
    donor = p3.lift(games.p3rd, brain_spec.donor, brain_spec.slot)
    stamina, helper = fatigue.table(port_manifest, games)
    charging, powered = charge.table(port_manifest, games)
    named = charging.named if charging is not None else ()
    spliced = splice.splice(
        donor,
        host,
        brain_spec,
        survey,
        moves.slots(port_manifest),
        overlay,
        named,
        moves.picks(port_manifest),
        moves.combo_ids(port_manifest),
    )
    built = Built.from_lift(host, spliced.edits)
    findings = [*derived, *helper, *powered, *spliced.findings, *built.findings]
    print(
        f"splice {port_manifest.port.name}: MHP3rd {brain_spec.donor} {brain_spec.entry} into "
        f"em{row} {brain_spec.splice}"
    )
    print(summary(spliced, built, findings, stamina, charging))
    for finding in findings:
        print(finding_line(finding))
    ok = not any(finding.level == "error" for finding in findings)
    if args.source:
        print("\n".join(routines(built)))
    if args.out:
        if not ok:
            raise ValueError(f"the splice has errors, {args.out} is not written")
        brain_file = brainfile.new(row, port_manifest.port.name)
        brain_file.pairs |= {
            (addresses.OWN_MOVE_MAIN, sub): name for name, sub in spliced.slots.items()
        }
        brain_file.put(spliced.edits)
        print(f"wrote {brainfile.save(brain_file, args.out)}")
    return 0 if ok else 1


def summary(
    spliced: splice.Spliced,
    built: Built,
    findings: list[Finding],
    stamina: fatigue.Fatigue | None = None,
    charging: charge.Charge | None = None,
) -> str:
    """What the splice came to: routines and bytes added, the longest run, the pairs used, the
    fatigue and charge tables' size."""
    added = f"{len(spliced.routines)} routines added"
    if built.image and (worst := built.budget.worst):
        grown = len(built.image.data) - (built.lift.end - built.lift.base)
        added += f", {grown:+} bytes, worst run {worst.count} of {LIMIT}"
    lines = [f"  {added}"]
    for (donor, target), uses in sorted(
        spliced.uses.items(), key=lambda use: (use[0][0], str(use[0][1]))
    ):
        target_text = (
            f"own {target} (slot {spliced.slots[target]})"
            if isinstance(target, str)
            else f"{target[0]},{target[1]}"
        )
        lines.append(f"  pair {donor[0]},{donor[1]} -> {target_text}  x{uses}")
    if stamina is not None:
        lines.append(
            f"  fatigue: {len(stamina.pairs)} pair costs, {len(stamina.own)} own moves; "
            f"stamina {stamina.starts[0]} or {stamina.starts[1]} of {stamina.max}, "
            f"tired {stamina.tired} frames"
        )
    if charging is not None:
        ups = ", ".join(
            f"{name} {levels[0]}/{levels[1]}/{levels[2]}/{levels[3]}"
            for name, levels in sorted(charging.ups.items())
        )
        lines.append(
            f"  charge: {ups or 'no charge-up'}; transform {charging.transform}; "
            f"chips {charging.chip_gauge} gauge, {charging.chip_durability} durability; "
            f"cooldowns {charging.cooldown_up} and {charging.cooldown_out}; "
            f"{len(charging.discharge)} discharge pairs"
        )
    codes = Counter(finding.code for finding in findings)
    lines.append(
        "  findings: "
        + (", ".join(f"{code} {count}" for code, count in sorted(codes.items())) or "none")
    )
    return "\n".join(lines)


def routines(built: Built) -> list[str]:
    """The source of the routines the edits changed or added."""
    touched = set(built.applied.touched)
    out: list[str] = []
    keep = False
    for line in source.render(built.program):
        if line.depth == 0:
            keep = line.text.startswith("routine ") and line.text.split()[1] in touched
            if keep and out:
                out.append("")
        if keep:
            out.append(line.text)
    return out
