# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu.em import census as em_census

LOG = """\
[lua] loaded mod brute_dmg.lua
[state] main=0 sub=1 (a1=5) t=10 d=1
[brute] t=10 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=500
[brute] t=11 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=510
[brute] t=12 sec=101/100 out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=9000
[state] main=2 sub=2 (a1=7) t=30 d=2
[brute] t=31 sec=100/100 SAME out=2 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=700
[state] main=0 sub=1 (a1=6) t=31 d=3
[state] main=4 sub=15 (a1=9) t=200 d=4 FORCED
[state] main=0 sub=1 (a1=5) t=201 d=5
"""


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
