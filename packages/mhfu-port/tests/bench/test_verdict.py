# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from dataclasses import replace

import pytest
from mhfu import addresses
from mhfu_port import manifest, moves
from mhfu_port.bench import Bench, Level, Situation, default_rules
from mhfu_port.bench.verdict import jobs, judge
from mhfu_port.cli import main
from mhfu_port.manifest import Deviation
from mhfu_port.testing import manifest_head, table_text

TEXT = (
    manifest_head(name="z", model=5248)
    + table_text("clips.bite", source=61)
    + table_text("brain", donor=23, splice="base_3", entry="base_12")
    + """
[brain.pairs]
"7,1" = "own"
"7,2" = "own"
"7,3" = ["p3_7_2", "p3_7_1"]
"7,4" = [1, 2]
"3,0" = "own"
[moves.p3_7_1]
clip = "bite"
after = "p3_7_5"
[moves.p3_7_5]
clip = "bite"
[moves.p3_7_2]
pick = [[0, 127, "p3_7_2_left"], [128, 255, "p3_7_2_right"]]
[moves.p3_7_2_left]
clip = "bite"
[moves.p3_7_2_right]
clip = "bite"
[moves.p3_3_0]
clip = "bite"
"""
)
OWN, COMBO = int(addresses.OWN_MOVE_MAIN), int(addresses.OWN_COMBO_MAIN)
SLOTS = moves.slots(manifest.loads(TEXT))
RULES = replace(default_rules(), bearings=(90.0, -90.0), frames=120)


@pytest.fixture
def port_manifest():
    return manifest.loads(TEXT)


class Played:
    """A side that shows the tracks it was made with."""

    def __init__(self, tracks):
        self.shown = tracks

    def tracks(self, planned, frames):
        assert frames == RULES.frames
        return [self.shown[job.pair] for job in planned]


@pytest.fixture
def bench(track, port_manifest):
    """The port plays (7, 1) as it should, (7, 2) aside and (7, 3) turned."""
    pairs = [(7, 1), (7, 2), (7, 3)]
    donor = {pair: track() for pair in pairs}
    port = dict(zip(pairs, (track(), track(side=100.0), track(turn=30.0)), strict=True))
    return Bench(Played(donor), Played(port), port_manifest, RULES)


def test_a_job_is_what_the_brain_would_enter(port_manifest):
    [left, right] = jobs(port_manifest, (7, 1), RULES.situations)
    assert left.enter == right.enter == (OWN, SLOTS["p3_7_1"])
    assert left.slots == {SLOTS["p3_7_1"], SLOTS["p3_7_5"]}


def test_a_job_picks_by_the_bearing(port_manifest):
    left, right = jobs(port_manifest, (7, 2), RULES.situations)
    slots = SLOTS["p3_7_2_left"], SLOTS["p3_7_2_right"]
    assert [left.enter, right.enter] == [(OWN, slot) for slot in slots]


def test_a_job_plays_the_move_of_the_stance(bench):
    brain = bench.expanded.brain
    brain.posture = manifest.Posture(0, [1, 0], {"p3_7_1": ["p3_7_2"]})
    planned = jobs(bench.expanded, (7, 1), bench._situations((7, 1)))
    names = ("p3_7_1", "p3_7_1", "p3_7_2_left", "p3_7_2_right")
    assert [job.enter[1] for job in planned] == [SLOTS[name] for name in names]
    assert [job.situation.stance for job in planned] == [0, 0, 1, 1]
    assert bench._situations((7, 2)) == RULES.situations


def test_a_turn_first_is_a_combo(port_manifest):
    left, _ = jobs(port_manifest, (7, 3), RULES.situations)
    number = moves.combo_id(port_manifest, "p3_7_2_left", "p3_7_1")
    assert left.enter == (COMBO, number)
    assert left.slots == {SLOTS[name] for name in ("p3_7_2_left", "p3_7_1", "p3_7_5")}
    with pytest.raises(ValueError, match="host pair"):
        jobs(port_manifest, (7, 4), RULES.situations)


def test_what_follows_a_turn_goes_by_the_side(port_manifest):
    """A picker with an `after` of two halves: a combo that can go on with either."""
    port_manifest.moves["p3_7_6"] = replace(port_manifest.moves["p3_7_2"], after="p3_7_2")
    port_manifest.brain.pairs["7,6"] = "own"
    _, right = jobs(port_manifest, (7, 6), RULES.situations)
    assert right.enter == (COMBO, moves.combo_id(port_manifest, "p3_7_2_right", "p3_7_2"))
    assert right.slots == {SLOTS["p3_7_2_left"], SLOTS["p3_7_2_right"]}


def test_a_named_fault_does_not_fail(track, bench):
    gaps = {
        Situation(10.0, 700.0): bench_gaps(bench, (7, 1)),
        Situation(100.0, 700.0): bench_gaps(bench, (7, 3)),
    }
    plain = judge((7, 3), gaps, RULES)
    assert plain.level is Level.WRONG and plain.wrong == {"turn"} and plain.failed
    assert plain.worst("turn")[1].bearing == 100
    named = judge((7, 3), gaps, RULES, [Deviation((7, 3), ["turn", "path"], "why")])
    assert not named.failed and named.outdated == {"path"}
    assert judge((7, 3), gaps, RULES, [Deviation((7, 1), ["turn"], "why")]).failed


def bench_gaps(bench, pair):
    [verdict] = bench.run([pair])
    return next(iter(verdict.gaps.values()))


def test_the_bench_plays_every_pair(bench):
    assert bench.pairs() == [(7, 1), (7, 2), (7, 3), (7, 4)]
    got = list(bench.run(bench.pairs(), workers=2))
    assert [(one.pair, one.level) for one in got] == [
        ((7, 1), Level.SAME),
        ((7, 2), Level.VISIBLE),
        ((7, 3), Level.WRONG),
    ]
    assert bench.skipped == {(7, 4): "a host pair"}


class Sided(Played):
    """A side that shows what it shows by the bearing."""

    def tracks(self, planned, frames):
        return [self.shown(job.situation.bearing) for job in planned]


@pytest.mark.parametrize("beyond", [{"clips": ((5, 40), (7, 40))}, {"side": 300.0}])
@pytest.mark.parametrize(("flips", "level"), [(90.5, Level.SAME), (92.0, Level.WRONG)])
def test_a_side_the_donor_picks_by_rounding_is_no_fault(track, port_manifest, flips, level, beyond):
    """The donor plays another way from a bearing on, the port as beyond it."""
    other = track(**beyond)
    donor = Sided(lambda bearing: other if bearing > flips else track())
    aside = Bench(donor, Sided(lambda _: other), port_manifest, replace(RULES, bearings=(90.0,)))
    [verdict] = aside.run([(7, 1)])
    assert verdict.level is level
    assert list(verdict.gaps) == [Situation(90.0, 700.0)]


@pytest.fixture
def command(bench, port_manifest, tmp_path, monkeypatch):
    path = tmp_path / "z.toml"
    path.write_text(TEXT)
    monkeypatch.setattr(Bench, "open", lambda *_: bench)
    monkeypatch.setattr("mhfu_port.data.from_arguments", lambda _: None)
    return lambda *extra: main(["bench", str(path), "original", "port", *extra])


def test_the_command_fails_on_an_unnamed_fault(command, capsys, tmp_path):
    out = tmp_path / "out.json"
    assert command("--json", str(out)) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "7,1     same"
    assert lines[1] == "7,2     visible  path 100 units in clip 5 at 90"
    assert lines[2] == "7,3     wrong    turn 30 degrees in clip 5 at 90 WRONG"
    assert lines[3:] == ["7,4     skipped: a host pair", "3 pairs: 1 same, 1 visible, 1 wrong"]
    assert [one["level"] for one in json.loads(out.read_text())] == ["same", "visible", "wrong"]


def test_the_command_takes_pairs(command, capsys):
    assert command("--pairs", "7,1", "7,2") == 0
    assert "2 pairs: 1 same, 1 visible, 0 wrong" in capsys.readouterr().out
    assert command("--pairs", "3,0") == 1
    assert "not a pair the bench covers" in capsys.readouterr().err


def test_the_command_names_exceptions(command, bench, capsys):
    bench.expanded.deviations = [
        Deviation((7, 3), ["turn"], "why"),
        Deviation((7, 1), ["pose"], "why"),
    ]
    assert command() == 0
    out = capsys.readouterr().out
    assert "turn 30 degrees in clip 5 at 90 (named)" in out and "1 wrong (1 named)" in out
    assert "7,1     same     its deviation names pose: not wrong any more" in out
