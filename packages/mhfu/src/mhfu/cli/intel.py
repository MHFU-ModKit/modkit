# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu effects`, `attacks`, `abi`, `census` and `intel`: what a big-monster overlay does, read
from its code, and how the engine enters it."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from .. import hitbox
from ..em import abi, attacks, census, effects, intel
from ..files import EM_SPECIES, Extracted
from ..mips import Code
from ..overlay import Overlay

if TYPE_CHECKING:
    from . import Subparsers


def species(text: str) -> int:
    """`75`, `em75` or `em75.ovl`."""
    try:
        species_id = int(text.removesuffix(".ovl").removeprefix("em"))
    except ValueError:
        species_id = -1
    if species_id not in EM_SPECIES:
        raise argparse.ArgumentTypeError(f"{text}: not one of the em overlays {EM_SPECIES}")
    return species_id


def register(sub: Subparsers) -> None:
    data = argparse.ArgumentParser(add_help=False)
    data.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    many = argparse.ArgumentParser(add_help=False, parents=[data])
    many.add_argument("species", nargs="*", type=species, help="em overlays (default: all)")

    parser = sub.add_parser(
        "effects", parents=[many], help="effect ids, bones and frames per handler"
    )
    parser.add_argument("--census", action="store_true", help="which species use which effect id")
    parser.set_defaults(run=run_effects)

    parser = sub.add_parser("attacks", parents=[many], help="the attack ids each handler spawns")
    parser.add_argument("--census", action="store_true", help="one line per species: spawner, fit")
    parser.set_defaults(run=run_attacks)

    parser = sub.add_parser("abi", help="the engine-to-overlay interface: entity vtables")
    cmds = parser.add_subparsers(dest="abi", required=True, metavar="WHAT")
    command_parser = cmds.add_parser("inventory", parents=[data], help="every MWo3 overlay")
    command_parser.add_argument("--em", action="store_true", help="only the em overlays")
    cmds.add_parser("vtables", parents=[data], help="the entity vtable of each species")
    cmds.add_parser("interface", parents=[data], help="slots every species overrides, or some")
    cmds.add_parser("factory", parents=[data], help="emId -> species overlay")
    command_parser = cmds.add_parser(
        "classes", parents=[data], help="vtables an overlay installs itself"
    )
    command_parser.add_argument("species", type=species)
    command_parser = cmds.add_parser(
        "callers", parents=[data], help="game_task's calls through a slot"
    )
    command_parser.add_argument("slot", type=int)
    command_parser.add_argument("--limit", type=int, default=3, help="sites shown in context")
    parser.set_defaults(run=run_abi)

    parser = sub.add_parser("census", help="measured dwell per behaviour pair, from framework.log")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument(
        "--since", type=int, default=0, help="byte offset: the log spans many boots"
    )
    parser.add_argument("--min-samples", type=int, default=5)
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--state", action="append", default=[], help="also show MAIN,SUB")
    parser.set_defaults(run=run_census)

    parser = sub.add_parser(
        "intel", parents=[many], help="one JSON per species: the join of it all"
    )
    parser.add_argument("--all", action="store_true", help="every em overlay (also the default)")
    parser.add_argument("--out", type=Path, default=Path("species"), help="default: ./species")
    parser.add_argument("--stdout", action="store_true", help="print the JSON instead")
    parser.add_argument("--log", type=Path, help="framework.log to attach a census from")
    parser.add_argument("--since", type=int, default=0, help="byte offset into the log")
    parser.add_argument(
        "--census-species",
        type=species,
        help="the species the log watched; needed with more than one overlay",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="no per-species summary")
    parser.set_defaults(run=run_intel)


def _overlays(args: argparse.Namespace) -> list[tuple[int, Overlay, Code]]:
    game = Extracted.find(args.data)
    out = []
    for species_id in args.species or EM_SPECIES:
        ovl = game.species_overlay(species_id)
        out.append((species_id, ovl, Code(ovl, ovl.text)))
    return out


def _arg(value: int | None) -> str:
    return "?" if value is None else str(value)


def run_effects(args: argparse.Namespace) -> int:
    overlays = _overlays(args)
    found = {species_id: effects.spawns(code) for species_id, _, code in overlays}
    if args.census:
        print("per species")
        for species_id, sites in found.items():
            ids = sorted({x.id for x in sites if x.id is not None})
            print(f"em{species_id:02d} {len(ids):3d} id(s): " + " ".join(map(str, ids)))
        print("\nper effect id (shared ids are the portable vocabulary)")
        for eid, users in effects.census(found).items():
            use = " ".join(
                f"em{species_id:02d}:{count}" for species_id, count in sorted(users.items())
            )
            print(f"{eid:4d} {len(users):2d} species  {use}")
        return 0
    for species_id, _, code in overlays:
        sites = found[species_id]
        named = [x for x in sites if x.id is not None]
        wrappers = ", ".join(f"0x{wrapper:08X}" for wrapper in effects.wrappers(code)) or "none"
        print(
            f"em{species_id:02d}  {len(sites)} spawn site(s), {len(named)} with a literal id, "
            f"{len(sites) - len(named)} computed; wrappers {wrappers}"
        )
        by_fn: dict[int, list[effects.Spawn]] = defaultdict(list)
        for x in named:
            by_fn[x.function].append(x)
        for handler, rows in sorted(by_fn.items()):
            seen = sorted({(row.id, _arg(row.bone), _arg(row.frame)) for row in rows})
            recipes = " ".join(
                f"{effect_id}@b{bone}" + ("" if frame == "?" else f"@f{frame}")
                for effect_id, bone, frame in seen
            )
            print(f"  fn 0x{handler:08X} {len(rows):3d}  {recipes}")
        print()
    return 0


def run_attacks(args: argparse.Namespace) -> int:
    for species_id, ovl, code in _overlays(args):
        table = hitbox.primary_table(hitbox.tables(ovl))
        spawner_info = attacks.spawner(code)
        records = "-" if table is None else str(len(table.attacks))
        if args.census:
            ids = [] if spawner_info is None else spawner_info.ids
            print(
                f"em{species_id:02d} "
                f"{'-' if spawner_info is None else f'0x{spawner_info.function:08X}':10s} "
                f"{0 if spawner_info is None else len(spawner_info.sites):3d} site(s) "
                f"{0 if spawner_info is None else spawner_info.literal:3d} literal  "
                f"ids {ids[0] if ids else '-'}..{ids[-1] if ids else '-'}  "
                f"records {records:>3s}  {attacks.fit(spawner_info, table)}"
            )
            continue
        if spawner_info is None:
            print(f"em{species_id:02d}  no attack spawner\n")
            continue
        print(
            f"em{species_id:02d}  spawner 0x{spawner_info.function:08X}: {len(spawner_info.sites)} "
            f"site(s), {spawner_info.literal} "
            f"literal; table {records} records -> {attacks.fit(spawner_info, table)}"
        )
        for x in attacks.extras(code, spawner_info):
            print(f"  extra 0x{x.function:08X}: {len(x.sites)} site(s), ids {x.ids or '-'}")
        for handler, ids in attacks.by_handler(code).items():
            print(
                f"  fn 0x{handler:08X}  "
                + "; ".join(_attack(table, attack_id) for attack_id in ids)
            )
        print()
    return 0


def _attack(table: hitbox.AttackTable | None, attack_id: int) -> str:
    if table is None or attack_id >= len(table.attacks):
        return f"id {attack_id}"
    rec, vol = table.attacks[attack_id], table.volume_for(attack_id)
    spheres = (
        ""
        if vol is None
        else ": "
        + ", ".join(f"b{volume.bone} r{volume.radius:g}" for volume in vol.volumes[:4])
        + (", ..." if len(vol.volumes) > 4 else "")
    )
    return f"id {attack_id} (power {rec.power}, set {rec.volume_set}{spheres})"


def run_abi(args: argparse.Namespace) -> int:
    game = Extracted.find(args.data)
    if args.abi == "inventory":
        return _inventory(game, args.em)
    engine = abi.Engine.load(game)
    if args.abi == "vtables":
        print(f"{'vtable':>10s} {'species':>7s} {'ptrs':>4s} {'score':>6s} {'2nd':>6s}   overrides")
        for species_id, owner in engine.owners.items():
            over = [
                slot for slot, pointer in enumerate(owner.vtable.slots) if engine.in_em(pointer)
            ]
            print(
                f"0x{owner.vtable.address:08X} {f'em{species_id:02d}':>7s} {owner.pointers:4d} "
                f"{owner.score:6.0%} "
                f"{owner.second:6.0%}   {','.join(map(str, over))}"
            )
    elif args.abi == "interface":
        slots = engine.interface()
        for kind in ("mandatory", "optional"):
            rows = [x for x in slots if x.kind == kind]
            print(f"{kind}: {len(rows)} slot(s)")
            for x in rows:
                base = ", ".join(f"0x{slot_address:08X}" for slot_address in x.inherited) or "-"
                who = ",".join(f"em{species_id:02d}" for species_id in x.overrides)
                tail = f"em75 0x{x.impl[75]:08X}" if kind == "mandatory" else f"{base}  {who}"
                print(
                    f"  {x.index:3d} vt+0x{abi.offset(x.index):03X} "
                    f"{len(x.overrides):2d}/{len(x.impl)}  {tail}"
                )
        print(f"base: {sum(x.kind == 'base' for x in slots)} slot(s) no species overrides")
    elif args.abi == "factory":
        ids_by_species: dict[int, list[int]] = defaultdict(list)
        for em_id, species_id in engine.factory().items():
            ids_by_species[species_id].append(em_id)
        print(
            f"{sum(map(len, ids_by_species.values()))} emIds route to {len(ids_by_species)} "
            "species overlays"
        )
        for species_id, ids in sorted(ids_by_species.items()):
            print(
                f"  em{species_id:02d} <- emId "
                + ", ".join(f"0x{factory_id:02X}" for factory_id in ids)
            )
    elif args.abi == "classes":
        found = engine.classes(args.species)
        print(f"em{args.species:02d} installs {len(found)} vtable(s)")
        for address, sites in found.items():
            vtable = engine.vtable(address)
            own = sum(engine.in_em(pointer) for pointer in vtable.slots)
            print(
                f"  0x{address:08X} {len(vtable.slots):3d} slot(s) {own:3d} in the overlay  "
                + ", ".join(f"0x{x:08X}" for x in sites[:3])
            )
    else:
        sites = engine.dispatches(args.slot)
        print(f"slot {args.slot} (vt+0x{abi.offset(args.slot):02X}): {len(sites)} call(s)")
        code = engine.task_code
        for site in sites[: args.limit]:
            print(f"  fn 0x{code.function(site).start:08X}")
            for ins in code.span(range(site - 12, site + 8)):
                print(f"    0x{ins.vram:08X}  {ins.disassemble()}")
    return 0


def _inventory(game: Extracted, em_only: bool) -> int:
    print(
        f"{'file':16s} {'id':>4s} {'load':>10s} {'text':>8s} {'data':>7s} {'bss':>7s} "
        f"{'ctors':>5s}  name"
    )
    for path in sorted((game.root / "data_files").glob("file_*.bin")):
        with path.open("rb") as handle:
            head = handle.read(0x40)
        if not Overlay.sniff(head):
            continue
        ovl = Overlay(head, path.name)
        if em_only and ovl.species is None:
            continue
        print(
            f"{path.name:16s} {ovl.id:4d} 0x{ovl.load:08X} {len(ovl.text):8d} "
            f"{len(ovl.initialised):7d} {len(ovl.bss):7d} {len(ovl.ctors) // 4:5d}  {ovl.name}"
        )
    return 0


def run_census(args: argparse.Namespace) -> int:
    census_data, why = census.load(args.log, args.since)
    if census_data is None:
        raise FileNotFoundError(why)
    print(
        f"{'pair':8s} {'dwell':>6s} {'n':>4s} {'move':>6s}  verdict  "
        "(2 Hz ticks: dwell in ticks, move per tick x2 = units per second)"
    )
    rows = sorted(
        (
            (sum(dwells) / len(dwells), dwell_pair)
            for dwell_pair, dwells in census_data.dwell.items()
            if len(dwells) >= args.min_samples
        ),
        reverse=True,
    )
    for _, pair in rows[: args.top]:
        print(_census_row(census_data, pair))
    for spec in args.state:
        main, sub = (int(x) for x in spec.split(","))
        print(_census_row(census_data, (main, sub)))
    return 0


def _census_row(census_data: census.Census, pair: census.Pair) -> str:
    measure = census.measured(census_data, pair)
    move = "?" if measure["move_per_tick"] is None else f"{measure['move_per_tick']:.0f}"
    dwell = f"{measure['dwell_ticks']:.1f}" if measure["entered"] else "-"
    return (
        f"{str(pair):8s} {dwell:>6s} {measure['entered']:4d} {move:>6s}  "
        f"{census.verdict(census_data, pair)}  a1 {measure['a1']}"
    )


def run_intel(args: argparse.Namespace) -> int:
    todo = list(EM_SPECIES) if args.all or not args.species else args.species
    measured, reason = None, "no census log given (--log)"
    if args.log is not None:
        census_data, reason = census.load(args.log, args.since)
        measured = (
            None if census_data is None else intel.Measured(census_data, args.log, args.since)
        )
    target = args.census_species
    if measured is not None and target is None:
        if len(todo) == 1:
            target = todo[0]
        else:
            reason = (
                f"a census was found in {args.log} but not attached: --census-species was not given"
            )
            measured = None
            print(f"mhfu intel: {reason}", file=sys.stderr)
    game = intel.Game(Extracted.find(args.data))
    mine = [measured if species_id == target else None for species_id in todo]
    why = [
        f"the census in {args.log} was taken from species {target}, not {species_id}"
        if measured is not None and measure is None
        else reason
        for species_id, measure in zip(todo, mine, strict=True)
    ]
    _ = game.bias  # read once, before each worker gets a copy of the game
    if len(todo) == 1:
        docs = [intel.build(game, todo[0], mine[0], why[0])]
    else:
        with ProcessPoolExecutor(min(len(todo), os.cpu_count() or 1)) as pool:
            docs = list(pool.map(intel.build, [game] * len(todo), todo, mine, why))
    for species_id, doc in zip(todo, docs, strict=True):
        text = json.dumps(doc, indent=1)
        if args.stdout:
            print(text)
            continue
        args.out.mkdir(parents=True, exist_ok=True)
        dest = args.out / f"em{species_id:02d}.json"
        dest.write_text(text + "\n", encoding="utf-8")
        if not args.quiet:
            print(intel.summarise(doc))
            print(f"  -> {dest} ({len(text) / 1024:.1f} KB)")
    return 0
