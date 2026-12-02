# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
from pathlib import Path

import numpy as np
import pytest
from mhfu_map_edit import mesh, rebuild
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.obj import read_obj
from mhp_formats.fu.stage import Stage, Tri
from mhp_formats.pmo import Block, Pmo
from mhp_formats.psp.ge import Opcode

QUANTUM = 4000.0 / 32768
"""One position step of the synthetic stage."""


def _pmo(mesh_edit: mesh.MeshEdit) -> Pmo:
    return Pmo.from_bytes(mesh_edit.data)


def _key(tri: tuple) -> tuple:
    """A triangle of points, rotated to start at its least corner: winding kept."""
    first = tri.index(min(tri))
    return tuple(
        tuple(round(coordinate) for coordinate in point) for point in (*tri[first:], *tri[:first])
    )


def _drawn(pmo: Pmo, group: int) -> set[tuple]:
    pos = pmo.positions(group)
    tris = [tuple(pos[index] for index in triangle) for triangle in pmo.triangles(group)]
    return {_key(triangle) for triangle in tris if len(set(triangle)) == 3}


def _source(path: Path) -> set[tuple]:
    obj = read_obj(path)
    return {_key(corner) for corner in obj.corners()}


def test_transform_composes(stage_file: StageFile, assets: Path):
    before = stage_file.pmo(0).positions(0)
    ops = [
        {"op": "transform", "group": 0, "vertices": [0, 1, 6], "by": [10, 0, 0]},
        {"op": "transform", "group": 0, "vertices": [0, 1, 6], "by": [0.03, 20, 0]},
        {
            "op": "move",
            "group": 0,
            "sphere": [before[0][0] + 10, 20, before[0][2], 1],
            "by": [0, 0, -5],
        },
    ]
    mesh_edit = mesh.edit(stage_file, 0, ops, assets)
    assert (
        mesh_edit.safe and mesh_edit.applied == 3 and len(mesh_edit.data) == len(mesh_edit.original)
    )
    after = _pmo(mesh_edit).positions(0)
    for index in (0, 1, 6):
        want = np.add(before[index], (10.03, 20, -5 if index == 0 else 0))
        assert np.abs(np.subtract(after[index], want)).max() <= QUANTUM
    assert [after[index] for index in range(36) if index not in (0, 1, 6)] == [
        before[index] for index in range(36) if index not in (0, 1, 6)
    ]
    assert "0 straddling" not in mesh_edit.log[0] and "straddling" in mesh_edit.log[0]


def test_transform_matrix():
    operation = {"pivot": [100, 0, 0], "rotate": [0, 90, 0], "scale": [2, 2, 2], "by": [0, 5, 0]}
    matrix = mesh.transform_matrix(operation)
    moved_point = matrix @ [200, 0, 0, 1]
    assert np.allclose(moved_point[:3], [100, 5, -200])
    assert np.array_equal(mesh.transform_matrix({"matrix": matrix.tolist()}), matrix)
    flat = {"matrix": [value for row in matrix.tolist() for value in row]}
    assert np.array_equal(mesh.transform_matrix(flat), matrix)


def test_select():
    pts = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 50.0, 0.0)]
    assert mesh.select({"vertices": [2, 0, 9]}, pts) == [2, 0]
    assert mesh.select({"sphere": [0, 0, 0, 10]}, pts) == [0, 1]
    assert mesh.select({"box": [-1, -1, -1, 1, 60, 1]}, pts) == [0, 2]
    assert mesh.select({}, pts) == []


def test_pack_keeps_winding(stage_file: StageFile, assets: Path):
    mesh_edit = mesh.edit(stage_file, 0, [{"op": "pack", "group": 0, "obj": "tetra.obj"}], assets)
    assert mesh_edit.safe and not mesh_edit.findings
    assert _drawn(_pmo(mesh_edit), 0) == _source(assets / "tetra.obj")
    # the last primitive draws under FFACE 1: the second loose triangle lands there, wound right
    last = len(stage_file.pmo(0).groups()[0].block.spans()) - 1
    operation = {"op": "pack", "group": 0, "obj": "pair.obj", "prims": [0, last]}
    mesh_edit = mesh.edit(stage_file, 0, [operation], assets)
    assert not mesh_edit.findings and _drawn(_pmo(mesh_edit), 0) >= _source(assets / "pair.obj")


def test_pack_options(stage_file: StageFile, assets: Path):
    operation = {"op": "pack", "group": 0, "obj": "quad.obj", "uv": "obj", "colour": [8, 16, 24]}
    pmo = _pmo(mesh.edit(stage_file, 0, [operation], assets))
    block = pmo.groups()[0].block
    used = sorted(
        {index for triangle in pmo.triangles(0) if len(set(triangle)) == 3 for index in triangle}
    )
    assert {tuple(block.vertices.uvs()[index]) for index in used} == {
        (0, 0),
        (1, 0),
        (1, 1),
        (0, 1),
    }
    assert {block.vertices.colors()[index][:3] for index in used} == {(8, 16, 24)}
    planar = (
        _pmo(mesh.edit(stage_file, 0, [{**operation, "uv": "planar"}], assets)).groups()[0].block
    )
    box = stage_file.pmo(0).groups()[0].block.vertices.uvs()
    low, high = np.min(box, axis=0), np.max(box, axis=0)
    assert all(
        (low <= uv_pair).all() and (uv_pair <= high).all()
        for uv_pair in np.asarray(planar.vertices.uvs())
    )
    kept = _pmo(mesh.edit(stage_file, 0, [{**operation, "uv": "keep"}], assets)).groups()[0].block
    vertex_count = len(kept.vertices)  # a reader sizes the buffer by the highest index drawn
    assert (
        kept.vertices.texture == stage_file.pmo(0).groups()[0].block.vertices.texture[:vertex_count]
    )


def test_sculpt_writes_positions_only(stage_file: StageFile, assets: Path):
    shipped = stage_file.pmo(0).groups()[2].block
    mesh_edit = mesh.edit(stage_file, 0, [{"op": "sculpt", "group": 2, "obj": "tetra.obj"}], assets)
    block = _pmo(mesh_edit).groups()[2].block
    assert block.indices == shipped.indices and block.commands == shipped.commands
    assert not mesh_edit.findings and _drawn(_pmo(mesh_edit), 2) == _source(assets / "tetra.obj")
    mesh_edit = mesh.edit(
        stage_file, 0, [{"op": "sculpt", "group": 2, "obj": "tetra.obj", "first": 2}], assets
    )
    assert [finding.code for finding in mesh_edit.findings] == ["did-not-fit"]
    assert _pmo(mesh_edit).positions(2)[:8] == stage_file.pmo(0).positions(2)[:8]


def test_sculpt_bends_nothing(stage_file: StageFile, assets: Path):
    # every strip of the grid shares a row with the next and the first is not chosen: nothing
    # can take a triangle, and nothing is written
    mesh_edit = mesh.edit(
        stage_file, 0, [{"op": "sculpt", "group": 0, "obj": "tetra.obj", "first": 1}], assets
    )
    assert [finding.code for finding in mesh_edit.findings] == [
        "did-not-fit"
    ] and mesh_edit.data == mesh_edit.original


def test_replace(stage_file: StageFile, assets: Path):
    mesh_edit = mesh.edit(stage_file, 0, [{"op": "replace", "group": 1, "obj": "quad.obj"}], assets)
    assert _drawn(_pmo(mesh_edit), 1) == _source(assets / "quad.obj")
    assert "0 left over" in mesh_edit.log[0]


def test_clear(stage_file: StageFile, assets: Path):
    mesh_edit = mesh.edit(
        stage_file,
        0,
        [{"op": "clear", "group": 1}, {"op": "clear", "group": 0, "prims": [0, 2]}],
        assets,
    )
    pmo = _pmo(mesh_edit)
    assert all(len(set(triangle)) == 1 for triangle in pmo.triangles(1)) or pmo.triangles(1) == []
    spans = stage_file.pmo(0).groups()[0].block.spans()
    gone = sum(spans[group][1] - 2 for group in (0, 2))
    drawn = [len(set(triangle)) == 3 for triangle in pmo.triangles(0)]
    assert sum(drawn) == len(drawn) - gone and mesh_edit.safe


def test_material(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "material", "group": 1, "rgba": [1, 2, 3, 4], "ambient": [5, 6, 7, 8]},
        {"op": "material", "group": 0, "mat": 1, "texture": 0},
        {"op": "material", "group": 0, "mat": 5, "texture": 0},
    ]
    mesh_edit = mesh.edit(stage_file, 0, ops, assets)
    mat = _pmo(mesh_edit).material(1)
    assert mat is not None and (mat.color, mat.shadow, mat.texture) == (67305985, 134678021, 0)
    assert [(finding.code, finding.target) for finding in mesh_edit.findings] == [
        ("refused", (1, 2))
    ]
    assert mesh_edit.applied == 2 and mesh_edit.safe


def test_refusals_leave_the_rest(stage_file: StageFile, bare: StageFile, assets: Path):
    ops = [
        {"op": "transform", "group": 9, "vertices": [0], "by": [1, 0, 0]},
        {"op": "pack", "group": 0, "obj": "missing.obj"},
        {"op": "move", "group": 0, "vertices": [0], "by": [100, 0, 0]},
        {"op": "move", "sub": 2, "group": 0, "vertices": [0], "by": [100, 0, 0]},
        {"op": "texture", "slot": 0, "rgb": [1, 2, 3]},
    ]
    mesh_edit = mesh.edit(stage_file, 0, ops, assets)
    assert [finding.code for finding in mesh_edit.findings] == [
        "refused",
        "refused",
    ] and mesh_edit.applied == 1
    assert set(mesh.edits(stage_file, ops, assets)) == {0, 2}
    assert mesh.edit(bare, 2, ops, assets).findings[0].code == "no-pmo"


def test_diff_runs():
    old = bytes(16)
    new = bytearray(old)
    new[2:4] = b"ab"
    new[6] = 1
    new[15] = 1
    assert mesh.diff_runs(bytes(new), old) == [(2, 2), (6, 1), (15, 1)]
    assert mesh.diff_runs(bytes(new), old, gap=2) == [(2, 5), (15, 1)]
    with pytest.raises(ValueError):
        mesh.diff_runs(b"a", b"")


def test_budget(stage_file: StageFile, bare: StageFile):
    rows = mesh.budget(stage_file, 0)
    assert [row[0] for row in rows] == [0, 1, 2]
    assert rows[1] == (1, 4, 27, 19, 16)
    assert mesh.budget(bare, 2) == []


def test_remesh(stage_file: StageFile):
    pos = stage_file.pmo(0).positions(1)
    mesh_edit = mesh.remesh(stage_file, 0, {1: [(x, y + 100, z) for x, y, z in pos]})
    assert mesh_edit.safe and np.allclose(
        _pmo(mesh_edit).positions(1), np.add(pos, (0, 100, 0)), atol=QUANTUM
    )
    with pytest.raises(ValueError):
        mesh.remesh(stage_file, 0, {1: pos[:3]})


def test_grow(stage_file: StageFile, assets: Path):
    quad = read_obj(assets / "quad.obj")
    stage, line = rebuild.grow(stage_file, 0, quad, solid=1)
    pmo = Pmo.from_bytes(stage.terrain)
    assert len(pmo.groups()[0].block.vertices) == 36 + 4 and "g0" in line
    assert _source(assets / "quad.obj") <= _drawn(pmo, 0)
    block = pmo.groups()[0].block
    prims = [index for index, command in enumerate(block.commands) if command.opcode == Opcode.PRIM]
    assert (
        prims[-1]
        < [
            index
            for index, command in enumerate(block.commands)
            if command.opcode == Opcode.OFFSETADDR
        ][0]
    )
    assert stage.collision and len(stage.collision.chunks[1].tris) == 4 + 2
    assert stage.collision.chunks[1].grid_check().missing == 0
    assert Stage.from_bytes(stage.to_bytes()) == stage


def test_grow_promotes_indices(stage_file: StageFile, tmp_path: Path):
    vertex_count = 300
    lines = [f"v {10 * index} 0 {index % 7}" for index in range(vertex_count)]
    lines += [f"f {index + 1} {index + 2} {index + 3}" for index in range(vertex_count - 2)]
    (tmp_path / "strip.obj").write_text("\n".join(lines))
    stage, _ = rebuild.grow(stage_file, 0, read_obj(tmp_path / "strip.obj"), group=1)
    block: Block = Pmo.from_bytes(stage.terrain).groups()[1].block
    assert block.vertices.vtype.index == 2 and len(block.vertices) == 16 + vertex_count


def test_rebuild(stage_file: StageFile):
    far = Tri.from_verts((2000.0, 0.0, 0.0), (2000.0, 0.0, 100.0), (2100.0, 0.0, 0.0))
    stage = rebuild.rebuild(stage_file.stage, [far], chunks=[1], refit=True)
    assert stage.collision and stage.collision.chunks[0] == stage_file.chunks[0]
    assert stage.collision.chunks[1].grid == (5, 2) and stage.collision.chunks[1].tris[-1] == far
    with pytest.raises(ValueError):
        rebuild.rebuild(stage_file.stage, chunks=[4])
    assert math.isclose(stage.verify().frac, 1.0)


def test_pack_range_is_prims(stage_file: StageFile, assets: Path):
    last = len(stage_file.pmo(0).groups()[0].block.spans()) - 1
    assert last >= 1

    def packed(**selection) -> bytes:
        operation = {"op": "pack", "group": 0, "obj": "pair.obj", **selection}
        return mesh.edit(stage_file, 0, [operation], assets).data

    assert packed(first=last, count=1) == packed(prims=[last])
    assert packed(first=0, count=1) == packed(prims=[0])
    assert packed(count=1) == packed(prims=[0])
    assert packed(first=last) == packed(prims=[last])
    assert packed(first=0, count=last + 1) == packed(prims=list(range(last + 1)))
    assert packed(first=last, count=99) == packed(prims=[last])
    assert packed(first=0, count=1) != packed(first=last, count=1)


def test_planar_pack_uvs(stage_file: StageFile, assets: Path):
    operation = {"op": "pack", "group": 0, "obj": "quad.obj", "uv": "planar"}
    pmo = _pmo(mesh.edit(stage_file, 0, [operation], assets))
    block = pmo.groups()[0].block
    shipped = np.asarray(stage_file.pmo(0).groups()[0].block.vertices.uvs())
    low, high = shipped.min(0), shipped.max(0)
    used = sorted(
        {index for triangle in pmo.triangles(0) if len(set(triangle)) == 3 for index in triangle}
    )
    got = {tuple(np.round(block.vertices.uvs()[index], 2)) for index in used}
    # the quad lies flat: its x runs along u and its z along v, corner to corner
    want = {
        (low[0], low[1]),
        (high[0], low[1]),
        (high[0], high[1]),
        (low[0], high[1]),
    }
    tolerance = 0.02 * float(np.abs(high - low).max())
    assert len(got) == 4
    assert all(any(np.allclose(pair, corner, atol=tolerance) for corner in want) for pair in got)
    assert all(any(np.allclose(pair, corner, atol=tolerance) for pair in got) for corner in want)


def test_obj_without_uvs_warns(stage_file: StageFile, assets: Path):
    operation = {"op": "pack", "group": 0, "obj": "tetra.obj", "uv": "obj"}
    mesh_edit = mesh.edit(stage_file, 0, [operation], assets)
    assert [(item.level, item.code, item.message) for item in mesh_edit.findings] == [
        ("warning", "no-uv", "tetra.obj has no UVs; the slots keep theirs")
    ]
    kept = mesh.edit(stage_file, 0, [{**operation, "uv": "keep"}], assets)
    assert kept.data == mesh_edit.data and not kept.findings
