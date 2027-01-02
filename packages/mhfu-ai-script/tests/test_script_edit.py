# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
import time
from functools import partial

import mhfu_ai_script as script
import pytest
from mhfu.memory import Image, Space
from mhfu_ai_script import asm, check, disasm, edit, ir, lift, walk
from mhfu_ai_script.check import node_of
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.opcodes import BY_NAME, Ref, slot
from mhfu_ai_script.testing import PROGRAM_BASE as BASE
from mhfu_ai_script.testing import first_enter, plain
from mhfu_ai_script.testing import native as native_program

hub = partial(first_enter, main=0, sub=1, gate=0)
native = partial(native_program, tails=True)

MOVED = 0x0020_0000


def hexed(*parts):
    return bytes.fromhex("".join(parts))


def reader(raw):
    """The bytes at BASE; past them the sentinel."""

    def read(address):
        return raw[address - BASE] if 0 <= address - BASE < len(raw) else script.SENTINEL

    return read


# ---- walk


def test_step_is_length():
    read = reader(hexed("3900", "05000100", "1c0002", "0603010001", "ff00"))
    assert [walk.step(read, BASE + opcode) for opcode in (0, 2, 9)] == [2, 4, 5]
    assert all(
        walk.step(read, BASE + opcode) == disasm.length(read, BASE + opcode) for opcode in (0, 2, 9)
    )
    assert walk.step(read, BASE + 6) == 6  # a switch's opener takes a case marker with it


def test_step_short_and_stall():
    read = reader(hexed("940001", "940105", "9403", "00"))
    assert disasm.length(read, BASE) == 3 and walk.step(read, BASE) == 5
    assert walk.step(read, BASE + 3) == 3  # a case marker is not an opener
    assert walk.step(read, BASE + 8) == 0  # no case in the table


def test_scan_markers():
    read = reader(hexed("3900", "05000100", "3901", "05000200", "3902", "ff00"))
    stmt = walk.scan(read, BASE)
    assert (stmt.markers, stmt.steps, stmt.stop) == ([BASE + 6, BASE + 12], 2, None)
    assert disasm.markers(read, BASE) == stmt.markers
    assert walk.scan(read, BASE + 6).markers == [BASE + 12]  # from a marker on


def test_scan_skips_inner_blocks():
    read = reader(hexed("3900", "3900", "3901", "3902", "3901", "3902", "ff00"))
    assert walk.scan(read, BASE).markers == [BASE + 8, BASE + 10]
    assert walk.scan(read, BASE + 2).markers == [BASE + 4, BASE + 6]


def test_scan_guard():
    def scan(count):
        return walk.scan(reader(hexed("3900") + b"\x92" * count + hexed("3902")), BASE)

    assert walk.GUARD == 1000
    assert (scan(999).stop, scan(999).steps) == (None, 1000)
    assert (scan(1000).stop, scan(1000).markers) == ("guard", [])
    assert scan(1000).steps == 1000


def test_scan_stall_and_sentinel():
    stall = walk.scan(reader(hexed("3900", "00", "3902")), BASE)
    assert (stall.stop, stall.steps) == ("stall", 1)
    sentinel = walk.scan(reader(hexed("3900", "05000100")), BASE)
    assert (sentinel.stop, sentinel.steps) == ("sentinel", 2)
    assert walk.scan(reader(hexed("3900", "3901", "95", "3902")), BASE).markers == [BASE + 2]


def test_scan_short_opener():
    raw = hexed("940001", "940192", "05000100", "9403")
    read = reader(raw)
    assert disasm.markers(read, BASE) == [BASE + 3, BASE + 10]
    stmt = walk.scan(read, BASE)  # the first case is stepped over; its value reads as a nop
    assert (stmt.markers, stmt.stop) == ([BASE + 10], None)
    stalls = walk.scan(reader(hexed("940001", "940100", "9403")), BASE)
    assert (stalls.markers, stalls.stop) == ([], "stall")


# ---- a native program by hand


def ins(name, **args):
    return ir.Insn(BY_NAME[name], args)


def blk(name, head=(), arms=(), **args):
    return ir.Block(BY_NAME[name], args, list(head), list(arms))


def arm(sub, *body, **args):
    return ir.Arm(sub, args, list(body))


def enter(main, sub):
    return ins("enter", main=main, sub=sub, gate=0)


def world():
    """Two routines (18 and 17 bytes, 6 and 7 of padding), their lists and a header."""
    top = blk("if_latch", [enter(0, 1)], [arm(1, enter(0, 2))])
    pick = blk("random", arms=[arm(1, enter(1, 0), weight=16), arm(1, weight=16)])
    fields = ["base_l", "call_l", *[None] * 13]
    return native(
        ir.Program(
            1,
            BASE,
            [
                ir.Routine("base_0", [top, ins("call", routine=0), ins("end", kind=0)]),
                ir.Routine("call_0", [pick, ins("end", kind=1)]),
                ir.Table("base_l", ["base_0"]),
                ir.Table("call_l", ["call_0", None]),
                ir.Header("h0", fields, tuple(range(17))),
            ],
        )
    )


def word(img, name, index=0):
    off = img.items[name][0] + 4 * index
    return struct.unpack_from("<I", img.data, off)[0]


def test_world_is_native():
    program = world()
    img = asm.assemble(program)
    assert [(name, img.items[name]) for name in ("base_0", "call_0", "base_l", "call_l", "h0")] == [
        ("base_0", (0, 24)),
        ("call_0", (24, 24)),
        ("base_l", (48, 4)),
        ("call_l", (56, 8)),
        ("h0", (64, 60)),
    ]
    assert program.end == BASE + 124 and len(img.data) == 124
    assert asm.assemble(program, MOVED).data == img.placed_at(MOVED)


def test_relayout_zero_tail_absorbs():
    program = world()
    program.items[0].body.insert(-1, enter(0, 3))
    img = asm.assemble(program)
    assert img.items["base_0"] == (0, 24) and img.items["call_0"] == (24, 24)
    assert len(img.data) == 124 and img.data[20:22] == bytes([0xFF, 0x00])


def test_relayout_nonzero_tail_stays():
    program = world()
    program.items[0].tail = bytes(5) + b"\x12"
    program.items[0].body.insert(-1, ins("walk_next"))
    img = asm.assemble(program)
    assert img.items["base_0"][0] >= 124  # a byte more, and the tail ends in one it cannot give
    assert img.data[:24] == bytes(24)


def test_relayout_moves_routine():
    program = world()
    program.items[0].body[1:1] = [enter(0, 3), enter(0, 4), enter(0, 5)]
    img = asm.assemble(program)
    off, size = img.items["base_0"]
    assert (off, size) == (128, 36) and len(img.data) == 128 + 36
    assert img.data[:24] == bytes(24)  # the vacated span is zero
    assert word(img, "base_l") == BASE + off and img.items["base_l"][0] in img.relocs
    assert img.items["call_0"] == (24, 24) and img.items["h0"] == (64, 60)
    assert img.placed_at(MOVED)[img.items["base_l"][0] :][:4] == struct.pack("<I", MOVED + off)


def test_relayout_origin_follows():
    program = world()
    program.items[0].body[1:1] = [enter(0, 3), enter(0, 4), enter(0, 5)]
    img = asm.assemble(program)
    native = [x for x in ir.walk(program.items[0].body) if x.pc is not None]
    assert len(native) == 6
    for x in native:
        assert img.origin[x.pc] == img.nodes[x.id][0] >= 128
    top = program.items[0].body[0]
    assert img.origin[top.close] == img.closes[top.id] and img.data[img.closes[top.id]] == 0x39


def test_relayout_grown_list_moves():
    program = world()
    program.items[3].slots.append("call_0")
    img = asm.assemble(program)
    assert img.items["call_l"] == (128, 12) and img.items["base_l"] == (48, 4)
    assert word(img, "h0", 1) == BASE + 128 and word(img, "call_l", 2) == BASE + 24
    assert img.data[56:64] == bytes(8)


def test_relayout_header_last():
    program = world()
    program.items[0].body[1:1] = [enter(0, 3), enter(0, 4), enter(0, 5)]
    program.items.append(ir.Routine("fresh", [ins("end", kind=1)]))
    program.items[4].fields.append("base_l")  # a field more: the header no longer fits its place
    img = asm.assemble(program)
    fresh, moved, header = (img.items[name][0] for name in ("fresh", "base_0", "h0"))
    assert moved < fresh < header  # new and moved items in program order, the header after
    assert header == img.headers[program.items[4].address] and header % 8 == 0
    assert len(img.data) == header + 64
    assert word(img, "h0", 15) == BASE + 48 and img.data[64:124] == bytes(60)


def test_relayout_unlifted_program():
    program = ir.Program(
        1, BASE, [ir.Routine("a", [ins("end", kind=0)], address=BASE), ir.Table("t", [], BASE + 2)]
    )
    assert asm.assemble(program).data == b"\xff\x00"


def test_sym_refused():
    program = ir.Program(1, BASE, [ir.Routine("a", [ins("call", routine=ir.Sym("x"))])])
    with pytest.raises(asm.AssembleError, match="call edit.resolve first"):
        asm.assemble(program)


def test_closes():
    program = world()
    img = asm.assemble(program)
    random = program.items[1].body[0]
    assert img.closes[random.id] == img.nodes[random.arms[1].id][0] + 3
    assert img.data[img.closes[random.id] :][:2] == bytes([0x80, 0xFF])


# ---- ir


def test_index():
    program = world()
    index = ir.Index(program)
    top = program.items[0].body[0]
    first, other = top.head[0], top.arms[0]
    assert index.starting_at(top.pc) == (top,) and index.starting_at(top.close) == (top,)
    assert index.starting_at(other.pc) == (other,) and index.starting_at(top.pc + 1) == ()
    assert index.ending_at(other.pc) is first and index.ending_at(top.pc) is None
    assert index.node(first.id) is first and index.node(other.id) is other
    assert (
        index.routine(other.id) is program.items[0]
        and index.routine(program.items[1].body[1].id) is program.items[1]
    )
    assert index.home(first.id) is top.head and index.home(top.id) is program.items[0].body
    assert index.home(other.body[0].id) is other.body
    assert first.id in index and "zz" not in index
    assert index.block_of(other.id) is top and index.block_of(first.id) is None
    for bad in (index.node, index.routine, index.home):
        with pytest.raises(KeyError):
            bad("zz")
    with pytest.raises(KeyError):
        index.home(other.id)  # an arm sits in no list of nodes
    assert (
        program.starting_at(top.close) == index.starting_at(top.close)
        and program.ending_at(other.pc) is first
    )


def test_origin_defaults():
    assert ins("end", kind=0).origin is None and blk("if_latch").origin is None
    assert arm(1).origin is None


def test_fresh_counts_extra():
    program = world()
    assert program.fresh() == "n11"
    assert program.fresh([ir.Insn(BY_NAME["end"], {"kind": 0}, "n20"), arm(1)]) == "n21"


def test_labels():
    call = ins("call", routine=ir.Sym("x"))
    assert ir.labels(call) == [("routine", ir.Sym("x"), Ref("call", 1, 0))]
    walk_ = ins("walk", mode=0, limit=1, stages=ir.Sym("a"), step=2, arrive=ir.Sym("b"))
    assert [(name, label.kind) for name, _, label in ir.labels(walk_)] == [
        ("stages", "stages"),
        ("arrive", "walk"),
    ]
    deep = ins("call_deep", table=2, routine=ir.Sym("d"))
    assert ir.labels(deep) == [("routine", ir.Sym("d"), Ref("call", 17, 0))]
    assert ir.labels(ins("call", routine=3)) == [] and ir.labels(blk("if_latch")) == []
    assert ir.labels(ins("enter", main=0, sub=ir.Sym("s"), gate=0)) == []  # no list there


def test_reach_follows_labels():
    program = world()
    spin = ir.Routine("spin", [ins("end", kind=1)])
    lone = ir.Routine("lone", [ins("end", kind=1)])
    program.items += [spin, lone]
    program.items[0].body.insert(1, ins("call", routine=ir.Sym("spin")))
    arm_ = ins("route_arm", list=ir.Sym("lone"), count=1, body=ir.Sym("lone"), loop=0)
    program.items[0].body.insert(1, arm_)
    reach = program.reach()
    assert reach["spin"] == reach["lone"] == ("h0",)


# ---- builders


def encoded(*nodes):
    return asm.assemble(ir.Program(1, BASE, [ir.Routine("r", list(nodes))])).data


def ent(main, sub):
    return edit.insn("enter", main, sub, 0)


def test_insn():
    insn_node = edit.insn("enter", 3, 0, 0)
    assert (
        insn_node.opcode.name,
        insn_node.args,
        insn_node.id,
        insn_node.pc,
        insn_node.origin,
    ) == (
        "enter",
        {"main": 3, "sub": 0, "gate": 0},
        "",
        None,
        None,
    )
    assert edit.insn("walk_next").args == {} and edit.insn("call", ir.Sym("x")).args[
        "routine"
    ] == ir.Sym("x")
    assert encoded(edit.insn("set_target", 3, 1, 0xBBCC)) == hexed("0603", "01", "bbcc")
    assert encoded(edit.insn("set_target", 2, 1, 2)) == hexed("0602", "0102")
    assert edit.insn("set_target", 2, 1, 2).args == {"kind": 2, "a": 1, "b": 2}
    assert encoded(edit.insn("end", 0xFB)) == hexed("fffb")


@pytest.mark.parametrize(
    ("args", "match"),
    [
        (("if_latch",), "opens a block"),
        (("nope",), "no opcode"),
        (("enter", 1), r"takes \['main', 'sub', 'gate'\]"),
        (("enter", 256, 0, 0), "does not fit 1 byte"),
        (("set_target", 3, 1), r"takes \['kind', 'a', 'section'\]"),
        (("enter", 1.5, 0, 0), "is no number"),
    ],
)
def test_insn_errors(args, match):
    with pytest.raises(EditError, match=match):
        edit.insn(*args)


def test_if_builder():
    latch_node = edit.if_("if_latch", then=[ent(0, 1)])
    assert (
        latch_node.arms == []
        and latch_node.id == ""
        and latch_node.args == {}
        and len(latch_node.head) == 1
    )
    section_node = edit.if_("if_in_section", 0x74, then=[], else_=[ent(0, 2)])
    assert section_node.args == {"section": 0x74} and [
        (x.sub, x.id) for x in section_node.arms
    ] == [(1, "")]
    assert encoded(edit.if_("if_latch", then=[ent(0, 1)], else_=[ent(0, 2)])) == hexed(
        "3900", "05000100", "3901", "05000200", "3902"
    )
    for bad in ("enter", "switch_hp", "repeat"):
        with pytest.raises(EditError, match="is not a if block"):
            edit.if_(bad, then=[])
    with pytest.raises(EditError, match="takes"):
        edit.if_("if_latch", 1, then=[])


def test_switch_builder():
    switch_node = edit.switch(
        "switch_hp", cases=[(5, [ent(0, 1)]), (9, [ent(0, 2)])], default=[ent(0, 3)]
    )
    assert [(arm.sub, arm.args) for arm in switch_node.arms] == [
        (1, {"case": 5}),
        (1, {"case": 9}),
        (2, {}),
    ]
    assert encoded(switch_node) == hexed(
        "1c0002", "1c0105", "05000100", "1c0109", "05000200", "1c02", "05000300", "1c03"
    )
    sec = edit.switch("switch_section", cases=[(0x74, [])])
    assert encoded(sec) == hexed("150001", "15010074", "1503")
    extra = edit.switch("switch_query", 7, cases=[(1, [])])
    assert extra.args == {"arg": 7} and encoded(extra) == hexed("79000107", "790101", "7903")
    bucket = edit.switch("switch_range", cases=[([ent(0, 1)],), ([ent(0, 2)],)])
    assert [arm.args for arm in bucket.arms] == [{}, {}] and encoded(bucket)[:3] == hexed("830001")
    zone = edit.switch("switch_zone_relation", cases=[([],), ([],)])
    assert encoded(zone) == hexed("6200", "6201", "6202", "62ff")
    with pytest.raises(EditError, match="no default"):
        edit.switch("switch_range", cases=[([],)], default=[])
    with pytest.raises(EditError, match="case takes"):
        edit.switch("switch_hp", cases=[([],)])
    with pytest.raises(EditError, match="is not a switch/bucket/zone"):
        edit.switch("if_latch", cases=[])


def test_random_builder():
    loop_node = edit.random([(16, [ent(1, 0)])])
    assert [arm.args["weight"] for arm in loop_node.arms] == [16, 16] and loop_node.arms[
        1
    ].body == []
    assert encoded(loop_node) == hexed("800002", "800110", "05010000", "800210", "80ff")
    assert [arm.args["weight"] for arm in edit.random([(16, []), (16, [])]).arms] == [16, 16]
    assert [arm.args["weight"] for arm in edit.random([]).arms] == [32]
    shifted = edit.random([(20, [])], shift=5)
    assert shifted.opcode.name == "random_shifted" and shifted.args == {"shift": 5}
    assert encoded(shifted) == hexed("85000205", "800114", "80020c", "80ff")
    full = edit.random([(2, [])] * 12 + [(8, [])])
    assert len(full.arms) == 13 and encoded(full)[2] == 13
    with pytest.raises(EditError, match="add up to 33"):
        edit.random([(20, []), (13, [])])
    with pytest.raises(EditError, match="at most 13"):
        edit.random([(1, [])] * 13)
    with pytest.raises(EditError, match="does not fit"):
        edit.random([], shift=300)


def test_repeat_builder():
    loop_node = edit.repeat(3, [ent(0, 1)])
    assert (
        loop_node.args == {"count": 3}
        and loop_node.arms == []
        and encoded(loop_node) == hexed("240003", "05000100", "2401")
    )
    with pytest.raises(EditError, match="does not fit"):
        edit.repeat(256, [])


# ---- node edits


def shape(nodes):
    """The tree as nested names: a block is `(name, head, [arm bodies])`."""
    return [
        node.opcode.name
        if isinstance(node, ir.Insn)
        else (node.opcode.name, shape(node.head), [shape(arm.body) for arm in node.arms])
        for node in nodes
    ]


def test_insert_before_after():
    program = world()
    body = program.items[0].body
    call = body[1]
    edit.insert(program, call.id, [edit.insn("wait", 5)])
    edit.insert(program, call.id, [edit.insn("wait", 6), edit.insn("wait", 7)], after=True)
    assert shape(body) == [shape(body[:1])[0], "wait", "call", "wait", "wait", "end"]
    assert [node.id for node in body[1:]] == ["n11", "n4", "n12", "n13", "n5"]
    assert [node.pc for node in body] == [body[0].pc, None, call.pc, None, None, body[5].pc]
    first = body[0].head[0]
    edit.insert(program, first.id, [edit.insn("wait", 1)])  # into the block's head
    assert shape(body[0].head) == ["wait", "enter"]


def test_insert_into_arm():
    program = world()
    top = program.items[0].body[0]
    other = top.arms[0]
    edit.insert(program, other.id, [edit.insn("wait", 1)])
    edit.insert(program, other.id, [edit.insn("wait", 2)], after=True)
    assert [node.args.get("frames") for node in other.body] == [1, None, 2]


def test_ids_reach_arms():
    program = world()
    block = edit.if_("if_latch", then=[edit.insn("wait", 1)], else_=[edit.insn("wait", 2)])
    edit.put(program, "call_0", [block])
    ids = [node.id for node in ir.walk([block])]
    assert ids == ["n11", "n12", "n13", "n14"] and len({node.id for node in program.nodes()}) == 15
    assert program.fresh() == "n15"
    kept = edit.insn("wait", 3)
    kept.id = "n40"
    edit.put(program, "call_0", [kept, edit.insn("wait", 4)])
    assert [node.id for node in program.items[1].body[:2]] == ["n40", "n41"]


def test_ids_in_use_refused():
    program = world()
    node = edit.insn("wait", 1)
    node.id = "n3"
    with pytest.raises(EditError, match="n3 is in the program already"):
        edit.put(program, "call_0", [node])
    twice = [edit.insn("wait", 1), edit.insn("wait", 1)]
    twice[0].id = twice[1].id = "x"
    with pytest.raises(EditError, match="x is in the program already"):
        edit.put(program, "call_0", twice)
    assert shape(program.items[1].body) == shape(world().items[1].body)


def test_put():
    program = world()
    edit.add(program, ir.Routine("empty", []))
    edit.put(program, "empty", [edit.insn("end", 1)])
    edit.put(program, "empty", [edit.insn("wait", 1)])
    edit.put(program, "empty", [edit.insn("wait", 2)], position=2)
    assert [node.args for node in program.item("empty").body] == [
        {"frames": 1},
        {"kind": 1},
        {"frames": 2},
    ]
    for bad, match in ((3 + 1, "out of range"), (-1, "out of range")):
        with pytest.raises(EditError, match=match):
            edit.put(program, "empty", [], position=bad)
    with pytest.raises(EditError, match="no routine named base_l"):
        edit.put(program, "base_l", [])
    with pytest.raises(EditError, match="no routine named zz"):
        edit.put(program, "zz", [])


def test_remove_and_replace():
    program = world()
    edit.insert(program, program.items[0].body[1].id, [edit.insn("wait", 1), edit.insn("wait", 1)])
    body = program.items[0].body
    second = body[2]
    edit.remove(program, second.id)  # the first of two equal nodes stays
    assert [node.id for node in body] == ["n0", "n11", "n4", "n5"]
    edit.replace(program, "n11", edit.insn("wait", 9))
    assert body[1].args == {"frames": 9} and body[1].id == "n12"  # one past the highest in use
    nested = body[0].head[0]
    edit.replace(program, nested.id, edit.if_("if_latch", then=[]))
    assert shape(body[0].head) == [("if_latch", [], [])] and body[0].head[0].id == "n13"
    edit.remove(program, "n0")
    assert shape(body) == ["wait", "call", "end"]


def test_node_edit_errors():
    program = world()
    arm_ = program.items[0].body[0].arms[0]
    for call in (
        lambda: edit.insert(program, "zz", []),
        lambda: edit.remove(program, "zz"),
        lambda: edit.replace(program, "zz", edit.insn("walk_next")),
    ):
        with pytest.raises(EditError, match="no node zz"):
            call()
    with pytest.raises(EditError, match="is an arm"):
        edit.remove(program, arm_.id)
    with pytest.raises(EditError, match="is an arm"):
        edit.replace(program, arm_.id, edit.insn("walk_next"))
    assert shape(program.items[0].body) == shape(world().items[0].body)


def test_clone():
    program = world()
    top = program.items[0].body[0]
    (copy,) = edit.clone([top])
    assert isinstance(copy, ir.Block) and copy is not top
    assert (copy.id, copy.pc, copy.close, copy.origin) == ("", None, None, top.id)
    assert (copy.arms[0].id, copy.arms[0].pc, copy.arms[0].origin) == ("", None, top.arms[0].id)
    assert copy.head[0].origin == top.head[0].id and copy.arms[0].body[0].pc is None
    copy.head[0].args["sub"] = 7
    assert top.head[0].args["sub"] == 1 and copy.args is not top.args
    edit.put(program, "call_0", [copy])
    assert [node.id for node in ir.walk([copy])] == ["n11", "n12", "n13", "n14"]
    assert top.id == "n0" and copy.origin == "n0"
    assert edit.clone([edit.insn("walk_next")])[0].origin is None  # no source id yet


# ---- modify, move, unwrap, arms


def under(program, name, nid):
    """The node `nid` of routine `name`, wherever it sits."""
    return next(node for node in ir.walk(program.item(name).body) if node.id == nid)


def test_modify():
    program = world()
    first = under(program, "base_0", "n1")  # enter 0 1 0
    edit.modify(program, "n1", sub=2)
    assert (first.id, first.args, first.pc, first.origin) == (
        "n1",
        dict(main=0, sub=2, gate=0),
        None,
        "n1",
    )
    edit.modify(program, "n1", main=4, sub=3)
    assert first.args == dict(main=4, sub=3, gate=0) and first.origin == "n1"
    pick = under(program, "call_0", "n6")
    edit.modify(program, "n7", weight=20)  # an arm
    assert (
        pick.arms[0].args == {"weight": 20}
        and pick.arms[0].pc is None
        and pick.arms[1].pc is not None
    )
    edit.put(program, "call_0", [edit.repeat(2, [])])
    edit.modify(program, "n11", count=5)  # a block's opener
    assert under(program, "call_0", "n11").args == {"count": 5}
    assert pick.pc is not None  # nothing changed in the random itself


def test_modify_layout():
    program = ir.Program(1, 0, [ir.Routine("r", [edit.insn("set_target", 1, 2, 3)])])
    program.item("r").body[0].id = "x"
    edit.modify(program, "x", a=9)
    assert program.item("r").body[0].args == dict(kind=1, a=9, b=3)
    with pytest.raises(EditError, match=r"needs \['section'\] too"):
        edit.modify(program, "x", kind=3)
    edit.modify(program, "x", kind=3, section=0x101)  # b is gone with the layout that had it
    assert program.item("r").body[0].args == dict(kind=3, a=9, section=0x101)


@pytest.mark.parametrize(
    ("nid", "args", "match"),
    [
        ("zz", {"sub": 1}, "no node zz"),
        ("n1", {}, "nothing to change"),
        ("n1", {"volume": 1}, r"takes \['main', 'sub', 'gate'\], not \['volume'\]"),
        ("n1", {"sub": 256}, "does not fit"),
        ("n1", {"sub": "x"}, "no number"),
        ("n0", {"sub": 1}, r"takes \[\], not \['sub'\]"),  # an if has no operands
        ("n2", {"weight": 1}, "takes"),  # an else has none
        ("n7", {"sub": 1}, r"takes \['weight'\]"),
    ],
)
def test_modify_errors(nid, args, match):
    program = world()
    with pytest.raises(EditError, match=match):
        edit.modify(program, nid, **args)
    assert [shape(routine.body) for routine in program.routines()] == [
        shape(routine.body) for routine in world().routines()
    ]
    assert all(node.pc is not None for node in program.nodes())


def test_move_beside():
    program = world()
    body = program.item("base_0").body  # n0 (if), n4 (call), n5 (end)
    edit.move(program, "n4", "n0")
    assert (
        [node.id for node in body] == ["n4", "n0", "n5"]
        and body[0].pc is None
        and body[0].origin == "n4"
    )
    assert body[1].pc is not None and body[1].head[0].pc is not None  # what is inside is as it was
    edit.move(program, "n0", "n5", "after")
    assert [node.id for node in body] == ["n4", "n5", "n0"]
    edit.move(program, "n4", "n1", "after")  # beside a node in a block's head
    assert [node.id for node in under(program, "base_0", "n0").head] == ["n1", "n4"]
    edit.move(program, "n4", "n2", "before")  # beside an arm: the start of its body
    assert [node.id for node in under(program, "base_0", "n2").body] == ["n4", "n3"]
    edit.move(program, "n4", "n2", "after")  # or the end
    assert [node.id for node in under(program, "base_0", "n2").body] == ["n3", "n4"]


def test_move_into():
    program = world()
    edit.move(program, "n8", "base_0", "start")
    edit.move(program, "n3", "base_0", "end")
    edit.move(program, "n5", "n0", "start")  # a block's head
    edit.move(program, "n4", "n9", "end")  # an arm
    ids = {
        node.id: [x.id for x in under(program, "base_0", node.id).head]
        for node in [program.item("base_0").body[1]]
    }
    assert [node.id for node in program.item("base_0").body] == ["n8", "n0", "n3"] and ids == {
        "n0": ["n5", "n1"]
    }
    assert [node.id for node in under(program, "call_0", "n9").body] == ["n4"]
    assert [node.id for node in program.item("call_0").body] == ["n6", "n10"]
    assert all(
        under(program, routine_name, index).pc is None
        for routine_name, index in (("base_0", "n8"), ("base_0", "n3"))
    )


def test_move_a_block_whole():
    program = world()
    edit.move(program, "n0", "call_0", "end")
    out = program.item("call_0").body
    assert [node.id for node in out] == ["n6", "n10", "n0"]
    assert out[2].pc is None and out[2].head[0].pc is not None and out[2].close is not None
    assert [node.id for node in program.item("base_0").body] == ["n4", "n5"]


@pytest.mark.parametrize(
    ("nid", "target", "where", "match"),
    [
        ("n0", "n1", "before", "is n0 or inside it"),
        ("n0", "n0", "after", "is n0 or inside it"),
        ("n0", "n2", "end", "is inside n0"),
        ("n0", "n0", "start", "is inside n0"),
        ("n2", "base_0", "end", "is an arm"),
        ("zz", "base_0", "end", "no node zz"),
        ("n4", "zz", "before", "no node zz"),
        ("n4", "zz", "end", "no routine or node zz"),
        ("n4", "base_0", "before", "no node base_0"),
        ("n4", "n5", "end", "instruction, with no place"),
        ("n4", "n6", "start", "has no head"),
        ("n4", "n0", "sideways", "no place"),
    ],
)
def test_move_errors(nid, target, where, match):
    program = world()
    with pytest.raises(EditError, match=match):
        edit.move(program, nid, target, where)
    assert [shape(routine.body) for routine in program.routines()] == [
        shape(routine.body) for routine in world().routines()
    ]
    assert all(node.pc is not None for node in program.nodes())


@pytest.mark.parametrize(
    ("keep", "want"),
    [
        ("then", ["n1", "n4", "n5"]),
        ("else", ["n3", "n4", "n5"]),
        ("n2", ["n3", "n4", "n5"]),
        (None, ["n4", "n5"]),
    ],
)
def test_unwrap(keep, want):
    program = world()
    edit.unwrap(program, "n0", keep)
    body = program.item("base_0").body
    assert [node.id for node in body] == want
    assert [node.pc is None for node in body] == [True] * (len(want) - 2) + [False, False]
    assert body[0].origin == want[0] if keep else True


def test_unwrap_arms_and_repeats():
    program = world()
    edit.put(program, "call_0", [edit.repeat(2, [edit.insn("wait", 1)])], position=0)
    edit.unwrap(program, "n11", "then")
    edit.unwrap(program, "n6", "n7")
    assert [node.id for node in program.item("call_0").body] == ["n12", "n8", "n10"]


@pytest.mark.parametrize(
    ("nid", "keep", "match"),
    [
        ("n1", "then", "is no block"),
        ("n2", None, "is an arm"),
        ("zz", None, "no node zz"),
        ("n6", "then", "has no then-branch"),
        ("n6", "else", "has no else"),
        ("n6", "n2", "is no arm of n6"),
        ("n0", "n7", "is no arm of n0"),
    ],
)
def test_unwrap_errors(nid, keep, match):
    program = world()
    with pytest.raises(EditError, match=match):
        edit.unwrap(program, nid, keep)
    assert [shape(routine.body) for routine in program.routines()] == [
        shape(routine.body) for routine in world().routines()
    ]


def switch_world():
    program = world()
    edit.put(
        program,
        "call_0",
        [edit.switch("switch_hp", cases=[(1, []), (2, [])], default=[])],
        position=0,
    )
    return program  # n11 is the switch, n12 and n13 its cases, n14 its default


def test_add_arm():
    program = world()
    pick = under(program, "call_0", "n6")
    edit.modify(program, "n9", weight=8)
    edit.add_arm(program, "n6", ir.Arm(1, {"weight": 8}, [edit.insn("wait", 1)]), position=1)
    assert [arm.args["weight"] for arm in pick.arms] == [16, 8, 8]
    assert (pick.arms[1].id, pick.arms[1].body[0].id, pick.pc) == ("n11", "n12", None)
    assert pick.origin == "n6" and pick.arms[0].pc is not None
    edit.insert_arm(program, "n9", ir.Arm(1, {"weight": 1}, []), after=True)
    assert [arm.id for arm in pick.arms] == ["n7", "n11", "n9", "n13"]
    switch_node = switch_world()
    edit.add_arm(switch_node, "n11", ir.Arm(1, {"case": 3}, []), position=2)
    edit.insert_arm(switch_node, "n12", ir.Arm(1, {"case": 0}, []))
    assert [
        (arm.sub, arm.args.get("case")) for arm in under(switch_node, "call_0", "n11").arms
    ] == [
        (1, 0),
        (1, 1),
        (1, 2),
        (1, 3),
        (2, None),
    ]
    top = world()
    edit.delete_arm(top, "n2")  # an if loses its else, and may get one back
    edit.add_arm(top, "n0", ir.Arm(1, {}, [edit.insn("wait", 3)]))
    assert under(top, "base_0", "n0").arms[0].body[0].args == {"frames": 3}


@pytest.mark.parametrize(
    ("block", "arm", "position", "match"),
    [
        ("n0", ir.Arm(1, {}, []), None, "at most one arm"),
        ("n0", ir.Arm(2, {}, []), 0, "at most one arm"),
        ("n11", ir.Arm(1, {"case": 1}, []), 3, "cases and one default, last"),
        ("n11", ir.Arm(2, {}, []), 0, "cases and one default, last"),
        ("n11", ir.Arm(3, {}, []), 0, "cases and one default, last"),
        ("n11", ir.Arm(1, {}, []), 0, "takes \\['case'\\]"),
        ("n11", ir.Arm(1, {"case": 300}, []), 0, "does not fit"),
        ("n11", ir.Arm(1, {"case": 1}, []), 9, "out of range"),
        ("n6", ir.Arm(1, {"case": 1}, []), 0, "takes \\['weight'\\]"),
        ("n6", ir.Arm(2, {"weight": 1}, []), 0, "arms, each of kind 1"),
        ("n1", ir.Arm(1, {}, []), 0, "is no block"),
        ("zz", ir.Arm(1, {}, []), 0, "no node zz"),
    ],
)
def test_add_arm_errors(block, arm, position, match):
    program = switch_world()
    before = [shape(routine.body) for routine in program.routines()]
    with pytest.raises(EditError, match=match):
        edit.add_arm(program, block, arm, position)
    assert [shape(routine.body) for routine in program.routines()] == before


def test_add_arm_too_many():
    program = world()
    for _ in range(11):
        edit.add_arm(program, "n6", ir.Arm(1, {"weight": 0}, []))
    assert len(under(program, "call_0", "n6").arms) == 13
    with pytest.raises(EditError, match="has no marker 14"):
        edit.add_arm(program, "n6", ir.Arm(1, {"weight": 0}, []))
    top = program.item("base_0")
    with pytest.raises(EditError, match="is no arm"):
        edit.insert_arm(program, "n0", ir.Arm(1, {}, []))
    assert top is program.item("base_0")


def test_delete_arm():
    program = switch_world()
    switch_node = under(program, "call_0", "n11")
    edit.delete_arm(program, "n14")
    assert (
        [arm.id for arm in switch_node.arms] == ["n12", "n13"]
        and switch_node.pc is None
        and switch_node.origin is None
    )
    pick = under(program, "call_0", "n6")
    edit.delete_arm(program, "n7")
    assert [arm.id for arm in pick.arms] == ["n9"] and pick.pc is None and pick.origin == "n6"
    with pytest.raises(EditError, match="needs arms"):
        edit.delete_arm(program, "n9")
    for nid, match in (("n6", "is no arm"), ("zz", "no node zz")):
        with pytest.raises(EditError, match=match):
            edit.delete_arm(program, nid)
    assert [arm.id for arm in pick.arms] == ["n9"]


def test_reorder_arms():
    program = switch_world()
    switch_node = under(program, "call_0", "n11")
    edit.reorder_arms(program, "n11", ["n13", "n12", "n14"])
    assert [arm.id for arm in switch_node.arms] == ["n13", "n12", "n14"] and switch_node.pc is None
    pick = under(program, "call_0", "n6")
    edit.reorder_arms(program, "n6", ["n9", "n7"])
    assert [arm.id for arm in pick.arms] == ["n9", "n7"] and pick.origin == "n6"
    for nid, order, match in (
        ("n11", ["n13", "n12"], "has the arms"),
        ("n11", ["n13", "n12", "n12"], "has the arms"),
        ("n11", ["n13", "n14", "n12"], "cases and one default, last"),
        ("n6", ["n9"], "has the arms"),
        ("n1", [], "is no block"),
        ("zz", [], "no node zz"),
    ):
        with pytest.raises(EditError, match=match):
            edit.reorder_arms(program, nid, order)
    assert [arm.id for arm in switch_node.arms] == ["n13", "n12", "n14"]


def test_put_in():
    program = world()
    edit.put_in(program, "call_0", [edit.insn("wait", 1)])
    edit.put_in(program, "n0", [edit.insn("wait", 2)], 0)  # a block's head
    edit.put_in(program, "n9", [edit.insn("wait", 3)])  # an arm
    assert [node.args.get("frames") for node in program.item("call_0").body] == [None, None, 1]
    assert [node.args.get("frames") for node in under(program, "base_0", "n0").head] == [2, None]
    assert [node.id for node in under(program, "call_0", "n9").body] == ["n13"]
    for target, position, match in (
        ("zz", None, "no routine or node zz"),
        ("n6", 0, "has no head"),
        ("n1", 0, "no place inside"),
        ("call_0", 9, "out of range"),
        ("call_0", -1, "out of range"),
    ):
        with pytest.raises(EditError, match=match):
            edit.put_in(program, target, [edit.insn("wait", 9)], position)
    assert len(program.item("call_0").body) == 3


def test_build():
    assert edit.build("enter", dict(main=1, sub=2, gate=3)) == edit.insn("enter", 1, 2, 3)
    assert edit.build("set_target", dict(kind=3, a=1, section=2)) == edit.insn(
        "set_target", 3, 1, 2
    )
    block = edit.build(
        "if_latch", {}, head=[edit.insn("wait", 1)], arms=[ir.Arm(1, {}, [edit.insn("wait", 2)])]
    )
    assert block == edit.if_("if_latch", then=[edit.insn("wait", 1)], else_=[edit.insn("wait", 2)])
    pick = edit.build("random", {}, arms=[ir.Arm(1, {"weight": 32}, [])])
    assert pick == edit.random([(32, [])])
    for name, args, kwargs, match in (
        ("nope", {}, {}, "no opcode"),
        ("enter", {"main": 1}, {}, "takes"),
        ("enter", dict(main=1, sub=2, gate=300), {}, "does not fit"),
        ("enter", dict(main=1, sub=2, gate=3), {"head": [edit.insn("wait", 1)]}, "is no block"),
        ("random", {}, {"head": [edit.insn("wait", 1)]}, "has no head"),
        ("random", {}, {}, "needs arms"),
        ("if_latch", {}, {"arms": [ir.Arm(1, {}, []), ir.Arm(1, {}, [])]}, "at most one arm"),
        ("switch_hp", {}, {"arms": [ir.Arm(1, {}, [])]}, "takes"),
    ):
        with pytest.raises(EditError, match=match):
            edit.build(name, args, **kwargs)


def test_copy():
    program = world()
    top = program.item("base_0").body[0]
    (twin,) = edit.copy([top])
    assert twin == top and twin is not top and twin.arms[0] is not top.arms[0]
    twin.head[0].args["sub"] = 7
    assert top.head[0].args["sub"] == 1 and twin.close == top.close
    spare = edit.copy_arm(top.arms[0])
    assert spare == top.arms[0] and spare.body[0] is not top.arms[0].body[0]


def test_ids_by_offset():
    img = asm.assemble(world())
    offset_ids = edit.ids_by_offset(img)
    assert len(offset_ids) == len(img.nodes) == 11 and offset_ids[0] == "n0"
    assert {nid: (off, 0) for off, nid in offset_ids.items()}.keys() == img.nodes.keys()
    assert all(img.nodes[nid][0] == off for off, nid in offset_ids.items())


def test_resolve_share():
    program = pair(["a"], ["b"])
    edit.add(program, ir.Routine("plain", [edit.insn("end", 1)]))
    resolved = edit.resolve(program, share=True)
    assert resolved.item("plain") is program.item("plain") and resolved.item("h0") is program.item(
        "h0"
    )
    assert resolved.item("base_l") is program.item("base_l") and resolved.item("a") is program.item(
        "a"
    )
    assert resolved.item("base_0") is not program.item("base_0")  # it has a label
    assert resolved.item("c0") is not program.item("c0") and program.item("c0").slots == [
        "a"
    ]  # and grew these
    other = edit.resolve(program)
    assert other.item("plain") is not program.item("plain") and other.item(
        "h0"
    ) is not program.item("h0")
    assert asm.assemble(other).data == asm.assemble(resolved).data


def test_taken():
    program = world()
    assert edit.taken(program) == {"base_0", "call_0", "base_l", "call_l", "h0"}


# ---- items


def test_add():
    program = world()
    routine = ir.Routine("spin", [edit.insn("end", 1)])
    edit.add(program, routine)
    assert program.items[-1] is routine and routine.address is None and routine.body[0].id == "n11"
    edit.add(program, ir.Table("t2", []))
    edit.add(program, ir.Blob(b"12"))
    edit.add(program, ir.Data("d", b"1234", {"d": 0, "e": 2}))
    for dup in (ir.Table("spin", []), ir.Data("x", b"", {"e": 0}), ir.Header("h0", [])):
        with pytest.raises(EditError, match="names something already"):
            edit.add(program, dup)
    with pytest.raises(EditError, match="no address"):
        edit.add(program, ir.Table("t3", [], address=BASE))
    assert len(program.items) == 9


def test_set_slot():
    program = world()
    edit.set_slot(program, "call_l", 1, "base_0")
    edit.set_slot(program, "call_l", 2, ir.External(5))
    edit.set_slot(program, "call_l", 0, None)
    assert program.item("call_l").slots == [None, "base_0", ir.External(5)]
    with pytest.raises(EditError, match="leave a gap"):
        edit.set_slot(program, "call_l", 4, None)
    with pytest.raises(EditError, match="leave a gap"):
        edit.set_slot(program, "call_l", -1, None)
    with pytest.raises(EditError, match="no table named h0"):
        edit.set_slot(program, "h0", 0, None)


def test_set_slot_limit():
    program = world()
    for index in range(2, 256):
        edit.set_slot(program, "call_l", index, "call_0")
    assert len(program.item("call_l").slots) == 256
    with pytest.raises(EditError, match="more than 256"):
        edit.set_slot(program, "call_l", 256, "call_0")
    edit.set_slot(program, "call_l", 255, None)  # a slot that is there is no growth


def test_fork_table():
    program = world()
    twin = ir.Header("h1", ["base_l", "call_l", *[None] * 13], (1,))
    edit.add(program, twin)
    name = edit.fork_table(program, "h0", 1)
    assert name == "h0_call_l" and program.item(name).address is None
    assert program.item(name).slots == ["call_0", None] and program.item(name) is not program.item(
        "call_l"
    )
    assert program.items[4].fields[1] == name and twin.fields[1] == "call_l"
    edit.set_slot(program, name, 2, "call_0")
    assert program.item("call_l").slots == ["call_0", None]
    assert edit.fork_table(program, "h0", 1) == "h0_call_l2"
    with pytest.raises(EditError, match="no list in field"):
        edit.fork_table(program, "h0", 99)
    name = edit.fork_table(program, "h0", 2)  # one it did not have
    assert program.items[4].fields[2] == name and program.item(name).slots == []


def test_add_deep():
    program = world()
    edit.add(program, ir.Table("deep", ["call_0"]))
    assert edit.add_deep(program, "h0", "deep") == 0
    assert program.items[4].fields[15] == "deep" and len(program.items[4].fields) == 16
    edit.add(program, ir.Table("deep2", []))
    assert edit.add_deep(program, "h0", "deep2") == 1
    with pytest.raises(EditError, match="no table named zz"):
        edit.add_deep(program, "h0", "zz")
    program.items[4].fields = ["base_l"]
    with pytest.raises(EditError, match="fewer than the fixed 15"):
        edit.add_deep(program, "h0", "deep")


# ---- labels


def pair(call0, call1, label="x"):
    """Two headers over one base routine that calls `@label`; their call lists as given."""
    fields = [None] * 13
    return ir.Program(
        1,
        BASE,
        [
            ir.Routine("base_0", [ins("call", routine=ir.Sym(label)), ins("end", kind=0)]),
            ir.Routine("a", [ins("end", kind=1)]),
            ir.Routine("b", [ins("end", kind=1)]),
            ir.Routine("x", [ins("end", kind=1)]),
            ir.Table("base_l", ["base_0"]),
            ir.Table("c0", call0),
            ir.Table("c1", call1),
            ir.Header("h0", ["base_l", "c0", *fields]),
            ir.Header("h1", ["base_l", "c1", *fields]),
        ],
    )


def test_resolve_appends():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("end", 1)]))
    edit.put(
        program, "base_0", [edit.insn("call", ir.Sym("spin")), edit.insn("call", ir.Sym("spin"))]
    )
    resolved = edit.resolve(program)
    assert [node.args["routine"] for node in resolved.items[0].body[:2]] == [2, 2]
    assert resolved.item("call_l").slots == ["call_0", None, "spin"]
    assert program.item("call_l").slots == ["call_0", None]  # the program as it was
    assert program.items[0].body[0].args["routine"] == ir.Sym("spin")
    assert (
        resolved.items[0].body[0].id == program.items[0].body[0].id
        and resolved.items[0].body[2].pc is not None
    )
    assert [node.id for node in resolved.nodes()] == [node.id for node in program.nodes()]
    assert (
        resolved.items[0].body is not program.items[0].body
        and resolved.items[2] is not program.items[2]
    )


def test_resolve_finds_label_in_list():
    program = world()
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("call_0"))])
    resolved = edit.resolve(program)
    assert resolved.items[0].body[0].args["routine"] == 0 and resolved.item("call_l").slots == [
        "call_0",
        None,
    ]


def test_resolve_every_operand():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("end", 1)]))
    edit.add(program, ir.Table("deep", ["call_0"]))
    added = edit.add_deep(program, "h0", "deep")
    edit.put(
        program,
        "base_0",
        [
            edit.insn("call_deep", added, ir.Sym("spin")),
            edit.insn("goto", ir.Sym("base_0")),
        ],
    )
    resolved = edit.resolve(program)
    assert resolved.item("deep").slots == ["call_0", "spin"]
    assert [node.args for node in resolved.items[0].body[:2]] == [
        {"table": 0, "routine": 1},
        {"routine": 0},
    ]
    assert resolved.item("base_l").slots == ["base_0"]


def test_resolve_shared_table():
    shared = pair(["a"], ["a"])
    shared.item("h1").fields[1] = "c0"
    resolved = edit.resolve(shared)
    assert resolved.items[0].body[0].args["routine"] == 1 and resolved.item("c0").slots == [
        "a",
        "x",
    ]
    assert resolved.item("c1").slots == ["a"]  # nothing reaches it any more


def test_resolve_agreeing_tables():
    resolved = edit.resolve(pair(["a", "x"], ["b", "x"]))
    assert resolved.items[0].body[0].args["routine"] == 1
    assert (resolved.item("c0").slots, resolved.item("c1").slots) == (["a", "x"], ["b", "x"])
    resolved = edit.resolve(pair(["a"], ["b"]))  # each appends, at the same place
    assert resolved.item("c0").slots == ["a", "x"] and resolved.item("c1").slots == ["b", "x"]


def test_resolve_conflict():
    with pytest.raises(EditError, match=r"'x' is slot 1 under h0 and 2 under h1"):
        edit.resolve(pair(["a"], ["a", "b"]))
    with pytest.raises(EditError, match=r"'x' is slot 0 under h0 and 2 under h1"):
        edit.resolve(pair(["x"], ["a", "b"]))


def test_resolve_errors():
    lone = pair(["a"], ["a"])
    lone.items[0].body.insert(0, ins("call", routine=0))
    lone.items.insert(1, ir.Routine("lost", [ins("call", routine=ir.Sym("a")), ins("end", kind=0)]))
    with pytest.raises(EditError, match="lost: the label 'a' is in a routine no header reaches"):
        edit.resolve(lone)
    untagged = pair(["a"], ["a"])
    untagged.items[0].body.insert(0, ins("enter", main=0, sub=ir.Sym("x"), gate=0))
    with pytest.raises(EditError, match="base_0: sub is the label 'x' and names no list"):
        edit.resolve(untagged)
    in_arm = pair(["a"], ["a"])
    in_arm.items[0].body.insert(0, blk("switch_hp", arms=[arm(1, case=ir.Sym("x"))]))
    with pytest.raises(EditError, match="case is the label"):
        edit.resolve(in_arm)
    with pytest.raises(EditError, match="nothing is named nope"):
        edit.resolve(pair(["a"], ["a"], "nope"))
    bare = pair(["a"], ["a"])
    bare.item("h1").fields[1] = None
    with pytest.raises(EditError, match="h1 has no call list for 'x'"):
        edit.resolve(bare)
    short = pair(["a"], ["a"])
    short.item("h1").fields = ["base_l"]
    with pytest.raises(EditError, match="h1 has no call list"):
        edit.resolve(short)


def test_resolve_list_limit():
    full = pair(["a"] * 256, ["a"] * 256)
    with pytest.raises(EditError, match="c0 cannot hold more than 256"):
        edit.resolve(full)
    full.item("c0").slots[255] = "x"
    full.item("c1").slots[255] = "x"
    assert edit.resolve(full).items[0].body[0].args["routine"] == 255


# ---- checks


def codes(program, img=None):
    """The (level, code) of each finding of the resolved program."""
    return [(finding.level, finding.code) for finding in check.check(edit.resolve(program), img)]


def found(program):
    return {finding.code for finding in check.check(edit.resolve(program))}


def test_native_world_is_clean():
    program = world()
    assert check.check(program) == []
    top, pick = program.items[0].body[0], program.items[1].body[0]
    edit.insert(program, top.head[0].id, [edit.insn("wait", 1)])  # a touched block: still fine
    edit.insert(program, pick.arms[0].id, [edit.insn("wait", 1)])
    assert check.check(program) == []


def test_unresolved():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("end", 1)]))
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("spin"))])
    (finding,) = check.check(program)
    assert (finding.level, finding.code, node_of(finding), finding.where) == (
        "error",
        "UNRESOLVED",
        "n12",
        "base_0",
    )
    assert "label 'spin'" in finding.message
    assert check.check(edit.resolve(program)) == []


def test_random_weights():
    program = world()
    bad = blk("random", arms=[arm(1, weight=10), arm(1, weight=10)])
    edit.put(program, "base_0", [bad])
    assert ("error", "RANDOM_WEIGHTS") in codes(program)
    second_program = world()
    edit.put(second_program, "base_0", [edit.random([(10, []), (10, [])])])
    assert codes(second_program) == []
    pick = second_program.items[1].body[0]  # a native random that gets a branch more
    edit.insert(second_program, pick.arms[1].id, [edit.insn("wait", 1)])
    assert codes(second_program) == []
    pick.arms.append(ir.Arm(1, {"weight": 5}, [], "n99"))
    assert codes(second_program) == [("error", "RANDOM_WEIGHTS")]


def test_random_nested():
    inner = edit.random([(8, [])], shift=3)
    program = world()
    edit.put(program, "base_0", [edit.random([(16, [inner])])])
    assert {"RANDOM_NESTED", "SKIP_DISAGREES"} <= found(program)  # and the game's scan agrees
    second_program = world()
    edit.put(
        second_program,
        "base_0",
        [edit.random([(16, [edit.if_("if_latch", then=[edit.clone([inner])[0]])])])],
    )
    assert "RANDOM_NESTED" in found(second_program)
    ok = world()
    edit.put(
        ok, "base_0", [edit.random([(16, [edit.random([(8, [])])])]), edit.random([], shift=3)]
    )
    # a random in a random is skipped whole; the one that opens its branch reads its draw
    assert codes(ok) == [("warning", "CORRELATED_DRAW")]


def test_skip_short():
    program = world()
    edit.put(program, "base_0", [edit.switch("switch_enemy_var", cases=[(4, [])])])
    assert found(program) == {"SKIP_SHORT", "SKIP_DISAGREES"}
    second_program = world()
    edit.put(second_program, "base_0", [edit.switch("switch_hp", cases=[(4, [])])])
    assert codes(second_program) == []


@pytest.mark.parametrize(("value", "code"), [(0, "SKIP_STALL"), (0x95, "SKIP_SENTINEL")])
def test_skip_stops(value, code):
    program = world()  # the first case value is where the game's scan lands, and reads as an opcode
    edit.put(program, "base_0", [edit.switch("switch_enemy_var", cases=[(value, [])])])
    assert code in found(program)


def test_skip_guard():
    def nops(count):
        program = world()
        edit.put(program, "base_0", [edit.if_("if_latch", then=[edit.insn("nop")] * count)])
        return found(program)

    assert nops(1000) == {"SKIP_GUARD", "OPS_PER_RUN"}  # and a run of 1002 dispatches
    assert nops(999) == {"OPS_PER_RUN"}  # the marker is the 1000th step; the run is 1001


def test_repeat():
    program = world()
    edit.put(program, "base_0", [edit.repeat(0, [edit.insn("wait", 1)])])
    assert codes(program) == [("error", "REPEAT_COUNT")]
    nested = world()
    edit.put(nested, "base_0", [edit.repeat(2, [edit.repeat(2, [])])])
    assert codes(nested) == [("error", "REPEAT_NESTED")]
    around = world()
    inner = edit.repeat(2, [])
    edit.put(around, "base_0", [edit.repeat(2, [edit.if_("if_latch", then=[inner])])])
    assert codes(around) == [("error", "REPEAT_NESTED")]
    ok = world()
    edit.put(ok, "base_0", [edit.repeat(2, []), edit.repeat(1, [edit.insn("wait", 1)])])
    assert codes(ok) == []


def test_ordered():
    def switch(*cases, name="switch_species"):
        program = world()
        edit.put(program, "base_0", [edit.switch(name, cases=[(case, []) for case in cases])])
        return codes(program)

    assert switch(3, 5, 9) == []
    assert switch(5, 3) == [("error", "ORDERED")]
    assert switch(3, 3) == [("error", "ORDERED")]
    assert switch(5, 3, name="switch_hp") == []  # only some switches stop at the first case above


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: edit.insn("enter", 1), "enter takes ['main', 'sub', 'gate'], not 1 operand(s)"),
        (lambda: edit.insn("enter", 1, 2, 300), "enter: gate 300 does not fit 1 byte(s)"),
        (lambda: edit.if_("if_latch", 1, then=[]), "if_latch takes [], not 1 operand(s)"),
        (
            lambda: edit.if_("if_dist_flat", then=[]),
            "if_dist_flat takes ['dist'], not 0 operand(s)",
        ),
        (
            lambda: edit.switch("switch_species", 1, cases=[]),
            "switch_species takes [], not 1 operand(s)",
        ),
        (
            lambda: edit.random([(8, [])], shift=999),
            "random_shifted: shift 999 does not fit 1 byte(s)",
        ),
        (lambda: edit.repeat(999, []), "repeat: count 999 does not fit 1 byte(s)"),
        (lambda: edit.repeat(-1, []), "repeat: count -1 does not fit 1 byte(s)"),
        (
            lambda: edit.build("enter", {"main": 1}),
            "enter takes ['main', 'sub', 'gate'], not ['main']",
        ),
        (
            lambda: edit.build("if_dist_flat", {"dist": 1}, arms=[ir.Arm(1, {"x": 1}, [])]),
            "if_dist_flat arm takes [], not ['x']",
        ),
        (
            lambda: edit.build("random", {}, arms=[ir.Arm(1, {}, [])]),
            "random arm takes ['weight'], not []",
        ),
    ],
    ids=[
        "insn_count",
        "insn_width",
        "if_count",
        "if_missing",
        "switch_count",
        "shift_width",
        "repeat_wide",
        "repeat_negative",
        "build_names",
        "arm_extra",
        "arm_missing",
    ],
)
def test_builder_errors(make, message):
    with pytest.raises(EditError) as error:
        make()
    assert str(error.value) == message


def said(program):
    """The findings of the resolved program as (level, code, where, message, node)."""
    return [
        (item.level, item.code, item.where, item.message, node_of(item))
        for item in check.check(edit.resolve(program))
    ]


FOLLOWS = (
    "this random follows another draw in the run; the draw is a counter that a step adds 1 to, "
    "so its branch follows the earlier draw's, steps or not"
)
SCAN = "the game's scan finds markers elsewhere than the tree has"


def finding_texts():
    inner = edit.random([(8, [])], shift=3)
    short = "switch_enemy_var: the game steps its opener onto the first case value"
    return {
        "nested": (
            [edit.random([(16, [inner])])],
            [
                (
                    "error",
                    "RANDOM_NESTED",
                    "random_shifted inside random: its markers are the outer block's",
                    "n13",
                ),
                ("error", "SKIP_DISAGREES", f"random: {SCAN}", "n11"),
                ("warning", "CORRELATED_DRAW", FOLLOWS, "n13"),
            ],
        ),
        "weights": (
            [blk("random", arms=[arm(1, weight=10), arm(1, weight=10)])],
            [("error", "RANDOM_WEIGHTS", "random weights add up to 20, not 32", "n11")],
        ),
        "short": (
            [edit.switch("switch_enemy_var", cases=[(4, [])])],
            [
                ("error", "SKIP_SHORT", short, "n11"),
                ("error", "SKIP_DISAGREES", f"switch_enemy_var: {SCAN}", "n11"),
            ],
        ),
        "stall": (
            [edit.switch("switch_enemy_var", cases=[(0, [])])],
            [
                ("error", "SKIP_SHORT", short, "n11"),
                (
                    "error",
                    "SKIP_STALL",
                    "switch_enemy_var: the game's scan stops at a stall",
                    "n11",
                ),
            ],
        ),
        "sentinel": (
            [edit.switch("switch_enemy_var", cases=[(0x95, [])])],
            [
                ("error", "SKIP_SHORT", short, "n11"),
                (
                    "error",
                    "SKIP_SENTINEL",
                    "switch_enemy_var: the game's scan stops at a sentinel",
                    "n11",
                ),
            ],
        ),
        "guard": (
            [edit.if_("if_latch", then=[edit.insn("nop")] * 1000)],
            [
                ("error", "SKIP_GUARD", "if_latch: the game's scan stops at a guard", "n11"),
                (
                    "error",
                    "OPS_PER_RUN",
                    "a run from after n1 can dispatch 1010; the game stops a run at 999",
                    "n11",
                ),
            ],
        ),
        "repeat0": (
            [edit.repeat(0, [edit.insn("wait", 1)])],
            [("error", "REPEAT_COUNT", "repeat runs 0 times", "n11")],
        ),
        "repeat nested": (
            [edit.repeat(2, [edit.repeat(2, [])])],
            [
                (
                    "error",
                    "REPEAT_NESTED",
                    "repeat inside repeat: a repeat keeps one loop return",
                    "n12",
                )
            ],
        ),
        "ordered": (
            [edit.switch("switch_species", cases=[(5, []), (3, [])])],
            [
                (
                    "error",
                    "ORDERED",
                    "switch_species: case 3 follows case 5; cases must ascend",
                    "n13",
                )
            ],
        ),
    }


@pytest.mark.parametrize("name", list(finding_texts()))
def test_finding_texts(name):
    body, want = finding_texts()[name]
    program = world()
    edit.put(program, "base_0", body)
    assert [(*item[:2], "base_0", *item[2:]) for item in want] == said(program)


@pytest.mark.parametrize(
    ("body", "want"),
    [
        (
            [edit.insn("call", 1), edit.insn("end", 0)],
            [("warning", "EMPTY_SLOT", "call call[1] under h0: the slot is empty", "n11")],
        ),
        (
            [edit.insn("call", 2), edit.insn("end", 0)],
            [("error", "INDEX_PAST_LIST", "call call[2] under h0: the list has 2 entries", "n11")],
        ),
        (
            [edit.insn("end", 1)],
            [
                (
                    "error",
                    "END_KIND_CONTEXT",
                    "end return belongs to call; base_0 runs as base",
                    "n11",
                )
            ],
        ),
        (
            [edit.insn("end", 0)],
            [("warning", "DEAD_CODE", "if_latch follows an end or goto and never runs", "n0")],
        ),
    ],
    ids=["empty_slot", "past_list", "end_context", "dead_code"],
)
def test_more_finding_texts(body, want):
    program = world()
    edit.put(program, "base_0", body)
    wanted = {item[1] for item in want}
    got = [item for item in said(program) if item[1] in wanted]
    assert [(*item[:2], "base_0", *item[2:]) for item in want] == got


def test_a_routine_that_falls_off():
    program = world()
    edit.add(program, ir.Routine("loose", [edit.insn("wait", 1)]))
    edit.set_slot(program, "call_l", 2, "loose")
    got = {item[1]: item for item in said(program)}
    assert got["FALLS_OFF"] == (
        "error",
        "FALLS_OFF",
        "loose",
        "loose can run off its end: finish it with end or goto",
        "n11",
    )


def test_native_equal_cases_stay():
    switch_node = blk("switch_species", arms=[arm(1, case=6), arm(1, case=6)])
    program = native(ir.Program(1, BASE, [ir.Routine("r", [switch_node, ins("end", kind=0)])]))
    assert check.check(program) == []
    edit.insert(
        program, switch_node.arms[1].id, [edit.insn("wait", 1)]
    )  # a touched block with a pair as it was
    assert check.check(program) == []
    edit.insert(program, switch_node.arms[1].id, [edit.insn("wait", 1)], after=True)
    program.items[0].body[0].arms.append(ir.Arm(1, {"case": 6}, [], "n99"))
    assert [finding.code for finding in check.check(program)] == ["ORDERED"]


def test_index_checks():
    def with_call(index, program=None):
        program = program or world()
        edit.put(program, "base_0", [edit.insn("call", index)])
        return [(finding.level, finding.code) for finding in check.check(program)]

    assert with_call(0) == []
    assert with_call(1) == [("warning", "EMPTY_SLOT")]
    assert with_call(2) == [("error", "INDEX_PAST_LIST")]
    bare = world()
    bare.item("h0").fields[1] = None
    assert with_call(0, bare) == [("error", "INDEX_PAST_LIST")]
    edit.add(bare, ir.Routine("orphan", [edit.insn("end", 1)]))
    edit.put(bare, "orphan", [edit.insn("call", 9)])
    assert [finding.where for finding in check.check(bare)] == ["base_0"]  # nothing runs the orphan


def test_list_too_long():
    program = world()
    program.item("call_l").slots += ["call_0"] * 255
    (finding,) = check.check(program)
    assert (finding.level, finding.code, finding.where) == ("error", "LIST_TOO_LONG", "call_l")
    assert finding.message == "call_l holds 257 entries, and an index is a byte"
    assert finding.target == ("routine", "call_l")
    program.item("call_l").slots.pop()
    assert check.check(program) == []


def test_decode():
    program = world()
    edit.add(program, ir.Routine("loose", [edit.insn("wait", 1)]))  # falls off its end
    edit.set_slot(program, "call_l", 2, "loose")
    got = {finding.code: finding for finding in check.check(program)}
    assert got["FALLS_OFF"].where == "loose"
    finding = got["DECODE"]
    assert (finding.code, finding.where) == (
        "DECODE",
        "loose",
    ) and "does not decode" in finding.message
    second_program = world()
    edit.add(second_program, ir.Routine("dead", [edit.insn("end", 1), edit.insn("wait", 1)]))
    edit.set_slot(second_program, "call_l", 2, "dead")
    got = {finding.code: finding for finding in check.check(second_program)}
    assert node_of(got["DEAD_CODE"]) == "n12"
    finding = got["DECODE"]
    assert (finding.code, finding.where, node_of(finding)) == ("DECODE", "dead", "n12")
    assert finding.message == "dead decodes to nothing, not wait 1"
    ok = world()
    edit.add(ok, ir.Routine("fine", [edit.insn("end", 1)]))
    edit.set_slot(ok, "call_l", 2, "fine")
    assert check.check(ok) == []


def test_check_takes_an_image():
    program = world()
    edit.put(program, "base_0", [edit.insn("wait", 5)])
    img = asm.assemble(program, MOVED)
    assert check.check(program, img) == []
    tree = check.decoded(img, "base_0")
    assert [node.opcode.name for node in tree] == ["wait", "if_latch", "call", "end"]
    assert tree[0].args == {"frames": 5} and tree[1].arms[0].sub == 1


# ---- the game


def test_game_scan(rows):
    blocks = short = longest = 0
    off = []
    for species, (scripts, programs) in rows.items():
        for routine in programs[species].routines():
            assert not list(walk.swallowed(routine.body))  # so `asm` pads nothing of the game's
            for node in ir.walk(routine.body):
                if not isinstance(node, ir.Block):
                    continue
                stmt = walk.scan(scripts.mem.u8, node.pc)
                blocks, longest = blocks + 1, max(longest, stmt.steps)
                if node.opcode.code == walk.SHORT:
                    short += 1
                    assert stmt.stop == "stall"
                else:
                    assert stmt.stop is None
                    if stmt.markers != [arm.pc for arm in node.arms] + [node.close]:
                        off.append((species, node.opcode.name))
    assert blocks > 5000 and short == 9 and longest == 742
    assert off == [(83, "random")]  # a random_shifted inside it shares its markers


def flat(tree):
    """The nodes of a `plain` tree in order, a block as its opener."""
    for node in tree:
        if len(node) == 2:
            yield node
        else:
            yield node[:2]
            yield from flat(node[2])
            for _, _, body in node[3]:
                yield from flat(body)


def header_of(img, program, name):
    """A header as the moved image has it, its lists read from the tables' words. (The floats
    behind a header are not carried, so `Header.read` would take the next items for fields.)"""
    data = img.placed_at(MOVED)

    def u32(off):
        return struct.unpack_from("<I", data, off)[0]

    header = program.item(name)
    tables = program.tables()
    fields = tuple(u32(img.items[name][0] + 4 * index) for index in range(len(header.fields)))
    words = {
        field: tuple(
            u32(img.items[table][0] + 4 * index) for index in range(len(tables[table].slots))
        )
        for field, table in enumerate(header.fields)
        if isinstance(table, str)
    }
    lists = {field: word_list for field, word_list in words.items() if slot(field).kind != "data"}
    return script.Header(MOVED + img.items[name][0], fields, lists, words)


def test_game_replace_hub(rows):
    scripts, programs = rows[75]
    program = lift.lift(scripts, 75)
    before = plain(program.item("base_0").body)
    native = asm.assemble(program).data
    offset = hub(program).pc - program.base
    edit.replace(program, hub(program).id, edit.insn("enter", 3, 0, 0))
    img = asm.assemble(program, MOVED)
    assert check.check(program, img) == []
    assert [
        index
        for index, (native_word, image_word) in enumerate(
            zip(native, img.placed_at(program.base), strict=True)
        )
        if native_word != image_word
    ] == [
        offset + 1,
        offset + 2,
    ]
    got = plain(check.decoded(img, "base_0"))
    assert got == plain(program.item("base_0").body) and got != before
    changed = [
        (native_word, image_word)
        for native_word, image_word in zip(flat(before), flat(got), strict=True)
        if native_word != image_word
    ]
    assert changed == [
        (
            ("enter", [("gate", 0), ("main", 0), ("sub", 1)]),
            ("enter", [("gate", 0), ("main", 3), ("sub", 0)]),
        )
    ]


def test_game_new_routine_by_label(rows):
    scripts, programs = rows[75]
    program = lift.lift(scripts, 75)
    edit.add(program, ir.Routine("it", [edit.insn("enter", 3, 0, 0), edit.insn("end", 1)]))
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("it"))])
    assert {finding.code for finding in check.check(program)} == {"UNRESOLVED"}
    resolved = edit.resolve(program)
    slots = resolved.item("call_l").slots
    assert len(slots) == 23 and slots[-1] == "it" and len(program.item("call_l").slots) == 22
    assert resolved.item("base_0").body[0].args == {"routine": 22}
    img = asm.assemble(resolved)
    assert check.check(resolved, img) == []
    native = resolved.end - resolved.base
    assert img.items["call_l"][0] >= native and img.items["it"][0] >= native  # it grew, so it moved
    header = img.items["h0"][0]
    assert word(img, "h0", 1) == resolved.base + img.items["call_l"][0] and header < native
    assert word(img, "call_l", 22) == resolved.base + img.items["it"][0]
    space = Space([Image(img.placed_at(MOVED), MOVED), scripts.ovl])
    want, got = (
        scripts.listing(program.headers()[0].address),
        script.disassemble(space.u8, header_of(img, resolved, "h0")),
    )
    assert len(got.routines) == len(want.routines) + 1 and all(
        routine.clean for routine in got.routines.values()
    )
    assert MOVED + img.items["it"][0] in got.routines


def test_game_every_routine_grows(rows):
    scripts, programs = rows[75]
    program = lift.lift(scripts, 75)
    for routine in program.routines():
        edit.put(program, routine.name, [edit.insn("nop")])
    img = asm.assemble(program)
    moved = [
        routine.name
        for routine in program.routines()
        if img.items[routine.name][0] >= program.end - program.base
    ]
    assert (
        0 < len(moved) < len(program.routines())
    )  # a zero tail takes the byte, or the routine moves
    assert check.check(program, img) == []
    space = Space([Image(img.placed_at(MOVED), MOVED), scripts.ovl])
    want, got = (
        scripts.listing(program.headers()[0].address),
        script.disassemble(space.u8, header_of(img, program, "h0")),
    )
    assert len(got.routines) == len(want.routines) and all(
        routine.clean for routine in got.routines.values()
    )
    assert got.stats().instructions == want.stats().instructions + len(want.routines)


def test_game_rows_are_clean(rows):
    for species, (_, programs) in rows.items():
        for row, program in programs.items():
            assert check.check(program) == [], (species, row)


def test_game_check_time(rows):
    program = rows[1][1][1]
    start = time.perf_counter()
    assert check.check(program) == []
    assert time.perf_counter() - start < 30


def decode_findings(body):
    """The DECODE findings of base_0 holding `body`, checked against the image of `world`."""
    img = asm.assemble(world())
    program = world()
    program.item("base_0").body[:] = body
    for index, node in enumerate(ir.walk_tree(body)):
        node.id = f"x{index}"
    return [
        (item.message, node_of(item)) for item in check.check(program, img) if item.code == "DECODE"
    ]


def with_tail(*tail):
    top = blk("if_latch", [enter(0, 1)], [arm(1, enter(0, 2))])
    return [top, *tail]


@pytest.mark.parametrize(
    ("body", "want"),
    [
        (
            [ins("wait", frames=1), ins("call", routine=0), ins("end", kind=0)],
            ("base_0 decodes to if_latch, not wait 1", "x0"),
        ),
        (
            [blk("if_latch", [enter(0, 1)], []), ins("call", routine=0), ins("end", kind=0)],
            ("base_0 decodes to arm 1, not the end of a block", "x0"),
        ),
        (
            with_tail(ins("call", routine=0)),
            ("base_0 decodes to end 0, not nothing", "x4"),
        ),
        (
            with_tail(ins("call", routine=0), ins("end", kind=0), ins("wait", frames=1)),
            ("base_0 decodes to nothing, not wait 1", "x6"),
        ),
        (
            [
                blk("if_latch", [enter(0, 1)], [arm(1, enter(0, 2)), arm(1)]),
                ins("call", routine=0),
                ins("end", kind=0),
            ],
            ("base_0 decodes to the end of a block, not arm 1", "x4"),
        ),
    ],
    ids=["insn", "arm", "end_of_run", "extra", "block_end"],
)
def test_decode_texts(body, want):
    assert decode_findings(body) == [want]
