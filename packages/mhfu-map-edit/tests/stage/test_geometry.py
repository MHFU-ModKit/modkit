# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_map_edit.checks import floor_at, surface_ids
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.obj import read_obj
from mhp_formats.fu.stage import Tri, build_hits


def test_read_obj(tmp_path: Path):
    path = tmp_path / "a.obj"
    path.write_text(
        "# a quad with a seam\nv 0 0 0\nv 1 0 0\nv 1 0 1\nv 0 0 1\nvt 0 0\nvt 1 0\nvt 1 1\n"
        "vn 0 1 0\nf 1/1 2/2 3/3 4\nf -4/1 -2/3 -1/2\n"
    )
    obj = read_obj(path)
    assert obj.positions == [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1), (0, 0, 1)]
    assert obj.uvs == [(0, 0), (1, 0), (1, 1), (0, 0), (1, 0)]
    assert obj.triangles == [(0, 1, 2), (0, 2, 3), (0, 2, 4)]
    assert obj.corners()[0] == ((0, 0, 0), (1, 0, 0), (1, 0, 1))
    path.write_text("v 0 0 0\nf 1 2 3\n")
    with pytest.raises(ValueError):
        read_obj(path)
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n")
    assert read_obj(path).uvs is None


def test_floor_at():
    floor = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 0.0, 1000.0), (1000.0, 0.0, 0.0))
    deck = Tri.from_verts((0.0, 300.0, 0.0), (0.0, 300.0, 1000.0), (1000.0, 300.0, 0.0))
    wall = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 500.0, 0.0), (0.0, 0.0, 500.0))
    hits = build_hits([floor, deck, wall])
    assert floor_at(hits, 100, 100, 280) == pytest.approx(300)
    assert floor_at(hits, 100, 100, 20) == pytest.approx(0)
    assert floor_at(hits, 900, 900, 0) is None


def test_surface_ids(stage_file: StageFile):
    assert surface_ids(stage_file.stage) == {(0, 0): 2, (1, 1): 4}


def test_shipped_positions(stage_file: StageFile, bare: StageFile):
    pmo = stage_file.pmo(0)
    assert pmo is not None and list(stage_file.positions(0, 1)) == pmo.positions(1)
    assert stage_file.positions(0, 1) is stage_file.positions(0, 1)
    assert stage_file.positions(0, 9) == () and bare.positions(2, 0) == ()


def test_floor_at_edges_and_layers():
    wide = Tri.from_verts((0.0, 0.0, 0.0), (1000.0, 500.0, 0.0), (0.0, 100.0, 1000.0))
    turned = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 100.0, 1000.0), (1000.0, 500.0, 0.0))
    for tri in (wide, turned):
        hits = build_hits([tri])
        for x, z, height in [(200, 300, 130), (500, 0, 250), (500, 500, 300), (0, 500, 50)]:
            assert floor_at(hits, x, z, 0) == pytest.approx(height, abs=1e-2)
        assert floor_at(hits, 501, 500, 0) is None and floor_at(hits, 0, 1001, 0) is None
    ramp, deck = (
        build_hits([wide]),
        build_hits(
            [wide, Tri.from_verts((0.0, 300.0, 0.0), (0.0, 300.0, 1000.0), (1000.0, 300.0, 0.0))]
        ),
    )
    assert floor_at(ramp, 200, 300, 999) == pytest.approx(130, abs=1e-2)
    assert floor_at(deck, 200, 300, 200) == pytest.approx(130, abs=1e-2)
    assert floor_at(deck, 200, 300, 250) == pytest.approx(300, abs=1e-2)
    wall = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 500.0, 0.0), (0.0, 0.0, 500.0))
    assert floor_at(build_hits([wall]), 0, 100, 0) is None
    assert floor_at(build_hits([]), 0, 0, 0) is None


def test_obj_blank_and_negative(tmp_path: Path):
    path = tmp_path / "x.obj"
    path.write_text("\n   \nv 0 0 0\n\nv 1 0 0\nv 0 0 1\nvt 0 0\nf 3 2 1\n", encoding="utf-8")
    assert read_obj(path).triangles == [(0, 1, 2)] and read_obj(path).uvs is None
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 0 1\nf -1 -2 -3\n")
    assert read_obj(path).positions == [(0, 0, 1), (1, 0, 0), (0, 0, 0)]


def test_obj_refuses_bad_index(tmp_path: Path):
    path = tmp_path / "x.obj"
    for face, said in [
        ("f 0 1 2", "an OBJ face names element 0 of 3"),
        ("f 1 2 4", "an OBJ face names element 4 of 3"),
        ("f -4 1 2", "an OBJ face names element -4 of 3"),
    ]:
        path.write_text(f"v 0 0 0\nv 1 0 0\nv 0 0 1\n{face}\n")
        with pytest.raises(ValueError, match=f"^{said}$"):
            read_obj(path)
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 0 1\nvt 0 0\nf 1/2 2 3\n")
    with pytest.raises(ValueError, match="element 2 of 1"):
        read_obj(path)


def test_obj_is_utf8_and_forgiving(tmp_path: Path):
    path = tmp_path / "x.obj"
    path.write_bytes("o café\nv 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n".encode() + b"# \xff\xfe\n")
    assert read_obj(path).triangles == [(0, 1, 2)]
    path.write_bytes(b"v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n")
    assert read_obj(path).positions == [(0, 0, 0), (1, 0, 0), (0, 0, 1)]


def test_stage_file_lookups(stage_file: StageFile, bare: StageFile):
    assert stage_file.pmo(0) is not None and stage_file.pmo(2) is not None
    assert stage_file.pmo(1) is None and stage_file.pmo(len(stage_file.table)) is None
    assert stage_file.pmo(0) is not stage_file.pmo(0)  # a fresh decode each time
    assert bare.pmo(2) is None
    assert len(stage_file.positions(0, 0)) == 36 and stage_file.positions(0, 0)[0] == (0, 0, 0)
    assert stage_file.positions(0, -1) == () and stage_file.positions(0, 3) == ()
    assert stage_file.positions(1, 0) == () and bare.positions(2, 0) == ()
    assert len(stage_file.positions(0, 2)) == 12
    assert (
        stage_file.chunk_offset(0)
        == stage_file.table[5][0] + stage_file.stage.collision.table()[0][0]
    )
    with pytest.raises(IndexError, match="^st001 has no collision chunk 2$"):
        stage_file.chunk_offset(2)
    with pytest.raises(IndexError):
        stage_file.chunk_offset(-1)
    step = stage_file.tri_offset(1, 1) - stage_file.tri_offset(1, 0)
    assert step == 56 and stage_file.tri_offset(1, 0) > stage_file.chunk_offset(1)
    assert stage_file.sibling(1).data == stage_file.data
    with pytest.raises(ValueError, match="^st001 was not read from a game, so st002 is not$"):
        StageFile(1, stage_file.data).sibling(2)
