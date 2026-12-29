# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace

import pytest
from mhfu_port.bench import Level, default_rules
from mhfu_port.bench.compare import compare
from mhfu_port.bench.rules import MEASURES

LIMITS = default_rules().limits


def values(donor, port):
    return {gap.measure: gap.value for gap in compare(donor, port, LIMITS)}


def wrong(donor, port):
    found = values(donor, port).items()
    return {name for name, value in found if LIMITS[name].level(value) is Level.WRONG}


def test_a_move_equals_itself(track):
    for one in (
        track(),
        track(halt=6, turn=90),
        track(hits=()),
        track(clips=((5, 120),)),
        track(turn=40, thrown=((25, 0), (25, 30))),
    ):
        assert values(one, one) == pytest.approx(dict.fromkeys(MEASURES, 0), abs=1e-6)


@pytest.mark.parametrize(
    ("planted", "found"),
    [
        ({"clips": ((5, 40), (7, 40))}, {"missing_clip"}),
        ({"size": 1.3}, {"pose"}),
        ({"side": 250.0}, {"path"}),
        ({"lift": 250.0}, {"height"}),
        ({"turn": 30.0}, {"turn"}),
        ({"clips": ((5, 40), (6, 60))}, {"time"}),
        ({"hits": ()}, {"missing_hit"}),
        ({"hits": (*range(20, 30), *range(60, 70))}, {"extra_hit"}),
        ({"hits": tuple(range(28, 38))}, {"hit_time"}),
        ({"hits": tuple(range(20, 45))}, {"hit_time"}),
        ({"radius": 250.0}, {"hit_reach"}),
    ],
)
def test_a_planted_error_is_found_as_what_it_is(track, planted, found):
    assert wrong(track(), track(**planted)) == found


@pytest.mark.parametrize(
    ("measure", "planted", "value"),
    [
        ("path", {"side": 80.0}, 80),
        ("height", {"lift": -70.0}, 70),
        ("turn", {"turn": -8.0}, 8),
        ("time", {"clips": ((5, 40), (6, 33))}, 7),
        ("hit_time", {"hits": tuple(range(16, 30))}, 4),
        ("hit_reach", {"radius": 150.0}, 50),
    ],
)
def test_a_gap_is_in_its_unit(track, measure, planted, value):
    off = 25 if measure == "hit_reach" else 1e-6
    assert values(track(), track(**planted))[measure] == pytest.approx(value, abs=off)


def test_a_slower_clip_differs_in_time_alone(track):
    slow = track(clips=((5, 53), (6, 53)), step=1.5, hits=tuple(range(27, 40)))
    got = values(track(), slow)
    assert got["time"] == 13
    assert max(got[name] for name in ("pose", "path", "turn", "height")) < 0.01
    assert got["hit_time"] <= 1 and got["missing_hit"] == got["extra_hit"] == 0


def test_a_halt_goes_by_its_share(track):
    got = values(track(halt=20, turn=90), track(halt=16, turn=90, clips=((5, 36), (6, 40))))
    assert got["turn"] < 3 and got["time"] == 4


def test_the_worst_clip_is_named(track):
    gaps = compare(track(), track(clips=((5, 40), (6, 60))), LIMITS)
    assert next(gap.clip for gap in gaps if gap.measure == "time") == 6


def test_a_clip_the_watch_cuts_off_is_at_least_as_long(track):
    cut, short = track(clips=((5, 40), (6, 80))), track(clips=((5, 40), (6, 50)))
    assert values(cut, short)["time"] == 30
    assert values(cut, track(clips=((5, 44), (6, 76))))["time"] == 4


def test_a_short_pause_does_not_split_a_hit(track):
    halves = track(hits=(*range(20, 24), *range(26, 30)))
    assert values(track(), halves)["extra_hit"] == 0
    assert values(track(), track(hits=(20, 21, 28, 29)))["hit_time"] == 6


THROWN = ((25, 0.0), (50, 20.0))


@pytest.mark.parametrize(
    ("planted", "found"),
    [
        ({"thrown": THROWN[:1]}, {"missing_launch"}),
        ({"thrown": (*THROWN, (70, 0.0))}, {"extra_launch"}),
        ({"thrown": ((25, 0.0), (60, 20.0))}, {"missing_launch", "extra_launch"}),
        ({"thrown": ((25, 0.0), (50, -20.0))}, {"launch_path", "launch_reach"}),
        ({"speed": 60.0}, {"launch_path", "launch_reach"}),
        ({"wide": 250.0}, {"launch_reach"}),
        ({"turn": 30.0}, {"turn"}),
        ({"side": 250.0}, {"path"}),
    ],
)
def test_a_throw_goes_wrong_as_what_it_is(track, planted, found):
    assert wrong(track(thrown=THROWN), track(**{"thrown": THROWN, **planted})) == found


def test_where_a_throw_waits_is_not_its_way(track):
    whole = track(thrown=THROWN)
    ball = whole.launches[0]
    path = ball.path.copy()
    path[0] += 500
    for waits, found in ((0, {"launch_path"}), (1, set())):
        waiting = replace(ball, path=path, waits=waits)
        assert wrong(whole, replace(whole, launches=(waiting, whole.launches[1]))) == found


def test_a_late_throw_is_late_alone(track):
    """Though the monster swings round as it throws."""
    whole = track(turn=90, thrown=THROWN)
    late = replace(whole, launches=(whole.launches[0], replace(whole.launches[1], start=55)))
    launches = {gap.measure: gap for gap in compare(whole, late, LIMITS) if "launch" in gap.measure}
    assert launches.pop("launch_time")[1:] == (5, 6)
    assert max(gap.value for gap in launches.values()) < 1e-6


def test_balls_thrown_at_once_pair_up_by_their_way(track):
    left, right = (25, -30.0), (25, 30.0)
    got = values(track(thrown=(left, right)), track(thrown=(right, left)))
    assert max(got.values()) == pytest.approx(0, abs=1e-6)
