# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from dataclasses import replace

import pytest
from mhfu import addresses, hitzone
from mhfu.hitzone import HitVolume
from mhfu.memory import Image
from mhfu_port import hit_tables, manifest
from mhfu_port.manifest import Attack, Hitbox, Hurtbox, ManifestError
from mhfu_port.testing import HITZONE_ROW, manifest_head, with_attacks, with_hurtboxes

SETS = {index: (0x7000 + 0x100 * index, 10 if index == 2 else 5) for index in range(56)}
RECORDS = tuple(bytes([index] * addresses.ATTACK_RECORD.step) for index in range(107))
TABLES = hit_tables.AttackTables(0x5000, 0x6000, RECORDS, 0x7800, SETS)
HOST = hit_tables.Host(75, 0x1000, 3, 0x3100, (0x3000, 0x3048), TABLES)
HV = addresses.HIT_VOLUME
REC = HV.step


@pytest.fixture
def make():
    return lambda: manifest.loads(manifest_head(name="t", model=5248))


def record(index, **levers):
    """Where record `index` lies, and the host's bytes with `levers` set."""
    fields = addresses.ATTACK_RECORD
    data = bytearray(RECORDS[index])
    for name, value in levers.items():
        data[getattr(fields, name)] = value
    return 0x6000 + index * fields.step, bytes(data)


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


def test_plan(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    plan = hit_tables.plan(port_manifest, HOST)
    whats = [write.what for write in plan.writes]
    assert whats == [
        "hurtboxes",
        "grid state 0",
        "attack set 2",
        "attack 6",
        "attack 31",
    ]
    hurtboxes_write, grid, second_write, power, vol = plan.writes
    assert (
        hurtboxes_write.address == 0x1000
        and len(hurtboxes_write.data) == 3 * REC
        and hurtboxes_write.data[-REC:] == hitzone.SENTINEL
    )
    field = addresses.SPECIES_TABLE + 75 * addresses.SPECIES.stride
    assert hurtboxes_write.guards == (
        (field + addresses.SPECIES.HURTBOX_SET, (0x1000).to_bytes(4, "little")),
        (0x1000 + 3 * REC, b"\xff\xff"),
    )
    assert grid.address == 0x3000 and grid.data == bytes(HITZONE_ROW) + bytes(60)
    assert grid.guards[1] == (0x3100, (0x3000).to_bytes(4, "little"))
    assert second_write.address == 0x7200 and len(second_write.data) == 4 * REC
    assert second_write.guards == (
        (0x7808, (0x7200).to_bytes(4, "little")),
        (0x7200 + 10 * REC, b"\xff\xff"),
    )
    assert (power.address, power.data) == record(6, POWER=40)
    assert (vol.address, vol.data) == record(31, VOLUME_SET=5)
    assert power.guards == ((0x5000, (0x6000).to_bytes(4, "little")),)
    assert plan.notes == ("grid: 1 state(s), host em75 has 2: 1 written",)


def test_plan_carries_a_spare_record(make):
    port_manifest = make()
    port_manifest.hitboxes = [Hitbox(9, 130.0, 19, offset=[0.0, 1.0, 2.0], label="donor 26")]
    port_manifest.attacks = [Attack(34, power=18, volume=19, kind=2, active=59, label="donor 26")]
    plan = hit_tables.plan(port_manifest, HOST)
    assert [write.what for write in plan.writes] == ["attack set 19", "attack 34"]
    write = plan.writes[1]
    assert (write.address, write.data) == record(34, POWER=18, VOLUME_SET=19, KIND=2, UNKNOWN_01=59)


def test_a_set_runs_on_over_the_unused_ones_behind_it(make):
    port_manifest = make()
    port_manifest.hitboxes = [Hitbox(9, 1.0, 19)] * 4
    near = {index: (0x7000 + 3 * REC * index, 2) for index in range(56)}

    def write(spare, **more):
        tables = replace(TABLES, sets=near, spare=frozenset(spare), **more)
        plan = hit_tables.plan(port_manifest, replace(HOST, attacks=tables))
        return plan.writes[0], plan.notes

    got, notes = write({19, 20})
    assert len(got.data) == 5 * REC and notes == ()
    assert got.guards[1] == (near[20][0] + 2 * REC, b"\xff\xff"), "the last one's own sentinel"
    got, (note,) = write({19})
    assert len(got.data) == 3 * REC and "4 volume(s), the host's set holds 2" in note
    port_manifest.attacks = [Attack(34, volume=20)]
    assert len(write({19, 20})[0].data) == 3 * REC, "a set the port uses is no room"


def test_plan_leaves_out(make):
    port_manifest = with_hurtboxes(make())
    port_manifest.hurtboxes *= 2
    plan = hit_tables.plan(port_manifest, HOST)
    assert len(plan.writes[0].data) == 4 * REC, "three fit, then the sentinel"
    assert "hurtboxes: 4 volume(s), the host's set holds 3" in plan.notes[0]


def test_module(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    text = hit_tables.lua(port_manifest, HOST, source="ports/t.toml")
    assert text.startswith("-- t_hit.lua, GENERATED by mhfu-port from ports/t.toml")
    assert "\nreturn {\n  species = 75,\n" in text
    assert 'what = "hurtboxes", at = 0x00001000, guard = {' in text
    assert '{ 0x00001078, "FFFF" }' in text
    assert '"02000000 00000100 00000000 00001644 00000000 00005C42 00000000 00000000' in text
    assert "-- one big sphere" in text and "-- head" in text and "-- softer" in text
    assert text.count('what = "') == 5
    assert 'notes = { "grid: 1 state(s), host em75 has 2: 1 written" },' in text


def test_module_names_a_guard_once(make):
    text = hit_tables.lua(with_attacks(make()), HOST)
    assert text.count("0x00005000") == 1, "both attack records stand behind the one handle"
    attacks = re.findall(r'what = "attack \d+", at = \w+,( guard)?', text)
    assert attacks == [" guard", ""]


def test_a_port_without_tables_still_has_a_module(make):
    text = hit_tables.lua(make(), None)
    assert "writes = {\n  }," in text, "a module of an older build must not stay in force"


def test_refused(make):
    with pytest.raises(ManifestError, match="no hurtbox"):
        hit_tables.plan(make(), HOST)
    port_manifest = with_attacks(make())
    with pytest.raises(ManifestError, match="attack table addresses are unknown"):
        hit_tables.plan(port_manifest, hit_tables.Host(75))
    port_manifest.hitboxes.append(Hitbox(1, 1.0, 56))
    with pytest.raises(ManifestError, match="0..55"):
        hit_tables.plan(port_manifest, HOST)
    port_manifest.hitboxes.pop()
    port_manifest.attacks.append(Attack(107, power=1))
    with pytest.raises(ManifestError, match="107 record"):
        hit_tables.plan(port_manifest, HOST)
    with pytest.raises(ManifestError, match="hurtboxes but the set host em75 walks"):
        hit_tables.plan(with_hurtboxes(make()), hit_tables.Host(75))
    with pytest.raises(ManifestError, match="intel"):
        hit_tables.plan(with_hurtboxes(make()), None)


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


def behind(sets: int = 1, records: int = 6) -> hit_tables.Host:
    """`HOST` with its records right behind its table of sets, as em01's lie."""
    held = RECORDS[:records]
    return replace(
        HOST, attacks=hit_tables.AttackTables(0x5000, 0x6000 + 4 * sets, held, 0x6000, {0: (7, 1)})
    )


def test_block():
    volume, grid = b"v" * REC, bytes(range(70))
    own = hit_tables.block(hit_tables.Brought((b"r" * 24,), ((volume,),), (grid, grid)), behind())
    at = [(link.what, link.address, link.offset) for link in own.links]
    assert at == [
        ("attack records", 0x5000, 0),
        ("attack set 1", 0x6004, 7 * 24),
        ("grid states", HOST.row + addresses.SPECIES.HITZONE_STATES, 7 * 24 + 2 * REC + 144),
    ]
    assert own.data[: 7 * 24] == b"".join(RECORDS[:6]) + b"r" * 24
    assert own.data[7 * 24 :][: 2 * REC] == volume + hitzone.SENTINEL
    first, second = (int.from_bytes(own.data[offset:][:4], "little") for offset in own.base)
    assert own.data[first : first + 70] == own.data[second : second + 70] == grid
    held = {address for address, _ in own.guards}
    assert held == {0x6004 + 5 * 24, 0x6000, HOST.grid_table}
    assert all(address >= 0x6008 for address in held if address > 0x6000), "no link lands on one"


def test_block_with_action_rows():
    held = tuple(bytes([entry]) * 8 for entry in range(3))
    host = replace(HOST, actions=(0x7000, held))
    own = hit_tables.block(hit_tables.Brought(actions=(b"\3" * 8,)), host)
    assert own.data == b"".join(held) + b"\3" * 8 and own.actions == (0x7000, 0)
    assert own.links == (hit_tables.Link("action rows", addresses.ACTION_LISTS + 4 * 75, 0),)
    assert own.guards == ((0x7010, held[-1]),)
    with pytest.raises(ManifestError, match="action rows are unknown"):
        hit_tables.block(hit_tables.Brought(actions=(b"\3" * 8,)), HOST)


def test_block_needs_room():
    sets = ((b"v" * REC,),) * 31
    with pytest.raises(ManifestError, match="no room"):
        hit_tables.block(hit_tables.Brought(sets=sets), behind())
    with pytest.raises(ManifestError, match="no room"):
        hit_tables.block(hit_tables.Brought(sets=sets[:1]), HOST)
    with pytest.raises(ManifestError, match="an attack id is a byte"):
        hit_tables.block(hit_tables.Brought((b"r" * 24,) * 251), behind())


def test_block_or_tables(make):
    with pytest.raises(ManifestError, match="replace its own"):
        hit_tables.lua(with_attacks(make()), HOST, brought=hit_tables.Brought())
