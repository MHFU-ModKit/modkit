# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace

import pytest
from mhfu.steering import ALONG, LungePath
from mhfu_port import p3travel
from mhfu_port.p3motion import turned

OFFS = (0x0800, 0x3000, 0x6000, -0x2000, -0x7000)
PATH = tuple((3.0 * index, -40.0 * index) for index in range(8))


def ramp(total: float, low: int, high: int, count: int = 20) -> p3travel.Path:
    """`total` forward between samples `low` and `high`."""
    return tuple(
        (0.0, total * min(1.0, max(0.0, (index - low) / (high - low)))) for index in range(count)
    )


# what the walk tells from the AI frames themselves is none of these
@pytest.mark.parametrize("along", [along for along in ALONG if along not in ("facing", "faced")])
def test_the_frame_a_path_is_one_in_is_found(along):
    paths = {off: p3travel.placed(PATH, along, off) for off in OFFS}
    found = p3travel.frame_of(paths)
    assert found is not None and found[0] == along
    assert p3travel.same(found[1], PATH)


def test_a_path_no_frame_makes_one_has_none():
    paths = {off: tuple((x, z * index) for x, z in PATH) for index, off in enumerate(OFFS)}
    assert p3travel.frame_of(paths) is None


def test_one_bearing_leaves_the_path_as_it_is():
    assert p3travel.frame_of({0x2000: PATH}) == ("start", PATH)


def test_the_worlds_z_is_turned_by_the_yaw_the_monster_faces():
    """A monster a quarter turn to its left of the world's z travels it to its right."""
    ahead = ((0.0, 0.0), (0.0, 100.0))
    (_, (x, z)) = p3travel.placed(ahead, "target_z", -0x4000, 0x4000)
    assert (x, z) == pytest.approx((-100.0, 0.0), abs=1e-6)
    assert p3travel.placed(ahead, "target", 0x4000)[1] == pytest.approx(turned(0.0, 100.0, 0x4000))


def test_paths_of_two_lengths_are_one_where_the_shorter_holds():
    assert p3travel.same(PATH, (*PATH, PATH[-1])) and p3travel.same((), ((0.0, 1.0),))
    assert not p3travel.same(PATH, (*PATH, (500.0, 0.0)))


def test_what_a_near_target_adds_is_a_lunge_that_ends_where_it_adds_nothing():
    """370 back at no distance, less the further it is, none from 350 on."""
    extra = {
        distance: ramp(-370.0 * (1 - distance / 350.0), 3, 13) for distance in (0.0, 150.0, 250.0)
    }
    back = LungePath((8.0, 28.0), 0.0, 350.0, -370.0, 370.0)
    assert p3travel.lunge_of(extra, "target", 0, 2.0) == back
    assert p3travel.lunge_of(extra, "start", 0x2000, 2.0) == replace(back, sight="ahead")


@pytest.mark.parametrize(
    "totals",
    [(-370.0, -370.0, -370.0), (-370.0, -100.0, -90.0), (100.0, 200.0, 300.0)],
    ids=["the same at every distance", "no line", "more the further"],
)
def test_what_no_lunge_says_is_none(totals):
    extra = dict(zip((0.0, 150.0, 250.0), (ramp(total, 3, 13) for total in totals), strict=True))
    assert p3travel.lunge_of(extra, "target", 0, 0.0) is None


def test_a_path_that_is_no_ramp_is_no_lunge():
    bent = tuple((0.0, -370.0 * (index / 19) ** 3) for index in range(20))
    extra = {0.0: bent, 150.0: tuple((x, z * 0.5) for x, z in bent), 250.0: ((0.0, 0.0),)}
    assert p3travel.lunge_of(extra, "target", 0, 0.0) is None


def test_nearer_is_what_a_path_has_more_than_from_afar():
    assert p3travel.nearer({0.0: PATH, 150.0: PATH}, PATH) == {}
    longer = tuple((x, z - 10.0 * index) for index, (x, z) in enumerate(PATH))
    more = p3travel.nearer({0.0: longer, 150.0: PATH}, PATH)
    assert more[0.0][-1] == pytest.approx((0.0, -70.0)) and more[150.0][-1] == (0.0, 0.0)


def test_the_worlds_z_of_what_a_near_target_adds_stands_for_all_of_it():
    off = 0x1000
    kept = p3travel.placed(((0.0, 0.0), (0.0, -200.0)), "target_z", off)
    assert p3travel.toward(kept, "target_z", off)[1] == pytest.approx((0.0, -200.0))
    beside = tuple(turned(x, z, off) for x, z in PATH)
    assert p3travel.same(p3travel.toward(beside, "target", off), PATH)
