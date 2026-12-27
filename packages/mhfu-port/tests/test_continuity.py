# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import pytest
from mhfu import checkout
from mhfu_port import continuity, fk, manifest
from mhfu_port.data import Data
from mhfu_port.testing import skeleton
from mhp_formats.anim import Channel, Clip, Keyframe, Track, quantize

PORTS = checkout.ports()
ROT = (0x008, 0x010, 0x020)


def turn(axis: int, degrees: float) -> Channel:
    return Channel(ROT[axis], [Keyframe(quantize("rot", math.radians(degrees)), 0)])


def held(channels: list[Channel], frames: int) -> Track:
    """Each channel at its first key's value from frame 0 to `frames`."""
    return Track(
        [
            Channel(
                channel.bit, [channel.keyframes[0], channel.keyframes[0]._replace(frame=frames)]
            )
            for channel in channels
        ]
    )


def clip(body: list[Channel], limb: list[Channel], frames: int = 10) -> Clip:
    """A clip whose joints 2 and 3 hold the given channels."""
    return Clip([Track(), Track(), held(body, frames), held(limb, frames)])


def moveset(**poses: tuple[float, float]) -> dict[int, Clip]:
    """Clip i holds the body at x degrees and the limb at y degrees about x."""
    return {
        int(name[1:]): clip([turn(0, body_angle)], [turn(0, limb_angle)])
        for name, (body_angle, limb_angle) in poses.items()
    }


def test_a_clip_fits_itself_best_and_a_rotated_one_worse():
    ends = continuity.ends(moveset(c1=(0, 0), c2=(0, 0), c3=(0, 90), c4=(90, 90)), skeleton())
    got = dict(continuity.fits_after(ends, 1))
    assert got[2] == pytest.approx(0.0) and got[3] == pytest.approx(45.0)
    assert got[4] == pytest.approx(90.0), "both joints turn 90 degrees"
    assert [clip_id for clip_id, _ in continuity.fits_after(ends, 1)] == [2, 3, 4]
    assert continuity.fits_after(ends, 1, top=1) == [(2, pytest.approx(0.0, abs=1e-6))]


def test_equal_scores_go_nearest_first():
    ends = continuity.ends(moveset(c1=(0, 0), c9=(0, 0), c3=(0, 0), c2=(0, 0)), skeleton())
    assert [clip_id for clip_id, _ in continuity.fits_after(ends, 1)] == [2, 3, 9]


def test_the_body_heading_is_not_a_difference():
    still = clip([turn(0, 30)], [turn(0, 10)])
    faced = clip([turn(0, 30), turn(1, 70)], [turn(0, 10)])  # the same pose, turned about y
    ends = continuity.ends({1: still, 2: faced}, skeleton())
    assert dict(continuity.fits_after(ends, 1))[2] < 1.0


def test_the_end_poses_are_the_clips_ends():
    start = Track([Channel(ROT[0], [Keyframe(0, 0), Keyframe(quantize("rot", math.pi / 2), 8)])])
    swing = Clip([Track(), Track(), start, Track()])
    rest = clip([turn(0, 0)], [])
    ends = continuity.ends({1: swing, 2: rest, 3: clip([turn(0, 90)], [])}, skeleton())
    after_swing, before_swing = (
        dict(continuity.fits_after(ends, 1)),
        dict(continuity.fits_after(ends, 2)),
    )
    assert after_swing[3] == pytest.approx(0.0, abs=0.1), "the swing ends where 3 begins"
    assert before_swing[1] == pytest.approx(0.0), "and begins where the rest ends"


def test_a_clip_is_posed_at_the_frame_it_stands_at():
    start = Track([Channel(ROT[0], [Keyframe(0, 0), Keyframe(quantize("rot", math.pi / 2), 8)])])
    swing = Clip([Track(), Track(), start, Track()])
    poses = continuity.Poses({1: swing, 2: clip([turn(0, 0)], [])}, skeleton())
    assert poses.apart((1, 8), (1, 8)) == pytest.approx(0.0, abs=1e-6)
    whole, half = poses.apart((1, 8), (2, 0)), poses.apart((1, 4), (2, 0))
    assert 0 < half < whole and poses.apart((2, 0), (1, 4)) == pytest.approx(half)


def test_the_heading_is_the_turn_a_clip_holds():
    faced = clip([turn(0, 30), turn(1, 70)], [turn(0, 10)])
    poses = continuity.Poses({1: clip([turn(0, 30)], [turn(0, 10)]), 2: faced}, skeleton())
    assert math.degrees(poses.heading(1, 0)) == pytest.approx(0.0, abs=0.1)
    assert math.degrees(poses.heading(2, 0)) == pytest.approx(70.0, abs=0.1)


def test_curves_stand_in_for_clips_and_an_unknown_clip_is_refused():
    clips = moveset(c1=(0, 0), c2=(0, 40))
    rig = fk.Rig.from_skeleton(skeleton())
    given = continuity.ends(
        {clip_id: fk.Curves(clip, rig) for clip_id, clip in clips.items()}, skeleton()
    )
    assert continuity.fits_after(given, 1) == continuity.fits_after(
        continuity.ends(clips, skeleton()), 1
    )
    with pytest.raises(KeyError):
        continuity.fits_after(given, 7)
    assert continuity.ends({}, skeleton()).ids == ()


def test_words():
    assert [continuity.word(x) for x in (0.0, 10.0, 15.0, 20.0, 31.0)] == [
        "good",
        "good",
        "fair",
        "fair",
        "poor",
    ]


def test_neighbours():
    ids = [101, 103, 104, 200, 201, 230, 231, 232, 5]
    assert continuity.neighbours(231, ids) == [230, 232, 201, 200, 104, 103, 101, 5]
    assert continuity.neighbours(103, [103, 101, 104, 5]) == [104, 101, 5]


# ---- the Zinogre's donor (MHP3RD_DATA) ----


@pytest.fixture(scope="module")
def zinogre(data: Data) -> continuity.Ends:
    return continuity.donor_ends(manifest.load(PORTS / "zinogre.toml"), data)


def rank(ends: continuity.Ends, first_id: int, second_id: int) -> int:
    return [clip_id for clip_id, _ in continuity.fits_after(ends, first_id)].index(second_id) + 1


@pytest.mark.parametrize("first_id, second_id", [(218, 219), (219, 220), (221, 222), (222, 223)])
def test_the_backflip_parts_chain(zinogre, first_id, second_id):
    assert rank(zinogre, first_id, second_id) <= 3


def test_the_flinch_roll_parts_chain_crossed(zinogre):
    """The donor's part 2s are crossed with its part 1s: 103 (_left_) ends where 108 (_right_)
    begins, 4 degrees off, and 107 is 42 off."""
    names = {103: "flinch_roll_left_part_1", 108: "flinch_roll_right_part_2"}
    assert rank(zinogre, 103, 108) <= 3 and rank(zinogre, 104, 107) <= 3, names
    assert dict(continuity.fits_after(zinogre, 103))[108] < continuity.GOOD


@pytest.mark.parametrize("side", ["left", "right"])
def test_the_topple_steps_meet(zinogre, side):
    """Fall, lie, get up: each step starts where the last ended, and the last ends upright."""
    port_manifest = manifest.load(PORTS / "zinogre.toml")
    ids = [
        port_manifest.clips[port_manifest.moves[f"topple_{side}{suffix}"].clip].source
        for suffix in ("", "_2", "_3")
    ]
    for first_id, second_id in zip(ids, ids[1:], strict=False):
        assert dict(continuity.fits_after(zinogre, first_id))[second_id] < continuity.GOOD, (
            first_id,
            second_id,
        )
    idle = port_manifest.clips["idle"].source
    assert dict(continuity.fits_after(zinogre, ids[-1]))[idle] < continuity.GOOD


def test_the_whole_moveset_ranks_fast(zinogre):
    import time

    start_time = time.perf_counter()
    for clip_id in zinogre.ids:
        continuity.fits_after(zinogre, clip_id)
    assert time.perf_counter() - start_time < 1.0
