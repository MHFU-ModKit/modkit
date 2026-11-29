# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

from mhfu import addresses, files
from mhfu.em.moveset import Moveset, Walker, known
from mhfu.memory import Image
from mhfu.mips import Code, Gpr
from modkit_testing import mips as asm

BASE = 0x0010_0000


def word_address(index):
    return BASE + 4 * index


def code(*words):
    return Code(
        Image(struct.pack(f"<{len(words)}I", *words), BASE), range(BASE, word_address(len(words)))
    )


SPECIES_FORK = code(
    asm.lbu("v0", addresses.ENTITY.SPECIES, "a0"),
    asm.li("v1", 81),
    asm.bne("v0", "v1", word_address(5), word_address(2)),
    asm.li("a1", 46),  # the delay slot runs either way
    asm.li("a1", 54),
    asm.jal(addresses.ACTION_EXECUTOR),  # 5
    asm.NOP,
    asm.RET,
    asm.NOP,
)


def test_fork():
    walker = Walker(SPECIES_FORK, {addresses.ACTION_EXECUTOR: "anim"})
    assert sorted(site.args[0] for site in walker.run(BASE)) == [46, 54]
    fixed = walker.run(BASE, facts=known({addresses.ENTITY.SPECIES: 75}))
    assert [site.args[0] for site in fixed] == [46]
    guards = {site.args[0]: site.guards for site in walker.run(BASE)}
    assert guards == {46: ("species!=81",), 54: ("species==81",)}


def test_counted_loop_falls_through():
    loop = code(
        asm.li("s0", 0),
        asm.addiu("s0", "s0", 1),  # 1
        asm.li("v1", 3),
        asm.bne("s0", "v1", word_address(1), word_address(3)),
        asm.NOP,
        asm.li("a1", 46),
        asm.jal(addresses.ACTION_EXECUTOR),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    assert [
        site.args[0] for site in Walker(loop, {addresses.ACTION_EXECUTOR: "anim"}).run(BASE)
    ] == [46]


def test_tail_call_through_vtable():
    helper = code(
        asm.lbu("v0", addresses.ENTITY.PHASE, "a0"),
        asm.li("v1", 3),
        asm.bne("v0", "v1", word_address(10), word_address(2)),
        asm.NOP,
        asm.lw("t9", 0, "a0"),
        asm.li("a1", 0),
        asm.li("a2", 6),
        asm.lw("t9", 0x88, "t9"),
        asm.jr("t9"),
        asm.li("a3", 1),  # 9 the delay slot sets the last argument
        asm.RET,
        asm.NOP,
    )
    (site,) = Walker(helper, {}, methods={0x88: "enter"}).run(BASE)
    assert (site.site, site.kind, site.args, site.guards) == (
        word_address(8),
        "enter",
        (0, 6, 1),
        ("phase==3",),
    )


def test_facts():
    twice = code(
        asm.lbu("v0", 0x280, "a0"),
        asm.bne("v0", "zero", word_address(4), word_address(1)),
        asm.NOP,
        asm.li("a1", 1),
        asm.lbu("v1", 0x280, "a0"),  # 4 the same cell again: its outcome is known on each path
        asm.bne("v1", "zero", word_address(8), word_address(5)),
        asm.NOP,
        asm.li("a1", 2),
        asm.jal(addresses.ACTION_EXECUTOR),  # 8
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    walker = Walker(twice, {addresses.ACTION_EXECUTOR: "anim"}, guards=False)
    assert {site.args[0] for site in walker.run(BASE)} == {2, None}  # never 1: both tests agree
    stored = code(
        asm.sb("zero", 0x280, "a0"),
        *(twice.instruction_at(word_address(index)).getRaw() for index in range(12)),
    )
    walker = Walker(stored, {addresses.ACTION_EXECUTOR: "anim"}, guards=False)
    assert [site.args[0] for site in walker.run(BASE)] == [2]


def test_tail_call_and_probe():
    thunk = code(
        asm.j(word_address(4)),  # a tail call: the walk goes on at the same depth
        asm.li("a1", 7),
        asm.jal(word_address(4)),  # never runs; makes va(4) a function
        asm.NOP,
        asm.sb("a1", 0x280, "a0"),  # 4
        asm.jal(addresses.ACTION_EXECUTOR),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    walker = Walker(
        thunk, {addresses.ACTION_EXECUTOR: "anim"}, depth=0, probes={word_address(4): Gpr.a1}
    )
    found = {(site.kind, site.args[0], site.via) for site in walker.run(BASE)}
    assert found == {("probe", 7, (word_address(4),)), ("anim", 7, (word_address(4),))}


def test_float_constants():
    thing = addresses.ACTION_EXECUTOR
    words = [
        asm.lui("v0", asm.hi(BASE + 0x40)),
        asm.lwc1(1, asm.lo(BASE + 0x40), "v0"),
        asm.lwc1(2, asm.lo(BASE + 0x44), "v0"),
        asm.mul_s(0, 1, 2),
        asm.lwc1(3, asm.lo(BASE + 0x48), "v0"),
        asm.add_s(0, 0, 3),
        asm.trunc_w_s(0, 0),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    ]
    pad = [0] * (16 - len(words))
    data = [struct.unpack("<I", struct.pack("<f", x))[0] for x in (1.5, 8192.0, 0.5)]
    mem = Image(struct.pack(f"<{16 + 3}I", *words, *pad, *data), BASE)
    code_image = Code(mem, range(BASE, word_address(len(words))))
    (site,) = Walker(code_image, {thing: "anim"}).run(BASE)
    assert site.args[0] == 12288


def test_float_returned_by_a_call():
    step, thing = 0x0020_0000, addresses.ACTION_EXECUTOR
    words = [
        asm.jal(step),
        asm.NOP,
        asm.mul_s(0, 0, 0),  # $f0 squared
        asm.trunc_w_s(0, 0),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    ]
    code_image = code(*words)
    assert [
        site.args[0] for site in Walker(code_image, {thing: "anim"}, returns={step: 3.0}).run(BASE)
    ] == [9]
    assert [site.args[0] for site in Walker(code_image, {thing: "anim"}).run(BASE)] == [None]


def test_calls_of_one_function_have_their_own_guards():
    gate, thing = 0x0020_0000, addresses.ACTION_EXECUTOR
    twice = code(
        asm.jal(gate),
        asm.NOP,
        asm.bne("v0", "zero", word_address(5), word_address(3)),
        asm.NOP,
        asm.li("a1", 1),
        asm.jal(gate),  # 5
        asm.NOP,
        asm.bne("v0", "zero", word_address(10), word_address(8)),
        asm.NOP,
        asm.li("a1", 2),
        asm.jal(thing),  # 10
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    walker = Walker(twice, {thing: "anim"}, names={gate: "gate@{site:x}"})
    found = {site.guards for site in walker.run(BASE)}
    assert (f"gate@{word_address(0):x}", f"!gate@{word_address(5):x}") in found


def test_decide_answers_a_call_and_a_branch():
    gate, thing = 0x0020_0000, addresses.ACTION_EXECUTOR
    code_image = code(
        asm.jal(gate),
        asm.NOP,
        asm.beq(
            "v0", "zero", word_address(6), word_address(2)
        ),  # the gate said no: skip the first play
        asm.NOP,
        asm.li("a1", 1),
        asm.jal(thing),
        asm.NOP,
        asm.lbu("v1", 0x280, "a0"),  # 7 a cell no fact names
        asm.bne("v1", "zero", word_address(12), word_address(8)),
        asm.NOP,
        asm.li("a1", 2),
        asm.jal(thing),
        asm.NOP,  # 12
        asm.RET,
        asm.NOP,
    )
    walker = Walker(code_image, {thing: "anim"}, guards=False)
    both = {site.args[0] for site in walker.run(BASE)}
    assert both == {1, 2}

    def decide(yes: int, taken: int):
        def answer(pc, target, args):
            return (
                {word_address(0): yes, word_address(8): taken}.get(pc)
                if target in (gate, None)
                else None
            )

        return answer

    assert [site.args[0] for site in walker.run(BASE, decide=decide(1, 1))] == [1]
    assert [site.args[0] for site in walker.run(BASE, decide=decide(0, 0))] == [2]
    assert {
        site.args[0] for site in walker.run(BASE)
    } == both  # a decided run leaves nothing behind


def test_decide_answers_a_call_with_a_float():
    getter, thing = 0x0020_0000, addresses.ACTION_EXECUTOR
    code_image = code(
        asm.jal(getter),
        asm.NOP,
        asm.mul_s(0, 0, 0),
        asm.trunc_w_s(0, 0),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    walker = Walker(code_image, {thing: "anim"})
    assert [site.args[0] for site in walker.run(BASE, decide=lambda _, _unused, args: 4.0)] == [16]
    assert [site.args[0] for site in walker.run(BASE, decide=lambda _, _unused, args: 3)] == [None]


def test_cells_are_read_and_written():
    thing = addresses.ACTION_EXECUTOR
    code_image = code(
        asm.addu("s0", "a0", "zero"),  # a call takes $a0 away
        asm.lwc1(1, 0xB0, "s0"),
        asm.add_s(1, 1, 1),
        asm.swc1(1, 0xB4, "s0"),
        asm.lwc1(2, 0xB4, "s0"),
        asm.trunc_w_s(0, 2),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.lwc1(3, 0xC0, "s0"),  # a cell it holds no value of
        asm.swc1(3, 0xB4, "s0"),
        asm.RET,
        asm.NOP,
    )
    walker = Walker(code_image, {thing: "anim"})
    cells = {0xB0: 3.0}
    assert [site.args[0] for site in walker.run(BASE, cells=cells)] == [6]
    assert cells == {0xB0: 3.0}  # the unknown store took 0xB4 away again
    assert [site.args[0] for site in walker.run(BASE)] == [None]


def float_branch(branch, compare=asm.c_lt_s) -> Code:
    """Plays 1 where `$f1 < 10.0` fails and 2 where it holds (`branch` the bc1 flavour)."""
    thing = addresses.ACTION_EXECUTOR
    words = [
        asm.lwc1(1, 0x84, "a0"),
        asm.lui("v0", asm.hi(BASE + 0x80)),
        asm.lwc1(2, asm.lo(BASE + 0x80), "v0"),
        compare(1, 2),
        asm.NOP,
        branch(word_address(12), word_address(5)),
        asm.NOP,
        asm.li("a1", 1),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
        asm.li("a1", 2),  # 12
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    ]
    pool = struct.unpack("<I", struct.pack("<f", 10.0))[0]
    blob = (
        struct.pack(f"<{len(words)}I", *words)
        + bytes(0x80 - 4 * len(words))
        + struct.pack("<I", pool)
    )
    return Code(Image(blob, BASE), range(BASE, word_address(len(words))))


def test_a_float_compare_of_known_values_decides_its_branch():
    walker = Walker(float_branch(asm.bc1t), {addresses.ACTION_EXECUTOR: "anim"})

    def played(cells):
        return sorted(site.args[0] for site in walker.run(BASE, cells=cells))

    assert played({0x84: 5.0}) == [2]
    assert played({0x84: 20.0}) == [1]
    assert played({0x84: 10.0}) == [1]  # not less
    assert played({}) == played(None) == [1, 2]  # an unknown operand forks as it always did


def test_a_tail_call_is_told_to_decide_with_cells():
    helper = 0x0020_0000
    code_image = code(asm.li("a1", 5), asm.j(helper), asm.NOP)
    heard: list[tuple[int | None, tuple[int | None, ...]]] = []

    def decide(pc, target, args):
        heard.append((target, args[:1]))

    walker = Walker(code_image, {}, args=(Gpr.a1,))
    walker.run(BASE, decide=decide)
    assert heard == []  # told of calls that return, as before
    walker.run(BASE, decide=decide, cells={})
    assert heard == [(helper, (5,))]


GLOBAL = 0x0090_9600  # a word the code does not own, where a global pointer sits


def global_word() -> Code:
    """Plays 54 where the word at +0x540 off the pointer at GLOBAL is 2, else 46."""
    return code(
        asm.lui("v0", asm.hi(GLOBAL)),
        asm.lw("v1", asm.lo(GLOBAL), "v0"),
        asm.lw("t0", 0x540, "v1"),
        asm.li("v0", 2),
        asm.bne("t0", "v0", word_address(7), word_address(4)),
        asm.li("a1", 46),  # the delay slot runs either way
        asm.li("a1", 54),
        asm.jal(addresses.ACTION_EXECUTOR),  # 7
        asm.NOP,
        asm.RET,
        asm.NOP,
    )


def test_a_word_off_a_global_pointer_is_the_one_told():
    def played(**kwargs):
        walker = Walker(global_word(), {addresses.ACTION_EXECUTOR: "anim"}, **kwargs)
        return sorted(site.args[0] for site in walker.run(BASE))

    assert played() == [46, 54]  # unknown: it forks
    assert played(pointers={GLOBAL: {0x540: 2}}) == [54]
    assert played(pointers={GLOBAL: {0x540: 3}}) == [46]
    assert played(pointers={GLOBAL: {0x544: 2}}) == [46, 54]  # another word is not told


def test_a_branch_on_the_compare_not_holding():
    walker = Walker(float_branch(asm.bc1f), {addresses.ACTION_EXECUTOR: "anim"})
    assert [site.args[0] for site in walker.run(BASE, cells={0x84: 5.0})] == [1]
    assert [site.args[0] for site in walker.run(BASE, cells={0x84: 20.0})] == [2]


def register_word(funct, rd, rs, rt):
    return asm.gpr(rs) << 21 | asm.gpr(rt) << 16 | asm.gpr(rd) << 11 | funct


def negu(rd, rt):
    return register_word(0x23, rd, 0, rt)


def max_(rd, rs, rt):
    return register_word(0x2C, rd, rs, rt)


def min_(rd, rs, rt):
    return register_word(0x2D, rd, rs, rt)


def cvt_s_w(float_dest, float_source):
    return 0x11 << 26 | 0x14 << 21 | float_source << 11 | float_dest << 6 | 0x20


def test_negate_maximum_and_minimum_of_known_values():
    thing = addresses.ACTION_EXECUTOR
    code_image = code(
        asm.li("v0", -5),
        negu("v1", "v0"),  # 5
        max_("a1", "v0", "v1"),
        asm.jal(thing),
        asm.NOP,
        asm.li("v0", -5),
        negu("v1", "v0"),
        min_("a1", "v0", "v1"),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    sites = Walker(code_image, {thing: "anim"}).run(BASE)
    assert [site.args[0] for site in sites] == [5, 0xFFFF_FFFB]


def test_an_integer_converts_to_a_float():
    thing = addresses.ACTION_EXECUTOR
    code_image = code(
        asm.li("v0", 3),
        asm.mtc1("v0", 1),
        cvt_s_w(2, 1),
        asm.add_s(2, 2, 2),
        asm.trunc_w_s(0, 2),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    assert [site.args[0] for site in Walker(code_image, {thing: "anim"}).run(BASE)] == [6]


def test_a_float_load_reads_the_word_the_path_stored_before():
    thing = addresses.ACTION_EXECUTOR
    code_image = code(
        asm.addu("s0", "a0", "zero"),
        asm.lui("v0", 0x4040),  # 3.0
        asm.sw("v0", 0xB0, "s0"),
        asm.lwc1(1, 0xB0, "s0"),
        asm.add_s(1, 1, 1),
        asm.trunc_w_s(0, 1),
        asm.mfc1("a1", 0),
        asm.jal(thing),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    walker = Walker(code_image, {thing: "anim"})
    assert [site.args[0] for site in walker.run(BASE, cells={})] == [6]
    assert [site.args[0] for site in walker.run(BASE)] == [6]


def test_persist_reports_the_stores_to_the_entity():
    code_image = code(
        asm.addu("s0", "a0", "zero"),
        asm.li("v0", 7),
        asm.sb("v0", 0x5E, "s0"),
        asm.sw("v0", 0xFC0, "s0"),
        asm.lbu("v1", 0xB0, "s0"),  # a cell it holds no value of
        asm.sh("v1", 0xFC8, "s0"),
        asm.sw("v0", 0x10, "sp"),  # not the entity
        asm.RET,
        asm.NOP,
    )
    walker = Walker(code_image, {})
    assert walker.run(BASE) == []
    stores = [(site.kind, site.args) for site in walker.run(BASE, persist=True)]
    assert stores == [
        ("store", (0x5E, 1, 7)),
        ("store", (0xFC0, 4, 7)),
        ("store", (0xFC8, 2, None)),
    ]


def test_game(game):
    for species in files.EM_SPECIES:
        moveset = Moveset(game.species_overlay(species))
        assert moveset.tick is not None and len(moveset.mains) == 8
        assert moveset.pairs and all(
            pair.handler is None or pair.handler in moveset.code.text
            for pair in moveset.pairs.values()
        )
    moveset = Moveset(game.species_overlay(75))
    assert (
        len(moveset.pairs) == 242
        and moveset.tick_entry == moveset.code.function(moveset.tick.jump_address).start
    )
    assert moveset.animations(moveset.pairs[0, 5]).ids == (46, 54)
    assert moveset.animations(moveset.pairs[0, 8]).ids == (24,)  # the case passes a1 = 0
    assert moveset.pairs[0, 9].args == {"a1": 1}
