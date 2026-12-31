# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Shell commands on hit volumes: where a monster can be hit (`hitzone`), where it hits
(`hitbox`). Both read and write the live game.

Hurtboxes and hitzone grids are found from the monster's live species row. Attack tables are
found in its extracted overlay (--data or MHFU_DATA), which the game maps at the address the
file names, so they are read and written live at the file's addresses; a live overlay that
differs there, as a port's written tables do, is refused.
"""

from __future__ import annotations

import argparse
import functools
from typing import TYPE_CHECKING

from mhfu import addresses, files, hitbox, hitzone, species
from mhfu.em import attacks
from mhfu.files import Extracted
from mhfu.hitbox import Attack, AttackTable
from mhfu.hitzone import COLUMNS, GRID_COLS, GRID_ROWS, HitVolume, HitzoneGrid, Hitzones, VolumeSet
from mhfu.memory import Image, Memory
from mhfu.species import HitBlock
from mhfu.views import Value

from mhfu_live.shell_base import CommandError, Monster, integer, table, vec

if TYPE_CHECKING:
    from mhfu_live.shell import Shell

__all__ = ["register"]

SHAPES = {hitzone.SPHERE: "sphere", hitzone.CAPSULE: "capsule"}
ATTACK_FIELDS = sorted(
    name for name, field in vars(Attack).items() if isinstance(field, Value) and name != "lead"
)
"""The fields `hitbox set` writes; LEAD ends a table, so it is left out."""


def snapshot(mem: Memory, address: int, size: int) -> Image:
    """`size` bytes from `address` in one read, up to the end of its RAM partition."""
    end = addresses.USER_RAM_END if address < addresses.USER_RAM_END else addresses.RAM.stop
    return Image(mem.read(address, max(0, min(size, end - address))), address)


def _set(mem: Memory, address: int, what: str) -> VolumeSet:
    if address not in addresses.RAM:
        raise CommandError(f"{what} is 0x{address:08X}, not a pointer")
    found = hitzone.walk_set(snapshot(mem, address, hitzone.MAX_WALK * hitzone.STRIDE), address)
    if found is None:
        raise CommandError(
            f"no volume set ends within {hitzone.MAX_WALK} records of 0x{address:08X}"
        )
    return found


def _volumes(volume_set: VolumeSet) -> str:
    rows = [
        [
            index,
            volume.bone,
            SHAPES.get(volume.shape, volume.shape),
            volume.row,
            volume.part,
            f"{volume.radius:.1f}",
            vec(volume.offset),
        ]
        + ([vec(volume.far)] if volume.capsule else [""])
        for index, volume in enumerate(volume_set.volumes)
    ]
    return table(["i", "bone", "shape", "row", "part", "radius", "offset", "far"], rows)


def _setvol(mem: Memory, volume_set: VolumeSet, volume_index: int, bone: int, radius: float) -> str:
    if not 0 <= volume_index < len(volume_set.volumes):
        raise CommandError(f"volume {volume_index} is not 0..{len(volume_set.volumes) - 1}")
    volume = HitVolume(mem, volume_set.volumes[volume_index].base)
    volume.bone, volume.radius = bone, radius
    return f"volume {volume_index} at 0x{volume.base:08X}: bone {bone}, radius {radius:g}"


def register(shell: Shell) -> None:
    parser = shell.command("hitzone show", "a monster's hurtboxes and hitzone grids", hitzone_show)
    parser.add_argument("slot", type=integer)
    parser = shell.command("hitzone setvol", "set a hurtbox's bone and radius", hitzone_setvol)
    for name in ("slot", "i", "bone"):
        parser.add_argument(name, type=integer)
    parser.add_argument("radius", type=float)
    parser = shell.command("hitzone setwk", "set one hitzone grid percentage", hitzone_setwk)
    for name in ("slot", "state", "row"):
        parser.add_argument(name, type=integer)
    parser.add_argument("column", help=f"0..9 or one of {', '.join(COLUMNS)}")
    parser.add_argument("percent", type=integer)
    parser = shell.command("hitbox show", "a monster's attack table, or one attack", hitbox_show)
    parser.add_argument("slot", type=integer)
    parser.add_argument("attack", type=integer, nargs="?")
    parser = shell.command("hitbox set", "set a field of one attack record", hitbox_set)
    parser.add_argument("slot", type=integer)
    parser.add_argument("attack", type=integer)
    parser.add_argument(
        "field", choices=ATTACK_FIELDS, metavar="field", help=", ".join(ATTACK_FIELDS)
    )
    parser.add_argument("value", type=integer)
    parser = shell.command("hitbox setvol", "set an attack volume's bone and radius", hitbox_setvol)
    for name in ("slot", "attack", "i", "bone"):
        parser.add_argument(name, type=integer)
    parser.add_argument("radius", type=float)


# --- hitzone: the hurtboxes and their grids ---


def _hurtboxes(shell: Shell, monster: Monster) -> VolumeSet:
    return _set(shell.mem, shell.game.species(monster.species).hurtbox_set, "SPECIES.HURTBOX_SET")


def _grids(shell: Shell, monster: Monster) -> Hitzones:
    found = hitzone.species_hitzones(shell.session.mem, monster.species)
    if found is None:
        raise CommandError(f"{monster.name} has no hitzone grids")
    return found


def hitzone_show(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    volume_set = _hurtboxes(shell, monster)
    out = [
        f"mon {args.slot} {monster.name}: {len(volume_set.volumes)} hurtboxes at "
        f"0x{volume_set.address:08X}",
        _volumes(volume_set),
    ]
    current = monster.hitzone_state
    for grid_index, grid in enumerate(_grids(shell, monster).states):
        mark = ", current" if grid_index == current else ""
        out.append(f"hitzone state {grid_index} at 0x{grid.base:08X}{mark}:")
        out.append(
            table(
                ["row", *COLUMNS], [[row_index, *vals] for row_index, vals in enumerate(grid.rows)]
            )
        )
    return "\n".join(out)


def hitzone_setvol(shell: Shell, args: argparse.Namespace) -> str:
    volume_set = _hurtboxes(shell, shell.monster(args.slot))
    return _setvol(shell.mem, volume_set, args.i, args.bone, args.radius)


def hitzone_setwk(shell: Shell, args: argparse.Namespace) -> str:
    states = _grids(shell, shell.monster(args.slot)).states
    col = COLUMNS.index(args.column) if args.column in COLUMNS else integer(args.column)
    if not 0 <= args.state < len(states):
        raise CommandError(f"state {args.state} is not 0..{len(states) - 1}")
    if not (0 <= args.row < GRID_ROWS and 0 <= col < GRID_COLS and 0 <= args.percent <= 0xFF):
        raise CommandError(f"row 0..{GRID_ROWS - 1}, column 0..{GRID_COLS - 1}, percent 0..255")
    grid = states[args.state]
    shell.mem.write_u8(HitzoneGrid.percent.address(grid) + args.row * GRID_COLS + col, args.percent)
    return f"state {args.state} row {args.row} {COLUMNS[col]} -> {args.percent}%"


# --- hitbox: the attack table ---


@functools.cache
def _primary(game: Extracted, number: int) -> tuple[int, AttackTable]:
    try:
        overlay_species = number if number in files.EM_SPECIES else hitzone.owner(game, number)
    except ValueError as error:
        raise CommandError(str(error)) from error
    found = hitbox.primary_table(attacks.tables(game, overlay_species))
    if found is None:
        raise CommandError(f"em{overlay_species}.ovl passes no attack table")
    return overlay_species, found


def _port_table(mem: Memory, block: HitBlock, number: int, host: AttackTable) -> AttackTable:
    """The table of `block`'s records: a numbered port's own, else what `host`'s words lead to."""
    if species.family(number) == number:  # it stands in for its host
        handle, sets = host.handle, host.volume_table
    else:
        front = block.base + addresses.HIT_BLOCK.step
        handle, sets = front + addresses.HIT_FRONT.RECORDS, front + addresses.HIT_FRONT.SET_TABLE
    records = mem.u32(handle)
    step = hitbox.RECORD
    found = [Attack(mem, records + step * index, index) for index in range(block.attacks)]
    return AttackTable(mem, handle, records, sets, found)


def _attacks(shell: Shell, monster: Monster) -> tuple[int, AttackTable]:
    game = shell.extracted()
    overlay_species, attack_table = _primary(game, species.family(monster.species))
    block = species.read_block(shell.mem, monster.species)
    if block is not None and block.attacks:
        return overlay_species, _port_table(shell.mem, block, monster.species, attack_table)
    if attack_table.volume_table is not None:  # set pointers: a relocated overlay changes every one
        size = 4 * len(attack_table.volumes)
        if shell.mem.read(attack_table.volume_table, size) != attack_table.mem.read(
            attack_table.volume_table, size
        ):
            raise CommandError(
                f"the live em{overlay_species}.ovl is not where the file maps it (relocated?)"
            )
    return overlay_species, attack_table


def _attack(shell: Shell, attack_table: AttackTable, attack_index: int) -> Attack:
    if not 0 <= attack_index < len(attack_table.attacks):
        raise CommandError(f"attack {attack_index} is not 0..{len(attack_table.attacks) - 1}")
    return Attack(shell.mem, attack_table.attacks[attack_index].base, attack_index)


def _attack_set(shell: Shell, attack_table: AttackTable, attack: Attack) -> VolumeSet:
    if attack_table.volume_table is None:
        raise CommandError("this table's volume sets were not found")
    address = shell.mem.u32(attack_table.volume_table + 4 * attack.volume_set)
    return _set(shell.mem, address, f"volume set {attack.volume_set}")


def hitbox_show(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    overlay_species, attack_table = _attacks(shell, monster)
    block = species.read_block(shell.mem, monster.species)
    source = (
        f"em{overlay_species}.ovl"
        if block is None or not block.attacks
        else f"the block of {block.port}"
    )
    if args.attack is not None:
        attack = _attack(shell, attack_table, args.attack)
        fields = ", ".join(f"{name} {getattr(attack, name)}" for name in ATTACK_FIELDS)
        volume_set = _attack_set(shell, attack_table, attack)
        return f"attack {args.attack} at 0x{attack.base:08X}: {fields}\n{_volumes(volume_set)}"
    image = snapshot(shell.mem, attack_table.records, len(attack_table.attacks) * hitbox.RECORD)
    rows = []
    for index, rec in enumerate(attack_table.attacks):
        attack_record = Attack(image, rec.base, index)
        rows.append(
            [
                index,
                attack_record.power,
                f"0x{attack_record.element:02X}",
                attack_record.kind,
                attack_record.volume_set,
                attack_record.tag,
                attack_record.value_14,
            ]
        )
    head = (
        f"mon {args.slot} {monster.name}: {len(rows)} attacks at 0x{attack_table.records:08X} "
        f"({source})"
    )
    return head + "\n" + table(["i", "power", "element", "kind", "set", "tag", "value_14"], rows)


def hitbox_set(shell: Shell, args: argparse.Namespace) -> str:
    _, attack_table = _attacks(shell, shell.monster(args.slot))
    attack = _attack(shell, attack_table, args.attack)
    setattr(attack, args.field, args.value)
    return f"attack {args.attack} {args.field} -> {getattr(attack, args.field)}"


def hitbox_setvol(shell: Shell, args: argparse.Namespace) -> str:
    _, attack_table = _attacks(shell, shell.monster(args.slot))
    volume_set = _attack_set(shell, attack_table, _attack(shell, attack_table, args.attack))
    return _setvol(shell.mem, volume_set, args.i, args.bone, args.radius)
