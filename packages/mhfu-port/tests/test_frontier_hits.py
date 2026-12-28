# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from dataclasses import replace

import pytest
from mhfu import addresses, hitzone
from mhfu.memory import Image, Space
from mhfu_port import hit_tables, manifest
from mhfu_port.brain import frontier_hits
from mhfu_port.brain.frontier import Client
from mhfu_port.brain.hurt import HOST_HEAD
from mhfu_port.manifest import AttackWindow, ManifestError, Move
from mhfu_port.testing import manifest_head

BASE, SPECIES, STAMP = 0x1000, 2, 0x55
RECORDS, SETS, HURT, ROWS, VOLUMES = (BASE + 0x400 * index for index in range(5))
HOST = hit_tables.Host(
    1,
    0x100,
    9,
    0x200,
    (0x300,),
    hit_tables.AttackTables(0x500, 0x608, (b"\1" * 24,) * 6, 0x600, {0: (7, 1), 1: (8, 1)}),
)


def raw(kind=1, family=0x52, volume=0, active=30, power=40):
    return frontier_hits.RECORD.pack(
        2, active, power, kind, 9, family, 0xE0, 0, 0x1E, 1, volume, 0, 2, 0, 40, b"\0" * 12
    )


def sphere(part, flags=0, bone=4):
    return struct.pack("<4HI7f", bone, 0, part % 7, part, flags, 50.0, 1, 2, 3, 0, 0, 0)


def ended(*volumes):
    return b"".join((*volumes, hitzone.SENTINEL))


@pytest.fixture
def client(monkeypatch):
    data = bytearray(0x1400)

    def put(address, chunk):
        data[address - BASE : address - BASE + len(chunk)] = chunk

    put(RECORDS, raw() + raw(volume=2, active=300) + raw(kind=9) + raw(volume=7) + raw(volume=2))
    put(SETS, struct.pack("<3I", VOLUMES, VOLUMES, VOLUMES + 0x100))
    put(VOLUMES, ended(sphere(0)))
    put(VOLUMES + 0x100, ended(sphere(0), sphere(0)))
    put(ROWS + 0x28 * SPECIES, struct.pack("<I", HURT))
    marker = sphere(6, bone=hitzone.MARKER_BONES[0])
    put(HURT, ended(sphere(6), sphere(3, 0x901), sphere(0, 0x1800), sphere(5), marker))
    tables = frontier_hits.Tables(ROWS, {SPECIES: (RECORDS, 5, SETS, 3)})
    monkeypatch.setattr(frontier_hits, "TABLES", {STAMP: tables})
    return Client(Space([Image(bytes(data), BASE)]), range(BASE, BASE + len(data)), STAMP)


def enemies(states=2, first=100):
    start = 0x1000
    data = bytearray(start + 0x400)
    where = frontier_hits.SPECIES_AT + frontier_hits.ENEMY_STEP * SPECIES + frontier_hits.GRIDS_AT
    struct.pack_into("<I", data, where, start)
    for state in range(states):
        for row in range(7):
            cells = bytes([first - 10 * row, *[state] * 9])
            at = start + 70 * state + 10 * row
            data[at : at + 10] = cells
    return bytes(data)


def port(*hits):
    loaded = manifest.loads(manifest_head(name="t", species=1))
    loaded.source.model, loaded.source.game = SPECIES, "frontier"
    loaded.moves = {"hit": Move(anim=3, attacks=[AttackWindow(hit, 5) for hit in hits])}
    return loaded


def test_attack_record():
    record = frontier_hits.attack_record(raw(kind=0xE, family=0x54, volume=3, active=300))
    fields = addresses.ATTACK_RECORD
    assert len(record) == fields.step
    assert (record[fields.LEAD], record[1], record[fields.POWER]) == (2, 0xFF, 40)
    assert (record[fields.KIND], record[fields.FAMILY]) == (0x16, 0x10)
    assert (record[fields.VOLUME_SET], record[fields.ANGLE]) == (3, 0xE0)
    assert struct.unpack_from("<HB", record, fields.HALF_0C) == (2, 40)


@pytest.mark.parametrize("wrong", [{"kind": 9}, {"family": 0x50}])
def test_unknown_attack(wrong):
    with pytest.raises(ManifestError, match="not known in MHFU"):
        frontier_hits.attack_record(raw(**wrong))


def test_hurtboxes(client):
    boxes = frontier_hits.hurtboxes(client, SPECIES, {6})
    assert [(box.part, box.flags) for box in boxes] == [(6, HOST_HEAD), (3, 0x101), (5, 0), (6, 0)]
    assert boxes[0].offset == [1, 2, 3] and boxes[0].radius == 50


def test_grids():
    calm, enraged = frontier_hits.grids(enemies(), SPECIES)
    assert (calm[1], enraged[1]) == (0, 1)
    assert len(frontier_hits.grids(enemies(1), SPECIES)) == 1


@pytest.mark.parametrize("data", [b"", enemies(first=99)])
def test_no_enemy_file(data):
    with pytest.raises(ValueError, match=r"no mhfemd\.bin"):
        frontier_hits.grids(data, SPECIES)


def test_carry(client):
    carried, brought = frontier_hits.carry(port(4, 1, 1), client, enemies(), HOST, {6})
    assert [attack.id for attack in carried.moves["hit"].attacks] == [7, 6, 6]
    assert [attack.label for attack in carried.moves["hit"].attacks] == ["4", "1", "1"]
    sets = [record[addresses.ATTACK_RECORD.VOLUME_SET] for record in brought.records]
    assert sets == [2, 2] and [len(volumes) for volumes in brought.sets] == [2]
    assert len(brought.grids) == 2 and len(carried.hurtboxes) == 4


@pytest.mark.parametrize("hit, error", [(5, "has 5"), (3, "no volume set 7"), (2, "kind 9")])
def test_carry_refuses(client, hit, error):
    with pytest.raises(ManifestError, match=error):
        frontier_hits.carry(port(hit), client, enemies(), HOST)


def test_an_unknown_client(client):
    client = replace(client, stamp=1)
    with pytest.raises(ValueError, match="not known"):
        frontier_hits.carry(port(1), client, enemies(), HOST)


def test_action_rows(client):
    at = ROWS + 0x28 * SPECIES + frontier_hits.ROWS_AT
    rows = [bytes([entry, 0xFF, 0, entry // 3, 0, 0, 4, 6]) + b"more" for entry in range(4)]
    image = client.space.images[0]
    data = bytearray(image.data)
    struct.pack_into("<I", data, at - BASE, BASE + 0x1300)
    data[0x1300 : 0x1300 + 48] = b"".join(rows)
    client = replace(client, space=Space([Image(bytes(data), BASE)]))
    assert frontier_hits.action_rows(client, SPECIES, range(1, 3)) == (rows[1][:8], rows[2][:8])
    with pytest.raises(ManifestError, match="action 3 plays by other rows"):
        frontier_hits.action_rows(client, SPECIES, range(1, 4))
