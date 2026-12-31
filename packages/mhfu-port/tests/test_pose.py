# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober

import pytest
from mhfu import checkout
from mhfu.files import monster_pac
from mhfu_port import build, layout, manifest, mesh, motion, p3monster, pose, verify
from mhfu_port.cli import main
from mhfu_port.mesh import Part, Skinned
from mhp_formats import Channel, Clip, Keyframe, Pac, Track, fu
from mhp_formats.anim import quantize
from mhp_formats.skeleton import Bone, Skeleton

PORTS = checkout.ports()
TIGREX = 75
ROT_Z, LOC_Y = 0x020, 0x080
FRAMES = 8
QUARTER = 4096
"""A raw rotation of 90 degrees."""
# the donor: a root, a hip and a leg hanging 100 units down; the port puts a pad above them and
# a joint the animation does not reach below them
DONOR = Skeleton([Bone(), Bone(parent=0, position=(0.0, 100.0, 0.0))])
DONOR.bones.append(Bone(parent=1, position=(0.0, -100.0, 0.0)))
PORT = Skeleton([Bone(), Bone(parent=0), Bone(parent=1, position=(0.0, 100.0, 0.0))], [0, 4])
PORT.bones += [
    Bone(parent=2, position=(0.0, -100.0, 0.0)),
    Bone(parent=3, position=(0.0, -50.0, 0.0)),
]
RECORD_OF = {0: 0, 1: 1}
"""Donor bone -> track: the leg carries no record."""


def swing(turn=QUARTER, lift=0.0):
    """The root raised by `lift`, the hip turning `turn` about z."""
    root = Track([Channel(LOC_Y, [Keyframe(quantize("loc", lift), 0)])])
    hip = Track([Channel(ROT_Z, [Keyframe(0, 0), Keyframe(turn, FRAMES)])])
    return Clip([root, hip])


def ported(*clips):
    """The port's clips: donor tracks one joint down, the pad and the leg resting."""
    rest = motion.rest(FRAMES)
    anim = fu.Anim(
        [
            [
                None if source_clip is None else Clip([rest, *source_clip.tracks, rest])
                for source_clip in clips
            ]
        ]
    )
    positions = [(0.0, 100.0, 0.0), (0.0, 0.0, 0.0), (0.0, 50.0, 0.0), (5.0, -50.0, 0.0)]
    part = Part(positions, [], [(0.0, 0.0)] * 4, [], [(0, 1, 2), (1, 2, 3)], [], 0)
    skinned = Skinned(part, [[(2, 1.0)], [(3, 1.0)], [(3, 1.0)], [(4, 1.0)]])
    model = mesh.build([skinned], (256.0, 256.0, 256.0), tip=None)
    return verify.Port(Pac([PORT.to_bytes(), model.to_bytes(), b"", anim.to_bytes()]).to_bytes())


def test_compare():
    report = pose.compare(
        ported(None, swing(), swing()), DONOR, {1: swing(), 2: swing()}, RECORD_OF
    )
    assert (report.matched, report.pad, report.compared, report.ok) == (3, 1, 3, True)
    assert [
        (slot_result.slot, slot_result.frame, slot_result.worst) for slot_result in report.slots
    ] == [(1, FRAMES, 0.0), (2, FRAMES, 0.0)]


def test_lift_is_not_a_difference():
    report = pose.compare(ported(None, swing(lift=40.0)), DONOR, {1: swing()}, RECORD_OF)
    (slot_result,) = report.slots
    assert (
        slot_result.lift == pytest.approx(40.0)
        and slot_result.worst == pytest.approx(0.0, abs=1e-9)
        and report.ok
    )


def test_differs():
    report = pose.compare(ported(None, swing(turn=2048)), DONOR, {1: swing()}, RECORD_OF)
    assert not report.ok and report.worst > pose.TOLERANCE


def test_compare_slots():
    report = pose.compare(
        ported(None, swing(), swing(turn=2048)), DONOR, {1: swing(), 2: swing()}, RECORD_OF
    )
    wrong = pytest.approx(76.53668647301795)
    assert report.slots == [
        pose.SlotPose(1, FRAMES, 2, 0.0, 0.0, 0.0, 0.0),
        pose.SlotPose(2, FRAMES, 2, wrong, wrong, wrong, 0.0),
    ]
    assert (report.unmatched, report.absent, report.partial) == ([], [], [])
    assert (report.matched, report.bones, report.worst) == (3, 3, wrong) and not report.ok


def test_no_slot_not_ok():
    assert not pose.compare(ported(None, swing()), DONOR, {}, RECORD_OF).ok


def test_absent_and_partial():
    port = ported(None, swing(), swing())
    port.anim.streams[0][2] = Clip([])  # a slot the host fills in some other part only
    report = pose.compare(port, DONOR, {1: swing(), 2: swing(), 3: swing()}, RECORD_OF)
    assert (report.absent, report.partial) == ([3], [(2, 0, 2)])


def test_refuses_another_rig():
    stranger = Skeleton([Bone(), Bone(parent=0, position=(7.0, 7.0, 7.0))])
    stranger.bones += [Bone(parent=1, position=(3.0, 0.0, 0.0)), Bone(parent=1)]
    with pytest.raises(
        ValueError,
        match="only 1 of 4 donor bones line up with the port's rig: is this the donor the port was",
    ):
        pose.compare(ported(None, swing()), stranger, {1: swing()}, RECORD_OF)


def test_rest_floor():
    floor = pose.rest_floor(ported(None, swing(lift=30.0)))
    # the lower vertex rides a joint the animation does not reach, and does not count
    assert (floor.vertex, floor.joint, floor.height) == (1, 3, pytest.approx(30.0, abs=0.01))


def test_host_floor(data):
    """The control: MHFU's rest pose stands on the origin."""
    floor = pose.rest_floor(verify.Port(data.mhfu.read(monster_pac(TIGREX))))
    assert abs(floor.height) < 5.0


@pytest.mark.parametrize("name", ["brute_tigrex", "zinogre"])
def test_ports_play_their_donor(data, monkeypatch, tmp_path, name):
    """Exactly before thinning, near enough after it."""
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    path = tmp_path / "port.bin"
    path.write_bytes(build.build(port_manifest, data).pac)
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["pose", str(path), "--manifest", str(PORTS / f"{name}.toml"), *games]) == 0

    monkeypatch.setattr(p3monster.thinning, "thin", lambda anim: anim)
    donor_info = p3monster.read(port_manifest.source, data)
    out = build.build(port_manifest, data)
    report = pose.compare(
        verify.Port(out.pac),
        donor_info.skeleton,
        layout.clips(out.layout, donor_info.clips),
        p3monster.record_map(donor_info, port_manifest.build),
    )
    assert report.worst <= 0.5 and {round(slot_result.lift, 1) for slot_result in report.slots} == {
        port_manifest.build.ground_lift
    }
    assert len(report.slots) == len(out.layout.entries) and not report.absent and not report.partial
