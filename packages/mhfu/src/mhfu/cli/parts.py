# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu hitzones`, `mhfu hitboxes`: where a big monster is hit and where it hits, from its
overlay and game_task.ovl. `mhfu inject`: hand a finished file to the framework's live
injection."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from .. import files, hitbox, hitzone, inject
from ..memory import Image, Space

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("hitzones", help="a big monster's hit volumes and hitzone grids")
    parser.add_argument("species", type=int, nargs="?", help="species id (default: a summary)")
    parser.add_argument("--verify", action="store_true", help="check the shape on every overlay")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=hitzones)

    parser = sub.add_parser("hitboxes", help="a big monster's attack records and attack volumes")
    parser.add_argument("species", type=int, nargs="?", help="overlay species (default: a summary)")
    parser.add_argument("--verify", action="store_true", help="check the tables on every overlay")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=hitboxes)

    parser = sub.add_parser(
        "inject", help="place a finished file for the framework's live injection"
    )
    parser.add_argument("file_id", type=int, help="extracted file id it replaces")
    parser.add_argument("pac", type=Path, help="the finished file")
    parser.add_argument("--relocate", action="store_true", help="it is larger than the original")
    parser.add_argument("--dir", type=Path, help="inject directory (default: the memory stick's)")
    parser.add_argument("--orig", type=Path, help="the pristine file (default: from the game)")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=place)


def _roundtrip(volume: hitzone.HitVolume) -> bool:
    """Every byte of the record is a known field: rewriting them all rebuilds it."""
    copy = hitzone.HitVolume(Image(bytes(hitzone.STRIDE), 0), 0)
    for name in ("bone", "shape", "row", "part", "flags", "radius", "offset", "far"):
        setattr(copy, name, getattr(volume, name))
    return copy.raw == volume.raw


def hitzones(args: argparse.Namespace) -> int:
    game = files.Extracted.find(args.data)
    if args.verify:
        return _verify_hitzones(game)
    if args.species is None:
        task = game.overlay(files.GAME_TASK)
        print("em   hurtbox sets  own set          recs  grids")
        for species in files.EM_SPECIES:
            ovl = game.species_overlay(species)
            own = hitzone.own_set(Space([task, ovl]), ovl, species)
            hzs = hitzone.species_hitzones(task, species)
            where = f"0x{own.address:08X}  {len(own.volumes):4d}" if own else "-" + " " * 15
            hurt = sum(volume_set.kind == hitzone.HURTBOX for volume_set in hitzone.find_sets(ovl))
            print(f"em{species:<3d} {hurt:4d}  {where}  {len(hzs.states) if hzs else 0}")
        return 0
    species = (
        args.species if args.species in files.EM_SPECIES else hitzone.owner(game, args.species)
    )
    ovl = game.species_overlay(species)
    mem = hitzone.space(game, species)
    owners = hitzone.species_sets(mem, ovl)
    own = hitzone.own_set(mem, ovl, args.species)
    print(f"species {args.species} in {ovl.name}; walks {f'0x{own.address:08X}' if own else '-'}")
    for volume_set in hitzone.find_sets(ovl):
        if volume_set.kind == hitzone.UNKNOWN:
            continue
        caps = sum(volume.capsule for volume in volume_set.volumes)
        who = f"  <- species {owners[volume_set.address]}" if volume_set.address in owners else ""
        print(
            f"  0x{volume_set.address:08X}  {volume_set.kind:<8} {len(volume_set.volumes):3d} recs "
            f"({caps} capsule)"
            f"  bones {len(volume_set.bones):2d}  parts {volume_set.parts}  rows "
            f"{volume_set.rows}{who}"
        )
    hzs = hitzone.species_hitzones(mem, args.species)
    if not hzs:
        print("no hitzone grids")
        return 0
    print(f"\n{len(hzs.states)} grid(s) at 0x{hzs.states_va:08X}")
    print("  row  " + " ".join(f"{column:>7}" for column in hitzone.COLUMNS))
    for state_index, grid in enumerate(hzs.states):
        print(f"  -- state {state_index}  (0x{grid.base:08X})")
        for row_index, values in enumerate(grid.rows):
            print(f"  {row_index:3d}  " + " ".join(f"{value:7d}" for value in values))
    return 0


def _verify_hitzones(game: files.Extracted) -> int:
    bad = 0
    task = game.overlay(files.GAME_TASK)
    for species in files.EM_SPECIES:
        ovl = game.species_overlay(species)
        sets = hitzone.find_sets(ovl)
        hurt = [volume_set for volume_set in sets if volume_set.kind == hitzone.HURTBOX]
        shape = all(
            volume.row <= hitzone.MAX_ROW and volume.part & hitzone.PART_MASK == volume.part
            for volume_set in hurt
            for volume in volume_set.volumes
        )
        rebuilt = all(_roundtrip(volume) for volume_set in sets for volume in volume_set.volumes)
        own = hitzone.own_set(Space([task, ovl]), ovl, species)
        ok = bool(hurt) and shape and rebuilt and own is not None
        bad += not ok
        found = own is not None and own.address in {volume_set.address for volume_set in sets}
        print(
            f"  em{species:<3d} {len(hurt)} hurtbox set(s)  own "
            f"{f'0x{own.address:08X} {len(own.volumes):3d} recs' if own else 'NONE'}"
            f"{'' if found else ' (not found by shape)'}  {'ok' if ok else 'FAILED'}"
        )
    grids = hitzone.all_hitzones(task)
    blocks = [grid for grid_set in grids.values() for grid in grid_set.states]
    pads = all(not any(grid.pad) for grid in blocks)
    bad += not pads
    print(f"  {len(grids)} species, {len(blocks)} grids, pads {'zero' if pads else 'NOT ZERO'}")
    print("all checks passed" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


def hitboxes(args: argparse.Namespace) -> int:
    game = files.Extracted.find(args.data)
    if args.verify:
        return _verify_hitboxes(game)
    if args.species is None:
        print("em   tables  attacks  sets  volumes")
        for species in files.EM_SPECIES:
            tables = hitbox.tables(game.species_overlay(species))
            sets = [volume for table in tables for volume in table.volumes]
            print(
                f"em{species:<3d} {len(tables):5d}  "
                f"{sum(len(table.attacks) for table in tables):7d}  {len(sets):4d}"
                f"  {sum(len(volume_set.volumes) for volume_set in sets):7d}"
            )
        return 0
    ovl = game.species_overlay(args.species)
    tables = hitbox.tables(ovl)
    if not tables:
        print(f"{ovl.name}: no attack table, the overlay never calls the setter")
        return 0
    primary = hitbox.primary_table(tables)
    for table in tables:
        volume_table = f"0x{table.volume_table:08X}" if table.volume_table else "-"
        print(
            f"handle 0x{table.handle:08X}  records 0x{table.records:08X} x{len(table.attacks)}"
            f"  volumes {volume_table} "
            f"x{len(table.volumes)}{'  (primary)' if table is primary else ''}"
        )
        for atk in table.attacks:
            if not any(atk.raw):
                continue
            volume_set = table.volume_for(atk.index)
            shapes = (
                ", ".join(
                    f"bone{x.bone}{'/cap' if x.capsule else ''} r={x.radius:g}"
                    for x in volume_set.volumes
                )
                if volume_set
                else "(no set)"
            )
            print(
                f"  [{atk.index:3d}] power={atk.power:3d} vol={atk.volume_set:2d}"
                f" elem=0x{atk.element:02X} kind={atk.kind} ang={atk.angle:3d}"
                f" tag=0x{atk.tag:02X}  -> {shapes}"
            )
    return 0


def _verify_hitboxes(game: files.Extracted) -> int:
    bad = 0
    for species in files.EM_SPECIES:
        ovl = game.species_overlay(species)
        calls = hitbox.setter_calls(ovl)
        tables = hitbox.tables(ovl)
        sets = [volume for table in tables for volume in table.volumes]
        rebuilt = all(_roundtrip(x) for volume_set in sets for x in volume_set.volumes)
        ok = rebuilt and (not calls or (bool(tables) and all(table.volumes for table in tables)))
        bad += not ok
        state = "ok" if ok else "FAILED"
        if not calls:
            state = "no setter call"
        print(
            f"  em{species:<3d} {len(tables)} table(s) "
            f"{sum(len(table.attacks) for table in tables):4d} attacks"
            f" {len(sets):3d} sets  {state}"
        )
    print("all checks passed" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


def place(args: argparse.Namespace) -> int:
    data = args.pac.read_bytes()
    if args.orig:
        orig = args.orig.read_bytes()
    else:
        orig = files.Extracted.find(args.data).read(args.file_id)
    if not args.relocate and len(data) > len(orig):
        raise ValueError(
            f"{args.pac} is larger than file {args.file_id} ({len(data)} > {len(orig)} bytes):"
            " use --relocate"
        )
    write = inject.write_relocate_bytes if args.relocate else inject.write_inject_bytes
    path = write(data, args.file_id, args.dir, orig=orig)
    print(f"{path}  (+ {inject.inject_filename(args.file_id)}{inject.ORIG})")
    return 0
