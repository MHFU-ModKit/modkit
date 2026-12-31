# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Both halves on made-up memory: what they find in it and what they make of a replay's rows."""

import struct
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu import addresses as A
from mhfu.hitzone import MARKER_BONES, SENTINEL_BONE
from mhfu.memory import Image
from mhfu.structs import NO_OWN_MOVE
from mhfu_port import p3hits
from mhfu_port.bench import original, port
from mhfu_port.bench.original import Original
from mhfu_port.bench.port import PLAYING, Port
from mhfu_port.bench.rules import Situation
from mhfu_port.bench.side import ACTIVE, ENDED, NODES, RETURN, Job, flat
from mhfu_port.layout import Layout
from mhfu_port.p3moveset import SPECIES, Stance
from mhfu_port.p3species import GLOBAL_540
from modkit_testing import mips as asm
from ppsspp_debug.snapshot import Commands, Snapshot

FREE = A.RAM.start + 0x190_0000
MONSTER, OTHER, BLOCK, WORLD, VOLUMES, PACK = (FREE + 0x1_0000 * step for step in range(6))
REGISTRY, PLAYER = (int(A.FRAMEWORK_PRX) + offset for offset in (0x100, 0x8_0000))
PLACE = (1000.0, 50.0, -300.0)
STAMP, ANIMATION = 0x1234_5679, b"clips"
JOB = Job((7, 1), Situation(90.0, 700.0), (16, 3), frozenset({3, 4}))
DONOR, HOST = 23, 75


class Memory(Image):
    def __init__(self):
        super().__init__(bytes(len(A.RAM)), A.RAM.start)

    def snapshot(self, folder):
        (folder / "ram.bin").write_bytes(self.data)
        return Snapshot(folder)


@pytest.fixture
def donor():
    memory = Memory()
    memory.write_u32(p3hits.GLOBALS, BLOCK)
    memory.write_u32(BLOCK + original.MONSTERS_ENTITIES, OTHER)
    memory.write_u32(BLOCK + original.MONSTERS_ENTITIES + 8, MONSTER)
    memory.write_u8(MONSTER + SPECIES, DONOR)
    memory.write(MONSTER + original.POSITIONS[1], struct.pack("<3f", *PLACE))
    memory.write(MONSTER + original.SIZE, struct.pack("<f", 1.5))
    memory.write_u32(original.WORLD, WORLD)
    return memory


@pytest.fixture
def host():
    memory = Memory()
    memory.write_u32(int(A.ENTITY_REGISTRY) + 4, MONSTER)
    memory.write_u8(MONSTER + A.ENTITY.SPECIES, HOST)
    memory.write(MONSTER + A.ENTITY.POSITION, struct.pack("<3f", *PLACE))
    memory.write_u32(MONSTER + A.ENTITY.ACTION_TABLE, PACK)
    memory.write(PACK, ANIMATION)
    memory.write_u32(int(A.COLLISION_WORLD_PTR), WORLD)
    memory.write_u32(REGISTRY + A.EM_MOVES.MAGIC, int(A.EM_MOVES_CANARY))
    memory.write_u32(REGISTRY + A.EM_MOVES.TAG_SLOT, NO_OWN_MOVE)
    memory.write_u32(PLAYER + A.MOVE_STATE.MAGIC, int(A.MOVE_STATE_CANARY))
    memory.write_u32(FREE, STAMP)
    return memory


def original_side(memory, folder):
    return Original(memory.snapshot(folder), DONOR, [1, 0], 2)


def port_side(memory, folder):
    placed = Layout({10: 200, 11: 201}, cuts={11: (30, 60)})
    return Port(memory.snapshot(folder), HOST, [1, 0], 2, placed, 1.5)


def posed(rows):
    """Both joints at their own height over the monster's place."""
    rows["joints"][:] = np.eye(4)
    rows["joints"][:, :, 3, :3] = PLACE
    rows["joints"][:, 1, 3, 1] += 200
    return rows


def test_the_monster_is_found(donor, host, tmp_path):
    side = original_side(donor, tmp_path)
    assert (side.entity, side.size, side.place) == (MONSTER, 1.5, PLACE)
    side = port_side(host, tmp_path)
    assert (side.entity, side.place) == (MONSTER, PLACE)
    assert side.tag == REGISTRY + A.EM_MOVES.TAG_SLOT
    assert side.player == PLAYER


def test_a_port_on_its_own_number_is_found_beside_its_host(host, tmp_path):
    own = MONSTER + 0x2000
    host.write_u32(int(A.ENTITY_REGISTRY) + 8, own)
    host.write_u8(own + A.ENTITY.SPECIES, A.OWN_SPECIES)
    host.write(own + A.ENTITY.POSITION, struct.pack("<3f", *PLACE))
    host.write_u32(own + A.ENTITY.ACTION_TABLE, PACK)
    assert port_side(host, tmp_path).entity == own


def test_a_snapshot_without_them_is_refused(donor, host, tmp_path):
    donor.write_u8(MONSTER + SPECIES, 1)
    with pytest.raises(ValueError, match="no MHP3rd monster 23"):
        original_side(donor, tmp_path)
    host.write_u32(REGISTRY + A.EM_MOVES.MAGIC, 0)
    with pytest.raises(ValueError, match="framework is not loaded"):
        port_side(host, tmp_path)
    host.write_u8(MONSTER + A.ENTITY.SPECIES, 1)
    with pytest.raises(ValueError, match="no MHFU monster 75"):
        port_side(host, tmp_path)


def test_a_snapshot_in_an_attack_is_refused(donor, host, tmp_path):
    for memory, side, head, owner in (
        (donor, original_side, original.WORLD_HEAD, original.NODE.fields["owner"][1]),
        (host, port_side, A.COLLISION_WORLD.LIST_HEAD, port.NODE.fields["owner"][1]),
    ):
        memory.write_u32(WORLD + head, BLOCK + 0x800)
        memory.write_u32(BLOCK + 0x800 + owner, OTHER)
        side(memory, tmp_path)
        memory.write_u32(BLOCK + 0x800 + owner, MONSTER)
        with pytest.raises(ValueError, match="is attacking"):
            side(memory, tmp_path)


@pytest.mark.parametrize(("stamp", "clips"), [(STAMP + 2, ANIMATION), (STAMP, b"other")])
def test_another_build_is_refused(host, tmp_path, stamp, clips):
    side = port_side(host, tmp_path)
    side.check(STAMP, ANIMATION)
    with pytest.raises(ValueError, match="another build"):
        side.check(stamp, clips)


def test_the_target_stands_at_its_bearing(donor, tmp_path):
    commands = Commands()
    original_side(donor, tmp_path)._start(commands, JOB)
    left = struct.pack("<3f", PLACE[0] + 700, PLACE[1], PLACE[2])
    written = [line.split() for line in commands.lines if line.startswith("write")]
    target = next(data for _, at, data in written if int(at, 16) == MONSTER + original.TARGET)
    assert struct.unpack("<3f", bytes.fromhex(target)) == pytest.approx(
        struct.unpack("<3f", left), abs=1e-3
    )


@pytest.mark.parametrize("make", [original_side, port_side], ids=["original", "port"])
def test_a_job_starts_where_the_monster_stood(make, donor, host, tmp_path, monkeypatch):
    """The clip a snapshot caught it in still moves it in the first frame."""
    side = make(donor if make is original_side else host, tmp_path)
    sent = []

    def replay(_, commands):
        sent[:] = commands.lines
        return SimpleNamespace(output=bytes(3 * side.row.itemsize))

    monkeypatch.setattr("mhfu_port.bench.side.replay", replay)
    monkeypatch.setattr(side, "_step", lambda commands: commands.lines.append("step"))
    monkeypatch.setattr(side, "_track", lambda rows, _: len(rows))
    assert side.tracks([JOB], 3) == [3]
    place = struct.pack("<3f", *PLACE).hex()
    first = sent.index("step")
    placed = [f"write {MONSTER + offset:x} {place}" for offset in side.positions]
    assert sent[first:] == ["step", *placed, "step", "step"]


def test_the_donor_plays_what_its_brain_begins(donor, tmp_path):
    """Its own script picks nothing on top, and it reads the answers the port was made with."""
    commands = Commands()
    original_side(donor, tmp_path)._ready(commands)
    written = dict(line.split()[1:] for line in commands.lines)
    assert written[f"{original.BRAIN:x}"] == RETURN.hex()
    assert written[f"{BLOCK + p3hits.GLOBAL_WORD:x}"] == struct.pack("<H", GLOBAL_540).hex()


def test_the_donor_stands_as_it_is_told(donor, tmp_path):
    side = original_side(donor, tmp_path)
    side.stance = Stance((0xF50, 1), {1: 0, 0: 7})
    commands = Commands()
    side._start(commands, replace(JOB, situation=replace(JOB.situation, stance=1)))
    assert f"write {MONSTER + 0xF50:x} 07" in commands.lines


def test_the_donor_s_track(donor, tmp_path):
    """Up to where it rests, through every pair it goes on with."""
    side = original_side(donor, tmp_path)
    rows = posed(np.zeros(6, side.row))
    rows["pair"] = [(0, 1), (7, 1), (7, 1), (7, 2), (0, 1), (0, 1)]
    rows["clip"] = [8, 8, 8, 9, 9, 9]
    rows["cursor"] = [0, 0, 2.4, 0, 2, 4]
    got = side._track(rows, JOB)
    assert got.end == 4 and got.clip.tolist() == [8, 8, 8, 9, 9, 9]
    assert got.phase == pytest.approx([0, 0, 2.4, 0, 2, 4])
    assert got.joints[0].tolist() == [[0, 200, 0], [0, 0, 0]]


def test_the_port_s_track(host, tmp_path):
    """It poses where the cursor stood before the frame, or where a move just begun starts."""
    side = port_side(host, tmp_path)
    rows = posed(np.zeros(6, side.row))
    rows["slot"] = [NO_OWN_MOVE, 3, 3, 4, 5, 5]
    rows["state"] = [0, *[PLAYING] * 5]
    rows["input"] = [1000, 1010, 1010, 1011, 1010, 1010]
    rows["phase"] = [50, 0, 2, 2, 8, 10]
    rows["frames"] = [9, 0, 1, 0, 0, 1]
    rows["start"] = [0, 0, 0, 0, 6, 6]
    got = side._track(rows, JOB)
    assert got.end == 3 and got.clip.tolist() == [200, 200, 201, 200, 200]
    assert got.phase.tolist() == [0, 0, 30, 6, 8]  # clip 201 is held from its frame 30 on
    rows["slot"] = 5
    with pytest.raises(ValueError, match=r"does not play \(7, 1\)"):
        side._track(rows, JOB)


def volume_set(memory, *bones):
    volume = A.HIT_VOLUME
    for index, bone in enumerate(bones):
        at = VOLUMES + index * volume.size
        memory.write(at + volume.BONE, struct.pack("<H", bone))
        memory.write(at + volume.RADIUS, struct.pack("<f", 100.0))
    end = VOLUMES + len(bones) * volume.size + volume.BONE
    memory.write(end, struct.pack("<H", SENTINEL_BONE))


def test_only_the_monster_s_active_attacks_hit(host, tmp_path):
    joiner, _, own = MARKER_BONES
    volume_set(host, 1, joiner, own)
    side = port_side(host, tmp_path)
    rows = posed(np.zeros(3, side.row))
    rows["nodes"]["volumes"][:, :3] = VOLUMES
    rows["nodes"]["owner"][:, :3] = [MONSTER, OTHER, MONSTER]
    rows["nodes"]["state"][:, :3] = [[ACTIVE, ACTIVE, 1], [1, ACTIVE, 0], [0, 0, 0]]
    rows["nodes"]["places"][:, 0, 0, :3] = np.array(PLACE) + (0, 0, 40)
    rows["first"], rows["nodes"]["next"][:, :2] = 0x10, [0x20, 0x30]
    got, launches = side._attacks(rows, 1.5, len(rows))
    assert not launches
    assert [len(volumes) for volumes in got] == [2, 0, 0]
    assert got[0].tolist() == [[0, 200, 0, 0, 200, 0, 150], [0, 0, 40, 0, 0, 40, 100]]
    rows["nodes"]["owner"][0, NODES - 1] = OTHER
    with pytest.raises(ValueError, match="more attacks"):
        side._attacks(rows, 1.5, len(rows))


def played(side, *frames):
    """Rows whose list of attacks is, per frame, the given (address, state, place, other place)."""
    rows = posed(np.zeros(len(frames), side.row))
    for row, there in zip(rows, frames, strict=True):
        row["first"] = there[0][0] if there else 0
        for index, (_, state, at, other) in enumerate(there):
            node = row["nodes"][index]
            node["owner"], node["state"], node["volumes"] = MONSTER, state, VOLUMES
            node["next"] = there[index + 1][0] if index + 1 < len(there) else 0
            node["places"][:, :3] = np.array([at, other]) + PLACE
    return rows


@pytest.mark.parametrize("behind", [1, 0])
def test_what_flies_is_a_launch(host, tmp_path, behind):
    """Its other place is its last one or the same; an attack on the monster stands, or its other
    place is a point of the body."""
    volume_set(host, MARKER_BONES[2])
    side = port_side(host, tmp_path)
    way = [(0.0, 100.0, 90.0 * step) for step in range(4)]
    ball = [(0x10, ACTIVE, way[step], way[max(0, step - behind)]) for step in range(4)]
    bite = (0x20, ACTIVE, (5.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    tongue = [(0x30, ACTIVE, (9.0, 0.0, 30.0 * step), (9.0, 0.0, 0.0)) for step in range(4)]
    rows = played(
        side,
        [],
        [(0x10, 1, way[0], way[0])],
        [bite, ball[1], tongue[1]],
        [ball[2], tongue[2]],
        [(0x10, ENDED, way[3], way[3 - behind])],
    )
    hits, [launch] = side._attacks(rows, 1.5, len(rows))
    assert [len(volumes) for volumes in hits] == [0, 0, 2, 1, 0]
    assert launch.start == 1 and launch.path.tolist() == [list(at) for at in way[:3]]
    assert [volumes[0, :3].tolist() for volumes in launch.hits] == [list(at) for at in way[1:3]]


def test_one_that_starts_off_the_bone_is_a_launch_too(host, tmp_path):
    """It waits at the bone for a frame and is then where it starts."""
    volume_set(host, MARKER_BONES[2])
    side = port_side(host, tmp_path)
    way = [(0.0, 350.0, 90.0 * step) for step in range(3)]
    orb = [(0x10, ACTIVE, way[step], way[max(0, step - 1)]) for step in range(3)]
    rows = played(side, [(0x10, 1, (9.0, 40.0, 0.0), (9.0, 40.0, 0.0))], *([one] for one in orb))
    hits, [launch] = side._attacks(rows, 1.5, len(rows))
    assert not any(len(volumes) for volumes in hits)
    assert (launch.start, launch.waits, len(launch.path)) == (0, 1, 4)


def test_the_next_move_s_attacks_are_not_read(host, tmp_path):
    """They can hang on a bone of the host's that the port lacks."""
    volume_set(host, 999)
    side = port_side(host, tmp_path)
    rows = played(side, [], [], [(0x10, ACTIVE, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))])
    hits, launches = side._attacks(rows, 1.5, 2)
    assert not launches and [len(volumes) for volumes in hits] == [0, 0, 0]
    with pytest.raises(IndexError):
        side._attacks(rows, 1.5, 3)


def test_two_in_a_row_are_two(host, tmp_path):
    volume_set(host, MARKER_BONES[2])
    side = port_side(host, tmp_path)
    ball = [(0x10, ACTIVE, (0, 0, 90 * step), (0, 0, 90 * (step - 1))) for step in range(3)]
    rows = played(side, *([one] for one in ball), [], *([one] for one in ball))
    assert [one.start for one in side._attacks(rows, 1.5, len(rows))[1]] == [0, 4]


def test_a_strike_at_the_address_of_the_last_is_its_own(host, tmp_path):
    """MHFU hands it out again at once; both stand where they are."""
    volume_set(host, MARKER_BONES[2])
    side = port_side(host, tmp_path)
    here, there = (990.0, 0.0, 969.0), (590.0, 0.0, -779.0)
    states = [(1, here), (ACTIVE, here), (ENDED, here), (ENDED, there), (1, there), (ACTIVE, there)]
    rows = played(side, *([(0x10, state, place, place)] for state, place in states))
    hits, launches = side._attacks(rows, 1.5, len(rows))
    assert not launches and [len(volumes) for volumes in hits] == [0, 1, 0, 0, 0, 1]


def flat_code(*then):
    [bits] = struct.unpack("<I", struct.pack("<f", 50.5))
    words = [*asm.load_word("t2", bits), *then, asm.RET, asm.NOP]
    return struct.pack(f"<{len(words)}I", *words)


def test_the_host_s_floor_is_flat():
    found = asm.li("v0", 1)
    want = {
        A.GROUND_QUERY: flat_code(asm.sw("t2", 0, "t0"), asm.sw("t2", 0, "t1"), found),
        A.FLOOR_HEIGHT: flat_code(asm.mtc1("t2", 0)),
        A.FLOOR_BELOW: flat_code(asm.sw("t2", 0, "a1"), found),
    }
    assert {at: flat(50.5, *then) for at, then in port.ON_FLOOR.items()} == want


def test_the_donor_s_stage_is_a_flat_floor():
    """Past it is a hit there, of the floor (0) and no wall."""
    end = 4 * 13
    want = flat_code(
        asm.mtc1("t2", 0),
        asm.lwc1(1, 4, "a2"),
        asm.c_le_s(1, 0),
        asm.lw("t0", 0, "a2"),
        asm.bc1f(end, 4 * 4),
        asm.addu("v0", "zero", "zero"),
        asm.lw("t1", 8, "a2"),
        asm.sw("t0", 0, "a3"),
        asm.sw("t2", 4, "a3"),
        asm.sw("t1", 8, "a3"),
        asm.lw("t3", 0, "sp"),
        asm.li("v0", 1),
        asm.sb("zero", 0, "t3"),
    )
    assert flat(50.5, *original.ON_FLOOR) == want
