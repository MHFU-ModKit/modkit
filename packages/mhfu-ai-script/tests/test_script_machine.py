# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from fractions import Fraction

from mhfu_ai_script import asm, edit, machine
from mhfu_ai_script.disasm import SENTINEL
from mhfu_ai_script.testing import program_of


def enter(main=0, sub=1):
    return edit.insn("enter", main, sub, 0)


def end(kind=0):
    return edit.insn("end", kind)


def run(routines, lists=None, *, way=-1, roll=0, start=None, draws=lambda drawn: 0):
    program = program_of(routines, lists and {"h0": lists})
    image = asm.assemble(program)
    header = program.headers()[0]
    return machine.run(
        lambda at: image.data[at] if 0 <= at < len(image.data) else SENTINEL,
        machine.entries(program, header, image),
        image.items[start or next(iter(routines))][0],
        answer=lambda pc, arms: way,
        draws=draws,
        first=roll,
    )


def test_a_pick_takes_the_branch_of_the_draw():
    body = [edit.random([(8, [enter(1, 1)]), (24, [enter(2, 2)])]), end()]
    moves = [run({"base_0": body}, roll=roll).moves for roll in (0, 7, 8, 31)]
    assert moves == [[(1, 1)], [(1, 1)], [(2, 2)], [(2, 2)]]


def test_an_if_and_a_switch_take_the_way_answered():
    test = [edit.if_("if_enraged", then=[enter(1, 1)], else_=[enter(2, 2)]), end()]
    assert [run({"base_0": test}, way=way).moves for way in (-1, 0)] == [[(1, 1)], [(2, 2)]]
    switch = [edit.switch("switch_hp", cases=[(5, [enter(3, 3)])], default=[enter(4, 4)]), end()]
    assert [run({"base_0": switch}, way=way).moves for way in (0, 1)] == [[(3, 3)], [(4, 4)]]


def test_a_call_returns_where_it_was_made():
    routines = {
        "base_0": [edit.insn("call", 0), enter(2, 2), end()],
        "call_0": [enter(1, 1), end(1)],
    }
    done = run(routines, {"base": ["base_0"], "call": ["call_0"]})
    assert done.moves == [(1, 1), (2, 2)] and done.left == "base"


def test_a_repeat_plays_its_rounds_and_an_end_in_it_leaves():
    looped = [edit.repeat(3, [enter(1, 1)]), enter(2, 2), end()]
    assert run({"base_0": looped}).moves == [(1, 1), (1, 1), (1, 1), (2, 2)]
    ended = [edit.repeat(3, [enter(1, 1), end()]), enter(2, 2), end()]
    assert run({"base_0": ended}).moves == [(1, 1)]


def test_a_move_brings_the_next_draw():
    body = [enter(9, 9), edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])]), end()]
    assert run({"base_0": body}, roll=0, draws=lambda drawn: 31).moves == [(9, 9), (2, 2)]


def test_a_goto_leaves():
    done = run({"base_0": [edit.insn("goto_base"), end()]})
    assert done.left == "goto" and not done.moves


def test_a_step_counts_the_draw_on():
    pick = edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])])
    body = [edit.insn("rng_step"), pick, end()]
    assert [run({"base_0": body}, roll=roll).moves for roll in (14, 15)] == [[(1, 1)], [(2, 2)]]


def test_a_shifted_pick_reads_the_same_bits_twice():
    ran_on = edit.random([(8, []), (24, [end()])], shift=5)
    looked = edit.random([(8, [enter(1, 1)]), (24, [enter(2, 1)])], shift=5)
    program = program_of({"base_0": [ran_on, looked, end()]})
    image = asm.assemble(program)
    found = machine.outcomes(
        lambda at: image.data[at] if 0 <= at < len(image.data) else SENTINEL,
        machine.entries(program, program.headers()[0], image),
        image.items["base_0"][0],
        answer=lambda pc, arms: -1,
        counter=machine.uniform(),
    )
    chances = {}
    for done, chance in found:
        chances[tuple(done.moves)] = chances.get(tuple(done.moves), 0) + chance
    assert chances == {(): Fraction(3, 4), ((1, 1),): Fraction(1, 4)}
