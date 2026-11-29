# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.viewport import MonsterViewport, scene_bounds

Lit = Callable[[Any, Any], int]


def test_draws_and_layers_off_draw_nothing(viewport: Any, rig: Scene, lit: Lit) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    assert np.allclose(monster_viewport.camera.target, monster_viewport.bounds().center)
    assert not np.allclose(monster_viewport.bounds().center, scene_bounds(rig).center), (
        "posed == bind"
    )
    monster_viewport.show_axes = monster_viewport.show_bounds = monster_viewport.show_points = True
    monster_viewport.draw()
    assert lit(monster_viewport.target.read(), monster_viewport.background) > 500
    monster_viewport.show_ground = monster_viewport.show_axes = monster_viewport.show_points = (
        monster_viewport.show_bounds
    ) = False
    monster_viewport.show_mesh = monster_viewport.show_skeleton = False
    monster_viewport.draw()
    assert lit(monster_viewport.target.read(), monster_viewport.background) == 0


def test_bind_and_unposed(viewport: Any, rig: Scene) -> None:
    viewport.set_scene(rig, posed=False, frame_camera=False)
    assert viewport.clip is None and viewport.frame == 0.0
    assert np.allclose(viewport.skeleton.positions, rig.rig.bind_joints)


def test_reference_beside_the_port(viewport: Any, rig: Scene, lit: Lit) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    alone = monster_viewport.bounds()
    monster_viewport.draw()
    lit_alone = lit(monster_viewport.target.read(), monster_viewport.background)
    ref = monster_viewport.set_reference(rig)
    assert ref.offset[0] > alone.radius and ref.offset[1] == ref.offset[2] == 0
    both = monster_viewport.bounds()
    assert both.radius > alone.radius and both.high[0] > alone.high[0]
    monster_viewport.draw()
    assert lit(monster_viewport.target.read(), monster_viewport.background) > lit_alone
    monster_viewport.play_reference_clip(rig.clip(2), 0.0)
    assert ref.playback.end == 30
    monster_viewport.playback.speed = 3.0
    monster_viewport.playback.play()
    assert monster_viewport.tick(1.0)
    assert ref.playback.speed == 3.0 and ref.playback.phase > 0
    monster_viewport.play_clip(rig.clip(1))
    assert monster_viewport.playback.phase == 0.0 and ref.playback.phase == 0.0
    assert ref.clip is not None and ref.clip.slot == 2
    monster_viewport.strip_root = True
    assert ref.strip_root and monster_viewport.strip_root
    monster_viewport.clear_reference(frame_camera=True)
    assert monster_viewport.reference is None and np.allclose(
        monster_viewport.bounds().high, monster_viewport.mesh.bounds.high
    )


def test_transport_drives_the_mesh(viewport: Any, rig: Scene) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    monster_viewport.play_clip(rig.clip(1), 0)
    assert not monster_viewport.tick(1 / 60.0), "paused"
    monster_viewport.playback.play()
    assert not monster_viewport.tick(1 / 60.0), "half a game frame is carried"
    assert (
        monster_viewport.tick(1 / 60.0)
        and monster_viewport.frame == monster_viewport.playback.phase > 0
    )
    monster_viewport.draw()
    pixels = monster_viewport.target.read()
    for _ in range(10):
        monster_viewport.tick(1 / 30.0)
    monster_viewport.draw()
    assert not np.array_equal(pixels, monster_viewport.target.read())
    monster_viewport.play_clip(None)
    assert monster_viewport.clip is None and monster_viewport.playback.end == 0


def test_no_scene(viewport: Any) -> None:
    monster_viewport = viewport
    assert (
        monster_viewport.scene is None
        and monster_viewport.clip is None
        and monster_viewport.selected_joint is None
    )
    assert monster_viewport.set_hitboxes([]) is None and not monster_viewport.tick(0.1)
    monster_viewport.draw()
    with pytest.raises(RuntimeError):
        _ = monster_viewport.playback


def _every_clip(gl_funcs: Any, scene: Scene, lit: Lit) -> float:
    count = 0
    start_time = time.perf_counter()
    with MonsterViewport(gl_funcs, (240, 180), 0) as monster_viewport:
        monster_viewport.set_scene(scene)
        for clip in scene.clips:
            monster_viewport.play_clip(clip)
            assert (
                monster_viewport.playback.end == clip.frames
                and monster_viewport.playback.loop == clip.loop
            )
            for frame in np.linspace(0.0, clip.frames, 4):
                monster_viewport.set_pose(clip, float(frame))
                positions = monster_viewport.skeleton.positions
                assert np.isfinite(positions).all() and np.abs(positions).max() < 1e7, (
                    clip.slot,
                    frame,
                )
                monster_viewport.draw()
                count += 1
            assert lit(monster_viewport.target.read(), monster_viewport.background) > 200, clip.slot
    return count / (time.perf_counter() - start_time)


def test_every_clip_plays_tigrex(gl_context: Any, mhfu_data: Path, lit: Lit) -> None:
    assert _every_clip(gl_context, Scene.from_path(mhfu_data / "file_06185.bin"), lit) > 20.0


@pytest.mark.parametrize("name", ["zinogre", "brute_tigrex"])
def test_every_clip_plays_port(
    gl_context: Any, built: Callable[[str], bytes], name: str, lit: Lit
) -> None:
    assert _every_clip(gl_context, Scene.from_bytes(built(name), name), lit) > 20.0
