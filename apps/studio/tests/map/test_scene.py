# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu import files
from mhfu.files import Extracted
from mhfu_studio.map.core.scene import (
    CLIMB,
    FLOOR,
    SINK,
    WALL,
    MapScene,
    SceneError,
    faces,
    open_stage,
    weld_components,
)
from mhfu_studio.stage import collision
from mhfu_studio.stage.file import TERRAIN, StageFile
from mhp_formats.fu.stage import Stage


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
    scene = open_stage(game, synth.STAGE)
    assert not scene.exits and scene.surface_table is None and scene.notes[0].startswith("overlay")
    assert scene.chunk(1).klass.tolist() == [FLOOR] * 4  # no surface table: no sink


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
    assert (stage_exit.target, stage_exit.target_name, stage_exit.trigger, stage_exit.radius) == (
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
    assert len(s95.climbable()) == 9
    assert all(
        s95.chunk(chunk_index).material[triangle] == 10 for chunk_index, triangle in s95.climbable()
    )
    s94 = open_stage(shipped, 94)
    assert len(s94.climbable()) == 2 and all(
        s94.chunk(chunk_index).material[triangle] == 9 for chunk_index, triangle in s94.climbable()
    )
    assert not open_stage(shipped, 99).climbable()
    with pytest.raises(SceneError):
        open_stage(shipped, 131)


def test_climbable_census(shipped: Extracted):
    """253 triangles over 34 stages: CLIMB needs no surface table, so the files suffice."""
    from mhfu_studio.map.core.scene import _decode_collision

    tris = stages = 0
    for stage_number in files.STAGES[1:]:
        stage_file = StageFile.read(shipped, stage_number)
        if stage_file.stage.collision is None:
            continue
        found = sum(len(chunk.climbable()) for chunk in _decode_collision(stage_file.chunks, None))
        stages += bool(found)
        tris += found
    assert (tris, stages) == (253, 34)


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
