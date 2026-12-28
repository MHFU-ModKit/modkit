# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from importlib.resources import files

import pytest
from mhfu_port import bench
from mhfu_port.bench.rules import Level, Limit, Situation, default_rules, loads

TEXT = files(bench).joinpath("bench.toml").read_text(encoding="utf-8")


def test_a_limit_has_three_levels():
    limit = Limit("units", 60, 200)
    assert [limit.level(value) for value in (60, 61, 199, 200)] == [
        Level.SAME,
        Level.VISIBLE,
        Level.VISIBLE,
        Level.WRONG,
    ]
    assert Limit("clips", 0).level(9) is Level.VISIBLE


def test_every_bearing_is_played():
    rules = default_rules()
    assert len(rules.situations) == len(rules.bearings) * len(rules.distances)
    assert Situation(rules.bearings[0], rules.distances[0]) in rules.situations


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("[limits.turn]", "[limits.turns]", "needs exactly"),
        ("frames = 300", "frames = 'long'", "frames"),
        ("frames = 300", "frame = 300", "frame"),
    ],
)
def test_wrong_rules_are_refused(old, new, why):
    with pytest.raises(ValueError, match=why):
        loads(TEXT.replace(old, new))
