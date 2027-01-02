# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from dataclasses import replace

import pytest
from mhfu import addresses, hitzone, inject, species
from mhfu.hitbox import MAX_SET
from mhfu.hitbox import Attack as AttackRecord
from mhfu.hitzone import HitVolume
from mhfu.memory import Image, Space
from mhfu_ai_script import container as brain_formats
from mhfu_port import hit_tables, manifest
from mhfu_port.manifest import Attack, Brain, Hitbox, Hurtbox, ManifestError
from mhfu_port.testing import HITZONE_ROW, manifest_head, with_attacks, with_hurtboxes

RECORDS = tuple(bytes([index] * addresses.ATTACK_RECORD.step) for index in range(107))
TABLES = hit_tables.AttackTables(RECORDS, frozenset(range(56)))
HURT = b"h" * addresses.HIT_VOLUME.step + hitzone.SENTINEL
GRIDS = (b"g" * 72, b"G" * 72)
HOST = hit_tables.Host(75, HURT, GRIDS, TABLES)
HV = addresses.HIT_VOLUME
REC = HV.step
RECORD = addresses.ATTACK_RECORD.step
AT = int(addresses.RAM.start) + 0x400000


@pytest.fixture
def make():
    return lambda: manifest.loads(manifest_head(name="t", model=5248))


def laid(block):
    """A block filled in at `AT`, the words the framework writes left zero."""
    data = bytearray(block.size)
    for address, _, pieces in block.filled(AT):
        held = b"".join(piece for piece, _ in pieces)
        data[address - AT : address - AT + len(held)] = held
    return bytes(data)


def word(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def records(block, count):
    data = laid(block)
    start = word(data, block.tables["attacks"]) - AT
    return [data[start + index * RECORD : start + (index + 1) * RECORD] for index in range(count)]


def walked(block, number):
    """The volumes of the port's set `number`."""
    data = laid(block)
    offset = word(data, block.tables["sets"] + 4 * number) - AT
    end = ends(data, offset)
    return [data[at : at + REC] for at in range(offset, end, REC)]


def ends(data, offset):
    """Where a walk of a set from `offset` stops, inside `data`."""
    for at in range(offset, len(data) - REC + 1, REC):
        if data[at : at + 2] == hitzone.SENTINEL[:2]:
            return at
    raise AssertionError(f"no end of set behind {offset}")


def levered(index, **levers):
    data = bytearray(RECORDS[index])
    for name, value in levers.items():
        data[getattr(addresses.ATTACK_RECORD, name)] = value
    return bytes(data)


def test_records():
    volume = HitVolume(
        Image(hit_tables.volume(Hurtbox(2, 600.0, 1, 3, offset=[0.0, 55.0, 0.0])), 0)
    )
    assert (volume.bone, volume.shape, volume.row, volume.part, volume.radius, volume.offset) == (
        2,
        0,
        3,
        1,
        600.0,
        (0, 55, 0),
    )
    cap = Hurtbox(6, 65.0, 4, 5, "capsule", [35.0, 0.0, 0.0], [330.0, 0.0, 0.0], 0x101)
    volume = HitVolume(Image(hit_tables.volume(cap), 0))
    assert (volume.shape, volume.flags, volume.far) == (1, 0x101, (330.0, 0.0, 0.0))
    assert HitVolume(Image(hit_tables.volume(Hurtbox(1, 1.0, far=[9.0] * 3)), 0)).far == (0, 0, 0)
    volume = HitVolume(
        Image(hit_tables.attack_volume(Hitbox(44, 1.0, 2, "capsule", [1.0] * 3, [0, 0, -5])), 0)
    )
    assert (volume.bone, volume.shape, volume.row, volume.part, volume.far) == (
        44,
        1,
        0,
        0,
        (0.0, 0.0, -5.0),
    )


def test_block(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    block = hit_tables.plan(port_manifest, HOST)
    data = laid(block)
    assert list(block.tables) == ["attacks", "sets", "hitzones", "hurtboxes"]
    own = [hit_tables.volume(box) for box in port_manifest.hurtboxes]
    at = block.tables["hurtboxes"]
    assert data[at : at + (len(own) + 1) * REC] == b"".join(own) + hitzone.SENTINEL
    header = addresses.HIT_BLOCK
    head = hit_tables.MAGIC + block.size.to_bytes(4, "little") + block.key
    assert data[: header.NAME] == head
    name = data[header.NAME : header.ATTACKS]
    assert name == port_manifest.port.name.encode().ljust(20, b"\0")
    counts = data[header.ATTACKS : hit_tables.HEADER]
    assert struct.unpack("<HH", counts) == (107, 1)
    grids = [word(data, block.tables["hitzones"] + 4 * state) - AT for state in (0, 1)]
    assert data[grids[0] :][:72] == bytes(HITZONE_ROW) + bytes(60) + GRIDS[0][70:]
    assert data[grids[1] :][:72] == GRIDS[1]
    held = records(block, 107)
    assert held[6] == levered(6, POWER=40) and held[31] == levered(31, VOLUME_SET=5)
    assert held[0] == RECORDS[0] and held[106] == RECORDS[106]
    assert block.notes == ("grid: 1 state(s), host em75 has 2: 1 written",)


def test_the_live_tools_read_the_block(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    block = hit_tables.plan(port_manifest, HOST)
    row = addresses.SPECIES_TABLE + block.number * addresses.SPECIES.stride
    pointer = struct.pack("<I", AT + block.tables["hurtboxes"])
    room = addresses.RESERVED_BYTES
    mem = Space(
        [
            Image(bytes(room) + bytes(laid(block)), AT - room),
            Image(pointer, row + addresses.SPECIES.HURTBOX_SET),
        ]
    )
    found = species.read_block(mem, block.number)
    assert found is not None
    assert (found.base, found.port, found.attacks, found.sets) == (
        AT,
        port_manifest.port.name,
        107,
        1,
    )
    front = found.base + addresses.HIT_BLOCK.step
    assert front + addresses.HIT_FRONT.RECORDS == AT + block.tables["attacks"]
    assert front + addresses.HIT_FRONT.SET_TABLE == AT + block.tables["sets"]


def test_the_framework_fills_the_games_sets(make):
    block = hit_tables.plan(with_attacks(make()), HOST)
    start, end = block.tables["sets"], block.tables["sets"] + 4 * hit_tables.SETS
    for offset, pieces in block.segments:
        length = sum(len(piece) for piece, _ in pieces)
        assert offset + length <= start or offset >= end
    assert hit_tables.SETS == addresses.EM75_VOLUME_SETS.count


def test_an_old_set_address_walks_to_an_end_in_a_rebuilt_block(make):
    port_manifest = make()
    port_manifest.hurtboxes = [Hurtbox(2, 1.0, 1, 3)] * 5
    port_manifest.hitboxes = [Hitbox(9, 1.0, 19)] * 4 + [Hitbox(9, 2.0, 13)] * 3
    block = hit_tables.plan(port_manifest, HOST)
    first = laid(block)
    old = [word(first, block.tables["sets"] + 4 * number) - AT for number in (56, 57)]
    old.append(block.tables["hurtboxes"])
    for hurtboxes, hitboxes in ((4, 7), (5, 6), (6, 7)):
        second_manifest = make()
        second_manifest.hurtboxes = port_manifest.hurtboxes[:1] * hurtboxes
        second_manifest.hitboxes = port_manifest.hitboxes[:hitboxes]
        block = hit_tables.plan(second_manifest, HOST)
        data = laid(block)
        for offset in old:
            assert offset % REC == 0
            assert ends(data, offset) < block.size


def test_a_number_keeps_the_records_and_sets_without_an_attack_of_its_own(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    first = hit_tables.plan(port_manifest, HOST)
    port_manifest.attacks, port_manifest.hitboxes = [], []
    second = hit_tables.plan(port_manifest, HOST)
    assert second.tables["attacks"] == first.tables["attacks"]
    assert second.tables["sets"] == first.tables["sets"]
    assert records(second, len(RECORDS)) == list(RECORDS)
    hole = range(second.tables["sets"], second.tables["sets"] + 4 * hit_tables.SETS)
    for offset, pieces in second.segments:
        length = sum(len(piece) for piece, _ in pieces)
        assert offset + length <= hole.start or offset >= hole.stop, "the game's sets stay"


def test_a_set_the_port_authors_has_a_number_of_its_own(make):
    port_manifest = make()
    port_manifest.hitboxes = [Hitbox(9, 130.0, 19), Hitbox(9, 1.0, 13), Hitbox(8, 2.0, 19)]
    port_manifest.attacks = [Attack(34, power=18, volume=19, kind=2, active=59, label="donor 26")]
    brought = None
    block = hit_tables.plan(port_manifest, HOST, brought=brought)
    named = {record[addresses.ATTACK_RECORD.VOLUME_SET] for record in records(block, 107)}
    number = records(block, 35)[34][addresses.ATTACK_RECORD.VOLUME_SET]
    assert number >= hit_tables.SETS
    assert walked(block, number) == [
        hit_tables.attack_volume(box) for box in port_manifest.hitboxes if box.set == 19
    ]
    assert records(block, 35)[34] == levered(34, POWER=18, VOLUME_SET=number, KIND=2, ACTIVE=59)
    assert not named & {19, 13}, "no record keeps the game's number of an authored set"
    assert any("set 13" in note for note in block.notes)


def test_nothing_authored_is_nothing_written(make):
    port_manifest = with_hurtboxes(make())
    port_manifest.hitzones = []
    block = hit_tables.plan(port_manifest, HOST)
    assert list(block.tables) == ["attacks", "sets", "hitzones", "hurtboxes"]
    port_manifest = make()
    port_manifest.attacks = [Attack(6, power=40)]
    block = hit_tables.plan(port_manifest, HOST)
    data = laid(block)
    at = block.tables["hurtboxes"]
    assert data[at : at + len(HURT)] == HURT, "the host's, so the push finds the block"


def test_brought(make):
    volume, grid = b"v" * REC, bytes(range(70))
    brought = hit_tables.Brought((b"r" * RECORD,), ((volume,),), (grid, grid), (b"\3" * 8,))
    host = replace(HOST, actions=(b"\1" * 8, b"\2" * 8))
    block = hit_tables.plan(make(), host, brought=brought)
    data = laid(block)
    rows = block.tables["actions"]
    assert data[rows : rows + 24] == b"".join((*host.actions, b"\3" * 8))
    assert records(block, 108)[-1] == b"r" * RECORD
    assert walked(block, hit_tables.SETS) == [volume]
    second = word(data, block.tables["hitzones"] + 4) - AT
    assert data[second : second + 70] == grid
    with pytest.raises(ManifestError, match="action rows are unknown"):
        hit_tables.plan(make(), HOST, brought=brought)


def test_a_lever_of_0_is_set():
    assert hit_tables.levered(RECORDS[9], Attack(9, power=0)) == levered(9, POWER=0)


def donated(number):
    """One record on set `number` and the two volumes of that set."""
    record = bytearray(b"r" * RECORD)
    record[addresses.ATTACK_RECORD.VOLUME_SET] = number
    return hit_tables.Brought((bytes(record),), ((b"\1" * REC, b"\2" * REC),), labels=("claw",))


@pytest.mark.parametrize(
    ("status", "packed"),
    [
        (None, (0, 0, 0)),
        ("snowman", (0x200, 9, 0)),
        ("fatigue", (0x800, 9, 0)),
        ("deadly_poison", (2, 9, 0x89)),
    ],
)
def test_a_blow_is_all_a_record_does_to_a_hunter(status, packed):
    held = bytes([0xFF]) * addresses.ATTACK_RECORD.step
    amount = 0 if status is None else 9
    raw = hit_tables.struck(held, manifest.Blow(None, status, amount, 1, 2, 3))
    attack = AttackRecord(Image(raw, 0), 0, 0)
    assert (attack.status, attack.amount, attack.deadly) == packed
    assert (attack.element, attack.stun, attack.tag, attack.angle, attack.family) == (1, 1, 2, 3, 0)


def test_brought_beside_the_ports_own(make):
    port_manifest, brought = with_attacks(with_hurtboxes(make())), donated(hit_tables.SETS)
    port_manifest.attacks[1].volume = 2
    block = hit_tables.plan(port_manifest, HOST, brought=brought)
    held = records(block, 108)
    assert hit_tables.brought_ids(HOST, brought) == range(107, 108)
    assert held[107] == brought.records[0] and held[6] == levered(6, POWER=40)
    assert held[31] == levered(31, VOLUME_SET=hit_tables.SETS + 1), "its set is behind the donor's"
    assert walked(block, hit_tables.SETS) == [*brought.sets[0]]
    assert walked(block, hit_tables.SETS + 1) == [
        hit_tables.attack_volume(box) for box in port_manifest.hitboxes
    ]
    text = hit_tables.lua(port_manifest, HOST, brought=brought)
    assert text.count("-- claw\n") == 3 and "-- softer\n" in text, "a record and its volumes"


def test_brought_beside_the_ports_own_on_another_host():
    port_manifest = with_attacks(manifest.loads(manifest_head(name="t", species=1, model=5248)))
    assert LINKED.attacks is not None
    records_at = LINKED.attacks.records_va
    short = replace(LINKED.attacks, records=RECORDS[:1])
    host = replace(LINKED, attacks=replace(LINKED.attacks, records_va=records_at))
    port_manifest.attacks = [Attack(6, power=40)]
    block = hit_tables.plan(port_manifest, host, brought=donated(8))
    held = records(block, 108)
    assert held[6] == levered(6, POWER=40)
    assert held[107][addresses.ATTACK_RECORD.VOLUME_SET] == 8
    links = {link.what: link for link in block.links}
    assert links["attack set 2"].address == LINKED.attacks.volumes_va + 8, "the host's number"
    assert links["attack set 8"].address == records_at, "the word behind the table"
    port_manifest.attacks = []
    boxes = [Hitbox(9, 1.0, number) for number in range(6)]
    port_manifest.hitboxes = boxes
    hit_tables.plan(port_manifest, replace(LINKED, attacks=short), brought=donated(8))
    seven = replace(donated(8), sets=((b"\1" * REC,),) * 7)
    with pytest.raises(ManifestError, match="no room behind its table"):
        hit_tables.plan(port_manifest, replace(LINKED, attacks=short), brought=seven)


def test_module(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    text = hit_tables.lua(port_manifest, HOST, source="ports/t.toml")
    block = hit_tables.plan(port_manifest, HOST)
    assert text.startswith("-- t_hit.lua, GENERATED by mhfu-port from ports/t.toml")
    assert f"    size = {block.size},\n" in text
    assert "species" not in text.split("return {")[1] and "brain" not in text
    assert '"02000000 00000100 00000000 00001644 00000000 00005C42 00000000 00000000' in text
    assert "-- one big sphere" in text and "-- head" in text and "-- softer" in text
    assert 'notes = { "grid: 1 state(s), host em75 has 2: 1 written" },' in text


def test_a_port_with_a_brain_names_its_container(make):
    port_manifest = make()
    port_manifest.brain = Brain(donor=1)
    text = hit_tables.lua(port_manifest, HOST)
    assert f'brain = "{inject.port_brain_path("t")}",' in text and "block = {" not in text


FAKE = int(addresses.RAM.start) + 0x800000
LINKED_SETS = {index: FAKE + 0x100 * index for index in range(8)}
LINKED = hit_tables.Host(
    1,
    HURT,
    GRIDS,
    hit_tables.AttackTables(
        RECORDS,
        frozenset(LINKED_SETS),
        FAKE + 0x100000,
        FAKE + 0x200020,
        FAKE + 0x200000,
        LINKED_SETS,
    ),
    (b"\1" * 8,),
    hurtboxes_va=FAKE + 0x300000,
    grids_va=FAKE + 0x400000,
    actions_va=FAKE + 0x500000,
)


def test_another_host_is_led_to_the_block_by_its_own_words():
    port_manifest = manifest.loads(manifest_head(name="t", species=1, model=5248))
    brought = hit_tables.Brought(
        (RECORDS[0],), ((b"\2" * REC,),), (b"\3" * 70, b"\4" * 70), (b"\5" * 8,)
    )
    block = hit_tables.plan(port_manifest, LINKED, brought=brought)
    row = addresses.SPECIES_TABLE + addresses.SPECIES.stride
    assert [(link.address, link.holds) for link in block.links] == [
        (addresses.ACTION_LISTS + 4, struct.pack("<I", FAKE + 0x500000)),
        (row + addresses.SPECIES.HURTBOX_SET, struct.pack("<I", FAKE + 0x300000)),
        (row + addresses.SPECIES.HITZONE_STATES, struct.pack("<I", FAKE + 0x400000)),
        (FAKE + 0x100000, struct.pack("<I", FAKE + 0x200020)),
        (FAKE + 0x200020, RECORDS[0][:4]),
    ], "a number past the last set takes the word behind the table"
    assert block.number == 1 and block.actions_from == FAKE + 0x500000
    tables = block.tables
    assert [link.offset for link in block.links[:4]] == [
        tables["actions"],
        tables["hurtboxes"],
        tables["hitzones"],
        word(laid(block), tables["attacks"]) - AT,
    ], "each word to its own table, the attacks' to the records and not the block's handle"
    port_manifest.hitboxes = [Hitbox(2, 1.0, 5)]
    block = hit_tables.plan(port_manifest, LINKED)
    words = {link.address: link for link in block.links}
    assert words[FAKE + 0x200000 + 4 * 5].holds == struct.pack("<I", LINKED_SETS[5])
    data = laid(block)
    named = records(block, 6)
    assert named == list(RECORDS[:6]), "the set keeps the host's number"
    offset = words[FAKE + 0x200000 + 4 * 5].offset
    assert data[offset : offset + REC] == hit_tables.attack_volume(port_manifest.hitboxes[0])
    text = hit_tables.lua(port_manifest, LINKED)
    assert (
        "links = {" in text
        and f'holds = "{struct.pack("<I", LINKED_SETS[5]).hex().upper()}"' in text
    )
    assert "links" not in hit_tables.lua(make_tigrex(), None)
    assert "links = {" in hit_tables.lua(manifest.loads(manifest_head(name="t", species=1)), None)


HELD = int(addresses.RAM.start) + 0x1500000
WAYS = hit_tables.Movement(struct.pack("<3I", HELD, 8, 0xFFFFFFFF), (4,), FAKE + 0x600000)
"""A block whose second word leads to its third."""


def test_the_ways_out_are_led_to(make):
    """By the host's own word, or by the framework for a port with a number."""
    brought = hit_tables.Brought(movement=WAYS)
    linked = hit_tables.plan(
        manifest.loads(manifest_head(name="t", species=1, model=5248)), LINKED, brought=brought
    )
    row = addresses.SPECIES_TABLE + addresses.SPECIES.stride
    (link,) = (one for one in linked.links if one.address == row + addresses.SPECIES.MOVEMENT)
    assert link.holds == struct.pack("<I", WAYS.holds)
    assert link.offset == linked.tables["movement"]
    for block in (linked, hit_tables.plan(make(), HOST, brought=brought)):
        offset, data = block.tables["movement"], laid(block)
        assert word(data, offset) == HELD
        assert word(data, word(data, offset + 4) - AT) == 0xFFFFFFFF


@pytest.mark.parametrize("other", [1, None])
def test_the_originals_wall_goes_into_the_ports_row(make, other):
    """Word by word, where it is another than the host's."""
    port_manifest = make()
    if other:
        port_manifest = manifest.loads(manifest_head(name="t", species=other, model=5248))
    host = replace(LINKED if other else HOST, wall=(0.0, 160.0, 0.0, 0.0, 500.0))
    brought = hit_tables.Brought(wall=(0.0, 160.0, 30.0, 0.0, 150.0))
    block = hit_tables.plan(port_manifest, host, brought=brought)
    row = addresses.SPECIES_TABLE + block.number * addresses.SPECIES.stride
    assert block.values == (
        ("wall", row + 8, struct.pack("<f", 0.0), struct.pack("<f", 30.0)),
        ("wall", row + 16, struct.pack("<f", 500.0), struct.pack("<f", 150.0)),
    )
    text = hit_tables.lua(port_manifest, host, brought=brought)
    assert f'at = 0x{row + 16:08X}, holds = "0000FA43", wants = "00001643"' in text
    assert "values" not in hit_tables.lua(port_manifest, host, brought=hit_tables.Brought())


def make_tigrex():
    return manifest.loads(manifest_head(name="t", model=5248))


def brain_container(content_id):
    """A container's header with `content_id`."""
    head = struct.pack("<4sHHI", brain_formats.MAGIC, brain_formats.VERSION, 75, content_id)
    return head.ljust(brain_formats.HEAD, b"\0")


def test_a_rebuilt_brain_changes_the_module(make, tmp_path):
    port_manifest = make()
    port_manifest.brain = Brain(donor=1)
    assert hit_tables.shipped(tmp_path / "mods", "t") is None
    without = hit_tables.lua(port_manifest, HOST)
    assert "brain_id" not in without
    texts = []
    for content_id in (0x11, 0x90000002):
        path = tmp_path / "brain" / "t.mhai"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(brain_container(content_id))
        held = hit_tables.shipped(tmp_path / "mods", "t")
        texts.append(hit_tables.lua(port_manifest, HOST, container=held))
        assert f"brain_id = 0x{content_id:08X}," in texts[-1]
    assert len({without, *texts}) == 3


def test_a_port_without_tables_still_has_a_module(make):
    text = hit_tables.lua(make(), None)
    assert "return {" in text and "block" not in text.split("return {")[1]


def test_refused(make):
    with pytest.raises(ManifestError, match="no hurtbox"):
        hit_tables.plan(make(), HOST)
    port_manifest = with_attacks(make())
    with pytest.raises(ManifestError, match="attack table is unknown"):
        hit_tables.plan(port_manifest, hit_tables.Host(75, HURT))
    port_manifest.hitboxes.append(Hitbox(1, 1.0, 56))
    with pytest.raises(ManifestError, match="0..55"):
        hit_tables.plan(port_manifest, HOST)
    port_manifest.hitboxes.pop()
    port_manifest.attacks.append(Attack(107, power=1))
    with pytest.raises(ManifestError, match="107 record"):
        hit_tables.plan(port_manifest, HOST)
    with pytest.raises(ManifestError, match="the set host em75 walks is unknown"):
        hit_tables.plan(with_hurtboxes(make()), hit_tables.Host(75))
    with pytest.raises(ManifestError, match="intel"):
        hit_tables.plan(with_hurtboxes(make()), None)
    free = 256 - len(RECORDS)
    hit_tables.plan(make(), HOST, brought=hit_tables.Brought((b"r" * RECORD,) * free))
    with pytest.raises(ManifestError, match="257 attack records, an attack id is a byte"):
        hit_tables.plan(make(), HOST, brought=hit_tables.Brought((b"r" * RECORD,) * (free + 1)))


def test_problems_lists_every_one(make):
    port_manifest = make()
    port_manifest.hurtboxes = [Hurtbox(bone=1, radius=1.0)] * (MAX_SET + 1)
    port_manifest.hitboxes = [Hitbox(9, 1.0, 56), *[Hitbox(9, 1.0, 19)] * (MAX_SET + 1)]
    port_manifest.attacks = [Attack(1, volume=60), Attack(107, power=1)]
    found = hit_tables.problems(port_manifest, HOST)
    assert [(problem.code, problem.path) for problem in found] == [
        ("HURTBOX_OVER_CAPACITY", ("hurtbox", MAX_SET)),
        ("HITBOX_OVER_CAPACITY", ("set", 19)),
        ("HITBOX_SET_UNKNOWN", ("set", 56)),
        ("ATTACK_VOLUME_UNKNOWN", ("attack", 0)),
        ("ATTACK_RECORD_UNKNOWN", ("attack", 1)),
    ]
    with pytest.raises(ManifestError, match="hurtboxes: "):
        hit_tables.check(port_manifest, HOST)


def test_problems_of_a_host_little_is_known_of(make):
    port_manifest = with_attacks(make())
    assert [problem.code for problem in hit_tables.problems(port_manifest, None)] == [
        "ATTACK_TABLE_UNKNOWN",
        "HURTBOX_SET_UNKNOWN",
    ]
    port_manifest = make()
    port_manifest.hitzones = [manifest.HitzoneState("a", [HITZONE_ROW])]
    found = hit_tables.problems(port_manifest, hit_tables.Host(75, HURT))
    assert [problem.code for problem in found] == ["HITZONE_GRID_UNKNOWN"]


def test_a_set_holds_what_the_engine_walks(make):
    port_manifest = make()
    port_manifest.hitboxes = [Hitbox(9, 1.0, 19)] * MAX_SET
    hit_tables.plan(port_manifest, HOST)
    port_manifest.hitboxes.append(Hitbox(9, 1.0, 19))
    with pytest.raises(ManifestError, match=f"set 19: {MAX_SET + 1} volumes"):
        hit_tables.plan(port_manifest, HOST)


def test_a_sets_number_is_a_byte(make):
    free = 256 - hit_tables.SETS
    block = hit_tables.plan(make(), HOST, brought=hit_tables.Brought(sets=((),) * free))
    assert "attacks" in block.tables
    with pytest.raises(ManifestError, match="257 volume sets, a set's number is a byte"):
        hit_tables.plan(make(), HOST, brought=hit_tables.Brought(sets=((),) * (free + 1)))


def test_donor_sets_need_the_hosts_56(make):
    sets = frozenset(range(8))
    assert HOST.attacks is not None
    fewer = replace(HOST, attacks=replace(HOST.attacks, sets=sets))
    brought = hit_tables.Brought(sets=((b"v" * REC,),))
    with pytest.raises(ManifestError, match="has 8 volume sets, the framework copies 56"):
        hit_tables.plan(make(), fewer, brought=brought)


def test_a_block_fits_a_reserve(make):
    sets = ((b"v" * REC,) * 60,) * 8
    with pytest.raises(ManifestError, match="mhfu.reserve holds"):
        hit_tables.plan(make(), HOST, brought=hit_tables.Brought(sets=sets))


def test_the_word_behind_the_table_holds_its_own_bytes():
    port_manifest = manifest.loads(manifest_head(name="t", species=1, model=5248))
    assert LINKED.attacks is not None
    first = bytes(range(len(RECORDS[0])))
    host = replace(LINKED, attacks=replace(LINKED.attacks, records=(first, *RECORDS[1:])))
    brought = hit_tables.Brought((RECORDS[0],), ((b"\2" * REC,),))
    block = hit_tables.plan(port_manifest, host, brought=brought)
    assert block.links[-1].holds == first[:4]


def test_a_set_more_or_less_moves_no_records(make):
    def records(sets: int) -> int:
        block = hit_tables.plan(make(), HOST, brought=hit_tables.Brought(sets=((),) * sets))
        return next(at for at, name in block.names.items() if name == "attack records")

    assert records(0) == records(1) == records(hit_tables.SETS)
    assert records(hit_tables.SETS + 1) == records(1) + 4


def test_a_linked_port_without_attacks_leaves_the_hosts_records():
    port_manifest = manifest.loads(manifest_head(name="t", species=1, model=5248))
    port_manifest.hurtboxes = [Hurtbox(2, 1.0, 1, 3)]
    block = hit_tables.plan(port_manifest, LINKED)
    assert "attacks" not in block.tables
    assert [link.what for link in block.links] == ["hurtboxes"]


def test_two_ports_laid_out_alike_have_their_own_keys():
    def key(name: str) -> bytes:
        port_manifest = manifest.loads(manifest_head(name=name, model=5248))
        port_manifest.hurtboxes = [Hurtbox(2, 1.0, 1, 3)]
        return hit_tables.plan(port_manifest, HOST).key

    keys = [key("one"), key("two")]
    assert keys[0] != keys[1]


def test_blocks_laid_out_differently_have_their_own_keys(make):
    def planned(rows: int) -> hit_tables.Block:
        host = replace(HOST, actions=(b"\1" * 8,) * rows)
        return hit_tables.plan(
            make(),
            host,
            brought=hit_tables.Brought(grids=(b"\3" * 70,), actions=(b"\3" * 8,) * rows),
        )

    one, two = planned(1), planned(2)
    assert set(one.tables) == set(two.tables) and one.tables != two.tables
    assert one.key != two.key


def test_content_id(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    ids = [hit_tables.content_id(port_manifest)]
    port_manifest.hurtboxes[0].radius = 2.0
    ids.append(hit_tables.content_id(port_manifest))
    port_manifest.attacks[0] = Attack(6, power=41)
    ids.append(hit_tables.content_id(port_manifest))
    port_manifest.hitboxes[0] = Hitbox(13, 170.0, 2)
    ids.append(hit_tables.content_id(port_manifest))
    port_manifest.hitboxes[0].label = "renamed"
    ids.append(hit_tables.content_id(port_manifest))
    assert len(set(ids)) == 4 and all(len(content_id) == 8 for content_id in ids)
    port_manifest.attacks[0] = Attack(6, power=41, kind=2)
    second_manifest = hit_tables.content_id(port_manifest)
    port_manifest.attacks[0] = Attack(6, power=41, active=9)
    assert len({ids[2], second_manifest, hit_tables.content_id(port_manifest)}) == 3


def test_what_a_record_is_called_is_not_in_the_id(make):
    brought = donated(56)
    named = [
        hit_tables.content_id(make(), replace(brought, labels=labels)) for labels in ((), ("a",))
    ]
    assert named[0] == named[1] != hit_tables.content_id(make(), donated(57))


def test_the_donors_grids_or_the_ports(make):
    port_manifest = with_hurtboxes(make())
    hit_tables.plan(port_manifest, HOST, brought=donated(56))
    with pytest.raises(ManifestError, match="the donor's damage grids replace its own"):
        hit_tables.plan(port_manifest, HOST, brought=hit_tables.Brought(grids=(b"g" * 70,)))
