# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import numpy as np
import pytest
from mhfu.files import monster_pac
from mhfu_port import build, fk, layout, manifest, motion, travel, verify
from mhfu_port.model import MHFU, MHP3RD, ModelError
from mhfu_studio.monster import inputs
from mhfu_studio.monster.core.scene import Scene, open_scene
from mhfu_studio.monster.render.playback import pose_at, turn_of
from mhp_formats import Pac

NAMES = "\n[clips.walk]\nslot = 1\nframes = 10\nloop = true\n\n[clips.nod]\nslot = 2\nframes = 9\n"


@pytest.fixture
def scene(synthetic_pac, tmp_path):
    path = tmp_path / "file_09999.bin"
    path.write_bytes(synthetic_pac)
    return open_scene(path)


def test_synthetic(scene):
    assert (
        scene.game == MHFU
        and scene.rig.joint_count == 3
        and scene.build_id.startswith("file_09999.bin@")
    )
    (group,) = scene.groups
    assert (
        group.vertex_count == 3
        and group.face_count == 1
        and group.material == 0
        and group.texture == 0
    )
    assert np.allclose(group.positions[1], (0.0, 100.0, 50.0), atol=0.01)
    assert group.uvs.shape == (3, 2) and np.allclose(group.uvs[1], (1.0, 0.0), atol=1e-3)
    (texture,) = scene.textures
    assert (texture.width, texture.height) == (2, 2) and list(texture.rgba[4:8]) == [4, 5, 6, 7]
    assert scene.clip_table() == {1: (10, True), 2: (6, False)}
    walk, head = scene.clips
    assert walk.whole_rig and walk.driven == (0, 1, 2) and walk.tracks == 3
    assert not head.whole_rig and head.driven == (2,) and "are partial" in scene.summary()


def test_pose(scene):
    pose = scene.pose(1, 10)
    assert np.allclose(pose.joints[2], (50.0, 100.0, 0.0), atol=0.05), "joint 1 turned 90 degrees"
    bent = pose.skin(scene.merged)
    assert np.allclose(bent[1], (50.0, 100.0, 0.0), atol=0.05) and np.allclose(
        bent[0], first_position(scene)
    )
    half = scene.pose(2, 3)
    assert np.allclose(half.joints, scene.rig.bind_joints), "a partial clip leaves the rest at bind"
    assert np.allclose(scene.bind_pose().joints, scene.rig.bind_joints)
    assert scene.group_range(0) == (0, 3)


def first_position(scene):
    return scene.groups[0].positions[0]


def test_names(scene, make):
    with pytest.raises(KeyError):
        scene.clip("walk")
    scene.attach_manifest(make(NAMES))
    assert scene.clip("walk").slot == 1 and scene.clip(2).name == "nod"
    assert scene.clip_mismatches() == ["clips.nod: manifest says 9 frames, the PAC has 6"]
    with pytest.raises(KeyError):
        scene.clip(7)


DONOR_NAMES = """
[clips.walk]
slot = 40
source = 1
frames = 10
loop = true

[clips.nod]
slot = 41
source = 2
start = 1
frames = 4
"""


def test_donor_names(scene, make):
    """A donor holds its clips by MHP3rd clip id, and a cut's fingerprint is its entry's."""
    scene.game = MHP3RD
    scene.attach_manifest(make(DONOR_NAMES))
    assert scene.clip("walk").slot == 1 and scene.clip(2).name == "nod"
    assert not scene.clip_mismatches()


def test_refused():
    with pytest.raises(ModelError, match="not a model PAC"):
        Scene.from_bytes(b"\0" * 32, "x")
    with pytest.raises(ModelError, match="no skeleton"):
        Scene.from_bytes(Pac([b"abc" * 8]).to_bytes(), "x")


def test_tigrex(games):
    monster_scene = open_scene(games.mhfu.path(monster_pac(75)))
    assert (
        monster_scene.rig.joint_count,
        len(monster_scene.groups),
        monster_scene.vertex_count,
        len(monster_scene.clips),
    ) == (48, 214, 4128, 64)
    assert [clip.slot for clip in monster_scene.clips if not clip.whole_rig] == [24, 25]
    assert len(monster_scene.textures) == 5 and all(
        group.texture is not None for group in monster_scene.groups
    )
    assert sorted({group.texture for group in monster_scene.groups}) == [0, 1, 2, 3, 4]
    assert monster_scene.tip is not None and monster_scene.tip.pairs == (
        (45, 43),
        (46, 43),
        (47, 44),
    )
    assert monster_scene.tip_groups() == [11, 12]


@pytest.mark.parametrize(("name", "groups"), [("zinogre", [175, 180]), ("brute_tigrex", [86, 87])])
def test_tip(built, name, groups):
    """The tip rides its carriers unless severed; severed, its groups are hidden instead."""
    monster_scene = Scene.from_bytes(built(name), name)
    assert monster_scene.tip is not None and monster_scene.tip_groups() == list(
        range(groups[0], groups[1] + 1)
    )
    for world in (
        monster_scene.bind_pose().world,
        pose_at(monster_scene, monster_scene.clip(1), 10.0).world,
    ):
        assert all(
            np.array_equal(world[first_joint], world[second_joint])
            for first_joint, second_joint in monster_scene.tip.pairs
        )
    assert not monster_scene.hidden()
    monster_scene.severed = True
    assert monster_scene.hidden() == set(range(groups[0], groups[1] + 1))
    assert np.array_equal(monster_scene.bind_pose().world, monster_scene.rig.bind_world)


@pytest.mark.parametrize(
    ("name", "joints", "groups", "vertices", "pad"),
    [("zinogre", 51, 181, 4336, 0), ("brute_tigrex", 46, 88, 2862, 1)],
)
def test_donor_matches_port(games, monkeypatch, ports, name, joints, groups, vertices, pad):
    """The donor read as the porter reads it is the geometry the port carries, and the port
    plays its donor's moveset joint for joint as the game draws it: below its root, about the
    body joint, the donor turned to start facing YAW, standing `ground_lift` higher; within 0.2
    units, as a rotation key holds a 16384th of a turn, before its clips are thinned."""
    monkeypatch.setattr(build.thinning, "thin", lambda anim, keep=None: anim)
    port_manifest = manifest.load(ports / f"{name}.toml")
    src = Scene.from_manifest(port_manifest, side="source", data=games)
    pac = build.build(port_manifest, games).pac
    port = Scene.from_bytes(pac, name, manifest=port_manifest)
    host = inputs.host_anim(port_manifest, games)
    lay = layout.for_manifest(port_manifest, inputs.donor_clips(port_manifest, games), host)
    played = layout.clips(lay, {source_clip.slot: source_clip.source for source_clip in src.clips})
    tracks = {source_clip.slot: source_clip.joint_tracks for source_clip in src.clips}
    assert src.game == MHP3RD and src.rig.joint_count == joints and src.record_to_bone
    assert not src.clip_mismatches()
    assert (
        (len(src.groups), src.vertex_count)
        == (len(port.groups), port.vertex_count)
        == (
            groups,
            vertices,
        )
    )
    for source_points, port_points in zip(src.groups, port.groups, strict=True):
        assert (
            np.allclose(source_points.positions, port_points.positions, atol=1e-6)
            and source_points.texture == port_points.texture
        )
    correspondence = verify.correspondence(src.skeleton, port.skeleton)
    assert correspondence.pad == pad
    root = travel.root(port.skeleton)
    body = port.skeleton.bones[root].child
    anchor = next(bone for bone, joint in correspondence.tree.items() if joint == body)
    source_bones = np.array(
        sorted(bone for bone, joint in correspondence.tree.items() if joint not in (0, root))
    )
    port_bones = np.array([correspondence.tree[bone] for bone in source_bones])
    worst, compared = 0.0, 0
    for entry, clip in played.items():
        port_clip = port._by_slot[entry]
        assert port_clip.whole_rig
        turn = turn_of(port, port_clip)
        turn_angle = -turn.keys[0] / travel.TURN * math.tau if turn else 0.0
        face = np.array(
            [
                [math.cos(turn_angle), 0, -math.sin(turn_angle)],
                [0, 1, 0],
                [math.sin(turn_angle), 0, math.cos(turn_angle)],
            ]
        )
        want, frame_count = (
            fk.Curves(clip, src.rig, tracks[lay.entries[entry]]),
            motion.frames(clip),
        )
        for frame in (frame_count // 4, frame_count // 2):
            source_points = src.rig.world(*want.pose(float(frame)))[:, :3, 3] @ face
            port_points = pose_at(port, port_clip, frame).joints
            lift = port_points[body, 1] - source_points[anchor, 1]
            off = (source_points[source_bones] - source_points[anchor]) - (
                port_points[port_bones] - port_points[body]
            )
            worst = max(
                worst,
                float(np.linalg.norm(off, axis=1).max()),
                abs(lift - port_manifest.build.ground_lift),
            )
            compared += 1
    assert compared == 2 * len(played) and worst < 0.2, (compared, worst)


def test_manifest_port(games, ports):
    monster_scene = open_scene(ports / "zinogre.toml", data=games)
    assert monster_scene.build_id.startswith("zinogre.bin@") and not monster_scene.clip_mismatches()
    assert monster_scene.clip("welcome_howl").slot == 2
