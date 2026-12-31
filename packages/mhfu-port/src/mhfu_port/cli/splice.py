# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port splice`: a manifest's `[brain]` translated into its host's AI script, as findings,
source or a brain file."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import addresses, inject
from mhfu.files import Extracted, em_label
from mhfu.findings import Finding
from mhfu_ai_script import brainfile, source, stick
from mhfu_ai_script import build as script_build
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.budget import LIMIT
from mhfu_ai_script.build import Built, lift_row

from .. import data, lua_modules, manifest, moves
from ..brain import charge, fatigue, frontier, own, p3, splice

if TYPE_CHECKING:
    from . import Subparsers

__all__ = [
    "SpliceReport",
    "brain_file",
    "compile_brain",
    "frontier_report",
    "register",
    "routines",
    "place_port",
    "ship_brain",
    "splice_report",
    "summary",
]


DONORS: Mapping[manifest.Game, str] = {"mhp3rd": "MHP3rd", "frontier": "Frontier"}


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
    parser.add_argument(
        "--frontier-data",
        type=Path,
        help=f"the Frontier client's directory, or its {frontier.CLIENT} (default: $MHFZ_DATA)",
    )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    port_manifest = manifest.load(args.manifest)
    if port_manifest.brain is None:
        raise ValueError(f"{args.manifest} has no [brain] table")
    if port_manifest.source.game == manifest.FRONTIER:
        report = frontier_report(
            port_manifest, Extracted.find(args.data), frontier.find(args.frontier_data)
        )
    else:
        games = data.from_arguments(args)
        port_manifest, derived = own.expand(port_manifest, games)
        report = splice_report(port_manifest, games, derived)
    spliced, built, findings = report.spliced, report.built, report.findings
    brain_spec = report.brain
    row = port_manifest.port.host_species
    print(
        f"splice {port_manifest.port.name}: {DONORS[port_manifest.source.game]} "
        f"{brain_spec.donor} {brain_spec.entry} into "
        f"em{row} {brain_spec.splice}"
    )
    print(summary(spliced, built, findings, report.stamina, report.charging))
    for finding in findings:
        print(finding)
    ok = not any(finding.level == "error" for finding in findings)
    if args.source:
        print("\n".join(routines(built)))
    if args.out:
        print(f"wrote {brainfile.save(brain_file(report, port_manifest), args.out)}")
    return 0 if ok else 1


def compile_brain(report: SpliceReport, port_manifest: manifest.Manifest, mhfu: Extracted) -> Built:
    """`brain_file`'s row as `mhfu brain deploy --doc` builds it, nothing written; ValueError
    when there is no container."""
    made = brain_file(report, port_manifest)
    built = script_build.compile(made, mhfu, made.overlay)
    if built.container is None:
        raise ValueError(f"row {built.row} has errors, so there is no container to ship")
    return built


def ship_brain(built: Built, port_manifest: manifest.Manifest, folder: Path) -> Path:
    """The port's container in the brain directory `folder`. Says a mod beside it that still
    installs a script on the host's row, as a deploy of the port once did."""
    species = port_manifest.port.host_species
    stale = folder.resolve().parent / Path(inject.MODS_SUBDIR).name / inject.brain_module(species)
    if stale.is_file():
        print(f"{stale} still changes {em_label(species)}'s script: remove it unless it is yours")
    return stick.ship_port(built, port_manifest.port.name, folder)


def place_port(
    brain: tuple[Built, Path] | None,
    port_manifest: manifest.Manifest,
    made: Mapping[str, str],
    lib: Path,
) -> list[Path]:
    """The brain's container into its directory, then the modules `made` into `lib`, which name its
    id: a game that reloads a module finds that brain. What was written."""
    written = []
    if brain is not None:
        written.append(ship_brain(brain[0], port_manifest, brain[1]))
    if made:
        written += lua_modules.place(made, lib)
    return written


def brain_file(report: SpliceReport, port_manifest: manifest.Manifest) -> brainfile.BrainFile:
    """The host row's edits of `report` as a brain file, each own move's pair named; ValueError
    when the splice has errors."""
    if any(finding.level == "error" for finding in report.findings):
        raise ValueError("the splice has errors, so there is no brain file")
    port = port_manifest.port
    made = brainfile.new(port.host_species, port.name)
    made.pairs |= {
        (addresses.OWN_MOVE_MAIN, sub): name for name, sub in report.spliced.slots.items()
    }
    made.pairs |= {
        (addresses.OWN_COMBO_MAIN, number): " + ".join(combo)
        for combo, number in moves.combo_ids(port_manifest).items()
    }
    made.put(report.spliced.edits)
    return made


@dataclass(frozen=True)
class SpliceReport:
    """What translating a manifest's `[brain]` into its host's script came to."""

    brain: manifest.Brain
    spliced: splice.Spliced
    built: Built
    findings: list[Finding]
    """The derivation's, the fatigue and charge tables', the splice's and the script build's."""
    stamina: fatigue.Fatigue | None
    charging: charge.Charge | None


def splice_report(
    port_manifest: manifest.Manifest, games: data.Data, derived: Sequence[Finding] = ()
) -> SpliceReport:
    """The `[brain]` of `port_manifest` (own moves already derived, `derived` their findings)
    spliced into its host's script and built; ValueError without a `[brain]`."""
    brain_spec = port_manifest.brain
    if brain_spec is None:
        raise ValueError(f"{port_manifest.port.name} has no [brain] table")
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
        moves.stands(port_manifest),
    )
    built = Built.from_lift(host, spliced.edits)
    findings = [*derived, *helper, *powered, *spliced.findings, *built.findings]
    return SpliceReport(brain_spec, spliced, built, findings, stamina, charging)


def frontier_report(
    port_manifest: manifest.Manifest, mhfu: Extracted, client: Path
) -> SpliceReport:
    """`splice_report` for a Frontier donor, its script read from the library `client`."""
    brain_spec = port_manifest.brain
    if brain_spec is None:
        raise ValueError(f"{port_manifest.port.name} has no [brain] table")
    row = port_manifest.port.host_species
    host = lift_row(mhfu, row, row)
    translator = frontier.Translator(
        frontier.lift(client, brain_spec.donor, brain_spec.entry),
        brain_spec,
        moves.slots(port_manifest),
        moves.picks(port_manifest),
        moves.combo_ids(port_manifest),
    )
    spliced = splice.graft(host, translator)
    built = Built.from_lift(host, spliced.edits)
    return SpliceReport(
        brain_spec, spliced, built, [*spliced.findings, *built.findings], None, None
    )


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
