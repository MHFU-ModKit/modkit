# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhp_formats import FormatError
from mhp_formats.psp.ge import Command, DisplayList, Opcode, Prim, origins, triangles
from mhp_formats.psp.vtype import BITS8, BITS16, FLOAT, NONE, VertexType

STRIP, LIST, FAN = Prim.TRIANGLE_STRIP, Prim.TRIANGLES, Prim.TRIANGLE_FAN


def _vtype(index=NONE, **kwargs):
    return Command(
        Opcode.VTYPE, VertexType(texture=BITS16, position=BITS16, index=index, **kwargs).to_word()
    )


def _mem(commands, address=0x40, tail=b""):
    """A buffer with the list at `address`, junk before it, and `tail` after it."""
    body = DisplayList(commands).to_bytes()
    return b"\xee" * address + body + tail, address + len(body)


def test_command():
    command = Command.from_word(0x04040005)
    assert command == (Opcode.PRIM, 0x040005) == Command.prim(STRIP, 5)
    assert command.word == 0x04040005
    for bad in (Command(0x100), Command(1, 1 << 24), Command(-1)):
        with pytest.raises(ValueError):
            bad.word  # noqa: B018


def test_round_trip():
    cmds = [
        Command(Opcode.ORIGIN),
        Command(Opcode.BASE),
        Command(Opcode.VADDR, 0x30),
        _vtype(),
        Command(Opcode.FFACE),
    ]
    cmds += [
        Command.prim(STRIP, 4),
        Command(0x42, 0xABCDEF),
        Command(Opcode.OFFSETADDR),
        Command(Opcode.RET),
    ]
    data, end = _mem(cmds, tail=struct.pack("<I", 0x04040004) * 3)
    display_list = DisplayList.from_bytes(data, 0x40)
    assert display_list.commands == cmds
    assert display_list.to_bytes() == data[0x40:end]


def test_end_terminates():
    data, _ = _mem(
        [Command(Opcode.NOP), Command(Opcode.FINISH), Command(Opcode.END)], tail=b"\0\0\0\x0b"
    )
    assert len(DisplayList.from_bytes(data, 0x40).commands) == 3


@pytest.mark.parametrize("data", [b"", bytes(8), b"\0\0\0\x0b"[:3], bytes(4) + b"\0\0\0"])
def test_no_terminator(data):
    with pytest.raises(FormatError, match="^the display list at 0x0 has no RET or END$"):
        DisplayList.from_bytes(data)


def test_bad_offset():
    with pytest.raises(FormatError, match="^no display list at 0xc in 0x8 bytes$"):
        DisplayList.from_bytes(bytes(8), 12)
    with pytest.raises(FormatError, match="^the display list at 0x8 has no RET or END$"):
        DisplayList.from_bytes(bytes(8), 8)  # the end of the data is a place, with nothing there


@pytest.mark.parametrize(("index", "code"), [(BITS8, "B"), (BITS16, "H"), (FLOAT, "I")])
def test_indexed(index, code):
    cmds = [
        Command(Opcode.ORIGIN),
        Command(Opcode.BASE),
        Command(Opcode.IADDR, 0x100),
        Command(Opcode.VADDR, 0x80),
        _vtype(index),
    ]
    cmds += [
        Command(Opcode.FFACE),
        Command.prim(STRIP, 4),
        Command(Opcode.FFACE, 1),
        Command.prim(LIST, 3),
    ]
    cmds += [Command(Opcode.OFFSETADDR), Command(Opcode.RET)]
    data, end = _mem(cmds)
    data = bytearray(data.ljust(0x40 + 0x100, b"\0"))
    data += struct.pack(f"<7{code}", 0, 1, 2, 3, 3, 2, 4)
    draws = list(DisplayList.from_bytes(data, 0x40).draws(bytes(data), 0x40))
    assert [(draw.command, draw.prim, draw.count, draw.face_order) for draw in draws] == [
        (6, STRIP, 4, 0),
        (8, LIST, 3, 1),
    ]
    size = struct.calcsize(code)
    assert [draw.vertex_addr for draw in draws] == [0xC0, 0xC0]
    assert [draw.index_addr for draw in draws] == [0x140, 0x140 + 4 * size]
    assert [draw.indices for draw in draws] == [(0, 1, 2, 3), (3, 2, 4)]
    assert [draw.vertex_count for draw in draws] == [4, 5]
    assert all(
        draw.vtype == VertexType(texture=BITS16, position=BITS16, index=index) for draw in draws
    )
    assert draws[1].triangles() == [(2, 3, 4)]


def test_unindexed_advances():
    vtype = VertexType(normal=BITS8, position=BITS16, morph_count=2)
    cmds = [
        Command(Opcode.ORIGIN),
        Command(Opcode.VADDR, 0x20),
        Command(Opcode.VTYPE, vtype.to_word()),
    ]
    cmds += [Command.prim(STRIP, 4), Command.prim(STRIP, 3), Command(Opcode.VADDR, 0x400)]
    cmds += [Command.prim(LIST, 3), Command(Opcode.RET)]
    data, _ = _mem(cmds, address=0)
    draws = list(DisplayList.from_bytes(data).draws(data, 0))
    assert [draw.vertex_addr for draw in draws] == [0x20, 0x20 + 4 * 20, 0x400]
    assert all(draw.index_addr is None for draw in draws)
    assert draws[1].indices == (0, 1, 2)


def test_addressing():
    cmds = [Command(Opcode.VADDR, 0x10), _vtype(), Command.prim(STRIP, 3)]  # no ORIGIN: absolute
    cmds += [
        Command(Opcode.NOP),
        Command(Opcode.ORIGIN),
        Command(Opcode.VADDR, 0x10),
        Command.prim(STRIP, 3),
    ]
    cmds += [Command(Opcode.OFFSETADDR, 0x12), Command(Opcode.VADDR, 0x10), Command.prim(STRIP, 3)]
    cmds += [Command(Opcode.BASE, 0x050000), Command(Opcode.VADDR, 0x10), Command.prim(STRIP, 3)]
    cmds += [Command(Opcode.BASE, 0x050001), Command(Opcode.VADDR, 0x10), Command.prim(STRIP, 3)]
    cmds += [
        Command(Opcode.OFFSETADDR, 0xFFFFFF),
        Command(Opcode.BASE, 0x0F0000),
        Command(Opcode.VADDR, 0xFFFFFF),
    ]
    cmds += [Command.prim(STRIP, 3), Command(Opcode.RET)]
    data, _ = _mem(cmds, address=0x40)
    draws = list(DisplayList.from_bytes(data, 0x40).draws(data, 0x40))
    assert [draw.vertex_addr for draw in draws] == [
        0x10,
        0x40 + 4 * 4 + 0x10,
        0x1210,
        0x1210 + 0x05000000,
        0x1210 + 0x05000000,  # the low bit of a BASE is no address bit
        (0xFFFFFF00 + 0x0FFFFFFF) & 0x0FFFFFFF,
    ]


@pytest.mark.parametrize(
    ("cmds", "message"),
    [
        ([Command.prim(STRIP, 3), Command(Opcode.RET)], "PRIM at command 0 before VTYPE and VADDR"),
        (
            [Command(Opcode.NOP), _vtype(), Command.prim(STRIP, 3), Command(Opcode.RET)],
            "PRIM at command 2 before VTYPE and VADDR",
        ),
        (
            [Command(Opcode.VADDR), Command.prim(STRIP, 3), Command(Opcode.RET)],
            "PRIM at command 1 before VTYPE and VADDR",
        ),
        (
            [Command(Opcode.VADDR), _vtype(BITS8), Command.prim(STRIP, 3), Command(Opcode.RET)],
            "indexed PRIM at command 2 before IADDR",
        ),
        (
            [
                Command(Opcode.VADDR),
                Command(Opcode.IADDR, 0x1000),
                _vtype(BITS8),
                Command.prim(STRIP, 3),
                Command(Opcode.RET),
            ],
            "3 indices at 0x1000 run past 0x14",
        ),
        ([Command(Opcode.CALL, 0x100), Command(Opcode.RET)], "command 0 is CALL, which the walker"),
        ([Command(Opcode.NOP), Command(Opcode.JUMP), Command(Opcode.RET)], "command 1 is JUMP"),
        ([Command(Opcode.BJUMP), Command(Opcode.RET)], "command 0 is BJUMP"),
        ([Command(Opcode.SPLINE), Command(Opcode.RET)], "command 0 is SPLINE"),
        ([Command(Opcode.BEZIER), Command(Opcode.RET)], "command 0 is BEZIER"),
    ],
)
def test_draws_refuse(cmds, message):
    data, _ = _mem(cmds, address=0)
    with pytest.raises(FormatError, match=message):
        list(DisplayList.from_bytes(data).draws(data, 0))


def test_draw_fields():
    cmds = [Command(Opcode.NOP), Command(Opcode.VADDR, 0x80), _vtype(), Command.prim(LIST, 6)]
    cmds += [Command(Opcode.FFACE, 1), Command.prim(LIST, 3), Command(Opcode.RET)]
    data, _ = _mem(cmds, address=0)
    first, second = DisplayList.from_bytes(data).draws(data, 0)
    assert (first.command, first.face_order, second.command, second.face_order) == (3, 0, 5, 1)
    assert first.vtype == second.vtype == VertexType(texture=BITS16, position=BITS16)
    assert first.vertex_addr == 0x80 and second.vertex_addr == 0x80 + 6 * first.vtype.stride
    assert first.prim == LIST and first.count == 6 and first.index_addr is None


def test_origins():
    # an ORIGIN counts from its own command; a BASE with address bits makes later ones absolute
    nop, origin = Command(Opcode.NOP), Command(Opcode.ORIGIN)
    assert origins([nop, origin, nop]) == [None, 4, 4]
    assert origins([origin, Command(Opcode.BASE, 1), nop]) == [0, 0, 0]
    assert origins([origin, Command(Opcode.BASE, 0x010000), nop]) == [0, None, None]
    assert origins([origin, Command(Opcode.OFFSETADDR), nop]) == [0, None, None]


def test_triangles():
    five = [10, 11, 12, 13, 14]
    assert triangles(STRIP, five) == [(10, 11, 12), (12, 11, 13), (12, 13, 14)]
    assert triangles(STRIP, five, 1) == [(11, 10, 12), (11, 12, 13), (13, 12, 14)]
    seven = [*five, 15, 16]
    assert triangles(LIST, seven) == [(10, 11, 12), (13, 14, 15)]
    assert triangles(LIST, seven, 1) == [(11, 10, 12), (14, 13, 15)]
    assert triangles(FAN, five) == [(10, 11, 12), (10, 12, 13), (10, 13, 14)]
    assert triangles(FAN, five, 1) == [(11, 10, 12), (12, 10, 13), (13, 10, 14)]
    assert triangles(STRIP, [1, 1, 2, 3]) == [(1, 1, 2), (2, 1, 3)]
    for prim in (Prim.POINTS, Prim.LINES, Prim.LINE_STRIP, Prim.RECTANGLES):
        assert triangles(prim, five) == []
    assert triangles(STRIP, [1, 2]) == triangles(LIST, [1, 2]) == []
    with pytest.raises(FormatError, match="^no primitive type 7$"):
        triangles(7, five)


def _area(points, tri):
    (first_x, first_y), (second_x, second_y), (third_x, third_y) = (points[index] for index in tri)
    return (second_x - first_x) * (third_y - first_y) - (second_y - first_y) * (third_x - first_x)


def test_winding():
    zigzag = [(index // 2, index % 2) for index in range(9)]  # a strip of quads along x
    signs = {_area(zigzag, triangle) > 0 for triangle in triangles(STRIP, range(9))}
    assert len(signs) == 1
    flipped = {_area(zigzag, triangle) > 0 for triangle in triangles(STRIP, range(9), 1)}
    assert flipped == {not sign for sign in signs}
    wheel = [(0, 0), (2, 0), (1, 1), (-1, 1), (-2, 0), (-1, -1)]
    assert len({_area(wheel, triangle) > 0 for triangle in triangles(FAN, range(6))}) == 1
    square = [(0, 0), (0, 1), (1, 0), (1, 1)]  # a list keeps each triangle as given
    assert (
        len({_area(square, triangle) > 0 for triangle in triangles(LIST, [0, 1, 2, 2, 1, 3])}) == 1
    )
