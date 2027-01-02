# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`verify`, `validate`, `pose`, `stretch`, `floor` and `fidelity`: offline checks of a built
port."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.files import monster_pac

from .. import build, constraints, data, fidelity, layout, manifest, p3monster, pose, verify
from ..motion import frames

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("verify", help="the structural audit of a built port")
    parser.add_argument("port", type=Path, help="a built model PAC")
    parser.add_argument(
        "--manifest", type=Path, help="also check the donor's rig and skin and the host's tip"
    )
    parser.add_argument("--host", type=int, metavar="SPECIES", help="check this host's tip")
    data.add_arguments(parser)
    parser.set_defaults(run=run_verify)

    parser = sub.add_parser("validate", help="the engine's rules on any monster PAC")
    parser.add_argument("pac", type=Path)
    parser.add_argument(
        "--template", type=int, metavar="SPECIES", help="keep this species' bone tree"
    )
    data.add_arguments(parser)
    parser.set_defaults(run=run_validate)

    parser = sub.add_parser("pose", help="the port's clips against the donor's, joint by joint")
    parser.add_argument("port", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    data.add_arguments(parser)
    parser.set_defaults(run=run_pose)

    parser = sub.add_parser("stretch", help="how far the port's clips pull its mesh apart")
    parser.add_argument("port", type=Path)
    parser.add_argument("--slot", type=int, help="every triangle at one frame of this slot")
    parser.add_argument("--frame", type=int, help="with --slot; default: mid-clip")
    parser.add_argument("--fork", action="store_true", help="only the tear across the body fork")
    parser.add_argument("--top", type=int, default=15, help="rows to print (default: 15)")
    parser.set_defaults(run=run_stretch)

    parser = sub.add_parser("floor", help="where the rest pose puts the feet")
    parser.add_argument("pacs", type=Path, nargs="*", help="built or native model PACs")
    parser.add_argument("--host", type=int, metavar="SPECIES", help="measure this host's PAC first")
    data.add_arguments(parser)
    parser.set_defaults(run=run_floor)

    parser = sub.add_parser("fidelity", help="whether the porter keeps the donor's skin")
    parser.add_argument("manifest", type=Path)
    data.add_arguments(parser)
    parser.set_defaults(run=run_fidelity)


def run_verify(args: argparse.Namespace) -> int:
    port = verify.Port(args.port.read_bytes())
    port_manifest = manifest.load(args.manifest) if args.manifest else None
    species = port_manifest.port.host_species if port_manifest else None
    species = species if args.host is None else args.host
    frame = (
        monster_pac(args.host)
        if args.host is not None
        else port_manifest.port.host_frame
        if port_manifest
        else None
    )
    games = None if frame is None else data.from_arguments(args)
    host = None if games is None or frame is None else verify.Port(games.mhfu.read(frame))
    if port_manifest is not None and games is not None:
        donor = p3monster.read(port_manifest.source, games)
        parts = p3monster.parts(donor, port_manifest.build)
        checks = verify.audit(port, donor.skeleton, parts, host, species)
    else:
        checks = verify.audit(port, host=host, species=species)
    width = max(len(check.name) for check in checks)
    for check in checks:
        print(f"{'PASS' if check.ok else 'FAIL'}  {check.name:<{width}}  {check.detail}")
    failed = sum(not check.ok for check in checks)
    print(f"\n{len(checks)} checks, {failed} failed")
    return 1 if failed else 0


def run_validate(args: argparse.Namespace) -> int:
    port = verify.Port(args.pac.read_bytes())
    template = None
    if args.template is not None:
        mhfu_files = data.from_arguments(args).mhfu
        template = verify.Port(mhfu_files.read(monster_pac(args.template))).skeleton
    results = constraints.validate(port.model, port.skeleton, port.anim, template)
    for result in results:
        print(result)
    errors = sum(result.level == "error" for result in results)
    print(f"{errors} errors, {len(results) - errors} warnings")
    return 1 if errors else 0


def run_pose(args: argparse.Namespace) -> int:
    port_manifest = manifest.load(args.manifest)
    games = data.from_arguments(args)
    donor = p3monster.read(port_manifest.source, games)
    placed = donor.layout(port_manifest, build.host(port_manifest, games))
    port = verify.Port(args.port.read_bytes())
    clips = layout.clips(placed, donor.clips)
    comparison = pose.compare(
        port, donor.skeleton, clips, p3monster.record_map(donor, port_manifest.build)
    )
    print(
        f"{comparison.matched} of {comparison.bones} donor bones placed (pad {comparison.pad}), "
        f"{comparison.compared} compared"
    )
    print(
        f"{'entry':>5} {'clip':>4} {'joints':>6} {'median':>8} {'p90':>8} {'worst':>8} {'lift':>7}"
    )
    for clip_result in comparison.slots:
        print(
            f"{clip_result.slot:>5} {placed.entries[clip_result.slot]:>4} {clip_result.joints:>6} "
            f"{clip_result.median:>8.2f} {clip_result.p90:>8.2f} "
            f"{clip_result.worst:>8.2f} {clip_result.lift:>7.1f}"
        )
    if comparison.absent:
        print(f"entries the port leaves empty: {' '.join(map(str, comparison.absent))}")
    if comparison.partial:
        shown = ", ".join(
            f"{slot} ({matched} of {total} joints)" for slot, matched, total in comparison.partial
        )
        print(f"filled in only some parts, not compared: {shown}")
    verdict = "plays its donor's moveset" if comparison.ok else "differs from its donor"
    print(
        f"{len(comparison.slots)} clips, worst {comparison.worst:.2f} units (tolerance "
        f"{pose.TOLERANCE}): {verdict}"
    )
    return 0 if comparison.ok else 1


def run_stretch(args: argparse.Namespace) -> int:
    port = verify.Port(args.port.read_bytes())
    if args.fork:
        tear = verify.tear(port)
        print("no edge crosses the body fork" if tear is None else f"worst tear {tear}")
        print(f"gate: {verify.TEAR_LIMIT:.0f} units")
        return 0
    if args.slot is not None:
        clip = port.clip(args.slot)
        if clip is None:
            raise ValueError(f"slot {args.slot} is empty in this port")
        frame = args.frame if args.frame is not None else frames(clip) // 2
        rows = verify.faces(port, args.slot, frame)
        print(f"slot {args.slot} frame {frame}: {len(rows)} triangles grow")
        print(
            f"grown >50: {sum(stretch.growth > 50 for stretch, _ in rows)}, "
            f">150: {sum(stretch.growth > 150 for stretch, _ in rows)}"
        )
        for stretch, ratio in rows[: args.top]:
            print(
                f"  +{stretch.growth:7.0f}  {ratio:5.1f}x  group {stretch.group:3d}  joints "
                f"{_pair(stretch)}"
            )
        return 0
    worst = verify.worst(port)
    print(f"{len(worst)} clip samples, worst {worst[0].growth:.0f} units" if worst else "no clips")
    for stretch in worst[: args.top]:
        print(
            f"  +{stretch.growth:7.0f}  slot {stretch.slot:3d} frame {stretch.frame:3d}  group "
            f"{stretch.group:3d}  "
            f"joints {_pair(stretch)}"
        )
    return 0


def run_floor(args: argparse.Namespace) -> int:
    pacs: list[tuple[str, bytes]] = []
    if args.host is not None:
        mhfu_files = data.from_arguments(args).mhfu
        pacs.append((f"host {args.host}", mhfu_files.read(monster_pac(args.host))))
    pacs += [(pac_path.name, pac_path.read_bytes()) for pac_path in args.pacs]
    if not pacs:
        raise ValueError("give PACs to measure, or --host")
    rows = [(name, pose.rest_floor(verify.Port(pac))) for name, pac in pacs]
    width = max(len(name) for name, _ in rows)
    print(f"{'':<{width}}  {'floor':>7}  {'vertex':>6}  joint")
    for name, floor in rows:
        print(f"{name:<{width}}  {floor.height:>7.1f}  {floor.vertex:>6}  {floor.joint}")
    if len(rows) > 1:
        (first, first_floor), (last, last_floor) = rows[0], rows[-1]
        print(
            f"\n{last} stands {last_floor.height - first_floor.height:+.1f} units against {first}"
        )
    return 0


def run_fidelity(args: argparse.Namespace) -> int:
    scores = fidelity.of_build(manifest.load(args.manifest), data.from_arguments(args))
    print(f"{scores.vertices} vertices, donor {scores.expected}")
    print(f"on other joints than the donor's: {scores.wrong_set}")
    print(
        f"weight error: worst {scores.max_error:.6f}, mean {scores.mean_error:.6f} "
        f"(one u8 step {fidelity.WEIGHT_STEP:.6f})"
    )
    print("keeps the donor's skin" if scores.ok else "does not keep the donor's skin")
    return 0 if scores.ok else 1


def _pair(stretch: verify.Stretch) -> str:
    return "-".join(map(str, stretch.joints))
