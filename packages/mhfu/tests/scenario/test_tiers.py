# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu.scenario import load, names
from mhfu.scenario.tiers import SIM_ACTIONS, SIM_SOURCES, sim_problems

EXAMPLE = Path(__file__).resolve().parents[4] / "scenarios" / "example.toml"
LOG_COUNT = {"count": {"log": "ready"}, "min": 1}


def test_a_plain_scenario_runs(make):
    assert sim_problems(make(metric=[])) == []


def test_the_tiers_name_real_things():
    assert set(SIM_ACTIONS) <= set(names.ACTIONS)
    assert set(SIM_SOURCES) <= set(names.SOURCE_KINDS)


@pytest.mark.parametrize(
    ("changes", "part"),
    [
        ({"build": {"prx": "none"}}, "build.prx = 'none'"),
        ({"build": {"prx": "build/x.prx"}}, "build.prx = 'build/x.prx'"),
        ({"build": {"ports": ["ports/a.toml"]}}, "build.ports"),
        ({"build": {"port_assets": ["ports/a.toml"]}}, "build.port_assets"),
        ({"build": {"brains": ["brains/em75.toml"]}}, "build.brains"),
        ({"build": {"bridge": True}}, "build.bridge"),
        ({"build": {"prx": "none"}, "start": {"state": "s.ppst"}}, "start.state"),
        ({"player": {"point": "gate", "map": "maps/a"}}, "player.point"),
        ({"start": {"quest": "x", "point": "gate"}, "player": {"map": "maps/a"}}, "start.point"),
        ({"rng": {"seed": 7}}, "rng"),
        ({"step": [{"at": 1.0, "press": "triangle", "frames": 5}]}, "step[0].press"),
        ({"step": [{"at": 1.0, "rig": "aim", "args": [44]}]}, "step[0].rig = 'aim'"),
        ({"step": [{"at": 1.0, "rig": "goto", "args": ["gate"]}]}, "step[0].rig = 'goto'"),
        ({"metric": [{"name": "ticks", "value": "framework.ticks"}]}, "framework:"),
        (
            {"expect": [{"name": "up", "at_end": "framework.ticks > 0"}]},
            "framework:",
        ),
        (
            {"expect": [{"name": "seen", "count": {"executes": "TURN_TOWARD"}, "min": 1}]},
            "executes:TURN_TOWARD",
        ),
        (
            {"expect": [{"name": "hit", "count": {"hits": "hunter"}, "min": 1}]},
            "hits:hunter",
        ),
    ],
)
def test_a_problem_is_named(make, changes, part):
    assert any(part in reason for reason in sim_problems(make(**({"metric": []} | changes))))


def test_supported_steps_and_sources_pass(make):
    steps = [
        {"at": 1.0, "rig": name, "args": [1.0, 2.0] * (name == "teleport")} for name in SIM_ACTIONS
    ]
    expect = [
        {"name": "ready", **LOG_COUNT},
        {"name": "moves", "count": {"changes": "player.health"}, "min": 0},
    ]
    assert sim_problems(make(metric=[], step=steps, expect=expect)) == []


def test_the_example_names_why_not():
    reasons = sim_problems(load(EXAMPLE))
    assert [reason.split(":")[0] for reason in reasons] == ["start.point", "framework"]
