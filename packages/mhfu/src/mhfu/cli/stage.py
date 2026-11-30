# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu stage`: stage file ids, the map table, exits and surface tables offline; the gathering
spots and small-monster spawns of a running quest."""

from __future__ import annotations

import argparse
import math
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from ppsspp_debug import Client

from .. import addresses, files
from .. import stage as mhfu_stage
from ..memory import Live, Memory
from ..structs import Entity

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]

TURN = 0x10000


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "stage", help="stages: file ids, maps, exits, surfaces; live spots, spawns"
    )
    cmds = parser.add_subparsers(dest="stage_command", required=True, metavar="COMMAND")

    def offline(name: str, help: str) -> argparse.ArgumentParser:
        command_parser = cmds.add_parser(name, help=help)
        command_parser.add_argument(
            "--data", type=Path, help="extracted game (default: $MHFU_DATA)"
        )
        return command_parser

    offline("ids", help="every stage's overlay and PAC file ids").set_defaults(run=ids)
    offline("maps", help="the map table: the stages of each map").set_defaults(run=maps)
    command_parser = offline("exits", help="area transitions: where each exit leads and lands")
    command_parser.add_argument("stage", type=int, nargs="?")
    command_parser.add_argument(
        "--check", action="store_true", help="flag exits that lead nowhere sensible"
    )
    command_parser.set_defaults(run=exits)
    command_parser = offline(
        "surfaces", help="a stage overlay's surface table, or a census of all of them"
    )
    command_parser.add_argument("stage", type=int, nargs="?")
    command_parser.set_defaults(run=surfaces)

    for name, handler, help in (
        ("spots", spots, "live: resident files and the gathering-spot table"),
        ("spawns", spawns, "live: the small-monster spawn table"),
    ):
        command_parser = cmds.add_parser(name, help=help)
        command_parser.add_argument(
            "--port", type=int, help="debugger port (default: PPSSPP's own)"
        )
        command_parser.add_argument("--data", type=Path, help="extracted game, to name the areas")
        command_parser.set_defaults(run=handler)


def ids(args: argparse.Namespace) -> int:
    game = files.Extracted.find(args.data)
    rows = defaultdict(list)
    for row, stages in enumerate(mhfu_stage.read_map_table(game)):
        for stage in stages:
            rows[stage].append(row)
    print("stage     overlay      name           pac         map rows")
    for stage in files.STAGES:
        name = game.overlay(files.stage_overlay(stage)).name
        pac = f"file_{files.stage_pac(stage):05d}" if stage else "-"
        where = " ".join(map(str, rows[stage])) or "-"
        print(
            f"st{stage:03d}     file_{files.stage_overlay(stage):05d}  {name:<14} {pac:<11} {where}"
        )
    for variant in files.STAGE_VARIANTS:
        pac = f"file_{files.stage_variant_pac(variant):05d}"
        print(
            f"{mhfu_stage.variant_name(variant)}  -            -"
            f"              {pac:<11} (lobby variant)"
        )
    print(f"\n{len(files.STAGES)} overlays, {len(files.STAGE_PACS)} PACs")
    return 0


def maps(args: argparse.Namespace) -> int:
    for row, stages in enumerate(mhfu_stage.read_map_table(files.Extracted.find(args.data))):
        if stages:
            areas = " ".join(f"st{stage:03d}" for stage in stages)
            print(f"row {row:2d} n={len(stages):<2d} entry=st{stages[0]:03d}  areas: {areas}")
    return 0


def exits(args: argparse.Namespace) -> int:
    game = files.Extracted.find(args.data)
    table = mhfu_stage.read_map_table(game)
    links = {stage: mhfu_stage.StageOverlay.read(game, stage).exits() for stage in files.STAGES}
    edges = {
        (stage, stage_exit.target)
        for stage, stage_exits in links.items()
        for stage_exit in stage_exits
    }
    shown = [args.stage] if args.stage is not None else list(files.STAGES)
    flagged = 0
    for stage in shown:
        if not links.get(stage):
            continue
        print(f"st{stage:03d}  stage{stage:03d}.ovl")
        for stage_exit in links[stage]:
            fault = mhfu_stage.exit_fault(stage, stage_exit.target, table) if args.check else ""
            note = f"   !! {fault}" if fault else ""
            flagged += bool(note)
            trigger_x, trigger_y, trigger_z = stage_exit.trigger
            dest_x, dest_y, dest_z = stage_exit.dest
            print(
                f"   -> st{stage_exit.target:03d}{'*' if stage_exit.flag else ' '}  trigger "
                f"({trigger_x:7.0f} {trigger_y:6.0f}"
                f" {trigger_z:7.0f}) r={stage_exit.radius:.0f} h={stage_exit.height:.0f}   land "
                f"({dest_x:7.0f} {dest_y:6.0f}"
                f" {dest_z:7.0f}) facing {stage_exit.yaw * 360 / TURN:.0f} deg{note}"
            )
    mine = sorted(stage_exit for stage_exit in edges if stage_exit[0] in shown)
    one_way = [stage_exit for stage_exit in mine if (stage_exit[1], stage_exit[0]) not in edges]
    if args.stage is None:
        print(
            f"\n{sum(len(links[stage]) for stage in shown)} exits over "
            f"{len({source for source, _ in mine})} stages"
        )
    print(
        "one-way (no exit back):",
        ", ".join(f"st{source:03d}->st{target:03d}" for source, target in one_way) or "-",
    )
    if args.check:
        print(f"flagged: {flagged}")
    return 0


def surfaces(args: argparse.Namespace) -> int:
    game = files.Extracted.find(args.data)
    if args.stage is not None:
        overlay = mhfu_stage.StageOverlay.read(game, args.stage)
        if not overlay.params:
            print(f"st{args.stage:03d}  {overlay.name} has no parameter object")
            return 1
        table = overlay.surface_table() or []
        print(
            f"st{args.stage:03d}  {overlay.name} parameter object 0x{overlay.params.base:08X},"
            f" surface table 0x{overlay.params.surfaces:08X}"
        )
        for sid, mask in enumerate(table):
            print(f"  id {sid}  mask 0x{mask:04X}")
        return 0
    census: dict[int, set[int]] = defaultdict(set)
    for stage in files.STAGES:
        for mask in mhfu_stage.StageOverlay.read(game, stage).surface_table() or []:
            census[mask].add(stage)
    print("mask    stages")
    for mask in sorted(census):
        print(f"0x{mask:04X} {len(census[mask]):7d}")
    return 0


# --- live ---


def _connect(args: argparse.Namespace) -> Client:
    return Client.connect(port=args.port)


def _row_areas(args: argparse.Namespace, row: int) -> tuple[int, ...]:
    """The areas spot groups name: the map row without its base camp."""
    try:
        game = files.Extracted.find(args.data)
    except FileNotFoundError:
        return ()
    table = mhfu_stage.read_map_table(game)
    return table[row][1:] if 0 <= row < len(table) else ()


def _where(mem: Memory) -> tuple[int, int, tuple[float, float, float]]:
    """The stage, the map row and the hunter's position, printed."""
    mgr = mhfu_stage.map_manager(mem)
    stage, row = mgr.stage, mgr.row
    pos = Entity(mem, addresses.PLAYER_ENTITY).position
    x, y, z = pos
    print(f"stage st{stage:03d} (row {row}), hunter ({x:.0f}, {y:.0f}, {z:.0f})")
    return stage, row, pos


def spots(args: argparse.Namespace) -> int:
    with _connect(args) as client:
        mem = Live(client)
        stage, row, (hunter_x, _, hunter_z) = _where(mem)
        resident = mhfu_stage.resident_files(mem)
        listing = ", ".join(
            f"{file_id}@{entry.data:08X}" for file_id, entry in sorted(resident.items())
        )
        print(f"\nresident files ({len(resident)}): {listing}")
        pac = resident.get(files.stage_pac(stage)) if stage in files.STAGES[1:] else None
        print(f"  this stage's PAC is {f'at 0x{pac.data:08X}' if pac else 'NOT resident'}")
        here = mem.u32(addresses.GATHER_SPOT_CURRENT)
        table = mhfu_stage.find_spots(mhfu_stage.snapshot(mem))
    if not table:
        print("\nno gathering-spot table found")
        return 1
    areas = _row_areas(args, row)
    print(f"\ngathering spots: {len(table)} slots at 0x{table[0].base:08X}, 4 per area")
    print(f"  addr       id  area   tool uses     {'x':>9} {'y':>8} {'z':>9}  radius")
    for spot in table:
        group = spot.id // 4
        area = f"st{areas[group]:03d}" if group < len(areas) else f"grp {group}"
        if spot.kind == "unused":
            print(f"  {spot.base:08X} {spot.id:3d}  {area:<6} (unused slot)")
            continue
        x, y, z = spot.position
        distance = math.hypot(x - hunter_x, z - hunter_z)
        mark = "   <- the hunter is here" if spot.base == here else ""
        print(
            f"  {spot.base:08X} {spot.id:3d}  {area:<6} {spot.tool:4d} "
            f"{spot.uses:2d}/{spot.second_uses:<2d}  "
            f"{x:9.0f} {y:8.0f} {z:9.0f}  {spot.radius:6.0f}  d={distance:.0f}{mark}"
        )
    return 0


def spawns(args: argparse.Namespace) -> int:
    species = {
        int(variant): variant.name.removesuffix("_VTABLE").lower()
        for variant in addresses.table().addresses.values()
        if variant.type == "vtable"
    }
    with _connect(args) as client:
        mem = Live(client)
        _where(mem)
        registry = mhfu_stage.Registry(mem).slots
        found = mhfu_stage.find_spawns(mhfu_stage.snapshot(mem))
        if not found:
            print("no spawn table found")
            return 1
        print(f"small-monster spawns: {len(found)} records from 0x{found[0].base:08X}")
        print(f"  idx  addr      seed      {'x':>9} {'y':>8} {'z':>9}    hp  ent  live entity")
        for spot in found:
            if not spot.here:
                continue
            live = ""
            slot = spot.entity + 1
            if spot.entity != mhfu_stage.NO_ENTITY and slot < len(registry) and registry[slot]:
                entity = Entity(mem, registry[slot])
                kind = species.get(entity.vtable, f"vtable {entity.vtable:08X}")
                entity_x, entity_y, entity_z = entity.position
                live = (
                    f"{kind:<10} {entity.base:08X} ({entity_x:.0f} {entity_y:.0f} "
                    f"{entity_z:.0f}) hp={entity.health}"
                )
            x, y, z = spot.position
            health = "-" if spot.health == mhfu_stage.NO_HP else spot.health
            ent = "-" if spot.entity == mhfu_stage.NO_ENTITY else spot.entity
            print(
                f"  {spot.index:3d} {spot.base:08X}  {spot.seed:08X}  {x:9.0f} {y:8.0f} {z:9.0f}"
                f"  {health:>4}  {ent:>3}  {live}"
            )
    away = sum(1 for spot in found if not spot.here)
    print(f"\n{away} records belong to other areas")
    return 0
