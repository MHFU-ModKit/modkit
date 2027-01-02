# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's `[brain]` in its host's script: what came of it, as a report, a brain file and the
container the port ships."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mhfu import addresses, inject
from mhfu.files import Extracted, em_label
from mhfu.findings import Finding
from mhfu_ai_script import brainfile, source, stick
from mhfu_ai_script import build as script_build
from mhfu_ai_script.budget import LIMIT
from mhfu_ai_script.build import Built, lift_row

from .. import donors, hosts, lua_modules, moves
from ..data import Data
from ..manifest import Brain, Manifest
from . import leave
from .charge import Charge
from .fatigue import Fatigue
from .splice import Spliced

__all__ = [
    "SpliceReport",
    "brain_file",
    "compile_brain",
    "place_port",
    "routines",
    "ship_brain",
    "splice_report",
    "summary",
]


@dataclass(frozen=True)
class SpliceReport:
    """What translating a manifest's `[brain]` into its host's script came to."""

    brain: Brain
    spliced: Spliced
    built: Built
    findings: list[Finding]
    """The derivation's, the fatigue and charge tables', the splice's and the script build's."""
    stamina: Fatigue | None
    charging: Charge | None


def splice_report(
    port_manifest: Manifest, games: Data, derived: Sequence[Finding] = ()
) -> SpliceReport:
    """The `[brain]` of `port_manifest` (own moves already derived, `derived` their findings)
    spliced into its host's script and built; ValueError without a `[brain]`."""
    if port_manifest.brain is None:
        raise ValueError(f"{port_manifest.port.name} has no [brain] table")
    row = port_manifest.port.host_species
    host = lift_row(games.mhfu, row, row)
    made = donors.of_port(port_manifest).graft(port_manifest, games, host)
    built = Built.from_lift(host, made.spliced.edits)
    findings = [*derived, *made.findings, *made.spliced.findings, *built.findings]
    known = hosts.HOSTS.get(row)
    if port_manifest.brain.leaving and known and known.flight:
        findings += leave.still_flies(built.program, known.flight)
    return SpliceReport(
        port_manifest.brain, made.spliced, built, findings, made.stamina, made.charging
    )


def brain_file(report: SpliceReport, port_manifest: Manifest) -> brainfile.BrainFile:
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
        (addresses.OWN_COMBO_MAIN, number): " + ".join(filter(None, combo))
        for combo, number in moves.combo_ids(port_manifest).items()
    }
    made.put(report.spliced.edits)
    return made


def compile_brain(report: SpliceReport, port_manifest: Manifest, mhfu: Extracted) -> Built:
    """`brain_file`'s row as `mhfu brain deploy --doc` builds it, nothing written; ValueError
    when there is no container."""
    made = brain_file(report, port_manifest)
    built = script_build.compile(made, mhfu, made.overlay)
    if built.container is None:
        raise ValueError(f"row {built.row} has errors, so there is no container to ship")
    return built


def ship_brain(built: Built, port_manifest: Manifest, folder: Path) -> Path | None:
    """The port's container in the brain directory `folder`; None when it is there already. Says a
    mod beside it that still installs a script on the host's row, as a deploy of the port once
    did."""
    species, name = port_manifest.port.host_species, port_manifest.port.name
    stale = inject.beside(folder, inject.MODS_SUBDIR) / inject.brain_module(species)
    if stale.is_file():
        print(f"{stale} still changes {em_label(species)}'s script: remove it unless it is yours")
    there = folder / inject.port_brain_filename(name)
    if there.is_file() and there.read_bytes() == built.container:
        return None
    return stick.ship_port(built, name, folder)


def place_port(
    brain: tuple[Built, Path] | None,
    port_manifest: Manifest,
    made: Mapping[str, str],
    lib: Path,
) -> list[Path]:
    """The brain's container into its directory, then the modules `made` into `lib`, which name its
    id: a game that reloads a module finds that brain. What was written."""
    with lua_modules.placing(made, lib) as modules:
        container = None if brain is None else ship_brain(brain[0], port_manifest, brain[1])
    return modules if container is None else [container, *modules]


def summary(
    spliced: Spliced,
    built: Built,
    findings: list[Finding],
    stamina: Fatigue | None = None,
    charging: Charge | None = None,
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
