# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu import files
from mhfu.files import Extracted
from mhfu.stage import StageOverlay, climb_ids, stage_name
from mhfu_map_edit import collision, testing
from mhfu_map_edit.edit import EditSession, Selection
from mhfu_map_edit.file import TERRAIN, StageFile
from mhfu_map_edit.scene import (
    CLIMB,
    FLOOR,
    SINK,
    WADE,
    WALL,
    MapScene,
    SceneError,
    Sphere,
    _decode_collision,
    build,
    classify,
    faces,
    open_stage,
    weld_components,
)
from mhp_formats.fu.stage import Stage, Tri, TriFlags, build_hits
from mhp_formats.psp.ge import Command, Opcode, Prim
from mhp_formats.psp.vtype import BITS8, COLOR_5650


def test_weld():
    pos = np.array(
        [
            [0, 0, 0],
            [1, 0, 0],
            [0, 1, 0],
            [5, 5, 5],
            [6, 5, 5],
            [5, 6, 5],
            [1, 0, 0],
            [2, 0, 0],
            [1, 1, 0],
        ],
        np.float32,
    )
    comp, component_count = weld_components(
        pos, np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], np.int32)
    )
    assert component_count == 2 and len(set(comp[[0, 1, 2, 6, 7, 8]])) == 1 and comp[3] != comp[0]
    assert (
        weld_components(np.array([[0, 0, 0], [9, 9, 9]], np.float32), np.zeros((0, 3), int))[1] == 2
    )
    assert weld_components(np.zeros((0, 3), np.float32), np.zeros((0, 3), int))[1] == 0


def test_faces_per_primitive(synth: SimpleNamespace):
    block = synth.block([(3, (0.0, 0.0, 0.0))])
    block.indices[0:2] = [block.indices[0]] * 2  # the first strip's first triangle collapses
    tris, owner, prims = faces(block)
    assert prims == [(4, 6), (4, 6)]
    assert len(tris) == 7 and owner.tolist() == [0, 0, 0, 1, 1, 1, 1]
    assert tris[0].tolist() == [1, 0, 4]  # a strip alternates: the second triangle swaps


def test_faces_flip_and_offset():
    block = testing.small_grid_block(3)
    tris, _, _ = faces(block)
    assert tris[-1].tolist() == [1, 0, 3]  # the loose triangle's FFACE 1 swaps its first two
    positions = testing.grid_positions(3, (0.0, 0.0, 0.0), 100.0)
    unindexed = testing.build_block(
        positions,
        [(0.0, 0.0)] * 9,
        [(1, 2, 3, 255)] * 9,
        [(Prim.TRIANGLES, [0, 1, 2], None), (Prim.TRIANGLES, [3, 4, 5], None)],
        scale=testing.SMALL_SCALE,
        color_format=COLOR_5650,
        index_format=BITS8,
    )
    unindexed.vertices.vtype = replace(unindexed.vertices.vtype, index=0)
    unindexed.indices[:] = []
    unindexed.commands[:] = [
        Command(Opcode.VADDR, 10) if command.opcode == Opcode.VADDR else command
        for command in unindexed.commands
    ]
    tris, owner, prims = faces(unindexed)
    assert tris.tolist() == [[10, 11, 12], [13, 14, 15]] and owner.tolist() == [0, 1]
    assert prims == [(3, 3), (3, 3)]
    unindexed.commands[:] = [Command(Opcode.VADDR, 0)]
    empty = faces(unindexed)
    assert empty[0].shape == (0, 3) and empty[0].dtype == np.int32 and empty[2] == []
    assert empty[1].shape == (0,) and empty[1].dtype == np.int32


def test_synthetic(scene: MapScene, synth: SimpleNamespace):
    assert scene.name == "Pokke village" and scene.fog_rgba == tuple(synth.FOG)
    assert [group.key for group in scene.groups] == [(0, 0), (0, 1), (0, 2), (0, 3), (2, 0)]
    floor, crates, far, plain = scene.terrain
    assert floor.texture == 0 and crates.texture == 1 and plain.untextured and plain.texture is None
    assert crates.component_count == 2 and floor.component_count == 1
    assert far.backdrop and far.untextured and not floor.backdrop and not crates.backdrop
    assert crates.budget.triangles == 144 and len(crates.prims) == 12
    assert crates.free_prims().tolist() == []
    assert floor.colours is not None and floor.colours.shape == (81, 4) and floor.uvs is not None
    assert np.allclose(floor.positions[80], (2000, 0, 2000), atol=1.0)
    assert {
        texture.index: (texture.width, texture.height, texture.colours)
        for texture in scene.textures
    } == {
        0: (16, 16, 256),
        1: (32, 8, 16),
    }
    walls, ground = scene.collision
    assert walls.klass.tolist() == [CLIMB, WALL]
    assert ground.klass.tolist() == [FLOOR, FLOOR, SINK, FLOOR]
    assert scene.climbable() == [(0, 0)]
    assert scene.floor_height(500.0, 500.0) == 0.0 and scene.floor_height(-50.0, 0.0) is None
    low, high = scene.playable_bounds()
    assert low.tolist() == [0, 0, 0] and high.tolist() == [2000, 0, 2000]
    assert scene.group(0, 1) is crates and scene.chunk(1) is ground
    with pytest.raises(KeyError):
        scene.group(2, 9)
    assert "pack budget" in scene.summary()


def test_objects_and_primitives(scene: MapScene):
    group = scene.group(0, 1)
    second = group.component_vertices(1)
    assert len(second) == 49 and len(group.component_faces(1)) == 72
    assert group.prims_of_vertices(second).tolist() == [6, 7, 8, 9, 10, 11]
    assert group.prim_capacity([6, 7, 99]) == 24
    assert len(group.prim_faces([6])) == 12


def test_collision_plan(scene: MapScene, tmp_path: Path):
    ops = [
        {"op": "collision", "group": None, "chunk": 1, "tris": [1], "delete": True},
        {"op": "collision", "group": None, "solid_box": [100, 0, 100, 300, 200, 300]},
    ]
    scene.replace_collision(collision.plan(scene.file, ops, tmp_path))
    walls, ground = scene.collision
    assert (
        not ground.alive[1]
        and ground.shipped_count == 4
        and ground.alive_count == ground.triangle_count - 1
    )
    assert walls.triangle_count + ground.triangle_count == 6 + 12
    scene.replace_collision(None)
    assert scene.chunk(1).alive.all()


def test_placeholder(game: Extracted):
    stub = Stage().to_bytes()
    game.path(files.stage_pac(131)).write_bytes(stub)
    with pytest.raises(SceneError, match="placeholder"):
        open_stage(game, 131)
    with pytest.raises(SceneError):
        open_stage(game, 132)


def test_open_without_overlay(game: Extracted, synth: SimpleNamespace):
    game.path(files.stage_overlay(synth.STAGE)).unlink()
    scene = open_stage(game, synth.STAGE)
    assert not scene.exits and scene.surface_table is None and scene.notes[0].startswith("overlay")
    assert scene.chunk(1).klass.tolist() == [FLOOR] * 4  # no surface table: no sink
    assert not scene.climbable()


def test_replace_sub(scene: MapScene):
    pmo = scene.file.pmo(TERRAIN)
    assert pmo is not None
    pmo.groups()[0].block.vertices.position[0] = (0, 3000, 0)
    scene.replace_sub(0, pmo.to_bytes())
    assert scene.group(0, 0).positions[0].tolist() == pytest.approx([0, 2746.58, 0], abs=0.01)


# the shipped stages


def test_camp(camp: MapScene):
    terrain = camp.terrain
    assert len(terrain) == 13 and len(camp.props) == 7
    assert (
        sum(group.vertex_count for group in terrain) == 16502
        and sum(group.face_count for group in terrain) == 12597
    )
    assert sum(group.budget.triangles for group in terrain) == 12597
    assert camp.fog_rgba == (170, 204, 255, 255) and camp.name == "Snowy base camp"
    assert camp.sub_sizes[:2] == [263104, 123472]
    assert [camp.group(0, group_number).component_count for group_number in (11, 9, 10)] == [
        186,
        158,
        569,
    ]
    sizes = np.bincount(camp.group(0, 9).components)
    assert sizes.min() == sizes.max() == 4
    assert np.bincount(camp.group(0, 11).components).max() == 591
    assert [camp.group(0, group_number).texture for group_number in (11, 8, 10, 12, 9)] == [
        7,
        3,
        3,
        4,
        5,
    ]
    texture_3, texture_7 = camp.texture(3), camp.texture(7)
    assert texture_3 is not None and (
        texture_3.width,
        texture_3.height,
        texture_3.colours,
        texture_3.mode,
    ) == (128, 128, 256, 5)
    assert (
        texture_7 is not None
        and (texture_7.colours, texture_7.mode) == (16, 4)
        and len(camp.textures) == 16
    )
    assert all(group.colours is not None and group.uvs is not None for group in camp.groups)
    assert not camp.notes


def test_camp_collision(camp: MapScene):
    assert [chunk.triangle_count for chunk in camp.collision] == [254, 503]
    floor = camp.floor
    assert floor is not None and (floor.klass == FLOOR).sum() == 495
    assert (floor.grid, floor.cell, floor.origin) == ((40, 40), (501, 501), (0, 0))
    assert not camp.climbable()
    y = camp.floor_height(15167.6, 14539.6)
    assert y is not None and abs(y + 140.0 - 1338.4) < 40.0
    assert camp.floor_height(-99999.0, -99999.0) is None


def test_mesh_and_collision_share_a_frame(camp: MapScene):
    s24 = next(sphere for sphere in camp.spheres if sphere.id == 24)
    distances = np.linalg.norm(camp.group(0, 11).positions - np.array(s24.pos, np.float32), axis=1)
    assert (distances < s24.radius * 2).sum() > 100
    fourth_group = camp.group(0, 4)
    rng = np.random.default_rng(0)
    diffs = [
        abs(height - y)
        for x, y, z in fourth_group.positions[
            rng.choice(fourth_group.vertex_count, 50, replace=False)
        ]
        if (height := camp.floor_height(float(x), float(z))) is not None
    ]
    assert len(diffs) > 30 and np.median(diffs) < 60.0


def test_camp_overlay(camp: MapScene):
    (stage_exit,) = camp.exits
    record = stage_exit.exit
    assert (record.target, stage_exit.target_name, record.trigger, record.radius) == (
        99,
        "Snowy area 1",
        (13200.0, 0.0, 13900.0),
        500.0,
    )
    assert abs(stage_exit.yaw_degrees - 270.0) < 0.01
    sphere = {x.id: x for x in camp.spheres}[24]
    assert (sphere.pos, sphere.radius) == ((14450.0, 1000.0, 16250.0), 200.0)
    assert camp.surface_table is not None and camp.surface_table[:2] == [0, 1]
    assert all(group.backdrop for group in camp.terrain if group.vg_rec in (0, 1, 2))
    assert not any(
        group.backdrop for group in camp.terrain if group.vg_rec in (4, 5, 6, 8, 9, 10, 11, 12)
    )


def test_other_stages(shipped: Extracted):
    village = open_stage(shipped, 139)
    assert (
        len(village.terrain) == 79 and sum(group.face_count for group in village.terrain) == 11251
    )
    assert len(village.props) == 27 and len(village.textures) == 42 and not village.exits
    assert village.floor is not None and (village.floor.klass == FLOOR).sum() == 558
    stage_2 = open_stage(shipped, 2)
    assert [stage_2.group(0, group_number).material for group_number in (13, 3, 26)] == [3, 3, 1]
    assert len(stage_2.materials[0]) == 25
    stage_4 = open_stage(shipped, 4)
    assert (stage_4.group(0, 0).material, stage_4.group(0, 1).material) == (3, 0)
    s95 = open_stage(shipped, 95)
    assert s95.group(2, 12).untextured and s95.group(2, 12).texture is None
    assert len(s95.climbable()) == 5
    s94 = open_stage(shipped, 94)
    assert len(s94.climbable()) == 2 and all(
        s94.chunk(chunk_index).material[triangle] == 9 for chunk_index, triangle in s94.climbable()
    )
    assert not open_stage(shipped, 99).climbable()
    with pytest.raises(SceneError):
        open_stage(shipped, 131)


def test_climbable_census(shipped: Extracted):
    """What climbs is the wall class of the surface id, not the material: st198 wears vines, and
    its overlay has no class that climbs."""
    tris = stages = 0
    for stage_number in files.STAGES[1:]:
        stage_file = StageFile.read(shipped, stage_number)
        if stage_file.stage.collision is None:
            continue
        chunks = _decode_collision(stage_file.chunks, None, climb_ids(stage_file.wall_classes))
        found = sum(len(chunk.climbable()) for chunk in chunks)
        stages += bool(found)
        tris += found
    assert (tris, stages) == (735, 34)
    assert not open_stage(shipped, 198).climbable()


def test_added_triangles_follow_the_shipped(shipped: Extracted, tmp_path: Path):
    add = [[[0, 0, 0], [0, 500, 0], [500, 500, 0]]]
    scene = open_stage(shipped, 98)
    scene.replace_collision(
        collision.plan(
            scene.file, [{"op": "collision", "group": None, "chunk": 0, "add": add}], tmp_path
        )
    )
    walls = scene.chunk(0)
    assert (walls.triangle_count, walls.shipped_count) == (255, 254) and walls.klass[254] == WALL


def test_array_types(scene: MapScene):
    assert scene.notes == []
    for group in scene.groups:
        assert group.positions.dtype == np.float32 and group.positions.shape[1] == 3
        assert group.triangles.dtype == np.int32 and group.triangles.shape[1] == 3
        assert group.uvs.dtype == np.float32 and group.uvs.shape == (group.vertex_count, 2)
        assert group.colours.dtype == np.uint8 and group.colours.shape == (group.vertex_count, 4)
        assert group.components.dtype == np.int32 and group.prim_of_face.dtype == np.int32
        assert group.backdrop is (group.key == (0, 2))
    walls, ground = scene.collision
    assert (walls.verts.dtype, walls.normals.dtype) == (np.float32, np.float32)
    assert ground.verts.shape == (4, 3, 3) and ground.normals.shape == (4, 3)
    assert ground.flags.dtype == np.uint32 and ground.alive.dtype == bool
    assert (ground.surface_id.dtype, ground.material.dtype) == (np.uint8, np.uint8)
    assert ground.exclude.dtype == np.uint16 and ground.plane_offsets.dtype == np.float32


def edited(scene: MapScene, change) -> MapScene:
    """The scene after `change(terrain pmo)` is written back."""
    pmo = scene.file.pmo(TERRAIN)
    assert pmo is not None
    change(pmo)
    scene.replace_sub(0, pmo.to_bytes())
    return scene


@pytest.mark.parametrize("axis", [0, 2])
@pytest.mark.parametrize(
    ("value", "backdrop"), [(7000, False), (7001, True), (-5000, False), (-5001, True)]
)
def test_backdrop_margin(scene: MapScene, axis: int, value: int, backdrop: bool):
    """The floor spans 0..2000: a group is backdrop 5000 past it on either side."""

    def move(pmo):
        pmo.scale = (32768.0,) * 3
        raw = [0, 0, 0]
        raw[axis] = value
        pmo.groups()[0].block.vertices.position[0] = tuple(raw)

    assert edited(scene, move).group(0, 0).backdrop is backdrop


def test_no_floor_no_backdrop(scene: MapScene):
    scene.collision = []
    assert not any(group.backdrop for group in edited(scene, lambda pmo: None).groups)


def test_screen_space_group(scene: MapScene):
    def flip(pmo):
        vertices = pmo.groups()[0].block.vertices
        vertices.vtype = replace(vertices.vtype, through=True)

    group = edited(scene, flip).group(0, 0)
    assert group.positions.shape == (81, 3) and not group.positions.any()
    assert group.positions.dtype == np.float32
    assert scene.notes == ["sub0 g0: screen-space positions, not decoded"]


def test_bare_vertices(scene: MapScene):
    def strip(pmo):
        vertices = pmo.groups()[0].block.vertices
        vertices.vtype = replace(vertices.vtype, texture=0, color=0)
        vertices.texture[:] = []
        vertices.color[:] = []

    group = edited(scene, strip).group(0, 0)
    assert group.uvs is None and group.colours is None


def test_material_past_the_table(scene: MapScene):
    group = edited(scene, lambda pmo: pmo.mesh_of(0).materials.clear()).group(0, 0)
    assert (group.material, group.texture, group.untextured) == (None, None, False)
    assert scene.notes[0] == "sub0 g0: its material remap points past the table"


def test_playable_bounds_without_floor(scene: MapScene):
    scene.collision = []
    low, high = scene.playable_bounds()
    near = [group.positions for group in scene.groups if not group.backdrop]
    assert low.tolist() == np.min([points.min(0) for points in near], 0).tolist()
    assert high.tolist() == np.max([points.max(0) for points in near], 0).tolist()
    assert low.min() > -9000 and high.max() < 9000  # the backdrop is left out
    scene.groups = [group for group in scene.groups if group.backdrop]
    low, high = scene.playable_bounds()
    assert low.dtype == high.dtype == np.float32 and not low.any() and not high.any()
    assert low.shape == high.shape == (3,)


def test_playable_bounds_empty_floor(scene: MapScene):
    scene.chunk(1).verts = scene.chunk(1).verts[:0]
    assert scene.playable_bounds()[1].tolist() != [2000, 0, 2000]


TRI_FLAGS = TriFlags(0x12, 0x34, 0xBEEF)


def test_decode_collision_fields():
    flat = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 0.0, 100.0), (100.0, 0.0, 0.0), TRI_FLAGS)
    wall = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 100.0, 0.0), (100.0, 0.0, 0.0), TriFlags(1, 9, 0))
    hits = build_hits([flat, wall], (2, 2), (501, 501), (3, 4))
    first, second = _decode_collision(
        [hits, hits], [0] * 0x13, [1], [1, 2], {(1, 0), (1, 5), (0, 1)}
    )
    assert (first.index, second.index) == (0, 1)
    assert first.alive.tolist() == [True, False] and second.alive.tolist() == [False, True]
    assert (first.shipped_count, second.shipped_count) == (1, 2)
    assert first.verts.tolist() == [flat_row(flat), flat_row(wall)]
    assert first.normals.tolist() == [list(flat.normal), list(wall.normal)]
    assert first.plane_offsets.tolist() == [flat.plane_offset, wall.plane_offset]
    assert first.flags.tolist() == [TRI_FLAGS.word, TriFlags(1, 9, 0).word]
    assert first.surface_id.tolist() == [0x12, 1] and first.material.tolist() == [0x34, 9]
    assert first.exclude.tolist() == [0xBEEF, 0]
    assert first.klass.tolist() == [WALL, CLIMB] and second.klass.tolist() == [FLOOR, CLIMB]
    assert (first.grid, first.cell, first.origin) == ((2, 2), (501, 501), (3, 4))
    assert first.cells == [list(run) for run in hits.cells] and first.cells is not hits.cells


def flat_row(tri: Tri):
    return [list(tri.first_vertex), list(tri.second_vertex), list(tri.third_vertex)]


def test_classify():
    flat, side, tilt, almost = [0, 1, 0], [1, 0, 0], [0, 0.34, 0.94], [0, 0.339, 0.94]
    normals = np.array(
        [flat, side, tilt, almost, flat, flat, flat, side, side, side, flat], np.float32
    )
    flags = np.array(
        [0, 0, 0, 0, 1, 2, 3, 1, 9 << 8, 10 << 8 | 2, 2],
        np.uint32,
    )
    table = [0, 0x20, 0x80, 0xA0]
    got = classify(1, normals, flags, table, [2]).tolist()
    assert got == [FLOOR, WALL, FLOOR, WALL, SINK, WADE, WADE, WALL, WALL, CLIMB, WADE]
    assert classify(0, normals, flags, None).tolist()[:4] == [WALL] * 4
    assert classify(1, normals, flags, [])[4].item() == FLOOR
    assert classify(1, normals[:0], flags[:0], table).tolist() == []
    short = classify(1, normals[4:5], np.array([9], np.uint32), [0x20])
    assert short.tolist() == [FLOOR]  # surface 9 is past the table: no bits


def test_floor_height_slopes():
    wide = Tri.from_verts((0.0, 0.0, 0.0), (1000.0, 500.0, 0.0), (0.0, 100.0, 1000.0))
    flipped = Tri.from_verts((0.0, 300.0, 0.0), (0.0, 300.0, 1000.0), (1000.0, 300.0, 0.0))
    scene = build(testing.small_stage_file(floors=[wide]))
    assert scene.floor_height(200.0, 300.0) == pytest.approx(130.0, abs=1e-2)
    assert scene.floor_height(500.0, 0.0) == pytest.approx(250.0, abs=1e-2)  # on an edge
    assert scene.floor_height(0.0, 0.0) == pytest.approx(0.0, abs=1e-2)  # on a corner
    assert scene.floor_height(900.0, 900.0) is None and scene.floor_height(-1.0, 0.0) is None
    both = build(testing.small_stage_file(floors=[wide, flipped]))
    assert both.floor_height(200.0, 300.0) == pytest.approx(300.0, abs=1e-2)
    assert both.floor_height(800.0, 100.0) == pytest.approx(410.0, abs=1e-2)
    both.chunk(1).alive[1] = False
    assert both.floor_height(200.0, 300.0) == pytest.approx(130.0, abs=1e-2)
    both.chunk(1).alive[:] = False
    assert both.floor_height(200.0, 300.0) is None
    upright = build(
        testing.small_stage_file(
            floors=[Tri.from_verts((0.0, 0.0, 0.0), (0.0, 9.0, 0.0), (9.0, 0.0, 0.0))]
        )
    )
    assert upright.floor_height(1.0, 0.0) is None  # a vertical wall is no floor
    assert build(testing.small_stage_file()).floor_height(0.0, 0.0) is None


def test_summary_text(scene: MapScene):
    assert scene.summary() == "\n".join(
        [
            "Pokke village (st139)",
            "  fog (64, 96, 128, 255)   subs [4208, 1584, 368, 170, 32, 980]",
            "  terrain: 4 groups, 192 verts, 282 faces, pack budget 282 triangles",
            "  props: 1 groups, 9 verts, 8 faces, pack budget 8 triangles",
            "  collision chunk 0: 2 triangles  wall=1 climb=1",
            "  collision chunk 1: 4 triangles  floor=3 sink=1",
            "  textures: 2",
            "  exit 0 -> Snowy base camp (st098)",
        ]
    )
    scene.notes += ["one", "two"]
    assert scene.summary().splitlines()[-2:] == ["  note: one", "  note: two"]


def test_group_helpers(scene: MapScene):
    group = scene.group(0, 1)
    nothing = np.zeros(0, np.int64)
    ids = group.component_vertices(1)
    assert group.prims_of_vertices(nothing).tolist() == []
    assert group.prims_of_vertices(nothing).dtype == np.int64
    assert group.prims_of_vertices(ids).dtype == np.int64
    assert group.prims_of_vertices(ids[:10]).tolist() == []  # no primitive is wholly inside
    assert group.prim_faces([]).tolist() == [] and group.prim_faces([6]).dtype == np.int64
    assert group.prim_faces([6, 7]).tolist() == sorted(
        np.nonzero(np.isin(group.prim_of_face, [6, 7]))[0].tolist()
    )
    assert group.prim_capacity([]) == 0 and group.prim_capacity([-1, 12, 99]) == 0
    assert group.prim_capacity([0]) == group.prim_capacity([0, -1, 99])
    assert group.prim_capacity([6]) * 2 == group.prim_capacity([6, 7])
    assert group.prim_capacity(range(12)) == 144
    assert group.free_prims().tolist() == [] and group.free_prims().dtype == np.int64
    emptied = EditSession(scene)
    emptied.remove(Selection.object(scene, (0, 1), 1))
    free = scene.group(0, 1).free_prims()
    assert free.tolist() == [6, 7, 8, 9, 10, 11] and free.dtype == np.int64
    assert scene.group(0, 1).component_faces(1).tolist() == []
    assert scene.group(0, 1).component_faces(0).dtype == np.int64
    group.triangles = np.zeros((0, 3), np.int32)
    assert group.component_faces(0).tolist() == [] and group.component_faces(0).dtype == np.int64
    assert group.prims_of_vertices(ids).shape == (0,)


def test_free_prims_min_three_tris(scene: MapScene):
    group = scene.group(0, 1)
    group.prim_of_face = np.zeros(0, np.int32)
    group.prims = [(3, 2), (3, 3), (3, 6), (3, 0)]
    assert group.free_prims().tolist() == [1, 2]


def test_lookups_raise_what_was_asked(scene: MapScene):
    with pytest.raises(KeyError) as error:
        scene.group(2, 9)
    assert error.value.args == ((2, 9),)
    with pytest.raises(KeyError) as chunk:
        scene.chunk(7)
    assert chunk.value.args == (7,)
    assert scene.texture(1) is scene.textures[1] and scene.texture(9) is None
    assert scene.texture(None) is None


def test_missing_texture_slot_is_noted(scene: MapScene):
    group = scene.group(0, 0)
    group.texture = 9
    scene._resolve_textures([group])
    assert group.texture is None and scene.notes == [
        "group 0 names texture slot 9, not in the bank"
    ]
    scene._resolve_textures([scene.group(0, 1)])
    assert scene.group(0, 1).texture == 1 and len(scene.notes) == 1


def test_replace_textures(scene: MapScene):
    blob = scene.file.entry(1)
    scene.replace_textures(b"")
    assert scene.textures == [] and scene.notes == []
    scene.replace_textures(blob)
    assert [texture.index for texture in scene.textures] == [0, 1]


def test_replace_collision_table(scene: MapScene, tmp_path: Path):
    scene.replace_collision(None)
    assert scene.chunk(1).klass.tolist() == [FLOOR, FLOOR, SINK, FLOOR]
    ops = [{"op": "collision", "group": None, "chunk": 1, "tris": [0], "delete": True}]
    scene.replace_collision(collision.plan(scene.file, ops, tmp_path))
    assert scene.chunk(1).klass.tolist() == [FLOOR, FLOOR, SINK, FLOOR]
    assert scene.chunk(1).alive.tolist() == [False, True, True, True]


def test_playable_shipped_floor(scene: MapScene, tmp_path: Path):
    assert scene._playable()[1].tolist() == [2000, 0, 2000]
    far = [[5000, 0, 0], [5000, 0, 100], [5100, 0, 0]]
    ops = [{"op": "collision", "group": None, "chunk": 1, "add": [far]}]
    scene.replace_collision(collision.plan(scene.file, ops, tmp_path))
    low, high = scene._playable()
    assert low.tolist() == [0, 0, 0] and high.tolist() == [2000, 0, 2000]
    assert scene.playable_bounds()[1].tolist() == [5100, 0, 2000]
    scene.collision = [chunk for chunk in scene.collision if chunk.index != 1]
    assert scene._playable() is None


def test_floor_height_on_every_edge():
    wide = Tri.from_verts((0.0, 0.0, 0.0), (1000.0, 500.0, 0.0), (0.0, 100.0, 1000.0))
    turned = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 100.0, 1000.0), (1000.0, 500.0, 0.0))
    for tri in (wide, turned):
        scene = build(testing.small_stage_file(floors=[tri]))
        for x, z, height in [(500, 0, 250), (500, 500, 300), (0, 500, 50)]:
            assert scene.floor_height(float(x), float(z)) == pytest.approx(height, abs=1e-2)
        assert scene.floor_height(501.0, 500.0) is None and scene.floor_height(0.0, 1001.0) is None
    scene.collision = []
    assert scene.floor_height(0.0, 0.0) is None


def test_open_stage_reads_the_overlay(game: Extracted, monkeypatch: pytest.MonkeyPatch):
    asked: list = []
    spheres = [SimpleNamespace(id=24, position=(1.0, 2.0, 3.0), radius=4.0)]

    class Overlay:
        params = SimpleNamespace(wall_classes=(0, 0, 1))

        def surface_table(self, count: int | None = None):
            asked.append(count)
            return [0, 0x20]

        def exits(self):
            return list(testing.SECTION_EXITS_RAW)

        def spheres(self):
            return spheres

    monkeypatch.setattr(StageOverlay, "read", classmethod(lambda cls, extracted, stage: Overlay()))
    scene = open_stage(game, 139)
    assert asked == [3]  # one past the highest surface id the triangles carry
    assert scene.surface_table == [0, 0x20] and scene.notes == []
    assert [(item.index, item.target_name) for item in scene.exits] == [(0, stage_name(98))]
    assert scene.exits[0].exit is testing.SECTION_EXITS_RAW[0]
    assert scene.spheres == [Sphere(24, (1.0, 2.0, 3.0), 4.0)]
    assert scene.chunk(1).klass.tolist() == [FLOOR, FLOOR, SINK, FLOOR]
    assert scene.name == stage_name(139) and scene.stage == 139


def test_open_stage_no_tris(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asked: list = []

    class Overlay:
        params = None

        def surface_table(self, count: int | None = None):
            asked.append(count)

        def exits(self):
            return []

        def spheres(self):
            return []

    monkeypatch.setattr(StageOverlay, "read", classmethod(lambda cls, extracted, stage: Overlay()))
    bare_game = testing.write_extraction(tmp_path, {1: testing.small_stage_file().data})
    assert open_stage(bare_game, 1).surface_table is None and asked == [1]


def test_open_stage_broken_overlay(game: Extracted, monkeypatch: pytest.MonkeyPatch):
    def broken(cls, extracted, stage):
        raise ValueError("no parameter object")

    monkeypatch.setattr(StageOverlay, "read", classmethod(broken))
    scene = open_stage(game, 139)
    assert scene.notes == ["overlay: no parameter object"] and scene.exits == []
    assert scene.spheres == [] and scene.surface_table is None
    with pytest.raises(SceneError, match=r"^st132: "):
        open_stage(game, 132)


def test_build_takes_what_it_is_given(game: Extracted):
    exits = list(testing.SECTION_EXITS)
    spheres = list(testing.SECTION_SPHERES)
    file = StageFile.read(game, 139)
    scene = build(
        file, name="Mine", exits=exits, spheres=spheres, surface_table=[0, 0x20], notes=["x"]
    )
    assert (scene.name, scene.stage, scene.file) == ("Mine", 139, file)
    assert scene.exits == exits and scene.exits is not exits
    assert scene.spheres == spheres and scene.spheres is not spheres
    assert scene.surface_table == [0, 0x20] and scene.notes == ["x"]
    assert scene.sub_sizes == [size for _, size in file.table]
    assert scene.fog_rgba == (0x40, 0x60, 0x80, 0xFF) and scene.pmo_scale[0] == (30000.0,) * 3
    assert scene.materials[0] and set(scene.materials) == {0, 2}
    assert build(file).name == stage_name(139) and build(file).surface_table is None


def test_build_without_optional_parts(small_game: Extracted):
    plain = StageFile.read(small_game, 1)
    stage = Stage.from_bytes(plain.data)
    stage.environment = None
    stage.textures = b""
    stage.props = b""
    scene = build(StageFile(1, stage.to_bytes()))
    assert scene.fog_rgba == (0, 0, 0, 255) and scene.textures == []
    assert scene.props == [] and scene.pmo_scale[2] == (1.0, 1.0, 1.0)
    assert scene.materials[2] == [] and all("not in the bank" in note for note in scene.notes)
    no_terrain = Stage.from_bytes(plain.data)
    no_terrain.terrain = b""
    assert build(StageFile(1, no_terrain.to_bytes())).terrain == []
    no_collision = Stage.from_bytes(plain.data)
    no_collision.collision = None
    assert build(StageFile(1, no_collision.to_bytes())).collision == []
    nothing = Stage.from_bytes(plain.data)
    nothing.terrain, nothing.collision = b"", None
    with pytest.raises(SceneError, match=r"^st001 is a placeholder \(\d+ bytes\)$"):
        build(StageFile(1, nothing.to_bytes()))


def test_a_shared_block_decodes_once(scene: MapScene):
    def share(pmo):
        pmo.groups()[1].block = pmo.groups()[0].block

    shared = build(testing.with_terrain(scene.file, share, 139))
    assert [group.key for group in shared.terrain] == [(0, 0), (0, 2), (0, 3)]
    assert shared.notes == ["sub0 g1 shares its GE block with an earlier group"]
