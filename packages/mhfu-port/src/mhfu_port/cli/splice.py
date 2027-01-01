# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port splice`: a manifest's `[brain]` translated into its host's AI script, as findings,
source or a brain file."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu_ai_script import brainfile

from .. import data, donors, manifest
from ..brain.report import brain_file, routines, splice_report, summary

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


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
    if port_manifest.brain is None:
        raise ValueError(f"{args.manifest} has no [brain] table")
    games = data.from_arguments(args)
    prepared, derived = donors.of_port(port_manifest).derived(port_manifest, games)
    port_manifest = prepared.manifest
    report = splice_report(port_manifest, games, derived)
    spliced, built, findings = report.spliced, report.built, report.findings
    brain_spec = report.brain
    row = port_manifest.port.host_species
    print(
        f"splice {port_manifest.port.name}: {donors.game(port_manifest.source.game).name} "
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
