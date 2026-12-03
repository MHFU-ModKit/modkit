# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.em import census as em_census
from mhfu.testing import CENSUS_LOG

LOG = CENSUS_LOG.replace(
    "d=510\n", "d=510\n[brute] t=12 sec=101/100 out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=9000\n"
).replace("t=200 d=4", "t=200 d=4 FORCED")


def test_parse():
    census = em_census.parse(LOG.splitlines())
    assert (census.transitions, census.forced) == (4, 1)
    assert census.dwell == {(0, 1): [20], (2, 2): [1]}  # 31 -> 200 is a gap; 200 was forced
    assert census.anims[0, 1] == {5}
    assert census.moved == {(0, 1): [10]}  # t=12 is cross-section


def test_measured():
    census = em_census.parse(LOG.splitlines())
    held = em_census.measured(census, (0, 1))
    assert (held["entered"], held["dwell_ticks"], held["move_per_tick"]) == (1, 20.0, 10.0)
    assert "note" not in held and em_census.verdict(census, (0, 1)) == "holds, still"
    short = em_census.measured(census, (2, 2))
    assert short["move_per_tick"] is None and "unmeasured" in short["note"]
    assert em_census.verdict(census, (2, 2)).startswith("short")
    never = em_census.measured(census, (9, 9))
    assert never["entered"] == 0 and never["a1"] == [] and "0 of 4" in never["note"]
    assert em_census.verdict(census, (9, 9)) == "never entered"


def test_load(tmp_path):
    census, why = em_census.load(tmp_path / "missing.log")
    assert census is None and "no log" in why
    empty = tmp_path / "framework.log"
    empty.write_text("[lua] nothing here\n")
    census, why = em_census.load(empty)
    assert census is None and "0 [state] line(s)" in why
    empty.write_text(LOG)
    census, why = em_census.load(empty, since=LOG.index("[state] main=2"))
    assert census is not None and why == "" and census.dwell == {(2, 2): [1]}


def test_forced_visits_are_skipped():
    log = [
        "[state] main=1 sub=1 (a1=3) t=10 d=1",
        "[state] main=4 sub=15 (a1=9) t=12 d=2 FORCED",
        "[brute] t=12 sec=1/1 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=1 d=500",
        "[brute] t=13 sec=1/1 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=1 d=900",
        "[state] main=1 sub=1 (a1=3) t=14 d=3",
        "[state] main=2 sub=2 (a1=4) t=20 d=4",
    ]
    census = em_census.parse(log)
    assert census.dwell == {(1, 1): [6]}  # the visit the force cut short is not the monster's
    assert census.moved == {} and (census.transitions, census.forced) == (3, 1)


def pair_census(dwell, moved=()):
    census = em_census.Census()
    census.dwell[1, 1] = list(dwell)
    census.moved[1, 1] = list(moved)
    return census


@pytest.mark.parametrize(
    ("dwell", "moved", "text"),
    [
        ((7,), (), "short: bounces out"),
        ((8,), (), "holds, movement unmeasured"),
        ((8,), (em_census.STILL - 1,), "holds, still"),
        ((8,), (em_census.STILL,), "holds, drifts"),
        ((8,), (em_census.DRIFT - 1,), "holds, drifts"),
        ((8,), (em_census.DRIFT,), "holds, moves"),
        ((7, 9), (1,), "holds, still"),
    ],
)
def test_verdict_bounds(dwell, moved, text):
    assert em_census.verdict(pair_census(dwell, moved), (1, 1)) == text
    assert em_census.verdict(pair_census(dwell, moved), (2, 2)) == "never entered"


def test_measured_rounds_and_counts():
    census = pair_census((1, 2, 4), (1, 2, 4))
    census.anims[1, 1].update({9, 3})
    block = em_census.measured(census, (1, 1))
    assert block == {
        "entered": 3,
        "dwell_ticks": 2.33,
        "a1": [3, 9],
        "move_per_tick": 2.3,
        "move_samples": 3,
    }
    assert em_census.measured(census, (2, 2)) == {
        "entered": 0,
        "dwell_ticks": 0.0,
        "a1": [],
        "move_per_tick": None,
        "move_samples": 0,
        "note": block_note(census),
    }


def block_note(census):
    return (
        f"0 of {census.transitions} observed transitions entered this pair \u2014 "
        "forced, it bounces out in one tick"
    )


def state_line(tick, main, sub, a1=1, flag=""):
    return f"[state] main={main} sub={sub} (a1={a1}) t={tick} d=0{flag}"


def brute_line(tick, dist, same=True):
    marker = " SAME" if same else ""
    return f"[brute] t={tick} sec=1/1{marker} out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=1 d={dist}"


def test_dwell_ticks():
    same_tick = em_census.parse([state_line(5, 1, 1), state_line(5, 2, 2), state_line(9, 3, 3)])
    assert same_tick.dwell == {(1, 1): [0], (2, 2): [4]}
    longest = em_census.MAX_DWELL
    edge = em_census.parse(
        [state_line(0, 1, 1), state_line(longest, 2, 2), state_line(longest * 3, 3, 3)]
    )
    assert edge.dwell == {(1, 1): [longest]}
    backwards = em_census.parse([state_line(9, 1, 1), state_line(5, 2, 2)])
    assert backwards.dwell == {}
    assert em_census.parse([state_line(5, 1, 1, a1=7), state_line(6, 2, 2)]).anims == {(1, 1): {7}}
    first = em_census.parse([state_line(5, 1, 1), state_line(6, 2, 2, a1=8)])
    assert first.anims == {(1, 1): {1}}


def test_movement_ticks():
    def moved(*lines):
        return em_census.parse([state_line(1, 4, 5), *lines]).moved

    assert moved(brute_line(1, 100), brute_line(2, 130)) == {(4, 5): [30]}
    assert moved(brute_line(1, 130), brute_line(2, 100)) == {(4, 5): [30]}
    assert moved(brute_line(1, 100), brute_line(3, 130)) == {}
    assert moved(brute_line(1, 100, same=False), brute_line(2, 130)) == {}
    assert moved(brute_line(1, 100), brute_line(2, 130, same=False)) == {}
    limit = em_census.MAX_DIST
    assert moved(brute_line(1, 100), brute_line(2, limit)) == {}
    assert moved(brute_line(1, limit), brute_line(2, 100)) == {}
    assert moved(brute_line(1, 100), brute_line(2, limit - 1)) == {(4, 5): [limit - 101]}
    elsewhere = [state_line(1, 4, 5), brute_line(1, 100), state_line(2, 6, 6), brute_line(2, 130)]
    assert em_census.parse(elsewhere).moved == {}


def test_tick_before_state():
    census = em_census.parse([brute_line(1, 10), brute_line(2, 20)])
    assert dict(census.moved) == {(-1, -1): [10]}
    assert (census.transitions, census.forced) == (0, 0)
