# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace
from fractions import Fraction
from random import Random

import mhfu_ai_script as script
import pytest
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import (
    combat,
    combat_model,
    combat_steps,
    combat_testing,
    combat_text,
    draw,
    edit,
)
from mhfu_ai_script.testing import program_of

Move, StateChange = combat_model.Move, combat_model.StateChange
TIMEOUT = 60
BASE = {"base": ["base_0"]}


def enter(main=0, sub=1):
    return edit.insn("enter", main, sub, 0)


def end(kind=0):
    return edit.insn("end", kind)


def near(*arms):
    """A distance range with these bodies, nearest first."""
    return edit.switch("switch_range", cases=[(body,) for body in arms])


def read(routines, lists=None, row=1, **headers):
    program = program_of(routines, headers or (lists and {"h0": lists}), row=row)
    model = combat.read(program)
    assert combat_testing.missing(program, model) == []
    assert combat_testing.wrong_passed(program, model) == []
    assert combat_testing.column_differences(program, model) == []
    assert combat_testing.wrong_after(program, model) == []
    return program, model


def shares(sheet, column):
    """The column's chances in 32nds."""
    return [row.cells[column].share * 32 for row in sheet.rows if column in row.cells]


def moves(row):
    return [(step.main, step.sub) for step in row.combo.steps if isinstance(step, Move)]


def test_a_range_with_picks_is_a_sheet_of_columns():
    pick = edit.random([(8, [enter(1, 1)]), (24, [enter(2, 2)])])
    body = [near([pick], [enter(3, 3)]), end()]
    _, model = read({"base_0": body})
    (sheet,) = model.sheets
    assert [column.where[0].arm for column in sheet.columns] == [0, 1]
    assert [bool(column.pick) for column in sheet.columns] == [True, False]
    assert [shares(sheet, 0), shares(sheet, 1)] == [[8, 24], [32]]
    assert sheet.id and sheet.ways == (combat_model.Way("base_0", ()),)


def test_a_range_without_picks_is_an_answer():
    pick = edit.random([(32, [enter(1, 1)])])
    body = [edit.if_("if_dist_flat", 5, then=[pick, enter(2, 2)]), end()]
    _, model = read({"base_0": body})
    (sheet,) = model.sheets
    assert [answer.opcode for answer in sheet.ways[0].answers] == ["if_dist_flat"]
    assert len(sheet.columns) == 1 and sheet.columns[0].where == ()


def test_nested_places_join_into_leaf_columns():
    def pick():
        return edit.random([(32, [enter(1, 1)])])

    inner = edit.if_("if_off_facing", 45, then=[pick()], else_=[enter(2, 2)])
    _, model = read({"base_0": [near([inner], [pick()]), end()]})
    (sheet,) = model.sheets
    ways = [[(answer.opcode, answer.arm) for answer in column.where] for column in sheet.columns]
    assert ways[:2] == [
        [("switch_range", 0), ("if_off_facing", -1)],
        [("switch_range", 0), ("if_off_facing", 0)],
    ]
    assert ways[2] == [("switch_range", 1)]


def test_a_column_that_asks_again_has_sheets_of_its_own():
    def pick():
        return edit.random([(32, [enter(1, 1)])])

    far = [edit.if_("if_enraged", then=[pick()], else_=[enter(2, 2)])]
    _, model = read({"base_0": [near([pick()], far), end()]})
    outer = next(sheet for sheet in model.sheets if len(sheet.columns) == 2)
    inner = next(sheet for sheet in model.sheets if sheet is not outer)
    assert [column.elsewhere for column in outer.columns] == [False, True]
    assert [(answer.opcode, answer.arm) for answer in inner.ways[0].answers] == [
        ("switch_range", 1),
        ("if_enraged", -1),
    ]


def test_an_arm_that_is_a_pick_is_split_by_its_parents_draws():
    inner = edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])])
    body = [edit.random([(8, [inner]), (24, [enter(3, 3)])]), end()]
    _, model = read({"base_0": body})
    (sheet,) = model.sheets
    weights = [row.cells[0].weights[0] for row in sheet.rows]
    got = [(weight.weight, weight.share * 32) for weight in weights]
    assert got == [(16, 8), (16, 0), (24, 24)]
    assert [bool(weight.within) for weight in weights] == [True, True, False]


def test_arms_that_play_the_same_are_one_row():
    body = [edit.random([(8, [enter(1, 1)]), (24, [edit.insn("rng_step"), enter(1, 1)])]), end()]
    _, model = read({"base_0": body})
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert row.cells[0].share == 1 and len(row.cells[0].weights) == 2


def test_a_call_is_inlined_and_a_loop_is_not_followed_twice():
    routines = {
        "base_0": [edit.random([(32, [edit.insn("call", 0)])]), end()],
        "call_0": [enter(1, 1), edit.insn("call", 0), end(1)],
    }
    _, model = read(routines, {"base": ["base_0"], "call": ["call_0"]})
    (row,) = model.sheets[0].rows
    (call,) = row.combo.steps
    assert call.routine == "call_0" and [type(step) for step in call.steps] == [
        Move,
        StateChange,
        combat_model.End,
    ]


def played(steps):
    out = []
    for step in steps:
        if isinstance(step, Move):
            out.append((step.main, step.sub))
        elif isinstance(step, combat_model.Call):
            out += played(step.steps)
    return out


def calls_of(steps):
    for step in steps:
        if isinstance(step, combat_model.Call):
            yield step
            yield from calls_of(step.steps)


def dead(model):
    return [(case.why, played(case.steps)) for case in model.specials if case.kind == "dead"]


def picked(*body):
    return [edit.random([(32, list(body))]), end()]


def test_a_nested_deep_call_does_not_come_back():
    routines = {
        "base_0": picked(edit.insn("call", 0)),
        "call_0": [edit.insn("call_deep", 0, 0), enter(3, 3), end(1)],
        "deep_0": [edit.insn("call_deep", 0, 1), enter(4, 4), end(2)],
        "deep_1": [enter(1, 1), end(2)],
    }
    lists = {"base": ["base_0"], "call": ["call_0"], "deep0": ["deep_0", "deep_1"]}
    _, model = read(routines, lists)
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert played(row.combo.steps) == [(1, 1), (3, 3)]
    assert dead(model) == [(combat.BEHIND_CALL, [(4, 4)])]
    assert all(call.certain for call in calls_of(row.combo.steps))


def test_a_call_in_a_call_does_not_come_back():
    routines = {
        "base_0": picked(edit.insn("call", 0), enter(3, 3)),
        "call_0": [edit.insn("call", 1), enter(4, 4), end(1)],
        "call_1": [enter(1, 1), end(1)],
    }
    _, model = read(routines, {"base": ["base_0"], "call": ["call_0", "call_1"]})
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert played(row.combo.steps) == [(1, 1), (3, 3)]
    assert dead(model) == [(combat.BEHIND_CALL, [(4, 4)])]


def test_a_nested_call_that_picks_leads_on_to_the_outer_caller():
    routines = {
        "base_0": [edit.insn("call", 0), enter(3, 3), end()],
        "call_0": [edit.insn("call", 1), enter(4, 4), end(1)],
        "call_1": [edit.random([(32, [enter(1, 1)])]), end(1)],
    }
    _, model = read(routines, {"base": ["base_0"], "call": ["call_0", "call_1"]})
    (sheet,) = model.sheets
    after = next(case for case in model.specials if played(case.steps) == [(3, 3)])
    assert sheet.ways[0].after[""] == (after.id,)
    assert dead(model) == [(combat.BEHIND_CALL, [(4, 4)])]


def test_a_deep_call_from_the_start_is_not_certain():
    routines = {
        "base_0": picked(edit.insn("call_deep", 0, 0), enter(2, 2)),
        "deep_0": [enter(1, 1), end(2)],
    }
    program = program_of(routines, {"h0": {"base": ["base_0"], "deep0": ["deep_0"]}})
    model = combat.read(program)
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert played(row.combo.steps) == [(1, 1), (2, 2)]
    assert [call.certain for call in calls_of(row.combo.steps)] == [False]
    assert combat_testing.column_differences(program, model)


def test_statements_without_a_pick_are_one_special_case():
    body = [enter(1, 1), enter(2, 2), edit.random([(32, [enter(3, 3)])]), enter(4, 4), end()]
    _, model = read({"base_0": body})
    first, last = sorted(model.specials, key=lambda case: case.steps[0].main)
    (sheet,) = model.sheets
    assert (first.kind, last.kind) == ("steps", "steps")
    assert first.ways[0].after == {"": (sheet.id,)} and sheet.ways[0].after == {"": (last.id,)}


def test_what_stands_behind_an_end_is_dead():
    _, model = read({"base_0": [enter(1, 1), end(), enter(2, 2)]})
    assert sorted(case.kind for case in model.specials) == ["dead", "steps"]


def test_a_return_leads_on_to_what_follows_the_call():
    routines = {
        "base_0": [edit.insn("call", 0), enter(3, 3), end()],
        "call_0": [edit.random([(32, [enter(1, 1)])]), end(1)],
    }
    _, model = read(routines, {"base": ["base_0"], "call": ["call_0"]})
    (sheet,), (after,) = model.sheets, model.specials
    assert sheet.routine == "call_0" and sheet.ways[0].after[""] == (after.id,)


def test_an_arm_that_returns_leads_on_to_what_follows_the_call():
    routines = {
        "base_0": [edit.insn("call", 0), enter(3, 3), end()],
        "call_0": [edit.random([(32, [enter(1, 1), end(1)])]), end(1)],
    }
    _, model = read(routines, {"base": ["base_0"], "call": ["call_0"]})
    (sheet,) = model.sheets
    after = next(case for case in model.specials if case.kind == "steps")
    assert sheet.ways[0].after == {"return": (after.id,)}


def test_a_way_that_is_once_doubtful_stays_so():
    # no script is known where two calls bring one way, so the merge is asked for itself
    ways = combat._Ways()
    for certain in (True, False, True):
        ways.add(combat_model.Way("base_0", (), certain=certain), [draw.FRESH])
    assert [way.certain for way in ways.ways] == [False]


def gate(first, second):
    """A pick that lets `first` of the draws run on, then `second`, then a pick to look at."""

    def pick(weights, bodies, shift):
        return edit.random([*zip(weights, bodies, strict=True)], shift=shift or None)

    ran_on = pick((first[0], 32 - first[0]), ([], [end()]), first[1])
    looked = pick((second[0], 32 - second[0]), ([enter(1, 1)], [enter(2, 1)]), second[1])
    return {"base_0": [ran_on, looked, end()]}


def marks(model, sheet=0):
    return {one.certain for row in model.sheets[sheet].rows for one in row.cells[0].weights}


@pytest.mark.parametrize(
    "first, second",
    [((8, 5), (8, 5)), ((16, 5), (16, 6)), ((16, 1), (16, 0)), ((16, 0), (16, 1))],
)
def test_two_picks_on_the_same_bits_of_the_draw_are_marked(first, second):
    _, model = read(gate(first, second))
    assert False in marks(model)


@pytest.mark.parametrize("first, second", [((8, 0), (8, 5)), ((8, 11), (8, 5)), ((8, 5), (8, 0))])
def test_two_picks_on_other_bits_of_the_draw_are_not(first, second):
    _, model = read(gate(first, second))
    assert marks(model, sheet=0) | marks(model, sheet=1) == {True}


def test_a_shift_under_the_fifth_bit_is_marked():
    body = [edit.random([(8, [enter(1, 1)]), (24, [enter(2, 2)])], shift=2), end()]
    _, model = read({"base_0": body})
    assert marks(model) == {False}


@pytest.mark.parametrize("inside", [[end(2)], [enter(5, 5), end(2)]], ids=["kept", "renewed"])
def test_a_pick_behind_a_call_that_saves_no_return_is_marked(inside):
    gone = edit.random([(8, []), (24, [edit.insn("call_deep", 0, 0)])])
    looked = edit.random([(8, [enter(1, 1)]), (24, [enter(2, 1)])])
    lists = {"base": ["base_0"], "deep0": ["deep_0"]}
    program = program_of({"base_0": [gone, looked, end()], "deep_0": inside}, {"h0": lists}, row=1)
    model = combat.read(program)
    assert marks(model) == {False}


def test_a_row_keeps_its_mark_beside_an_arm_that_plays_the_same():
    routines = {
        "base_0": [
            edit.random([(16, [enter(1, 1)]), (16, [edit.insn("call_deep", 0, 0), enter(1, 1)])]),
            end(),
        ],
        "deep_0": [end(2)],
    }
    program = program_of(routines, {"h0": {"base": ["base_0"], "deep0": ["deep_0"]}})
    (sheet,) = combat.read(program).sheets
    assert sorted(len(row.cells[0].weights) for row in sheet.rows) == [1, 1]


def test_two_ways_that_ask_other_tests_stay_two():
    ways = combat._Ways()
    for node in ("n1", "n2"):
        answer = combat_model.Answer("if_latch", -1, node=node)
        ways.add(combat_model.Way("base_0", (answer,)), [draw.FRESH])
    assert len(ways.ways) == 2


def test_only_this_species_way_is_in_the_sheet():
    pick = edit.random([(32, [enter(1, 1)])])
    body = [edit.switch("switch_species", cases=[(1, [pick])], default=[enter(2, 2)]), end()]
    _, model = read({"base_0": body}, row=1)
    assert [case.steps[0].main for case in model.specials] == []
    assert [case.steps[0].main for case in model.others] == [2]
    (sheet,) = model.sheets
    assert [(answer.opcode, answer.arm) for answer in sheet.ways[0].answers] == [
        ("switch_species", 0)
    ]
    _, other = read({"base_0": body}, row=7)
    assert not other.sheets and [case.steps[0].main for case in other.specials] == [2]


def test_what_no_list_reaches_is_unreached():
    program = program_of({"base_0": [enter(1, 1), end()], "lost": [end()]})
    assert list(combat.read(program).unreached) == ["lost"]


def test_the_checks_find_a_swapped_move_and_weight():
    program, model = read(
        {"base_0": [edit.random([(8, [enter(1, 1)]), (24, [enter(2, 2)])]), end()]}
    )
    (sheet,) = model.sheets
    first, second = sheet.rows
    moved = replace(first, combo=second.combo)
    cell = first.cells[0]
    heavier = replace(cell.weights[0], share=16), replace(second.cells[0].weights[0], share=16)
    weighted = [
        replace(first, cells={0: replace(cell, weights=(heavier[0],))}),
        replace(second, cells={0: replace(second.cells[0], weights=(heavier[1],))}),
    ]
    for rows in ([moved, second], weighted):
        wrong = replace(model, sheets=(replace(sheet, rows=tuple(rows)),))
        assert combat_testing.column_differences(program, wrong)


def test_a_passed_move_is_found():
    program, model = read({"base_0": [enter(1, 1), end()]})
    move = next(node for node in program.nodes() if node.opcode.name == "enter")
    assert combat_testing.wrong_passed(program, replace(model, passed={"end": (move.id,)}))


def inner_shares(row):
    (pick,) = [step for step in row.combo.steps if isinstance(step, combat_model.Pick)]
    return [weight.share for weight, _ in pick.arms]


def half():
    return edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])])


@pytest.mark.parametrize(
    "around",
    [[end()], [edit.insn("nop"), end()], [edit.insn("set_var", 1, 1)], []],
    ids=["end", "nop", "state change", "nothing"],
)
def test_a_pick_behind_a_pick_shows_the_draws_it_gets(around):
    outer = [(16, [edit.insn("set_var", 1, 2), half(), *around]), (16, [enter(3, 3)])]
    _, model = read({"base_0": [edit.random(outer), end()]})
    ((first, _),) = [sheet.rows for sheet in model.sheets]
    assert inner_shares(first) == [1, 0]


def test_a_step_of_the_counter_turns_the_draws():
    body = [edit.random([(31, [edit.insn("rng_step"), half()]), (1, [])]), end()]
    _, model = read({"base_0": body})
    ((first, _),) = [sheet.rows for sheet in model.sheets]
    assert inner_shares(first) == [Fraction(15, 31), Fraction(16, 31)]


def test_a_way_with_a_narrowed_draw_has_its_own_chances():
    step = edit.random([(8, [edit.insn("rng_step")]), (24, [enter(3, 3), end()])])
    body = [edit.if_("if_latch", then=[step]), half(), end()]
    _, model = read({"base_0": body})
    sheet = next(one for one in model.sheets if len(one.ways) == 2)
    assert shares(sheet, 0) == [16, 16]
    ((narrowed,),) = [[way for way in sheet.ways if way.rows]]
    assert [row.cells[0].share for row in narrowed.rows] == [1, 0]
    assert [answer.opcode for answer in narrowed.answers] == ["if_latch"]


def test_arms_that_leave_differently_are_two_rows():
    arms = [(16, [enter(1, 1), end()]), (16, [enter(1, 1)])]
    _, model = read({"base_0": [edit.random(arms), enter(2, 2), end()]})
    (sheet,) = model.sheets
    assert [row.cells[0].ends for row in sheet.rows] == [("base",), ("",)]


def test_the_end_behind_a_columns_pick_is_how_its_rows_leave():
    _, model = read({"base_0": [near([half(), end()], [enter(3, 3)]), end()]})
    (sheet,) = model.sheets
    assert [row.cells[0].ends for row in sheet.rows if 0 in row.cells] == [("base",), ("base",)]


def test_an_arm_that_jumps_away_says_so():
    arms = [(16, [enter(1, 1), edit.insn("goto_base")]), (16, [enter(2, 2)])]
    _, model = read({"base_0": [edit.random(arms), end()]})
    (sheet,) = model.sheets
    assert [row.cells[0].ends for row in sheet.rows] == [("goto",), ("",)]


def test_a_pick_behind_an_end_in_a_column_is_dead():
    pick = half()
    _, model = read({"base_0": [near([enter(3, 3), end(), pick], [pick]), end()]})
    (sheet,) = model.sheets
    assert [bool(column.pick) for column in sheet.columns] == [False, True]
    assert any(case.kind == "dead" for case in model.specials)


def test_arms_that_differ_in_a_state_change_are_two_rows():
    arms = [(16, [edit.insn("set_var", 1, 1)]), (16, [edit.insn("set_var", 1, 2)])]
    _, model = read({"base_0": [edit.random(arms), end()]})
    assert [len(sheet.rows) for sheet in model.sheets] == [2]


def test_an_uncertain_call_into_a_sheet_is_marked_and_runs_on():
    routines = {
        "base_0": [edit.insn("call_deep", 0, 0), enter(2, 2), end()],
        "deep_0": [edit.random([(32, [enter(1, 1)])]), end(2)],
    }
    program = program_of(routines, {"h0": {"base": ["base_0"], "deep0": ["deep_0"]}})
    model = combat.read(program)
    (sheet,), (after,) = model.sheets, model.specials
    (way,) = sheet.ways
    assert not way.certain and way.after == {"": (after.id,)}


def test_a_test_asked_again_has_one_answer():
    pick = half()
    again = edit.if_("if_enraged", then=[enter(3, 3)], else_=[pick])
    body = [edit.if_("if_enraged", then=[again], else_=[enter(4, 4)]), end()]
    program, model = read({"base_0": body})
    assert not model.sheets and model.passed["impossible"]
    body = [edit.if_("if_enraged", then=[enter(5, 5), again]), end()]
    _, model = read({"base_0": body})
    assert len(model.sheets) == 1


def test_a_repeat_is_part_of_the_way():
    body = [edit.repeat(3, [half()]), end()]
    _, model = read({"base_0": body})
    ((way,),) = [sheet.ways for sheet in model.sheets]
    assert [(answer.opcode, answer.args) for answer in way.answers] == [("repeat", (("count", 3),))]


def test_every_way_into_a_sheet_is_kept():
    routines = {
        "base_0": [edit.insn("call", 0), end()],
        "base_1": [edit.insn("call", 0), end()],
        "call_0": [half(), end(1)],
    }
    _, model = read(routines, {"base": ["base_0", "base_1"], "call": ["call_0"]})
    ((ways,),) = [[sheet.ways for sheet in model.sheets]]
    assert [way.start for way in ways] == ["base_0", "base_1"]


@pytest.mark.parametrize(
    ("other", "shift", "want"),
    [
        # the game's scan for the next branch stops inside the one by other bits
        ([edit.random([(16, []), (16, [])], shift=5), enter(3, 3)], None, [(3, 3)]),
        ([enter(3, 3)], 5, []),
    ],
)
def test_a_branch_that_is_more_than_a_pick_is_no_group(other, shift, want):
    _, model = read({"base_0": [edit.random([(16, [half()]), (16, other)], shift=shift), end()]})
    rows = model.sheets[0].rows
    assert len(rows) == 2 and moves(rows[0]) == want


def test_a_shifted_pick_has_chances():
    body = [edit.random([(8, [enter(1, 1)]), (24, [enter(2, 2)])], shift=5), end()]
    _, model = read({"base_0": body})
    (sheet,) = model.sheets
    assert shares(sheet, 0) == [8, 24]


@pytest.mark.parametrize("kind", ["end", "after"])
def test_the_checks_find_what_is_not_told(kind):
    routines = {
        "base_0": [edit.insn("call", 0), edit.random([(32, [enter(3, 3)])]), end()],
        "call_0": [edit.random([(32, [enter(1, 1)])]), end(1)],
    }
    program, model = read(routines, {"base": ["base_0"], "call": ["call_0"]})
    first = next(sheet for sheet in model.sheets if sheet.routine == "call_0")
    (row,) = first.rows
    if kind == "end":
        cell = replace(row.cells[0], ends=("base",))
        changed = replace(first, rows=(replace(row, cells={0: cell}),))
        check = combat_testing.column_differences
    else:
        changed = replace(first, ways=tuple(replace(way, after={}) for way in first.ways))
        check = combat_testing.wrong_after
    sheets = tuple(changed if sheet is first else sheet for sheet in model.sheets)
    assert check(program, replace(model, sheets=sheets))


def doubted(sheet):
    """Whether the sheet says somewhere that the game may do otherwise."""

    def calls(steps):
        for step in steps:
            match step:
                case combat_model.Call(steps=inner, certain=certain):
                    yield certain
                    yield from calls(inner)
                case combat_model.Loop(steps=inner):
                    yield from calls(inner)
                case combat_model.Pick(arms) | combat_model.Test(arms):
                    for _, inner in arms:
                        yield from calls(inner)

    return not all(way.certain for way in sheet.ways) or any(
        not all(calls(row.combo.steps))
        or any(not weight.certain for cell in row.cells.values() for weight in cell.weights)
        for row in sheet.rows
    )


def all_sheets(model):
    others = [other for other in model.others if isinstance(other, combat_model.Sheet)]
    return [*model.sheets, *others]


def rows_of(model):
    (sheet,) = model.sheets
    return [
        (moves(row), [(one.share, one.certain) for one in row.cells[0].weights])
        for row in sheet.rows
    ]


def test_arms_that_meet_again_mix_by_their_weights():
    first = edit.random([(16, [enter(5, 1)]), (16, [])])
    second = edit.random([(16, [edit.insn("set_var", 1, 1)]), (16, [edit.insn("set_var", 1, 2)])])
    routines = {"base_0": [edit.random([(32, [first, second])]), end()]}
    _, model = read(routines)
    ((row,),) = [sheet.rows for sheet in model.sheets]
    _, pick = [step for step in row.combo.steps if isinstance(step, combat_model.Pick)]
    assert [weight.share for weight, _ in pick.arms] == [Fraction(1, 4), Fraction(3, 4)]


def test_every_round_of_a_repeat_brings_its_draws():
    pick = edit.random([(8, [enter(1, 1)]), (24, [edit.insn("rng_step")])])
    _, model = read({"base_0": [edit.repeat(2, [pick]), end()]})
    ((row, _),) = [sheet.rows for sheet in model.sheets]
    assert not row.cells[0].weights[0].certain


def test_a_call_whose_return_is_lost_makes_the_way_doubtful():
    routines = {
        "base_0": [edit.insn("call_deep", 0, 0), end()],
        "deep_0": [half(), end(2)],
    }
    program = program_of(routines, {"h0": {"base": ["base_0"], "deep0": ["deep_0"]}})
    (sheet,) = combat.read(program).sheets
    assert [way.certain for way in sheet.ways] == [False]


def test_a_return_that_is_lost_leads_on_where_the_game_goes():
    routines = {
        "base_0": [edit.insn("call", 0), edit.random([(32, [enter(3, 3)])]), end()],
        "call_0": [edit.insn("call", 1), enter(4, 4), end(1)],
        "call_1": [half(), end(1)],
    }
    lists = {"base": ["base_0"], "call": ["call_0", "call_1"]}
    _, model = read(routines, lists)
    sheets = {sheet.routine: sheet for sheet in model.sheets}
    assert sheets["call_1"].ways[0].after == {"": (sheets["base_0"].id,)}


def test_a_shifted_pick_at_the_end_of_an_arm_shares_what_follows_it():
    inner = edit.random([(16, [edit.insn("set_var", 1, 1)]), (16, [])], shift=5)
    arms = [(16, [enter(2, 0)]), (16, [inner, enter(2, 3)])]
    _, model = read({"base_0": [edit.random(arms), end()]})
    half_ = [(Fraction(1, 2), True)]
    assert rows_of(model) == [([(2, 0), (2, 3)], half_), ([(2, 3)], half_)]
    lost = combat.read(program_of({"base_0": [edit.random(arms[::-1]), end()]}, {"h0": BASE}))
    assert not any(certain for _, weights in rows_of(lost) for _, certain in weights)


def test_an_arm_of_another_species_is_told_apart():
    species = edit.switch("switch_species", cases=[(1, [enter(1, 1)])], default=[enter(2, 2)])
    _, model = read({"base_0": [edit.random([(32, [species])]), end()]}, row=1)
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert combat_text.detail(row.combo, cat.NO_WORDS) == ["move 1-1"]
    assert [case.steps[0].main for case in model.others] == [2]


def test_a_way_lists_its_own_rows_and_none_it_never_takes():
    step = edit.random([(8, [edit.insn("rng_step")]), (24, [enter(3, 3), end()])])
    body = [edit.if_("if_latch", then=[step]), half(), end()]
    program, model = read({"base_0": body})
    text = combat_text.render(model, program, cat.NO_WORDS, everything=True)
    first, _, narrowed = text.partition("coming from latch set")
    assert "coming from" in first and "2-2" in first
    assert "1-1" in narrowed and "2-2" not in narrowed


def test_a_row_that_always_leaves_has_no_arrow():
    leave = edit.if_("if_latch", then=[enter(1, 1), end()], else_=[end()])
    body = [edit.random([(16, [leave]), (16, [enter(2, 2)])]), half(), end()]
    _, model = read({"base_0": body})
    first = next(sheet for sheet in model.sheets if sheet.ways[0].after)
    assert [row.cells[0].ends for row in first.rows] == [("base",), ("",)]


def test_a_call_to_an_empty_slot_leaves_the_script():
    program = program_of(
        {"base_0": [edit.insn("call", 1), enter(1, 1), end()], "call_0": [end(1)]},
        {"h0": {"base": ["base_0"], "call": ["call_0", None]}},
    )
    model = combat.read(program)
    dead, left = model.specials
    assert dead.kind == "dead" and [type(step) for step in left.steps] == [combat_model.Jump]
    assert combat_testing.wrong_after(program, model) == []


def test_a_script_that_takes_too_long_is_named(monkeypatch):
    monkeypatch.setattr(combat_steps, "_NODES", 5)
    with pytest.raises(ValueError, match="too long to read, at n"):
        combat.read(program_of({"base_0": [half(), half(), half(), end()]}, {"h0": BASE}))


def body(rng, depth, calls):
    """Picks, tests, repeats, moves, counter steps, calls and ends, at random."""
    out = []
    for _ in range(rng.choice((1, 1, 2, 3))):
        kind = rng.randrange(100)
        if kind < 28 and depth:
            cuts = sorted(rng.sample(range(1, 32), rng.choice((1, 1, 2))))
            weights = [high - low for low, high in zip([0, *cuts], [*cuts, 32], strict=True)]
            out.append(edit.random([(weight, body(rng, depth - 1, calls)) for weight in weights]))
        elif kind < 46 and depth:
            other = body(rng, depth - 1, calls) if rng.random() < 0.5 else []
            then = body(rng, depth - 1, calls)
            out.append(edit.if_("if_var", rng.randrange(3), 1, then=then, else_=other))
        elif kind < 52 and depth:
            out.append(near(body(rng, depth - 1, calls), body(rng, depth - 1, calls)))
        elif kind < 55 and depth:
            out.append(edit.repeat(rng.choice((2, 3)), body(rng, depth - 1, calls)))
        elif kind < 74:
            out.append(enter(rng.randrange(1, 6), 1))
        elif kind < 84:
            out.append(edit.insn("rng_step"))
        elif kind < 90 and calls:
            out.append(edit.insn("call", rng.randrange(calls)))
        elif kind < 95:
            out.append(end())
            break
        else:
            out.append(edit.insn("set_var", rng.randrange(3), 1))
    return out


def generated(seed):
    rng = Random(seed)
    calls = rng.randrange(3)
    routines = {"base_0": [*body(rng, 3, calls), end()]}
    lists = {"base": ["base_0"]}
    if calls:
        lists["call"] = [f"call_{index}" for index in range(calls)]
        for name in lists["call"]:
            routines[name] = [*body(rng, 2, 0), end(1)]
    return edit.resolve(program_of(routines, {"h0": lists}))


@pytest.mark.timeout(TIMEOUT)
def test_the_chances_of_any_program_are_the_machines():
    two = 0
    for seed in range(200):
        program = generated(seed)
        model = combat.read(program)
        two += len(model.sheets) >= 2
        assert combat_testing.missing(program, model) == [], seed
        assert combat_testing.wrong_passed(program, model) == [], seed
        assert combat_testing.column_differences(program, model) == [], seed
        assert combat_testing.lost_ways(program, model) == [], seed
        assert combat_testing.wrong_after(program, model) == [], seed
    assert two >= 60


# the game's scripts

PINNED = {
    (1, 1): (99, 491, 124, 1227, 140),
    (2, 2): (29, 29, 27, 109, 29),
    (2, 36): (11, 23, 27, 104, 11),
    (2, 71): (11, 23, 27, 114, 11),
    (7, 7): (1, 1, 15, 4, 1),
    (14, 14): (34, 162, 59, 337, 36),
    (15, 15): (28, 92, 49, 182, 42),
    (17, 17): (63, 119, 113, 295, 70),
    (20, 6): (40, 136, 45, 472, 101),
    (21, 21): (20, 84, 27, 113, 20),
    (33, 33): (38, 73, 34, 218, 38),
    (40, 40): (134, 326, 59, 1170, 939),
    (54, 54): (48, 144, 63, 328, 94),
    (54, 64): (49, 145, 57, 344, 77),
    (55, 55): (3, 3, 102, 9, 38),
    (58, 58): (18, 18, 69, 114, 51),
    (59, 59): (16, 26, 31, 67, 26),
    (75, 75): (18, 38, 45, 108, 30),
    (75, 76): (6, 22, 22, 75, 6),
    (75, 81): (14, 24, 34, 77, 16),
    (82, 82): (9, 17, 45, 58, 23),
    (83, 83): (14, 46, 28, 83, 15),
}
"""Sheets, columns, special cases, rows and ways of each script, by the first row that has it."""
DIFFERENT = {
    (33, 33): 1,
    (40, 40): 2,
}
"""Sheets where the bytes leave the table, each marked as not certain: a
call_deep from the start saves no return, so where its callee goes back to is not known."""


@pytest.fixture(scope="module")
def distinct(combat_models):
    """One row per script."""
    found = {}
    for key, (program, model) in combat_models.items():
        found.setdefault(script.asm.assemble(program).data, (key, program, model))
    return list(found.values())


def counts(model):
    sheets = {sheet.id: sheet for sheet in model.sheets}
    cases = {case.id for case in model.specials}
    for other in model.others:
        if isinstance(other, combat_model.Sheet):
            sheets.setdefault(other.id, other)
        else:
            cases.add(other.id)
    both = [*model.sheets, *[one for one in model.others if isinstance(one, combat_model.Sheet)]]
    return (
        len(sheets),
        sum(len(sheet.columns) for sheet in sheets.values()),
        len(cases),
        sum(len(sheet.rows) for sheet in sheets.values()),
        sum(len(sheet.ways) for sheet in both),
    )


@pytest.mark.timeout(TIMEOUT)
def test_nothing_of_any_overlay_is_dropped(distinct):
    for key, program, model in distinct:
        assert combat_testing.missing(program, model) == [], key
        assert combat_testing.wrong_passed(program, model) == [], key
        for sheet in model.sheets:
            for number, column in enumerate(sheet.columns):
                assert column.elsewhere or sum(shares(sheet, number)) == 32, key


@pytest.mark.timeout(TIMEOUT)
def test_the_overlays_have_these_sheets(distinct):
    got = {key: counts(model) for key, _, model in distinct}
    assert got == PINNED


@pytest.mark.timeout(TIMEOUT)
def test_the_bytes_play_what_the_table_says(distinct):
    got = {}
    for key, program, model in distinct:
        found = {
            difference.sheet
            for difference in combat_testing.column_differences(program, model, alike=2)
        }
        if found:
            assert found <= {sheet.id for sheet in all_sheets(model) if doubted(sheet)}, key
            got[key] = len(found)
    assert got == DIFFERENT


@pytest.mark.timeout(TIMEOUT)
def test_the_way_of_every_sheet_leads_to_it(distinct):
    for key, program, model in distinct:
        assert combat_testing.lost_ways(program, model) == [], key
