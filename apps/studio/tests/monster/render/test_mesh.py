# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.mesh import (
    ISOLATE_HIDE,
    ISOLATE_ONLY,
    MODE_FLAT,
    MODE_VGROUP,
    default_pose,
    static_attributes,
)
from mhfu_studio.monster.render.skeleton import undriven_geometry, vertex_counts

Lit = Callable[[Any, Any], int]


def test_default_pose_is_posed(rig: Scene) -> None:
    clip, frame = default_pose(rig)
    assert clip is not None and clip.slot == 1 and frame == 20.0
    moved = np.abs(rig.pose(clip, frame).joints - rig.rig.bind_joints).max()
    assert moved > 50.0
    rig.clips.clear()
    assert default_pose(rig) == (None, 0.0)


def test_undriven_geometry(rig: Scene) -> None:
    assert undriven_geometry(rig) == {7: 8}
    assert sum(vertex_counts(rig).values()) == rig.vertex_count


def test_static_attributes(rig: Scene) -> None:
    attributes = static_attributes(rig)
    assert attributes.shape == (rig.vertex_count, 4)
    low, high = rig.group_range(2)
    assert set(attributes[low:high, 2]) == {2.0} and set(attributes[low:high, 3]) == {7.0}


def test_severed_hides_the_tip(viewport: Any, built: Callable[[str], bytes], lit: Lit) -> None:
    monster_viewport = viewport
    counts = []
    for severed in (False, True):
        scene = Scene.from_bytes(built("brute_tigrex"), "brute")
        scene.severed = severed
        monster_viewport.set_scene(scene, frame_camera=not severed)  # one camera for both
        monster_viewport.show_ground = monster_viewport.show_skeleton = False
        monster_viewport.camera.look("top")
        monster_viewport.draw()
        counts.append(lit(monster_viewport.target.read(), monster_viewport.background))
    assert counts[1] < counts[0]


def test_modes_and_isolation(viewport: Any, rig: Scene, lit: Lit) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    monster_viewport.show_ground = monster_viewport.show_skeleton = False
    monster_viewport.camera.look("side")

    def draw() -> Any:
        monster_viewport.draw()
        return monster_viewport.target.read()

    textured = draw()
    assert lit(textured, monster_viewport.background) > 2000
    for mode in (MODE_FLAT, MODE_VGROUP):
        monster_viewport.mesh.mode = mode
        assert not np.array_equal(draw(), textured)
    monster_viewport.mesh.mode = 0
    monster_viewport.tag_joints([3, 4])
    assert monster_viewport.mesh.tagged == (3, 4)
    tinted = draw()
    monster_viewport.mesh.isolate = ISOLATE_ONLY
    only = lit(draw(), monster_viewport.background)
    monster_viewport.mesh.isolate = ISOLATE_HIDE
    hide = lit(draw(), monster_viewport.background)
    monster_viewport.mesh.isolate = 0
    whole = lit(draw(), monster_viewport.background)
    assert not np.array_equal(tinted, textured)
    assert 0 < only < whole and 0 < hide < whole and only + hide >= whole * 0.95


def test_posing_moves_pixels(viewport: Any, rig: Scene) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    monster_viewport.show_ground = monster_viewport.show_skeleton = False
    pics = []
    for clip, frame in ((rig.clip(1), 0.0), (rig.clip(1), 20.0), (None, 0.0)):
        monster_viewport.set_pose(clip, frame)
        monster_viewport.draw()
        pics.append(monster_viewport.target.read())
    assert not np.array_equal(pics[0], pics[1]) and not np.array_equal(pics[1], pics[2])


def test_picking_round_trips(viewport: Any, rig: Scene) -> None:
    from mhfu_studio.monster.render.skeleton import project

    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    monster_viewport.camera.look("side")
    skeleton, size = monster_viewport.skeleton, monster_viewport.target.size
    screen_points, ok = project(monster_viewport.camera, skeleton.positions, size)
    tried = [joint for joint in range(len(screen_points)) if ok[joint]]
    assert len(tried) >= 6
    for joint in tried:
        got = skeleton.pick(monster_viewport.camera, size, *screen_points[joint], radius=2.0)
        assert got is not None and np.allclose(screen_points[got], screen_points[joint], atol=2.0)
    assert skeleton.pick(monster_viewport.camera, size, -500.0, -500.0, radius=8.0) is None


def test_tigrex_facts(mhfu_data: Path) -> None:
    from mhfu_port import records
    from mhfu_studio.monster.render.playback import leading_chain

    scene = Scene.from_path(mhfu_data / "file_06185.bin")
    parents = scene.rig.parents.tolist()
    assert records.body_fork(parents) == 2 and leading_chain(parents) == (0, 1, 2)
    orphans = undriven_geometry(scene)
    assert set(orphans) == {46, 47} and sum(orphans.values()) == 150
    clip, frame = default_pose(scene)
    assert clip is not None and clip.slot == 3 and clip.loop and 0 < frame < clip.frames
