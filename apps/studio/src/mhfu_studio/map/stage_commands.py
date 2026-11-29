# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`studio map`: stage checks that need the collision, offline edits, and the live push."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mhfu.cli import arguments

from mhfu_studio.cli import Groups

if TYPE_CHECKING:
    from mhfu.files import Extracted
    from mhfu_map_edit.file import StageFile


HALVES = ("mesh", "collision", "textures")


def add_push_options(parser: argparse.ArgumentParser) -> None:
    """Adds the options every live push takes: port, halves, catch, hold, restore, scratch, dry."""
    parser.add_argument("--port", type=int, help="debugger port (default: PPSSPP's own)")
    for half in HALVES:
        parser.add_argument(
            f"--{half}", action="store_true", help=f"push the {half} (default: all)"
        )
    parser.add_argument("--restore", action="store_true", help="put the file's bytes back instead")
    parser.add_argument(
        "--catch",
        type=float,
        help="seconds to watch for the area reload and re-apply the mesh on it (default: none"
        " in the village, 120 in a quest area); the game runs slower meanwhile",
    )
    parser.add_argument(
        "--hold", type=float, default=0.0, help="seconds to re-apply what an area load undoes"
    )
    parser.add_argument("--scratch", type=arguments.address, help="free RAM for added collision")
    parser.add_argument("--dry", action="store_true", help="plan it offline; touch no emulator")


def register(groups: Groups) -> None:
    """Adds this area's commands; nothing heavy may be imported at module level."""
    map_group = groups.map

    def command(name: str, help: str) -> argparse.ArgumentParser:
        parser = map_group.add_parser(name, help=help)
        parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
        return parser

    parser = command(
        "exits", "where each exit lands on its target's floor (`mhfu stage exits`: the rest)"
    )
    parser.add_argument("stage", type=int, nargs="?", help="one stage's exits, each with its floor")
    parser.set_defaults(run=exits)

    parser = command("surfaces", "triangles per surface class, over every stage or one")
    parser.add_argument("stage", type=int, nargs="?")
    parser.set_defaults(run=surfaces)

    parser = command(
        "budget", "how much geometry each vertex group's primitives can be packed with"
    )
    parser.add_argument("stage", type=int)
    parser.add_argument("--sub", type=int, choices=(0, 2), help="0 terrain, 2 props (default both)")
    parser.set_defaults(run=budget)

    parser = command("textures", "a stage's texture bank, and what wears each slot")
    parser.add_argument("stage", type=int)
    parser.add_argument("--export", type=Path, metavar="DIR", help="write every image as PNG here")
    parser.set_defaults(run=textures)

    parser = command(
        "verify", "self-checks: collision planes, texture re-encode, in-place PMO layout"
    )
    parser.add_argument("stages", type=int, nargs="*", help="default: every stage")
    parser.set_defaults(run=verify)

    def edit_list(parser: argparse.ArgumentParser, required: bool) -> None:
        parser.add_argument(
            "--ops", type=Path, required=required, help="the edit list (JSON); - reads stdin"
        )
        parser.add_argument(
            "--base",
            type=Path,
            metavar="DIR",
            help="where its OBJ and PNG files are (default: the list's folder)",
        )

    parser = command("edit", "an edit list applied offline: the bytes each half writes")
    parser.add_argument("stage", type=int)
    edit_list(parser, required=True)
    parser.add_argument("--out", type=Path, metavar="DIR", help="write stNNN_subK.bin and the plan")
    parser.set_defaults(run=edit)

    parser = command("push", "push an edit list into the running game (PPSSPP's debugger)")
    parser.add_argument("--stage", type=int, required=True)
    edit_list(parser, required=False)
    add_push_options(parser)
    parser.add_argument("--undo", type=Path, metavar="FILE", help="replay a collision undo file")
    parser.add_argument(
        "--scratch-size", type=int, help="bytes free at --scratch (default: STAGE_SCRATCH's)"
    )
    parser.set_defaults(run=push)


def _game(args: argparse.Namespace) -> Extracted:
    from mhfu_studio.shell import places

    return places.extracted(given=args.data)


def exits(args: argparse.Namespace) -> int:
    from mhfu import files
    from mhfu_map_edit.checks import landings

    stages = [args.stage] if args.stage is not None else list(files.STAGES)
    found = landings(_game(args), stages)
    for landing in found:
        if args.stage is None and landing.lands:
            continue
        x, y, z = landing.dest
        floor = f"floor {landing.floor:.0f}" if landing.floor is not None else "-"
        note = f"   !! {landing.fault}" if landing.fault else ""
        print(
            f"st{landing.stage:03d} -> st{landing.target:03d}  land ({x:7.0f} {y:6.0f} {z:7.0f})  "
            f"{floor}{note}"
        )
    yes = sum(landing.lands for landing in found)
    where = len({landing.stage for landing in found})
    print(
        f"{len(found)} exits over {where} stages: {yes} land on the target's floor,"
        f" {len(found) - yes} do not"
    )
    return 0


def surfaces(args: argparse.Namespace) -> int:
    from collections import Counter

    from mhfu_map_edit import checks
    from mhfu_map_edit.file import StageFile
    from mhp_formats.fu.stage import SURFACE_BITS

    game = _game(args)

    def bits(mask: int | None) -> str:
        if mask is None:
            return "past the table"
        names = [SURFACE_BITS[bit].split(":")[0] for bit in sorted(SURFACE_BITS) if mask & bit]
        unknown = mask & ~sum(SURFACE_BITS)
        return "+".join(names + ([f"0x{unknown:X}?"] if unknown else [])) or "plain"

    if args.stage is None:
        print("mask    triangles  stages  classes")
        for mask, count in sorted(
            checks.census(game).items(), key=lambda entry: (entry[0] is None, entry[0] or 0)
        ):
            name = "-" if mask is None else f"0x{mask:04X}"
            print(f"{name:<7} {count.triangles:10d} {len(count.stages):7d}  {bits(mask)}")
        return 0
    from mhfu import stage as mhfu_stage

    stage = StageFile.read(game, args.stage).stage
    table = mhfu_stage.StageOverlay.read(game, args.stage).surface_table() or []
    ids = checks.surface_ids(stage)
    print(f"st{args.stage:03d}: triangles per surface id (`mhfu stage surfaces` has the table)")
    for sid in sorted({surface_id for _, surface_id in ids}):
        mask = table[sid] if sid < len(table) else None
        per = ", ".join(
            f"chunk {chunk_index} {count}"
            for (chunk_index, surface_id), count in sorted(ids.items())
            if surface_id == sid
        )
        print(f"  id {sid}  {bits(mask):<24} {per}")
    chunks = stage.collision.chunks if stage.collision else []
    mats = Counter(tri.flags.material for hits in chunks for tri in hits.tris)
    masks = Counter(
        (chunk_index, tri.flags.exclude)
        for chunk_index, hits in enumerate(chunks)
        for tri in hits.tris
    )
    print(
        "  materials:", ", ".join(f"{material}:{count}" for material, count in sorted(mats.items()))
    )
    print(
        "  query masks:",
        ", ".join(
            f"c{chunk_index} 0x{material:04X}:{count}"
            for (chunk_index, material), count in sorted(masks.items())
        ),
    )
    return 0


def budget(args: argparse.Namespace) -> int:
    from mhfu_map_edit import mesh
    from mhfu_map_edit.file import MESHES, StageFile

    stage_file = StageFile.read(_game(args), args.stage)
    for sub in [args.sub] if args.sub is not None else list(MESHES):
        rows = mesh.budget(stage_file, sub)
        if not rows:
            continue
        print(f"{stage_file.label} sub {sub}: {len(rows)} vertex groups")
        print("  group  prims  slots  pack  free vertices")
        for group, prims, slots, tris, free in rows:
            print(f"  g{group:<5d} {prims:5d} {slots:6d} {tris:5d} {free:6d}")
        print(
            f"  total  pack {sum(row[3] for row in rows)} triangles, {sum(row[4] for row in rows)} "
            "vertices"
        )
    return 0


def textures(args: argparse.Namespace) -> int:
    from mhfu_map_edit import textures
    from mhfu_map_edit.file import TEXTURES, StageFile
    from mhp_formats.tmh import Tmh

    stage_file = StageFile.read(_game(args), args.stage)
    images = Tmh.from_bytes(stage_file.entry(TEXTURES)).images
    use = textures.usage(stage_file)
    off, size = stage_file.table[TEXTURES]
    print(f"{stage_file.label} bank: {size} bytes at PAC+0x{off:X}, {len(images)} images")
    print("  slot  size      mode  colours  triangles  groups")
    for slot, img in enumerate(images):
        usage = use.get(slot, textures.Usage(0, []))
        colours = str(img.clut.entries) if img.clut else "direct"
        worn = ", ".join(f"sub{sub}.g{group}" for sub, group in usage.groups) or "-"
        print(
            f"  {slot:<5d} {img.width:3d}x{img.height:<5d} {img.mode:<5d} {colours:<8}"
            f" {usage.triangles:9d}  {worn}"
        )
    free = [slot for slot in range(len(images)) if slot not in use]
    print(f"  worn by no group: {free or 'none'}")
    if args.export:
        for path in textures.export(stage_file, args.export):
            print(f"  wrote {path}")
    return 0


def verify(args: argparse.Namespace) -> int:
    from mhfu import files
    from mhfu_map_edit import checks, textures

    game = _game(args)
    stages = args.stages or list(files.STAGES[1:])
    planes = checks.planes(game, stages)
    print(
        f"collision planes: {planes.stages} stages, {len(planes.failing)} under "
        f"{checks.PLANE_FLOOR:.0%}"
    )
    for stage_number, frac in planes.failing:
        print(f"  st{stage_number:03d} {frac:.3f}")
    texture_result = textures.verify(game, stages)
    print(
        f"textures: {texture_result.stages} banks, {texture_result.images} images, "
        f"{texture_result.exact} re-encode byte for byte,"
        f" {texture_result.pixels} pixel for pixel, {len(texture_result.failed)} fail"
    )
    for stage_number, slot, why in texture_result.failed[:10]:
        print(f"  st{stage_number:03d} slot {slot}: {why}")
    checked_count, bad = checks.inplace(game, stages)
    print(f"meshes: {checked_count} PMOs, {len(bad)} do not lay out over themselves unchanged")
    for name in bad:
        print(f"  {name}")
    return 1 if bad else 0


def read_list(args: argparse.Namespace) -> tuple[list[dict[str, Any]], Path]:
    """`--ops` (a file, or stdin for -) and the folder its assets resolve against."""
    import json
    import sys

    from mhfu_map_edit import ops as stage_ops

    if args.ops == Path("-"):
        try:
            ops = stage_ops.parse(json.loads(sys.stdin.read()))
        except json.JSONDecodeError as error:
            raise ValueError(f"stdin: {error}") from None
        return ops, args.base or Path(".")
    return stage_ops.load(args.ops), args.base or args.ops.parent


def _load(args: argparse.Namespace) -> tuple[StageFile, list[dict[str, Any]], Path]:
    from mhfu_map_edit import ops as stage_ops
    from mhfu_map_edit.file import StageFile

    stage_file = StageFile.read(_game(args), args.stage)
    ops, base = read_list(args)
    findings = stage_ops.check(ops, base_dir=base, where=stage_file.label)
    for finding in findings:
        print(finding)
    if any(finding.level == "error" for finding in findings):
        name = "stdin" if args.ops == Path("-") else args.ops
        raise ValueError(f"{name} has errors; nothing written")
    return stage_file, ops, base


def edit(args: argparse.Namespace) -> int:
    import json

    from mhfu_map_edit import collision, mesh, textures
    from mhfu_map_edit import ops as stage_ops

    stage_file, ops, base = _load(args)
    out: dict[str, bytes] = {}
    worst = 0
    for sub, stage_edit in mesh.edits(stage_file, ops, base).items():
        print("\n".join(stage_edit.log))
        runs = stage_edit.runs()
        safe = "resident-safe" if stage_edit.safe else "NOT resident-safe"
        print(
            f"{stage_file.label} sub {sub}: {sum(size for _, size in runs)} bytes in {len(runs)} "
            f"runs, {safe}"
        )
        out[f"{stage_file.label}_sub{sub}.bin"] = stage_edit.data
        worst |= not stage_edit.safe
        for finding in stage_edit.findings:
            print(finding)
    plan = None
    if any(stage_ops.touches_collision(operation) for operation in ops):
        plan = collision.plan(stage_file, ops, base)
        print("\n".join(plan.log))
        cells = sum(len(cell_refs) for cell_refs in plan.cells.values())
        print(
            f"{stage_file.label} collision: {len(plan.moved)} moved, {len(plan.added)} added,"
            f" {len(plan.deleted)} deleted, {cells} cells relinked"
        )
        for finding in plan.findings:
            print(finding)
    if any(stage_ops.touches_textures(operation) for operation in ops):
        bank = textures.build(stage_file, ops, base)
        print("\n".join(bank.log))
        out[f"{stage_file.label}_sub1.bin"] = bank.data
        for finding in bank.findings:
            print(finding)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, data in out.items():
            (args.out / name).write_bytes(data)
            print(f"wrote {args.out / name}")
        if plan is not None:
            path = args.out / f"{stage_file.label}_collision.json"
            path.write_text(json.dumps(collision.serialise(plan), indent=1))
            print(f"wrote {path}")
    return int(worst)


def push(args: argparse.Namespace) -> int:
    from mhfu import addresses
    from mhfu.memory import Live
    from mhfu_map_edit import live
    from mhfu_map_edit.file import StageFile

    if args.restore or args.undo:
        stage_file = StageFile.read(_game(args), args.stage)
        if args.dry:
            return 0
        with live.connect(args.port) as client:
            mem = Live(client)
            if args.undo:
                print(f"undo: {live.undo(mem, args.undo)} writes put back")
            else:
                live.restore(mem, stage_file)
        return 0
    if args.ops is None:
        raise ValueError("give --ops, or --restore or --undo")
    stage_file, ops, base = _load(args)
    halves = {half: getattr(args, half) for half in ("mesh", "collision", "textures")}
    if not any(halves.values()):
        halves = dict.fromkeys(halves, True)
    scratch = args.scratch or addresses.STAGE_SCRATCH
    size = args.scratch_size or addresses.STAGE_SCRATCH.count or 0
    prepared = live.prepare(stage_file, ops, base, scratch=scratch, scratch_size=size, **halves)
    for line in [*prepared.log, *map(str, prepared.findings), *live.describe(prepared)]:
        print(line)
    catch = live.default_catch(prepared, print) if args.catch is None else args.catch
    if args.dry:
        return 0
    with live.connect(args.port) as client:
        undo = live.undo_path(stage_file.number)
        live.run(
            client, Live(client), prepared, catch_for=catch, hold_for=args.hold, undo_file=undo
        )
    return 0
