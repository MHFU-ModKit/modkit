# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.files import monster_pac
from mhfu_port import constraints, mesh, motion
from mhfu_port.constraints import ConstraintError
from mhfu_port.mesh import Part, Skinned
from mhfu_port.model import ANIMATION, MODEL, SKELETON
from mhp_formats import Channel, Clip, Keyframe, Track, fu, pmo
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

ROT_X, SCL_X = 0x008, 0x200
FRAMES = 8
# a body of three joints and a head of two hanging off joint 1; a root past the animated ones
PARENTS = [-1, 0, 1, 1, 3, -1]
STREAMS = [0, 0, 0, 1, 1, 0]
ANIMATED = 5
BIG_MONSTERS = range(6111, 6160)


def skeleton(parents=PARENTS, streams=STREAMS, animated=ANIMATED):
    bones = [
        Bone(parent=parent, stream=stream) for parent, stream in zip(parents, streams, strict=True)
    ]
    return Skeleton(bones, [0, animated])


def clip(tracks):
    return Clip([motion.rest(FRAMES) for _ in range(tracks)])


def anim(body=3, head=2):
    """Parts 0 and 1 in streams 0 and 2; the odd streams a second set, as many natives have."""
    return fu.Anim([[clip(body)], [clip(body)], [clip(head)], [None]])


def model(joints=(0, 1, 3), vertices=3):
    part = Part([(0.0, 0.0, 0.0)] * vertices, [], [(0.0, 0.0)] * vertices, [], [], [], 0)
    rows = [[(joints[vertex % len(joints)], 1.0)] for vertex in range(vertices)]
    return mesh.build([Skinned(part, rows)], (1.0, 1.0, 1.0), tip=None)


def codes(**parts):
    given = {"model": model(), "skeleton": skeleton(), "anim": anim(), **parts}
    return sorted({issue.code for issue in constraints.validate(**given)})


def test_clean():
    assert codes() == []
    assert constraints.runs(skeleton()) == [(0, 3), (1, 2)]
    assert constraints.animated(Skeleton([Bone()] * 4)) == 4


@pytest.mark.parametrize(
    ("parts", "code"),
    [
        ({"skeleton": skeleton(parents=[-1, 2, 0, 1, 3, -1])}, "PARENT_ORDER"),
        ({"skeleton": skeleton(animated=9)}, "ROOTS"),
        ({"skeleton": skeleton(parents=[-1, 0, 1, 1, 3, 0])}, "ROOTS"),
        (
            {"skeleton": skeleton(streams=[0, 1, 0, 1, 1, 0]), "anim": anim(body=2, head=3)},
            "STREAM_RUNS",
        ),
        ({"skeleton": skeleton(parents=[-1, 0, 1, 1, 0, -1])}, "STREAM_SUBTREE"),
        ({"anim": anim(head=3)}, "PARTITION"),
        ({"anim": fu.Anim([[clip(3)], []])}, "PARTITION"),
        ({"anim": fu.Anim([[clip(3), Clip([])], [], [clip(2)]])}, "NO_TRACKS"),
        ({"model": model(joints=(0, 7))}, "PALETTE_JOINT"),
    ],
)
def test_errors(parts, code):
    assert codes(**parts) == [code]


def _keyed(*channels):
    single_clip = clip(3)
    single_clip.tracks[1] = Track(list(channels))
    return fu.Anim([[single_clip], [], [clip(2)]])


@pytest.mark.parametrize(
    ("channels", "code"),
    [
        ([Channel(SCL_X, [Keyframe(256, 0)])], "SCALE_CHANNEL"),
        ([Channel(ROT_X, [Keyframe(0, 0)]), Channel(ROT_X, [Keyframe(0, 0)])], "DUPLICATE_CHANNEL"),
        ([Channel(ROT_X, [Keyframe(0, -1)])], "NEGATIVE_FRAME"),
        ([Channel(ROT_X, [Keyframe(0, 4), Keyframe(0, 2)])], "FRAME_ORDER"),
        ([Channel(ROT_X, [])], "EMPTY_CHANNEL"),
    ],
)
def test_channels(channels, code):
    assert codes(anim=_keyed(*channels)) == [code]


def test_empty_group_and_template():
    assert codes(model=model(vertices=0)) == ["EMPTY_GROUP"]
    other = skeleton(parents=[-1, 0, 1, 1, 2, -1])
    assert [issue.code for issue in constraints.validate(skeleton=skeleton(), template=other)] == [
        "TEMPLATE"
    ]


def test_check():
    warned = constraints.check(model(), skeleton(), _keyed(Channel(ROT_X, [])))
    assert [issue.level for issue in warned] == ["warn"]
    with pytest.raises(ConstraintError, match="PARTITION: stream 2 carries") as error:
        constraints.check(anim=anim(head=4), skeleton=skeleton())
    assert [issue.code for issue in error.value.errors] == ["PARTITION"]


def test_big_monsters(data):
    """Every big monster of the game, the Tigrex included, keeps every rule."""
    for file_id in [*BIG_MONSTERS, monster_pac(75)]:
        entries = Pac.from_bytes(data.mhfu.read(file_id)).entries
        model = pmo.Pmo.from_bytes(entries[MODEL])
        skeleton = Skeleton.from_bytes(entries[SKELETON])
        anim = fu.Anim.from_bytes(entries[ANIMATION])
        assert constraints.validate(model, skeleton, anim) == [], file_id
