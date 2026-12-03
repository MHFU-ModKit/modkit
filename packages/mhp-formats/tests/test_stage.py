# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from mhp_formats import FormatError
from mhp_formats.fu.stage import (
    BASE,
    GRID_AT,
    GRID_POINTER,
    TERM,
    TRI_SIZE,
    TRIS_POINTER,
    Collision,
    Environment,
    Hits,
    PlaneCheck,
    Stage,
    Tri,
    TriFlags,
    build_hits,
    cell_map,
    cells_for_tri,
    fit_grid,
)
from mhp_formats.pac import Pac


def _floor() -> list[Tri]:
    """Two quads of floor over x 100..1400, z 100..900, plus one wall."""
    out = []
    for x_start in (100.0, 750.0):
        first_corner, second_corner = (x_start, 10.0, 100.0), (x_start + 650.0, 10.0, 100.0)
        third_corner, fourth_corner = (x_start + 650.0, 10.0, 900.0), (x_start, 10.0, 900.0)
        out += [
            Tri.from_verts(first_corner, fourth_corner, third_corner, TriFlags(1, 3, 1)),
            Tri.from_verts(first_corner, third_corner, second_corner),
        ]
    wall = Tri.from_verts((1200.0, 0.0, 300.0), (1200.0, 800.0, 300.0), (1200.0, 0.0, 700.0))
    return [*out, replace(wall, flags=TriFlags(0, 10, 0x0103))]


def _stage() -> Stage:
    tris = _floor()
    return Stage(
        terrain=b"pmo\0" + bytes(28),
        textures=b".TMH" + bytes(12),
        props=b"",
        environment=Environment(2, [0xAA, 0xCC, 0xFF, 0xFF], [-1000.0, 60000.0], bytes(156)),
        params=b"\x02\x01" + bytes(30),
        collision=Collision([build_hits(tris[4:]), build_hits(tris[:4])]),
        extra=[bytes(48)],
        tail=b"\x7f" * 5,
    )


def test_round_trip():
    stage = _stage()
    data = stage.to_bytes()
    assert Stage.sniff(data)
    assert Stage.from_bytes(data) == stage
    assert stage.verify() == PlaneCheck(5, 0)
    assert Pac.from_bytes(data).entries[5] == stage.collision.to_bytes()
    assert data.endswith(b"\x7f" * 5)


def test_offsets():
    stage = _stage()
    data = stage.to_bytes()
    table = stage.table()
    assert table == [struct.unpack_from("<2I", data, 4 + 8 * index) for index in range(7)]
    assert table[2] == (0, 0)
    coll, _ = table[5]
    for (offset, size), hits in zip(stage.collision.table(), stage.collision.chunks, strict=True):
        chunk = data[coll + offset : coll + offset + size]
        assert chunk == hits.to_bytes()
        assert struct.unpack_from("<I", chunk, GRID_POINTER)[0] == GRID_AT - BASE
        assert struct.unpack_from("<I", chunk, TRIS_POINTER)[0] == hits.tri_offset - BASE
        assert struct.unpack_from(f"<{len(hits.cells)}I", chunk, GRID_AT) == tuple(hits.heads())
        last = hits.tri_offset + TRI_SIZE * (len(hits.tris) - 1)
        assert chunk[last:] == hits.tris[-1].to_bytes()


def test_placeholder():
    data = (6).to_bytes(4, "little") + bytes(48) + b"disc slack"
    assert Stage.sniff(data)
    stage = Stage.from_bytes(data)
    assert stage.collision is None and stage.environment is None and not stage.terrain
    assert stage.verify() == PlaneCheck(0, 0) and stage.verify().frac == 0.0
    assert stage.to_bytes() == data
    # slack past the table is the disc's, however long and whatever it holds
    slack = (6).to_bytes(4, "little") + bytes(48) + b"\x7f" * 100
    assert Stage.sniff(slack) and Stage.from_bytes(slack).to_bytes() == slack


@pytest.mark.parametrize(
    ("count", "placeholder"), [(5, False), (6, True), (256, True), (257, False)]
)
def test_placeholder_count(count, placeholder):
    assert Stage.sniff(count.to_bytes(4, "little") + bytes(8 * count)) == placeholder


def test_placeholder_needs_a_zero_table():
    assert not Stage.sniff((6).to_bytes(4, "little") + b"\x01" + bytes(47))


@pytest.mark.parametrize(
    "data",
    [
        b"",
        bytes(64),
        (3).to_bytes(4, "little") + bytes(24),
        Pac([b"pmo\0", b"a", b"b", b"c", b"d", b"no collision"]).to_bytes(),
        Pac([b"xyz\0", b"a", b"b", b"c", b"d", Collision().to_bytes()]).to_bytes(),
    ],
)
def test_sniff_rejects(data):
    assert not Stage.sniff(data)


def test_sniff_entry_count():
    coll = Collision([Hits()]).to_bytes()
    entries = [b"pmo\0", b"", b"", b"", b"", coll]
    assert Stage.sniff(Pac(entries + [b""] * 250).to_bytes())  # 256 entries, a short file
    assert not Stage.sniff(Pac(entries + [b""] * 251).to_bytes())


def test_too_few_entries():
    with pytest.raises(FormatError, match="^a stage has at least 6 entries, not 3$"):
        Stage.from_bytes(Pac([b"pmo\0", b"a", b"b"]).to_bytes())


def test_environment():
    env = Environment(2, [1, 2, 3, 4], [0.0, 8000.0], b"\x01\x02")
    data = env.to_bytes()
    assert data[:6] == b"\x02\x00\x01\x02\x03\x04" and len(data) == 16
    assert Environment.sniff(data) and Environment.from_bytes(data) == env
    assert Environment.sniff(data[:14]) and not Environment.sniff(data[:13])
    with pytest.raises(FormatError, match="^environment block shorter than its known fields$"):
        Environment.from_bytes(data[:13])


def test_hits_layout():
    hits = build_hits(_floor())
    data = hits.to_bytes()
    size, cell_x, cell_z, grid_x, grid_z, origin_x, origin_z, grid, tris = struct.unpack_from(
        "<I4I2i2I", data, 4
    )
    assert data[:4] == b"HITS" and size == len(data)
    assert (cell_x, cell_z, grid_x, grid_z, origin_x, origin_z, grid) == (
        501,
        501,
        3,
        2,
        0,
        0,
        0x20,
    )
    assert tris == len(data) - 8 - 56 * 5
    heads = struct.unpack_from("<6I", data, 0x28)
    assert heads[0] == 0x20 + 4 * 6 and list(heads) == hits.heads()
    assert hits.tri_offset == 8 + tris
    first = struct.unpack_from(f"<{len(hits.cells[0]) + 1}I", data, 8 + heads[0])
    assert list(first) == [tri_index * 56 for tri_index in hits.cells[0]] + [TERM]
    assert Hits.from_bytes(data) == hits


def test_hits_empty():
    assert Hits.from_bytes(Hits().to_bytes()) == Hits()
    assert build_hits([]).grid == (1, 1)


def _corrupt(data: bytes, off: int, word: int) -> bytes:
    out = bytearray(data)
    struct.pack_into("<I", out, off, word)
    return bytes(out)


def _malformed() -> list[tuple[bytes, str]]:
    data = build_hits(_floor()).to_bytes()
    tri_at = 8 + struct.unpack_from("<I", data, 0x24)[0]
    lists_at = 0x28 + 4 * 6
    gap = data[:tri_at] + bytes(56) + data[tri_at:]
    return [
        (b"HIT", "^not a HITS chunk$"),
        (b"NOPE" + data[4:], "^not a HITS chunk$"),
        (_corrupt(data, 4, len(data) + 1), "^HITS header does not describe the chunk$"),
        (_corrupt(data, 0x20, 0x24), "^HITS header does not describe the chunk$"),
        (_corrupt(data, 0x24, len(data)), "^HITS header does not describe the chunk$"),
        (_corrupt(data, 0x28, 0x20 + 4 * 6 + 4), "^HITS cell lists are not packed in cell order$"),
        (_corrupt(data, tri_at - 4, 0), "^HITS cell list has no terminator$"),
        (_corrupt(data, lists_at, 57), "^HITS cell list names no triangle$"),
        (_corrupt(data, lists_at, 56 * 5), "^HITS cell list names no triangle$"),
        (
            _corrupt(_corrupt(gap, 0x24, tri_at - 8 + 56), 4, len(gap)),
            "^HITS cell lists do not end at the triangle array$",
        ),
        (
            _corrupt(data, 4, len(data) + 4) + bytes(4),
            "^HITS triangle array is not whole 56-byte records$",
        ),
    ]


@pytest.mark.parametrize(("data", "match"), _malformed())
def test_hits_rejects(data, match):
    with pytest.raises(FormatError, match=match):
        Hits.from_bytes(data)


def test_hits_unbuildable():
    hits = build_hits(_floor())
    with pytest.raises(ValueError, match="5 cell lists for a 3x2 grid"):
        replace(hits, cells=hits.cells[1:]).to_bytes()
    with pytest.raises(ValueError, match="^a cell list names a triangle the chunk does not have$"):
        replace(hits, cells=[[5], *hits.cells[1:]]).to_bytes()


def test_tri():
    tri = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
    assert tri.normal == (0.0, 1.0, 0.0) and tri.plane_offset == 0.0 and not tri.vertical()
    slanted = Tri.from_verts((0.1, 0.2, 0.3), (1.1, 0.2, 0.3), (0.1, 1.2, 0.3))
    assert slanted.first_vertex == struct.unpack("<3f", struct.pack("<3f", 0.1, 0.2, 0.3))
    assert _floor()[-1].vertical()
    with pytest.raises(ValueError, match="degenerate triangle"):
        Tri.from_verts((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (2.0, 2.0, 2.0))


def test_tri_plane():
    # edges (1, 2, 3) and (4, 5, 7) cross to (-1, 5, -3), through a point off the origin
    tri = Tri.from_verts((1.0, 1.0, 1.0), (2.0, 3.0, 4.0), (5.0, 6.0, 8.0))
    length = 35**0.5
    assert tri.normal == pytest.approx((-1 / length, 5 / length, -3 / length))
    assert tri.plane_offset == pytest.approx(-1 / length)


def test_tri_vertical_off_origin():
    # one line in xz, away from the origin; the same corners shifted in one axis are a face
    flat = Tri.from_verts((1.0, 0.0, 1.0), (2.0, 5.0, 2.0), (3.0, 0.0, 3.0))
    assert flat.vertical()
    assert not Tri.from_verts((1.0, 0.0, 1.0), (2.0, 5.0, 2.0), (3.0, 0.0, 4.0)).vertical()
    assert not Tri.from_verts((1.0, 0.0, 1.0), (2.0, 5.0, 3.0), (3.0, 0.0, 3.0)).vertical()


def test_tri_flags():
    flags = TriFlags.from_word(0x0103_0A02)
    assert flags == TriFlags(2, 10, 0x0103) and flags.word == 0x0103_0A02


def test_verify():
    hits = build_hits(_floor())
    assert hits.verify() == PlaneCheck(5, 0)
    hits.tris[0] = replace(hits.tris[0], plane_offset=500.0)
    hits.tris[1] = replace(hits.tris[1], normal=(0.0, 2.0, 0.0))
    assert hits.verify() == PlaneCheck(3, 2)
    assert Collision([hits, build_hits(_floor())]).verify() == PlaneCheck(8, 2)

    def check(length=1.0, drift=0.0, at=(10.0, 10.0, 10.0)):
        tri = Tri(TriFlags(), at, at, at, (0.0, length, 0.0), -length * at[1] - drift)
        return Hits((1, 1), (1, 1), (0, 0), [[0]], [tri]).verify()

    assert check() == PlaneCheck(1, 0)
    assert check(length=1.019).ok == 1 and check(length=0.981).ok == 1
    assert check(length=1.021).ok == 0 and check(length=0.979).ok == 0
    assert check(drift=0.19).ok == 1 and check(drift=0.21).ok == 0  # 2% of the 10 units
    assert check(drift=0.019, at=(0.5, 0.5, 0.5)).ok == 1  # small coordinates count as 1
    assert check(drift=0.021, at=(0.5, 0.5, 0.5)).ok == 0
    assert check(drift=-0.19).ok == 1 and check(drift=-0.21).ok == 0
    assert check(drift=0.25, at=(12.5, 12.5, 12.5)).ok == 0  # exactly 2%: not within


def test_grid_check():
    hits = build_hits(_floor())
    assert hits.grid_check() == (sum(map(len, hits.cells)), 0, 0, 0, 0)
    wall = 4
    hits.cells = [[tri_index for tri_index in run if tri_index != wall] for run in hits.cells]
    hits.cells[0].append(3)
    check = hits.grid_check()
    assert (check.missing, check.missing_vertical, check.extra, check.unlisted) == (2, 2, 1, 1)


def test_grid_check_origin():
    tris = _floor()
    hits = build_hits(tris, grid=(2, 2), origin=(600, 0))
    assert hits.origin == (600, 0)
    assert hits.grid_check() == (sum(map(len, hits.cells)), 0, 0, 0, 0)


def test_build_hits_options():
    tris = _floor()
    assert build_hits(tris, origin=(600, 0)).grid == (2, 2)
    assert sum(map(len, build_hits(tris, pad=300.0).cells)) > sum(map(len, build_hits(tris).cells))
    # a triangle ending 1 short of a cell border stays in its own cell unless the cells widen
    near = Tri.from_verts((499.0, 0.0, 10.0), (500.0, 0.0, 10.0), (499.0, 0.0, 20.0))
    assert cell_map([near], (4, 4), (501, 501))[4] == set()
    assert build_hits([near], grid=(4, 4)).cells[4:8] == [[], [], [], []]


def test_grid_check_cell_count():
    hits = build_hits(_floor())
    with pytest.raises(ValueError):
        replace(hits, cells=hits.cells[1:]).grid_check()


def test_cells_for_tri():
    tri = Tri.from_verts((600.0, 0.0, 1100.0), (600.0, 0.0, 1200.0), (700.0, 0.0, 1100.0))
    assert cells_for_tri(tri, (4, 4), (501, 501)) == [1 * 4 + 2]
    assert cells_for_tri(tri, (4, 4), (501, 501), origin=(200, 200)) == [0 * 4 + 1]
    assert len(cells_for_tri(tri, (4, 4), (501, 501), pad=150.0)) == 4
    sliver = Tri.from_verts((0.0, 0.0, 990.0), (990.0, 0.0, 0.0), (1000.0, 0.0, 10.0))
    assert 1 * 2 + 1 not in cells_for_tri(sliver, (2, 2), (501, 501))
    assert cell_map([tri, sliver], (4, 4), (501, 501))[6] == {0}


def test_cell_of():
    hits = build_hits(_floor())
    assert hits.cell_of(1300.0, 600.0) == 2 * 2 + 1
    assert hits.cell_of(-1.0, 0.0) is None and hits.cell_of(0.0, 1100.0) is None
    hits = build_hits(_floor())
    hits.grid, hits.cell, hits.origin = (3, 2), (100, 200), (50, 70)
    assert hits.cell_of(50.0, 70.0) == 0 and hits.cell_of(149.9, 269.9) == 0
    assert hits.cell_of(150.0, 70.0) == 2 and hits.cell_of(50.0, 270.0) == 1
    assert hits.cell_of(349.9, 469.9) == 2 * 2 + 1
    assert hits.cell_of(350.0, 70.0) is None and hits.cell_of(50.0, 470.0) is None
    assert hits.cell_of(49.9, 70.0) is None and hits.cell_of(50.0, 69.9) is None


def test_fit_grid():
    tris = _floor()
    assert fit_grid(tris) == (3, 2)
    assert fit_grid(tris, cell=(100, 100), cap=10) == (10, 10)
    assert fit_grid(tris, origin=(600, 0)) == (2, 2)
    assert fit_grid(tris, origin=(0, 300)) == (3, 2)
    assert fit_grid(tris, cell=(100, 400), cap=100) == (15, 3)  # each axis has its own cell
    far = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 0.0, 200000.0), (200000.0, 0.0, 0.0))
    assert fit_grid([far]) == (256, 256)  # the default cap


def test_collision_sniff():
    data = Collision([build_hits(_floor())]).to_bytes()
    assert Collision.sniff(data) and Collision.from_bytes(data).to_bytes() == data
    assert not Collision.sniff(Pac([b"HITX"]).to_bytes()) and not Collision.sniff(b"")


@pytest.mark.parametrize(
    ("count", "data_size", "sniffs"),
    [(0, 16, False), (1, 12, True), (256, 16, True), (257, 16, False)],
)
def test_collision_sniff_table(count, data_size, sniffs):
    # a count, the offset of the chunk, then the chunk magic where the offset points
    data = struct.pack("<2I", count, 8) + b"HITS" + bytes(data_size - 12)
    assert Collision.sniff(data) == sniffs


def test_round_trip_mhfu(mhfu_data: Path):
    stages = placeholders = passing = 0
    for path in sorted(mhfu_data.glob("file_*")):
        data = path.read_bytes()
        if not Stage.sniff(data):
            continue
        stages += 1
        stage = Stage.from_bytes(data)
        assert stage.to_bytes() == data, path.name
        if stage.collision is None:
            placeholders += 1
            continue
        nested = Pac.from_bytes(data).entries[5]
        assert stage.collision.to_bytes() == nested, path.name
        for hits, raw in zip(stage.collision.chunks, Pac.from_bytes(nested).entries, strict=True):
            assert hits.to_bytes() == raw, path.name
        passing += stage.verify().frac > 0.99
    assert (stages, placeholders, passing) == (282, 20, 245)


def _overlaps(tri, grid, cell, origin, pad):
    """The cells a triangle's xz shadow touches, by the separating-axis test on every axis."""
    points = [
        (vert[0], vert[2]) for vert in (tri.first_vertex, tri.second_vertex, tri.third_vertex)
    ]
    found = []
    for column in range(grid[0]):
        for row in range(grid[1]):
            x_min, z_min = origin[0] + column * cell[0] - pad, origin[1] + row * cell[1] - pad
            rect = [
                (x_min, z_min),
                (x_min + cell[0] + 2 * pad, z_min),
                (x_min + cell[0] + 2 * pad, z_min + cell[1] + 2 * pad),
                (x_min, z_min + cell[1] + 2 * pad),
            ]
            axes = [(1.0, 0.0), (0.0, 1.0)]
            for index, start in enumerate(points):
                end = points[(index + 1) % 3]
                axes.append((end[1] - start[1], start[0] - end[0]))
            apart = False
            for axis in axes:
                tri_span = [axis[0] * x + axis[1] * z for x, z in points]
                rect_span = [axis[0] * x + axis[1] * z for x, z in rect]
                if max(tri_span) < min(rect_span) or max(rect_span) < min(tri_span):
                    apart = True
                    break
            if not apart:
                found.append(column * grid[1] + row)
    return found


@st.composite
def _shadow(draw):
    """Corners on half-integers, so no edge ever lies exactly on a cell border."""
    corner = st.integers(-300, 1500).map(lambda value: value + 0.5)
    verts = [(draw(corner), draw(st.integers(0, 50)), draw(corner)) for _ in range(3)]
    first, second, third = verts
    area = (second[0] - first[0]) * (third[2] - first[2]) - (third[0] - first[0]) * (
        second[2] - first[2]
    )
    assume(abs(area) >= 1.0)
    return Tri.from_verts(*verts)


@settings(max_examples=60, deadline=None)
@given(
    tri=_shadow(),
    cell=st.tuples(st.integers(50, 400), st.integers(50, 400)),
    origin=st.tuples(st.integers(-200, 200), st.integers(-200, 200)),
    pad=st.sampled_from([0.0, 10.0, 60.0]),
)
def test_cells_match_oracle(tri, cell, origin, pad):
    grid = (6, 5)
    assert sorted(cells_for_tri(tri, grid, cell, origin, pad)) == _overlaps(
        tri, grid, cell, origin, pad
    )


# (corners, origin): each one has a cell the triangle's edges alone do not rule out, outside
# its bounding box; the grid is 6 x 5 cells of 100
_SKEW = [
    (((160.5, 57.5), (380.5, 240.5), (252.5, 194.5)), (0, 0)),
    (((221.5, 208.5), (286.5, 93.5), (398.5, 81.5)), (0, 0)),
    (((73.5, 71.5), (455.5, 64.5), (135.5, 0.5)), (0, 0)),
    (((5.5, 107.5), (220.5, 491.5), (169.5, 446.5)), (0, 0)),
    (((209.5, 93.5), (201.5, 494.5), (392.5, 152.5)), (0, 0)),
    (((-83.5, 292.5), (-59.5, 286.5), (-11.5, 92.5)), (0, 0)),  # left of the grid
    (((316.5, -72.5), (254.5, -11.5), (272.5, -44.5)), (0, 0)),  # above it
    (((450.5, 10.5), (550.5, 10.5), (450.5, 90.5)), (200, 0)),  # the origin differs per axis
    (((0.0, 0.0), (100.0, 0.0), (0.0, 100.0)), (0, 0)),  # corners on the borders of cells
]


@pytest.mark.parametrize(("corners", "origin"), _SKEW)
def test_cells_beyond_the_box(corners, origin):
    tri = Tri.from_verts(*((x, 0.0, z) for x, z in corners))
    grid, cell = (6, 5), (100, 100)
    assert sorted(cells_for_tri(tri, grid, cell, origin)) == _overlaps(tri, grid, cell, origin, 0.0)


def test_stage_sniff_table():
    data = _stage().to_bytes()
    assert Stage.sniff(data)
    count = int.from_bytes(data[:4], "little")
    assert count >= 6
    assert not Stage.sniff(data[: 3 + 8 * count])
    assert not Stage.sniff((5).to_bytes(4, "little") + data[4:])
    assert not Stage.sniff((257).to_bytes(4, "little") + data[4:])
    assert not Stage.sniff((0).to_bytes(4, "little") + data[4:])
    roles = replace(_stage(), extra=[]).to_bytes()
    assert int.from_bytes(roles[:4], "little") == 6 and Stage.sniff(roles)
    terrain = int.from_bytes(data[4:8], "little")
    assert not Stage.sniff(data[:terrain] + b"xxxx" + data[terrain + 4 :])
