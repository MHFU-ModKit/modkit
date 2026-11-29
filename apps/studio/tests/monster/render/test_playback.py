# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
from pathlib import Path

import numpy as np
import pytest
from mhfu_port.model import MHFU
from mhfu_port.model import Clip as Slot
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.playback import (
    GAME_HZ,
    Carry,
    Playback,
    carry_after,
    leading_chain,
    pose_at,
    root_joints,
    root_travel,
    travel_joints,
    turn_of,
    wall_clock,
)
from mhp_formats.anim import Channel, Keyframe, Track, quantize
from mhp_formats.anim import Clip as AnimClip
from mhp_formats.skeleton import Bone, Skeleton


def test_gate_before_the_step() -> None:
    playback = Playback(end=10.0, speed=3.0)
    seen = []
    for _ in range(5):
        playback.step(1)
        seen.append(playback.phase)
    assert seen == [3.0, 6.0, 9.0, 10.0, 10.0]


def test_one_shot_stops() -> None:
    playback = Playback(end=8.0, speed=2.0)
    playback.play()
    playback.advance(10.0)
    assert playback.phase == 8.0 and not playback.playing


def test_play_at_the_end_rewinds() -> None:
    playback = Playback(end=8.0, speed=2.0)
    playback.play()
    playback.advance(10.0)
    assert playback.at_end and not playback.playing
    playback.toggle()
    assert playback.playing and playback.phase == 0.0
    loop = Playback(end=8.0, speed=2.0, loop=True)
    loop.seek(8.0)
    loop.play()
    assert loop.phase == 8.0 and not loop.at_end


def test_loop_keeps_the_overshoot() -> None:
    playback = Playback(end=10.0, speed=3.0, loop=True)
    playback.play()
    for _ in range(4):
        playback._one(1.0)
    assert abs(playback.phase - 2.0) < 1e-6 and playback.playing
    playback.step(-1)
    playback.step(-1)
    assert abs(playback.phase - 6.0) < 1e-6


def test_wall_clock() -> None:
    assert wall_clock(154, 2.0) == pytest.approx(154 / 2.0 / 30.0)
    assert wall_clock(154, 2.0) > wall_clock(154, 2.4)
    assert wall_clock(10, 0) == float("inf")
    assert Playback(end=60.0, speed=2.0).duration == pytest.approx(1.0)


@pytest.mark.parametrize("fps", [30.0, 60.0, 144.0, 240.0])
def test_thirty_hertz_at_any_fps(fps: float) -> None:
    playback = Playback(end=1e9, speed=1.0)
    playback.play()
    for _ in range(int(fps)):
        playback.advance(1.0 / fps)
    assert playback.phase == pytest.approx(GAME_HZ)


def test_a_stall_does_not_teleport() -> None:
    playback = Playback(end=1e9, speed=2.0)
    playback.play()
    playback.advance(30.0)
    assert playback.phase <= 0.25 * GAME_HZ * 2.0


def test_seek_and_step_clamp() -> None:
    playback = Playback(end=20.0, speed=2.0)
    playback.seek(999.0)
    assert playback.phase == 20.0
    playback.seek(-5.0)
    playback.step(-1)
    assert playback.phase == 0.0
    playback.playing = True
    playback.step(1)
    assert playback.phase == 2.0 and not playback.playing
    playback.set_clip(None)
    assert playback.end == 0.0 and not playback.loop


def test_leading_chain() -> None:
    assert leading_chain([-1, 0, 1, 2, 3, 2, 5]) == (0, 1, 2)
    assert leading_chain([]) == ()


def test_travel_is_on_the_hip_not_the_root(rig: Scene) -> None:
    assert root_joints(rig) == (0, 7)
    assert travel_joints(rig) == (0, 1, 2)
    walk = rig.clip(1)
    at_start, at_end = rig.curves(walk).pose(0.0)[1], rig.curves(walk).pose(20.0)[1]
    moved = np.abs(at_start - at_end).max(axis=1)
    assert moved[0] == 0 and moved[1] == pytest.approx(120.0)


def test_strip_keeps_frame_zero_and_drops_the_drift(rig: Scene) -> None:
    walk = rig.clip(1)
    assert np.allclose(
        pose_at(rig, walk, 0.0).joints, pose_at(rig, walk, 0.0, strip_root=True).joints
    )

    def drift(strip: bool) -> float:
        centres = np.array(
            [pose_at(rig, walk, frame, strip_root=strip).joints[:7].mean(0) for frame in (0, 40)]
        )
        return float(np.linalg.norm(centres[1] - centres[0]))

    assert drift(False) > 200.0 and drift(True) < 1e-6
    assert pose_at(rig, None, 5.0).frame == 0.0


def test_root_travel(rig: Scene) -> None:
    net, peak = root_travel(rig, rig.clip(1))
    assert net == pytest.approx(240.0) and peak == pytest.approx(240.0)
    assert root_travel(rig, rig.clip(2)) == (0.0, 0.0)


def test_tigrex_travel(mhfu_data: Path) -> None:
    scene = Scene.from_path(mhfu_data / "file_06185.bin")
    assert root_joints(scene) == (0, 45) and travel_joints(scene) == (0, 1, 2)
    travels = {clip.slot: root_travel(scene, clip)[1] for clip in scene.clips}
    assert any(travel > 100 for travel in travels.values()) and any(
        travel < 1 for travel in travels.values()
    )
    best = max(scene.clips, key=lambda clip: travels[clip.slot])
    frames = np.linspace(0.0, best.frames, 20)

    def drift(strip: bool) -> float:
        centres = np.array(
            [pose_at(scene, best, frame, strip_root=strip).joints.mean(0) for frame in frames]
        )
        return float(np.linalg.norm(centres - centres[0], axis=1).max())

    assert drift(True) < drift(False) * 0.25


def test_a_carried_turn_is_shown_as_yaw() -> None:
    """The root turns back what YAW turns in the game: the preview shows the body as before."""
    skeleton = Skeleton(
        [Bone(child=1), Bone(parent=0, child=2), Bone(parent=1, position=(0.0, 0.0, 50.0))]
    )
    back = [Keyframe(0, 0), Keyframe(quantize("rot", -math.pi / 3), 20)]
    source = AnimClip([Track(), Track([Channel(0x010, back)]), Track()])
    slot = Slot(5, 20, False, 3, (1,), source)
    scene = Scene("t", MHFU, skeleton, [], [], [slot])
    turn = turn_of(scene, slot)
    assert turn is not None and turn.keys[-1] == pytest.approx(0x10000 / 6, abs=2)
    assert np.allclose(pose_at(scene, slot, 20.0).joints[2], (0.0, 0.0, 50.0), atol=0.1)
    assert np.allclose(scene.pose(slot, 20.0).joints[2], (-43.3, 0.0, 25.0), atol=0.1)


def test_own_moves_steer_the_preview() -> None:
    """`fixed` spreads its angle over its AI frames; `still` and the hunter's do not turn here."""
    from mhfu_port import manifest
    from mhfu_port.manifest import Steer
    from mhfu_studio.monster.render.playback import end_turn, yaw_at

    skeleton = Skeleton(
        [Bone(child=1), Bone(parent=0, child=2), Bone(parent=1, position=(0.0, 0.0, 50.0))]
    )
    back = [Keyframe(0, 0), Keyframe(quantize("rot", -math.pi / 3), 20)]
    slot = Slot(5, 20, False, 3, (1,), AnimClip([Track(), Track([Channel(0x010, back)]), Track()]))
    scene = Scene("t", MHFU, skeleton, [], [], [slot])
    assert math.degrees(yaw_at(scene, slot, 20.0)) == pytest.approx(60.0, abs=0.1)
    fixed = Steer("fixed", angle=90.0, frames=5)
    assert math.degrees(yaw_at(scene, slot, 4.0, fixed, 2.0)) == pytest.approx(36.0)
    assert math.degrees(yaw_at(scene, slot, 20.0, fixed, 2.0)) == pytest.approx(90.0)
    assert end_turn(scene, slot, fixed) == 90.0 and end_turn(scene, slot) == pytest.approx(
        60, abs=0.1
    )
    for steer in (Steer("still"), Steer("hunter"), Steer("away", rate=64)):
        assert yaw_at(scene, slot, 20.0, steer) == 0.0
    port = '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 1\n'
    scene.attach_manifest(manifest.loads(port + "[clips.c]\nslot = 5\nturn = -45.0\n"))
    assert end_turn(scene, slot) == pytest.approx(-45.0, abs=0.1), "the manifest's turn wins"


def test_a_carry_starts_a_clip_where_the_last_one_stood(rig: Scene) -> None:
    from mhfu_port.manifest import Steer
    from mhfu_studio.monster.render.playback import yaw_matrix

    walk, root = rig.clip(1), travel_joints(rig)[-1]
    fixed = Steer("fixed", angle=90.0, frames=10)
    end = pose_at(rig, walk, 20.0, steer=fixed, speed=2.0).joints
    carry = carry_after(rig, walk, 20.0, walk, steer=fixed, speed=2.0)
    assert carry.yaw == pytest.approx(math.pi / 2) and abs(carry.shift[0]) > 50.0
    plain = pose_at(rig, walk, 0.0).joints
    start = pose_at(rig, walk, 0.0, carry=carry).joints
    assert np.allclose(start[root][[0, 2]], end[root][[0, 2]], atol=1e-6), "from the same spot"
    turned = (yaw_matrix(carry.yaw)[:3, :3] @ (plain - plain[root]).T).T
    assert np.allclose(start - start[root], turned, atol=1e-6), "facing the same way"
    assert np.allclose(pose_at(rig, walk, 0.0, carry=Carry()).joints, plain)
    again = carry_after(rig, walk, 20.0, walk, steer=fixed, speed=2.0, carry=carry)
    assert again.yaw == pytest.approx(math.pi), "the turns add up"
    far = pose_at(rig, walk, 20.0, steer=fixed, speed=2.0, carry=carry).joints[root]
    assert np.allclose(pose_at(rig, walk, 0.0, carry=again).joints[root][[0, 2]], far[[0, 2]])
