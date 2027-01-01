# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mhfu import steering
from mhfu.em.moveset import Walker
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu.mips import Code
from mhfu.testing import overlay_image
from mhfu_port import p3files, p3hits, p3motion, p3moveset, p3seek
from mhfu_port.manifest import Source
from mhfu_port.p3hits import Hit, Hits, Launch, Length, Record, Walk, window
from modkit_testing import mips as asm

BASE = 0x0010_0000
LEAVE = next(iter(p3moveset.END))
UNKNOWN = 0x0020_0000  # a call the walk knows nothing about
STACK = asm.addiu("sp", "sp", -0x10)


class Asm:
    """Words with labels; a branch names its label."""

    def __init__(self) -> None:
        self.words: list[int | Callable[[dict[str, int], int], int]] = []
        self.labels: dict[str, int] = {}

    def label(self, name: str) -> None:
        self.labels[name] = BASE + 4 * len(self.words)

    def __call__(self, *items: int | Callable[[dict[str, int], int], int]) -> None:
        self.words += items

    def branch(self, kind: str, rs: str, rt: str, label: str) -> None:
        emit_branch = {"beq": asm.beq, "bne": asm.bne}[kind]
        self.words += [lambda labels, address: emit_branch(rs, rt, labels[label], address), asm.NOP]

    def jump(self, label: str) -> None:
        self.words += [lambda labels, address: asm.j(labels[label]), asm.NOP]

    def call(self, target: int) -> None:
        self.words += [asm.jal(target), asm.NOP]

    def float_branch(self, kind: str, label: str) -> None:
        """A branch on the float compare just made."""
        emit_branch = {"t": asm.bc1t, "f": asm.bc1f}[kind]
        self.words += [lambda labels, address: emit_branch(labels[label], address), asm.NOP]

    def load_float(self, freg: int, label: str) -> None:
        """`freg` from the float at `label`, by the pool's lui and lwc1 pair."""
        self.words += [
            lambda labels, address: asm.lui("v0", asm.hi(labels[label])),
            lambda labels, address: asm.lwc1(freg, asm.lo(labels[label]), "v0"),
        ]

    def code(self) -> Code:
        done = [
            word(self.labels, BASE + 4 * index) if callable(word) else word
            for index, word in enumerate(self.words)
        ]
        blob = struct.pack(f"<{len(done)}I", *done)
        return Code(Image(blob, BASE), range(BASE, BASE + len(blob)))


def spawn(assembler: Asm, slot: int, record: int) -> None:
    assembler(
        asm.addu("a0", "s0", "zero"), asm.li("a1", slot), asm.li("a2", record), asm.li("a3", 0)
    )
    assembler.call(p3moveset.ATTACK)


def play(assembler: Asm, clip: int, blend: int = 4) -> None:
    assembler(
        asm.addu("a0", "s0", "zero"), asm.li("a1", clip), asm.li("a2", blend), asm.li("a3", 0)
    )
    assembler.call(p3moveset.EXECUTOR)


def gate(assembler: Asm, mode: int, low: int, high: int = 0) -> None:
    """A cursor gate on frames lo and hi, whose answer is left in v0."""
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", mode))
    assembler(asm.lui("at", low), asm.mtc1("at", 12), asm.lui("at", high), asm.mtc1("at", 13))
    assembler.call(p3hits.CURSOR_GATES[0])


F0, F40, F60 = 0, 0x4220, 0x4270
"""The high halves of 0.0, 40.0 and 60.0 as floats."""


def species(
    phase_one: Callable[[Asm], None],
    phase_zero: Callable[[Asm], None],
    pool: Mapping[str, float] | None = None,
) -> Code:
    """A tick that runs `phase_zero`, then `phase_one` until it returns or ends the pair; `pool`
    are floats the code can load by label."""
    assembler = Asm()
    assembler(STACK, asm.sw("s0", 4, "sp"), asm.sw("ra", 8, "sp"), asm.addu("s0", "a0", "zero"))
    assembler(asm.lbu("v1", p3hits.PHASE, "s0"))
    assembler.branch("beq", "v1", "zero", "phase0")
    assembler(asm.li("v0", 1))
    assembler.branch("beq", "v1", "v0", "phase1")
    assembler.label("done")
    assembler(
        asm.lw("ra", 8, "sp"), asm.lw("s0", 4, "sp"), asm.addiu("sp", "sp", 0x10), asm.RET, asm.NOP
    )
    assembler.label("phase0")
    phase_zero(assembler)
    assembler(asm.li("v0", 1), asm.sb("v0", p3hits.PHASE, "s0"))
    assembler.jump("done")
    assembler.label("phase1")
    phase_one(assembler)
    assembler.jump("done")
    for name, value in (pool or {}).items():
        assembler.label(name)
        assembler(struct.unpack("<I", struct.pack("<f", value))[0])
    return assembler.code()


def first_phase(assembler: Asm) -> None:
    play(assembler, 61)
    spawn(assembler, 0, 5)


def straight(assembler: Asm) -> None:
    """A window turn, an attack at a crossing, and the pair's end with the clip's."""
    gate(assembler, 3, F0, F40)
    assembler.branch("beq", "v0", "zero", "no_turn")
    assembler(asm.li("a1", 100), asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.TURN)
    assembler.label("no_turn")
    gate(assembler, 0, F60)
    assembler.branch("beq", "v0", "zero", "no_spawn")
    spawn(assembler, 1, 6)
    assembler.label("no_spawn")
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.CLIP_ENDED)
    assembler.branch("beq", "v0", "zero", "done")
    assembler.call(LEAVE)


RECORDS = tuple(
    Record(index, start, length, 40, 2, 0, 0)
    for index, (start, length) in enumerate(
        [(0, 0), (0, 5), (0, 5), (0, 5), (0, 5), (20, 30), (0, 10)]
    )
)
HITS = Hits(RECORDS, ())
LENGTHS = {61: Length(100.0)}


def walk(code: Code, lengths=LENGTHS, translator=None, hits=HITS, **options) -> Walk:
    tick = BASE
    moveset = SimpleNamespace(
        code=code,
        ovl=None,
        vtable=None,
        tick_entry=tick,
        translator=translator or {},
        facts={},
    )
    return Walk(moveset, hits, lengths, **options)  # type: ignore[arg-type]


def pair() -> p3moveset.Pair:
    return p3moveset.Pair(0, 0, BASE, (), False, "move", (), (), frozenset(), ())


@pytest.mark.parametrize(
    ("into", "dispatched"), [({(1, 17)}, (1, 17)), ({(0, 0), (1, 17)}, (0, 0)), (None, (0, 0))]
)
def test_a_rewrite_only_some_state_makes_is_not_the_rule(into, dispatched):
    code = species(lambda assembler: play(assembler, 61), lambda assembler: play(assembler, 61))
    walker = walk(code, translator=into and {(0, 0): into})
    assert walker.dispatched((0, 0)) == dispatched


def test_window():
    record = Record(0, 20, 30, 40, 2, 0, 0)
    assert (
        window(record, 0) == (20, 50)
        and window(record, 30) == (30, 50)
        and window(record, 50) is None
    )
    assert window(record, 0, p3hits.FLAG_REFRESH) == (20, None)
    now = Record(0, 0, 10, 40, 2, 0, 0)
    assert window(now, 24.0) == (24.0, 34.0)


def test_a_record():
    raw = bytes.fromhex("1400 1e00 2800 02 50 c0 07 4010 04000100 5a 03 ff ff 14") + bytes(7)
    assert Record.read(4, raw) == Record(
        4, 20, 30, 40, 2, 7, 3, 0x50, 0xC0, 0x1040, 0x10004, 90, 20
    )


def test_hit_block():
    load, blob_address = 0x0030_0000, 0x0030_0050
    descriptor, hits, records, sets, volumes = (
        blob_address,
        blob_address + 0xA8,
        blob_address + 0x110,
        blob_address + 0x110 + 2 * 28,
        0,
    )
    sets_table = sets
    volumes = sets_table + 8
    blob = bytearray(0x400)
    struct.pack_into("<I", blob, descriptor - blob_address + p3hits.DESCRIPTOR_HITS, hits)
    struct.pack_into("<f", blob, descriptor - blob_address + p3hits.DESCRIPTOR_SIZE, 1.1)
    struct.pack_into("<II", blob, hits - blob_address + p3hits.HIT_SETS, sets_table, records)
    struct.pack_into("<I", blob, hits - blob_address + p3hits.HIT_BANDS, volumes)
    struct.pack_into("<hhhB", blob, records - blob_address, 20, 30, 40, 2)
    struct.pack_into("<hhhB", blob, records - blob_address + 28, -1, 10, 20, 1)
    struct.pack_into("<I", blob, sets_table - blob_address, volumes)
    one = struct.pack("<HhHxxI4f3f", 9, -1, 1, 0, 150.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    blob[volumes - blob_address : volumes - blob_address + len(one)] = one
    struct.pack_into("<H", blob, volumes - blob_address + p3hits.VOLUME_SIZE, 0xFFFF)
    ovl = overlay_image("em000.ovl", bytes(0x10), bytes(blob), load=load)
    got = Hits.read(ovl, descriptor)
    assert got.records[:2] == (
        Record(0, 20, 30, 40, 2, 0, 0),
        Record(1, -1, 10, 20, 1, 0, 0),
    )
    assert got.volumes(0)[0] == p3hits.Volume(9, -1, "capsule", 0, 150.0, (1, 2, 3), (4, 5, 6))
    assert got.volumes(0)[1:] == () and got.volumes(99) == ()
    assert (got.size, got.bands) == (1.1, volumes)
    with pytest.raises(ValueError, match="no hit block"):
        Hits.read(ovl, descriptor + 4)


def test_straight_pair():
    plan = walk(species(straight, first_phase)).plan(pair())
    assert plan.complete and plan.leaves == p3moveset.END[LEAVE] and not plan.alternatives
    (step,) = plan.steps
    # two AI frames blending in, 51 until the cursor is past frame 100
    assert (step.clip, step.start, step.ended, step.ticks) == (61, 0, "clip", 53)
    assert step.hits == (Hit(0, 5, 0, 20, 50), Hit(1, 6, 0, 60, 70))
    assert [(turn.rate, turn.window) for turn in step.turns] == [(100, (0, 40))]
    assert step.stop is None  # the clip ended it


def test_a_step_stops_at_the_frame_its_gate_crossed():
    def second(assembler: Asm) -> None:
        gate(assembler, 0, F60)
        assembler.branch("beq", "v0", "zero", "done")
        play(assembler, 62)
        assembler.call(LEAVE)

    plan = walk(
        species(second, lambda assembler: play(assembler, 61)),
        {61: Length(100.0), 62: Length(40.0)},
    ).plan(pair())
    first, last = plan.steps
    assert (first.clip, first.ended, first.ticks, first.stop) == (61, "cursor", 32, 60.0)
    assert (last.clip, last.ended, last.stop) == (62, "pair", None)


def test_a_step_stops_at_the_end_of_the_window_it_left():
    def second(assembler: Asm) -> None:
        gate(assembler, 7, F0, F40)  # true while the clip stands as well
        assembler.branch("bne", "v0", "zero", "done")
        play(assembler, 62)
        assembler.call(LEAVE)

    plan = walk(
        species(second, lambda assembler: play(assembler, 61)),
        {61: Length(100.0), 62: Length(40.0)},
    ).plan(pair())
    assert [(step.ended, step.ticks, step.stop) for step in plan.steps] == [
        ("cursor", 24, 40.0),
        ("pair", 1, None),
    ]


def test_a_step_ended_on_its_first_tick_has_no_frame_to_stop_on():
    def second(assembler: Asm) -> None:
        gate(
            assembler, 1, F0
        )  # already true on the first tick: nothing changed since a tick before
        play(assembler, 62)
        assembler.call(LEAVE)

    plan = walk(
        species(second, lambda assembler: play(assembler, 61)),
        {61: Length(100.0), 62: Length(40.0)},
    ).plan(pair())
    assert [(step.ended, step.ticks, step.stop) for step in plan.steps] == [
        ("cursor", 1, None),
        ("pair", 1, None),
    ]


def test_a_branch_the_walk_cannot_decide_is_taken_for_the_attack():
    def first(assembler: Asm) -> None:
        play(assembler, 61)
        assembler(asm.lbu("v0", 0x2000, "s0"))
        assembler.branch("bne", "v0", "zero", "attack")
        assembler.jump("rest")
        assembler.label("attack")
        spawn(assembler, 0, 5)
        assembler.label("rest")

    def second(assembler: Asm) -> None:
        assembler.call(LEAVE)

    plan = walk(species(second, first)).plan(pair())
    (step,) = plan.steps
    assert [hit.record for hit in step.hits] == [5]
    assert [note.code for note in plan.notes] == ["branch"] and "is taken" in plan.notes[0].text


def test_a_wait_on_something_unknown_lasts_until_the_clip_ends():
    def second(assembler: Asm) -> None:
        gate(assembler, 0, F60)
        assembler.branch("beq", "v0", "zero", "ask")
        spawn(assembler, 0, 6)
        assembler.label("ask")
        assembler.call(UNKNOWN)
        assembler.branch("beq", "v0", "zero", "done")
        assembler.call(LEAVE)

    plan = walk(species(second, lambda assembler: play(assembler, 61))).plan(pair())
    (step,) = plan.steps
    assert plan.complete and step.ticks == 53 and step.hits == (Hit(0, 6, 0, 60, 70),)
    assert "until the clip ends" in plan.notes[0].text


def walks_of(code: Code, ask: Callable[[Walk], object]) -> int:
    """How many functions `ask` has a walk of `code` interpret."""
    walker = walk(code)
    with patch.object(Walker, "_walk", autospec=True, side_effect=Walker._walk) as walked:
        ask(walker)
    return walked.call_count


def test_the_runs_of_a_pair_walk_the_ai_frames_they_share_once():
    def first(assembler: Asm) -> None:
        for branch in range(10):  # ten the walk cannot decide, tried three ways each
            assembler(asm.lbu("v0", 0x2000 + branch, "s0"))
            assembler.branch("bne", "v0", "zero", f"past{branch}")
            assembler.label(f"past{branch}")
        play(assembler, 61)

    def second(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3motion.VEL_ACC)  # it moves: no AI frame is like the one before
        wait_for_the_clip(assembler)

    one = walks_of(species(second, first), lambda walker: walker.settle(pair()))
    # thirty runs more: a first AI frame for each branch taken, the frames after it shared
    assert walks_of(species(second, first), lambda walker: walker.plan(pair())) < 10 * one


def test_a_walk_runs_a_pair_once():
    walker = walk(species(wait_for_the_clip, sides), SIDES)
    arms = walker.arms(pair())
    with patch.object(Walk, "_run", side_effect=AssertionError("run again")):
        assert walker.arms(pair()) == walker.again().arms(pair()) == arms


def test_a_clip_the_donor_lacks_ends_the_walk():
    plan = walk(species(straight, first_phase), {}).plan(pair())
    assert not plan.complete and plan.steps == () and plan.notes[0].code == "unresolved"


COUNTER, GAUGE = 0xF64, 0xFF4


def kill(assembler: Asm, slot: int) -> None:
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", slot))
    assembler.call(p3hits.KILL)


def enter(assembler: Asm, main: int, sub: int) -> None:
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", main), asm.li("a2", sub))
    assembler.call(p3moveset.ACT_SET)


def carry(assembler: Asm, main: int, sub: int, carried: int, left: int = 0) -> None:
    """Enters the pair, then leaves the byte it hands over, and the blend of an angle `left`."""
    enter(assembler, main, sub)
    assembler(asm.li("v0", carried), asm.sb("v0", p3hits.CARRIED[0], "s0"))
    assembler(asm.li("v0", left), asm.sb("v0", p3hits.LAST_BLEND[0], "s0"))


def spawn_with(assembler: Asm, slot: int, record: int, helper: int, flags: int | None) -> None:
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", slot), asm.li("a2", record))
    if flags is not None:
        assembler(asm.li("a3", flags))
    assembler.call(helper)


def leave(assembler: Asm) -> None:
    assembler.call(LEAVE)


def at_frame_40(then: Callable[[Asm], None]) -> Callable[[Asm], None]:
    """A tick that does `then` once the cursor crosses frame 40, then leaves."""

    def tick(assembler: Asm) -> None:
        gate(assembler, 0, F40)
        assembler.branch("beq", "v0", "zero", "done")
        then(assembler)
        leave(assembler)

    return tick


LEFT = ((0, 9),)
PLAYED_61 = dict(clip=61, blend=4, start=0.0, ended="pair")


def one_step(plan: p3hits.Plan) -> p3hits.Step:
    (step,) = plan.steps
    return step


def plan_of_ticks(phase_zero, phase_one, lengths=LENGTHS, pool=None) -> p3hits.Plan:
    return walk(species(phase_one, phase_zero, pool), lengths).plan(pair())


def spawner(helper: int, flags: int | None) -> Callable[[Asm], None]:
    def first(assembler: Asm) -> None:
        play(assembler, 61)
        spawn_with(assembler, 0, 5, helper, flags)

    return first


def killed_at_40(assembler: Asm) -> None:
    at_frame_40(lambda tick: kill(tick, 0))(assembler)


REFRESH = p3hits.FLAG_REFRESH
SPAWNED = {
    "kill ends the node": (first_phase, killed_at_40, 22, (Hit(0, 5, 0, 20.0, 40.0),)),
    "refreshed until killed": (
        spawner(p3moveset.ATTACK, REFRESH),
        killed_at_40,
        22,
        (Hit(0, 5, REFRESH, 20.0, 40.0),),
    ),
    "refreshed and left": (
        spawner(p3moveset.ATTACK, REFRESH),
        leave,
        1,
        (Hit(0, 5, REFRESH, 20.0, None),),
    ),
    "no flags": (spawner(p3moveset.ATTACK0, None), leave, 1, (Hit(0, 5, 0, 20.0, 50.0),)),
}


@pytest.mark.parametrize("case", SPAWNED)
def test_spawned_hits(case):
    first, tick, ticks, hits = SPAWNED[case]
    step = one_step(plan_of_ticks(first, tick))
    assert (step.ticks, step.hits) == (ticks, hits)


def launch(assembler: Asm, target: int, block: bool = True) -> None:
    """`target` on kind 49 and, on the stack, a launch block: bone 12, 20 up, two angles."""
    assembler(asm.addiu("a1", "sp", -0x40), asm.li("a2", 49), asm.li("a3", 49))
    if block:
        assembler(asm.li("v0", 12), asm.sw("v0", p3hits.LAUNCH_BONE - 0x40, "sp"))
        for axis, word in enumerate((0, 0x41A0, 0)):
            assembler(asm.lui("v0", word))
            assembler(asm.sw("v0", p3hits.LAUNCH_OFFSET + 4 * axis - 0x40, "sp"))
        assembler(asm.li("v0", -0x1000), asm.sh("v0", p3hits.LAUNCH_PITCH - 0x40, "sp"))
        assembler(asm.li("v0", 0x2000), asm.sh("v0", p3hits.LAUNCH_YAW - 0x40, "sp"))
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(target)


def launcher(**fields: object) -> int:
    """The address of the launcher with these `fields`."""
    (found,) = (
        address
        for address, one in p3hits.LAUNCHERS.items()
        if fields.items() <= one._asdict().items()
    )
    return found


FLIES = launcher(object_class=5)
CIRCLES = launcher(object_class=40, kind=p3motion.A3)
STANDS = launcher(object_class=3)
AROUND = launcher(around=p3motion.A1)


@pytest.mark.parametrize(
    ("target", "block", "found"),
    [
        (FLIES, True, Launch(5, 49, 40.0, 12, (0.0, 20.0, 0.0), -0x1000, 0x2000)),
        (FLIES, False, Launch(5, 49, 40.0)),
        (CIRCLES, True, Launch(40, 49, 40.0, yaw=49)),
        (STANDS, True, Launch(3, 49, 40.0)),
    ],
)
def test_a_launch(target, block, found):
    tick = at_frame_40(lambda assembler: launch(assembler, target, block))
    step = one_step(plan_of_ticks(first_phase, tick))
    assert step.launches == (found,) and found.key == f"{found.object_class},49"


def test_a_launch_stands_at_the_monsters_place():
    def tick(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"), asm.addiu("a1", "s0", p3motion.X))
        assembler(asm.li("a2", 13))
        assembler.call(STANDS)

    step = one_step(plan_of_ticks(first_phase, at_frame_40(tick)))
    assert step.launches == (Launch(3, 13, 40.0, yaw=0, distance=0.0),)


def test_a_launch_stands_round_the_monster():
    def tick(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", 0x2000), asm.li("a2", 15))
        assembler(asm.lui("at", 0x44A2), asm.mtc1("at", 12))
        assembler.call(AROUND)

    step = one_step(plan_of_ticks(first_phase, at_frame_40(tick)))
    assert step.launches == (Launch(40, 15, 40.0, yaw=0x2000, distance=1296.0),)


def test_a_heading_is_to_the_yaw_its_frame_ends_at():
    def tick(assembler: Asm) -> None:
        launch(assembler, CIRCLES)
        assembler(asm.lw("v1", 0x74, "s0"), asm.addiu("v1", "v1", 9), asm.sw("v1", 0x74, "s0"))

    (found,) = one_step(plan_of_ticks(first_phase, at_frame_40(tick))).launches
    assert found.yaw == 40


def test_a_launch_goes_by_the_band_the_target_is_in():
    """The kind counts the distances it is not nearer than."""

    def tick(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.BANDS)
        assembler(asm.addu("s1", "v0", "zero"))
        assembler(asm.addiu("a0", "s0", 0x80), asm.addiu("a1", "s0", p3hits.TARGET))
        assembler.call(p3hits.DISTANCE)
        assembler(asm.li("a2", 0), asm.li("v1", 4))
        assembler.label("next")
        assembler(asm.lwc1(1, 0, "s1"), asm.addiu("s1", "s1", 4), asm.c_lt_s(0, 1), asm.NOP)
        assembler.float_branch("t", "sends")
        assembler(asm.addiu("a2", "a2", 1))
        assembler.branch("bne", "a2", "v1", "next")
        assembler.label("sends")
        assembler(asm.addu("a0", "s0", "zero"), asm.addu("a1", "zero", "zero"))
        assembler.call(FLIES)
        leave(assembler)

    pool = {"near": 600.0, "far": 1000.0, "farther": 1600.0, "farthest": 2400.0}
    code = species(tick, first_phase, pool)
    walker = walk(code, hits=Hits(RECORDS, (), bands=code.text.stop - 4 * len(pool)))
    plan = walker.plan(pair())
    assert [launch.kind for launch in one_step(plan).launches] == [1]
    assert [note.text.partition(":")[0] for note in plan.notes if note.code == "launch"] == [
        "it launches 5,2 from 1000 away on",
        "it launches 5,3 from 1600 away on",
        "it launches 5,4 from 2400 away on",
    ]


def test_a_launch_of_a_computed_kind_is_said():
    def tick(assembler: Asm) -> None:
        assembler(asm.lw("a2", 0x700, "s0"), asm.addu("a0", "s0", "zero"))
        assembler.call(FLIES)
        leave(assembler)

    plan = plan_of_ticks(first_phase, tick)
    assert one_step(plan).launches == () and "computed" in plan.notes[0].text


def test_the_way_that_launches_is_the_plan():
    """A branch on what the walk cannot know, one way of which launches."""

    def tick(assembler: Asm) -> None:
        assembler.call(UNKNOWN)
        assembler.branch("beq", "v0", "zero", "launches")
        leave(assembler)
        assembler.jump("done")
        assembler.label("launches")
        launch(assembler, FLIES)
        leave(assembler)

    assert len(one_step(plan_of_ticks(first_phase, tick)).launches) == 1


def test_node_outlives_clip():
    def outlives(assembler: Asm) -> None:
        play(assembler, 61)
        spawn_with(assembler, 0, 5, p3moveset.ATTACK, p3hits.FLAG_OUTLIVES)

    plan = plan_of_ticks(
        outlives,
        at_frame_40(lambda assembler: play(assembler, 62)),
        {61: Length(100.0), 62: Length(40.0)},
    )
    first, second = plan.steps
    assert first.hits == (Hit(0, 5, p3hits.FLAG_OUTLIVES, 20.0, 50.0),) and first.stop == 40.0
    assert second.hits == (Hit(0, 5, p3hits.FLAG_OUTLIVES, 0.0, 12.0, True),)


def test_hand_over_and_carry():
    plan = plan_of_ticks(first_phase, lambda assembler: enter(assembler, 7, 13))
    assert (plan.leaves, plan.complete, plan.carries) == (((7, 13),), True, 0)
    for left, said in ((0, 0), (0xA, p3hits.LEFT)):
        plan = plan_of_ticks(first_phase, partial(carry, main=7, sub=13, carried=0x95, left=left))
        assert (plan.leaves, plan.carries) == (((7, 13),), p3hits.came_from(0x95 | said, 61))
    plan = plan_of_ticks(first_phase, leave)
    assert (plan.leaves, plan.carries) == (LEFT, 0)


def test_motion_noted_once():
    def moves(assembler: Asm) -> None:
        for _ in range(2):
            assembler(asm.addu("a0", "s0", "zero"))
            assembler.call(p3hits.MOTION[0])
        leave(assembler)

    note = p3hits.Note("motion", "the handler moves the monster by code")
    assert plan_of_ticks(first_phase, moves).notes == (note,)


def looks(assembler: Asm, rate: str | None = "slow", until: int = 0) -> None:
    """Turns the neck, at the float labelled `rate`, up to clip frame `until` (its high half)."""
    if until:
        gate(assembler, 3, F0, until)
        assembler.branch("beq", "v0", "zero", "straight")
    if rate is not None:
        assembler.load_float(4, rate)
        assembler(asm.swc1(4, p3hits.LOOK_RATE, "s0"))
    assembler(asm.li("v0", 1), asm.sb("v0", p3hits.LOOK, "s0"))
    if until:
        assembler.label("straight")
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.CLIP_ENDED)
    assembler.branch("beq", "v0", "zero", "done")
    leave(assembler)


@pytest.mark.parametrize(
    ("phase", "rate", "notes"),
    [
        (looks, 0.02, ()),
        (partial(looks, rate=None), p3hits.USUAL_RATE, ()),
        (leave, 0.0, ()),
        (
            partial(looks, until=F40),
            0.02,
            (p3hits.Note("look", "clip 61 looks at the target for a part of it"),),
        ),
    ],
    ids=["at its rate", "at the usual rate", "not at all", "for a part"],
)
def test_a_step_says_how_fast_the_neck_turns(phase, rate, notes):
    plan = walk(species(phase, first_phase, {"slow": 0.02})).plan(pair())
    assert [step.look for step in plan.steps] == [pytest.approx(rate)]
    assert plan.notes == notes


@pytest.mark.parametrize(
    ("first", "note"),
    [
        (lambda assembler: spawn(assembler, 0, 99), "attack record 99 is not in the hit block"),
        (lambda assembler: spawn(assembler, 0, 7), "attack record 7 is not in the hit block"),
    ],
)
def test_spawn_bad_record(first, note):
    plan = plan_of_ticks(lambda assembler: (play(assembler, 61), first(assembler)), leave)
    assert plan.notes == (p3hits.Note("unresolved", note),) and one_step(plan).hits == ()


def test_spawn_before_clip():
    plan = plan_of_ticks(lambda assembler: (spawn(assembler, 0, 5), play(assembler, 61)), leave)
    assert plan.notes[0].code == "unresolved" and "is computed" in plan.notes[0].text
    assert one_step(plan).hits == ()


def play_loaded(assembler: Asm, blend: int = 4, start: int = 0) -> None:
    """A play of the clip id a byte of the entity holds."""
    assembler(
        asm.addu("a0", "s0", "zero"),
        asm.lbu("a1", 0x10, "s0"),
        asm.li("a2", blend),
        asm.li("a3", start),
    )
    assembler.call(p3moveset.EXECUTOR)


def test_computed_clip_ends_walk():
    plan = walk(species(leave, play_loaded)).plan(pair())
    assert not plan.complete and plan.steps == ()
    (note,) = plan.notes
    assert note.code == "unresolved" and note.text.startswith("the clip played at 0x001")
    assert note.text.endswith(" is computed")


def test_play_blend_and_start():
    def played(assembler: Asm) -> None:
        play_loaded(assembler, 7, 20)

    plan = walk(species(leave, played), facts={(0x10, 1): 61}).plan(pair())
    (step,) = plan.steps
    assert (step.clip, step.blend, step.start) == (61, 7, 20.0)


def counts_down(assembler: Asm) -> None:
    """Until a counter the first phase set runs out: one off it and ten on a gauge a frame."""
    assembler(asm.lbu("v0", COUNTER, "s0"))
    assembler.branch("beq", "v0", "zero", "out")
    assembler(asm.addiu("v0", "v0", -1), asm.sb("v0", COUNTER, "s0"))
    assembler(asm.lhu("v1", GAUGE, "s0"), asm.addiu("v1", "v1", 10), asm.sh("v1", GAUGE, "s0"))
    assembler.jump("done")
    assembler.label("out")
    assembler.call(LEAVE)


def sets_counter(assembler: Asm) -> None:
    play(assembler, 61)
    assembler(asm.li("v0", 3), asm.sb("v0", COUNTER, "s0"))


def gauge(got: p3hits.Settled) -> tuple[int | None, int | None]:
    """The counter and the gauge a run left."""
    return got.cells.get((COUNTER, 1)), got.cells.get((GAUGE, 2))


def test_cells_carry_from_frame_to_frame():
    walker = walk(species(counts_down, sets_counter), facts={(GAUGE, 2): 5})
    got = walker.settle(pair())
    assert got.left and gauge(got) == (0, 35) and got.ticks == 4 and not got.undecided
    assert gauge(walker.settle(pair())) == (0, 35)  # each run starts from the facts


def test_a_cell_nothing_stored_is_not_known():
    got = walk(species(counts_down, sets_counter)).settle(pair())
    assert got.left and gauge(got) == (0, None)


def over_three_quarters(assembler: Asm) -> None:
    """Thirty on the gauge above 0.75 of the HP, ten else, then the pair's end."""
    assembler.load_float(0, "limit")
    assembler(asm.c_lt_s(0, 20), asm.NOP)
    assembler.float_branch("t", "big")
    assembler(asm.li("v1", 10))
    assembler.jump("add")
    assembler.label("big")
    assembler(asm.li("v1", 30))
    assembler.label("add")
    assembler(asm.sh("v1", GAUGE, "s0"))
    assembler.call(LEAVE)


def test_the_hp_ratio_answers_a_float_test_against_a_constant():
    code = species(over_three_quarters, lambda assembler: play(assembler, 61), {"limit": 0.75})
    walker = walk(code)
    assert gauge(walker.settle(pair(), 0.9))[1] == 30
    assert gauge(walker.settle(pair(), 0.5))[1] == 10
    assert gauge(walker.settle(pair(), 0.75))[1] == 10  # c.lt.s: 0.75 < 0.75 does not hold
    assert not walker.settle(pair(), 0.9).undecided


def test_without_an_hp_ratio_the_float_test_falls_through():
    code = species(over_three_quarters, lambda assembler: play(assembler, 61), {"limit": 0.75})
    got = walk(code).settle(pair())
    assert gauge(got)[1] == 10 and len(got.undecided) == 1


def test_the_false_branch_of_a_float_test():
    def below(assembler: Asm) -> None:
        assembler.load_float(0, "limit")
        assembler(asm.c_le_s(0, 20), asm.NOP)
        assembler.float_branch("f", "small")
        assembler(asm.li("v1", 30))
        assembler.jump("add")
        assembler.label("small")
        assembler(asm.li("v1", 10))
        assembler.label("add")
        assembler(asm.sh("v1", GAUGE, "s0"))
        assembler.call(LEAVE)

    walker = walk(species(below, lambda assembler: play(assembler, 61), {"limit": 0.75}))
    assert gauge(walker.settle(pair(), 0.75))[1] == 30  # 0.75 <= 0.75 holds
    assert gauge(walker.settle(pair(), 0.6))[1] == 10


def jump(assembler: Asm) -> None:
    """Rises 30 a frame while the cursor is under 4, then falls under a pull of 20 until its height
    is 30 or less: the clip 62 plays and the pair ends."""
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3motion.CURSOR)
    assembler(asm.mov_s(20, 0))
    assembler.load_float(1, "four")
    assembler(asm.c_lt_s(20, 1), asm.NOP)
    assembler.float_branch("f", "fall")
    assembler.load_float(2, "up")
    assembler(asm.swc1(2, 0xB4, "s0"), asm.addu("a0", "s0", "zero"))
    assembler.call(p3motion.VEL_APPLY)
    assembler.jump("done")
    assembler.label("fall")
    assembler.load_float(2, "pull")
    assembler(asm.swc1(2, 0xC4, "s0"), asm.addu("a0", "s0", "zero"))
    assembler.call(p3motion.VEL_ACC)
    assembler(asm.lwc1(3, 0x84, "s0"))
    assembler.load_float(4, "land")
    assembler(asm.c_le_s(3, 4), asm.NOP)
    assembler.float_branch("f", "done")
    play(assembler, 62)
    assembler.call(LEAVE)


JUMP = {"four": 4.0, "up": 30.0, "pull": -20.0, "land": 30.0}


def test_a_jump_lasts_until_the_height_the_motion_model_works_out():
    lengths = {61: Length(100.0), 62: Length(40.0)}
    first, second = (
        walk(species(jump, lambda assembler: play(assembler, 61, 0), JUMP), lengths)
        .plan(pair())
        .steps
    )
    heights = [0, 30, 60, 90, 100, 90, 60]  # drawn at frame 0, 2, ... 12
    assert (first.clip, first.ticks, first.ended) == (61, 7, "cursor")
    assert first.lift == tuple(pytest.approx(value) for value in jump_lift(heights, 15))
    assert first.travel == () and first.lunge is None and not first.spreads
    assert (second.clip, second.lift) == (62, ())  # the height it lands at is the floor's


def leap(assembler: Asm) -> None:
    """Moves by its own sums, no helper asked but whether it has landed: then 62, and the end."""
    assembler(asm.lwc1(1, 0x84, "s0"), asm.lwc1(2, 0xB4, "s0"))
    assembler.load_float(3, "pull")
    assembler(asm.add_s(1, 1, 2), asm.add_s(2, 2, 3))
    assembler(asm.swc1(1, 0x84, "s0"), asm.swc1(2, 0xB4, "s0"), asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.LANDED)
    assembler.branch("beq", "v0", "zero", "done")
    play(assembler, 62)
    assembler.call(LEAVE)


def test_a_jump_the_handler_works_out_itself_lasts_until_it_lands():
    def off(assembler: Asm) -> None:
        play(assembler, 61, 0)
        assembler.load_float(1, "up")
        assembler(asm.swc1(1, 0xB4, "s0"))

    code = species(leap, off, {"up": 60.0, "pull": -20.0})
    first, second = walk(code, {61: Length(100.0), 62: Length(40.0)}).plan(pair()).steps
    assert (first.clip, first.ticks, max(first.lift)) == (61, 7, pytest.approx(120.0))
    assert (second.clip, second.lift) == (62, ())


def jump_lift(heights: list[int], frames: int) -> list[float]:
    """Straight lines through (0, h0), (2, h1), ... held past the last."""
    out = []
    for frame in range(frames):
        height_index = min(frame / 2, len(heights) - 1)
        lower = int(height_index)
        upper = min(lower + 1, len(heights) - 1)
        out.append(heights[lower] + (height_index - lower) * (heights[upper] - heights[lower]))
    return out


SIDES = {61: Length(100.0), 62: Length(100.0)}
"""Two clips of 100 frames: fifty AI frames."""
EIGHT = {61: Length(10.0), 62: Length(10.0)}
"""Two clips of 10 frames: eight AI frames with the two they blend in."""


def wait_for_the_clip(assembler: Asm) -> None:
    """Until the clip ends, then the pair's end."""
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.CLIP_ENDED)
    assembler.branch("beq", "v0", "zero", "done")
    assembler.call(LEAVE)


def sides(assembler: Asm) -> None:
    """Clip 61 where the side rule says left, else 62."""
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.SIDE)
    assembler.branch("beq", "v0", "zero", "right")
    play(assembler, 61)
    assembler.jump("played")
    assembler.label("right")
    play(assembler, 62)
    assembler.label("played")


def bearing_off(assembler: Asm) -> None:
    """The angle of the target off the yaw, a half turn either way, in v1, and its size in v0."""
    assembler(asm.addu("a0", "zero", "zero"), asm.addu("a1", "zero", "zero"))
    assembler.call(p3hits.ANGLE)
    assembler(asm.lw("v1", 0x74, "s0"), asm.subu("v1", "v0", "v1"), asm.seh("v1", "v1"))
    assembler(asm.negu("v0", "v1"), asm.max_("v0", "v1", "v0"), asm.seh("v0", "v0"))


def test_a_handler_that_asks_for_no_bearing_has_one_arm_and_its_plain_plan():
    walker = walk(species(wait_for_the_clip, lambda assembler: play(assembler, 61)))
    (arm,) = walker.arms(pair())
    assert arm.arcs == ((0, 255),) and arm.plan == walker.plan(pair()) and not arm.plan.reads


def test_the_side_rule_gives_a_clip_to_each_half_turn():
    left, right = walk(species(wait_for_the_clip, sides), SIDES).arms(pair())
    assert (left.arcs, right.arcs) == (((0, 127),), ((128, 255),))
    assert [step.clip for step in left.plan.steps] == [61] and [
        step.clip for step in right.plan.steps
    ] == [62]
    assert (left.plan.bearing, right.plan.bearing) == (63 * 256 + 1, 191 * 256 + 1 - 0x10000)
    assert left.plan.reads and right.plan.complete


def test_a_compare_on_the_angle_splits_where_it_is_made_to_a_256th_of_a_turn():
    def quarter(assembler: Asm) -> None:
        bearing_off(assembler)
        assembler(asm.slti("v1", "v0", 0x4000))
        assembler.branch("beq", "v1", "zero", "far")
        play(assembler, 61)
        assembler.jump("played")
        assembler.label("far")
        play(assembler, 62)
        assembler.label("played")

    near, far = walk(species(wait_for_the_clip, quarter), SIDES).arms(pair())
    assert near.arcs == ((0, 63), (192, 255)) and far.arcs == ((64, 191),)
    assert [step.clip for step in near.plan.steps] == [61] and [
        step.clip for step in far.plan.steps
    ] == [62]


def test_a_handler_that_plays_one_clip_at_every_bearing_has_one_arm_and_its_plain_plan():
    def same(assembler: Asm) -> None:
        bearing_off(assembler)
        play(assembler, 61)

    walker = walk(species(wait_for_the_clip, same), SIDES)
    (arm,) = walker.arms(pair())
    assert arm.arcs == ((0, 255),) and arm.plan.reads
    assert arm.plan == walker.plan(pair(), 16 * 256 + 1)  # walked with the target near the facing


def adds_to_the_yaw(assembler: Asm, shift: int | None) -> None:
    """Each tick adds to the yaw: 100 units, or the angle of the target off it, which the first
    tick kept at 0xF40, over 2 to the `shift` (8 ticks: a shift of 3 turns exactly it)."""
    if shift is None:
        assembler(asm.li("v0", 100))
    else:
        assembler(asm.lw("v0", 0xF40, "s0"), asm.sra("v0", "v0", shift))
    assembler(asm.lw("v1", 0x74, "s0"), asm.addu("v1", "v1", "v0"), asm.sw("v1", 0x74, "s0"))
    wait_for_the_clip(assembler)


def keeps_the_angle(assembler: Asm) -> None:
    sides(assembler)
    bearing_off(assembler)
    assembler(asm.sw("v1", 0xF40, "s0"))


def hops(assembler: Asm) -> None:
    """Each tick moves 10 along the bearing the first tick kept at 0xF40."""
    assembler.load_float(2, "ten")
    assembler(asm.swc1(2, 0xB8, "s0"), STACK, asm.lw("v0", 0xF40, "s0"), asm.sw("v0", 4, "sp"))
    assembler(asm.addu("a1", "sp", "zero"), asm.addu("a0", "s0", "zero"))
    assembler.call(p3motion.VEL_APPLY)
    assembler(asm.addiu("sp", "sp", 0x10))
    wait_for_the_clip(assembler)


def keeps(assembler: Asm) -> None:
    assembler(asm.addu("a0", "zero", "zero"), asm.addu("a1", "zero", "zero"))
    assembler.call(p3hits.ANGLE)
    assembler(asm.sw("v0", 0xF40, "s0"))


def keeps_the_bearing(assembler: Asm) -> None:
    play(assembler, 61)
    keeps(assembler)


def test_travel_along_the_bearing_at_the_start_is_one_path_toward_the_target():
    (arm,) = walk(species(hops, keeps_the_bearing, {"ten": 10.0}), EIGHT).arms(pair())
    (told,) = arm.plan.steps
    assert (arm.arcs, told.along) == (((0, 255),), "target")
    x, z = told.travel[-1]
    assert x == pytest.approx(0.0, abs=0.1) and z >= 70.0


def test_a_turn_that_comes_to_the_angle_of_the_target_is_an_aim_turn_on_its_curve():
    left, right = walk(
        species(lambda assembler: adds_to_the_yaw(assembler, 3), keeps_the_angle), EIGHT
    ).arms(pair())
    for arm, size in ((left, 0x7FFF), (right, -0x7FFF)):
        (step,) = arm.plan.steps
        assert step.aim and step.code[-1] == size
        assert list(step.code) == pytest.approx(
            [eighth * size / 8 for eighth in range(9)], abs=2
        )  # what a tick turns shows at the clip frame it draws, the last one's past the clip's end


LEAP = {"near": 400.0, "far": 2200.0, "slow": -700.0, "fast": 1100.0, "zero": 0.0, "last": 8.0}
LEAPT = 0xF50


def leaps(assembler: Asm, anew: bool) -> None:
    """Clip 61, then 62 with a lunge along the bearing at 0xF40, taken `anew` as 62 starts."""
    assembler(asm.lw("v0", LEAPT, "s0"))
    assembler.branch("bne", "v0", "zero", "leaping")
    assembler(asm.addu("a0", "s0", "zero"))
    assembler.call(p3hits.CLIP_ENDED)
    assembler.branch("beq", "v0", "zero", "done")
    play(assembler, 62, 0)
    assembler(asm.li("v0", 1), asm.sw("v0", LEAPT, "s0"))
    if anew:
        keeps(assembler)
    assembler.jump("done")
    assembler.label("leaping")
    names = ("zero", "last", "near", "near", "far", "slow", "fast")
    for register, name in enumerate(names, 12):
        assembler.load_float(register, name)
    assembler(asm.addu("a0", "s0", "zero"), asm.lw("a1", 0xF40, "s0"))
    assembler.call(p3motion.LUNGE)
    wait_for_the_clip(assembler)


@pytest.mark.parametrize("anew", [False, True])
def test_a_lunge_along_the_bearing_of_the_step_before_is_kept(anew: bool):
    def starts(assembler: Asm) -> None:
        assembler(asm.sw("zero", LEAPT, "s0"))
        play(assembler, 61)
        keeps(assembler)

    (arm,) = walk(species(lambda assembler: leaps(assembler, anew), starts, LEAP), EIGHT).arms(
        pair()
    )
    first, second = arm.plan.steps
    assert first.lunge is None and second.lunge is not None
    assert second.lunge.sight == ("start" if anew else "kept")


def test_a_lunge_that_aims_in_each_frame_goes_along_the_bearing_of_now():
    def tick(assembler: Asm) -> None:
        keeps(assembler)
        assembler(asm.li("v0", 1), asm.sw("v0", LEAPT, "s0"))
        leaps(assembler, True)

    (arm,) = walk(species(tick, lambda assembler: play(assembler, 61), LEAP), EIGHT).arms(pair())
    assert arm.plan.steps[0].lunge is not None
    assert arm.plan.steps[0].lunge.sight == "now"


def test_a_speed_by_the_distance_alone_is_a_lunge_ahead():
    """A 25th of the distance each AI frame, straight on, with no look at the bearing."""

    def starts(assembler: Asm) -> None:
        play(assembler, 61)
        assembler(asm.addu("a0", "zero", "zero"), asm.addu("a1", "zero", "zero"))
        assembler.call(p3hits.DISTANCE)
        assembler.load_float(1, "share")
        assembler(asm.mul_s(0, 0, 1), asm.swc1(0, 0xB8, "s0"))

    def tick(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3motion.VEL_APPLY)
        wait_for_the_clip(assembler)

    lengths = {61: Length(30.0)}
    walker = walk(species(tick, starts, {"share": 0.04}), lengths)
    ((step,),) = (arm.plan.steps for arm in walker.arms(pair()))
    assert step.lunge is not None and step.travel == ()
    assert (step.lunge.sight, step.lunge.base, step.lunge.span) == ("ahead", 0.0, 3000.0)
    assert step.lunge.range == pytest.approx(3000.0 * 0.04 * step.ticks)


@pytest.mark.parametrize("looks", [None, 0x4120])
def test_a_lunge_that_looks_again_says_the_clip_frame(looks: int | None):
    """The distance and bearing of its `far` are the target's as the cursor crosses 10.0."""

    def tick(assembler: Asm) -> None:
        if looks is not None:
            gate(assembler, 0, looks)
            assembler.branch("beq", "v0", "zero", "leap")
            sees(assembler)
            assembler.label("leap")
        for register, name in enumerate(("late", "last", "near", "near", "far"), 12):
            assembler.load_float(register, name)
        assembler(asm.lwc1(14, 0xF54, "s0"))
        assembler.load_float(17, "slow")
        assembler.load_float(18, "fast")
        assembler(asm.addu("a0", "s0", "zero"), asm.lw("a1", 0xF40, "s0"))
        assembler.call(p3motion.LUNGE)
        wait_for_the_clip(assembler)

    def sees(assembler: Asm) -> None:
        keeps(assembler)
        assembler(asm.addu("a0", "zero", "zero"), asm.addu("a1", "zero", "zero"))
        assembler.call(p3hits.DISTANCE)
        assembler(asm.swc1(0, 0xF54, "s0"))

    def starts(assembler: Asm) -> None:
        play(assembler, 61)
        sees(assembler)

    pool = LEAP | {"late": 20.0, "last": 40.0}
    (arm,) = walk(species(tick, starts, pool)).arms(pair())
    (step,) = arm.plan.steps
    assert step.lunge is not None and step.lunge.sight == "start"
    assert step.lunge.at == (0 if looks is None else 10.0)


@pytest.mark.parametrize("first", ["travel", "turn"])
def test_travel_before_the_turn_of_its_frame_is_along_the_way_faced(first: str):
    def moves(assembler: Asm) -> None:
        assembler.load_float(2, "ten")
        assembler(asm.swc1(2, 0xB8, "s0"))
        assembler(asm.addu("a1", "zero", "zero"), asm.addu("a0", "s0", "zero"))
        assembler.call(p3motion.VEL_APPLY)

    def turns(assembler: Asm) -> None:
        assembler(asm.li("a1", 0x400), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.TURN)

    def tick(assembler: Asm) -> None:
        for act in (moves, turns) if first == "travel" else (turns, moves):
            act(assembler)
        wait_for_the_clip(assembler)

    step = one_step(plan_of_ticks(lambda assembler: play(assembler, 61), tick, pool={"ten": 10.0}))
    assert step.along == ("faced" if first == "travel" else "facing")
    assert {round(x, 1) for x, _ in step.travel} == {0.0}


@pytest.mark.parametrize(("mode", "still"), [(0, False), (p3hits.STILL, True)])
def test_a_clip_can_blend_in_without_moving_the_monster(mode: int, still: bool):
    def starts(assembler: Asm) -> None:
        assembler(asm.li("t0", mode), asm.li("a3", 0))
        assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", 61), asm.li("a2", 4))
        assembler.call(p3moveset.CLIP_CORE)

    assert one_step(plan_of_ticks(starts, wait_for_the_clip)).still is still


def test_a_pair_can_go_by_the_clip_it_comes_out_of():
    def starts(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CLIP_ID)
        assembler(asm.li("v1", 62))
        assembler.branch("beq", "v0", "v1", "out_of_62")
        play(assembler, 61)
        assembler.jump("played")
        assembler.label("out_of_62")
        play(assembler, 61, 8)
        assembler.label("played")

    walker = walk(species(wait_for_the_clip, starts))
    plans = [walker.plan(pair(), None, p3hits.came_from(0xA5, clip)) for clip in (0, 62)]
    assert [plan.follows for plan in plans] == [True, True]
    assert [one_step(plan).blend for plan in plans] == [4, 8]
    assert not walk(species(wait_for_the_clip, first_phase)).plan(pair()).follows


def test_a_follower_that_is_left_no_angle_adds_none_to_its_own_turn():
    def tick(assembler: Asm) -> None:
        assembler(asm.lwc1(0, p3hits.ANGLE_SHARE, "s0"), asm.trunc_w_s(0, 0), asm.mfc1("v0", 0))
        assembler(asm.lw("v1", 0x74, "s0"), asm.addu("v1", "v1", "v0"), asm.sw("v1", 0x74, "s0"))
        assembler(asm.li("a1", 100), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.TURN)
        wait_for_the_clip(assembler)

    code = species(tick, lambda assembler: play(assembler, 61))
    assert one_step(walk(code).plan(pair(), None, 0xA5)).code == ()


@pytest.mark.parametrize("left", [0, p3hits.LEFT])
def test_the_angle_left_goes_by_a_cell_of_its_own(left: int):
    """Only a blend that is in it as well is seen by the pair handed over to."""

    def starts(assembler: Asm) -> None:
        assembler(asm.lbu("v0", p3hits.LAST_BLEND[0], "s0"))
        assembler.branch("beq", "v0", "zero", "nothing")
        play(assembler, 61, 8)
        assembler.jump("played")
        assembler.label("nothing")
        play(assembler, 61)
        assembler.label("played")

    plan = walk(species(wait_for_the_clip, starts)).plan(pair(), None, 0x95 | left)
    assert one_step(plan).blend == (8 if left else 4)


@pytest.mark.parametrize("edge", [0x2000, 0x4001])
def test_a_follower_slides_from_an_angle_left_on(edge: int):
    """By the world's x and z in each AI frame it blends in, from exactly that size on."""

    def slides(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.BLEND_IN)
        assembler.branch("beq", "v0", "zero", "stays")
        assembler(asm.lw("v0", 0xF40, "s0"), asm.slti("v1", "v0", edge))
        assembler.branch("bne", "v1", "zero", "stays")
        assembler.load_float(2, "ten")
        for cell in (p3motion.X, p3motion.Z):
            assembler(asm.lwc1(1, cell, "s0"), asm.add_s(1, 1, 2), asm.swc1(1, cell, "s0"))
        assembler.label("stays")
        wait_for_the_clip(assembler)

    def starts(assembler: Asm) -> None:
        play(assembler, 61, 8)
        bearing_off(assembler)
        assembler(asm.sw("v0", 0xF40, "s0"))

    walker = walk(species(slides, starts, {"ten": 10.0}))
    assert walker._slides(pair(), 0x95 | p3hits.LEFT) == ((edge, 10.0, 10.0),)


STRIDE = Length(100.0, True, (), 40.0, ((0.0,) * 101, tuple(10.0 * frame for frame in range(101))))
"""A run that starts over at 40, 20 units forward an AI frame."""


@pytest.mark.parametrize(("far", "ticks"), [(150.0, 9), (1100.0, 57)])
def test_the_way_run_from_a_place_kept_is_the_clips_too(far: float, ticks: int):
    """A handler that leaves once its distance to where it began is `far`, past a loop as well;
    how far the target is changes nothing."""

    def starts(assembler: Asm) -> None:
        play(assembler, 61, 0)
        assembler(asm.addiu("v1", "s0", 0x80))
        for offset in (0, 4, 8):
            assembler(asm.lw("v0", offset, "v1"), asm.sw("v0", 0xF90 + offset, "s0"))

    def tick(assembler: Asm) -> None:
        assembler(asm.addiu("a0", "s0", 0x80), asm.addiu("a1", "s0", 0xF90))
        assembler.call(p3hits.DISTANCE)
        assembler.load_float(1, "far")
        assembler(asm.c_lt_s(0, 1), asm.NOP)
        assembler.float_branch("t", "done")
        assembler.call(LEAVE)

    walker = walk(species(tick, starts, {"far": far}), {61: STRIDE})
    for distance in (None, 300.0, 3000.0):
        (step,) = walker._run(pair(), {}, distance=distance).done
        assert step.ticks == ticks


def test_a_step_that_looped_ends_by_its_ticks():
    """It passed the frame its gate crossed in the round before; so did the attack it ends there."""

    def tick(assembler: Asm) -> None:
        gate(assembler, 0, F60)
        assembler.branch("beq", "v0", "zero", "done")
        assembler(asm.lw("v0", 0xF40, "s0"), asm.li("v1", 1), asm.sw("v1", 0xF40, "s0"))
        assembler.branch("beq", "v0", "zero", "done")
        kill(assembler, 0)
        play(assembler, 62)
        leave(assembler)

    def starts(assembler: Asm) -> None:
        assembler(asm.sw("zero", 0xF40, "s0"))
        play(assembler, 61, 0)
        spawn_with(assembler, 0, 5, p3moveset.ATTACK, REFRESH)

    first = walk(species(tick, starts), SIDES | {61: STRIDE}).plan(pair()).steps[0]
    assert (first.ended, first.stop) == ("cursor", None)
    assert first.ticks == 60 / 2 + (100 - 40) / 2 + 1  # the last one takes it back to 40
    assert first.hits == (Hit(0, 5, REFRESH, 20.0, None),)


def test_an_arc_ends_where_a_turn_of_at_least_so_much_starts_to_go_by_the_bearing():
    def keeps_a_quarter_at_least(assembler: Asm) -> None:
        keeps_the_angle(assembler)
        assembler(asm.li("v0", 0x4000), asm.max_("v0", "v1", "v0"), asm.sw("v0", 0xF40, "s0"))

    turns = walk(
        species(lambda assembler: adds_to_the_yaw(assembler, 3), keeps_a_quarter_at_least), EIGHT
    )
    low, high, right = turns.arms(pair())
    assert (low.arcs, high.arcs, right.arcs) == (((0, 63),), ((64, 127),), ((128, 255),))
    (low_step,), (high_step,) = low.plan.steps, high.plan.steps
    assert (low_step.aim, low_step.code[-1]) == (False, 0x4000)
    assert (high_step.aim, high_step.code[-1]) == (True, 0x7FFF)


def test_a_hand_over_that_knows_no_bearing_blends_in_the_same_at_every_angle():
    walker = walk(species(wait_for_the_clip, keeps_the_angle), EIGHT)
    walker.moveset.pairs = {(0, 0): pair()}
    plan = walker.plan(pair())
    assert walker.hand(plan) == ()
    assert walker.hand(replace(plan, carries=0x97)) == (7,) * p3hits.HANDS


def test_what_a_hand_over_carries_is_told_apart_by_its_kind_alone():
    small, large, later = 0x93, 0xD7, 0xA5
    assert [p3hits.carry_kind(one) for one in (small, large, later)] == [1, 1, 2]
    assert p3hits.any_carry(small) == p3hits.any_carry(large) != p3hits.any_carry(later)
    assert p3hits.clip_before(p3hits.came_from(small, 235)) == 235


def test_a_turn_that_is_the_same_at_every_bearing_is_a_curve_that_stands():
    left, right = walk(
        species(lambda assembler: adds_to_the_yaw(assembler, None), sides), EIGHT
    ).arms(pair())
    for arm in (left, right):
        (step,) = arm.plan.steps
        assert not step.aim and step.code[-1] == 800


def test_a_turn_that_goes_by_the_bearing_in_any_other_way_is_left_out_and_said():
    walker = walk(
        species(lambda assembler: adds_to_the_yaw(assembler, 4), keeps_the_angle), EIGHT
    )  # half the angle
    for arm in walker.arms(pair()):
        (step,) = arm.plan.steps
        assert step.code == () and not step.aim
        assert [note.code for note in arm.plan.notes] == ["motion"]
        assert "depends on the bearing" in arm.plan.notes[0].text


def test_an_arm_hands_over_what_its_handler_leaves():
    plan = (
        walk(species(lambda assembler: carry(assembler, 7, 203, 0x93), sides), SIDES)
        .arms(pair())[0]
        .plan
    )
    assert plan.leaves == ((7, 203),) and plan.complete
    assert plan.carries == p3hits.came_from(0x93, plan.steps[-1].clip)


def test_a_clip_blends_in_for_the_frames_it_was_played_with():
    def turns_while_blending(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.BLEND_IN)
        assembler.branch("beq", "v0", "zero", "settled")
        assembler(asm.li("a1", 100), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.TURN)
        assembler.label("settled")
        wait_for_the_clip(assembler)

    plan = walk(species(turns_while_blending, lambda assembler: play(assembler, 61))).plan(pair())
    (step,) = plan.steps
    assert step.blend == 4 and step.turns == (p3hits.Turn(100, (0.0, 1.0), hold="only"),)


def looks_at(assembler: Asm, frame: int, then: Callable[[Asm], None]) -> None:
    """Does `then` if the target is nearer than `limit` as the cursor crosses `frame`."""
    gate(assembler, 0, frame)
    assembler.branch("beq", "v0", "zero", f"past{frame}")
    assembler(asm.addu("a0", "zero", "zero"), asm.addu("a1", "zero", "zero"))
    assembler.call(p3hits.DISTANCE)
    assembler.load_float(1, "limit")
    assembler(asm.c_lt_s(0, 1), asm.NOP)
    assembler.float_branch("f", f"past{frame}")
    then(assembler)
    assembler.jump("done")
    assembler.label(f"past{frame}")


def near_of(tick: Callable[[Asm], None], limit: float = 1000.0) -> p3hits.Near | None:
    """How the target's distance ends the first clip of a pair that plays 61."""
    code = species(tick, lambda assembler: play(assembler, 61), {"limit": limit})
    return walk(code).plan(pair()).steps[0].near


def test_a_plan_is_told_for_a_monster_of_size_one():
    """What the framework scales by a size of 1.25 comes to what the donor's code does."""

    def starts(assembler: Asm) -> None:
        play(assembler, 61)
        assembler.load_float(0, "speed")
        assembler(asm.swc1(0, 0xB8, "s0"))

    def tick(assembler: Asm) -> None:
        looks_at(assembler, F40, leave)
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3motion.VEL_APPLY)
        wait_for_the_clip(assembler)

    walker = walk(species(tick, starts, {"speed": 50.0, "limit": 1000.0}))
    ((one,),) = (arm.plan.steps for arm in walker.arms(pair()))
    walker.hits = replace(walker.hits, size=1.25)
    ((sized,),) = (arm.plan.steps for arm in walker.arms(pair()))
    assert one.travel and one.near == p3hits.Near((40,), 1000)
    assert sized.travel == tuple((x, pytest.approx(z / 1.25, abs=0.01)) for x, z in one.travel)
    assert sized.near == p3hits.Near((40,), 800)


def test_a_clip_can_end_early_at_the_frames_it_finds_the_target_near():
    def tick(assembler: Asm) -> None:
        looks_at(assembler, F40, leave)
        looks_at(assembler, F60, leave)
        wait_for_the_clip(assembler)

    assert near_of(tick) == p3hits.Near((40, 60), 1000)
    assert near_of(tick, 1200.0) == p3hits.Near((40, 60), 1200)


def test_a_near_target_that_ends_the_pair_keeps_the_clips_after_it():
    def tick(assembler: Asm) -> None:
        looks_at(assembler, F40, leave)
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CLIP_ENDED)
        assembler.branch("beq", "v0", "zero", "done")
        play(assembler, 62)
        leave(assembler)

    code = species(tick, lambda assembler: play(assembler, 61), {"limit": 1000.0})
    first, second = walk(code, SIDES).plan(pair()).steps
    assert (first.near, second.near) == (p3hits.Near((40,), 1000, ends=True), None)
    assert (first.ended, second.clip) == ("clip", 62)


def test_a_near_target_that_changes_the_clip_is_no_early_end():
    def tick(assembler: Asm) -> None:
        looks_at(assembler, F40, lambda then: play(then, 62))
        wait_for_the_clip(assembler)

    code = species(tick, lambda assembler: play(assembler, 61), {"limit": 1000.0})
    assert walk(code, SIDES).plan(pair()).steps[0].near is None


def sets_off(assembler: Asm, jumps: bool = False) -> None:
    """Starts a walk to 1000 short of the target, by a call or as the handler's last jump."""
    assembler.load_float(12, "further")
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", 0))
    if jumps:
        assembler(asm.lw("ra", 8, "sp"), asm.lw("s0", 4, "sp"))
        assembler(asm.j(p3seek.WALK), asm.addiu("sp", "sp", 0x10))
    else:
        assembler.call(p3seek.WALK)


def walks_on(assembler: Asm) -> None:
    """An AI frame of the walk; leaves once it is there."""
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", 0), asm.li("a2", 64))
    assembler.call(p3seek.WALK_STEP)
    assembler.branch("beq", "v0", "zero", "done")
    leave(assembler)


def walked(phase_zero: Callable[[Asm], None], phase_one: Callable[[Asm], None]) -> p3hits.Step:
    return one_step(plan_of_ticks(phase_zero, phase_one, pool={"further": -1000.0}))


def test_a_walk_ends_its_clip_wherever_it_is_there():
    def first(assembler: Asm) -> None:
        play(assembler, 61)
        sets_off(assembler)

    step = walked(first, walks_on)
    assert step.near == p3hits.Near((), -1000, covers=True)
    assert [(turn.rate, turn.away) for turn in step.turns] == [(64, False)]


@pytest.mark.parametrize("jumps", [False, True])
def test_a_walk_that_begins_within_its_clip_ends_no_earlier(jumps: bool):
    walking = 0x5E

    def tick(assembler: Asm) -> None:
        assembler(asm.lbu("v0", walking, "s0"))
        assembler.branch("bne", "v0", "zero", "walking")
        gate(assembler, 0, F40)
        assembler.branch("beq", "v0", "zero", "done")
        assembler(asm.li("v0", 1), asm.sb("v0", walking, "s0"))
        sets_off(assembler, jumps)
        assembler.jump("done")
        assembler.label("walking")
        walks_on(assembler)

    def first(assembler: Asm) -> None:
        play(assembler, 61)
        assembler(asm.sb("zero", walking, "s0"))

    assert walked(first, tick).near == p3hits.Near((42,), -1000, covers=True)


@pytest.mark.parametrize(("walks", "further"), [(False, -1000), (True, 0)])
def test_a_walk_goes_on_in_the_next_clip(walks: bool, further: int):
    """How much further it goes counts once."""

    def tick(assembler: Asm) -> None:
        assembler(asm.lbu("v0", COUNTER, "s0"))
        assembler.branch("bne", "v0", "zero", "second")
        if walks:
            assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", 0), asm.li("a2", 64))
            assembler.call(p3seek.WALK_STEP)
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CLIP_ENDED)
        assembler.branch("beq", "v0", "zero", "done")
        play(assembler, 62)
        assembler(asm.li("v0", 1), asm.sb("v0", COUNTER, "s0"))
        assembler.jump("done")
        assembler.label("second")
        walks_on(assembler)

    def first(assembler: Asm) -> None:
        play(assembler, 61)
        assembler(asm.sb("zero", COUNTER, "s0"))
        sets_off(assembler)

    plan = plan_of_ticks(first, tick, SIDES, {"further": -1000.0})
    assert plan.steps[1].near == p3hits.Near((), further, covers=True, keeps=True)


def test_a_turn_at_no_rate_is_none():
    def tick(assembler: Asm) -> None:
        assembler(asm.li("a1", 0), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.TURN)
        wait_for_the_clip(assembler)

    assert one_step(plan_of_ticks(lambda assembler: play(assembler, 61), tick)).turns == ()


@pytest.mark.parametrize(("blend", "plays"), [(0, [62]), (4, [61])])
def test_a_gate_goes_by_the_clip_that_has_just_started(blend: int, plays: list[int]):
    """One that blends in stands still."""

    def first(assembler: Asm) -> None:
        play(assembler, 61, blend)
        gate(assembler, 1, 0x4000)
        assembler.branch("beq", "v0", "zero", "keeps")
        play(assembler, 62)
        assembler.label("keeps")

    plan = plan_of_ticks(first, wait_for_the_clip, SIDES)
    assert [step.clip for step in plan.steps][-1:] == plays


def test_what_a_handler_asks_of_the_next_clip_does_not_end_this_one():
    def tick(assembler: Asm) -> None:
        gate(assembler, 0, F40)
        assembler.branch("beq", "v0", "zero", "done")
        play(assembler, 62)
        gate(assembler, 1, 0x4000)

    plan = plan_of_ticks(lambda assembler: play(assembler, 61), tick, SIDES)
    assert plan.steps[0].stop == 40.0


def test_a_bite_that_holds_nobody_waits_at_its_clips_end():
    """Five more AI frames on the last pose, then on by who it holds."""

    def tick(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CLIP_ENDED)
        assembler.branch("beq", "v0", "zero", "done")
        assembler(asm.lbu("v0", COUNTER, "s0"), asm.addiu("v0", "v0", 1))
        assembler(asm.sb("v0", COUNTER, "s0"), asm.slti("v0", "v0", 6))
        assembler.branch("bne", "v0", "zero", "done")
        assembler(asm.addu("a0", "s0", "zero"), asm.addu("a1", "zero", "zero"))
        assembler.call(p3hits.HOLDS)
        assembler(asm.li("v1", p3hits.NOBODY))
        assembler.branch("beq", "v0", "v1", "nobody")
        enter(assembler, 8, 0)
        assembler.jump("done")
        assembler.label("nobody")
        enter(assembler, 1, 12)

    def starts(assembler: Asm) -> None:
        play(assembler, 61)
        assembler(asm.sb("zero", COUNTER, "s0"))

    plan = walk(species(tick, starts)).plan(pair())
    assert plan.leaves == ((1, 12),) and one_step(plan).waits == 5


def test_a_clip_blends_in_by_the_step_up_to_its_start():
    """Its first step where it starts at 0; for full speed."""
    curve = tuple(float(frame * frame) for frame in range(11))
    length = Length(10.0, ways=((0.0,) * 11, curve))
    assert length.lead(6.0) == (0.0, 36.0 - 16.0)
    assert length.lead(0.0) == length.lead(1.0) == (0.0, 4.0)
    assert length.lead(0.0, 0.5) == (0.0, 1.0 / 0.5)


def test_a_volume_on_the_ground_stands_off_the_ports_root():
    height = tuple(float(frame) for frame in range(11))
    length = Length(10.0, root=((0.0,) * 11, height, (3.0,) * 11))
    assert length.stands(2, 5) == (0.0, 3.0, 3.0)
    assert length.stands(4, 4) == (0.0, 4.0, 3.0)
    assert Length(10.0).stands(0, 5) == (0.0, 0.0, 0.0)


def test_a_follower_counts_its_code_from_the_end_of_a_blend_the_angle_tells():
    def turns(assembler: Asm) -> None:
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.BLEND_IN)
        assembler.branch("bne", "v0", "zero", "still")
        assembler(asm.lw("v1", 0x74, "s0"), asm.addiu("v1", "v1", 100), asm.sw("v1", 0x74, "s0"))
        assembler.label("still")
        wait_for_the_clip(assembler)

    walker = walk(species(turns, lambda assembler: play(assembler, 61)), EIGHT)
    base = walker.plan(pair(), None, 0xA5)
    ((_, told),) = [(arm.arcs, arm.plan) for arm in walker.arms(pair(), base)]
    before, after = one_step(base), one_step(told)
    assert (before.settles, after.settles) == (0, p3hits.NEVER) and before.held == 2
    assert after.code == before.code[before.held :]


BRUTE, BRUTE_MODEL = 23, 5248
ZINOGRE, ZINOGRE_MODEL = 40, 5339


def walker(p3rd: Extracted, monster: int, model: int) -> tuple[Walk, p3moveset.Moveset]:
    walker = Walk.from_monster(p3rd, monster, p3rd.read(p3files.files(Source(model=model)).anim))
    return walker, walker.moveset


@pytest.fixture(scope="module")
def brute(p3rd):
    return walker(p3rd, BRUTE, BRUTE_MODEL)


@pytest.fixture(scope="module")
def zinogre(p3rd):
    return walker(p3rd, ZINOGRE, ZINOGRE_MODEL)


def test_brute_hit_block(brute):
    walker, _ = brute
    assert len(walker.hits.records) == 29 and len(walker.hits.sets) == 18
    assert walker.hits.records[21].start == 135 and walker.hits.records[21].length == 30
    assert [(volume.bone, volume.radius) for volume in walker.hits.volumes(28)] == [(0, 900.0)]


def plan_of(brute, main: int, sub: int) -> p3hits.Plan:
    walker, moveset = brute
    return walker.plan(moveset.pairs[main, sub])


def test_brute_charge(brute):
    plan = plan_of(brute, 7, 13)
    (step,) = plan.steps
    assert (step.clip, step.ended, step.ticks) == (61, "clip", 194)
    assert [(hit.record, hit.flags, hit.frame, hit.end) for hit in step.hits] == [
        (28, 8, 138, 148),
        (21, 16, 135, 165),
    ]
    assert [(turn.rate, turn.window) for turn in step.turns] == [(546, (8, 40))]


def test_brute_leap(brute):
    (step,) = plan_of(brute, 7, 15).steps
    assert [(hit.record, hit.flags, hit.frame, hit.end) for hit in step.hits] == [(22, 0, 75, 100)]
    assert [(turn.rate, turn.window) for turn in step.turns] == [(273, (0, 20))]


def test_brute_rush_takes_the_straight_path(brute):
    plan = plan_of(brute, 7, 14)
    first, second = plan.steps
    assert (first.clip, second.clip) == (59, 60) and plan.alternatives == (
        (65, 59, 60),
        (64, 59, 60),
    )
    assert [(hit.record, hit.frame, hit.end, hit.carried) for hit in first.hits] == [
        (19, 85, None, False),
        (26, 85, None, False),
    ]
    assert [(hit.record, hit.frame, hit.end, hit.carried) for hit in second.hits] == [
        (19, 0, 14, True),
        (26, 0, 14, True),
        (27, 96, 106, False),
        (20, 94, 124, False),
    ]
    assert (first.turns[0].rate, first.turns[0].window) == (364, (48, 140))
    assert {note.code for note in plan.notes} == {"branch", "motion"}


def test_brute_hook_spawns_by_clip(brute):
    (step,) = plan_of(brute, 1, 4).steps  # clip 26: its vt+0x90 hook spawns record 17 at frame 132
    assert (step.clip, step.hits) == (26, (Hit(0, 17, 0, 132, 142),))
    (step,) = plan_of(brute, 1, 1).steps  # clip 25 spawns record 13 twice
    assert [(hit.record, hit.frame, hit.end) for hit in step.hits] == [
        (13, 238, 248),
        (13, 284, 294),
    ]


def test_brute_pairs_without_attacks(brute):
    for key, clips in {
        (1, 15): [63],
        (2, 20): [33],
        (2, 23): [62],
        (2, 19): [32, 107, 108],
    }.items():
        plan = plan_of(brute, *key)
        assert plan.complete and [step.clip for step in plan.steps] == clips
        assert not any(step.hits for step in plan.steps)


def test_zinogre_walks_its_attack_pairs(zinogre):
    walker, moveset = zinogre
    pairs = [pair for pair in moveset.pairs.values() if pair.attacks][:12]
    plans = [walker.plan(pair) for pair in pairs]
    assert all(plan.complete for plan in plans)
    spawned = sum(any(hit for step in plan.steps for hit in step.hits) for plan in plans)
    assert spawned >= len(plans) * 3 // 4


def test_zinogre_throws_its_second_orb_by_the_distance(zinogre):
    walker, moveset = zinogre
    plan = walker.plan(moveset.pairs[7, 87])
    assert [launch.key for launch in plan.steps[-1].launches] == ["40,5"]
    assert [note.text.split()[-5] for note in plan.notes if note.code == "launch"] == [
        "1000",
        "1600",
    ]


@pytest.fixture(scope="module")
def plans(zinogre):
    """The Zinogre's plans by pair, each walked once."""
    walker, moveset = zinogre
    got: dict[tuple[int, int], p3hits.Plan] = {}

    def plan_of(main: int, sub: int) -> p3hits.Plan:
        if (main, sub) not in got:
            got[main, sub] = walker.plan(moveset.pairs[main, sub])
        return got[main, sub]

    return plan_of


def step_of(plan: p3hits.Plan, clip: int) -> p3hits.Step:
    return next(step for step in plan.steps if step.clip == clip)


def test_zinogre_air_roll_lasts_21_frames_and_flies_as_the_donor_does(plans):
    for pair_ in [(7, 22), (7, 112), (7, 201)]:
        roll = step_of(plans(*pair_), 225)
        assert roll.ticks == 21 and roll.travel[0] == (0.0, 0.0)
        assert roll.travel[-1] == pytest.approx((104, 820), rel=0.01)
        assert max(roll.lift) == pytest.approx(644, rel=0.01) and roll.lift[0] == roll.lift[2]
        assert roll.lunge == steering.LungePath((-2.0, 32.0), 400.0, 1800.0, -743.75, 1912.5)
        assert not roll.spreads
    landing = step_of(plans(7, 22), 226)
    assert landing.lift == () and landing.travel == ()  # the floor takes it from there
    assert set(landing.code) == {-0x8000}  # it lands turned round, from its first frame


def test_zinogre_stamp_jump_lasts_10_frames_after_a_wind_up_of_18_or_41(plans):
    for pair_, wind_up in [((7, 21), 18), ((7, 86), 41), ((7, 100), 41)]:
        steps = plans(*pair_).steps
        assert steps[0].clip == 213 and steps[0].ticks == wind_up
        hop = step_of(plans(*pair_), 209)
        assert hop.ticks == 10 and hop.lift[-1] == pytest.approx(299, abs=1)  # it lands from there
        assert hop.travel[-1] == pytest.approx((14, 929), rel=0.01, abs=1)
        assert max(hop.lift) == pytest.approx(300, rel=0.01)


def test_zinogre_runs_that_end_in_a_slide_travel_and_turn_half_way_round(plans):
    first = step_of(plans(7, 35), 229)
    assert first.travel[-1] == pytest.approx((-10, 1046), rel=0.01, abs=0.5)
    assert first.spreads == (p3motion.Spread(-0x8000, (0.0, 60.0)),)
    second = step_of(plans(7, 67), 230)
    assert second.travel[-2] == pytest.approx((71, 1434), rel=0.01, abs=0.5)
    assert (len(first.travel), len(second.travel)) == (78, 55)  # one every AI frame


def test_zinogre_sidesteps_travel_across_their_window_and_turn_with_it(plans):
    for sub, x, total in [(16, -257, -0x8000), (17, 192, 0x8000)]:
        (step,) = plans(2, sub).steps
        assert step.ticks == 106 and step.travel[-1] == (x, -525.0)
        assert step.travel[step.held + 40 // 2 - 1] == (0.0, 0.0)
        assert step.spreads == (p3motion.Spread(total, (40.0, 160.0)),)


def test_zinogre_tumbles_turn_by_the_donors_totals(plans):
    assert step_of(plans(7, 66), 236).spreads == (p3motion.Spread(0x2666, (60.0, 98.0)),)
    assert step_of(plans(7, 66), 236).travel[-1] == (0.0, -116.0)
    roll = step_of(plans(7, 87), 248)
    assert roll.spreads == (p3motion.Spread(-0x4CCD, (26.0, 64.0)),)
    assert roll.travel[-1] == pytest.approx((52, 232), abs=0.5)


@pytest.mark.parametrize(
    ("pair_", "clip", "window", "degrees"),
    [
        ((7, 12), 200, (0.0, 20.0), 30),
        ((7, 12), 257, (10.0, 22.0), 120),
        ((7, 68), 258, (10.0, 22.0), 120),
        ((7, 68), 202, (14.0, 40.0), 360),  # always round to the left
        ((7, 69), 201, (14.0, 40.0), -360),
    ],
)
def test_zinogre_winds_up_onto_the_target_with_the_clips_the_donor_does(
    plans, pair_, clip, window, degrees
):
    (spread,) = step_of(plans(*pair_), clip).spreads
    assert (spread.window, round(spread.degrees), spread.aims) == (window, degrees, True)


@pytest.mark.parametrize(
    ("pair_", "clip", "rate"),
    [
        ((7, 12), 203, 546),
        ((7, 86), 213, 728),
        ((7, 89), 247, 1365),
        ((7, 99), 231, 637),
        ((7, 16), 30, 182),
        ((7, 150), 200, 1001),  # the word at +0x540 reads 2: 5.5 degrees, not 4
        ((7, 17), 253, 1001),
    ],
)
def test_zinogre_turn_rates_are_the_donors_at_clip_speed_one(plans, pair_, clip, rate):
    """`trunc(deg * ent[0xAC4] * 65536 / 360 + 0.5)`, every site resolved."""
    assert step_of(plans(*pair_), clip).turns[0].rate == rate


def test_a_step_without_code_motion_carries_none(plans):
    for step in plans(7, 22).steps[:1]:
        assert (step.travel, step.lift, step.lunge, step.spreads) == ((), (), None, ())


def _angle_code(degrees: float) -> int:
    """Degrees to the left of the facing as the YAW units the walk takes."""
    code = round(degrees / 360 * 0x10000)
    return code - 0x10000 if code >= 0x8000 else code


def arms_of(zinogre, main: int, sub: int) -> tuple[p3hits.Arm, ...]:
    walker, moveset = zinogre
    return walker.arms(moveset.pairs[main, sub])


def test_zinogre_leaps_by_the_target_it_saw(zinogre):
    for arm in arms_of(zinogre, 7, 22):
        roll = steering.LungePath((-2.0, 32.0), 400.0, 1800.0, -743.75, 1912.5, "kept")
        assert step_of(arm.plan, 225).lunge == roll
    for arm in arms_of(zinogre, 7, 99):
        back = step_of(arm.plan, 235).lunge
        assert back is not None and (round(back.base), round(back.range)) == (-848, 848)
        assert back.sight != "kept"


def test_zinogre_turns_in_place_by_the_bearing_of_the_target_with_the_clips_9_8_38_37(zinogre):
    walker, moveset = zinogre
    pair_ = moveset.pairs[2, 26]
    for degrees, clip in [(45, 9), (-45, 8), (150, 38), (-150, 37)]:
        plan = walker.plan(pair_, _angle_code(degrees))
        assert [step.clip for step in plan.steps] == [clip], degrees
    arms = arms_of(zinogre, 2, 26)
    assert [arm.arcs for arm in arms] == [((0, 63),), ((64, 127),), ((128, 191),), ((192, 255),)]
    assert [arm.plan.steps[0].clip for arm in arms] == [9, 38, 37, 8]


def test_zinogre_turns_in_place_turn_exactly_the_angle_along_the_curves_of_90_and_180(zinogre):
    arms = arms_of(zinogre, 2, 26)
    steps = [assembler.plan.steps[0] for assembler in arms]
    assert all(step.aim for step in steps)
    assert [step.code[-1] for step in steps] == [0x4000, 0x7FFF, -0x7FFF, -0x4000]
    assert all(step.turns == () and step.spreads == () for step in steps)


def test_zinogre_wrappers_split_at_85_86_and_170_171_and_hand_over_with_the_blend(zinogre):
    arms = arms_of(zinogre, 7, 23)
    assert [arm.arcs for arm in arms] == [((0, 85),), ((86, 127),), ((128, 170),), ((171, 255),)]
    small, large = (3, 3, 3, 3, 3, 6, 6, 7, 9, 9, 10, 9, 9, 9, 9, 9), (5,) * 11 + (2, 3, 3, 4, 4)
    walker, _ = zinogre
    assert [(arm.plan.steps[0].clip, walker.hand(arm.plan)) for arm in arms] == [
        (9, small),
        (38, large),
        (37, large),
        (8, small),
    ]
    assert all(arm.plan.leaves == ((7, 203),) and not arm.plan.steps[0].aim for arm in arms)
    assert [arm.plan.steps[0].ticks for arm in arms] == [27, 29, 29, 27]  # where it hands over


def test_zinogre_wrappers_of_one_handler_share_their_arms(zinogre):
    first, other = arms_of(zinogre, 7, 23), arms_of(zinogre, 7, 38)
    assert [arm.arcs for arm in first] == [arm.arcs for arm in other]
    assert [arm.plan.steps for arm in first] == [arm.plan.steps for arm in other]
    assert other[0].plan.leaves == ((7, 207),) and first[0].plan.leaves == ((7, 203),)


def test_zinogre_turns_by_the_side_rule_between_two_clips_of_a_fixed_twenty_degrees(zinogre):
    left, right = arms_of(zinogre, 1, 1)
    assert (left.arcs, right.arcs) == (((0, 127),), ((128, 255),))
    assert [side.plan.steps[0].clip for side in (left, right)] == [11, 39]
    assert [side.plan.steps[0].spreads for side in (left, right)] == [
        (p3motion.Spread(0xE39, (0.0, 164.0)),),
        (p3motion.Spread(-0xE39, (0.0, 164.0)),),
    ]
    assert not any(side.plan.steps[0].aim for side in (left, right))


def test_zinogre_handlers_that_ignore_the_bearing_have_one_arm(zinogre):
    for key in [(7, 0), (7, 22), (7, 12)]:
        (arm,) = arms_of(zinogre, *key)
        assert arm.arcs == ((0, 255),)


def test_zinogre_blends_in_for_the_frames_it_plays_a_clip_with(plans):
    for key in [(7, 0), (7, 236)]:
        first = plans(*key).steps[0]
        assert (first.blend, first.held) == (4, 3)
        assert [turn.rate for turn in first.turns] == [1092, 1092, 607]  # as fast as it plays
        assert [turn.hold for turn in first.turns] == ["only", "stands", "stands"]
        assert first.turns[1].window[1] == 24


@pytest.mark.parametrize(("bucket", "bearing"), [(0, 1), (127, 32513), (128, -32767), (255, -255)])
def test_bearing_of_bucket(bucket, bearing):
    assert p3hits._bearing_of(bucket) == bearing


@pytest.mark.parametrize(
    ("span", "angle"),
    [((0, 10), 2816), ((0, 126), 127 * 256), ((200, 255), 14336), ((100, 200), 0x8000)]
    + [((0, 127), 0x8000), ((127, 128), 0x8000), ((128, 200), 0x8000), ((255, 255), 256)],
)
def test_outer_angle(span, angle):
    assert p3hits._outer(span) == angle


def turning_run(bearing: int, *spreads: p3motion.Spread) -> SimpleNamespace:
    """A run at `bearing` of one step on clip 9 that makes `spreads`."""
    return SimpleNamespace(bearing=bearing, off=bearing, done=[nine(*spreads)])


def nine(*spreads: p3motion.Spread) -> p3hits.Step:
    return p3hits.Step(9, 4, 0.0, "clip", 10, (), (), spreads=spreads)


@pytest.mark.parametrize(
    ("totals", "want", "said"),
    [
        ((0x1000, 0x1000), p3motion.Spread(0x1000, (4.0, 9.0)), []),
        ((-0x2000, 0x3000), p3motion.Spread(0x8000, (4.0, 9.0), True), []),
        ((-0x1000, 0x1000), p3motion.Spread(0x1000, (4.0, 9.0), True), []),
        ((0x2000, -0x3000), None, ["clip 9: the total of a turn is not known"]),
    ],
)
def test_a_turn_of_an_unknown_total_is_told_by_the_bearings(totals, want, said):
    runs = [
        turning_run(bearing, p3motion.Spread(total, (4.0, 9.0)))
        for bearing, total in zip((-0x2000, 0x3000), totals, strict=True)
    ]
    plan = p3hits.Plan((7, 12), (nine(p3motion.Spread(None, (4.0, 9.0))),), (), True)
    told = p3hits._spread_by(plan, runs)
    assert told.steps[0].spreads == (() if want is None else (want,))
    assert [note.text for note in told.notes] == said


def test_a_turn_only_some_bearings_make_is_left_out():
    spread = p3motion.Spread(0x1000, (4.0, 9.0))
    plan = p3hits.Plan((7, 12), (nine(spread),), (), True)
    told = p3hits._spread_by(plan, [turning_run(1, spread), turning_run(0x2000)])
    assert told.steps[0].spreads == () and "depends on the bearing" in told.notes[0].text
    assert p3hits._spread_by(plan, []).steps == plan.steps


@pytest.mark.parametrize(
    ("raw", "signed"),
    [(0, 0), (0x7FFF, 32767), (0x8000, -32768), (0xFFFF, -1), (0x10001, 1), (-1, -1)],
)
def test_signed16(raw, signed):
    assert p3motion.signed16(raw) == signed


@pytest.mark.parametrize(
    ("frame", "value"),
    [(-5, 0), (0, 0), (5, 50), (10, 100), (15, 200), (20, 300), (25, 300)],
)
def test_interp(frame, value):
    assert p3hits._interp([0, 10, 20], {0: 0, 10: 100, 20: 300}, frame) == value


def test_code_turn_series():
    assert p3hits._code({}) == ()
    assert p3hits._code({0.0: 0, 10.0: 100}) == (0, 20, 40, 60, 80, 100)
    assert p3hits._code({0.0: 0, 4.0: -40000}) == (0, -20000, -40000)
    assert p3hits._code({0.0: 0, 10.0: p3hits.MIN_CODE - 1}) == ()
    assert p3hits._code({0.0: 0, 2.0: p3hits.MIN_CODE})[-1] == p3hits.MIN_CODE


def test_trace_path():
    trace = {0.0: (0.0, 0.0), 10.0: (10.0, 20.0)}
    assert p3hits._path(trace) == tuple((float(2 * index), float(4 * index)) for index in range(6))
    assert p3hits._path({}) == ()
    still = {0.0: (0.0, 0.0), 10.0: (0.2, 0.3)}
    assert p3hits._path(still) == ()
    nudge = {0.0: (0.0, 0.0), 2.0: (0.0, p3hits.MIN_TRAVEL)}
    assert p3hits._path(nudge) == ((0.0, 0.0), (0.0, 0.5))


def rising(rises: dict[float, float], held: int = 0) -> p3hits._Step:
    step = p3hits._Step(61, 0, 0.0, held=held, aloft=True)
    step.rises = {at: (height,) for at, height in rises.items()}
    return step


def test_height_is_the_one_drawn_at_each_clip_frame():
    rise = {0.0: 0.0, 10.0: 20.0}
    clip = Length(20.0)
    assert p3hits._height(rising(rise), clip, 0) == tuple(2.0 * index for index in range(11))
    assert p3hits._height(rising(rise), clip, 2)[-1] == 20.0
    assert p3hits._height(rising(rise, held=2), clip, 0)[0] == 8.0  # it stood still until then
    assert p3hits._height(rising({}), clip, 0) == ()
    assert p3hits._height(rising(rise), Length(6.0), 0)[-1] == 12.0  # no longer than the clip


def test_height_off_the_floor_holds():
    level = {0.0: 440.0, 10.0: 440.0}
    assert p3hits._height(rising(level), Length(20.0), 0) == (440.0,) * 11
    grounded = replace(rising(level), aloft=False)
    assert p3hits._height(grounded, Length(20.0), 0) == ()
    assert p3hits._height(rising({0.0: 0.0, 10.0: 0.9}), Length(20.0), 0) == ()


@pytest.mark.parametrize(("held", "extra"), [(0, 67.0), (1, -10.0)])
def test_height_adds_what_the_clip_rose_by_before_it_was_drawn(held, extra):
    clip = Length(4.0, heights=(10.0, 40.0, 87.0, 40.0, 10.0))
    level = {2.0 * index: 440.0 for index in range(3 + held)}
    found = p3hits._height(rising(level, held), clip, 0)
    assert found == (440.0 + extra,) * 5


def turns_while_it_plays(window: bool) -> Callable[[Asm], None]:
    """A tick that turns, in the window of frames 0 to 40 or at every tick, until the clip ends."""

    def tick(assembler: Asm) -> None:
        if window:
            gate(assembler, 3, F0, F40)
            assembler.branch("beq", "v0", "zero", "check")
        assembler(asm.li("a1", 100), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.TURN)
        assembler.label("check")
        assembler(asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CLIP_ENDED)
        assembler.branch("beq", "v0", "zero", "done")
        leave(assembler)

    return tick


@pytest.mark.parametrize(
    ("window", "span", "hold"), [(False, (0.0, 102.0), "turns"), (True, (0.0, 40.0), "stands")]
)
def test_same_ticks_one_turn(window, span, hold):
    plan = walk(species(turns_while_it_plays(window), first_clip)).plan(pair())
    (step,) = plan.steps
    assert (step.ended, step.ticks, step.turns) == (
        "clip",
        53,
        (p3hits.Turn(100, span, hold=hold),),
    )


def first_clip(assembler: Asm) -> None:
    play(assembler, 61)


GATE_ANSWERS = [
    # (mode, low, high, cursor, answer): the cursor moves 2 frames an AI frame
    (0, 10, 0, 8.0, True),
    (0, 10, 0, 10.0, False),
    (0, 10, 0, 6.0, False),
    (1, 10, 0, 8.0, True),
    (1, 10, 0, 7.9, False),
    (2, 10, 0, 7.9, True),
    (2, 10, 0, 8.0, False),
    (3, 10, 20, 8.0, True),
    (3, 10, 20, 18.0, True),
    (3, 10, 20, 7.9, False),
    (3, 10, 20, 18.1, False),
    (4, 10, 20, 8.0, False),
    (4, 10, 20, 8.1, True),
    (4, 10, 20, 18.0, True),
    (4, 10, 20, 18.1, False),
    (5, 10, 20, 8.0, True),
    (5, 10, 20, 17.9, True),
    (5, 10, 20, 18.0, False),
    (5, 10, 20, 7.9, False),
    (6, 10, 0, 10.0, True),
    (6, 10, 0, 9.9, False),
    (7, 10, 20, 10.0, True),
    (7, 10, 20, 20.0, True),
    (7, 10, 20, 9.9, False),
    (7, 10, 20, 20.1, False),
    (1, 100, 0, 99.0, True),  # the cursor stops at the clip's end
    (3, 100, 100, 99.0, True),
    (None, 0, 0, 98.1, True),  # the clip ends within the frame
    (None, 0, 0, 98.0, False),  # on its last frame it still plays
]


@pytest.mark.parametrize(("mode", "low", "high", "cursor", "answer"), GATE_ANSWERS)
def test_gate_answer(mode, low, high, cursor, answer):
    asked = p3hits._Query(mode, float(low), float(high))
    assert walk(species(leave, leave))._answer(asked, 61, cursor) is answer


def test_gate_unknown_clip():
    asked = p3hits._Query(1, 10.0, 0.0)
    assert walk(species(leave, leave))._answer(asked, 99, 8.0) is None
    assert walk(species(leave, leave))._answer(asked, None, 8.0) is None
