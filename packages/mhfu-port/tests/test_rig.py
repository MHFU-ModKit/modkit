# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib

import pytest
from mhfu import files
from mhfu_port import fk, rig
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

# root, hip, spine; the head (3, 4) sits in mid order at +Z, the tail (7, 8) at -Z
PARENTS = [-1, 0, 1, 2, 3, 2, 2, 1, 7, 5]
LOCAL = [
    (0.0, 0.0, 0.0),
    (0.0, 10.0, 0.0),
    (0.0, 0.0, 10.0),
    (0.0, 0.0, 10.0),
    (0.0, 0.0, 10.0),
    (5.0, -10.0, 0.0),
    (-5.0, -10.0, 0.0),
    (0.0, 0.0, -10.0),
    (0.0, 0.0, -10.0),
    (0.0, -5.0, 0.0),
]
ORDER = [0, 1, 2, 5, 6, 9, 3, 4, 7, 8]


def skeleton(parents, local, animated=None):
    bones = [Bone(parent=parent, position=x) for parent, x in zip(parents, local, strict=True)]
    return Skeleton(bones, [0, len(bones) if animated is None else animated])


def donor():
    """The rig above plus a tail tip past the animated bones: root 10, then 11 and 12 at the
    tail's 7 and 8 less (0, 10, -40)."""
    tip = [(0.0, 0.0, 0.0), (0.0, 0.0, 30.0), (0.0, 0.0, -10.0)]
    return skeleton([*PARENTS, -1, 10, 11], [*LOCAL, *tip], animated=10)


def host():
    """Three origin joints, then a body."""
    return skeleton([-1, 0, 1, 2], [(0.0, 0.0, 0.0)] * 3 + [(0.0, 10.0, 0.0)])


def test_partition():
    assert rig.partition(PARENTS, fk.bind_world(PARENTS, LOCAL), 10) == ([6, 2, 2], ORDER)
    moved = rig.reorder(PARENTS, ORDER)
    assert all(parent < index for index, parent in enumerate(moved))
    again = rig.partition(moved, fk.bind_world(moved, [LOCAL[index] for index in ORDER]), 10)
    assert again == ([6, 2, 2], list(range(10)))


def test_partition_small():
    assert rig.partition([-1, 0], [(0.0, 0.0, 0.0)] * 2, 2) == ([2], [0, 1])


def test_reorder():
    assert rig.reorder([-1, 0, 0, 1], [0, 2, 1, 3]) == [-1, 0, 0, 2]


def test_from_donor():
    built_rig = rig.from_donor(donor(), host(), 10)
    pad = 2  # the host's origin chain is 3 joints, the donor's 1
    assert (built_rig.lead_pad, built_rig.streams, built_rig.animated) == (pad, [8, 2, 2], 12)
    assert built_rig.joint_of == {old: pad + new for new, old in enumerate([*ORDER, 10, 11, 12])}
    assert built_rig.parents[:3] == [-1, 0, 1] and built_rig.parents[12:] == [-1, 12, 13]
    assert all(parent < index for index, parent in enumerate(built_rig.parents))
    assert built_rig.bind[13] == (0.0, 0.0, 30.0)
    assert built_rig.tip == rig.Tip(((12, 10), (13, 10), (14, 11)), (0.0, 10.0, -40.0))
    built_skeleton = built_rig.skeleton
    assert built_skeleton.params == [0, 12]
    assert [bone.stream for bone in built_skeleton.bones] == [0] * 8 + [1] * 2 + [2] * 2 + [3] * 3
    assert Skeleton.from_bytes(built_skeleton.to_bytes()) == built_skeleton


def test_links():
    bones = rig.from_donor(donor(), host(), 10).skeleton.bones
    for joint, bone in enumerate(bones):
        kids = [index for index, child in enumerate(bones) if child.parent == joint]
        assert bone.child == (kids[0] if kids else -1)
        for earlier, later in zip(kids, kids[1:], strict=False):
            assert bones[earlier].sibling == later
    assert {bone.sibling for bone in bones if bone.parent == -1} == {-1}


def test_from_donor_clamps():
    body = skeleton(PARENTS, LOCAL)
    assert rig.from_donor(body, host(), 0).animated == 12
    assert rig.from_donor(body, host(), 99).animated == 12
    tipless = rig.from_donor(body, host(), 10)
    assert (tipless.tip, tipless.animated, tipless.skeleton.params) == (None, 12, [0])


@pytest.mark.parametrize("animated", [9, 13])
def test_from_donor_root_elsewhere(animated):
    with pytest.raises(ValueError, match="roots at bones"):
        rig.from_donor(donor(), host(), animated)


def test_tip_of():
    built_rig = rig.from_donor(donor(), host(), 10)
    assert (
        rig.tip_of(built_rig.skeleton) == built_rig.tip
        and built_rig.tip is not None
        and built_rig.tip.joints == [12, 13, 14]
    )
    built_skeleton = built_rig.skeleton
    built_skeleton.bones[14].position = (
        0.0,
        0.0,
        -11.0,
    )  # 1 unit off the tail: no one offset pairs
    with pytest.raises(ValueError, match="no one offset"):
        rig.tip_of(built_skeleton)
    assert rig.tip_of(skeleton(PARENTS, LOCAL)) is None
    bare = skeleton([*PARENTS, -1], [*LOCAL, (0.0, 0.0, 0.0)], animated=10)
    assert rig.tip_of(bare) is None


def test_from_donor_order():
    with pytest.raises(ValueError, match="parent"):
        rig.from_donor(skeleton([-1, 2, 0], [(0.0, 0.0, 0.0)] * 3), host(), 3)


def test_from_host():
    host_info = host()
    for bone, stream in zip(host_info.bones, [0, 0, 1, 2], strict=True):
        bone.stream = stream
    built_rig = rig.from_host(host_info)
    assert (built_rig.streams, built_rig.joint_of, built_rig.lead_pad, built_rig.parents) == (
        [2, 1, 1],
        {},
        0,
        [-1, 0, 1, 2],
    )
    assert built_rig.skeleton == host_info and built_rig.skeleton is not host_info
    host_info.bones[3].stream = 5
    with pytest.raises(ValueError, match="stream"):
        rig.from_host(host_info)
    host_info.params = [0]
    with pytest.raises(ValueError, match="count"):
        rig.from_host(host_info)


# our own output, pinned: the skeletons the port ships
BRUTE_TIP = ((44, 42), (45, 42), (46, 43))
ZINOGRE_TIP = ((46, 42), (47, 42), (48, 43), (49, 44), (50, 45))
DONORS = [
    (5248, [31, 9, 4], 1, BRUTE_TIP, 47, "efb17b4a5885387d"),
    (5339, [33, 6, 7], 0, ZINOGRE_TIP, 51, "637067112286b351"),
]


@pytest.mark.parametrize(("model", "streams", "pad", "tip", "joints", "digest"), DONORS)
def test_donor(data, model, streams, pad, tip, joints, digest):
    host = Skeleton.from_bytes(Pac.from_bytes(data.mhfu.read(files.monster_pac(75))).entries[0])
    donor = Skeleton.from_bytes(Pac.from_bytes(data.p3rd.read(model)).entries[0])
    animated = donor.params[1]  # the driven range, as test_records shows
    built_rig = rig.from_donor(donor, host, animated)
    assert (built_rig.streams, built_rig.lead_pad, len(built_rig.parents)) == (streams, pad, joints)
    assert (
        built_rig.tip is not None
        and built_rig.tip.pairs == tip
        and built_rig.parents[tip[0][0]] == -1
    )
    assert built_rig.animated == animated + pad == built_rig.skeleton.params[1]
    assert sorted(built_rig.joint_of) == list(range(len(donor.bones)))
    assert all(parent < index for index, parent in enumerate(built_rig.parents))
    assert hashlib.sha256(built_rig.skeleton.to_bytes()).hexdigest()[:16] == digest


def test_host(data):
    host = Skeleton.from_bytes(Pac.from_bytes(data.mhfu.read(files.monster_pac(75))).entries[0])
    built_rig = rig.from_host(host)
    assert (built_rig.streams, len(built_rig.parents)) == ([31, 9, 5], 48)
    assert built_rig.tip is not None and built_rig.tip.pairs == (
        (45, 43),
        (46, 43),
        (47, 44),
    )  # em75's ATTACH
    assert built_rig.skeleton.to_bytes() == host.to_bytes()


# 0 root, 1 hip; 2 has two leaves (3, 4); 5 is a bare leaf at the extreme; 6 a pair at the other
APPENDAGES = [-1, 0, 1, 2, 2, 1, 1, 6]
HEIGHTS = [0.0, 0.0, 10.0, 20.0, 30.0, 99.0, -50.0, -99.0]
BIND = [(0.0, 0.0, z) for z in HEIGHTS]


def pick_appendage(head: bool, limit: int = 3, taken=(), ceiling: int = len(APPENDAGES)):
    kids = rig._children(APPENDAGES)
    return rig._pick_appendage(APPENDAGES, kids, BIND, limit, set(taken), ceiling, head)


@pytest.mark.parametrize(
    ("head", "limit", "taken", "ceiling", "want"),
    [
        (True, 3, (), 8, {2, 3, 4}),  # the extreme joint 5 is a leaf: the highest pair of subtrees
        (False, 3, (), 8, {6, 7}),  # the extreme joint 7 is a leaf of the subtree above it
        (True, 3, (2,), 8, {6, 7}),  # a taken subtree is passed over
        (True, 3, (2, 6), 8, {5}),  # nothing else fits: the leaf stands
        (True, 2, (), 8, {6, 7}),  # the pair is the only subtree of two
        (True, 3, (), 5, {2, 3, 4}),
        (True, 3, (), 4, {3}),  # every subtree of two reaches the ceiling: the leaf stands
        (True, 1, (), 8, {5}),
        (True, 3, tuple(range(8)), 8, set()),
    ],
)
def test_pick_appendage(head, limit, taken, ceiling, want):
    assert pick_appendage(head, limit, taken, ceiling) == want
