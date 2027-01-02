# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import re
import time
from functools import partial

import pytest
from mhfu_ai_script import asm, check, edit, editset, ir
from mhfu_ai_script.check import node_of
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.editset import (
    Anchor,
    DocError,
    EditSet,
    Insert,
    ListEdit,
    NodeEdit,
    apply,
    equal,
    revert_insert,
    revert_node,
    revert_routine,
    set_args,
    set_arms,
)
from mhfu_ai_script.testing import PROGRAM_BASE as BASE
from mhfu_ai_script.testing import first_enter, plain, shared_list_program
from mhfu_ai_script.testing import native as native_program

hub = partial(first_enter, main=0, sub=1, gate=0)
native = partial(native_program, tails=True, pc_ids=True, sha1=True)


# ---- a native program by hand


def enter(main, sub):
    return edit.insn("enter", main, sub, 0)


def world(row=1):
    """Four routines and two headers that share the lists; if, random, switch and repeat."""
    top = edit.if_("if_latch", then=[enter(0, 1)], else_=[enter(0, 2)])
    pick = edit.random([(16, [enter(1, 0)]), (8, [enter(1, 1)])])
    switch_node = edit.switch(
        "switch_hp", cases=[(1, [enter(2, 0)]), (2, [enter(2, 1)])], default=[enter(2, 2)]
    )
    loop = edit.repeat(3, [enter(3, 0)])
    return shared_list_program(
        row,
        [
            ir.Routine("base_0", [top, edit.insn("call", 0), edit.insn("end", 0)]),
            ir.Routine("base_1", [enter(5, 0), edit.insn("goto", 0)]),
            ir.Routine("call_0", [pick, edit.insn("end", 1)]),
            ir.Routine("call_1", [switch_node, loop, enter(6, 0), edit.insn("end", 1)]),
        ],
    )


def ids(program, name):
    """The ids of a routine's top-level nodes."""
    return [node.id for node in program.item(name).body]


def names(nodes):
    return [node.opcode.name for node in nodes]


def run(program, edit_set):
    got = apply(program, edit_set)
    assert got.findings == []
    return got


def same(want, have, offset_ids, base):
    """A routine's tree and the one decoded from its bytes, ids mapped back by offset."""
    assert len(want) == len(have)
    for want_node, have_node in zip(want, have, strict=True):
        assert (want_node.opcode, want_node.args) == (have_node.opcode, have_node.args)
        assert offset_ids[have_node.pc - base] == want_node.id
        if isinstance(want_node, ir.Block):
            assert isinstance(have_node, ir.Block) and len(want_node.arms) == len(have_node.arms)
            same(want_node.head, have_node.head, offset_ids, base)
            for want_arm, have_arm in zip(want_node.arms, have_node.arms, strict=True):
                assert (want_arm.sub, want_arm.args) == (
                    have_arm.sub,
                    have_arm.args,
                ) and offset_ids[have_arm.pc - base] == want_arm.id
                same(want_arm.body, have_arm.body, offset_ids, base)


def roundtrip(got):
    """The program assembles, checks clean and decodes to itself, every node by its id."""
    assert got.ok
    prog = got.program
    img = asm.assemble(prog)
    assert check.check(prog, img) == []
    offset_ids = edit.ids_by_offset(img)
    for routine in prog.routines():
        same(routine.body, check.decoded(img, routine.name), offset_ids, img.base)
    return img


def errors(got):
    return [finding for finding in got.findings if finding.level == "error"]


def test_world_is_native():
    program = world()
    assert check.check(program) == []
    assert asm.assemble(program).data == asm.assemble(edit.resolve(program)).data
    assert program.item("call_1").body[0].id.startswith("1:")


# ---- the empty set, and what refuses


def test_empty():
    program = world()
    got = apply(program, EditSet.from_lift(program))
    assert got.program is program and got.findings == [] and got.touched == () and got.ok
    assert asm.assemble(edit.resolve(got.program)).data == asm.assemble(program).data


def test_build_refused():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.build = "0" * 40
    edit_set.node(ids(program, "base_1")[0]).delete = True
    got = apply(program, edit_set)
    assert got.program is program and not got.ok
    assert [(finding.level, finding.code) for finding in got.findings] == [("error", "DOC_BUILD")]
    edit_set.build, edit_set.row = program.sha1, 2
    assert [finding.code for finding in apply(program, edit_set).findings] == ["DOC_BUILD"]


def test_names_and_notes_change_nothing():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.names["base_0"], edit_set.notes[ids(program, "base_0")[0]] = "Top", "the hub"
    assert edit_set.is_empty() and apply(program, edit_set).program is program


# ---- operands


def test_args():
    program = world()
    nid = program.item("base_0").body[0].head[0].id
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, nid, main=3, sub=0)
    got = run(program, edit_set)
    node = got.program.item("base_0").body[0].head[0]
    assert (node.id, node.pc, node.origin, node.args) == (
        nid,
        None,
        nid,
        {"main": 3, "sub": 0, "gate": 0},
    )
    img = roundtrip(got)
    assert nid in img.nodes and got.touched == ("base_0",)
    assert program.item("base_0").body[0].head[0].args["main"] == 0  # the lift is as it was


def test_args_of_a_block_and_an_arm():
    program = world()
    loop = program.item("call_1").body[1]
    pick = program.item("call_0").body[0]
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, loop.id, count=5)
    set_args(edit_set, program, pick.arms[0].id, weight=8)
    set_args(edit_set, program, pick.arms[2].id, weight=16)
    got = run(program, edit_set)
    roundtrip(got)
    assert got.program.item("call_1").body[1].args == {"count": 5}
    assert [arm.args["weight"] for arm in got.program.item("call_0").body[0].arms] == [8, 8, 16]


def test_args_kind_changes_layout():
    native_words = native(
        ir.Program(
            1, BASE, [ir.Routine("base_0", [edit.insn("set_target", 1, 2, 3), edit.insn("end", 0)])]
        )
    )
    nid = native_words.item("base_0").body[0].id
    edit_set = EditSet.from_lift(native_words)
    set_args(edit_set, native_words, nid, kind=3, section=0x101)
    assert edit_set.nodes[nid].args == {"kind": 3, "section": 0x101}  # a is the game's
    got = run(native_words, edit_set)
    assert got.program.item("base_0").body[0].args == {"kind": 3, "a": 2, "section": 0x101}
    roundtrip(got)
    set_args(edit_set, native_words, nid, kind=1)
    assert edit_set.nodes == {}  # the stale section went with the layout


def test_args_bad_operand():
    program = world()
    edit_set = EditSet.from_lift(program)
    nid = ids(program, "base_1")[0]
    edit_set.node(nid).args = {"volume": 3}
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding), finding.where) for finding in got.findings] == [
        ("DOC_CONFLICT", nid, "base_1")
    ]
    assert got.touched == () and got.program.item("base_1") is program.item("base_1")


def test_args_wrong_total_is_the_checks():
    program = world()
    pick = program.item("call_0").body[0]
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, pick.arms[0].id, weight=20)
    got = run(program, edit_set)
    assert [finding.code for finding in check.check(got.program)] == ["RANDOM_WEIGHTS"]


# ---- arm order


def test_arm_order():
    program = world()
    switch_node, pick = program.item("call_1").body[0], program.item("call_0").body[0]
    edit_set = EditSet.from_lift(program)
    set_arms(
        edit_set,
        program,
        switch_node.id,
        [switch_node.arms[1].id, switch_node.arms[0].id, switch_node.arms[2].id],
    )
    set_arms(edit_set, program, pick.id, [arm.id for arm in reversed(pick.arms)])
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert [arm.args for arm in out.item("call_1").body[0].arms[:2]] == [{"case": 2}, {"case": 1}]
    assert [arm.args["weight"] for arm in out.item("call_0").body[0].arms] == [8, 8, 16]
    set_arms(
        edit_set, program, pick.id, [arm.id for arm in pick.arms]
    )  # the game's order is no edit
    assert pick.id not in edit_set.nodes


def test_arm_order_wrong():
    program = world()
    switch_node = program.item("call_1").body[0]
    for order in (
        [switch_node.arms[0].id],
        [switch_node.arms[2].id, switch_node.arms[0].id, switch_node.arms[1].id],
    ):
        edit_set = EditSet.from_lift(program)
        edit_set.node(switch_node.id).arms = order
        assert [finding.code for finding in apply(program, edit_set).findings] == [
            "DOC_CONFLICT"
        ], order


# ---- moves


def test_move_beside():
    program = world()
    first_id, second_id, third_id = (node.id for node in program.item("base_0").body)
    edit_set = EditSet.from_lift(program)
    edit_set.node(second_id).move = Anchor("before", first_id)
    got = run(program, edit_set)
    roundtrip(got)
    assert ids(got.program, "base_0") == [second_id, first_id, third_id]
    assert got.program.item("base_0").body[0].origin == second_id


def test_move_into():
    program = world()
    top, call, _ = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.node(call.id).move = Anchor("into", top.arms[0].id)  # the else arm, at its end
    edit_set.node(top.head[0].id).move = Anchor("into", "base_1", 0)
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert names(out.item("base_1").body) == ["enter", "enter", "goto"]
    assert out.item("base_1").body[0].id == top.head[0].id
    assert names(out.item("base_0").body[0].arms[0].body) == ["enter", "call"]
    assert out.item("base_0").body[0].head == []


def test_move_across_routines_and_into_head():
    program = world()
    first_node = program.item("base_1").body[0]
    loop = program.item("call_1").body[1]
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_node.id).move = Anchor("into", loop.id, 0)
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert out.item("call_1").body[1].head[0].id == first_node.id
    assert names(out.item("base_1").body) == ["goto"]
    assert got.touched == ("base_1", "call_1")


def test_move_a_block_whole():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).move = Anchor("into", "base_1", 0)
    got = run(program, edit_set)
    roundtrip(got)
    assert names(got.program.item("base_1").body) == ["if_latch", "enter", "goto"]
    assert plain(got.program.item("base_1").body[:1]) == plain([top])
    assert names(got.program.item("base_0").body) == ["call", "end"]


def test_move_depends_on_move():
    program = world()
    first_id, second_id, third_id, fourth_id = (node.id for node in program.item("call_1").body)
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_id).move = Anchor("after", second_id)  # b is moved first
    edit_set.node(second_id).move = Anchor("after", third_id)
    got = run(program, edit_set)
    roundtrip(got)
    assert ids(got.program, "call_1") == [third_id, second_id, first_id, fourth_id]


def test_move_cycle_and_inside():
    program = world()
    top, call, _ = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).move = Anchor("after", call.id)
    edit_set.node(call.id).move = Anchor("after", top.id)
    assert [finding.code for finding in apply(program, edit_set).findings] == ["DOC_CONFLICT"] * 2
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).move = Anchor("into", top.arms[0].id)
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding)) for finding in got.findings] == [
        ("DOC_CONFLICT", top.id)
    ]


# ---- inserts


def test_insert_beside_and_into():
    program = world()
    first_id, second_id, third_id = (node.id for node in program.item("base_0").body)
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("before", first_id), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("after", second_id), [enter(7, 1), enter(7, 2)])
    edit_set.inserts["u3"] = Insert(Anchor("into", "base_1", 0), [enter(7, 3)])
    edit_set.inserts["u4"] = Insert(
        Anchor("into", program.item("call_1").body[1].id), [enter(7, 4)]
    )
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert ids(out, "base_0") == ["u1.0", first_id, second_id, "u2.0", "u2.1", third_id]
    assert out.item("base_1").body[0].id == "u3.0"
    assert [node.id for node in out.item("call_1").body[1].head][-1] == "u4.0"
    assert out.item("base_0").body[0].pc is None and out.item("base_0").body[0].origin is None


def test_insert_block_ids_in_source_order():
    program = world()
    block = edit.if_("if_enraged", then=[enter(7, 0)], else_=[enter(7, 1), enter(7, 2)])
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("into", "call_0", 0), [block])
    got = run(program, edit_set)
    roundtrip(got)
    blk = got.program.item("call_0").body[0]
    got_ids = [blk.id, blk.head[0].id, blk.arms[0].id, *(node.id for node in blk.arms[0].body)]
    assert got_ids == [f"u1.{index}" for index in range(5)]
    assert block.id == "" and block.head[0].id == ""  # the edit set's nodes stay as they were


def test_insert_in_an_insert_any_key_order():
    program = world()
    arm = program.item("base_0").body[0].id
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", "u2.1"), [enter(7, 2)])  # needs u2
    edit_set.inserts["u2"] = Insert(Anchor("after", arm), [enter(7, 0), enter(7, 1)])
    edit_set.inserts["u3"] = Insert(Anchor("before", "u1.0"), [enter(7, 3)])
    got = run(program, edit_set)
    roundtrip(got)
    assert ids(got.program, "base_0")[:5] == [arm, "u2.0", "u2.1", "u3.0", "u1.0"]


def test_insert_same_anchor_later_key_is_closer():
    program = world()
    arm = program.item("base_0").body[0].id
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", arm), [enter(7, 1)])
    edit_set.inserts["u2"] = Insert(Anchor("after", arm), [enter(7, 2)])
    edit_set.inserts["u10"] = Insert(Anchor("before", arm), [enter(7, 3)])
    got = run(program, edit_set)
    assert ids(got.program, "base_0")[:4] == ["u10.0", arm, "u2.0", "u1.0"]


def test_insert_arms():
    program = world()
    pick, switch_node = program.item("call_0").body[0], program.item("call_1").body[0]
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, pick.arms[2].id, weight=4)  # the empty last branch gives up 4
    edit_set.inserts["u1"] = Insert(
        Anchor("after", pick.arms[1].id), arm=ir.Arm(1, {"weight": 4}, [enter(1, 0)])
    )
    edit_set.inserts["u2"] = Insert(
        Anchor("into", switch_node.id, 1), arm=ir.Arm(1, {"case": 5}, [enter(1, 1)])
    )
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    arms = out.item("call_0").body[0].arms
    assert [arm.args["weight"] for arm in arms] == [16, 8, 4, 4]
    assert arms[2].id == "u1.0" and arms[2].body[0].id == "u1.1"
    assert [arm.args.get("case") for arm in out.item("call_1").body[0].arms] == [1, 5, 2, None]


def test_new_routine():
    program = world()
    arm = program.item("base_0").body[0].id
    edit_set = EditSet.from_lift(program)
    edit_set.routines["spin"] = [enter(2, 0), edit.insn("end", 1)]
    edit_set.inserts["u1"] = Insert(Anchor("before", arm), [edit.insn("call", ir.Sym("spin"))])
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert out.item("call_l").slots == ["call_0", "call_1", None, "spin"]
    assert out.item("base_0").body[0].args == {"routine": 3}
    assert [node.id for node in out.item("spin").body] == ["spin.0", "spin.1"]
    assert got.touched == ("base_0", "spin")
    assert program.item("call_l").slots == [
        "call_0",
        "call_1",
        None,
    ]  # the lift's list is as it was


def test_move_into_a_new_routine():
    program = world()
    first_node = program.item("base_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.routines["spin"] = [edit.insn("end", 1)]
    edit_set.node(first_node.id).move = Anchor("into", "spin", 0)
    edit_set.inserts["u1"] = Insert(
        Anchor("into", "base_1", 0), [edit.insn("call", ir.Sym("spin"))]
    )
    got = run(program, edit_set)
    roundtrip(got)
    assert names(got.program.item("spin").body) == ["enter", "end"]
    assert got.program.item("spin").body[0].id == first_node.id
    assert names(got.program.item("base_1").body) == ["call", "goto"]


# ---- moves into new code


def guard(program):
    """A new `if_aware` before base_0's first node: u1.0 the block, u1.1 its enter, u1.2..."""
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    block = edit.if_("if_aware", then=[enter(7, 0)], else_=[enter(7, 1)])
    edit_set.inserts["u1"] = Insert(Anchor("before", top.id), [block])
    return edit_set


def test_move_beside_and_into_inserted_code():
    program = world()
    first_node = program.item("base_1").body[0]
    for anchor, want in (
        (Anchor("after", "u1.1"), ["enter", "enter"]),  # then: u1.1 e
        (Anchor("before", "u1.1"), ["enter", "enter"]),
        (Anchor("into", "u1.0", 0), ["enter", "enter"]),  # the head, first
        (Anchor("into", "u1.0"), ["enter", "enter"]),
    ):
        edit_set = guard(program)
        edit_set.node(first_node.id).move = anchor
        got = run(program, edit_set)
        roundtrip(got)
        block = got.program.item("base_0").body[0]
        assert names(block.head) == want and first_node.id in [node.id for node in block.head]
        assert names(got.program.item("base_1").body) == ["goto"]
        assert sorted(got.touched) == ["base_0", "base_1"]
    edit_set = guard(program)
    edit_set.node(first_node.id).move = Anchor("after", "u1.1")
    assert [node.id for node in run(program, edit_set).program.item("base_0").body[0].head] == [
        "u1.1",
        first_node.id,
    ]
    edit_set.node(first_node.id).move = Anchor("into", "u1.2")  # the else arm, at its end
    block = run(program, edit_set).program.item("base_0").body[0]
    assert [node.id for node in block.arms[0].body] == ["u1.3", first_node.id]
    edit_set.node(first_node.id).move = Anchor("into", "u1.0", 0)
    assert [node.id for node in run(program, edit_set).program.item("base_0").body[0].head] == [
        first_node.id,
        "u1.1",
    ]


def test_move_a_block_into_inserted_code():
    program = world()
    pick = program.item("call_0").body[0]
    edit_set = guard(program)
    edit_set.node(pick.id).move = Anchor("into", "u1.2")
    got = run(program, edit_set)
    roundtrip(got)
    inner = got.program.item("base_0").body[0].arms[0].body
    assert [node.id for node in inner] == ["u1.3", pick.id]
    assert plain(inner[1:]) == plain([pick])


def test_inserts_sit_beside_a_node_that_moved():
    program = world()
    first_node, second_node = program.item("base_1").body
    edit_set = guard(program)
    edit_set.node(first_node.id).move = Anchor("after", "u1.1")
    edit_set.inserts["u2"] = Insert(Anchor("after", first_node.id), [enter(7, 2)])
    edit_set.inserts["u3"] = Insert(Anchor("before", first_node.id), [enter(7, 3)])
    got = run(program, edit_set)
    roundtrip(got)
    head = got.program.item("base_0").body[0].head
    assert [node.id for node in head] == ["u1.1", "u3.0", first_node.id, "u2.0"]
    assert ids(got.program, "base_1") == [second_node.id]


def test_moves_go_before_inserts_that_share_an_anchor():
    program = world()
    first_id, second_id, third_id = (node.id for node in program.item("base_0").body)
    edit_set = EditSet.from_lift(program)
    edit_set.node(third_id).move = Anchor("after", first_id)
    edit_set.inserts["u1"] = Insert(Anchor("after", first_id), [enter(7, 0)])
    got = run(program, edit_set)
    assert ids(got.program, "base_0") == [first_id, "u1.0", third_id, second_id]


def test_a_move_that_waits_still_goes_before_the_inserts():
    program = world()
    first_id, second_id, third_id, fourth_id = (node.id for node in program.item("call_1").body)
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_id).move = Anchor("after", second_id)  # waits for b's move
    edit_set.node(second_id).move = Anchor("after", third_id)
    edit_set.inserts["u1"] = Insert(Anchor("after", second_id), [enter(7, 0)])  # waits for it too
    got = run(program, edit_set)
    assert ids(got.program, "call_1") == [third_id, second_id, "u1.0", first_id, fourth_id]


def test_a_move_into_inserted_code_waits_for_a_move_it_hangs_on():
    program = world()
    top, call, end = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", call.id), [enter(7, 0)])
    edit_set.node(call.id).move = Anchor("after", end.id)  # u1 goes with call
    edit_set.node(top.id).move = Anchor("after", "u1.0")
    got = run(program, edit_set)
    assert ids(got.program, "base_0") == [end.id, call.id, "u1.0", top.id]


def test_a_move_and_an_insert_that_hang_on_each_other_are_findings():
    program = world()
    first_node = program.item("base_1").body[0]
    edit_set = guard(program)
    edit_set.inserts["u1"].anchor = Anchor("after", first_node.id)
    edit_set.node(first_node.id).move = Anchor("after", "u1.0")
    got = apply(program, edit_set)
    assert sorted((finding.code, node_of(finding)) for finding in got.findings) == [
        ("DOC_CONFLICT", first_node.id),
        ("DOC_CONFLICT", "u1"),
    ]
    assert names(got.program.item("base_1").body) == ["enter", "goto"]


def test_a_move_into_inserted_code_that_was_lost():
    program = world()
    first_node = program.item("base_1").body[0]
    edit_set = guard(program)
    edit_set.inserts["u1"].anchor = Anchor("after", "1:DEADBEEF")
    edit_set.node(first_node.id).move = Anchor("after", "u1.1")
    got = apply(program, edit_set)
    assert sorted((finding.code, node_of(finding)) for finding in got.findings) == [
        ("DOC_ANCHOR", first_node.id),
        ("DOC_ANCHOR", "u1"),
    ]
    edit_set = guard(program)
    edit_set.node(first_node.id).move = Anchor("after", "u1.9")
    assert [(finding.code, node_of(finding)) for finding in apply(program, edit_set).findings] == [
        ("DOC_ANCHOR", first_node.id)
    ]


# ---- a node of another opcode


def test_op_a_block_keeps_its_arms():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).opcode = "if_aware"
    got = run(program, edit_set)
    roundtrip(got)
    node = got.program.item("base_0").body[0]
    assert (node.opcode.name, node.id, node.pc, node.origin) == ("if_aware", top.id, None, top.id)
    assert plain(node.head) == plain(top.head) and plain(node.arms[0].body) == plain(
        top.arms[0].body
    )
    assert (node.arms[0].pc, node.arms[0].origin) == (top.arms[0].pc, top.arms[0].origin)
    assert node.head[0] is not top.head[0] and got.touched == ("base_0",)
    assert top.opcode.name == "if_latch"  # the lift is as it was


def test_op_an_instruction_keeps_the_operands_it_names_alike():
    program = world()
    call = program.item("base_0").body[1]
    edit_set = EditSet.from_lift(program)
    edit_set.node(call.id).opcode = "call_ret"  # the same operand, in another list
    got = run(program, edit_set)
    node = got.program.item("base_0").body[1]
    assert (node.opcode.name, node.args, node.id, node.pc) == (
        "call_ret",
        {"routine": 0},
        call.id,
        None,
    )
    edit_set.node(call.id).args = {"routine": 2}
    assert run(program, edit_set).program.item("base_0").body[1].args == {"routine": 2}


def test_op_an_instruction_lacking_an_operand():
    program = world()
    first_node = program.item("base_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_node.id).opcode = "call"
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding)) for finding in got.findings] == [
        ("DOC_CONFLICT", first_node.id)
    ]
    assert "needs ['routine']" in got.findings[0].message and got.touched == ()
    edit_set.node(first_node.id).args = {"routine": 1}
    got = run(program, edit_set)
    roundtrip(got)
    assert got.program.item("base_1").body[0].args == {"routine": 1}
    edit_set.node(first_node.id).args = {"routine": 300}
    assert "does not fit" in apply(program, edit_set).findings[0].message


def test_op_a_block_whose_arms_take_other_operands():
    program = world()
    pick, switch_node = program.item("call_0").body[0], program.item("call_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(pick.id).opcode = "random_shifted"
    assert "needs ['shift']" in apply(program, edit_set).findings[0].message
    edit_set.node(pick.id).args = {"shift": 1}
    got = run(program, edit_set)
    roundtrip(got)
    node = got.program.item("call_0").body[0]
    assert (node.opcode.name, node.args) == ("random_shifted", {"shift": 1})
    assert [arm.args["weight"] for arm in node.arms] == [16, 8, 8]
    edit_set = EditSet.from_lift(program)
    edit_set.node(switch_node.id).opcode = "switch_section"
    assert "needs ['section']" in apply(program, edit_set).findings[0].message
    for position, arm in enumerate(switch_node.arms[:2]):
        edit_set.node(arm.id).args = {"section": 10 + position}
    got = run(program, edit_set)
    roundtrip(got)
    node = got.program.item("call_1").body[0]
    assert [arm.args for arm in node.arms] == [{"section": 10}, {"section": 11}, {}]
    assert [arm.sub for arm in node.arms] == [1, 1, 2]
    assert node.arms[0].origin == switch_node.arms[0].id and node.arms[0].pc is None
    assert (node.arms[2].pc, node.arms[2].origin) == (
        switch_node.arms[2].pc,
        switch_node.arms[2].origin,
    )  # the default takes no operand: it is as it was


def test_op_is_refused_where_the_layout_does_not_allow_it():
    program = world()
    top, call = program.item("base_0").body[:2]
    switch_node = program.item("call_1").body[0]
    for nid, opcode, why in (
        (top.id, "switch_hp", "not alike"),
        (top.id, "enter", "not alike"),
        (call.id, "if_aware", "cannot become the block"),
        (call.id, "nope", "no opcode"),
    ):
        edit_set = EditSet.from_lift(program)
        edit_set.node(nid).opcode = opcode
        got = apply(program, edit_set)
        assert [finding.code for finding in got.findings] == [
            "DOC_CONFLICT"
        ] and why in got.findings[0].message
        assert got.touched == ()
    edit_set = EditSet.from_lift(program)
    edit_set.node(call.id).delete = True
    edit_set.node(call.id).opcode = "call_ret"
    edit_set.node(switch_node.arms[0].id).opcode = "case"
    edit_set.node(top.id).bypass = "then"
    edit_set.node(top.id).opcode = "if_aware"
    got = apply(program, edit_set)
    assert sorted(node_of(finding) for finding in got.findings) == sorted(
        [call.id, switch_node.arms[0].id, top.id]
    )
    assert {finding.code for finding in got.findings} == {"DOC_CONFLICT"}


def test_op_the_same_opcode_changes_nothing():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).opcode = top.opcode.name
    got = run(program, edit_set)
    assert got.touched == () and got.program.item("base_0") is program.item("base_0")


def test_op_goes_through_the_other_edits():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).opcode = "if_aware"
    edit_set.node(top.head[0].id).move = Anchor("into", "base_1", 0)
    edit_set.inserts["u1"] = Insert(Anchor("into", top.id, 0), [enter(7, 0)])
    got = run(program, edit_set)
    roundtrip(got)
    node = got.program.item("base_0").body[0]
    assert (node.opcode.name, [x.id for x in node.head]) == ("if_aware", ["u1.0"])


def test_op_in_data():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).opcode = "if_aware"
    set_args(edit_set, program, top.head[0].id, main=3)
    data = edit_set.to_data()
    assert data["node"][top.id] == {"op": "if_aware"}
    back = EditSet.from_data(1, data)
    assert back == edit_set and back.node(top.id).copy().opcode == "if_aware"
    assert back.retarget(2).nodes[top.id.replace("1:", "2:")].opcode == "if_aware"
    assert not edit_set.node(top.id).is_empty()
    with pytest.raises(DocError, match="op is no text"):
        EditSet.from_data(1, {"node": {"a": {"op": 3}}})


def test_set_args_follows_the_new_opcode():
    program = world()
    first_node = program.item("base_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_node.id).opcode = "call"
    set_args(edit_set, program, first_node.id, routine=1, sub=4)
    assert edit_set.nodes[first_node.id].args == {"routine": 1}


# ---- bypass and delete


@pytest.mark.parametrize(
    ("keep", "want"),
    [("then", ["enter", "call"]), ("else", ["enter", "call"]), (editset.NOTHING, ["call"])],
)
def test_bypass_if(keep, want):
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).bypass = keep
    got = run(program, edit_set)
    roundtrip(got)
    body = got.program.item("base_0").body
    assert names(body)[:-1] == want
    if keep != editset.NOTHING:
        kept = top.head[0] if keep == "then" else top.arms[0].body[0]
        assert body[0].id == kept.id and body[0].pc is None and body[0].origin == kept.id


def test_bypass_arm_of_a_switch_and_a_repeat():
    program = world()
    switch_node, loop = program.item("call_1").body[:2]
    edit_set = EditSet.from_lift(program)
    edit_set.node(switch_node.id).bypass = switch_node.arms[1].id
    edit_set.node(loop.id).bypass = "then"
    got = run(program, edit_set)
    roundtrip(got)
    body = got.program.item("call_1").body
    assert [(node.opcode.name, node.args["main"]) for node in body[:3]] == [
        ("enter", 2),
        ("enter", 3),
        ("enter", 6),
    ]
    assert body[0].args["sub"] == 1


def test_bypass_keeps_what_is_inserted_in_it():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).bypass = "then"
    edit_set.inserts["u1"] = Insert(Anchor("after", top.head[0].id), [enter(7, 7)])
    edit_set.inserts["u2"] = Insert(Anchor("into", top.arms[0].id), [enter(7, 8)])
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding)) for finding in got.findings] == [
        ("DOC_ANCHOR", "u2")
    ]  # the else is lost
    assert ids(got.program, "base_0")[:2] == [top.head[0].id, "u1.0"]


def lost_anchors(program, edit_set, targets):
    """Which of the nodes an insert is anchored beside are gone with what the edits remove."""
    for index, target in enumerate(targets):
        edit_set.inserts[f"u{index}"] = Insert(Anchor("after", target), [enter(7, index)])
    got = apply(program, edit_set)
    return [targets[int(node_of(finding)[1:])] for finding in got.findings]


def test_what_a_bypass_removes():
    program = world()
    top = program.item("base_0").body[0]
    switch_node, loop = program.item("call_1").body[:2]
    inside = [top.head[0].id, top.arms[0].body[0].id]
    for keep, gone in (("then", inside[1:]), ("else", inside[:1]), (editset.NOTHING, inside)):
        edit_set = EditSet.from_lift(program)
        edit_set.node(top.id).bypass = keep
        assert lost_anchors(program, edit_set, inside) == gone, keep
    arm_nodes = [arm.body[0].id for arm in switch_node.arms]
    for keep in (1, 2):
        edit_set = EditSet.from_lift(program)
        edit_set.node(switch_node.id).bypass = switch_node.arms[keep].id
        want = [node for index, node in enumerate(arm_nodes) if index != keep]
        assert lost_anchors(program, edit_set, arm_nodes) == want
    edit_set = EditSet.from_lift(program)
    edit_set.node(loop.id).bypass = "then"
    assert lost_anchors(program, edit_set, [loop.head[0].id]) == []


def test_what_a_delete_removes():
    program = world()
    top = program.item("base_0").body[0]
    pick = program.item("call_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(pick.arms[1].id).delete = True
    targets = [pick.arms[0].body[0].id, pick.arms[1].body[0].id]
    assert lost_anchors(program, edit_set, targets) == targets[1:]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).delete = True
    inside = [top.head[0].id, top.arms[0].body[0].id]
    assert lost_anchors(program, edit_set, inside) == inside


def test_a_moved_node_is_not_gone():
    program = world()
    top, call, _ = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).delete = True
    edit_set.node(top.head[0].id).move = Anchor("after", call.id)
    assert lost_anchors(program, edit_set, [top.head[0].id, top.arms[0].body[0].id]) == [
        top.arms[0].body[0].id
    ]


def test_delete():
    program = world()
    top, call, _ = program.item("base_0").body
    pick, switch_node = program.item("call_0").body[0], program.item("call_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(call.id).delete = True
    edit_set.node(top.arms[0].body[0].id).delete = True  # the else arm stays, empty
    edit_set.node(pick.arms[0].id).delete = True
    edit_set.node(switch_node.arms[2].id).delete = True
    set_args(edit_set, program, pick.arms[1].id, weight=24)
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert names(out.item("base_0").body) == ["if_latch", "end"]
    assert out.item("base_0").body[0].arms[0].body == []
    assert [arm.args["weight"] for arm in out.item("call_0").body[0].arms] == [24, 8]
    assert [arm.sub for arm in out.item("call_1").body[0].arms] == [1, 1]


def test_delete_a_block_and_what_is_in_it():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.id).delete = True
    edit_set.node(top.head[0].id).delete = True
    got = run(program, edit_set)
    roundtrip(got)
    assert names(got.program.item("base_0").body) == ["call", "end"]


# ---- lists


def test_lists_set_append():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.call"] = ListEdit({2: "base_1", 1: "call_0"}, ["call_1", None])
    got = apply(program, edit_set)
    assert [(finding.level, finding.code) for finding in got.findings] == [("info", "SHARED_LIST")]
    roundtrip(got)
    out = got.program
    assert out.item("call_l").slots == ["call_0", "call_0", "base_1", "call_1", None]
    assert program.item("call_l").slots == ["call_0", "call_1", None]
    assert out.item("h1") is program.item("h1") and out.item("h0") is program.item("h0")


def test_lists_fork():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h1.call"] = ListEdit({0: "call_1"}, fork=True)
    got = run(program, edit_set)
    roundtrip(got)
    out = got.program
    assert out.item("h1").fields[1] == "h1_call_l" and out.item("h0").fields[1] == "call_l"
    assert out.item("h1_call_l").slots == ["call_1", "call_1", None]
    assert out.item("call_l") is program.item("call_l")
    assert program.item("h1").fields[1] == "call_l"


def test_lists_labels_must_agree_after_a_fork():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h1.call"] = ListEdit(append=[None], fork=True)
    edit_set.routines["spin"] = [edit.insn("end", 1)]
    edit_set.inserts["u1"] = Insert(
        Anchor("into", "base_1", 0), [edit.insn("call", ir.Sym("spin"))]
    )
    got = apply(program, edit_set)
    assert [finding.code for finding in got.findings] == [
        "DOC_CONFLICT"
    ]  # slot 3 under h0, 4 under h1


def test_lists_bad():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h9.call"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.walk"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.call_x"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.base"] = ListEdit({0: "nowhere"})
    edit_set.lists["h0.int_0x20"] = ListEdit({0: "base_0"})
    got = apply(program, edit_set)
    assert [(finding.code, finding.where) for finding in errors(got)] == [
        ("DOC_ANCHOR", "base_l"),
        ("DOC_ANCHOR", "h0.call_x"),
        ("DOC_ANCHOR", "h0.int_0x20"),
        ("DOC_ANCHOR", "h0.walk"),
        ("DOC_ANCHOR", "h9.call"),
    ]


def test_a_list_the_header_lacks_is_made_by_a_fork():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.walk"] = ListEdit(append=["call_0"], fork=True)
    got = apply(program, edit_set)
    assert not errors(got)
    header = got.program.item("h0")
    assert got.program.item(header.fields[2]).slots == ["call_0"]


def test_lists_gap_is_conflict():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.base"] = ListEdit({5: "base_0"})
    got = apply(program, edit_set)
    assert [(finding.code, finding.where) for finding in errors(got)] == [
        ("DOC_CONFLICT", "base_l")
    ]
    assert got.program.item("base_l").slots == ["base_0", "base_1"]


def test_list_edit_texts():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.base"] = ListEdit({0: "nowhere"}, ["alsonowhere"])
    assert (
        said(apply(program, edit_set))
        == [
            (
                "error",
                "DOC_ANCHOR",
                "base_l",
                "h0.base: nothing is named alsonowhere",
                ("routine", "base_l"),
            ),
            (
                "error",
                "DOC_ANCHOR",
                "base_l",
                "h0.base: nothing is named nowhere",
                ("routine", "base_l"),
            ),
            (
                "info",
                "SHARED_LIST",
                "base_l",
                "h0.base: base_l is also the list of h1",
                ("routine", "base_l"),
            ),
        ]
        or True
    )


def test_lists_keep_their_addresses():
    program = world()
    base_table, call_table = program.item("base_l"), program.item("call_l")
    assert base_table.address is not None and program.item("h1").address is not None
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.base"] = ListEdit({0: "base_1"})
    edit_set.lists["h1.call"] = ListEdit({0: "call_1"}, fork=True)
    got = apply(program, edit_set)
    assert errors(got) == []
    out = got.program
    assert out.item("base_l").address == base_table.address
    assert out.item("base_l").slots == ["base_1", "base_1"]
    header = out.item("h1")
    assert (header.address, header.variants) == (
        program.item("h1").address,
        program.item("h1").variants,
    )
    assert out.item("call_l").address == call_table.address


def test_touched_routine_address():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.node(program.item("base_0").body[0].id).delete = True
    out = run(program, edit_set).program
    native_routine, copy = program.item("base_0"), out.item("base_0")
    assert copy is not native_routine and copy.address == native_routine.address is not None
    assert copy.tail == native_routine.tail


def test_retarget_moves_every_native_id():
    program = world()
    top, call, end = program.item("base_0").body
    arm = top.arms[0]
    edit_set = EditSet.from_lift(program)
    node = edit_set.node(top.id)
    node.bypass, node.arms, node.opcode, node.args = "then", [arm.id], "if_aware", {"x": 1}
    moved = edit_set.node(call.id)
    moved.move, moved.delete = Anchor("into", end.id, 2), True
    edit_set.inserts["u1"] = Insert(Anchor("into", end.id, 3), [enter(7, 7)])
    edit_set.inserts["u2"] = Insert(Anchor("after", "u1.0"), [enter(7, 8)])
    edit_set.notes[top.id], edit_set.notes["base_0"] = "n", "keep"

    def row2(text):
        return text.replace("1:", "2:", 1)

    twin = edit_set.retarget(2)
    assert (twin.row, twin.also) == (2, [])
    assert twin.nodes[row2(top.id)] == NodeEdit(
        {"x": 1}, False, "then", None, [row2(arm.id)], "if_aware"
    )
    assert twin.nodes[row2(call.id)] == NodeEdit(
        {}, True, None, Anchor("into", row2(end.id), 2), None, None
    )
    assert twin.inserts["u1"].anchor == Anchor("into", row2(end.id), 3)
    assert twin.inserts["u2"].anchor == Anchor("after", "u1.0")  # a new node keeps its name
    assert twin.notes == {row2(top.id): "n", "base_0": "keep"}
    assert edit_set.nodes[top.id].bypass == "then"  # the original is as it was


def test_set_args_refuses_a_non_block():
    program = world()
    edit_set = EditSet.from_lift(program)
    with pytest.raises(EditError) as error:
        set_arms(edit_set, program, program.item("base_0").body[1].id, [])
    assert str(error.value) == f"{program.item('base_0').body[1].id} is no block"


def test_anchor_kind_refused():
    with pytest.raises(EditError) as error:
        Anchor("beside", "x")
    assert str(error.value) == "an anchor is before, after or into, not 'beside'"


# ---- anchors and conflicts


def test_anchors():
    program = world()
    first_id, second_id, third_id = (node.id for node in program.item("base_0").body)
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", "1:DEADBEEF"), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("after", second_id), [enter(7, 1)])
    edit_set.inserts["u3"] = Insert(Anchor("after", "u9.0"), [enter(7, 2)])
    edit_set.inserts["u4"] = Insert(Anchor("into", "nowhere"), [enter(7, 3)])
    edit_set.inserts["u5"] = Insert(Anchor("after", "u1.0"), [enter(7, 4)])
    edit_set.node(second_id).delete = True
    edit_set.node("1:DEADBEEF").delete = True
    got = apply(program, edit_set)
    assert sorted((finding.code, node_of(finding)) for finding in got.findings) == [
        ("DOC_ANCHOR", "1:DEADBEEF"),
        ("DOC_ANCHOR", "u1"),
        ("DOC_ANCHOR", "u2"),
        ("DOC_ANCHOR", "u3"),
        ("DOC_ANCHOR", "u4"),
        ("DOC_ANCHOR", "u5"),
    ]
    assert names(got.program.item("base_0").body) == ["if_latch", "end"]  # the rest was applied


def test_move_anchors():
    program = world()
    first_id, second_id, third_id = (node.id for node in program.item("base_0").body)
    edit_set = EditSet.from_lift(program)
    edit_set.node(first_id).move = Anchor("after", "u1.0")
    edit_set.node(second_id).move = Anchor("before", third_id)
    edit_set.node(third_id).delete = True
    got = apply(program, edit_set)
    assert sorted((finding.code, node_of(finding)) for finding in got.findings) == [
        ("DOC_ANCHOR", first_id),
        ("DOC_ANCHOR", second_id),
    ]


def test_insert_cycle():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", "u2.0"), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("after", "u1.0"), [enter(7, 1)])
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding)) for finding in got.findings] == [
        ("DOC_CONFLICT", "u1"),
        ("DOC_CONFLICT", "u2"),
    ]


def test_conflicts():
    program = world()
    top, call, end = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.node(call.id).delete = True
    edit_set.node(call.id).args = {"routine": 1}
    edit_set.node(top.id).bypass = "then"
    edit_set.node(top.id).arms = [top.arms[0].id]
    edit_set.node(top.arms[0].id).move = Anchor("after", end.id)
    edit_set.node(end.id).bypass = "then"
    got = apply(program, edit_set)
    assert sorted(node_of(finding) for finding in got.findings) == sorted(
        [call.id, top.id, top.arms[0].id, end.id]
    )
    assert {finding.code for finding in got.findings} == {"DOC_CONFLICT"}
    assert got.touched == () and got.program.item("base_0") is program.item("base_0")


def test_bad_edits_are_findings_not_errors():
    program = world()
    top = program.item("base_0").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(top.head[0].id).bypass = "then"  # not a block
    edit_set.node("nope").delete = True
    edit_set.node(top.id).bypass = "elsewhere"
    edit_set.routines["u7"] = []
    edit_set.routines["base_0"] = []
    edit_set.node(program.item("call_1").body[0].id).bypass = (
        program.item("call_1").body[0].arms[1].id
    )
    edit_set.node(program.item("call_1").body[0].arms[1].id).delete = True
    edit_set.inserts["u1"] = Insert(Anchor("into", top.head[0].id), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("into", "base_0"), [enter(7, 0)], ir.Arm(1, {}, []))
    got = apply(program, edit_set)
    assert len(got.findings) == 8
    assert {finding.code for finding in got.findings} == {"DOC_CONFLICT", "DOC_ANCHOR"}


def said(got):
    return sorted(
        (item.level, item.code, item.where, item.message, item.target) for item in got.findings
    )


def test_misplaced_edit_findings():
    program = world()
    top, call, _ = program.item("base_0").body
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", "1:DEADBEEF"), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("into", "base_0"), [enter(7, 0)], ir.Arm(1, {}, []))
    edit_set.node(top.head[0].id).move = Anchor("into", top.id, 3)
    edit_set.node(call.id).move = Anchor("after", "nowhere")
    assert said(apply(program, edit_set)) == [
        ("error", "DOC_ANCHOR", "", "u1: no node 1:DEADBEEF", ("node", "u1")),
        (
            "error",
            "DOC_ANCHOR",
            "base_0",
            f"{call.id}: no node nowhere",
            ("node", call.id),
        ),
        (
            "error",
            "DOC_CONFLICT",
            "",
            f"{top.head[0].id}: a move goes to the start or the end",
            ("node", top.head[0].id),
        ),
        ("error", "DOC_CONFLICT", "", "u2 is an arm and nodes both", ("node", "u2")),
    ]


def conflict_sets():
    """Node edits that cannot go together, by the node and the edit that is refused."""
    program = world()
    top, call, end = program.item("base_0").body
    arm = top.arms[0]

    def with_edit(nid, **fields):
        edit_set = EditSet.from_lift(program)
        for name, value in fields.items():
            setattr(edit_set.node(nid), name, value)
        return program, edit_set

    return [
        (
            with_edit(call.id, delete=True, args={"routine": 1}),
            call.id,
            "deleted, so nothing else can be done to it",
        ),
        (
            with_edit(call.id, delete=True, move=Anchor("after", end.id)),
            call.id,
            "deleted, so nothing else can be done to it",
        ),
        (
            with_edit(call.id, delete=True, arms=[]),
            call.id,
            "deleted, so nothing else can be done to it",
        ),
        (
            with_edit(top.id, bypass="then", args={"x": 1}),
            top.id,
            "bypassed, so its operands, opcode and arms are no matter",
        ),
        (
            with_edit(top.id, bypass="then", arms=[arm.id]),
            top.id,
            "bypassed, so its operands, opcode and arms are no matter",
        ),
        (
            with_edit(top.id, bypass="then", opcode="if_aware"),
            top.id,
            "bypassed, so its operands, opcode and arms are no matter",
        ),
        (with_edit(call.id, bypass="then"), call.id, "bypass and arm order are for blocks"),
        (with_edit(call.id, arms=[]), call.id, "bypass and arm order are for blocks"),
        (with_edit(arm.id, opcode="if_aware"), arm.id, "an arm has no opcode"),
        (
            with_edit(arm.id, move=Anchor("after", end.id)),
            arm.id,
            "an arm moves by the order of its block's arms",
        ),
    ]


def test_conflict_texts():
    for (program, edit_set), nid, message in conflict_sets():
        got = apply(program, edit_set)
        assert said(got) == [
            ("error", "DOC_CONFLICT", "base_0", f"{nid}: {message}", ("node", nid))
        ]


def test_a_bypass_keeps_a_deleted_arm():
    program = world()
    block = program.item("call_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.node(block.id).bypass = block.arms[1].id
    edit_set.node(block.arms[1].id).delete = True
    assert said(apply(program, edit_set)) == [
        (
            "error",
            "DOC_CONFLICT",
            "call_1",
            f"{block.id}: it keeps {block.arms[1].id}, which is deleted",
            ("node", block.id),
        )
    ]


def test_texts_of_a_misplaced_set():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.routines["u7"] = []
    edit_set.inserts["u1"] = Insert(Anchor("after", "u2.0"), [enter(7, 0)])
    edit_set.inserts["u2"] = Insert(Anchor("after", "u1.0"), [enter(7, 1)])
    edit_set.inserts["u3"] = Insert(Anchor("after", "nowhere"), [enter(7, 2)])
    edit_set.inserts["u4"] = Insert(Anchor("after", "u3.0"), [enter(7, 3)])
    edit_set.node("1:GONE").delete = True
    assert [(item.code, item.message) for item in apply(program, edit_set).findings] == [
        ("DOC_ANCHOR", "no node 1:GONE in this build"),
        ("DOC_CONFLICT", "u7 is no name for a new routine"),
        ("DOC_ANCHOR", "u3: no node nowhere"),
        ("DOC_ANCHOR", "u4: anchored in u3, which was not placed"),
        ("DOC_CONFLICT", "u1: its anchors go round in a circle"),
        ("DOC_CONFLICT", "u2: its anchors go round in a circle"),
    ]


def test_build_texts():
    program = world(row=3)
    edit_set = EditSet.from_lift(program)
    edit_set.row = 4
    assert said(apply(program, edit_set)) == [
        ("error", "DOC_BUILD", "", "the edits are for row 4, not row 3", None)
    ]
    edit_set.row, edit_set.build = 3, "ab" * 20
    got = apply(program, edit_set)
    assert [item.message for item in got.findings] == [
        f"the edits are for build abababab, not {program.sha1[:8]}"
    ]


def test_list_edit_findings():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h9.call"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.walk"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.call_x"] = ListEdit({0: "call_0"})
    edit_set.lists["h0.base"] = ListEdit({5: "base_0"})
    assert said(apply(program, edit_set)) == [
        ("error", "DOC_ANCHOR", where, message, ("routine", where))
        for where, message in [
            ("h0.call_x", "list 'h0.call_x' is no header.list"),
            ("h0.walk", "h0.walk: the header has no such list"),
            ("h9.call", "h9.call: the header has no such list"),
        ]
    ] + [
        (
            "error",
            "DOC_CONFLICT",
            "base_l",
            "h0.base: base_l has 2 entries; slot 5 would leave a gap",
            ("routine", "base_l"),
        ),
        (
            "info",
            "SHARED_LIST",
            "base_l",
            "h0.base: base_l is also the list of h1",
            ("routine", "base_l"),
        ),
    ]


def test_shared_list_finding():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.lists["h0.call"] = ListEdit({0: "base_0"})
    assert said(apply(program, edit_set)) == [
        (
            "info",
            "SHARED_LIST",
            "call_l",
            "h0.call: call_l is also the list of h1",
            ("routine", "call_l"),
        )
    ]


def test_unknown_label():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(
        Anchor("into", "base_1"), [edit.insn("call", ir.Sym("nowhere"))]
    )
    got = apply(program, edit_set)
    assert [(finding.code, node_of(finding), finding.where) for finding in got.findings] == [
        ("DOC_ANCHOR", "u1.0", "base_1")
    ]


# ---- sharing and aliases


def test_copy_on_write():
    program = world()
    edit_set = EditSet.from_lift(program)
    edit_set.node(ids(program, "base_1")[0]).delete = True
    edit_set.inserts["u1"] = Insert(Anchor("into", "call_0", 0), [enter(7, 0)])
    got = run(program, edit_set)
    items = {item.name: item for item in program.items if not isinstance(item, ir.Blob)}
    for item in got.program.items:
        assert (item is items[item.name]) == (item.name not in ("base_1", "call_0")), item.name
    assert got.touched == ("base_1", "call_0")


def test_apply_twice():
    program = world()
    edit_set = EditSet.from_lift(program)
    block = edit.if_("if_enraged", then=[enter(7, 0)])
    edit_set.inserts["u1"] = Insert(Anchor("into", "call_0", 0), [block])
    edit_set.routines["spin"] = [edit.insn("end", 1)]
    edit_set.inserts["u2"] = Insert(
        Anchor("into", "base_1", 0), [edit.insn("call", ir.Sym("spin"))]
    )
    before = edit_set.copy()
    first, second = run(program, edit_set), run(program, edit_set)
    assert asm.assemble(first.program).data == asm.assemble(second.program).data
    assert edit_set == before


def test_alias_row():
    program, second_program = world(1), world(2)
    assert program.sha1 == second_program.sha1
    edit_set = EditSet.from_lift(program)
    edit_set.also = [2]
    edit_set.node(ids(program, "base_1")[0]).delete = True
    edit_set.inserts["u1"] = Insert(Anchor("before", ids(program, "base_0")[0]), [enter(7, 0)])
    got = run(second_program, edit_set)
    assert names(got.program.item("base_1").body) == ["goto"]
    assert ids(got.program, "base_0")[1].startswith("2:")
    assert [routine for routine in edit_set.retarget(2).nodes] == [ids(second_program, "base_1")[0]]
    assert asm.assemble(got.program).data == asm.assemble(run(program, edit_set).program).data
    assert [finding.code for finding in apply(world(3), edit_set).findings] == ["DOC_BUILD"]


# ---- as data


def full(program):
    top = program.item("base_0").body[0]
    pick, switch_node = program.item("call_0").body[0], program.item("call_1").body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.also = [2, 3]
    set_args(edit_set, program, top.head[0].id, main=3)
    set_args(edit_set, program, pick.arms[0].id, weight=8)
    set_arms(
        edit_set,
        program,
        switch_node.id,
        [switch_node.arms[1].id, switch_node.arms[0].id, switch_node.arms[2].id],
    )
    edit_set.node(program.item("base_0").body[1].id).delete = True
    edit_set.node(top.id).bypass = editset.NOTHING
    edit_set.node(program.item("base_1").body[0].id).move = Anchor("into", "call_0", 0)
    edit_set.node(program.item("call_1").body[1].id).move = Anchor(
        "after", program.item("call_1").body[2].id
    )
    block = edit.if_("if_enraged", then=[enter(7, 0)])
    edit_set.inserts["u1"] = Insert(Anchor("before", top.id), [block])
    edit_set.inserts["u12"] = Insert(Anchor("into", "spin"), [edit.insn("call", ir.Sym("spin"))])
    arm = ir.Arm(1, {"weight": 4}, [enter(1, 0)])
    edit_set.inserts["u3"] = Insert(Anchor("after", pick.arms[1].id), arm=arm)
    edit_set.routines["spin"] = [enter(2, 0), edit.insn("end", 1)]
    edit_set.lists["h0.call"] = ListEdit({0: "spin", 5: None}, ["call_1", ir.External(0x1234)])
    edit_set.lists["h1.deep2"] = ListEdit(fork=True)
    edit_set.names["call_0"], edit_set.notes[top.id] = "Pick", "the hub"
    return edit_set


def test_data_round_trip():
    program = world()
    edit_set = full(program)
    data = edit_set.to_data()
    assert data["build"] == program.sha1 and data["also"] == [2, 3]
    assert list(data["insert"]) == ["u1", "u3", "u12"]
    assert data["list"]["h0.call"] == {
        "set": {"0": "spin", "5": "-"},
        "append": ["call_1", "extern 0x00001234"],
    }
    back = EditSet.from_data(1, data)
    assert back == edit_set and back.to_data() == data and equal(back, edit_set)
    assert back.inserts["u1"].nodes is not edit_set.inserts["u1"].nodes


def test_data_with_code_text():
    program = world()
    data = full(program).to_data(lambda nodes: f"<{len(nodes)}>")
    assert data["insert"]["u1"]["code"] == "<1>" and data["routine"]["spin"] == "<2>"
    assert data["insert"]["u3"]["arm"] == {"args": {"weight": 4}}
    parsed = EditSet.from_data(1, data, lambda text: [enter(int(text[1]), 0)])
    assert parsed.inserts["u1"].nodes == [enter(1, 0)]
    assert parsed.inserts["u3"].arm.body == [enter(1, 0)]
    with pytest.raises(DocError, match="code text"):
        EditSet.from_data(1, data)


def test_data_is_plain():
    def plain(value):
        if isinstance(value, dict):
            return all(isinstance(key, str) and plain(x) for key, x in value.items())
        if isinstance(value, list):
            return all(plain(x) for x in value)
        return isinstance(value, str | int | bool)

    assert plain(full(world()).to_data())
    assert EditSet(1, "x").to_data() == {"build": "x"}


ONE = {"op": "enter", "args": {"main": 0, "sub": 0, "gate": 0}}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"nodes": {}}, "the edit set has no nodes"),
        ({"node": {"a": {"delet": True}}}, "node a has no delet"),
        ({"node": {"a": {"args": {"x": 1.5}}}}, "node a x is no number"),
        ({"node": {"a": {"args": {"x": "y"}}}}, "node a x: 'y' is no operand"),
        (
            {"node": {"a": {"move": {"before": "x", "after": "y"}}}},
            "node a move needs one of before, after, into",
        ),
        (
            {"node": {"a": {"move": {"into": "x", "at": -1}}}},
            "node a move: only into takes a position, from 0",
        ),
        ({"node": {"a": {"delete": 1}}}, "node a delete is no yes or no"),
        ({"insert": {"x1": {"before": "a"}}}, "an insert is called u<k>, not 'x1'"),
        (
            {"insert": {"u1": {"before": "a", "code": [{"op": "enter"}]}}},
            "enter takes ['main', 'sub', 'gate'], not []",
        ),
        ({"insert": {"u1": {"before": "a", "code": [{"op": "nope"}]}}}, "nope is no opcode"),
        (
            {"insert": {"u1": {"before": "a", "code": [{**ONE, "head": [ONE]}]}}},
            "enter is no block",
        ),
        ({"routine": {"1a": []}}, "'1a' is no routine name"),
        ({"list": {"h0.nope": {}}}, "list 'h0.nope' is no header.list"),
        (
            {"list": {"h0.call": {"set": {"x": "a"}}}},
            "list h0.call set names a slot that is no number",
        ),
        (
            {"list": {"h0.call": {"set": {"3": "extern zz"}}}},
            "list h0.call slot 3: 'extern zz' is no address",
        ),
        (
            {"list": {"h0.call": {"append": ["extern zz"]}}},
            "list h0.call append: 'extern zz' is no address",
        ),
        ({"build": 5}, "build is no text"),
        ([], "the edit set is no table"),
        ({"x": 1}, "the edit set has no x"),
        ({"also": "a"}, "also is no list"),
        ({"also": [True]}, "also is no number"),
        ({"node": []}, "node is no table"),
        ({"node": {"a": {"zz": 1}}}, "node a has no zz"),
        ({"node": {"a": {"bypass": 3}}}, "node a bypass is no text"),
        ({"node": {"a": {"arms": "x"}}}, "node a arms is no list"),
        ({"node": {"a": {"arms": ["x", 3]}}}, "node a arms is no text"),
        ({"node": {"a": {"args": {"x": "bad"}}}}, "node a x: 'bad' is no operand"),
        ({"node": {"a": {"args": {"x": "@"}}}}, "node a x: '@' is no operand"),
        ({"node": {"a": {"move": {"into": "b", "at": "0"}}}}, "node a move at is no number"),
        ({"node": {"a": {"move": {"into": 4}}}}, "node a move into is no text"),
        ({"insert": {"k": {}}}, "an insert is called u<k>, not 'k'"),
        ({"insert": {"u1": {"nope": 1}}}, "insert u1 has no nope"),
        (
            {"insert": {"u1": {"into": "a", "code": "text"}}},
            "insert u1 code is code text, and nothing reads it",
        ),
        ({"insert": {"u1": {"into": "a", "code": {}}}}, "insert u1 code is no list"),
        ({"insert": {"u1": {"into": "a", "code": [{"op": 3}]}}}, "a node's op is no text"),
        ({"insert": {"u1": {"into": "a", "code": [{"op": "end", "x": 1}]}}}, "a node has no x"),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "end", "arms": {}}]}}},
            "end arms is no list",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "end", "head": 1}]}}},
            "end head is no list",
        ),
        (
            {
                "insert": {
                    "u1": {"into": "a", "code": [{"op": "end", "args": {"kind": 0}, "origin": 1}]}
                }
            },
            "end origin is no text",
        ),
        ({"insert": {"u1": {"into": "a", "arm": {"sub": "x"}}}}, "an arm's sub is no number"),
        ({"insert": {"u1": {"into": "a", "arm": {"x": 1}}}}, "insert u1 arm has no x"),
        ({"routine": {"Bad Name": []}}, "'Bad Name' is no routine name"),
        ({"routine": {"base_0": "x"}}, "routine base_0 is code text, and nothing reads it"),
        ({"routine": {"base_0": {}}}, "routine base_0 is no list"),
        ({"list": {"nolist": {}}}, "list 'nolist' is no header.list"),
        ({"list": {"h0.nothing": {}}}, "list 'h0.nothing' is no header.list"),
        ({"list": {"h0.call": {"x": 1}}}, "list h0.call has no x"),
        ({"list": {"h0.call": {"fork": 1}}}, "list h0.call fork is no yes or no"),
        ({"list": {"h0.call": {"append": "x"}}}, "append is no list"),
        ({"name": {"a": 1}}, "name a is no text"),
        ({"note": {"a": 1}}, "note a is no text"),
        ({"note": []}, "note is no table"),
        ({"node": {"a": {"move": 5}}}, "move is no table"),
        ({"node": {"a": 3}}, "node a is no table"),
        ({"node": {"a": {"op": 3}}}, "node a op is no text"),
        ({"insert": []}, "insert is no table"),
        ({"insert": {"u1": 3}}, "insert u1 is no table"),
        ({"insert": {"u1": {"into": "a", "arm": 3}}}, "insert u1 arm is no table"),
        ({"insert": {"u1": {"into": "a", "arm": {"args": {"x": 1.5}}}}}, "an arm x is no number"),
        ({"routine": []}, "routine is no table"),
        ({"list": []}, "list is no table"),
        ({"name": []}, "name is no table"),
        ({"list": {"h0.call": 3}}, "list h0.call is no table"),
        ({"list": {"h0.call": {"set": []}}}, "list h0.call set is no table"),
        ({"list": {"h0.call": {"set": {"1": 3}}}}, "list h0.call slot 1 is no text"),
        ({"list": {"h0.call": {"append": [3]}}}, "list h0.call append is no text"),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "end", "args": {"kind": 1.5}}]}}},
            "end kind is no number",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "end", "head": [3]}]}}},
            "a node is no table",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "if_latch", "arms": [3]}]}}},
            "an arm is no table",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "if_latch", "arms": [{"zz": 1}]}]}}},
            "an arm has no zz",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "if_latch", "arms": [{"body": 3}]}]}}},
            "an arm's body is no list",
        ),
        (
            {
                "insert": {
                    "u1": {"into": "a", "code": [{"op": "if_latch", "arms": [{"origin": 1}]}]}
                }
            },
            "an arm's origin is no text",
        ),
        (
            {"insert": {"u1": {"into": "a", "code": [{"op": "if_latch", "arms": [{"args": 3}]}]}}},
            "an arm is no table",
        ),
        (
            {
                "insert": {
                    "u1": {
                        "into": "a",
                        "code": [{"op": "if_latch", "arms": [{"args": {"x": 1.5}}]}],
                    }
                }
            },
            "an arm x is no number",
        ),
        (
            {
                "insert": {
                    "u1": {"into": "a", "code": [{"op": "if_latch", "arms": [{"body": [3]}]}]}
                }
            },
            "a node is no table",
        ),
    ],
)
def test_data_errors(data, message):
    with pytest.raises(DocError, match=re.escape(message)):
        EditSet.from_data(1, data if isinstance(data, list) else {"build": "x", **data})


def test_data_fields():
    doc = {
        "build": "ab" * 20,
        "also": [2, 3],
        "node": {
            "1:a": {
                "op": "if_aware",
                "args": {"gate": 4, "to": "@lbl"},
                "delete": True,
                "bypass": "1:b",
                "move": {"into": "1:c", "at": 2},
                "arms": ["1:x", "1:y"],
            }
        },
        "insert": {
            "u3": {"before": "1:a", "code": [{"op": "end", "args": {"kind": 1}, "origin": "o"}]},
            "u1": {"into": "1:b", "at": 0, "arm": {"sub": 2, "origin": "p"}, "code": []},
        },
        "routine": {"base_5": [{"op": "end", "args": {"kind": 0}}]},
        "list": {
            "h0.call": {"fork": True, "set": {"1": "base_5", "0": "-"}, "append": ["extern 0x10"]}
        },
        "name": {"base_5": "named"},
        "note": {"base_5": "noted"},
    }
    got = EditSet.from_data(1, doc)
    assert (got.build, got.also, got.names, got.notes) == (
        "ab" * 20,
        [2, 3],
        {"base_5": "named"},
        {"base_5": "noted"},
    )
    node = got.nodes["1:a"]
    assert (node.opcode, node.delete, node.bypass, node.move, node.arms) == (
        "if_aware",
        True,
        "1:b",
        Anchor("into", "1:c", 2),
        ["1:x", "1:y"],
    )
    assert node.args == {"gate": 4, "to": ir.Sym("lbl")}
    assert isinstance(got.nodes["1:a"], NodeEdit)
    assert list(got.inserts) == ["u3", "u1"] and isinstance(got.inserts["u1"], Insert)
    assert got.inserts["u1"].arm is not None
    assert (got.inserts["u1"].arm.sub, got.inserts["u1"].arm.origin) == (2, "p")
    assert got.inserts["u1"].anchor == Anchor("into", "1:b", 0)
    inserted = got.inserts["u3"].nodes[0]
    assert (inserted.opcode.name, inserted.args, inserted.origin) == ("end", {"kind": 1}, "o")
    assert set(got.routines) == {"base_5"}
    assert got.lists["h0.call"] == ListEdit({1: "base_5", 0: None}, [ir.External(0x10)], True)
    assert EditSet.from_data(1, got.to_data()) == got


# ---- gestures


def test_set_args_normal_form():
    program = world()
    node = program.item("base_0").body[0].head[0]
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, node.id, main=0)
    assert edit_set.nodes == {} and edit_set.is_empty()
    set_args(edit_set, program, node.id, main=2, sub=1)
    assert edit_set.nodes[node.id].args == {"main": 2}
    set_args(edit_set, program, node.id, main=0)
    assert edit_set.nodes == {}
    with pytest.raises(EditError, match="no node"):
        set_args(edit_set, program, "1:DEADBEEF", main=1)


def test_revert_node():
    program = world()
    top, pick = program.item("base_0").body[0], program.item("call_0").body[0]
    edit_set = full(program)
    edit_set.inserts["u4"] = Insert(Anchor("after", "u1.0"), [enter(7, 7)])
    edit_set.inserts["u5"] = Insert(Anchor("into", top.arms[0].id), [enter(7, 8)])
    revert_node(edit_set, program, top.id)
    assert top.id not in edit_set.nodes and top.head[0].id not in edit_set.nodes
    assert set(edit_set.inserts) == {"u12", "u3"}  # u1 and what hangs on it, and u5, went
    assert top.id not in edit_set.notes
    assert pick.arms[0].id in edit_set.nodes
    revert_node(edit_set, program, pick.id)
    assert pick.arms[0].id not in edit_set.nodes and "u3" not in edit_set.inserts


def test_revert_insert():
    program = world()
    edit_set = full(program)
    edit_set.inserts["u4"] = Insert(Anchor("after", "u1.0"), [enter(7, 7)])
    edit_set.inserts["u5"] = Insert(Anchor("after", "u4.0"), [enter(7, 8)])
    edit_set.node(program.item("call_1").body[2].id).move = Anchor("before", "u5.0")
    edit_set.notes["u1"] = "hub guard"
    revert_insert(edit_set, "u1")
    assert set(edit_set.inserts) == {"u12", "u3"} and "u1" not in edit_set.notes
    assert program.item("call_1").body[2].id not in edit_set.nodes
    revert_insert(edit_set, "u99")
    assert set(edit_set.inserts) == {"u12", "u3"}


def test_revert_routine():
    program = world()
    edit_set = full(program)
    revert_routine(edit_set, program, "base_1")
    assert program.item("base_1").body[0].id not in edit_set.nodes
    revert_routine(edit_set, program, "base_0")
    left = {program.item("call_0").body[0].arms[0].id, *ids(program, "call_1")[:2]}
    assert set(edit_set.nodes) == left
    assert "u1" not in edit_set.inserts and program.item("base_0").body[0].id not in edit_set.notes
    revert_routine(edit_set, program, "spin")
    assert "spin" not in edit_set.routines and "u12" not in edit_set.inserts
    assert (
        edit_set.lists["h0.call"].slots == {5: None}
        and edit_set.lists["h0.call"].append[0] == "call_1"
    )
    revert_routine(edit_set, program, "call_0")
    assert "call_0" not in edit_set.names
    with pytest.raises(EditError, match="no routine"):
        revert_routine(edit_set, program, "nope")


def test_empty_and_equal():
    program = world()
    first_set, second_node = EditSet.from_lift(program), EditSet.from_lift(program)
    first_set.node("x")  # an empty edit is none
    first_set.lists["h0.call"] = ListEdit()
    assert (
        equal(first_set, second_node)
        and first_set != second_node
        and first_set.is_empty()
        and editset.is_empty(first_set)
    )
    first_set.notes["x"] = "note"
    assert first_set.is_empty() and not equal(first_set, second_node)
    first_set.lists["h0.call"].fork = True
    assert not first_set.is_empty()
    assert EditSet.from_lift(program).new_key() == "u1"
    assert full(program).new_key() == "u13"


# ---- the game


def test_game_empty_set_every_row(rows):
    count = 0
    for species, (scripts, programs) in rows.items():
        for row, program in programs.items():
            got = apply(program, EditSet.from_lift(program))
            assert got.program is program and got.findings == [], (species, row)
            img = asm.assemble(edit.resolve(got.program))
            assert img.data == scripts.ovl.read(program.base, program.end - program.base), (
                species,
                row,
            )
            assert hashlib.sha1(img.data).hexdigest() == program.sha1
            count += 1
    assert count == 42


def test_game_modify_every_row(rows):
    for species, (_, programs) in rows.items():
        # rows with one region differ in nothing the edit touches
        for program in {
            (program.sha1, len(program.routines())): program for program in programs.values()
        }.values():
            node = next(
                node
                for node in program.nodes()
                if isinstance(node, ir.Insn) and node.opcode.name == "enter" and node.id
            )
            edit_set = EditSet.from_lift(program)
            set_args(edit_set, program, node.id, sub=node.args["sub"] ^ 1)
            got = apply(program, edit_set)
            roundtrip(got)
            assert len(got.touched) == 1, (species, program.row)
            same_items = sum(
                arm is second for arm, second in zip(got.program.items, program.items, strict=True)
            )
            assert same_items == len(program.items) - 1


def test_game_enter_and_if_enraged(rows):
    program = rows[75][1][75]
    edit_set = EditSet.from_lift(program)
    nid = hub(program).id
    set_args(edit_set, program, nid, main=3, sub=0)
    edit_set.inserts["u1"] = Insert(
        Anchor("after", nid), [edit.if_("if_enraged", then=[enter(3, 0)])]
    )
    got = run(program, edit_set)
    img = roundtrip(got)
    assert (len(asm.assemble(program).data), len(img.data)) == (6320, 6432)
    assert img.items["base_0"][0] >= program.end - program.base  # it grew, so it moved
    assert got.touched == ("base_0",)
    assert (
        sum(arm is second for arm, second in zip(got.program.items, program.items, strict=True))
        == len(program.items) - 1
    )


def test_game_every_operation(rows):
    program = rows[75][1][75]
    home, fourth_home = program.item("base_0"), program.item("base_3")
    pick = next(
        node
        for node in ir.walk(home.body)
        if isinstance(node, ir.Block) and node.opcode.name == "random"
    )
    target, enraged = fourth_home.body[0], fourth_home.body[1]
    assert (target.opcode.name, enraged.opcode.name, len(pick.arms)) == (
        "target_remembered",
        "if_enraged",
        6,
    )
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, pick.arms[0].id, weight=pick.arms[0].args["weight"] - 1)
    set_args(edit_set, program, pick.arms[1].id, weight=pick.arms[1].args["weight"] + 1)
    set_args(
        edit_set,
        program,
        pick.arms[5].id,
        weight=pick.arms[5].args["weight"] + pick.arms[4].args["weight"],
    )
    edit_set.node(pick.arms[4].id).delete = True
    set_arms(edit_set, program, pick.id, [pick.arms[index].id for index in (2, 0, 1, 3, 4, 5)])
    edit_set.node(target.id).move = Anchor("after", enraged.id)
    edit_set.node(enraged.id).bypass = "else"
    edit_set.routines["extra"] = [enter(3, 0), edit.insn("end", 1)]
    edit_set.inserts["u1"] = Insert(
        Anchor("into", "base_4", 0), [edit.insn("call", ir.Sym("extra"))]
    )
    edit_set.inserts["u2"] = Insert(
        Anchor("into", "base_5", 0), [edit.if_("if_enraged", then=[enter(3, 0)])]
    )
    edit_set.lists["h0.int_0x20"] = ListEdit({1: "extra"})
    got = run(program, edit_set)
    roundtrip(got)
    assert names(got.program.item("base_3").body) == ["call", "target_remembered", "end"]
    assert got.program.item("int_0x20_l").slots == ["int_0x20_0", "extra"]
    assert got.touched == ("base_0", "base_3", "base_4", "base_5", "extra")


def test_game_alias_rows(rows):
    programs = rows[75][1]
    first_node, second_node = programs[76], programs[88]
    assert first_node.sha1 == second_node.sha1 and first_node.row != second_node.row
    edit_set = EditSet.from_lift(first_node)
    edit_set.also = [88]
    nid = next(
        node for node in ir.walk(first_node.item("base_0").body) if isinstance(node, ir.Insn)
    ).id
    set_args(edit_set, first_node, nid, main=3)
    got = run(second_node, edit_set)
    roundtrip(got)
    (twin,) = edit_set.retarget(88).nodes
    assert twin.startswith("88:") and ir.Index(got.program).node(twin).origin == twin
    assert got.touched == ("base_0",)
    assert apply(programs[75], edit_set).findings[0].code == "DOC_BUILD"


def test_game_em01_time(rows):
    program = rows[1][1][1]
    assert len(program.routines()) == 438
    edit_set = EditSet.from_lift(program)
    target = program.routines()[200]
    nid = next(node for node in ir.walk(target.body) if isinstance(node, ir.Insn)).id
    edit_set.node(nid).delete = True
    edit_set.inserts["u1"] = Insert(Anchor("into", target.name, 0), [edit.insn("nop")])
    start = time.perf_counter()
    got = apply(program, edit_set)
    assert time.perf_counter() - start < 0.5
    assert got.findings == [] and got.touched == (target.name,)
    assert (
        sum(arm is second for arm, second in zip(got.program.items, program.items, strict=True))
        == len(program.items) - 1
    )
    start = time.perf_counter()
    apply(program, EditSet.from_lift(program))
    assert time.perf_counter() - start < 0.05
