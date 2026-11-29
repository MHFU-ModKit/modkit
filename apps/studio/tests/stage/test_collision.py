# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from pathlib import Path

import numpy as np
import pytest
from mhfu_studio.stage import collision
from mhfu_studio.stage.file import StageFile
from mhp_formats.fu.stage import Collision, TriFlags, cell_map, cells_for_tri


def _complete(plan: collision.Plan) -> Collision:
    """The plan as a file, checked: every live triangle listed in each cell it overlaps."""
    coll = plan.collision()
    gone = set(plan.deleted)
    for chunk_index, hits in enumerate(coll.chunks):
        want = cell_map(hits.tris, hits.grid, hits.cell, hits.origin)
        for wanted, run in zip(want, hits.cells, strict=True):
            lost = [
                triangle
                for triangle in wanted - set(run)
                if (chunk_index, triangle) not in gone and not hits.tris[triangle].vertical()
            ]
            assert not lost
    return coll


def test_box_is_closed_and_outward():
    tris = collision.box_tris((0, 0, 0), (100, 200, 300), TriFlags(0, 4, 0), inflate=1)
    assert len(tris) == 12 and {triangle.flags.material for triangle in tris} == {4}
    centre = np.array((50.0, 100.0, 150.0))
    for triangle in tris:
        mid = np.mean(
            [triangle.first_vertex, triangle.second_vertex, triangle.third_vertex], axis=0
        )
        assert np.dot(mid - centre, triangle.normal) > 0
    low = np.min(
        [
            vertex
            for triangle in tris
            for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
        ],
        axis=0,
    )
    assert low.tolist() == [-1, -1, -1]


def test_flags():
    base = TriFlags(1, 3, 7)
    assert collision.flags_of({"flags": {"material": 10}}, base) == TriFlags(1, 10, 7)
    assert collision.flags_of({"flags": 0x10500}) == TriFlags(0, 5, 1)
    assert collision.flags_of({}) == TriFlags()


def test_move_relinks_the_cells_left_and_entered(stage_file: StageFile, assets: Path):
    operation = {"op": "move", "group": None, "box": [-1, -1, -1, 751, 1, 1001], "by": [600, 0, 0]}
    plan = collision.plan(stage_file, [operation], assets)
    assert sorted((chunk, triangle) for chunk, triangle, _ in plan.moved) == [(1, 0), (1, 1)]
    hits = plan.chunks[1]
    for _, triangle, tri in plan.moved:
        now = set(cells_for_tri(tri, hits.grid, hits.cell, hits.origin))
        for cell, run in enumerate(hits.cells):
            listed = collision.Ref(False, triangle) in plan.cells[1].get(
                cell, [collision.Ref(False, x) for x in run]
            )
            assert listed == (cell in now)
    _complete(plan)
    assert "2 triangles" in plan.log[0]


def test_a_relinked_cell_keeps_the_rest(stage_file: StageFile, assets: Path):
    operation = {"op": "move", "group": None, "box": [-1, -1, -1, 751, 1, 1001], "by": [600, 0, 0]}
    plan = collision.plan(stage_file, [operation], assets)
    moved = {triangle for _, triangle, _ in plan.moved}
    assert plan.cells[1]
    for cell, refs in plan.cells[1].items():
        lost = set(plan.chunks[1].cells[cell]) - {ref.number for ref in refs} - moved
        assert not lost


def test_collision_ops_compose(stage_file: StageFile, assets: Path):
    wall = [[1300, 0, 100], [1300, 900, 100], [1300, 0, 400]]
    ops = [
        {"op": "collision", "group": None, "chunk": None, "add": [wall]},
        {"op": "collision", "group": None, "chunk": 0, "tri": 2, "flags": {"material": 10}},
        {"op": "collision", "group": None, "chunk": 0, "tri": 0, "delete": True},
        {
            "op": "collision",
            "group": None,
            "chunk": 1,
            "tri": 3,
            "verts": [[0, 5, 0], [0, 5, 400], [400, 5, 0]],
        },
        {"op": "collision", "group": None, "solid_box": [100, 0, 100, 200, 300, 200]},
        {"op": "collision", "group": None, "chunk": 1, "tri": 4, "flags": {"surface": 2}},
        {"op": "collision", "group": None, "chunk": 1, "tri": 77, "delete": True},
    ]
    plan = collision.plan(stage_file, ops, assets)
    assert plan.added[0][0] == 0 and plan.added[0][1].flags.material == 10
    assert (0, 0) in plan.deleted and len(plan.added) == 13
    floor = [index for index, (chunk, _) in enumerate(plan.added) if chunk == 1]
    assert plan.added[floor[0]][1].flags.surface_id == 2
    assert [finding.code for finding in plan.findings] == ["no-triangle"]
    coll = _complete(plan)
    assert all(0 not in run for run in coll.chunks[0].cells)
    assert coll.chunks[1].tris[3].first_vertex == (0.0, 5.0, 0.0)


def test_solid_from_the_mesh_ops(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "pack", "group": 0, "obj": "slab.obj", "solid": True, "chunk": 1},
        {"op": "pack", "group": 0, "obj": "tetra.obj", "solid": "box"},
        {
            "op": "move",
            "group": 1,
            "vertices": [0, 5],
            "box": [1990, 0, 1990, 2110, 100, 2110],
            "by": [0, 0, 0],
            "solid": True,
        },
        {
            "op": "transform",
            "group": 1,
            "vertices": list(range(16)),
            "by": [-1500, 0, -1500],
            "solid": True,
            "inflate": 10,
        },
    ]
    plan = collision.plan(stage_file, ops, assets)
    assert [chunk for chunk, _ in plan.added[:2]] == [1, 1] and len(plan.added) == 2 + 12 + 4 + 12
    x_values = [
        vertex[0]
        for _, triangle in plan.added[-12:]
        for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
    ]
    assert (min(x_values), max(x_values)) == pytest.approx((490.0, 810.0), abs=0.2)
    _complete(plan)


def test_volumes_see_added_and_skip_deleted(stage_file: StageFile, assets: Path):
    wall = [[1300, 0, 100], [1300, 900, 100], [1300, 0, 400]]
    ops = [
        {"op": "collision", "group": None, "chunk": 0, "add": [wall]},
        {"op": "collision", "group": None, "chunk": 0, "tri": 0, "delete": True},
        {"op": "move", "group": None, "box": [1100, -1, 0, 1400, 901, 900], "by": [0, 10, 0]},
    ]
    plan = collision.plan(stage_file, ops, assets)
    assert [triangle for _, triangle, _ in plan.moved] == [1] and plan.added[0][1].first_vertex == (
        1300.0,
        10.0,
        100.0,
    )
    assert "2 triangles" in plan.log[-1]


def test_clear_unlinks_inside(stage_file: StageFile, assets: Path):
    operation = {"op": "clear", "group": 0, "solid": True, "box": [1100, -1, 200, 1300, 900, 800]}
    plan = collision.plan(stage_file, [operation], assets)
    assert sorted(plan.deleted) == [(0, 0), (0, 1)]
    assert all(not refs for refs in plan.cells[0].values())
    assert collision.plan(stage_file, [{**operation, "solid": False}], assets).empty


def test_serialise(stage_file: StageFile, assets: Path):
    ops = [{"op": "collision", "group": None, "add": [[[0, 0, 0], [0, 0, 9], [9, 0, 0]]]}]
    data = json.loads(json.dumps(collision.serialise(collision.plan(stage_file, ops, assets))))
    assert data["added"][0]["chunk"] == 1 and data["moved"] == []
    assert [1, 0] in data["cells"]["1"]["0"]


def test_no_collision(bare: StageFile, assets: Path):
    stage = bare.stage
    stage.collision = None
    stage_file = StageFile(1, stage.to_bytes())
    plan = collision.plan(
        stage_file, [{"op": "collision", "tri": 0, "flags": {"material": 9}}], assets
    )
    assert plan.empty and plan.findings[0].code == "no-collision"
