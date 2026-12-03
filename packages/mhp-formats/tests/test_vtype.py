# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import itertools
import random
import struct

import pytest
from mhp_formats import FormatError
from mhp_formats.psp.vtype import (
    BITS8,
    BITS16,
    COLOR_4444,
    COLOR_5650,
    COLOR_8888,
    FLOAT,
    NONE,
    VertexType,
    Vertices,
    quantize_weights,
)


def _offsets(vtype):
    lay = vtype.layout
    return tuple(
        None if field is None else (field.offset, field.codes)
        for field in (lay.weight, lay.texture, lay.color, lay.normal, lay.position)
    ) + (lay.size,)


# (vertex type, (weight, texture, colour, normal, position) as (offset, codes), vertex size)
LAYOUTS = [
    (VertexType(position=BITS8), (None, None, None, None, (0, "bbb"), 3)),
    (VertexType(position=BITS16), (None, None, None, None, (0, "hhh"), 6)),
    (VertexType(position=FLOAT), (None, None, None, None, (0, "fff"), 12)),
    (VertexType(position=NONE), (None, None, None, None, (0, "BBB"), 3)),
    (VertexType(texture=BITS8, position=BITS16), (None, (0, "BB"), None, None, (2, "hhh"), 8)),
    (
        VertexType(texture=BITS8, normal=BITS8, position=BITS8),
        (None, (0, "BB"), None, (2, "bbb"), (5, "bbb"), 8),
    ),
    (
        VertexType(weight=BITS8, weight_count=3, texture=BITS16, normal=BITS8, position=BITS16),
        ((0, "BBB"), (4, "HH"), None, (8, "bbb"), (12, "hhh"), 18),
    ),
    (
        VertexType(weight=BITS16, texture=FLOAT, color=COLOR_8888, normal=BITS16, position=FLOAT),
        ((0, "H"), (4, "ff"), (12, "I"), (16, "hhh"), (24, "fff"), 36),
    ),
    (VertexType(color=COLOR_5650, position=BITS8), (None, None, (0, "H"), None, (2, "bbb"), 6)),
    (VertexType(color=COLOR_8888, position=BITS8), (None, None, (0, "I"), None, (4, "bbb"), 8)),
    (
        VertexType(weight=BITS8, weight_count=8, position=FLOAT),
        ((0, "B" * 8), None, None, None, (8, "fff"), 20),
    ),
    (
        VertexType(weight=FLOAT, weight_count=2, position=BITS8),
        ((0, "ff"), None, None, None, (8, "bbb"), 12),
    ),
    (
        VertexType(texture=BITS16, color=COLOR_4444, position=BITS16),
        (None, (0, "HH"), (4, "H"), None, (6, "hhh"), 12),
    ),
    (VertexType(normal=BITS8, position=BITS16), (None, None, None, (0, "bbb"), (4, "hhh"), 10)),
    (VertexType(color=2, position=BITS16), (None, None, None, None, (0, "hhh"), 6)),
    (VertexType(position=BITS16, through=True), (None, None, None, None, (0, "hhH"), 6)),
    (VertexType(position=BITS8, through=True), (None, None, None, None, (0, "bbB"), 3)),
]


@pytest.mark.parametrize(("vtype", "expected"), LAYOUTS)
def test_layout(vtype, expected):
    assert _offsets(vtype) == expected
    assert VertexType.from_word(vtype.to_word()) == vtype


def test_morph_stride():
    vtype = VertexType(normal=BITS8, position=BITS16, morph_count=3)
    assert (vtype.layout.size, vtype.stride) == (10, 30)


@pytest.mark.parametrize(
    ("index", "code", "size"), [(NONE, "", 0), (BITS8, "B", 1), (BITS16, "H", 2), (FLOAT, "I", 4)]
)
def test_index(index, code, size):
    vtype = VertexType(index=index)
    assert (vtype.index_code, vtype.index_size) == (code, size)


def test_word_fields():
    word = 2 | 6 << 2 | 1 << 5 | 2 << 7 | 1 << 9 | 2 << 11 | 3 << 14 | 1 << 18 | 1 << 23 | 1 << 17
    vtype = VertexType.from_word(word)
    assert (
        vtype.texture,
        vtype.color,
        vtype.normal,
        vtype.position,
        vtype.weight,
        vtype.index,
    ) == (2, 6, 1, 2, 1, 2)
    assert (vtype.weight_count, vtype.morph_count, vtype.through, vtype.spare) == (
        4,
        2,
        True,
        1 << 17,
    )
    assert vtype.to_word() == word


def test_word_round_trip():
    rnd = random.Random(0)
    for word in [0, 0xFFFFFF, *(rnd.randrange(1 << 24) for _ in range(2000))]:
        assert VertexType.from_word(word).to_word() == word


@pytest.mark.parametrize("word", [-1, 1 << 24])
def test_word_rejects(word):
    with pytest.raises(FormatError, match="^a VTYPE argument has 24 bits, not "):
        VertexType.from_word(word)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"texture": 4}, "^vertex type field out of range: "),
        ({"color": 8}, "^vertex type field out of range: "),
        ({"weight_count": 0}, "^weight and morph counts are 1..8: "),
        ({"weight_count": 9}, "^weight and morph counts are 1..8: "),
        ({"morph_count": 9}, "^weight and morph counts are 1..8: "),
        ({"spare": 1}, "^spare bits overlap a field: 0x1$"),
    ],
)
def test_field_rejects(kwargs, match):
    with pytest.raises(ValueError, match=match):
        VertexType(**kwargs)


_RANGES = {"b": (-128, 127), "B": (0, 255), "h": (-32768, 32767), "H": (0, 65535)}


def _random_row(rnd, codes):
    row = []
    for code in codes:
        if code == "f":
            row.append(struct.unpack("<f", struct.pack("<f", rnd.uniform(-4, 4)))[0])
        elif code == "I":
            row.append(rnd.randrange(1 << 32))
        else:
            row.append(rnd.randint(*_RANGES[code]))
    return tuple(row)


def _types():
    for tex_format, col, nrm, pos, weight_format, thr in itertools.product(
        range(4), (0, 4, 5, 6, 7), range(4), range(4), range(4), (False, True)
    ):
        yield VertexType(
            tex_format, col, nrm, pos, weight_format, 0, 3 if weight_format else 1, 1, thr
        )


def test_vertices_round_trip():
    rnd = random.Random(1)
    for vtype in _types():
        lay = vtype.layout
        vertices = Vertices(vtype)
        for name in ("weight", "texture", "normal", "position"):
            fld = getattr(lay, name)
            if fld is not None:
                setattr(vertices, name, [_random_row(rnd, fld.codes) for _ in range(5)])
        if lay.color is not None:
            vertices.color = [_random_row(rnd, lay.color.codes)[0] for _ in range(5)]
        data = vertices.to_bytes()
        assert len(data) == 5 * vtype.stride
        assert Vertices.from_bytes(b"xx" + data, vtype, 5, 2) == vertices


def test_raw_bytes_round_trip():
    rnd = random.Random(2)
    for vtype in _types():
        if FLOAT in (vtype.texture, vtype.normal, vtype.position, vtype.weight):
            continue  # random bytes may be signalling NaNs
        data = rnd.randbytes(7 * vtype.stride)
        assert Vertices.from_bytes(data, vtype, 7).to_bytes() == data


def test_padding():
    vtype = VertexType(weight=BITS8, position=BITS16)  # one alignment byte after the weight
    zero = bytes([9, 0, 1, 0, 2, 0, 3, 0])
    assert Vertices.from_bytes(zero, vtype, 1).padding == b""
    dirty = bytes([9, 7, 1, 0, 2, 0, 3, 0]) * 2
    vertices = Vertices.from_bytes(dirty, vtype, 2)
    assert vertices.padding == b"\x07\x07"
    assert vertices.to_bytes() == dirty
    vertices.padding = b"\x07"
    with pytest.raises(ValueError, match="^padding is 1 bytes a row, not 1/2$"):
        vertices.to_bytes()


def test_morph():
    vtype = VertexType(position=BITS8, morph_count=2)
    data = bytes(range(18))
    vertices = Vertices.from_bytes(data, vtype, 3)
    assert len(vertices) == 3
    assert vertices.position[1] == (3, 4, 5)
    assert vertices.to_bytes() == data


def test_signalling_nan():
    """Kept where the platform keeps its bits (x86), refused where a float conversion quiets it."""
    data = struct.pack("<3I", 0x7F800001, 0, 0)
    try:
        vertices = Vertices.from_bytes(data, VertexType(position=FLOAT), 1)
    except FormatError:
        return
    assert vertices.to_bytes() == data


def test_rejects():
    short = r"^2 vertices at 0x0 run past 0xb$"
    with pytest.raises(FormatError, match=short):
        Vertices.from_bytes(bytes(11), VertexType(position=BITS16), 2)
    for count, offset in ((-1, 0), (1, -6)):
        with pytest.raises(FormatError, match="run past"):
            Vertices.from_bytes(bytes(12), VertexType(position=BITS16), count, offset)
    nan = struct.pack("<3I", 0x7F800001, 0, 0)  # a signalling NaN does not survive a float
    with pytest.raises(FormatError, match="^a float component is a signalling NaN, which Python"):
        Vertices.from_bytes(nan, VertexType(position=FLOAT), 1)
    vertices = Vertices(VertexType(position=BITS16, normal=BITS8), position=[(0, 0, 0)])
    with pytest.raises(ValueError, match="^every attribute of the vertex type needs one row"):
        vertices.to_bytes()
    vertices = Vertices(VertexType(position=BITS8), position=[(0, 0, 999)])
    with pytest.raises(ValueError, match="^a row does not fit the vertex type: "):
        vertices.to_bytes()


def test_views():
    vtype = VertexType(weight=BITS8, weight_count=2, texture=BITS16, normal=BITS8, position=BITS16)
    vertices = Vertices(
        vtype, [(128, 64)], [(32768, 16384)], [], [(-128, 64, 0)], [(16384, -32768, 0)]
    )
    assert vertices.positions((2.0, 4.0, 8.0)) == [(1.0, -4.0, 0.0)]
    assert vertices.normals() == [(-1.0, 0.5, 0.0)]
    assert vertices.uvs() == [(1.0, 0.5)]
    assert vertices.weights() == [(1.0, 0.5)]
    vertices_bits8 = Vertices(
        VertexType(texture=BITS8, position=BITS8), texture=[(64, 255)], position=[(64, 0, -128)]
    )
    assert vertices_bits8.positions() == [(0.5, 0.0, -1.0)]
    assert vertices_bits8.uvs() == [(0.5, 255 / 128)]
    vertices_float = Vertices(
        VertexType(weight=FLOAT, texture=FLOAT, normal=FLOAT, position=FLOAT), [(1.5,)]
    )
    vertices_float.texture, vertices_float.normal, vertices_float.position = (
        [(0.25, 3.0)],
        [(0, 1, 0)],
        [(1, 2, 3)],
    )
    assert vertices_float.positions((2, 2, 2)) == [(2, 4, 6)]
    assert (vertices_float.weights(), vertices_float.uvs(), vertices_float.normals()) == (
        [(1.5,)],
        [(0.25, 3.0)],
        [(0, 1, 0)],
    )
    assert Vertices(VertexType(position=BITS16)).normals() == []
    with pytest.raises(FormatError, match="^the vertex type has no position$"):
        Vertices(VertexType(position=NONE), position=[(0, 0, 0)]).positions()


def test_through_views():
    t16 = Vertices(VertexType(texture=BITS16, position=BITS16, through=True))
    t16.texture, t16.position = [(300, 7)], [(-5, 480, 65535)]
    assert t16.uvs() == [(300.0, 7.0)]
    assert t16.positions() == [(-5, 480, 65535)]
    assert Vertices.from_bytes(t16.to_bytes(), t16.vtype, 1) == t16
    bits8_vertices = Vertices(VertexType(texture=BITS8, position=BITS8, through=True))
    bits8_vertices.texture, bits8_vertices.position = [(64, 128)], [(5, -5, 200)]
    assert bits8_vertices.positions() == [(0.0, 0.0, 0.0)]
    assert bits8_vertices.uvs() == [(0.5, 1.0)]
    vertices_through = Vertices(
        VertexType(position=FLOAT, through=True), position=[(1.5, 2.0, -3.0), (0, 0, 7e4)]
    )
    assert vertices_through.positions() == [(1.5, 2.0, 0.0), (0, 0, 65535.0)]
    assert vertices_through.positions((2.0, 3.0, 4.0)) == [(3.0, 6.0, 0.0), (0, 0, 4 * 65535.0)]


def test_colors_view():
    vertices = Vertices(
        VertexType(color=COLOR_4444, position=BITS8), color=[0xF00F], position=[(0, 0, 0)]
    )
    assert vertices.colors() == [(255, 0, 0, 255)]
    wide = Vertices(
        VertexType(color=COLOR_5650, position=BITS8), color=[0x07E0], position=[(0, 0, 0)]
    )
    assert wide.colors() == [(0, 255, 0, 255)]


def test_weights_keep_their_total():
    eight = VertexType(position=BITS16, weight=BITS8, weight_count=3).layout.weight
    third = 1 / 3
    assert quantize_weights([(third, third, third)], eight) == [(43, 43, 42)]
    assert quantize_weights([(0.75, 0.25, 0.0), (0.4, 0.35, 0.25)], eight) == [
        (96, 32, 0),
        (51, 45, 32),
    ]
    assert quantize_weights([(1.5, 0.6, 0.0)], eight) == [(192, 77, 0)]
    wide = VertexType(position=BITS16, weight=BITS16, weight_count=3).layout.weight
    assert sum(quantize_weights([(third, third, third)], wide)[0]) == 32768
    rows = [[random.Random(seed).random() for _ in range(3)] for seed in range(200)]
    raws = quantize_weights([[weight / sum(row) for weight in row] for row in rows], eight)
    assert {sum(raw) for raw in raws} == {128}
