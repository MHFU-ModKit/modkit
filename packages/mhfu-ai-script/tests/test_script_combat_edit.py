# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu_ai_script import (
    asm,
    build,
    check,
    combat,
    combat_edit,
    draw,
    edit,
    editset,
    graph,
    ir,
    source,
)
from mhfu_ai_script.combat_edit import FULL, GONE, ColumnEdit
from mhfu_ai_script.doc import DocError
from mhfu_ai_script.editset import EditSet
from mhfu_ai_script.testing import plain, program_of


def enter(main=0, sub=1):
    return edit.insn("enter", main, sub, 0)


def end(kind=0):
    return edit.insn("end", kind)


def pick(*weights, shift=None):
    """A random whose branch `k` plays `(1, k)`."""
    arms = [(weight, [enter(1, number)]) for number, weight in enumerate(weights)]
    return edit.random(arms) if shift is None else edit.random(arms, shift=shift)


def world(*body, **routines):
    """A program of `base_0`, which may end as a return does too, and called routines; its
    randoms in order."""
    lists = {"base": ["base_0"], "ret": ["base_0"], "call": list(routines)}
    program = program_of({"base_0": list(body), **routines}, {"h0": lists})
    blocks = [node for node in program.nodes() if isinstance(node, ir.Block)]
    return program, [block for block in blocks if block.opcode.name.startswith("random")]


def put(program, cells, combos=None, **more):
    edit_set = EditSet.from_lift(program)
    edit_set.combos = combos or {}
    edit_set.cells = {key: ColumnEdit(shares) for key, shares in cells.items()}
    for name, value in more.items():
        setattr(edit_set, name, value)
    return editset.apply(program, edit_set)


def now(got, block):
    return [share.now for share in got.shares[block.id]]


def codes(got):
    return [finding.code for finding in got.findings]


def played(got, block):
    """What the table of the changed program shows for a column: share of 32 by its moves."""
    for sheet in combat.read(got.program).sheets:
        for at, column in enumerate(sheet.columns):
            if column.pick == block.id:
                return {
                    tuple(
                        (step.main, step.sub) for step in row.combo.steps if hasattr(step, "sub")
                    ): (
                        row.cells[at].share * 32,
                        row.cells[at].ends,
                    )
                    for row in sheet.rows
                    if at in row.cells
                }
    raise AssertionError(block.id)


# ---- shares


def test_the_others_make_room_as_the_game_shared_them():
    program, (block,) = world(pick(8, 6, 2, 10, 2, 4), end())
    got = put(program, {block.id: {block.arms[0].id: 13}})
    assert now(got, block) == [13, 5, 2, 8, 1, 3] and codes(got) == []
    assert [share.was for share in got.shares[block.id]] == [8, 6, 2, 10, 2, 4]
    assert [share.typed for share in got.shares[block.id]] == [True] + [False] * 5
    assert [share for share, _ in played(got, block).values()] == [13, 5, 2, 8, 1, 3]


def test_the_program_it_starts_from_is_untouched():
    program, (block,) = world(pick(16, 16), end())
    before = plain(program.item("base_0").body)
    got = put(program, {block.id: {block.arms[0].id: 1, "mine": 2}}, {"mine": ("2,2",)})
    assert plain(program.item("base_0").body) == before
    assert got.touched == ("base_0",)


def test_cells_that_say_what_is_there_change_no_bytes():
    program, (block,) = world(pick(20, 12), end())
    got = put(program, {block.id: {block.arms[0].id: 20}})
    assert asm.assemble(got.program).data == asm.assemble(program).data


@given(st.data())
def test_every_draw_goes_where_it_is_set(data):
    cuts = sorted(data.draw(st.lists(st.integers(0, 32), min_size=1, max_size=12)))
    weights = [high - low for low, high in zip([0, *cuts], [*cuts, 32], strict=True)]
    program, (block,) = world(pick(*weights), end())
    chosen = data.draw(st.sets(st.sampled_from(range(len(weights))), min_size=1))
    set_ = {block.arms[number].id: data.draw(st.integers(0, 12)) for number in sorted(chosen)}
    got = put(program, {block.id: set_})
    rest = [weight for number, weight in enumerate(weights) if number not in chosen]
    left = 32 - sum(set_.values())
    if left < 0 or (left and not any(rest)):
        assert codes(got) == [FULL] and not got.shares
        return
    shares = got.shares[block.id]
    assert draw.leaves(ir.Index(got.program).node(block.id)) == {one.arm: one.now for one in shares}
    assert sum(one.now for one in shares) == 32
    assert {one.key: one.now for one in shares if one.typed} == set_
    free = [(one.was, one.now) for one in shares if not one.typed]
    assert all(after == 0 for was, after in free if not was)
    # the smaller one may be a draw ahead, where a third is kept at 1
    assert all(high[1] >= low[1] - 1 for high in free for low in free if high[0] > low[0])


@given(st.integers(0, 32), st.integers(0, 32), st.integers(1, 31), st.booleans())
def test_a_column_split_in_two_is_one_column(first, second, outer, deep):
    left = edit.random([(10, [enter(2, 0)]), (22, [enter(2, 1)])])
    right = edit.random([(outer, [enter(2, 2)]), (32 - outer, [enter(2, 3)])])
    arms = [(outer, [left]), (32 - outer, [right])]
    top = edit.random([(32, [edit.random(arms)]), (0, [enter(2, 4)])] if deep else arms)
    program, randoms = world(top, end())
    leaves = list(draw.leaves(randoms[0]))
    got = put(program, {randoms[0].id: {leaves[0]: first, leaves[2]: second}})
    if first + second > 32:
        assert codes(got) == [FULL]
        return
    if GONE in codes(got) or FULL in codes(got):
        assert not any(draw.leaves(randoms[0])[leaf] for leaf in leaves[1::2])
        return
    after = draw.leaves(ir.Index(got.program).node(randoms[0].id))
    assert after == {one.arm: one.now for one in got.shares[randoms[0].id]}
    assert (after[leaves[0]], after[leaves[2]]) == (first, second) and sum(after.values()) == 32


def test_a_new_combo_goes_into_a_split_column():
    inner = edit.random([(10, [enter(2, 0)]), (22, [enter(2, 1)])])
    program, randoms = world(edit.random([(16, [inner]), (16, [enter(2, 2)])]), end())
    got = put(program, {randoms[0].id: {"mine": 8}}, {"mine": ("3,3",)})
    assert {key: share for key, (share, _) in played(got, randoms[0]).items()} == {
        ((2, 0),): 8,
        ((2, 1),): 4,
        ((2, 2),): 12,
        ((3, 3),): 8,
    }


def test_a_group_at_nothing_shows_its_combos_and_takes_shares_again():
    inner = edit.random([(10, [enter(2, 0)]), (22, [enter(2, 1)])])
    program, randoms = world(edit.random([(16, [inner]), (16, [enter(2, 2)])]), end())
    combos = [arm.id for arm in inner.arms]
    got = put(program, {randoms[0].id: dict.fromkeys(combos, 0)})
    moves = [((2, 0),), ((2, 1),), ((2, 2),)]
    assert [played(got, randoms[0])[move][0] for move in moves] == [0, 0, 32]
    again = put(got.program, {randoms[0].id: {combos[1]: 8}})
    assert [played(again, randoms[0])[move][0] for move in moves] == [0, 8, 24]


def test_shares_start_from_the_other_edits():
    program, (block,) = world(pick(16, 16), end())
    nodes = {
        block.arms[0].id: editset.NodeEdit({"weight": 24}),
        block.arms[1].id: editset.NodeEdit({"weight": 8}),
    }
    inserts = {
        "u1": editset.Insert(editset.Anchor("into", block.id), arm=ir.Arm(1, {"weight": 0}, []))
    }
    got = put(program, {block.id: {"u1.0": 16}}, nodes=nodes, inserts=inserts)
    assert now(got, block) == [12, 4, 16]


# ---- combos


def test_a_new_combo_ends_as_most_of_the_column_does():
    arms = [(20, [enter(1, 1), end(3)]), (6, [enter(1, 2)]), (6, [enter(1, 3)])]
    program, (block,) = world(edit.random(arms), end())
    got = put(program, {block.id: {"mine": 4}}, {"mine": ("2,2", "set_var 1 7", "2,3")})
    after = played(got, block)
    assert after[(2, 2), (2, 3)] == (4, after[((1, 1),)][1])
    assert after[((1, 1),)][1] != after[((1, 2),)][1]


def test_a_new_combo_may_end_itself():
    program, (block,) = world(pick(16, 16), end())
    got = put(program, {block.id: {"mine": 4}}, {"mine": ("2,2", "end 3")})
    body = ir.Index(got.program).node(f"{block.id}/mine.0").body
    assert [node.opcode.name for node in body] == ["enter", "end"]


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ([enter(1, 2)], ("1,2",)),
        ([enter(1, 2), edit.insn("set_var", 1, 7)], ("1,2", "set_var 1 7")),
        ([enter(1, 2), end(3), enter(1, 3)], ("1,2", "end return_ret")),
    ],
)
def test_a_branch_as_the_steps_of_a_combo(body, want):
    arms = [(8, [enter(1, 1)]), (8, [enter(1, 4)]), (16, body)]
    program, (block,) = world(edit.random(arms), end())
    steps = combat_edit.steps_of(program, [block.arms[2].id])
    assert steps == want
    got = put(program, {block.id: {"mine": 16, block.arms[2].id: 0}}, {"mine": steps})
    made = ir.Index(got.program).node(f"{block.id}/mine.0").body
    texts = [[line.text for line in source.render_nodes(nodes)] for nodes in (made, body)]
    assert texts[0] == texts[1][: len(made)]


def test_a_branch_that_runs_on_where_the_others_end():
    arms = [(20, [enter(1, 1), end(3)]), (12, [enter(1, 2)])]
    program, (block,) = world(edit.random(arms), end())
    run_on, ends = block.arms[1].id, block.arms[0].id
    assert combat_edit.steps_of(program, [run_on]) == ("1,2", "end base")
    assert combat_edit.steps_of(program, [ends]) == ("1,1",)
    with pytest.raises(edit.EditError, match="does not end as"):
        combat_edit.steps_of(program, [run_on, ends])


def unfolded(program, block):
    """The steps of the combos of a column as the sheet has them, by the first branch."""
    sheet = next(
        sheet for sheet in combat.read(program).sheets if sheet.columns[0].pick == block.id
    )
    out = {}
    for row in sheet.rows:
        arms = [one.node for one in row.cells[0].weights]
        out[arms[0]] = combat_edit.steps_of(program, arms, row.combo)
    return [out.get(arm.id) for arm in block.arms]


def test_a_call_is_what_it_does():
    shared = {
        "plain": [enter(1, 1), edit.insn("set_var", 1, 7), end(1)],
        "picks": [pick(16, 16), end(1)],
        "leaves": [enter(1, 2), end(0)],
    }
    arms = [(8, [edit.insn("call", number), enter(3, 3)]) for number in range(3)]
    program, (block, _) = world(edit.random([*arms, (8, [enter(4, 4)])]), end(), **shared)
    assert unfolded(program, block) == [
        ("1,1", "set_var 1 7", "3,3"),
        ("call 1", "3,3"),
        ("1,2", "end base"),
        ("4,4",),
    ]


def test_a_call_in_a_call_is_what_it_does():
    """The second deep call saves no return, so `inner` comes back to `call_0`."""
    routines = {
        "base_0": [edit.random([(16, [edit.insn("call", 0)]), (16, [enter(4, 4)])]), end()],
        "call_0": [edit.insn("call_deep", 0, 0), enter(3, 3), end(1)],
        "outer": [edit.insn("call_deep", 0, 1), enter(5, 5), end(2)],
        "inner": [enter(1, 1), end(2)],
    }
    lists = {"base": ["base_0"], "call": ["call_0"], "deep0": ["outer", "inner"]}
    program = program_of(routines, {"h0": lists})
    (block,) = (node for node in program.nodes() if isinstance(node, ir.Block))
    plays, _ = unfolded(program, block)
    assert plays == ("1,1", "3,3")


def test_a_call_that_may_not_come_back_stays_a_call():
    deep = edit.insn("call_deep", 0, 0)
    routines = {
        "base_0": [edit.random([(16, [deep, enter(2, 2)]), (16, [enter(4, 4)])]), end()],
        "deep_0": [enter(1, 1), end(2)],
    }
    program = program_of(routines, {"h0": {"base": ["base_0"], "deep0": ["deep_0"]}})
    (block,) = (node for node in program.nodes() if isinstance(node, ir.Block))
    assert unfolded(program, block)[0] == ("call_deep 0 0", "2,2")


def test_a_call_of_new_code_goes_by_its_name():
    known = [edit.if_("if_latch", then=[edit.insn("call", 0)]), pick(16, 16), end()]
    program, (block,) = world(*known, known=[enter(2, 2), end(1)])
    edit_set = EditSet.from_lift(program)
    edit_set.routines["mine"] = [pick(8, 24), end(1)]
    edit_set.inserts["u1"] = editset.Insert(
        editset.Anchor("before", block.arms[0].id), [edit.insn("call", ir.Sym("mine"))]
    )
    made = editset.apply(program, edit_set).program
    steps = unfolded(made, ir.Index(made).node(block.id))[0]
    assert steps == ("call @mine", "1,0")
    edit_set.combos["own"] = steps
    edit_set.cells[block.id] = ColumnEdit({"own": 8})
    got = editset.apply(program, edit_set)
    assert not codes(got)
    (call, *_) = ir.Index(got.program).node(f"{block.id}/own.0").body
    assert call.args == {"routine": 1}


def test_only_a_plain_enter_is_a_pair():
    nodes = [enter(3, 3), edit.insn("enter", 3, 3, 1), edit.insn("set_var", 1, 7)]
    assert combat_edit.lines(nodes) == ("3,3", "enter 3 3 1", "set_var 1 7")


def test_a_branch_that_asks_has_no_steps():
    asks = edit.if_("if_latch", then=[enter(1, 1)])
    program, (block,) = world(edit.random([(16, [enter(1, 1)]), (16, [asks])]), end())
    with pytest.raises(edit.EditError, match="decides on its way"):
        combat_edit.steps_of(program, [block.arms[1].id])


@pytest.mark.parametrize(("weight", "why"), [(12, "goes on into another table"), (20, "")])
def test_what_goes_on_into_another_table_is_no_list_of_steps(weight, why):
    first = edit.random([(weight, [enter(1, 1)]), (32 - weight, [enter(1, 2), end(3)])])
    program, (block, _) = world(first, pick(16, 16), end())
    if why:
        with pytest.raises(edit.EditError, match=why):
            combat_edit.steps_of(program, [block.arms[0].id])
    else:
        assert combat_edit.steps_of(program, [block.arms[0].id]) == ("1,1",), "as a new one does"


def test_what_goes_on_into_another_table_is_not_copied_into_a_column():
    first = edit.random([(32, [enter(4, 4)])])
    program, (block, other, _) = world(
        edit.if_("if_latch", then=[pick(16, 16), end()], else_=[first, pick(16, 16), end()])
    )
    got = put(program, {block.id: {other.arms[0].id: 8}})
    assert codes(got) == ["CELL_FULL"] and "goes on into another table" in got.findings[0].message
    assert got.program.routines()[0].body == program.routines()[0].body


def test_what_stands_behind_a_table_is_a_part_of_the_way_out():
    there = [edit.random([(32, [enter(4, 4)])]), enter(6, 6), end(3)]
    program, (block, other) = world(edit.if_("if_latch", then=[pick(16, 16)], else_=there), end())
    assert combat_edit.steps_of(program, [other.arms[0].id]) == ("4,4",)
    got = put(program, {block.id: {other.arms[0].id: 8}})
    arm = ir.Index(got.program).node(f"{block.id}/{other.arms[0].id}.0")
    assert combat_edit.lines(arm.body) == ("4,4", "6,6", "end return_ret")


def test_a_combo_ends_as_most_did_before_the_shares_were_changed():
    arms = [(20, [enter(1, 1), end()]), (12, [enter(1, 2), end(3)])]
    program, (block,) = world(edit.random(arms), end())
    first, second = (arm.id for arm in block.arms)
    got = put(program, {block.id: {second: 24}})
    was = {share.arm: share.was for share in got.shares[block.id]}
    assert combat_edit.steps_of(got.program, [first], was=was) == ("1,1",)
    steps = combat_edit.steps_of(got.program, [second], was=was)
    assert steps == ("1,2", "end return_ret")
    made = put(program, {block.id: {second: 0, "mine": 24}}, {"mine": steps})
    body = ir.Index(made.program).node(f"{block.id}/mine.0").body
    assert combat_edit.lines(body) == ("1,2", "end return_ret")


def test_a_combo_that_calls_what_is_gone_stops_no_other_column():
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16)], else_=[pick(16, 16)]), end(), call_0=[end(1)]
    )
    combos = {"roar": ("1,1", "call @gone"), "bite": ("1,1", "call @call_0")}
    cells = {block.id: {"roar": 4}, other.id: {"bite": 4}}
    got = put(program, cells, combos)
    assert codes(got) == ["CELL_GONE"] and "calls gone, which is gone" in got.findings[0].message
    assert now(got, other) == [14, 14, 4] and block.id not in got.shares


@pytest.mark.parametrize(
    ("line", "ends"),
    [("end base", True), ("end 3", True), ("1,2", False), ("set_var 1 7", False), ("bite", False)],
)
def test_which_step_ends_a_combo(line, ends):
    assert combat_edit.is_ending(line) == ends


def test_what_a_combo_took_the_place_of_is_kept_in_the_file():
    column = ColumnEdit({"75:00000002": 0, "75:00000003": 0, "mine": 8, "yours": 4})
    column.given = {"75:00000002": "mine"}
    data = combat_edit.column_data({"75:00000001": column})
    assert data["75:00000001"]["75:00000002"] == "mine"
    (again,) = combat_edit.columns(data).values()
    assert again == column
    assert again.without("yours").shares == {"75:00000002": 0, "75:00000003": 0, "mine": 8}
    assert again.without("mine") == ColumnEdit({"75:00000003": 0, "yours": 4})
    assert column.shares["mine"] == 8, "the one it is made from stays"


@pytest.mark.parametrize("share", ["said", "75:00000009", "", 33, True])
def test_a_share_that_is_neither_draws_nor_a_combo_is_refused(share):
    with pytest.raises(DocError):
        combat_edit.columns({"75:00000001": {"75:00000002": share}})
    with pytest.raises(DocError):
        combat_edit.columns({"75:00000001": {"mine": "yours"}})


def test_a_combo_from_another_column_keeps_its_way_out():
    there = [edit.random([(32, [enter(4, 4)])]), end(3)]
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16), end()], else_=there), end()
    )
    got = put(program, {block.id: {other.arms[0].id: 8}})
    arm = ir.Index(got.program).node(f"{block.id}/{other.arms[0].id}.0")
    assert [(node.opcode.name, node.args) for node in arm.body] == [
        ("enter", {"main": 4, "sub": 4, "gate": 0}),
        ("end", {"kind": 3}),
    ]


def test_a_way_out_leads_out_of_the_blocks_around():
    there = [edit.random([(32, [enter(4, 4)])]), end(3)]
    program, (block, other) = world(edit.if_("if_latch", then=[pick(16, 16)], else_=there), end())
    got = put(program, {other.id: {block.arms[0].id: 8}})
    arm = ir.Index(got.program).node(f"{other.id}/{block.arms[0].id}.0")
    assert [(node.opcode.name, node.args.get("kind")) for node in arm.body] == [
        ("enter", None),
        ("end", 0),
    ]


def test_a_combo_of_a_repeat_has_no_way_out():
    there = [edit.repeat(2, [edit.random([(32, [enter(4, 4)])])]), end(3)]
    program, (block, other) = world(edit.if_("if_latch", then=[pick(16, 16)], else_=there), end())
    got = put(program, {block.id: {other.arms[0].id: 8}})
    arm = ir.Index(got.program).node(f"{block.id}/{other.arms[0].id}.0")
    assert [node.opcode.name for node in arm.body] == ["enter"]


def test_a_combo_that_ends_as_the_column_does_takes_no_ending():
    there = [edit.random([(32, [enter(4, 4)])]), end()]
    program, (block, other) = world(edit.if_("if_latch", then=[pick(16, 16)], else_=there), end())
    got = put(program, {block.id: {other.arms[0].id: 8}})
    arm = ir.Index(got.program).node(f"{block.id}/{other.arms[0].id}.0")
    assert [node.opcode.name for node in arm.body] == ["enter"]


def test_a_copied_combo_stays_where_it_was():
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16)], else_=[pick(20, 12)]), end()
    )
    ids = [node.id for node in program.nodes()]
    got = put(program, {block.id: {other.arms[0].id: 8}})
    assert [node.id for node in program.nodes()] == ids
    there = ir.Index(got.program)
    source = there.node(other.arms[0].id)
    copied = there.node(f"{block.id}/{other.arms[0].id}.0")
    assert plain(source.body) == plain(copied.body) == plain(other.arms[0].body)
    assert [node.id for node in source.body] == [node.id for node in other.arms[0].body]
    assert copied.body[0].id not in ids


def test_a_copy_is_of_what_the_other_edits_left():
    inside = pick(16, 16)
    program, (block, other, inner) = world(
        edit.if_(
            "if_latch", then=[pick(16, 16)], else_=[edit.random([(32, [inside, enter(5, 5)])])]
        ),
        end(),
    )
    source = other.arms[0].id
    got = put(program, {inner.id: {inner.arms[0].id: 30}, block.id: {source: 8}})
    copied = ir.Index(got.program).node(f"{block.id}/{source}.0")
    assert draw.weights(copied.body[0]) == [16, 16] and now(got, inner) == [30, 2]


def test_new_combos_come_in_the_order_a_file_has():
    program, (block,) = world(pick(16, 16), end())
    combos = {"b": ("2,2",), "a": ("2,3",)}
    edit_set = EditSet.from_lift(program)
    edit_set.combos, edit_set.cells = combos, {block.id: ColumnEdit({"b": 4, "a": 4})}
    again = EditSet.from_data(1, edit_set.to_data())
    images = [asm.assemble(editset.apply(program, one).program).data for one in (edit_set, again)]
    assert images[0] == images[1]


def test_what_changes_is_new_code():
    program, (block,) = world(pick(16, 8, 8), end())
    got = put(program, {block.id: {block.arms[1].id: 8, block.arms[2].id: 0}})
    after = ir.Index(got.program).node(block.id)
    assert after.pc == block.pc and [arm.pc is None for arm in after.arms] == [True, False, True]
    assert [arm.origin for arm in after.arms] == [block.arms[0].id, None, block.arms[2].id]
    assert [found.code for found in check.check(got.program)] == ["WEIGHT_ZERO"]
    assert graph.moved_branches(got) == {block.arms[0].id, block.arms[2].id}


def test_a_share_of_nothing_is_meant():
    program, (block,) = world(pick(16, 8, 8), end())
    edit_set = EditSet.from_lift(program)
    edit_set.cells = {block.id: ColumnEdit({block.arms[2].id: 0})}
    assert build.Built.from_lift(program, edit_set).findings == []
    more = put(program, {block.id: {"mine": 4}}, {"mine": ("2,2",)})
    after = ir.Index(more.program).node(block.id)
    assert (after.pc, after.origin) == (None, block.id)


def test_a_combo_whose_column_is_deleted_comes_from_the_game():
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16)], else_=[pick(32)]), end()
    )
    gone = {other.id: editset.NodeEdit(delete=True)}
    got = put(program, {block.id: {other.arms[0].id: 8}}, nodes=gone)
    assert now(got, block) == [12, 12, 8] and codes(got) == []


def test_thirteen_combos_give_up_the_last_that_never_plays():
    program, (block,) = world(pick(*[4] * 5, 0, 2, 2, 0, 2, 2, 4, 0), end())
    combos = {"a": ("2,2",), "b": ("2,3",), "c": ("2,4",)}
    for count, gone in ((1, {8}), (2, {8, 5}), (3, {8, 5, 12})):
        new = dict.fromkeys(list(combos)[:count], 1)
        got = put(program, {block.id: {block.arms[12].id: 0} | new}, combos)
        left = {arm.id for arm in ir.Index(got.program).node(block.id).arms}
        assert len(left) == draw.ARMS
        assert {at for at, arm in enumerate(block.arms) if arm.id not in left} == gone


def test_a_column_in_a_combo_that_made_room():
    inside = pick(16, 16)
    arms = [(3, [enter(1, number)]) for number in range(10)]
    arms += [(1, [enter(1, 10)]), (1, [enter(1, 11)]), (0, [inside, enter(5, 5)])]
    program, (block, inner) = world(edit.random(arms), end())
    got = put(program, {block.id: {"mine": 1}, inner.id: {inner.arms[0].id: 4}}, {"mine": ("2,2",)})
    assert list(got.shares) == [block.id] and codes(got) == [GONE]


@pytest.mark.parametrize("weights", [[2] * 12 + [8], [2] * 11 + [10, 0]])
def test_a_full_column_stays_as_it_is(weights):
    program, (block,) = world(pick(*weights), end())
    got = put(program, {block.id: {"a": 1, "b": 1}}, {"a": ("2,2",), "b": ("2,3",)})
    assert codes(got) == [FULL] and not got.shares
    assert asm.assemble(got.program).data == asm.assemble(program).data


# ---- what does not fit


@pytest.mark.parametrize("lines", [(), ("no_such 1",)])
def test_a_combo_that_cannot_be_read(lines):
    program, (block,) = world(pick(16, 16), end())
    got = put(program, {block.id: {"mine": 4}}, {"mine": lines})
    assert codes(got) == [GONE] and "'mine'" in got.findings[0].message


def test_what_does_not_fit_is_told_and_the_rest_is_done():
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16)], else_=[pick(20, 12)]), end()
    )
    got = put(
        program,
        {
            block.id: {"1:00000001": 4, block.arms[0].id: 8},
            other.id: {other.arms[0].id: 8},
            "1:00000002": {"mine": 4},
        },
    )
    assert sorted(codes(got)) == [GONE, GONE] and now(got, other) == [8, 24]
    assert {finding.level for finding in got.findings} == {"warning"}
    assert list(got.shares) == [other.id]


def test_an_ending_of_another_routine_does_not_fit():
    there = [edit.random([(32, [enter(4, 4)])]), end(1)]
    program, (block, other) = world(pick(16, 16), end(), call_0=there)
    got = put(program, {block.id: {other.arms[0].id: 8}})
    assert codes(got) == [FULL] and "end return belongs to call" in got.findings[0].message
    combos = {"mine": ("2,2", "end 1")}
    assert codes(put(program, {block.id: {"mine": 8}}, combos)) == [FULL]


def test_a_combo_with_a_choice_by_other_bits_is_not_copied():
    shifted = edit.random([(16, []), (16, [])], shift=5)
    program, (block, other, _) = world(
        edit.if_(
            "if_latch", then=[pick(16, 16)], else_=[edit.random([(32, [shifted, enter(3, 3)])])]
        ),
        end(),
    )
    got = put(program, {block.id: {other.arms[0].id: 8}})
    assert codes(got) == [FULL] and "random_shifted inside random" in got.findings[0].message


def test_a_part_of_a_choice_is_no_column():
    inner = edit.random([(16, [enter(2, 0)]), (16, [enter(2, 1)])])
    program, (outer, part) = world(edit.random([(16, [enter(2, 2)]), (16, [inner])]), end())
    got = put(program, {part.id: {part.arms[0].id: 8}})
    assert codes(got) == [GONE] and outer.id in got.findings[0].message


def test_what_is_no_combo():
    inner = edit.random([(16, [enter(2, 0)]), (16, [enter(2, 1)])])
    test = edit.if_("if_latch", then=[pick(16, 16)], else_=[edit.random([(32, [inner])])])
    program, (block, other, _) = world(test, end())
    assert codes(put(program, {block.id: {other.arms[0].id: 8}})) == [GONE]
    program, (block,) = world(edit.if_("if_latch", then=[pick(16, 16)], else_=[enter()]), end())
    (branch,) = program.item("base_0").body[0].arms
    assert codes(put(program, {block.id: {branch.id: 8}})) == [GONE]


def test_a_combo_taken_out_of_its_column_stays_out():
    program, (block,) = world(pick(16, 8, 8), end())
    nodes = {
        block.arms[0].id: editset.NodeEdit({"weight": 24}),
        block.arms[1].id: editset.NodeEdit(delete=True),
    }
    got = put(program, {block.id: {block.arms[1].id: 4}}, nodes=nodes)
    assert codes(got) == [GONE]


@pytest.mark.parametrize("shares", [(20, 20), (4, 4)])
def test_shares_that_cannot_add_up(shares):
    program, (block,) = world(pick(16, 16), end())
    ids = [arm.id for arm in block.arms]
    got = put(program, {block.id: dict(zip(ids, shares, strict=True))})
    assert codes(got) == [FULL]


def test_a_choice_by_other_bits_takes_shares_but_no_combos():
    program, (block,) = world(pick(16, 16, shift=5), end())
    got = put(program, {block.id: {block.arms[0].id: 4}})
    assert now(got, block) == [4, 28]
    assert codes(put(program, {block.id: {"mine": 4}}, {"mine": ("2,2",)})) == [FULL]


def test_a_choice_around_one_by_other_bits_stays():
    inner = edit.random([(16, [edit.insn("set_var", 1, 1)]), (16, [])], shift=5)
    program, randoms = world(edit.random([(16, [enter(1, 1)]), (16, [inner, enter(1, 2)])]), end())
    got = put(program, {randoms[0].id: {randoms[0].arms[0].id: 4}})
    assert codes(got) == [FULL]
    deep = edit.if_("if_latch", then=[edit.random([(16, []), (16, [])], shift=5)], else_=[])
    program, randoms = world(edit.random([(16, [enter(1, 1)]), (16, [deep, enter(1, 2)])]), end())
    got = put(program, {randoms[0].id: {randoms[0].arms[0].id: 4}})
    assert codes(got) == [FULL]


def test_a_message_says_which_column():
    program, _ = world(pick(16, 16), end())
    edit_set = EditSet.from_lift(program)
    edit_set.cells["1:00000001"] = ColumnEdit({"x": 1}, "calm > near")
    (finding,) = editset.apply(program, edit_set).findings
    assert str(finding).count("calm > near") == 1 and finding.code == GONE


# ---- as data


def edited():
    return EditSet(
        1,
        "0" * 40,
        combos={"mine": ("2,2", "set_var 1 7")},
        cells={"1:00000010": ColumnEdit({"1:00000013": 4, "mine": 0}, "near")},
        notes={"1:00000010": "why"},
    )


def test_data_round_trip():
    data = edited().to_data()
    assert data["combo"] == {"mine": ["2,2", "set_var 1 7"]}
    assert data["cells"] == {"1:00000010": {"said": "near", "1:00000013": 4, "mine": 0}}
    assert EditSet.from_data(1, data) == edited()


@pytest.mark.parametrize(
    ("section", "value", "said"),
    [
        ("combo", {"said": ["1,1"]}, "no name"),
        ("combo", {"1:00000010": ["1,1"]}, "no name"),
        ("combo", {"u1.0": ["1,1"]}, "no name"),
        ("combo", {" ": ["1,1"]}, "no name"),
        ("combo", {"mine": []}, "no steps"),
        ("combo", {"mine": ["no_such 1"]}, "no_such"),
        ("combo", {"mine": ["rng_step\nrng_step"]}, "no plain instruction"),
        ("combo", {"mine": [4]}, "a step of"),
        ("cells", {"1:00000010": {"mine": 33}}, "not 0 to 32"),
        ("cells", {"1:00000010": {"mine": -1}}, "not 0 to 32"),
        ("cells", {"1:00000010": {"mine": "4"}}, "mine"),
        ("cells", {"1:00000010": 4}, "1:00000010"),
    ],
)
def test_bad_data(section, value, said):
    data = {**EditSet(1, "0" * 40).to_data(), section: value}
    with pytest.raises(DocError, match=said):
        EditSet.from_data(1, data)


def test_names_with_a_colon():
    data = {**EditSet(1, "0" * 40).to_data(), "combo": {"phase 2: slam": ["1,1"]}}
    assert EditSet.from_data(1, data).combos == {"phase 2: slam": ("1,1",)}


def test_another_row_has_its_own_ids():
    got = edited().retarget(2)
    assert got.cells == {"2:00000010": ColumnEdit({"2:00000013": 4, "mine": 0}, "near")}
    assert got.combos == edited().combos


def test_combos_alone_change_nothing_and_are_kept():
    edit_set = EditSet(1, "0" * 40, combos={"mine": ("2,2",)})
    assert edit_set.is_empty() and not edit_set.is_blank()
    edit_set.cells["1:00000010"] = ColumnEdit(said="near")
    assert edit_set.prune().cells == {} and edit_set.is_empty()
    assert not edited().is_empty()


def test_a_copy_is_its_own():
    first = edited()
    second = first.copy()
    second.cells["1:00000010"].shares["mine"] = 9
    second.combos["other"] = ("1,1",)
    assert first == edited()


def test_reverting_takes_the_cells_along():
    program, (block, other) = world(
        edit.if_("if_latch", then=[pick(16, 16)], else_=[pick(20, 12)]), end()
    )
    edit_set = EditSet.from_lift(program)
    edit_set.cells = {one.id: ColumnEdit({one.arms[0].id: 4}) for one in (block, other)}
    editset.revert_node(edit_set, program, block.id)
    assert list(edit_set.cells) == [other.id]
    editset.revert_routine(edit_set, program, "base_0")
    assert edit_set.is_blank()


def test_taking_an_insert_out_takes_its_cells_along():
    program, (block,) = world(pick(16, 16), end())
    edit_set = EditSet.from_lift(program)
    anchor = editset.Anchor("after", block.id)
    edit_set.inserts["u1"] = editset.Insert(anchor, nodes=[pick(16, 16)])
    edit_set.cells = {
        "u1.0": ColumnEdit({"u1.1": 30, "mine": 2}),
        block.id: ColumnEdit({"u1.1": 4, block.arms[0].id: 8}),
    }
    editset.revert_insert(edit_set, "u1")
    assert edit_set.cells == {block.id: ColumnEdit({block.arms[0].id: 8})}


# ---- a table's columns


def maps(*bodies):
    """A program whose header `k` runs `bodies[k]` as its `base_0`."""
    names = ["base_0", *(f"h{number}_base_0" for number in range(1, len(bodies)))]
    lists = {f"h{number}": {"base": [name]} for number, name in enumerate(names)}
    return program_of(dict(zip(names, map(list, bodies), strict=True)), lists)


def randoms(program, routine):
    body = program.item(routine).body
    return [node for node in ir.walk(body) if isinstance(node, ir.Block) and node.arms]


def test_the_same_table_on_other_maps():
    program = maps(
        (pick(16, 16), pick(20, 12), pick(16, 16), end()),
        (enter(5, 5), pick(16, 16), pick(16, 16), end()),
        (pick(20, 12), pick(16, 16), end()),
        (pick(1, 31), end()),
    )
    here, there = randoms(program, "base_0")[2], randoms(program, "h1_base_0")[1]
    (names,) = combat_edit.on_other_maps(program, here.id)
    assert names[here.id] == there.id
    assert [names[arm.id] for arm in here.arms] == [arm.id for arm in there.arms]
    first = randoms(program, "base_0")[0]
    found = [names[first.id] for names in combat_edit.on_other_maps(program, first.id)]
    assert found == [randoms(program, "h1_base_0")[0].id, randoms(program, "h2_base_0")[1].id]


def test_a_table_in_another_situation_is_another():
    def asked(name, *more):
        return edit.if_(name, then=[pick(16, 16)], else_=[*more, enter(3, 1)])

    drawn = edit.random([(20, [enter(), pick(16, 16)]), (12, [enter(4, 1)])])
    program = maps(
        (asked("if_enraged"), drawn, end()),
        (asked("if_enraged", enter()), edit.random([(4, [enter(4, 1)])]), end()),
        (edit.if_("if_enraged", then=[enter()], else_=[pick(16, 16)]), end()),
        (asked("if_latch"), end()),
        (edit.random([(1, [enter(), pick(16, 16)]), (31, [enter(4, 1)])]), end()),
    )
    first, _, inner = (one for one in randoms(program, "base_0")[1:] if one.arms)
    found = [set(names.values()) for names in combat_edit.on_other_maps(program, first.id)]
    assert [randoms(program, "h1_base_0")[1].id in names for names in found] == [True]
    ((there,),) = [[names[inner.id]] for names in combat_edit.on_other_maps(program, inner.id)]
    assert program_routine(program, there) == "h4_base_0", "whatever the odds that lead to it"


def program_routine(program, node_id):
    return ir.Index(program).routine(node_id).name


def test_a_table_of_another_routine_is_another():
    program, (here, _) = world(pick(16, 16), end(), call_0=[pick(16, 16), end(1)])
    assert combat_edit.on_other_maps(program, here.id) == []
    assert combat_edit.on_other_maps(program, here.arms[0].id) == []


@pytest.mark.parametrize(
    ("weights", "total", "want"),
    [((8, 4, 20), 6, [4, 2]), ((8, 4, 20), 1, [1, 0]), ((0, 0, 32), 5, [3, 2])],
)
def test_a_combos_branches_share_its_part(weights, total, want):
    program, (block,) = world(pick(*weights), end())
    arms = [arm.id for arm in block.arms[:2]]
    cells = {}
    combat_edit.set_share(program, cells, block.id, block.id, arms, total, "near")
    assert cells == {block.id: ColumnEdit(dict(zip(arms, want, strict=True)), "near")}
    assert combat_edit.share_of(block, [*arms, "mine"]) == sum(weights[:2])
    combat_edit.set_share(program, cells, block.id, block.id, arms[:1], None)
    assert cells == {block.id: ColumnEdit({arms[1]: want[1]}, "near")}
    combat_edit.set_share(program, cells, block.id, block.id, arms[1:], None)
    assert cells == {}


def test_more_than_there_is_sets_nothing():
    program = maps((pick(16, 16), end()), (enter(5, 5), pick(16, 16), end()))
    here, there = randoms(program, "base_0")[0], randoms(program, "h1_base_0")[0]
    first, second = (arm.id for arm in here.arms)
    was = {there.id: ColumnEdit({there.arms[0].id: 30})}
    cells = {name: column.copy() for name, column in was.items()}
    with pytest.raises(combat_edit.Misfit, match="adds up to 33 of 32") as error:
        combat_edit.set_share(program, cells, here.id, here.id, [second], 3)
    assert error.value.code == combat_edit.FULL and cells == was, "on no map"
    combat_edit.set_share(program, cells, here.id, here.id, [second], 2)
    assert cells[here.id].shares == {second: 2} and first not in cells[here.id].shares


def test_a_share_counts_on_every_map_by_the_names_of_the_document():
    program = maps((pick(16, 16), end()), (enter(5, 5), pick(16, 16), end()), (pick(1, 31), end()))
    here, there = randoms(program, "base_0")[0], randoms(program, "h1_base_0")[0]
    cells = {"mine": ColumnEdit({"x": 1})}
    found = (program, cells, here.id)
    combat_edit.set_share(*found, here.id, [here.arms[0].id], 9, called="<{}>".format)
    named = {f"<{one.id}>": ColumnEdit({f"<{one.arms[0].id}>": 9}) for one in (here, there)}
    assert cells == {"mine": ColumnEdit({"x": 1})} | named
    combat_edit.drop_shares(*found, [], called="<{}>".format)
    assert cells == {"mine": ColumnEdit({"x": 1})} | named
    combat_edit.drop_shares(*found, [here.id], called="<{}>".format)
    assert cells == {"mine": ColumnEdit({"x": 1})}
    with pytest.raises(KeyError):
        combat_edit.set_share(*found, here.arms[0].id, [], 9)


def test_a_table_says_which_columns_are_locked():
    shifted = edit.random([(16, [pick(16, 16, shift=3)]), (16, [enter()])])
    nested = edit.if_("if_enraged", then=[pick(8, 24)], else_=[enter(3, 1)])
    cases = [pick(8, 24)], [shifted], [enter(3, 3)], [nested]
    table = edit.switch("switch_range", cases=[(body,) for body in cases])
    program, _ = world(table, end())
    sheet = next(one for one in combat.read(program).sheets if one.id == table.id)
    said = combat_edit.locks(ir.Index(program), sheet)
    assert said[0] == ""
    assert "other bits" in said[1]
    assert "one combo only" in said[2]
    assert "tables of its own" in said[3]


def test_a_draw_that_decided_before_locks_its_column():
    before = edit.random([(16, [edit.insn("set_var", 1, 1)]), (16, [enter(3, 1), end()])])
    program, blocks = world(before, pick(8, 24), end())
    sheets = {one.id: one for one in combat.read(program).sheets}
    (said,) = combat_edit.locks(ir.Index(program), sheets[blocks[1].id])
    assert "the same draw decided something before" in said


def test_only_a_columns_own_branches_may_stand_at_nought():
    nested = edit.if_("if_enraged", then=[pick(16, 16)])
    program, (outer, part, low) = world(
        edit.random([(16, [pick(16, 16)]), (16, [nested, enter(2, 2)])]), end()
    )
    edit_set = EditSet.from_lift(program)
    shares = {part.arms[0].id: 0, part.arms[1].id: 0}
    edit_set.cells = {outer.id: ColumnEdit(shares)}
    for arm, weight in zip(low.arms, (0, 32), strict=True):
        edit_set.node(arm.id).args["weight"] = weight
    found = build.Built.from_lift(program, edit_set).findings
    zeros = [check.node_of(one) for one in found if one.code == "WEIGHT_ZERO"]
    assert zeros == [low.arms[0].id]


# ---- the game's scripts


def columns(program):
    """The weights of every column that is a random, by both their ids."""
    out = {}
    for sheet in combat.read(program).sheets:
        for at, column in enumerate(sheet.columns):
            cells = [row.cells[at] for row in sheet.rows if at in row.cells]
            if column.pick:
                out[column.pick] = {one.node: one for cell in cells for one in cell.weights}
    return out


@pytest.mark.parametrize("overlay", [2, 14, 15, 17, 20, 21, 33, 40, 54, 59, 75, 82, 83])
def test_every_column_of_the_game_takes_a_share(game, overlay):
    lifted = build.lift_row(game, overlay, overlay)
    found = columns(lifted)
    edit_set = EditSet.from_lift(lifted)
    for number, (block, weights) in enumerate(found.items()):
        names = list(weights)
        edit_set.cells[block] = ColumnEdit({names[number % len(names)]: number % 33})
    got = editset.apply(lifted, edit_set)
    assert set(codes(got)) <= {FULL}
    assert len(got.shares) >= 0.9 * len(found)
    image = asm.assemble(got.program)
    assert [x for x in check.check(got.program, image) if x.level == "error"] == []
    after = columns(got.program)
    for block, shares in got.shares.items():
        certain = all(weight.certain for weight in found[block].values())
        for share in shares if certain else ():
            weight = after[block].get(share.arm)
            assert (weight.share if weight else 0) == Fraction(share.now, 32), (block, share)


@pytest.mark.parametrize("overlay", [2, 14, 15, 17, 20, 21, 33, 40, 54, 59, 75, 82, 83])
def test_every_column_of_the_game_takes_a_combo_of_its_table(game, overlay):
    lifted = build.lift_row(game, overlay, overlay)
    edit_set = EditSet.from_lift(lifted)
    rows = [row for sheet in combat.read(lifted).sheets for row in sheet.rows]
    own = set()
    for sheet in combat.read(lifted).sheets:
        for at, column in enumerate(sheet.columns):
            empty = [row for row in sheet.rows if at not in row.cells]
            if column.pick:
                own |= {column.pick} if empty else set()
                # one of another table need not fit, but nothing may come of it
                row = (empty or rows)[at % len(empty or rows)]
                source = next(iter(row.cells.values())).weights[0].node
                edit_set.cells[column.pick] = ColumnEdit({source: 4})
    got = editset.apply(lifted, edit_set)
    said = {check.node_of(found): found.message for found in got.findings}
    assert all("room for 13" in said[pick] for pick in own - got.shares.keys())
    image = asm.assemble(got.program)
    assert [x for x in check.check(got.program, image) if x.level == "error"] == []
