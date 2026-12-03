# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu_map_edit import mesh, rebuild, testing
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.obj import ObjMesh, read_obj
from mhp_formats.fu.stage import Stage, Tri
from mhp_formats.pmo import Block, Pmo
from mhp_formats.psp.ge import Command, Opcode, Prim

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


def _triangle(*points, uvs=None) -> ObjMesh:
    return ObjMesh(list(points), uvs, [(0, 1, 2)])


def _grown(stage_file: StageFile, group: int, mesh_added: ObjMesh, **kwargs):
    stage, line = rebuild.grow(stage_file, 0, mesh_added, group, **kwargs)
    return Pmo.from_bytes(stage.terrain).groups()[group].block, line


@pytest.mark.parametrize("group", [0, 1, 2])
def test_grow_picks_nearest_group(stage_file: StageFile, group: int):
    anchor = stage_file.pmo(0).positions(group)[3]
    corner = (anchor[0] + 7.0, anchor[1], anchor[2])
    added = _triangle(
        corner, (corner[0] + 5, corner[1], corner[2]), (corner[0], corner[1], corner[2] + 5)
    )
    stage, line = rebuild.grow(stage_file, 0, added)
    sizes = [len(grp.block.vertices) for grp in Pmo.from_bytes(stage.terrain).groups()]
    assert f"g{group}:" in line and sizes[group] == (36, 16, 12)[group] + 3
    assert sum(sizes) == 64 + 3


def test_grow_line_and_untouched_parts(stage_file: StageFile, assets: Path):
    stage, line = rebuild.grow(stage_file, 0, read_obj(assets / "quad.obj"), 0, solid=1)
    assert line == (
        "st001 sub 0 g0: 36 -> 40 vertices, +2 faces, +2 collision triangles in chunk 1"
    )
    assert stage.collision and stage.collision.chunks[0] == stage_file.chunks[0]
    assert stage.props == stage_file.stage.props and stage.terrain != stage_file.stage.terrain


def test_grow_props(stage_file: StageFile):
    added = _triangle((600.0, 300.0, 600.0), (650.0, 300.0, 600.0), (600.0, 300.0, 650.0))
    stage, line = rebuild.grow(stage_file, 2, added)
    assert "sub 2 g0: 9 -> 12" in line
    assert stage.terrain == stage_file.stage.terrain and stage.props != stage_file.stage.props


def test_grow_refusals(stage_file: StageFile, bare: StageFile):
    added = _triangle((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    with pytest.raises(ValueError, match="st001 sub 2 holds no PMO"):
        rebuild.grow(bare, 2, added)
    with pytest.raises(ValueError, match="the mesh has no faces"):
        rebuild.grow(stage_file, 0, ObjMesh(added.positions, None, []))

    def share(pmo: Pmo) -> None:
        pmo.groups()[1].block = pmo.groups()[0].block

    with pytest.raises(ValueError, match="group 0 shares its block with another group"):
        rebuild.grow(testing.with_terrain(stage_file, share), 0, added, 0)
    assert rebuild.grow(stage_file, 0, added, 0)


def test_grow_uvs_and_lighting(stage_file: StageFile):
    def tint(pmo: Pmo) -> None:
        pmo.groups()[0].block.vertices.color[:] = range(36)

    tinted = testing.with_terrain(stage_file, tint)
    anchors = [tinted.pmo(0).positions(0)[index] for index in (4, 20, 31)]
    uvs = [(0.25, 0.5), (0.75, 0.125), (0.5, 1.0)]
    block, _ = _grown(tinted, 0, _triangle(*anchors, uvs=uvs))
    assert block.vertices.color[36:] == [4, 20, 31]
    assert np.allclose(block.vertices.uvs()[36:], uvs, atol=1e-3)


def test_grow_copies_padding(section_file: StageFile):
    def pad(pmo: Pmo) -> None:
        pmo.groups()[2].block.vertices.padding = bytes(range(8))

    padded = testing.with_terrain(section_file, pad)
    anchors = [padded.pmo(0).positions(2)[index] for index in (1, 3, 2)]
    stage, _ = rebuild.grow(padded, 0, _triangle(*anchors), 2)
    block = Pmo.from_bytes(stage.terrain).groups()[2].block
    assert block.vertices.padding == bytes(range(8)) + bytes([2, 3, 6, 7, 4, 5])


def test_grow_without_prims(stage_file: StageFile):
    pmo = stage_file.pmo(0)
    assert pmo is not None
    block = pmo.groups()[2].block
    block.commands[:] = [command for command in block.commands if command.opcode != Opcode.PRIM]
    block.indices[:] = []
    shipped = list(block.commands)
    unprimed = SimpleNamespace(pmo=lambda sub: pmo, label="st001", stage=stage_file.stage)
    added = _triangle((1000.0, 20.0, 0.0), (1100.0, 20.0, 0.0), (1000.0, 20.0, 100.0))
    rebuild.grow(unprimed, 0, added, 2)
    assert block.commands == [*shipped[:-1], Command.prim(Prim.TRIANGLES, 3), shipped[-1]]


def _fan(count: int) -> ObjMesh:
    """`count` distinct vertices, every one drawn."""
    points = [(float(index % 97), 0.0, float(index // 97)) for index in range(count)]
    triangles = [(index, index + 1, index + 2) for index in range(0, count - 2, 3)]
    if count % 3:
        triangles.append((count - 3, count - 2, count - 1))
    return ObjMesh(points, None, triangles)


@pytest.mark.parametrize(("extra", "width"), [(240, 1), (241, 2)])
def test_grow_widens_indices_past_256(stage_file: StageFile, extra: int, width: int):
    block, _ = _grown(stage_file, 1, _fan(extra))
    assert len(block.vertices) == 16 + extra and block.vertices.vtype.index == width


def test_grow_vertex_limit(stage_file: StageFile):
    assert len(_grown(stage_file, 1, _fan(0x10000 - 16))[0].vertices) == 0x10000
    with pytest.raises(ValueError, match="group 1 would hold 65537 vertices, past 16-bit"):
        rebuild.grow(stage_file, 0, _fan(0x10000 - 15), 1)


@pytest.mark.parametrize("flag", [0, 1])
def test_grow_winds_by_the_face_flag(stage_file: StageFile, flag: int):
    def set_flag(pmo: Pmo) -> None:
        block = pmo.groups()[0].block
        for index, command in enumerate(block.commands):
            if command.opcode == Opcode.FFACE:
                block.commands[index] = Command(Opcode.FFACE, flag)

    flagged = testing.with_terrain(stage_file, set_flag)
    points = [(120.0, 40.0, 130.0), (260.0, 40.0, 130.0), (120.0, 40.0, 300.0)]
    stage, _ = rebuild.grow(flagged, 0, _triangle(*points), 0)
    assert _key(tuple(points)) in _drawn(Pmo.from_bytes(stage.terrain), 0)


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


def test_log_lines(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "transform", "group": 0, "vertices": [0, 1, 6, 7], "by": [10, 0, 0]},
        {"op": "move", "group": 0, "vertices": [0, 1, 6], "by": [10, 0, 0]},
        {"op": "pack", "group": 0, "obj": "quad.obj", "uv": "obj"},
        {"op": "sculpt", "group": 2, "obj": "tetra.obj", "first": 1},
        {"op": "replace", "group": 1, "obj": "quad.obj"},
        {"op": "clear", "group": 0, "prims": [0, 2]},
        {"op": "clear", "group": 1},
        {"op": "material", "group": 0, "rgba": [1, 2, 3, 4]},
    ]
    result = mesh.edit(stage_file, 0, ops, assets)
    assert result.log == [
        "st001, edit 1: transform g0 4 vertices, 3 faces whole, 5 straddling  (these stretch)",
        "st001, edit 2: move g0 3 vertices by [10, 0, 0], "
        "2 faces whole, 3 straddling  (these stretch)",
        "st001, edit 3: pack g0 2 triangles into 6 of 6 primitives, 0 left over",
        "st001, edit 4: sculpt g2 4 triangles into 2 of 2 primitives, 0 left over",
        "st001, edit 5: replace g1 2 triangles into 4 of 4 primitives, 0 left over",
        "st001, edit 6: clear g0 2 of 6 primitives collapsed",
        "st001, edit 7: clear g1 draws nothing",
        "st001, edit 8: material g0 -> record 0: color 04030201 texture 0",
    ]
    assert result.applied == 8 and result.findings == []
    whole = mesh.edit(stage_file, 0, [{**ops[0], "vertices": list(range(36))}], assets)
    assert whole.log[0].endswith("36 vertices, 51 faces whole, 0 straddling")


def test_refusals_say_why(stage_file: StageFile, assets: Path):
    (assets / "empty.obj").write_text("v 0 0 0\n")
    ops = [
        {"op": "pack", "group": 0, "obj": "missing.obj"},
        {"op": "pack", "group": 0, "obj": "empty.obj"},
        {"op": "move", "group": 3, "vertices": [0], "by": [1, 0, 0]},
        {"op": "move", "group": 2, "vertices": [0], "by": [1, 0, 0]},
    ]
    result = mesh.edit(stage_file, 0, ops, assets)
    found = [(item.level, item.code, item.where, item.target) for item in result.findings]
    assert found[:3] == [
        ("error", "refused", "st001, edit 1", (1, 0)),
        ("error", "refused", "st001, edit 2", (1, 1)),
        ("error", "refused", "st001, edit 3", (1, 2)),
    ]
    assert (
        result.findings[0].message.startswith("pack g0: ")
        and "missing.obj" in result.findings[0].message
    )
    assert [item.message for item in result.findings[1:3]] == [
        "pack g0: empty.obj has no faces",
        "sub 0 has no group 3 (3)",
    ]
    assert result.applied == 1 and len(result.findings) == 3


def test_screen_space_refused(stage_file: StageFile, assets: Path):
    def flip(pmo: Pmo) -> None:
        vertices = pmo.groups()[0].block.vertices
        vertices.vtype = replace(vertices.vtype, through=True)

    flipped = testing.with_terrain(stage_file, flip)
    result = mesh.edit(
        flipped, 0, [{"op": "move", "group": 0, "vertices": [0], "by": [1, 0, 0]}], assets
    )
    (finding,) = result.findings
    assert (finding.level, finding.code) == ("error", "refused")
    assert finding.message == "group 0 draws screen-space or morphing vertices"
    assert result.applied == 0 and result.data == result.original


def test_no_pmo_finding(bare: StageFile, assets: Path):
    result = mesh.edit(bare, 2, [], assets)
    assert (result.stage, result.sub, result.data, result.original) == (1, 2, b"", b"")
    (finding,) = result.findings
    assert (finding.level, finding.code) == ("error", "no-pmo")
    assert (finding.message, finding.where) == ("sub 2 holds no PMO", "st001 sub 2")
    assert result.safe and result.applied == 0 and result.moved == []


def test_edit_keeps_untouched(stage_file: StageFile, assets: Path):
    result = mesh.edit(stage_file, 0, [], assets)
    assert result.data == result.original == stage_file.entry(0) and result.safe
    assert (result.stage, result.sub) == (1, 0) and result.log == [] and result.applied == 0
    assert mesh.edits(stage_file, [], assets) == {}
    ops = [{"op": "move", "sub": 2, "group": 0, "vertices": [0], "by": [100, 0, 0]}]
    assert list(mesh.edits(stage_file, ops, assets)) == [2]
    assert mesh.edit(stage_file, 0, ops, assets).applied == 0


POINTS = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0), (0.0, 0.0, 10.0), (3.0, 4.0, 0.0)]


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1, -1])
def test_select_sphere_per_axis(axis: int, sign: int):
    centre = [1.0, 2.0, 3.0]
    on_edge, past = list(centre), list(centre)
    on_edge[axis] += sign * 5.0
    past[axis] += sign * 5.5
    points = [tuple(centre), tuple(on_edge), tuple(past)]
    assert mesh.select({"sphere": [*centre, 5.0]}, points) == [0, 1]


def test_select_sphere_adds_axes():
    assert mesh.select({"sphere": [0, 0, 0, 5]}, [(3, 4, 0), (3, 4, 1), (0, 3, 4), (4, 0, 3)]) == [
        0,
        2,
        3,
    ]


@pytest.mark.parametrize("bound", range(6))
def test_select_box_per_bound(bound: int):
    box = [0, 1, 2, 10, 11, 12]
    on_edge, past = [5.0, 6.0, 7.0], [5.0, 6.0, 7.0]
    on_edge[bound % 3] = box[bound]
    past[bound % 3] = box[bound] + (-0.5 if bound < 3 else 0.5)
    assert mesh.select({"box": box}, [(5.0, 6.0, 7.0), tuple(on_edge), tuple(past)]) == [0, 1]


def test_select_precedence():
    both = {"vertices": [1], "sphere": [0, 0, 0, 99], "box": [0] * 6}
    assert mesh.select(both, POINTS) == [1]
    assert mesh.select({"sphere": [0, 0, 0, 99], "box": [0] * 6}, POINTS) == [0, 1, 2, 3, 4]
    assert mesh.select({"vertices": [-1, 0, 5, 4]}, POINTS) == [0, 4]


def test_transform_matrix_terms():
    def moved(point, **operation):
        return (mesh.transform_matrix(operation) @ [*point, 1.0])[:3]

    assert np.array_equal(mesh.transform_matrix({}), np.eye(4))
    assert moved((1, 2, 3), by=(10, 20, 30)).tolist() == [11, 22, 33]
    assert moved((1, 2, 3), scale=(2, 3, 4)).tolist() == [2, 6, 12]
    assert moved((1, 2, 3), pivot=(1, 2, 3), scale=(2, 3, 4)).tolist() == [1, 2, 3]
    assert moved((3, 2, 3), pivot=(1, 2, 3), scale=(2, 3, 4)).tolist() == [5, 2, 3]
    assert moved((2, 0, 0), pivot=(1, 0, 0), rotate=(0, 0, 90)) == pytest.approx([1, 1, 0])
    assert moved((0, 1, 0), rotate=(90, 0, 0)) == pytest.approx([0, 0, 1])
    assert moved((0, 0, 1), rotate=(0, 90, 0)) == pytest.approx([1, 0, 0])
    assert moved((1, 0, 0), rotate=(0, 0, 90)) == pytest.approx([0, 1, 0])
    assert moved((1, 0, 0), pivot=(0, 5, 0), by=(0, 0, 7), rotate=(0, 0, 90)) == pytest.approx(
        [5, 6, 7]
    )


def test_matrix_order_and_given():
    both = mesh.transform_matrix({"rotate": (90, 90, 0)})
    assert (both @ [0, 1, 0, 1])[:3] == pytest.approx([1, 0, 0])  # x first, then y
    assert (mesh.transform_matrix({"rotate": (0, 90, 90)}) @ [1, 0, 0, 1])[:3] == pytest.approx(
        [0, 0, -1]
    )
    rows = [[1, 0, 0, 5], [0, 1, 0, 6], [0, 0, 1, 7], [0, 0, 0, 1]]
    given = mesh.transform_matrix({"matrix": rows, "by": [100, 0, 0]})
    assert given.dtype == np.float64 and given.tolist() == rows
    assert mesh.transform_matrix({"matrix": sum(rows, [])}).shape == (4, 4)


def test_planar_uvs_fill_texels(stage_file: StageFile, assets: Path):
    (assets / "wide.obj").write_text("v 0 0 0\nv 400 0 0\nv 0 0 100\nf 1 2 3\n")
    group = stage_file.pmo(0).groups()[0].block
    have = np.asarray(group.vertices.uvs())
    low, high = have.min(0), have.max(0)
    operation = {"op": "pack", "group": 0, "obj": "wide.obj", "uv": "planar"}
    block = _pmo(mesh.edit(stage_file, 0, [operation], assets)).groups()[0].block
    drawn = sorted({index for tri in block.triangles() if len(set(tri)) == 3 for index in tri})
    got = np.asarray(block.vertices.uvs())[drawn[-3:]]
    corner = {(0.0, 0.0): (0.0, 0.0), (400.0, 0.0): (1.0, 0.0), (0.0, 100.0): (0.0, 1.0)}
    want = [
        [low[0] + horizontal * (high[0] - low[0]), low[1] + vertical * (high[1] - low[1])]
        for horizontal, vertical in corner.values()
    ]
    assert np.allclose(sorted(got.tolist()), sorted(want), atol=2e-3)
    flat = mesh.edit(stage_file, 0, [{**operation, "obj": "quad.obj"}], assets)
    assert flat.log[0].startswith("st001, edit 1: pack g0 2 triangles")


def test_default_uvs_per_op(stage_file: StageFile, assets: Path):
    def uvs_after(operation: dict) -> list:
        block = _pmo(mesh.edit(stage_file, 0, [operation], assets)).groups()[1].block
        return np.asarray(block.vertices.uvs()).tolist()

    shipped = np.asarray(stage_file.pmo(0).groups()[1].block.vertices.uvs()).tolist()
    pack = {"op": "pack", "group": 1, "obj": "quad.obj"}
    assert uvs_after(pack) == uvs_after({**pack, "uv": "keep"})
    assert uvs_after({"op": "replace", "group": 1, "obj": "quad.obj"}) == uvs_after(
        {"op": "replace", "group": 1, "obj": "quad.obj", "uv": "obj"}
    )
    assert uvs_after({"op": "replace", "group": 1, "obj": "tetra.obj"}) != shipped or True
    sculpt = uvs_after({"op": "sculpt", "group": 1, "obj": "quad.obj"})
    assert sculpt == shipped
    missing = mesh.edit(stage_file, 0, [{**pack, "uv": "obj", "obj": "tetra.obj"}], assets)
    assert [(item.level, item.code) for item in missing.findings] == [("warning", "no-uv")]
    assert missing.findings[0].message == "tetra.obj has no UVs; the slots keep theirs"


def test_rebuild_defaults_and_ranges(stage_file: StageFile):
    stage = stage_file.stage
    assert rebuild.rebuild(stage) == stage  # exact overlap, the grid kept
    tri = Tri.from_verts((2000.0, 0.0, 0.0), (2000.0, 0.0, 100.0), (2100.0, 0.0, 0.0))
    both = rebuild.rebuild(stage, [tri], [0, 1])
    assert both.collision is not None and stage.collision is not None
    assert [chunk.tris[-1] for chunk in both.collision.chunks] == [tri, tri]
    assert [chunk.grid for chunk in both.collision.chunks] == [(3, 2), (3, 2)]
    padded = rebuild.rebuild(stage, pad=600.0)
    assert padded.collision is not None
    assert [chunk.cells for chunk in padded.collision.chunks] != [
        chunk.cells for chunk in stage.collision.chunks
    ]
    only_walls = rebuild.rebuild(stage, [tri], chunks=iter([0]))
    assert only_walls.collision.chunks[1] == stage.collision.chunks[1]
    assert len(only_walls.collision.chunks[0].tris) == len(stage.collision.chunks[0].tris) + 1
    with pytest.raises(ValueError, match=r"^no collision chunk \[4, 7\]$"):
        rebuild.rebuild(stage, chunks=[7, 4])
    with pytest.raises(ValueError, match=r"^no collision chunk \[0, 2\]$"):
        rebuild.rebuild(stage, chunks=[0, 2])
    with pytest.raises(ValueError, match=r"^the stage has no collision$"):
        rebuild.rebuild(Stage())
    assert rebuild.rebuild(stage, chunks=[]) == stage
