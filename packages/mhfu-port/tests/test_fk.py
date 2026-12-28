# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
from collections import Counter

import numpy as np
import pytest
from mhfu import files
from mhfu.entries import PART_STREAMS
from mhfu_port import fk
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.fu import Anim
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

ROT_X, ROT_Z, LOC_Y = 0x008, 0x020, 0x080
QUARTER = 4096
"""A raw rotation of 90 degrees."""


def clip(*tracks: dict[int, list[tuple[int, ...]]]) -> Clip:
    """One track per dict: channel bit -> [(frame, raw value[, ease_in, ease_out])]."""
    return Clip(
        [
            Track(
                [
                    Channel(bit, [Keyframe(value, frame, *eases) for frame, value, *eases in keys])
                    for bit, keys in track.items()
                ]
            )
            for track in tracks
        ]
    )


def smooth(fraction: float) -> float:
    """The spline between two keys without eases, as a fraction of the way."""
    return 3 * fraction**2 - 2 * fraction**3


def rig(parents: list[int], local: list[tuple[float, float, float]] | None = None) -> fk.Rig:
    return fk.Rig(
        parents, local or [(10.0 * (index + 1), 2.0, -3.0) for index in range(len(parents))]
    )


def test_bind_world():
    local = [(0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 2.0), (5.0, 0.0, 0.0)]
    assert fk.bind_world([-1, 0, 1, 3], local) == [
        (0.0, 1.0, 0.0),
        (1.0, 1.0, 0.0),
        (1.0, 1.0, 2.0),
        (5.0, 0.0, 0.0),
    ]


def test_cycle_becomes_root():
    assert list(fk.effective_parents([-1, 2, 1, 7])) == [-1, 2, -1, -1]
    fk_rig = rig([-1, 2, 1])
    assert np.array_equal(fk_rig.bind_joints, fk.bind_world([-1, 2, 1], fk_rig.bind_local.tolist()))


def test_euler_order():
    rotation = fk.euler_xyz([0.3, -0.7, 1.1])
    rotation_x, rotation_y, rotation_z = (
        fk.euler_xyz(angles) for angles in ([0.3, 0, 0], [0, -0.7, 0], [0, 0, 1.1])
    )
    assert np.allclose(rotation, rotation_z @ rotation_y @ rotation_x)


def test_channel_holds_past_its_last_key():
    curves = fk.Curves(
        clip({}, {ROT_X: [(0, 0), (10, QUARTER)]}, {ROT_X: [(0, 0), (30, 2048)]}), rig([-1, 0, 1])
    )
    rot, _ = curves.pose(25)
    assert rot[1, 0] == pytest.approx(math.pi / 2)
    assert rot[2, 0] == pytest.approx(smooth(25 / 30) * math.pi / 4)
    assert curves.last_frame == 30
    assert curves.driven == (1, 2)
    assert list(curves.keys()) == [0, 10, 30]


def test_undriven_axis_keeps_bind():
    fk_rig = rig([-1, 0], [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)])
    _, loc = fk.Curves(clip({}, {LOC_Y: [(0, 160), (10, 320)]}), fk_rig).pose(0)
    assert loc.tolist() == [[1.0, 2.0, 3.0], [4.0, 10.0, 6.0]]


def test_fractional_and_batched_frames():
    curves = fk.Curves(clip({ROT_Z: [(0, 0), (4, QUARTER)]}), rig([-1]))
    rot, loc = curves.pose([[1.0, 2.5]])
    assert rot.shape == loc.shape == (1, 2, 1, 3)
    assert rot[0, :, 0, 2] == pytest.approx(
        [smooth(0.25) * math.pi / 2, smooth(0.625) * math.pi / 2]
    )


def test_eases_are_slopes():
    """The engine's spline: the left key's ease_out and the right key's ease_in are its slopes
    in raw units per frame; at the chord's slope it is a straight line."""
    fk_rig = rig([-1], [(0.0, 0.0, 0.0)])
    straight = fk.Curves(clip({LOC_Y: [(0, 0, 0, 160), (10, 1600, 160, 0)]}), fk_rig)
    assert straight.pose(2.5)[1][0, 1] == pytest.approx(25.0)
    eased = fk.Curves(clip({LOC_Y: [(0, 0, 0, 320), (10, 1600, 0, 0)]}), fk_rig)
    step = 1e-6
    slope = (eased.pose(step)[1][0, 1] - eased.pose(0.0)[1][0, 1]) / step
    assert slope == pytest.approx(320 / 16, rel=1e-4)
    assert eased.pose(10.0)[1][0, 1] == pytest.approx(100.0)


def test_spline_ends():
    assert fk.spline(3.0, 3.0, 1.0, 9.0, 7.0, 5.0, -9.0) == pytest.approx(1.0)
    assert fk.spline(7.0, 3.0, 1.0, 9.0, 7.0, 5.0, -9.0) == pytest.approx(5.0)
    assert fk.spline(9.0, 3.0, 1.0, 9.0, 3.0, 5.0, -9.0) == 1.0


def test_track_map():
    curves = clip({}, {ROT_X: [(0, QUARTER)]})
    rot, _ = fk.Curves(curves, rig([-1, 0, 1]), tracks={2: 1}).pose(0)
    assert rot[:, 0] == pytest.approx([0.0, 0.0, math.pi / 2])


def test_world_and_deform():
    fk_rig = rig([-1, 0], [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)])
    world = fk.world_matrices(fk_rig, clip({ROT_Z: [(0, QUARTER)]}), 0)
    assert world[1, :3, 3] == pytest.approx([0.0, 10.0, 0.0])
    deform = fk.deform_matrices(fk_rig, clip({ROT_Z: [(0, QUARTER)]}), 0)
    skin = fk.Skin([(20.0, 0.0, 0.0), (5.0, 0.0, 0.0)], [[(1, 1.0)], [(0, 0.5), (1, 0.5)]], 2)
    assert skin.apply(deform) == pytest.approx(np.array([[0.0, 20.0, 0.0], [0.0, 5.0, 0.0]]))
    assert list(skin.dominant()) == [1, 0]


def test_attach():
    """A joint posed as its carrier skins as it, moved by the carrier's bind less its own."""
    fk_rig = rig([-1, 0, -1], [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 0.0, 50.0)])
    world = fk.world_matrices(fk_rig, clip({ROT_Z: [(0, QUARTER)]}, {}, {}), [0, 0])
    got = fk.attach(world, [(2, 1)])
    assert np.array_equal(got[:, 2], world[:, 1]) and np.array_equal(got[:, :2], world[:, :2])
    offset = np.eye(4)
    offset[:3, 3] = fk_rig.bind_joints[1] - fk_rig.bind_joints[2]
    assert np.allclose(fk_rig.deform(got)[:, 2], fk_rig.deform(got)[:, 1] @ offset)
    assert np.array_equal(fk.attach(world, []), world)


def test_bind_deform_is_identity():
    fk_rig = rig([-1, 0, 1])
    assert np.allclose(fk_rig.deform(fk_rig.bind_world), np.eye(4))


def test_unskinned_vertex_stays():
    skin = fk.Skin([(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)], [[(0, 0.0), (1, 0.0)], [(-1, 1.0)]], 2)
    assert list(skin.dominant()) == [-1, -1]
    deform = np.tile(np.eye(4), (2, 1, 1))
    deform[:, :3, 3] = 100.0
    assert np.array_equal(skin.apply(deform), skin.positions)


def test_normals_ignore_translation():
    skin = fk.Skin([(0.0, 0.0, 0.0)], [[(0, 1.0)]], 1)
    deform = np.eye(4)[None].copy()
    deform[0, :3, 3] = 50.0
    deform[0, :3, :3] = fk.euler_xyz([0.0, 0.0, math.pi / 2])
    assert skin.apply_normals(deform, [(2.0, 0.0, 0.0)]) == pytest.approx(
        np.array([[0.0, 1.0, 0.0]])
    )


def test_rig_clip_joins_parts():
    bones = [Bone(parent=index - 1, stream=stream) for index, stream in enumerate([0, 0, 1, 2])]
    body, head = clip({ROT_X: [(0, 1)]}, {ROT_X: [(0, 2)]}), clip({ROT_X: [(0, 3)]})
    anim = Anim([[body], [None], [head], [None]])
    whole = fk.rig_clip(anim, 0, Skeleton(bones))
    assert whole is not None
    assert [track.channels[0].keyframes[0].value for track in whole.tracks[:3]] == [1, 2, 3]
    assert whole.tracks[3].channels == []
    assert fk.rig_clip(Anim([[None], [None], [None]]), 0, Skeleton(bones)) is None


def test_tigrex_parts(game):
    """The game's own split: part k's clips hold one track per joint of `Bone.stream` k."""
    pac = Pac.from_bytes(game.read(files.monster_pac(75)))
    skeleton, pack = Skeleton.from_bytes(pac.entries[0]), Anim.from_bytes(pac.entries[3])
    width = Counter(bone.stream for bone in skeleton.bones[: skeleton.params[1]])
    for part, part_width in width.items():
        clips = [curves for curves in pack.streams[PART_STREAMS * part] if curves is not None]
        assert clips and {len(clip.tracks) for clip in clips} == {part_width}
    odd = [clip for stream in pack.streams[1::PART_STREAMS] for clip in stream if clip is not None]
    assert not odd


def test_size_multiplies_down_the_chain():
    """A size scales the joint along its own axes and its children's offsets, and never shears."""
    chain = rig([-1, 0, 1], [(0.0, 0.0, 0.0), (0.0, 10.0, 0.0), (0.0, 10.0, 0.0)])
    sizes = [(1.0, 2.0, 1.0), (1.0, 3.0, 1.0), (1.0, 1.0, 1.0)]
    turned = [(0.0, 0.0, 0.0), (0.0, 0.0, math.pi / 2), (0.0, 0.0, 0.0)]
    world = chain.world(turned, size=sizes)
    assert np.allclose(world[:, :3, 3], [(0, 0, 0), (0, 20, 0), (-60, 20, 0)])
    assert np.allclose(np.linalg.norm(world[:, :3, :3], axis=1), [(1, 2, 1), (1, 6, 1), (1, 6, 1)])
    assert np.allclose(world[2, :3, 0] @ world[2, :3, 1], 0)
    assert np.array_equal(chain.world(turned), chain.world(turned, size=np.ones((3, 3))))


def test_size_channel():
    grown = clip({0x002: [(0, 16), (10, 48)]}, {})
    curves = fk.Curves(grown, rig([-1, 0]))
    assert np.allclose(curves.size([0, 5, 10])[:, 0, 1], [1, 2, 3])
    assert np.allclose(curves.size(10)[1], 1) and curves.size(10)[0, 0] == 1
    assert np.allclose(fk.world_matrices(rig([-1, 0]), grown, 10)[1, 1, 1], 3)
