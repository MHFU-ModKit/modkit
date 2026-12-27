# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's fights beside the original's: donor clips, their way, and the four measures."""

import json
import math
import random
from statistics import median

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu_live import hits
from mhfu_live.hits import Place
from mhfu_port.continuity import Poses
from mhfu_port.layout import Layout
from mhfu_port.testing import skeleton
from mhfu_studio.rating import original
from mhfu_studio.rating.flow import ClipPlay, Fight, Monster, Spawn
from mhfu_studio.rating.original import Shown, Step
from mhp_formats import anim

EAST = 0x4000
"""A quarter turn: the monster faces +x."""


def play(
    entry, began=0.0, ended=1.0, start=(0, 0, 0), stop=(0, 0, 0), away=100.0, spawns=0, size=1.0
):
    places = [
        Place(east, north, yaw, east + away, north, size) for east, north, yaw in (start, stop)
    ]
    built = [Spawn(1, 0.0)] * spawns
    return ClipPlay(entry, 0.0, 60.0, 0, began, ended, 60.0, built, *places)


def turning(first, last):
    """A clip whose body turns from `first` to `last` degrees about y over 60 frames."""
    keys = [
        anim.Keyframe(anim.quantize("rot", math.radians(angle)), frame)
        for angle, frame in ((first, 0), (last, 60))
    ]
    return anim.Clip([anim.Track(), anim.Track(), anim.Track([anim.Channel(0x010, keys)])])


def shown(plays, clips=None, placed=None):
    monster = Monster(b"", Poses(clips or {}, skeleton()), placed=placed)
    return original.shown(Fight(plays, monster, 60.0))


@pytest.mark.parametrize(
    ("start", "stop", "ahead", "aside", "turn"),
    [
        ((0, 0, 0), (0, 300, 0), 300, 0, 0),
        ((50, 50, EAST), (350, 50, EAST), 300, 0, 0),
        ((0, 0, EAST), (0, 300, 0), 0, -300, -90),
        ((0, 0, 0xF000), (0, 0, 0x1000), 0, 0, 45),
    ],
    ids=["ahead", "faces east", "turns back", "over the wrap"],
)
def test_a_step_is_in_the_monsters_frame(start, stop, ahead, aside, turn):
    (step,) = shown([play(7, start=start, stop=stop)]).steps
    assert (step.ahead, step.aside, step.turn) == pytest.approx((ahead, aside, turn), abs=1e-6)


def test_a_way_is_over_the_monsters_size():
    (step,) = shown([play(7, stop=(0, 300, 0), size=0.5)]).steps
    assert step.ahead == 600


def test_a_turn_the_clip_holds_is_one_yaw_makes():
    """MHP3rd leaves a turn in the clip, a port puts it on YAW: from the same facing, one step."""
    back = turning(0.0, 180.0)
    (original_step,) = shown([play(7, stop=(0, 300, 0))], {7: back}).steps
    (ported_step,) = shown([play(7, stop=(0, 300, 0x8000))], {7: turning(0.0, 0.0)}).steps
    assert original_step == pytest.approx(ported_step, abs=0.1)


def test_a_way_is_off_where_the_body_faces():
    (step,) = shown([play(7, stop=(300, 0, 0))], {7: turning(90.0, 90.0)}).steps
    assert (step.ahead, step.aside, step.turn) == pytest.approx((300, 0, 0), abs=0.5)


@pytest.mark.parametrize(("away", "band"), [(499, "near"), (500, "mid"), (1000, "far")])
def test_the_band_is_where_the_hunter_stood_at_the_start(away, band):
    assert shown([play(7, away=away)]).steps[0].band == band


def test_the_pieces_of_a_cut_clip_are_one_step():
    placed = Layout({4: 111, 5: 111, 6: 20}, cuts={4: (0, 2), 5: (2, 90)})
    first = play(4, 0.0, 1.0, stop=(0, 10, 0), spawns=1)
    second = play(5, 1.0, 3.0, start=(0, 10, 0), stop=(0, 40, 0), spawns=1)
    found = shown([first, second, play(6), second, play(99), play(None)], placed=placed)
    assert [step.clip for step in found.steps] == [111, 20, 111]
    assert (found.steps[0].ahead, found.steps[0].seconds, found.steps[0].attacks) == (40, 3.0, 2)


def step(clip, band="near", ahead=0.0, turn=0.0, attacks=0, seconds=2.0):
    return Step(clip, seconds, band, ahead, 0.0, turn, attacks)


def fight(rng, weights=(5, 3, 2), scale=1.0, turn=0.0, seconds=300.0, steps=150):
    """A made-up monster: clip n carries it about 200 n."""
    clips = rng.choices((1, 2, 3), weights, k=steps)
    return Shown(
        [
            step(clip, ahead=scale * (200 * clip + rng.gauss(0, 5)), turn=turn, attacks=clip == 3)
            for clip in clips
        ],
        seconds,
    )


@pytest.fixture
def originals():
    rng = random.Random(1)
    return [fight(rng) for _ in range(5)]


def test_an_original_fight_is_like_the_others(originals):
    """Held against the rest, the oddest one is at 1 and none is past it."""
    for name in original.MEASURES:
        values = [
            original.likeness(name, [one], [two for two in originals if two is not one]).values[0]
            for one in originals
        ]
        assert min(values) < 1.2, name


@pytest.mark.parametrize(
    ("fault", "caught"),
    [
        ({}, set()),
        ({"weights": (1, 3, 6)}, {"move_mix", "move_order", "pace"}),
        ({"scale": 0.5}, {"move_path"}),
        ({"turn": 90.0}, {"move_path"}),
        ({"seconds": 450.0}, {"pace"}),
    ],
    ids=["none", "other moves", "half the way", "turned", "slow"],
)
def test_a_measure_fails_on_its_own_fault(originals, fault, caught):
    rng = random.Random(2)
    fights = [fight(rng, **fault) for _ in range(5)]
    found = {
        name
        for name in original.MEASURES
        if median(original.likeness(name, fights, originals).values) > 1.5
    }
    assert found == caught


def test_the_order_of_the_same_moves(originals):
    rng = random.Random(3)
    fights = [Shown(sorted(fight(rng).steps), 300.0) for _ in range(3)]
    assert median(original.likeness("move_mix", fights, originals).values) < 1.5
    assert median(original.likeness("move_order", fights, originals).values) > 1.5


def test_the_detail_names_what_differs(originals):
    fights = [Shown([step(9)] * 10, 300.0)]
    found = original.likeness("move_mix", fights, originals)
    assert found.detail.startswith("100 % apart (the original ")
    assert "clip 9 near 100 % for 0 %" in found.detail


@given(st.lists(st.integers(1, 6), min_size=1), st.lists(st.integers(1, 6), min_size=1))
def test_the_share_apart_is_a_distance(left, right):
    ones, others = ([Shown([step(clip) for clip in clips], 60.0)] for clips in (left, right))
    (there,), (back,) = (
        original.MEASURES["move_mix"](*pair).parts for pair in ((ones, others), (others, ones))
    )
    assert there == pytest.approx(back) and 0 <= there <= 100 + 1e-9
    assert original.MEASURES["move_mix"](ones, ones).parts == (0.0,)


def test_recorded(tmp_path):
    def line(kind, seconds, clip, **more):
        clip_line = [clip, 60.0, 60.0, 0, 0]
        return {
            "k": kind,
            "t": seconds,
            "clip": clip_line,
            "at": [0, 100 * seconds, 0, 0, 0],
            **more,
        }

    events = [
        line(hits.CLIP, 1.0, 0),
        line(hits.SPAWN, 1.5, 200, id=3),
        line(hits.CLIP, 2.0, 200),
        line(hits.CLIP, 3.0, 201),
    ]
    census = {"format": hits.FORMAT, "seconds": 60.0, "events": events}
    (tmp_path / "one.json").write_text(json.dumps(census))
    (found,) = original.recorded(tmp_path, Poses({}, skeleton()))
    assert [(one.clip, one.ahead, one.attacks) for one in found.steps] == [
        (200, 100, 1),
        (201, 100, 0),
    ]
    (tmp_path / "two.json").write_text(json.dumps(census | {"format": 1}))
    with pytest.raises(ValueError, match=r"two\.json: not a hit census"):
        original.recorded(tmp_path, Poses({}, skeleton()))
    with pytest.raises(ValueError, match="no recorded fight"):
        original.recorded(tmp_path / "none", Poses({}, skeleton()))
