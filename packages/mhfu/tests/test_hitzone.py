# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

from mhfu import addresses, files, hitzone
from mhfu.cli import main
from mhfu.memory import Image, Space
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import RAM_BASE, overlay_image

LOAD = 0x0010_0000
SPECIES = 75


def record(
    bone: int, row: int = 0, part: int = 0, position: tuple[float, ...] = (1, 2, 3)
) -> bytes:
    return struct.pack("<4HIf6f", bone, 0, row, part, 0, 100.0, *position, 4, 5, 6)


SENTINEL = struct.pack("<4H", *[hitzone.SENTINEL_BONE] * 4).ljust(hitzone.STRIDE, b"\0")


def species_overlay(data: bytes) -> Overlay:
    text = bytes(0x10)
    return overlay_image("em75.ovl", text, data, bss=0x20)


DATA = LOAD + TEXT + 0x10
HURTBOX = (
    b"".join(
        record(bone_index, row=bone_index % 7, part=bone_index % 8) for bone_index in range(1, 6)
    )
    + SENTINEL
)
VOLUMES = b"".join(record(bone_index, position=(0, 0, 0)) for bone_index in (4, 9, 12)) + SENTINEL


def game_task(set_va: int, grids: int = 2) -> Image:
    """A species row pointing at `set_va` and at `grids` hitzone grids, then the grid table."""
    row = addresses.SPECIES_TABLE + SPECIES * addresses.SPECIES.stride
    data = bytearray(0x600)
    grid0 = row + 0x400
    table = grid0 + grids * (addresses.HITZONE_GRID.size or 0)
    struct.pack_into("<I", data, addresses.SPECIES.HURTBOX_SET, set_va)
    struct.pack_into("<I", data, addresses.SPECIES.HITZONE_STATES, table)
    for grid in range(grids):
        offset = 0x400 + grid * 0x48
        data[offset : offset + 70] = bytes(
            (10 * row_index + column + grid) % 256 for row_index in range(7) for column in range(10)
        )
        struct.pack_into("<I", data, table - row + 4 * grid, grid0 + grid * 0x48)
    return Image(bytes(data), row)


def test_find_sets():
    ovl = species_overlay(bytes(0x28) + HURTBOX + bytes(0x50) + VOLUMES + bytes(0x28))
    hurt, vol = hitzone.find_sets(ovl)
    assert (hurt.address, hurt.kind, len(hurt.volumes)) == (DATA + 0x28, hitzone.HURTBOX, 5)
    assert hurt.parts == [1, 2, 3, 4, 5] and hurt.rows == [1, 2, 3, 4, 5]
    assert vol.kind == hitzone.VOLUME and vol.bones == [4, 9, 12]
    volume = hurt.volumes[0]
    assert (volume.bone, volume.radius, volume.offset, volume.far, volume.capsule) == (
        1,
        100.0,
        (1, 2, 3),
        (4, 5, 6),
        False,
    )


def three_records(first_bone: int) -> bytes:
    return b"".join(
        record(bone, row=index + 1, part=index + 1)
        for index, bone in enumerate(range(first_bone, first_bone + hitzone.MIN_SET))
    )


def test_find_sets_back_to_back():
    blob = three_records(1) + SENTINEL + three_records(4) + SENTINEL
    ovl = species_overlay(bytes(0x28) + blob + bytes(0x28))
    first, second = hitzone.find_sets(ovl)
    assert first.address == DATA + 0x28 and second.address == first.address + 4 * hitzone.STRIDE
    assert (first.bones, second.bones) == ([1, 2, 3], [4, 5, 6])
    assert len(first.volumes) == len(second.volumes) == hitzone.MIN_SET


def test_find_sets_min_run():
    too_short = record(1, row=1, part=1) + record(2, row=2, part=2) + SENTINEL
    assert hitzone.find_sets(species_overlay(bytes(0x28) + too_short + bytes(0x28))) == []
    exact = three_records(1) + SENTINEL
    (found,) = hitzone.find_sets(species_overlay(bytes(0x28) + exact + bytes(0x28)))
    assert len(found.volumes) == hitzone.MIN_SET and found.address == DATA + 0x28


def test_own_set_and_grids():
    ovl = species_overlay(bytes(0x28) + HURTBOX)
    mem = Space([game_task(DATA + 0x28), ovl])
    own = hitzone.own_set(mem, ovl, SPECIES)
    assert own is not None and own.address == DATA + 0x28 and len(own.volumes) == 5
    assert hitzone.species_sets(mem, ovl) == {DATA + 0x28: SPECIES}
    zones = hitzone.species_hitzones(mem, SPECIES)
    assert zones is not None and len(zones.states) == 2
    assert zones.states[1].rows[2][:3] == (21, 22, 23)


def test_a_port_blocks_grid_table_lies_before_its_grids(ram):
    table, grid = RAM_BASE + 0x1000, addresses.HITZONE_GRID.step
    first = table + 8
    ram.write(table, struct.pack("<2I", first, first + grid))
    row = addresses.SPECIES_TABLE + SPECIES * addresses.SPECIES.stride
    ram.write_u32(row + addresses.SPECIES.HITZONE_STATES, table)
    zones = hitzone.species_hitzones(ram, SPECIES)
    assert zones is not None and [state.base for state in zones.states] == [first, first + grid]


def test_pointer_outside_the_overlay():
    ovl = species_overlay(HURTBOX)
    mem = Space([game_task(LOAD), ovl])
    assert hitzone.own_set(mem, ovl, SPECIES) is None
    assert hitzone.species_hitzones(mem, SPECIES + 1) is None


def test_walk_needs_a_sentinel():
    ovl = species_overlay(record(1) * 3)
    assert hitzone.walk_set(ovl, DATA) is None


def test_every_overlay(game):
    task = game.overlay(files.GAME_TASK)
    for species in files.EM_SPECIES:
        ovl = game.species_overlay(species)
        own = hitzone.own_set(Space([task, ovl]), ovl, species)
        assert own is not None and own.volumes
        assert any(found_set.kind == hitzone.HURTBOX for found_set in hitzone.find_sets(ovl))
    assert hitzone.owner(game, 76) == 75
    assert len(hitzone.all_hitzones(task)) == 90


def test_verify(game, capsys):
    assert main(["hitzones", "--verify", "--data", str(game.root)]) == 0
    assert "all checks passed" in capsys.readouterr().out
