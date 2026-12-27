# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from mhfu_map_edit import collision
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.live import collision_summary
from mhfu_map_edit.testing import small_stage_file, write_extraction
from mhp_formats.fu.stage import Collision, Stage, Tri, TriFlags, cell_map, cells_for_tri


def box_walls(surface: int = 0) -> list[Tri]:
    """The four sides of a box."""
    box = collision.box_tris((1200, 0, 300), (1400, 800, 700), TriFlags(surface, 0, 0))
    return [tri for tri in box if tri.normal[1] == 0]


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


def test_a_surface_edit_keeps_the_shipped_plane(stage_file: StageFile, assets: Path):
    """Retail planes round differently from derived ones, which must not count as a move."""
    stage = Stage.from_bytes(stage_file.data)
    assert stage.collision is not None
    tris = stage.collision.chunks[0].tris
    x, y, z = tris[1].normal
    tris[1] = shipped = replace(tris[1], normal=(x, y + 2.0**-20, z))
    operation = {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"material": 10}}
    plan = collision.plan(StageFile(1, stage.to_bytes()), [operation], assets)
    ((_, _, edited),) = plan.moved
    assert edited == replace(shipped, flags=replace(shipped.flags, material=10))
    assert collision_summary(plan).startswith("collision: 0 moved, 1 retagged,")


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
        {"op": "collision", "group": None, "chunk": 0, "tri": 2, "flags": {"climb": True}},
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
    assert plan.added[0][0] == 0 and plan.added[0][1].flags.surface_id == 1
    assert (0, 0) in plan.deleted and len(plan.added) == 13
    floor = [index for index, (chunk, _) in enumerate(plan.added) if chunk == 1]
    assert plan.added[floor[0]][1].flags.surface_id == 2
    assert [finding.code for finding in plan.findings] == ["no-triangle"]
    coll = _complete(plan)
    assert all(0 not in run for run in coll.chunks[0].cells)
    assert coll.chunks[1].tris[3].first_vertex == (0.0, 5.0, 0.0)


CLIMB = {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"climb": True}}


@pytest.mark.parametrize(
    ("classes", "worn", "surface", "set_classes"),
    [
        ((0, 0, 0), 0, 1, {1: 1}),
        ((0, 0, 0), 1, 2, {2: 1}),  # a shipped wall wears 1: it stays as it is
        ((0, 2, 0), 0, 2, {2: 1}),  # 1 is the wall a Tigrex sticks in
        ((0, 0, 1), 0, 2, {}),  # the stage has climbable walls
    ],
)
def test_a_climbable_wall_takes_a_free_surface(
    tmp_path: Path, classes: tuple[int, ...], worn: int, surface: int, set_classes: dict[int, int]
):
    walls = small_stage_file(box_walls(worn))
    game = write_extraction(tmp_path, {1: walls.data}, wall_classes=classes)
    plan = collision.plan(StageFile.read(game, 1), [CLIMB, CLIMB], tmp_path)
    assert [tri.flags.surface_id for _, _, tri in plan.moved] == [surface]
    assert plan.wall_classes == set_classes and plan.climb_ids == (surface,)
    assert collision.serialise(plan)["wall_classes"] == {str(surface): 1 for surface in set_classes}
    off = {**CLIMB, "flags": {"climb": False}}
    plan = collision.plan(StageFile.read(game, 1), [CLIMB, off], tmp_path)
    assert all(tri.flags.surface_id not in plan.climb_ids for _, _, tri in plan.moved)


def test_no_surface_left_is_refused(tmp_path: Path):
    game = write_extraction(
        tmp_path, {1: small_stage_file(box_walls()).data}, wall_classes=(0, 2, 2)
    )
    plan = collision.plan(StageFile.read(game, 1), [CLIMB], tmp_path)
    assert [finding.level for finding in plan.findings] == ["error"] and not plan.moved


def test_a_climbing_material_alone_is_warned_about(stage_file: StageFile, assets: Path):
    """Lists from before `climb` made walls "climbable" by material, which no hunter climbs."""
    old = {**CLIMB, "flags": {"material": 9}}
    codes = [
        [finding.code for finding in collision.plan(stage_file, ops, assets).findings]
        for ops in ([old], [CLIMB, old], [{**old, "chunk": 1}])
    ]
    assert codes == [["climb-material"], [], []]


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


def record(flags: int, *corners, normal, plane_d=0.0) -> dict:
    return {
        "flags": flags,
        "v0": corners[0],
        "v1": corners[1],
        "v2": corners[2],
        "normal": normal,
        "plane_d": plane_d,
    }


def test_serialise_shape(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "collision", "add": [[[0, 0, 0], [0, 0, 9], [9, 0, 0]]], "flags": {"material": 3}},
        {"op": "collision", "chunk": 1, "tri": 2, "verts": [[0, 0, 0], [9, 0, 0], [0, 0, 9]]},
        {"op": "collision", "chunk": 0, "tri": 1, "delete": True},
    ]
    data = collision.serialise(collision.plan(stage_file, ops, assets))
    upward, down = [0.0, 1.0, 0.0], [0.0, -1.0, 0.0]
    assert data["added"] == [
        {"chunk": 1, "record": record(768, [0, 0, 0], [0, 0, 9], [9, 0, 0], normal=upward)}
    ]
    assert data["moved"] == [
        {
            "chunk": 1,
            "tri": 2,
            "record": record(0x10301, [0, 0, 0], [9, 0, 0], [0, 0, 9], normal=down),
        }
    ]
    assert data["deleted"] == [{"chunk": 0, "tri": 1}]
    assert data["cells"] == {
        "0": {"4": [[0, 0]], "5": [[0, 0]]},
        "1": {
            "0": [[0, 0], [0, 1], [1, 0], [0, 2]],
            "2": [[0, 1], [0, 3]],
            "3": [[0, 0], [0, 1]],
            "4": [[0, 3]],
            "5": [[0, 3]],
        },
    }


def test_log_lines(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "collision", "solid_box": [100, 0, 100, 300, 200, 300]},
        {"op": "collision", "add": [[[0, 0, 0], [0, 0, 9], [9, 0, 0]]] * 2},
        {"op": "collision", "chunk": 1, "tris": [0, 1], "delete": True},
        {"op": "collision", "chunk": 1, "tri": 2, "flags": {"material": 1}},
        {"op": "move", "group": None, "box": [9000, 9000, 9000, 9001, 9001, 9001], "by": [0, 7, 0]},
        {"op": "pack", "group": 0, "obj": "quad.obj", "collision_obj": "slab.obj", "solid": True},
        {"op": "clear", "group": None, "solid": True, "box": [1100, -1, 200, 1300, 900, 800]},
    ]
    plan = collision.plan(stage_file, ops, assets)
    assert plan.log == [
        "st001, edit 1: collision box 200 x 200 x 200",
        "st001, edit 1: collision 0 set, 0 deleted, 12 added",
        "st001, edit 2: collision 0 set, 0 deleted, 2 added",
        "st001, edit 3: collision 0 set, 2 deleted, 0 added",
        "st001, edit 4: collision 1 set, 0 deleted, 0 added",
        "st001, edit 5: collision move 0 triangles by [0, 7, 0], 0 straddling (left alone)",
        "st001, edit 6: collision +2 triangles from slab.obj",
        "st001, edit 7: collision clear 2 triangles unlinked",
    ]


def test_findings(stage_file: StageFile, assets: Path):
    degenerate = [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    ops = [
        {"op": "move", "group": None, "box": [0] * 6},
        {"op": "collision", "chunk": 1, "tri": 9},
        {"op": "collision", "chunk": 3, "tri": 0, "delete": True},
        {"op": "collision", "add": [degenerate]},
        {"op": "pack", "group": 0, "obj": "missing.obj", "solid": True},
    ]
    found = collision.plan(stage_file, ops, assets).findings
    assert [(item.level, item.code, item.where, item.target) for item in found] == [
        ("error", "refused", "st001, edit 1", (1, 0)),
        ("error", "no-triangle", "st001, edit 2", (1, 1)),
        ("error", "no-triangle", "st001, edit 3", (1, 2)),
        ("warning", "degenerate", "st001, edit 4", (1, 3)),
        ("error", "refused", "st001, edit 5", (1, 4)),
    ]
    assert found[0].message == "move: move needs `by`"
    assert found[1].message == "chunk 1 has no triangle 9"
    assert found[2].message == "chunk 3 has no triangle 0"
    assert found[3].message.startswith("degenerate triangle:")
    assert found[4].message.startswith("pack: ") and "missing.obj" in found[4].message


def test_long_cell_list(stage_file: StageFile, assets: Path):
    corner = [[1, 0, 1], [1, 0, 5], [5, 0, 1]]
    room = 124 - len(stage_file.chunks[1].cells[0])
    plan = collision.plan(stage_file, [{"op": "collision", "add": [corner] * room}], assets)
    assert plan.findings == []
    plan = collision.plan(stage_file, [{"op": "collision", "add": [corner] * (room + 1)}], assets)
    (finding,) = plan.findings
    assert (finding.level, finding.code) == ("warning", "long-cell-list")
    assert finding.message == "1 cell lists pass the retail 124 entries: [(1, 0, 125)]"


def test_added_tris_pick_chunk(stage_file: StageFile, assets: Path):
    tilted = Tri.from_verts((0, 0, 0), (0, 0, 10), (10, -17.320508, 0))
    assert abs(tilted.normal[1]) == 0.5  # not steeper than 0.5: a wall
    flat, wall = [[0, 0, 0], [0, 0, 9], [9, 0, 0]], [[0, 0, 0], [0, 9, 0], [9, 0, 0]]

    def chunks(**operation) -> list[int]:
        ops = [{"op": "collision", "add": [flat, wall, tilted_corners], **operation}]
        return [chunk for chunk, _ in collision.plan(stage_file, ops, assets).added]

    tilted_corners = [tilted.first_vertex, tilted.second_vertex, tilted.third_vertex]
    assert chunks() == [1, 0, 0]
    assert chunks(chunk=1) == [1, 1, 1] and chunks(chunk=0) == [0, 0, 0]
    assert chunks(chunk=2) == [0, 0, 0] and chunks(chunk=7) == [0, 0, 0]


def test_tri_defaults_to_floor(stage_file: StageFile, assets: Path):
    ops = [{"op": "collision", "tri": 1, "flags": {"material": 5}}]
    plan = collision.plan(stage_file, ops, assets)
    assert [(chunk, number) for chunk, number, _ in plan.moved] == [(1, 1)]
    assert plan.moved[0][2].flags.material == 5
    assert plan.moved[0][2].flags.surface_id == stage_file.chunks[1].tris[1].flags.surface_id


def test_volume_chunks(stage_file: StageFile, assets: Path):
    box = [-1, -1, -1, 1501, 901, 1001]

    def moved(**selection) -> list[tuple[int, int]]:
        operation = {"op": "move", "group": None, "box": box, "by": [0, 1, 0], **selection}
        plan = collision.plan(stage_file, [operation], assets)
        return sorted((chunk, number) for chunk, number, _ in plan.moved)

    both = [(0, 0), (0, 1), (1, 0), (1, 1), (1, 2), (1, 3)]
    assert moved() == both
    assert moved(chunks=[1]) == [(1, 0), (1, 1), (1, 2), (1, 3)]
    assert moved(collision={"chunks": [0]}) == [(0, 0), (0, 1)]
    assert moved(chunks=[0], collision={"chunks": [1]}) == [(1, 0), (1, 1), (1, 2), (1, 3)]
    assert moved(collision={"box": [1100, -1, 0, 1300, 901, 1000]}, box=box) == [(0, 0), (0, 1)]


def test_straddling_counts_every_chunk(stage_file: StageFile, assets: Path):
    operation = {"op": "move", "group": None, "box": [700, -1, -1, 1300, 1, 1001], "by": [0, 1, 0]}
    plan = collision.plan(stage_file, [operation], assets)
    assert plan.log[0].endswith("move 0 triangles by [0, 1, 0], 6 straddling (left alone)")


def inside(kind, volume, *points) -> list[int]:
    corners = np.array([points], np.float64)  # one triangle
    return collision._corners_inside(corners, kind, volume).tolist()


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1, -1])
def test_sphere_edge(axis: int, sign: int):
    centre = np.array([1.0, 2.0, 3.0])
    volume = [*centre, 5.0]

    def at(distance: float):
        point = centre.copy()
        point[axis] += sign * distance
        return point

    assert inside("sphere", volume, at(5.0), at(4.9), at(5.1)) == [2]
    assert inside("sphere", volume, centre, at(3.0), at(6.0)) == [2]


def test_sphere_needs_all_axes():
    assert inside("sphere", [0, 0, 0, 5], (3, 4, 0), (0, 3, 4), (3, 0, 4)) == [3]
    assert inside("sphere", [0, 0, 0, 5], (3, 4, 1), (4, 4, 3), (2, 2, 2)) == [1]


@pytest.mark.parametrize("bound", range(6))
def test_box_edge(bound: int):
    box = [0, 1, 2, 10, 11, 12]
    inner, other = np.array([5.0, 6.0, 7.0]), np.array([5.0, 6.0, 7.0])
    axis = bound % 3
    on_edge, past = inner.copy(), other.copy()
    on_edge[axis] = box[bound]
    past[axis] = box[bound] + (-1 if bound < 3 else 1)
    assert inside("box", box, inner, on_edge, past) == [2]


def test_transform_moves_enclosed(stage_file: StageFile, assets: Path):
    near = [[10, 0, 0], [20, 0, 0], [10, 0, 1]]
    ops = [
        {"op": "collision", "add": [near], "chunk": 0},
        {"op": "transform", "group": 0, "box": [-1, -1, -1, 501, 1, 1], "by": [0, 30, 0]},
    ]
    plan = collision.plan(stage_file, ops, assets)
    moved = plan.added[0][1]
    assert [moved.first_vertex, moved.second_vertex, moved.third_vertex] == [
        (10.0, 30.0, 0.0),
        (20.0, 30.0, 0.0),
        (10.0, 30.0, 1.0),
    ]
    assert (
        plan.log[-1] == "st001, edit 2: collision transform 1 triangles, 2 straddling (left alone)"
    )


@pytest.mark.parametrize(("margin", "moves"), [(None, 0), (2.0, 0), (3.5, 1), (4.0, 1)])
def test_transform_margin(stage_file: StageFile, assets: Path, margin, moves: int):
    far = [[10, 0, 3], [20, 0, 3], [10, 0, 3.5]]  # just past the default margin of 2
    transform = {"op": "transform", "group": 0, "box": [-1, -1, -1, 501, 1, 1], "by": [0, 30, 0]}
    if margin is not None:
        transform["margin"] = margin
    ops = [{"op": "collision", "add": [far], "chunk": 0}, transform]
    plan = collision.plan(stage_file, ops, assets)
    assert plan.log[-1].startswith(f"st001, edit 2: collision transform {moves} triangles")
    assert (plan.added[0][1].first_vertex[1] == 30.0) == bool(moves)


def test_transform_rotates_pivot(stage_file: StageFile, assets: Path):
    near = [[10, 0, 0], [20, 0, 0], [10, 0, 1]]
    transform = {
        "op": "transform",
        "group": 0,
        "box": [-1, -1, -1, 501, 1, 101],
        "pivot": [0, 0, 0],
        "rotate": [0, 90, 0],
        "solid": True,
    }
    plan = collision.plan(
        stage_file, [{"op": "collision", "add": [near], "chunk": 0}, transform], assets
    )
    turned = plan.added[0][1]
    assert np.allclose(turned.first_vertex, (0, 0, -10), atol=1e-4)
    assert np.allclose(turned.second_vertex, (0, 0, -20), atol=1e-4)
    corners = [
        vertex
        for _, tri in plan.added[1:]
        for vertex in (tri.first_vertex, tri.second_vertex, tri.third_vertex)
    ]
    assert len(plan.added) == 1 + 4  # the box is flat: only its top and bottom have area
    assert np.min(corners, axis=0).tolist() == [0.0, 0.0, -500.0]
    assert np.max(corners, axis=0).tolist() == pytest.approx([100.0, 0.0, 0.0], abs=0.1)


def test_no_collision(bare: StageFile, assets: Path):
    stage = bare.stage
    stage.collision = None
    stage_file = StageFile(1, stage.to_bytes())
    plan = collision.plan(
        stage_file, [{"op": "collision", "tri": 0, "flags": {"material": 9}}], assets
    )
    assert plan.empty and plan.findings[0].code == "no-collision"
