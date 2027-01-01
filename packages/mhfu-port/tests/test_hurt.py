# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a port is hit: a donor's hurt volumes and damage grids on the port's rig."""

import struct

import numpy as np
import pytest
from mhfu import checkout, hitzone
from mhfu.hitbox import MAX_SET
from mhfu.testing import overlay_image
from mhfu_port import hit_tables, manifest
from mhfu_port.brain import hurt, own
from mhfu_port.brain.hurt import HOST_HEAD, HOST_LEGS, HOST_REACH, SEVERED, Hurt
from mhfu_port.manifest import JOINER
from mhfu_port.p3hits import DESCRIPTOR_HITS
from mhfu_port.p3species import Species

BIND = np.array([[0, 100, 0], [0, 100, 50], [0, 100, 150]], float)
JOINT_OF = {4: 0, 5: 1, 6: 2}
RATHIAN = 1
"""The monster both games have, by the same number."""


def volume(bone=5, bone2=0, shape="sphere", part=0, kind=0, flags=0, far=(0.0, 0.0, 0.0)):
    return Hurt(bone, bone2, shape, 0, part, kind, flags, 40.0, (0.0, 0.0, 0.0), far)


def laid(hurts, room):
    return [len(rows) for rows in hurt.lay(hurts, JOINT_OF, BIND, room)]


def flags(one, heads=frozenset()):
    (row,) = hurt.lay([one], JOINT_OF, BIND, 9)[0]
    return [box.flags for box in hurt.boxes(one, row, 3, 2, set(heads))]


def test_a_donor_is_read_from_its_descriptor():
    load, start = 0x0030_0000, 0x0030_0050
    descriptor, table, block, grid = (start + at for at in (0, 0xB0, 0x200, 0x300))
    blob = bytearray(0x400)

    def put(at, form, *values):
        struct.pack_into(form, blob, at - start, *values)

    put(descriptor + hurt.DESCRIPTOR_HURT, "<I", table)
    put(descriptor + DESCRIPTOR_HITS, "<I", block)
    put(table, "<6HI7f", 7, 8, 2, 3, 4, 9, 1, 50.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    put(table + hurt.HURT.size, "<H", 0xFFFF)
    put(block + hurt.GRIDS[1], "<I", grid)
    put(grid, "<80B", *range(80))
    ovl = overlay_image("em000.ovl", bytes(16), bytes(blob), load=load)
    hurts, grids = hurt.read(ovl, descriptor)
    assert hurts == (Hurt(7, 8, "capsule2", 3, 4, 9, 1, 50.0, (1, 2, 3), (4, 5, 6)),)
    assert len(grids) == 1 and grids[0][7] == tuple(range(70, 80))


def test_a_capsule_across_two_bones_bends_while_there_is_room():
    near = volume(4, 5, "capsule2")
    long = volume(5, 6, "capsule2")
    assert laid([near, long, volume()], 9) == [2, 2, 1]
    assert laid([near, long, volume()], 4) == [1, 2, 1]
    assert laid([near, long, volume()], 3) == [1, 1, 1]
    assert laid([volume(5, 6, "capsule2", flags=SEVERED)], 3) == [1]
    first, second = hurt.lay([long], JOINT_OF, BIND, 2)[0]
    assert (first.joint, first.far, second.joint, second.far) == (1, [0, 0, 50], 2, [0, 0, -50])


def test_a_volume_off_the_rig_is_left_out():
    assert laid([volume(9), volume()], 9) == [0, 1]


def test_the_host_reads_the_kind_from_its_own_flags():
    assert flags(volume()) == [0]
    assert flags(volume(kind=9)) == [HOST_LEGS]
    assert flags(volume(kind=0x12), {3}) == list(HOST_REACH)
    assert flags(volume(), {3}) == [HOST_HEAD]


def test_what_no_weapon_meets_is_not_carried():
    kinds = {kind: volume(kind=kind).carried for kind in (0, 4, 9, 0x12, 0x80, 0x92, 0x100, 0x40)}
    assert [kind for kind, carried in kinds.items() if not carried] == [0x100, 0x40]


def test_one_shape_of_a_donor_that_rolls_up():
    reach = volume(kind=0x12, flags=0x2000)
    body, ball = [volume(part=part, flags=0x8000) for part in (0, 1)], volume(flags=0x4000)
    assert hurt.one_shape([*body, reach, ball]) == ([*body, reach], [ball])
    plain = [*body, ball, volume()]
    assert hurt.one_shape(plain) == (plain, [])
    mixed = [*body, volume(flags=0xC000)]
    assert hurt.one_shape(mixed) == (mixed, [])


def test_what_goes_with_the_tail_is_marked():
    one = volume(flags=SEVERED)
    (row,) = hurt.lay([one], JOINT_OF, BIND, 9)[0]
    mark, box = hurt.boxes(one, row, 3, 2, set())
    assert (mark.bone, mark.radius) == (JOINER, 0) and (box.bone, box.part, box.hitzone_row) == (
        1,
        3,
        2,
    )


def test_a_row_the_host_lacks_is_the_one_most_like_it():
    grid = tuple((10 * row,) * hurt.GRID_COLS for row in range(7)) + ((41,) * hurt.GRID_COLS,)
    assert hurt.folded([grid]) == {**{row: row for row in range(7)}, 7: 4}


def test_both_games_grids_hold_the_same_columns(data):
    slot = Species.read(data.p3rd).slots[RATHIAN][0]
    _, (theirs, *_) = hurt.read(data.p3rd.overlay(slot.file), slot.addr)
    host = hitzone.species_hitzones(hitzone.space(data.mhfu, RATHIAN), RATHIAN)
    elements = slice(hitzone.COLUMNS.index("fire"), hitzone.COLUMNS.index("ko"))
    ours = hurt.states(hitzone.space(data.mhfu, RATHIAN), RATHIAN, [theirs])[0].rows
    pairs = zip(ours, host.states[0].rows, strict=True)
    same = [own[elements] == list(row[elements]) for own, row in pairs]
    assert sum(same) >= 5


@pytest.mark.parametrize(
    ("name", "joints", "parts"),
    [
        ("lagombi", 31, {0, 1, 2, 4, 5}),
        ("volvidon", 34, {0, 1, 2, 4, 5}),
        ("zinogre", 46, set(range(8))),
        ("brute_tigrex", 45, set(range(8))),
    ],
)
def test_a_port_is_hit_on_its_own_rig(data, name, joints, parts):
    port_manifest = manifest.load(checkout.ports() / f"{name}.toml")
    port = own.expanded(port_manifest, data)
    hurtboxes = port.manifest.hurtboxes
    boxes = [box for box in hurtboxes if box.bone != JOINER]
    assert max(box.bone for box in boxes) < joints and {box.part for box in boxes} == parts
    host = hit_tables.host_in(data.mhfu, port_manifest.port.host_species)
    assert host is not None and len(hurtboxes) <= MAX_SET
    block = hit_tables.plan(port.manifest, host, brought=port.brought)
    assert not port_manifest.hurtboxes and not block.notes


@pytest.mark.parametrize(
    ("sources", "code"), [({}, "P3_HURT_HOST"), ({"head": [0]}, "P3_HURT_PART")]
)
def test_a_part_without_a_source_is_said(data, sources, code):
    port_manifest = manifest.load(checkout.ports() / "lagombi.toml")
    for name, part in port_manifest.parts.items():
        part.source = sources.get(name, [])
    out, found = hurt.expand(port_manifest, data)
    assert [finding.code for finding in found] == [code] and out is port_manifest


def test_a_volume_left_out_is_said(data, monkeypatch):
    port_manifest = manifest.load(checkout.ports() / "lagombi.toml")
    grid = ((100,) * hurt.GRID_COLS,) * hurt.GRID_ROWS
    monkeypatch.setattr(hurt, "read", lambda *_: ((volume(3), volume(99)), (grid,)))
    out, found = hurt.expand(port_manifest, data)
    assert [finding.code for finding in found] == ["P3_HURT_RIG"] and len(out.hurtboxes) == 1
