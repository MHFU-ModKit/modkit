# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import struct
from collections import Counter

import mhfu_ai_script as script
import pytest
from mhfu.cli import main
from mhfu.files import EM_SPECIES
from mhfu.memory import Image, Space, Unmapped
from mhfu.overlay import Overlay
from mhfu_ai_script import asm, ir, lift, opcodes, source
from mhfu_ai_script.asm import AssembleError
from mhfu_ai_script.opcodes import BY_NAME, LISTS, OPCODES, Ref, Shape

BASE = 0x0010_0000
DATA = BASE + 0x80
MOVED = 0x0020_0000
FAR = 0x0880_0000  # noaddr: where a relocated image is decoded
FLOAT = bytes.fromhex("0000803f")


# ---- the opcode table


def test_ref_tags():
    tagged = {
        opcode.name: [
            (operand.name, operand.ref) for operand in opcodes.operands(opcode.args) if operand.ref
        ]
        for opcode in OPCODES.values()
    }
    assert {key: value for key, value in tagged.items() if value} == {
        "goto": [("routine", "base")],
        "walk": [("stages", "walk"), ("step", "walk"), ("arrive", "walk")],
        "call_ret": [("routine", "ret")],
        "route_arm": [("list", "stages"), ("body", "loop")],
        "call": [("routine", "call")],
        "call_deep": [("routine", "deep")],
    }
    for opcode in OPCODES.values():
        for operand in opcodes.operands(opcode.args):
            assert operand.ref in (None, "deep", *LISTS)
            assert operand.ref != "deep" or "table" in opcode.args


def test_refs():
    assert BY_NAME["goto_base"].refs({}) == (Ref("goto", 0, 0),)
    assert BY_NAME["call_deep"].refs({"table": 2, "routine": 7}) == (Ref("call", 17, 7),)
    arm = BY_NAME["route_arm"].refs({"list": 3, "count": 1, "body": 4, "loop": 0})
    assert arm == (Ref("route", 5, 3), Ref("route", 6, 4))
    walk = BY_NAME["walk"].refs({"mode": 0, "limit": 1, "stages": 2, "step": 3, "arrive": 4})
    assert [label.kind for label in walk] == ["stages", "walk", "walk"]
    assert BY_NAME["if_latch"].refs({}, 1) == ()
    assert BY_NAME["call"].refs({"routine": ir.Sym("x")}) == ()


def test_set_target_layouts():
    opcode = BY_NAME["set_target"]
    assert opcode.layout(3) == "kind a section:u16" and opcode.layout(1) == "kind a b"
    assert opcode.length_of({"kind": 3}) == 5 and opcode.length_of({"kind": 2}) == 4
    assert opcode.lengths == {3: 5}


def test_flags():
    assert {opcode.code for opcode in OPCODES.values() if opcode.resume} == {0x05, 0x0F}
    ordered = [opcode for opcode in OPCODES.values() if opcode.ordered]
    assert len(ordered) == 11 and all(opcode.shape is Shape.SWITCH for opcode in ordered)
    assert not BY_NAME["switch_hp"].ordered and not BY_NAME["switch_section"].ordered
    for opcode in OPCODES.values():
        if opcode.resume:
            assert opcode.length_of({}) == opcode.size


@pytest.mark.parametrize(
    ("shape", "subs", "count"),
    [
        (Shape.SWITCH, [1, 1, 2], 2),
        (Shape.SWITCH, [], 0),
        (Shape.RANDOM, [1, 1, 1], 3),
        (Shape.BUCKET, [1, 1, 1], 2),
        (Shape.IF_ELSE, [1], None),
        (Shape.ZONE, [1, 1], None),
    ],
)
def test_derived_count(shape, subs, count):
    assert opcodes.derived_count(shape, subs) == count


def test_marker_sub():
    assert [opcodes.marker_sub(Shape.RANDOM, 1, index) for index in range(3)] == [1, 2, 3]
    assert opcodes.marker_sub(Shape.SWITCH, 2, 5) == 2


# ---- trees by hand


def ins(name, **args):
    return ir.Insn(BY_NAME[name], args)


def blk(name, head=(), arms=(), **args):
    return ir.Block(BY_NAME[name], args, list(head), list(arms))


def arm(sub, *body, **args):
    return ir.Arm(sub, args, list(body))


def enter(sub):
    return ins("enter", main=0, sub=sub, gate=0)


def encode(*nodes, tail=b""):
    return asm.assemble(ir.Program(1, BASE, [ir.Routine("r", list(nodes), tail)])).data


def hexed(*parts):
    return bytes.fromhex("".join(parts))


def reader(raw):
    def read(address):
        if not 0 <= address - BASE < len(raw):
            raise Unmapped(f"0x{address:08X}")
        return raw[address - BASE]

    return read


def count(nodes):
    """Instructions the bytes of these nodes hold: a block is its opener, markers and close."""
    found = [node for node in ir.walk(nodes) if not isinstance(node, ir.Arm)]
    return sum(1 if isinstance(node, ir.Insn) else 2 + len(node.arms) for node in found)


SHAPES = {
    "if_else": (
        [blk("if_latch", [enter(1)], [arm(1, enter(2))]), ins("end", kind=0)],
        ("3900", "05000100", "3901", "05000200", "3902", "ff00"),
    ),
    "if": ([blk("if_latch", [enter(1)])], ("3900", "05000100", "3902")),
    "if_u16": ([blk("if_in_section", section=0x1234)], ("0e001234", "0e02")),
    "switch": (
        [
            blk(
                "switch_hp",
                arms=[arm(1, enter(1), case=5), arm(1, enter(2), case=9), arm(2, enter(3))],
            )
        ],
        ("1c0002", "1c0105", "05000100", "1c0109", "05000200", "1c02", "05000300", "1c03"),
    ),
    "switch_no_default": (
        [blk("switch_hp", arms=[arm(1, enter(1), case=5)])],
        ("1c0001", "1c0105", "05000100", "1c03"),
    ),
    "switch_section": (
        [blk("switch_section", arms=[arm(1, section=0x74)])],
        ("150001", "15010074", "1503"),
    ),
    "switch_extra": (
        [blk("switch_query", arms=[arm(1, case=1)], arg=7)],
        ("79000107", "790101", "7903"),
    ),
    "random": (
        [blk("random", arms=[arm(1, enter(1), weight=16), arm(1, enter(2), weight=16)])],
        ("800002", "800110", "05000100", "800210", "05000200", "80ff"),
    ),
    "random_shifted": (
        [blk("random_shifted", arms=[arm(1, enter(1), weight=16), arm(1, weight=16)], shift=5)],
        ("85000205", "800110", "05000100", "800210", "80ff"),
    ),
    "bucket": (
        [blk("switch_range", arms=[arm(1, enter(1)), arm(1, enter(2))])],
        ("830001", "8301", "05000100", "8302", "05000200", "83ff"),
    ),
    "zone": (
        [blk("switch_zone_relation", arms=[arm(1, enter(1)), arm(1, enter(2))])],
        ("6200", "6201", "05000100", "6202", "05000200", "62ff"),
    ),
    "repeat": ([blk("repeat", [enter(1)], count=3)], ("240003", "05000100", "2401")),
    "nested": (
        [blk("if_latch", [blk("if_latch", [enter(1)], [arm(1, enter(2))])], [arm(1, enter(3))])],
        ("3900", "3900", "05000100", "3901", "05000200", "3902", "3901", "05000300", "3902"),
    ),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_shape(shape):
    nodes, parts = SHAPES[shape]
    assert encode(*nodes) == hexed(*parts)
    ends = isinstance(nodes[-1], ir.Insn) and nodes[-1].opcode.name == "end"
    closed = nodes if ends else [*nodes, ins("end", kind=0)]
    got = script.decode(reader(encode(*closed)), BASE)
    assert got.clean and len(got.insns) == count(closed)


def test_count_follows_arms():
    switch_node = blk("switch_hp", arms=[arm(1, case=5)])
    assert encode(switch_node)[2] == 1 and switch_node.count == 1
    switch_node.arms += [arm(1, case=9), arm(2)]
    assert encode(switch_node)[2] == 2 and switch_node.count == 2  # a default is no case
    rnd = blk("random", arms=[arm(1, weight=8)] * 3)
    assert encode(rnd)[:3] == b"\x80\x00\x03"
    buckets = blk("switch_range", arms=[arm(1)] * 4)
    assert encode(buckets)[2] == 3 and buckets.count == 3
    assert blk("if_latch").count is None


def test_tail():
    assert encode(ins("end", kind=0), tail=b"\x12\x34") == bytes([0xFF, 0, 0x12, 0x34])


def test_encode_errors():
    with pytest.raises(AssembleError, match="label 'x'"):
        encode(ins("call", routine=ir.Sym("x")))
    with pytest.raises(AssembleError, match="takes"):
        encode(ins("enter", main=0))
    with pytest.raises(AssembleError, match="does not fit"):
        encode(ins("enter", main=256, sub=0, gate=0))
    with pytest.raises(AssembleError, match="takes"):
        encode(blk("switch_hp", arms=[arm(1)]))  # a case needs its value
    with pytest.raises(AssembleError, match="no marker"):
        encode(blk("if_latch", arms=[arm(2)]))
    with pytest.raises(AssembleError, match="opens a block"):
        encode(ins("if_latch"))
    with pytest.raises(AssembleError, match="nothing is named nowhere"):
        asm.assemble(ir.Program(1, BASE, [ir.Header("h", ["nowhere"])]))


def test_signed_and_wide_operands():
    assert encode(blk("if_pursuit_off_facing", deg=-128)) == hexed("4200", "80", "4202")
    assert encode(ins("set_target", kind=3, a=1, section=0xBBCC)) == hexed("0603", "01", "bbcc")
    assert encode(ins("set_target", kind=2, a=1, b=2)) == hexed("0602", "0102")


def test_duplicate_names():
    end = [ins("end", kind=0)]
    program = ir.Program(1, BASE, [ir.Routine("a", end), ir.Table("a", [])])
    with pytest.raises(AssembleError, match="names two things"):
        asm.assemble(program)
    data_program = ir.Program(1, BASE, [ir.Data("a", b"12", {"a": 0, "b": 1}), ir.Table("b", [])])
    with pytest.raises(AssembleError, match="names two things"):
        asm.assemble(data_program)


def test_render_shapes():
    for shape, (nodes, _) in SHAPES.items():
        lines = source.render(ir.Program(1, BASE, [ir.Routine("r", [*nodes])]))
        assert lines[1].text == "routine r"
        assert all(line.text.startswith("  ") for line in lines[2:]), shape

    def text(*nodes):
        return [
            line.text for line in source.render(ir.Program(1, BASE, [ir.Routine("r", [*nodes])]))
        ][2:]

    assert text(*SHAPES["switch"][0]) == [
        "  switch_hp",
        "  case 5",
        "    enter 0 1 0",
        "  case 9",
        "    enter 0 2 0",
        "  default",
        "    enter 0 3 0",
    ]
    assert text(*SHAPES["random_shifted"][0])[:3] == [
        "  random_shifted 5",
        "  branch 16",
        "    enter 0 1 0",
    ]
    assert text(blk("if_in_section", section=0x74)) == ["  if_in_section 0x0074"]
    assert text(ins("call", routine=ir.Sym("pick"))) == ["  call @pick"]
    assert text(ins("end", kind=0x7F)) == ["  end 127"]
    assert text(ins("end", kind=0xFB)) == ["  end loop_next"]


def test_render_bytes_and_empty():
    items = [
        ir.Data("d", bytes(range(20)), {"d": 0, "e": 18}),
        ir.Blob(bytes(17)),
        ir.Table("t", []),
        ir.Header("h", [None, ir.External(5)]),
    ]
    assert [x.text for x in source.render(ir.Program(1, BASE, items))] == [
        "row 1 at 0x00100000",
        "data d",
        "  d: 00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f",
        "  : 10 11",
        "  e: 12 13",
        "blob",
        "  : " + " ".join(["00"] * 16),
        "  : 00",
        "table t:",
        "header h",
        "  base -",
        "  call extern 0x00000005",
    ]


def test_edit_that_outgrows():
    program = ir.Program(
        1, BASE, [ir.Routine("a", [ins("end", kind=0)], address=BASE), ir.Table("t", [], BASE + 2)]
    )
    assert asm.assemble(program).data == b"\xff\x00"
    program.items[0].body.append(ins("wait", frames=1))
    img = asm.assemble(program)  # it no longer fits its place, so it moves after the list
    assert img.items["a"] == (8, 4) and img.data == bytes(8) + b"\xff\x00\x48\x01"
    program.items[0].body.pop()
    program.items.append(ir.Routine("fresh", [ins("end", kind=1)]))
    img = asm.assemble(program)
    off = img.items["fresh"][0]
    assert off % 8 == 0 and off > 0 and img.data[off : off + 2] == b"\xff\x01"


# ---- an overlay by hand


def overlay(data):
    text = bytes(0x40)
    head = struct.pack("<4sIIIIIII", b"MWo3", 7, BASE, len(text), len(data), 0x100, 0, 0)
    return Overlay(head.ljust(0x40, b"\0") + text + data)


class Synth:
    """Chunks laid out 8-aligned from the start of an overlay's data. A list holds words: an
    int, a chunk's name (`name+4` for an offset), or `bss+8` for a word in the overlay's bss."""

    def __init__(self):
        self.chunks = []

    def add(self, name, payload):
        self.chunks.append((name, payload))
        return self

    def build(self):
        addresses, pos = {}, 0
        for name, payload in self.chunks:
            pos = -(-pos // 8) * 8
            addresses[name] = DATA + pos
            pos += len(payload) if isinstance(payload, bytes) else 4 * len(payload)
        size = -(-pos // 8) * 8
        data = bytearray(size)

        def word(payload_item):
            if isinstance(payload_item, int):
                return payload_item
            name, _, off = payload_item.partition("+")
            return (DATA + size if name == "bss" else addresses[name]) + int(off or "0", 0)

        for name, payload in self.chunks:
            if not isinstance(payload, bytes):
                payload = b"".join(
                    struct.pack("<I", word(payload_item)) for payload_item in payload
                )
            data[addresses[name] - DATA : addresses[name] - DATA + len(payload)] = payload
        return overlay(bytes(data)), addresses


def header(**fields):
    """The 15 pointer fields of a header, by slot name."""
    return [fields.get(synth.name, 0) for synth in opcodes.SLOTS]


class Fake(script.Scripts):
    """Scripts over a synthetic overlay: each row maps its 17 map types to headers."""

    def __init__(self, ovl, rows):
        self.species = next(iter(rows))
        self._open(ovl, ovl)
        self.table = {
            row: value if isinstance(value, dict) else dict.fromkeys(range(17), value)
            for row, value in rows.items()
        }
        self.__dict__["rows"] = tuple(rows)

    def header_at(self, variant, row=None):
        return self.table[self.species if row is None else row][variant]


ROUTINES = {
    # if/else, a call, a walk (stages 0, step 1, arrive 2), a goto
    "main": hexed("3900", "05000100", "3901", "8100", "3902", "0f0001000102", "0701"),
    "other": hexed("05000200", "ff00", "1234"),  # two dead bytes after the end
    "callee": hexed("ff01"),
    "step": hexed("10", "fffe"),
    "arrive": hexed("ffff"),
    "intr": hexed("fffd"),
}


def world():
    synth = Synth()
    for name, code in ROUTINES.items():
        synth.add(name, code)
    synth.add("arr", bytes([1, 2, 3, 0, 0, 0, 0, 0]))
    synth.add("arr5a", struct.pack(">4H", 1, 2, 0, 0))
    synth.add("arr5b", struct.pack(">4H", 3, 0, 0, 0))
    synth.add("rec", bytes(range(16)))
    synth.add("base_l", ["main", "other"])
    synth.add("call_l", ["callee", 0])
    synth.add("walk_l", ["arr", "step", "arrive", "bss+8"])
    synth.add("int10_l", ["intr", 0])
    synth.add("stages_l", ["arr5a", "arr5b"])
    synth.add("pick_l", ["rec", 0])
    fields = header(
        base="base_l",
        call="call_l",
        walk="walk_l",
        int_0x10="int10_l",
        stages="stages_l",
        pick="pick_l",
    )
    synth.add("header", fields).add("floats", FLOAT * 4)
    ovl, addresses = synth.build()
    return Fake(ovl, {1: addresses["header"]}), addresses


def test_lift_items():
    scripts, addresses = world()
    program = lift.lift(scripts)
    kinds = [type(item).__name__ for item in program.items]
    assert kinds == ["Routine"] * 6 + ["Data"] + ["Table"] * 6 + ["Header"]
    assert (program.base, program.end) == (addresses["main"], addresses["header"] + 60)
    assert (
        program.sha1
        == hashlib.sha1(scripts.ovl.read(program.base, program.end - program.base)).hexdigest()
    )
    names = [item.name for item in program.items if not isinstance(item, ir.Blob)]
    assert names[:6] == ["base_0", "base_1", "call_0", "walk_1", "walk_2", "int_0x10_0"]
    data = program.item("walk_0")
    assert isinstance(data, ir.Data) and data.address == addresses["arr"] and len(data.data) == 40
    assert data.labels == {"walk_0": 0, "stages_0": 8, "stages_1": 16, "pick_0": 24}
    walk = program.item("walk_l")
    assert isinstance(walk, ir.Table)
    assert walk.slots == ["walk_0", "walk_1", "walk_2", ir.External(scripts.ovl.bss.start + 8)]
    assert program.item("call_l").slots == ["call_0", None]
    row_header = program.headers()[0]
    assert row_header.variants == tuple(range(17)) and row_header.address == addresses["header"]
    assert (
        row_header.fields[:3] == ["base_l", "call_l", "walk_l"]
        and row_header.fields[5] == "stages_l"
    )
    assert row_header.fields[4] is None and len(row_header.fields) == 15


def test_lift_tail_and_ids():
    scripts, addresses = world()
    program = lift.lift(scripts)
    main, other = program.routines()[:2]
    assert main.tail == bytes(4) and main.address == addresses["main"]
    assert other.tail == b"\x12\x34"
    first = main.body[0]
    assert isinstance(first, ir.Block) and first.id == f"1:{addresses['main']:08X}"
    assert first.close == addresses["main"] + 2 + 4 + 2 + 2 and first.pc == addresses["main"]
    assert [arm.id for arm in first.arms] == [f"1:{addresses['main'] + 6:08X}"]
    ids = [node.id for node in program.nodes()]
    assert len(ids) == len(set(ids))
    assert [node.id for node in lift.lift(scripts).nodes()] == ids


def test_assemble_identity():
    scripts, addresses = world()
    program = lift.lift(scripts)
    img = asm.assemble(program)
    assert img.data == scripts.ovl.read(program.base, program.end - program.base)
    assert img.headers == {addresses["header"]: addresses["header"] - program.base}
    assert img.items["h0"] == (addresses["header"] - program.base, 60)
    walk = img.items["walk_l"][0]
    assert walk in img.relocs and walk + 12 not in img.relocs  # the bss word is no relocation
    assert len(img.relocs) == 10 + 6  # the lists' names, the header's fields
    moved = img.placed_at(MOVED)
    delta = MOVED - program.base
    for off in img.relocs:
        assert (
            struct.unpack_from("<I", moved, off)[0]
            == struct.unpack_from("<I", img.data, off)[0] + delta
        )
    assert moved[walk + 12 : walk + 16] == img.data[walk + 12 : walk + 16]
    again = asm.assemble(program, MOVED)
    assert again.data == moved and again.base == MOVED and again.placed_at(program.base) == img.data


def test_image_decodes_where_it_moves():
    scripts, addresses = world()
    img = asm.assemble(lift.lift(scripts))
    mem = Image(img.placed_at(MOVED), MOVED)
    window = range(scripts.ovl.text.stop, MOVED + len(img.data))
    row_header = script.Header.read(
        mem, MOVED + img.headers[addresses["header"]], window, range(MOVED, MOVED + len(img.data))
    )
    listing = script.disassemble(Space([mem, scripts.ovl]).u8, row_header)
    want = scripts.listing(addresses["header"])
    assert len(listing.routines) == len(want.routines) == 6
    assert all(routine.clean for routine in listing.routines.values())
    assert listing.stats().instructions == want.stats().instructions
    assert row_header.fields[0] == MOVED + img.items["base_l"][0]
    again = script.Header.read(
        Space([mem, scripts.ovl]).u8,
        row_header.address,
        window,
        range(MOVED, MOVED + len(img.data)),
    )
    assert again == row_header
    with pytest.raises(ValueError, match="window"):
        script.Header.read(mem, MOVED)


def test_origin_and_nodes():
    scripts, addresses = world()
    program = lift.lift(scripts)
    img = asm.assemble(program)
    assert all(off == pc - program.base for pc, off in img.origin.items())
    for node in program.nodes():
        off, length = img.nodes[node.id]
        assert off == node.pc - program.base
        if isinstance(node, ir.Insn):
            assert length == node.length
    closes = {
        node.close - program.base
        for routine in program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Block)
    }
    assert closes <= set(img.origin.values())


def test_lookups():
    scripts, addresses = world()
    program = lift.lift(scripts)
    main = addresses["main"]
    (found,) = program.starting_at(main + 2)
    assert isinstance(found, ir.Insn) and found.opcode.name == "enter"
    assert program.ending_at(main + 2 + 4) is found
    (marker,) = program.starting_at(main + 6)
    assert isinstance(marker, ir.Arm) and marker.sub == 1
    close = program.routines()[0].body[0].close
    (block,) = program.starting_at(close)
    assert isinstance(block, ir.Block) and block.close == close
    walk_pc = main + 6 + 2 + 2 + 2
    (walk,) = program.starting_at(walk_pc)
    assert walk.opcode.name == "walk" and program.ending_at(walk_pc + 6) is walk
    assert program.ending_at(walk_pc + 5) is None and program.starting_at(main + 1) == ()
    assert program.fresh() == "n0"
    program.routines()[0].body.append(ir.Insn(BY_NAME["wait"], {"frames": 1}, "n7"))
    assert program.fresh() == "n8"


def test_reach_and_entry():
    scripts, addresses = world()
    program = lift.lift(scripts)
    row_header = program.headers()[0]
    assert program.entry(row_header, Ref("call", 1, 0)) == "call_0"
    assert (
        program.entry(row_header, Ref("call", 1, 1)) is None
        and program.entry(row_header, Ref("call", 1, 9)) is None
    )
    assert (
        program.entry(row_header, Ref("call", 40, 0)) is None
        and program.entry(row_header, Ref("walk", 2, 3)) is None
    )
    reach = program.reach()
    assert reach["base_0"] == ("h0",) and reach["walk_2"] == ("h0",)
    assert set(reach) == {routine.name for routine in program.routines()}


def test_render():
    scripts, addresses = world()
    program = lift.lift(scripts)
    lines = source.render(program)
    text = "\n".join(line.text for line in lines)
    assert (
        lines[0].text
        == f"row 1 at 0x{program.base:08X} end 0x{program.end:08X} sha1 {program.sha1}"
    )
    assert [line.text for line in lines[1:9]] == [
        "routine base_0",
        "  if_latch",
        "    enter 0 1 0",
        "  else",
        "    call 0",
        "  walk 0 1 0 1 2",
        "  goto 1",
        "  tail 00 00 00 00",
    ]
    assert text == "\n".join(line.text for line in source.render(program))
    assert "table walk_l: walk_0 walk_1 walk_2 extern 0x" in text
    assert "table call_l: call_0 -" in text
    assert "  tail 12 34" in text
    assert "data walk_0\n  walk_0: 01 02 03 00 00 00 00 00\n  stages_0: 00 01 00 02" in text
    assert "header h0 variants 0-16\n  base base_l\n  call call_l\n  walk walk_l\n" in text
    assert "\n  int_0x10 int_0x10_l\n  int_0x20 -\n  stages stages_l\n" in text
    assert "  loop -" in text and "  deep" not in text


def test_render_lines():
    scripts, addresses = world()
    program = lift.lift(scripts)
    lines = source.render(program)
    by_text = {line.text.strip(): line for line in lines if line.node}
    assert by_text["if_latch"].kind == "condition" and by_text["if_latch"].depth == 1
    assert by_text["else"].kind == "condition" and by_text["else"].pc == addresses["main"] + 6
    assert by_text["enter 0 1 0"].kind == "action"
    assert by_text["call 0"].kind == "flow"
    assert by_text["call 0"].target == program.item("call_0").body[0].id
    assert by_text["walk 0 1 0 1 2"].target == program.item("walk_1").body[0].id
    assert by_text["goto 1"].target == program.item("base_1").body[0].id
    assert by_text["walk_next"].kind == "state" and by_text["walk_next"].target is None
    assert by_text["end walk_step"].kind == "flow"
    assert {line.kind for line in lines if line.node is None} == {"structure", "data"}
    assert lines[1].pc == addresses["main"] and lines[1].depth == 0
    assert [line.target for line in source.render(program, "h0")] == [line.target for line in lines]
    with pytest.raises(KeyError):
        source.render(program, "h9")


def test_nested_random():
    code = hexed(
        "800002", "800110", "85000205", "800110", "05000100", "800210", "05000200", "80ff",
        "800210", "05000300", "80ff", "ff00",
    )  # fmt: skip
    synth = Synth().add("main", code).add("base_l", ["main"]).add("header", header(base="base_l"))
    ovl, addresses = synth.build()
    program = lift.lift(Fake(ovl, {1: addresses["header"]}))
    outer, end = program.routines()[0].body
    assert isinstance(outer, ir.Block) and outer.opcode.name == "random" and len(outer.arms) == 2
    inner = outer.arms[0].body[0]
    assert isinstance(inner, ir.Block) and inner.opcode.name == "random_shifted"
    assert inner.args == {"shift": 5} and len(inner.arms) == 2
    assert inner.arms[1].args == {"weight": 16} and outer.arms[1].body[0].args["sub"] == 3
    assert end.opcode.name == "end"
    assert asm.assemble(program).data == ovl.read(program.base, program.end - program.base)


@pytest.mark.parametrize(
    "code",
    [
        hexed("3900", "05000100", "ff00"),  # an if that is never closed
        hexed("3901", "ff00"),  # a marker of no block
        hexed("3900", "800001", "3902", "ff00"),  # markers that cross
    ],
)
def test_lift_refuses_unbalanced(code):
    synth = Synth().add("main", code).add("base_l", ["main"]).add("header", header(base="base_l"))
    ovl, addresses = synth.build()
    with pytest.raises(ValueError):
        lift.lift(Fake(ovl, {1: addresses["header"]}))


def test_lift_count_mismatch():
    code = hexed("800005", "800110", "05000100", "80ff", "ff00")  # n says 5, one branch
    synth = Synth().add("main", code).add("base_l", ["main"]).add("header", header(base="base_l"))
    ovl, addresses = synth.build()
    with pytest.raises(lift.LiftError, match="counts 5, not 1"):
        lift.lift(Fake(ovl, {1: addresses["header"]}))


def test_siblings_fence_each_other():
    synth = Synth().add("r1", hexed("ff00"))
    synth.add("r2", hexed("ff00")).add("l2", ["r2"]).add("h2", header(base="l2")).add("f2", FLOAT)
    synth.add("l1", ["r1"]).add("h1", header(base="l1")).add("f1", FLOAT)
    ovl, addresses = synth.build()
    scripts = Fake(ovl, {1: addresses["h1"], 2: addresses["h2"]})
    one, two = lift.lift(scripts, 1), lift.lift(scripts, 2)
    assert [type(item).__name__ for item in one.items] == ["Routine", "Blob", "Table", "Header"]
    assert [type(item).__name__ for item in two.items] == ["Routine", "Table", "Header"]
    blob = one.items[1]
    assert isinstance(blob, ir.Blob) and blob.address == addresses["r2"]
    assert (
        len(blob.data) == addresses["l1"] - addresses["r2"]
    )  # the sibling's items, kept as they are
    assert one.routines()[0].tail == bytes(6)  # and bounding the routine before them
    for prog in (one, two):
        assert asm.assemble(prog).data == ovl.read(prog.base, prog.end - prog.base)
    assert set(lift.lift_all(scripts)) == {1, 2}
    with pytest.raises(ValueError, match="does not serve"):
        lift.lift(scripts, 3)


def test_floats_after_inner_header():
    synth = Synth()
    synth.add("ra", hexed("ff00")).add("la", ["ra"]).add("ha", header(base="la")).add(
        "floats", FLOAT * 3
    )
    synth.add("rb", hexed("ff01")).add("lb", ["rb"]).add("hb", header(base="lb")).add(
        "last", FLOAT * 4
    )
    ovl, addresses = synth.build()
    rows = {
        1: {
            **dict.fromkeys(range(5), addresses["ha"]),
            **dict.fromkeys(range(5, 17), addresses["hb"]),
        }
    }
    program = lift.lift(Fake(ovl, rows))
    blobs = [item for item in program.items if isinstance(item, ir.Blob)]
    assert [blob.data for blob in blobs] == [bytes(4) + FLOAT * 3 + bytes(4)]
    assert program.end == addresses["hb"] + 60  # the floats after the last header are not carried
    assert [row_header.variants for row_header in program.headers()] == [
        tuple(range(5)),
        tuple(range(5, 17)),
    ]
    assert [row_header.name for row_header in program.headers()] == ["h0", "h1"]
    assert (
        program.item("h1_base_0").address == addresses["rb"]
        and program.item("h1_base_l").address == addresses["lb"]
    )
    assert asm.assemble(program).data == ovl.read(program.base, program.end - program.base)
    heads = [line.text for line in source.render(program) if line.node is None]
    assert "header h0 variants 0-4" in heads and "header h1 variants 5-16" in heads


def test_shared_lists_and_externals():
    synth = Synth().add("main", hexed("ff00")).add("base_l", ["main", "bss+0x10"])
    synth.add("header", header(base="base_l", int_0x10="base_l", node="bss+0x20")).add("f", FLOAT)
    ovl, addresses = synth.build()
    program = lift.lift(Fake(ovl, {1: addresses["header"]}))
    (table,) = [item for item in program.items if isinstance(item, ir.Table)]
    assert table.slots == ["base_0", ir.External(ovl.bss.start + 0x10)]
    row_header = program.headers()[0]
    assert row_header.fields[0] == row_header.fields[3] == "base_l"
    assert row_header.fields[12] == ir.External(ovl.bss.start + 0x20)
    img = asm.assemble(program)
    assert len(img.relocs) == 1 + 2  # the list's one name, the header's two list fields
    external_address = img.items["h0"][0] + 4 * 12
    assert (
        img.placed_at(MOVED)[external_address : external_address + 4]
        == img.data[external_address : external_address + 4]
    )


# ---- the game


@pytest.fixture(scope="module")
def rows(game):
    """Every species row of every overlay, lifted: {em: (Scripts, {row: Program})}."""
    out = {}
    for species in EM_SPECIES:
        scripts = script.Scripts(game, species)
        out[species] = (scripts, lift.lift_all(scripts))
    return out


def region(scripts, program):
    return scripts.ovl.read(program.base, program.end - program.base)


def test_game_rows(rows):
    progs = [
        (scripts, program) for scripts, programs in rows.values() for program in programs.values()
    ]
    assert len(progs) == 42 and Counter(program.row for _, program in progs)[75] == 1
    assert sum(len(rows[species][1][species].headers()) for species in EM_SPECIES) == 39
    for scripts, program in progs:
        img = asm.assemble(program)
        assert img.data == region(scripts, program), (scripts.species, program.row)
        assert (
            hashlib.sha256(img.data).digest() == hashlib.sha256(region(scripts, program)).digest()
        )
        assert program.sha1 == hashlib.sha1(img.data).hexdigest()


def test_game_externals(rows):
    fields = words = 0
    for _, programs in rows.values():
        for program in programs.values():
            fields += sum(
                isinstance(external_word, ir.External)
                for row_header in program.headers()
                for external_word in row_header.fields
            )
            tables = [table for table in program.items if isinstance(table, ir.Table)]
            words += sum(
                isinstance(external_word, ir.External)
                for table in tables
                for external_word in table.slots
            )
    assert (fields, words) == (263, 11)


def test_game_relocs(rows):
    for scripts, programs in rows.values():
        for program in programs.values():
            img = asm.assemble(program)
            inside = range(program.base, program.end)
            want = set()
            for row_header in program.headers():
                decoded_header = scripts.header_in(row_header.address)
                want |= {
                    row_header.address - program.base + 4 * field
                    for field, field_word in enumerate(decoded_header.fields)
                    if field_word in inside
                }
                for field, words in decoded_header.pointers.items():
                    start = decoded_header.fields[field] - program.base
                    want |= {
                        start + 4 * index
                        for index, field_word in enumerate(words)
                        if field_word in inside
                    }
            assert set(img.relocs) == want, (scripts.species, program.row)
            expect = bytearray(img.data)
            for off in img.relocs:
                word = struct.unpack_from("<I", img.data, off)[0] - program.base + FAR
                struct.pack_into("<I", expect, off, word)
            assert img.placed_at(FAR) == bytes(
                expect
            )  # every other word, an External too, is as it was
            assert img.placed_at(program.base) == img.data
            assert asm.assemble(program, FAR).data == img.placed_at(FAR)


def test_game_moved_image_decodes(rows):
    headers = routines = 0
    for species in EM_SPECIES:
        scripts, programs = rows[species]
        program = programs[species]
        img = asm.assemble(program)
        space = Space([Image(img.placed_at(FAR), FAR), scripts.ovl])
        window = range(FAR, scripts.ovl.bss.stop)
        for row_header in program.headers():
            moved = script.Header.read(
                space,
                FAR + img.headers[row_header.address],
                window,
                range(FAR, FAR + len(img.data)),
            )
            got, want = script.disassemble(space.u8, moved), scripts.listing(row_header.address)
            assert len(got.routines) == len(want.routines)
            assert all(routine.clean for routine in got.routines.values())
            assert got.stats().instructions == want.stats().instructions
            sizes = [len(routine.insns) for routine in got.routines.values()]
            assert sorted(sizes) == sorted(len(routine.insns) for routine in want.routines.values())
            assert len(got.unresolved) == len(want.unresolved)
            headers += 1
            routines += len(got.routines)
    assert headers == 39 and routines > 1000


def test_game_origin(rows):
    for species in EM_SPECIES:
        scripts, programs = rows[species]
        program = programs[species]
        img = asm.assemble(program)
        bounds = set()
        for routine in program.routines():
            off, size = img.items[routine.name]
            pc = program.base + off
            while pc < program.base + off + size - len(routine.tail):
                length = script.length(scripts.mem.u8, pc)
                bounds |= {pc, pc + length}
                pc += length
        assert set(img.origin) == bounds
        assert all(pc - program.base == off for pc, off in img.origin.items())
        for node in program.nodes():
            off, length = img.nodes[node.id]
            assert off == node.pc - program.base
            if isinstance(node, ir.Insn):
                assert length == script.length(scripts.mem.u8, node.pc)


def test_game_tree(rows):
    nested = ordered = 0
    for species in EM_SPECIES:
        scripts, programs = rows[species]
        program = programs[species]
        assert (
            sum(count(routine.body) for routine in program.routines())
            >= scripts.stats().instructions
        )
        for routine in program.routines():
            for node in ir.walk(routine.body):
                if isinstance(node, ir.Block) and node.opcode.shape in opcodes.NUMBERED:
                    assert all(arm.sub == 1 for arm in node.arms)
                if isinstance(node, ir.Block) and node.opcode.ordered:
                    cases = [next(iter(arm.args.values())) for arm in node.arms if arm.sub == 1]
                    assert cases == sorted(cases)
                    ordered += 1
            nested += len(inner_random(routine.body, False))
    assert nested == 1 and ordered > 100  # em83 puts a random_shifted in a random


def inner_random(nodes, inside):
    """The random_shifted blocks nested in a random's branch, whose markers they share."""
    out = []
    for node in nodes:
        if isinstance(node, ir.Block):
            random = node.opcode.marker == 0x80
            if node.opcode.name == "random_shifted" and inside:
                out.append(node)
            for part in [node.head, *(arm.body for arm in node.arms)]:
                out += inner_random(part, inside or random)
    return out


def test_game_render(rows):
    scripts, programs = rows[75]
    program = programs[75]
    lines = source.render(program)
    text = "\n".join(line.text for line in lines)
    assert (
        lines[0].text
        == f"row 75 at 0x{program.base:08X} end 0x{program.end:08X} sha1 {program.sha1}"
    )
    assert text.count("\nroutine ") == len(program.routines())
    ids = [line.node for line in lines if line.node]
    assert len(ids) == len(set(ids)) == sum(1 for _ in program.nodes())
    assert any(line.target for line in lines) and text.count("\n") + 1 == len(lines)
    assert source.render(program) == lines
    with pytest.raises(ValueError, match="does not serve"):
        lift.lift(scripts, 1)


def test_game_row_split(rows):
    scripts, programs = rows[1]
    assert sorted(programs) == [1, 11, 37, 41, 42, 49]
    assert len(programs[1].headers()) == 7 and len(programs[11].headers()) == 8
    assert (programs[1].base, programs[1].end) == (programs[11].base, programs[11].end)
    assert programs[1].items != programs[11].items and programs[1].sha1 == programs[11].sha1
    blobs = [item for item in programs[1].items if isinstance(item, ir.Blob)]
    assert any(
        len(blob.data) > 3000 for blob in blobs
    )  # row 11's private items, inside row 1's span


def test_game_lookups(rows):
    program = rows[75][1][75]
    nodes = list(program.nodes())
    resumes = [node for node in nodes if isinstance(node, ir.Insn) and node.opcode.resume]
    assert len(resumes) > 100
    for node in resumes:
        assert program.ending_at(node.pc + node.length) is node
    for node in nodes[::7]:
        assert node in program.starting_at(node.pc)


def test_game_reach(rows):
    scripts, programs = rows[1]
    program = programs[1]
    reach = program.reach()
    assert set(reach) == {routine.name for routine in program.routines()} and all(reach.values())


def test_cli_source(game, capsys, tmp_path):
    data = str(game.root)
    assert main(["script", "75", "--source", "--data", data]) == 0
    out = capsys.readouterr().out
    want = "\n".join(line.text for line in source.render(lift.lift(script.Scripts(game, 75))))
    assert out == want + "\n"
    target = tmp_path / "em75.txt"
    assert (
        main(["script", "em75", "--source", "--row", "76", "-o", str(target), "--data", data]) == 0
    )
    assert capsys.readouterr().out == "" and target.read_text().startswith("row 76 at 0x")
    stats = tmp_path / "stats.txt"
    assert main(["script", "75", "--stats", "-o", str(stats), "--data", data]) == 0
    assert "unknown opcodes" in stats.read_text()
    assert main(["script", "75", "--source", "--row", "1", "--data", data]) == 1
