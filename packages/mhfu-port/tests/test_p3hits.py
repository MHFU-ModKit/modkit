# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from collections.abc import Callable, Mapping
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mhfu.em.moveset import Walker
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu.mips import Code
from mhfu.testing import overlay_image
from mhfu_port import p3hits, p3motion, p3moveset
from mhfu_port.manifest import Source
from mhfu_port.p3hits import Hit, Hits, Length, Record, Walk, window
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


def play(assembler: Asm, clip: int) -> None:
    assembler(asm.addu("a0", "s0", "zero"), asm.li("a1", clip), asm.li("a2", 4), asm.li("a3", 0))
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


def walk(code: Code, lengths=LENGTHS, table_ids=None, **options) -> Walk:
    tick = BASE
    moveset = SimpleNamespace(
        code=code,
        ovl=None,
        vtable=None,
        tick_entry=tick,
        translator={},
        table_ids=table_ids or (lambda site, entry: None),
    )
    return Walk(moveset, HITS, lengths, **options)  # type: ignore[arg-type]


def pair() -> p3moveset.Pair:
    return p3moveset.Pair(0, 0, BASE, (), False, "move", (), (), frozenset(), ())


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
    struct.pack_into("<II", blob, hits - blob_address + p3hits.HIT_SETS, sets_table, records)
    struct.pack_into("<hhhB", blob, records - blob_address, 20, 30, 40, 2)
    blob[records - blob_address + p3hits.RECORD_TAG] = 7
    struct.pack_into("<hhhB", blob, records - blob_address + 28, -1, 10, 20, 1)
    blob[records - blob_address + 28 + p3hits.RECORD_SET] = 0
    struct.pack_into("<I", blob, sets_table - blob_address, volumes)
    one = struct.pack("<HhHxxI4f3f", 9, -1, 1, 0, 150.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    blob[volumes - blob_address : volumes - blob_address + len(one)] = one
    struct.pack_into("<H", blob, volumes - blob_address + p3hits.VOLUME_SIZE, 0xFFFF)
    ovl = overlay_image("em000.ovl", bytes(0x10), bytes(blob), load=load)
    got = Hits.read(ovl, descriptor)
    assert got.records[:2] == (
        Record(0, 20, 30, 40, 2, 7, 0),
        Record(1, -1, 10, 20, 1, 0, 0),
    )
    assert got.volumes(0)[0] == p3hits.Volume(9, -1, "capsule", 0, 150.0, (1, 2, 3), (4, 5, 6))
    assert got.volumes(0)[1:] == () and got.volumes(99) == ()
    with pytest.raises(ValueError, match="no hit block"):
        Hits.read(ovl, descriptor + 4)


def test_straight_pair():
    plan = walk(species(straight, first_phase)).plan(pair())
    assert plan.complete and plan.leaves == p3moveset.END[LEAVE] and not plan.alternatives
    (step,) = plan.steps
    assert (step.clip, step.start, step.ended, step.ticks) == (61, 0, "clip", 50)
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
    assert (first.clip, first.ended, first.ticks, first.stop) == (61, "cursor", 30, 60.0)
    assert (last.clip, last.ended, last.stop) == (62, "pair", None)


def test_a_step_stops_at_the_end_of_the_window_it_left():
    def second(assembler: Asm) -> None:
        gate(assembler, 3, F0, F40)
        assembler.branch("bne", "v0", "zero", "done")
        play(assembler, 62)
        assembler.call(LEAVE)

    plan = walk(
        species(second, lambda assembler: play(assembler, 61)),
        {61: Length(100.0), 62: Length(40.0)},
    ).plan(pair())
    assert [(step.ended, step.ticks, step.stop) for step in plan.steps] == [
        ("cursor", 21, 40.0),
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
    assert plan.complete and step.ticks == 50 and step.hits == (Hit(0, 6, 0, 60, 70),)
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


def carry(assembler: Asm, main: int, sub: int, blend: int) -> None:
    assembler(
        asm.addu("a0", "s0", "zero"), asm.li("a1", main), asm.li("a2", sub), asm.li("a3", blend)
    )
    assembler.call(p3hits.CARRY)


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


def plan_of_ticks(phase_zero, phase_one, lengths=LENGTHS) -> p3hits.Plan:
    return walk(species(phase_one, phase_zero), lengths).plan(pair())


def spawner(helper: int, flags: int | None) -> Callable[[Asm], None]:
    def first(assembler: Asm) -> None:
        play(assembler, 61)
        spawn_with(assembler, 0, 5, helper, flags)

    return first


def killed_at_40(assembler: Asm) -> None:
    at_frame_40(lambda tick: kill(tick, 0))(assembler)


REFRESH = p3hits.FLAG_REFRESH
SPAWNED = {
    "kill ends the node": (first_phase, killed_at_40, 20, (Hit(0, 5, 0, 20.0, 40.0),)),
    "refreshed until killed": (
        spawner(p3moveset.ATTACK, REFRESH),
        killed_at_40,
        20,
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
    assert (plan.leaves, plan.complete, one_step(plan).hand) == (((7, 13),), True, None)
    plan = plan_of_ticks(first_phase, lambda assembler: carry(assembler, 7, 13, 6))
    assert (plan.leaves, one_step(plan).hand) == (((7, 13),), 6)
    plan = plan_of_ticks(first_phase, lambda assembler: assembler.call(next(iter(p3moveset.END))))
    assert plan.leaves == LEFT and one_step(plan).hand is None


def test_motion_noted_once():
    def moves(assembler: Asm) -> None:
        for _ in range(2):
            assembler(asm.addu("a0", "s0", "zero"))
            assembler.call(p3hits.MOTION[0])
        leave(assembler)

    note = p3hits.Note("motion", "the handler moves the monster by code")
    assert plan_of_ticks(first_phase, moves).notes == (note,)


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


def test_table_clip_by_phase():
    asked = []

    def table(site: int, entry) -> list[int]:
        asked.append((site, entry))
        return [0, 61, 62]

    lengths = {61: Length(100.0), 62: Length(40.0)}
    plan = walk(species(leave, play_loaded), lengths, table).plan(pair())
    assert (plan.steps[0].clip, plan.complete) == (61, True) and len(asked) == 1
    assert asked[0][1] == pair().entry

    def then_leave(assembler: Asm) -> None:
        play_loaded(assembler)
        leave(assembler)

    later = walk(species(then_leave, first_phase), lengths, table).plan(pair())
    assert [step.clip for step in later.steps] == [61, 62]
    short = walk(species(then_leave, first_phase), lengths, lambda site, entry: [0, 61])
    assert [step.clip for step in short.plan(pair()).steps] == [61, 61]


def test_computed_clip_ends_walk():
    plan = walk(species(leave, play_loaded)).plan(pair())
    assert not plan.complete and plan.steps == ()
    (note,) = plan.notes
    assert note.code == "unresolved" and note.text.startswith("the clip played at 0x001")
    assert note.text.endswith(" is computed")
    empty = walk(species(leave, play_loaded), table_ids=lambda site, entry: [0, 0]).plan(pair())
    assert not empty.complete and len(empty.notes) == 1


def test_play_blend_and_start():
    def played(assembler: Asm) -> None:
        play_loaded(assembler, 7, 20)

    plan = walk(species(leave, played), table_ids=lambda site, entry: [61]).plan(pair())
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


def test_tracked_cells_carry_from_frame_to_frame():
    cells = {"track": [(COUNTER, 1), (GAUGE, 2)], "facts": {(GAUGE, 2): 5}}
    got = walk(species(counts_down, sets_counter), **cells).settle(pair())
    assert got.left and got.cells == {(COUNTER, 1): 0, (GAUGE, 2): 35} and got.ticks == 4
    assert not got.undecided


def test_a_branch_on_an_untracked_cell_is_not_decided():
    got = walk(species(counts_down, sets_counter)).settle(pair())
    assert not got.left and got.cells == {} and got.undecided


def test_facts_start_a_run_and_are_not_shared_between_runs():
    walker = walk(species(counts_down, sets_counter), track=[(COUNTER, 1)], facts={(GAUGE, 2): 7})
    first, second = walker.settle(pair()), walker.settle(pair())
    assert first.cells == second.cells == {(COUNTER, 1): 0, (GAUGE, 2): 7}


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
    walker = walk(code, track=[(GAUGE, 2)])
    assert walker.settle(pair(), 0.9).cells == {(GAUGE, 2): 30}
    assert walker.settle(pair(), 0.5).cells == {(GAUGE, 2): 10}
    assert walker.settle(pair(), 0.75).cells == {
        (GAUGE, 2): 10
    }  # c.lt.s: 0.75 < 0.75 does not hold
    assert not walker.settle(pair(), 0.9).undecided


def test_without_an_hp_ratio_the_float_test_falls_through():
    code = species(over_three_quarters, lambda assembler: play(assembler, 61), {"limit": 0.75})
    got = walk(code, track=[(GAUGE, 2)]).settle(pair())
    assert got.cells == {(GAUGE, 2): 10} and len(got.undecided) == 1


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

    walker = walk(
        species(below, lambda assembler: play(assembler, 61), {"limit": 0.75}), track=[(GAUGE, 2)]
    )
    assert walker.settle(pair(), 0.75).cells == {(GAUGE, 2): 30}  # 0.75 <= 0.75 holds
    assert walker.settle(pair(), 0.6).cells == {(GAUGE, 2): 10}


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
        walk(species(jump, lambda assembler: play(assembler, 61), JUMP), lengths, rest=0.0)
        .plan(pair())
        .steps
    )
    heights = [30, 60, 90, 100, 90, 60, 10]  # after the AI frame at cursor 0, 2, ... 12
    assert (first.clip, first.ticks, first.ended) == (61, 7, "cursor")
    assert first.lift == tuple(pytest.approx(value) for value in jump_lift(heights, 15))
    assert first.travel == () and first.lunge is None and not first.spreads
    assert (second.clip, second.lift) == (62, ())  # the height it lands at is the floor's


def jump_lift(heights: list[int], frames: int) -> list[float]:
    """Straight lines through (0, h0), (2, h1), ... held past the last."""
    out = []
    for frame in range(frames):
        height_index = min(frame / 2, len(heights) - 1)
        lower = int(height_index)
        upper = min(lower + 1, len(heights) - 1)
        out.append(heights[lower] + (height_index - lower) * (heights[upper] - heights[lower]))
    return out


def test_a_jump_starts_from_the_rest_height_it_is_given():
    lengths = {61: Length(100.0), 62: Length(40.0)}
    walker = walk(species(jump, lambda assembler: play(assembler, 61), JUMP), lengths, rest=500.0)
    first, _ = walker.plan(pair()).steps
    assert first.ticks > 7  # the landing test reads the height over the floor: a longer fall


SIDES = {61: Length(100.0), 62: Length(100.0)}
"""Two clips of 100 frames: fifty AI frames."""
EIGHT = {61: Length(16.0), 62: Length(16.0)}
"""Two clips of 16 frames: eight AI frames."""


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
    assert arm.arcs == ((0, 255),) and arm.plan == walker.plan(pair()) and arm.plan.reads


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


def test_a_turn_that_comes_to_the_angle_of_the_target_is_an_aim_turn_on_its_curve():
    left, right = walk(
        species(lambda assembler: adds_to_the_yaw(assembler, 3), keeps_the_angle), EIGHT
    ).arms(pair())
    for arm, size in ((left, 0x7FFF), (right, -0x7FFF)):
        (step,) = arm.plan.steps
        assert step.aim and step.code[0] == 0 and step.code[-1] == size
        # the first tick's turn is in the second value, as a step's travel is
        assert list(step.code) == pytest.approx(
            [0, *(eighth * size / 8 for eighth in range(2, 9))], abs=2
        )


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


def test_the_blend_a_handler_hands_over_with_is_the_last_step_s():
    def hands_over(assembler: Asm) -> None:
        assembler(asm.li("a1", 7), asm.li("a2", 203), asm.li("a3", 6), asm.addu("a0", "s0", "zero"))
        assembler.call(p3hits.CARRY)

    plan = walk(species(hands_over, sides), SIDES).arms(pair())[0].plan
    assert plan.leaves == ((7, 203),) and plan.complete
    assert [step.hand for step in plan.steps] == [6]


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
    assert step.blend == 4 and step.turns == (p3hits.Turn(100, (0.0, 8.0)),)


BRUTE, BRUTE_MODEL = 23, 5248
ZINOGRE, ZINOGRE_MODEL = 40, 5339


def walker(p3rd: Extracted, monster: int, model: int) -> tuple[Walk, p3moveset.Moveset]:
    walker = Walk.from_monster(p3rd, monster, p3rd.read(Source(model=model).anim))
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
    assert (step.clip, step.ended, step.ticks) == (61, "clip", 191)
    assert [(hit.record, hit.flags, hit.frame, hit.end) for hit in step.hits] == [
        (28, 8, 138, 148),
        (21, 16, 135, 165),
    ]
    assert [(turn.rate, turn.window) for turn in step.turns] == [(546, (10, 40))]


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
    assert [(turn.rate, turn.window) for turn in first.turns] == [(364, (50, 140))]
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


def test_zinogre_air_roll_lasts_22_frames_and_flies_as_the_donor_does(plans):
    for pair_ in [(7, 22), (7, 112), (7, 201)]:
        roll = step_of(plans(*pair_), 225)
        assert roll.ticks == 22 and roll.travel[0] == (0.0, 0.0)
        assert roll.travel[-1] == pytest.approx((120, 852), rel=0.01)
        assert max(roll.lift) == pytest.approx(644, rel=0.01) and len(roll.lift) == 45
        assert roll.lunge == p3motion.Lunge((0.0, 32.0), 400.0, 1800.0, -700.0, 1800.0)
        assert not roll.spreads
    landing = step_of(plans(7, 22), 226)
    assert landing.lift == () and landing.travel == ()  # the floor takes it from there


def test_zinogre_stamp_jump_lasts_18_frames_after_a_wind_up_of_16_or_39(plans):
    for pair_, wind_up in [((7, 21), 16), ((7, 86), 39), ((7, 100), 39)]:
        steps = plans(*pair_).steps
        assert steps[0].clip == 213 and steps[0].ticks == wind_up
        hop = step_of(plans(*pair_), 209)
        assert hop.ticks == 18 and hop.lift[-1] == 0.0  # it lands and snaps to rest
        assert hop.travel[-1] == pytest.approx((83, 1401), rel=0.01, abs=1)
        assert max(hop.lift) == pytest.approx(300, rel=0.01)


def test_zinogre_runs_that_end_in_a_slide_travel_and_turn_half_way_round(plans):
    first = step_of(plans(7, 35), 229)
    assert first.travel[-1] == pytest.approx((-10, 1046), rel=0.01, abs=0.5)
    assert first.spreads == (p3motion.Spread(-0x8000, (0.0, 60.0)),)
    second = step_of(plans(7, 67), 230)
    assert second.travel[-1] == pytest.approx((71, 1434), rel=0.01, abs=0.5)
    assert len(first.travel) == 75 and len(second.travel) == 52  # every two clip frames


def test_zinogre_sidesteps_travel_across_their_window_and_turn_with_it(plans):
    for sub, x, total in [(16, -257, -0x8000), (17, 192, 0x8000)]:
        (step,) = plans(2, sub).steps
        assert step.ticks == 103 and step.travel[0] == (0.0, 0.0)
        assert step.travel[40 // 2 - 1] == (0.0, 0.0) and step.travel[-1] == (x, -525.0)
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
    assert [(arm.plan.steps[0].clip, arm.plan.steps[0].hand) for arm in arms] == [
        (9, 6),
        (38, 10),
        (37, 10),
        (8, 6),
    ]
    assert all(arm.plan.leaves == ((7, 203),) and not arm.plan.steps[0].aim for arm in arms)
    assert [arm.plan.steps[0].ticks * 2 for arm in arms] == [52, 62, 62, 52]  # where it hands over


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
        assert arm.arcs == ((0, 255),) and arm.plan.bearing is None


def test_zinogre_blends_in_for_the_frames_it_plays_a_clip_with(plans):
    for key in [(7, 0), (7, 236)]:
        first = plans(*key).steps[0]
        assert first.blend == 4
        assert [(turn.rate, turn.window) for turn in first.turns] == [
            (1092, (0, 24)),
            (455, (26, 38)),
        ]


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
    return SimpleNamespace(bearing=bearing, done=[nine(*spreads)])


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
    assert p3hits._signed16(raw) == signed


@pytest.mark.parametrize(
    ("frame", "value"),
    [(-5, 0), (0, 0), (5, 50), (10, 100), (15, 200), (20, 300), (25, 300)],
)
def test_interp(frame, value):
    assert p3hits._interp([0, 10, 20], {0: 0, 10: 100, 20: 300}, frame) == value


def test_code_turn_series():
    assert p3hits._code({}) == ()
    assert p3hits._code({0.0: 0, 10.0: 100}) == (0, 20, 40, 60, 80, 100)
    assert p3hits._code({0.0: 0, 4.0: 40000}) == (0, 20000, 32767)
    assert p3hits._code({0.0: 0, 4.0: -40000}) == (0, -20000, -32767)
    assert p3hits._code({0.0: 0, 10.0: p3hits.MIN_CODE - 1}) == ()
    assert p3hits._code({0.0: 0, 2.0: p3hits.MIN_CODE})[-1] == p3hits.MIN_CODE


def test_trace_path():
    trace = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 10.0: p3motion.Pose(10.0, 5.0, 20.0)}
    assert p3hits._path(trace) == tuple((float(2 * index), float(4 * index)) for index in range(6))
    assert p3hits._path({}) == ()
    still = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 10.0: p3motion.Pose(0.2, 0.0, 0.3)}
    assert p3hits._path(still) == ()
    nudge = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 2.0: p3motion.Pose(0.0, 0.0, p3hits.MIN_TRAVEL)}
    assert p3hits._path(nudge) == ((0.0, 0.0), (0.0, 0.5))


def test_trace_height():
    rise = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 10.0: p3motion.Pose(0.0, 20.0, 0.0)}
    assert p3hits._height(rise, 10) == tuple(float(2 * index) for index in range(11))
    assert p3hits._height(rise, 12)[-1] == 20.0
    assert p3hits._height({}, 10) == ()
    flat = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 10.0: p3motion.Pose(0.0, 0.9, 0.0)}
    assert p3hits._height(flat, 10) == ()
    step = {0.0: p3motion.Pose(0.0, 0.0, 0.0), 10.0: p3motion.Pose(0.0, p3hits.MIN_LIFT, 0.0)}
    assert p3hits._height(step, 10)[-1] == p3hits.MIN_LIFT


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


@pytest.mark.parametrize(("window", "span"), [(False, (0.0, 100.0)), (True, (0.0, 40.0))])
def test_same_ticks_one_turn(window, span):
    plan = walk(species(turns_while_it_plays(window), first_clip)).plan(pair())
    (step,) = plan.steps
    assert (step.ended, step.ticks, step.turns) == ("clip", 50, (p3hits.Turn(100, span),))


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
    (None, 0, 0, 98.0, True),  # the clip ends within the frame
    (None, 0, 0, 97.9, False),
]


@pytest.mark.parametrize(("mode", "low", "high", "cursor", "answer"), GATE_ANSWERS)
def test_gate_answer(mode, low, high, cursor, answer):
    asked = p3hits._Query(mode, float(low), float(high))
    assert walk(species(leave, leave))._answer(asked, 61, cursor) is answer


def test_gate_unknown_clip():
    asked = p3hits._Query(1, 10.0, 0.0)
    assert walk(species(leave, leave))._answer(asked, 99, 8.0) is None
    assert walk(species(leave, leave))._answer(asked, None, 8.0) is None
