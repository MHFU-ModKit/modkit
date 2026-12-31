# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.scenario import ScenarioError, dumps, load, loads, problems
from mhfu.scenario.model import SAMPLE, STEP, Expect, Source


def test_minimal(make):
    scenario = make()
    assert (scenario.name, scenario.run.seconds, scenario.build.prx) == ("probe", 60.0, "checkout")
    assert scenario.labels == {"tigrex"}
    assert dumps(loads(dumps(scenario))) == dumps(scenario)


def test_not_toml_and_not_a_scenario():
    with pytest.raises(ScenarioError, match="not TOML"):
        loads("x = ")
    with pytest.raises(ScenarioError, match="unknown key 'stray'"):
        loads('schema = 1\nname = "a"\nstray = 1')


def test_load_names_the_file(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text('schema = 1\nname = "BAD"\n')
    with pytest.raises(ScenarioError, match="bad.toml"):
        load(path)


@pytest.mark.parametrize(
    ("changes", "part"),
    [
        ({"schema": 2}, "schema 2"),
        ({"name": "Bad Name"}, "lower case"),
        ({"expect": []}, "no [[expect]]"),
        ({"build": {"prx": " "}}, "build.prx"),
        ({"build": {"ports": ["p.toml"], "port_assets": ["p.toml"]}}, "with a rider or without"),
        ({"start": {"rank": -1, "quest": "x"}}, "rank"),
        ({"start": {}}, "start.quest"),
        ({"start": {"state": "s.ppst"}}, "framework-free"),
        ({"start": {"quest": "x", "point": "p"}}, "set player.map"),
        (
            {"start": {"until": "village", "point": "p"}, "player": {"map": "m"}},
            "goes with until",
        ),
        ({"player": {"position": [1.0]}}, "[x, z]"),
        ({"player": {"position": [1.0, 2.0], "point": "p", "map": "m"}}, "two ways"),
        ({"player": {"point": "p"}}, "go together"),
        ({"player": {"health": 0}}, "player.health"),
        ({"monster": [{"label": "t", "species": "Nope"}]}, "SPECIES_IDS"),
        ({"monster": [{"label": "player", "species": "Tigrex"}]}, "not a usable name"),
        (
            {"monster": [{"label": "a", "species": "Tigrex"}, {"label": "a", "species": "Tigrex"}]},
            "used twice",
        ),
        ({"rng": {"seed": -1}}, "rng.seed"),
        (
            {"monster": [{"label": "a", "species": "Tigrex", "port": True}] * 2},
            "at most one port",
        ),
        (
            {
                "monster": [{"label": "a", "species": "Tigrex", "port": True}],
                "build": {"ports": ["ports/p.toml"], "port_assets": ["ports/q.toml"]},
            },
            "one port: the build has 2",
        ),
        (
            {
                "monster": [{"label": "a", "species": "Tigrex", "port": True}],
                "build": {"ports": ["ports/p.toml"], "native_mods": ["m.lua"]},
            },
            "native_mods goes with",
        ),
        ({"build": {"native_mods": ["m.lua"]}}, "native_mods goes with"),
        ({"build": {"replaces": ["Giadrome"]}}, "build.replaces goes with a port"),
        ({"build": {"ports": ["p.toml"], "replaces": ["Nope"]}}, "build.replaces: unknown"),
        ({"record": {"census": "ghost"}}, "not a monster label"),
        ({"record": {"series": ["boss.health"]}}, "record.series: unknown name"),
        ({"run": {"seconds": 0.0}}, "run: seconds"),
        ({"run": {"speed": 0}}, "run.speed"),
        ({"run": {"pass": "2/3"}}, "run.pass"),
        (
            {"run": {"lockstep": True}, "player": {"point": "p", "map": "m"}},
            "run.lockstep sets up",
        ),
        ({"record": {"shots_every": 0.0}}, "record:"),
        ({"record": {"film": [[5.0, 1.0]]}}, "record.film"),
        ({"metric": [{"name": "A"}]}, "lower case"),
        ({"metric": [{"name": "a", "value": "t", "first_true": "t"}]}, "exactly one of value"),
        ({"metric": [{"name": "a", "value": "metric.a.n"}]}, "only an at_end"),
        ({"metric": [{"name": "a", "value": "t"}] * 2}, "used once"),
        ({"expect": [{"name": "x"}]}, "exactly one of always"),
        ({"expect": [{"name": "x", "always": "boss.health"}]}, "unknown name"),
        ({"expect": [{"name": "x", "always": "t", "within": 1.0}]}, "within goes with"),
        ({"expect": [{"name": "x", "eventually": "t"}]}, "needs it"),
        ({"expect": [{"name": "x", "holds": "t"}]}, "for goes with holds"),
        ({"expect": [{"name": "x", "at_end": "t", "after": 1.0}]}, "no window"),
        (
            {"expect": [{"name": "x", "always": "t", "after": 3.0, "before": 1.0}]},
            "after is before",
        ),
        ({"expect": [{"name": "x", "always": "t", "max": 1}]}, "go with count"),
        ({"expect": [{"name": "x", "count": {"log": "a"}}]}, "min or max"),
        ({"expect": [{"name": "x", "count": {"log": "a"}, "max": 0}]}, "needs a control"),
        ({"expect": [{"name": "a", "always": "t"}, {"name": "a", "always": "t"}]}, "used once"),
        (
            {"build": {"prx": "none"}, "expect": [{"name": "x", "always": "framework.ticks > 0"}]},
            "prx = none",
        ),
    ],
)
def test_problems(reasons, make, changes, part):
    if part is None:
        with pytest.raises(ScenarioError):
            make(**changes)
    else:
        assert part in reasons(**changes)


def test_pass_rule_k_of_n(make):
    assert make(run={"pass": "1/2", "repeat": 2}).run.pass_rule == "1/2"


@pytest.mark.parametrize(
    ("step", "part"),
    [
        ({"at": 1.0, "rig": "teleport", "args": [1.0, 2.0]}, None),
        ({"every": 2.0, "until": 30.0, "rig": "hold", "args": ["tigrex"]}, None),
        ({"at": 1.0, "press": "triangle", "frames": 5}, None),
        ({"at": 1.0, "write": "tigrex.health", "value": 500}, None),
        ({"at": 1.0, "write": "player.health", "value": 5}, None),
        ({"rig": "hold"}, "exactly one of at and every"),
        ({"at": 1.0, "every": 1.0, "rig": "hold"}, "exactly one of at and every"),
        ({"at": 1.0, "until": 3.0, "rig": "hold"}, "until goes with every"),
        ({"every": 0.0, "rig": "hold"}, "every is positive"),
        ({"at": 99.0, "rig": "hold"}, "outside the run"),
        ({"at": 1.0}, "exactly one of rig"),
        ({"at": 1.0, "rig": "hold", "press": "cross"}, "exactly one of rig"),
        ({"at": 1.0, "rig": "fly"}, "none of"),
        ({"at": 1.0, "rig": "teleport", "args": [1.0]}, "takes 2 to 3"),
        ({"at": 1.0, "rig": "summon", "args": ["ghost"]}, "not a monster label"),
        ({"at": 1.0, "rig": "aim", "args": [3, "ghost"]}, "not a monster label"),
        ({"at": 1.0, "args": [1], "press": "cross", "frames": 1}, "args go with rig"),
        ({"at": 1.0, "press": "cross"}, "frames with press"),
        ({"at": 1.0, "press": "nope", "frames": 1}, "not a button"),
        ({"at": 1.0, "press": "cross", "frames": 0}, "frames is at least 1"),
        ({"at": 1.0, "write": "tigrex.health"}, "needs a value"),
        ({"at": 1.0, "write": "ghost.health", "value": 1}, "names no monster"),
        ({"at": 1.0, "write": "tigrex.nothing", "value": 1}, "not a writable field"),
        ({"at": 1.0, "write": "player.loaded", "value": 1}, "not a writable field"),
        ({"at": 1.0, "write": "tigrex.cut_counter", "value": 1}, None),
        ({"at": 1.0, "write": "tigrex.severed", "value": 1}, "not a writable field"),
        ({"every": 1.0, "write": "tigrex.health", "value": 1}, "written once"),
        ({"every": 1.0, "write": "player.health", "value": 1}, None),
        ({"at": 1.0, "rig": "hold", "value": 3}, "value goes with write"),
    ],
)
def test_steps(make, reasons, step, part):
    if part is None:
        assert make(step=[step]).step
    else:
        assert part in reasons(step=[step])


@pytest.mark.parametrize(
    ("count", "extra", "part"),
    [
        ({"log": "ok"}, {}, None),
        ({"log": "("}, {}, "not a regex"),
        ({"executes": "AREA_INDEX"}, {}, None),
        ({"executes": f"0x{addresses.SCREEN_STATE:08X}"}, {}, None),
        ({"executes": "nope"}, {}, "neither"),
        ({"writes": "tigrex.health"}, {}, None),
        ({"writes": "player.health"}, {}, None),
        ({"writes": "ghost.health"}, {}, "names no monster"),
        ({"writes": "tigrex.nothing"}, {}, "not a field"),
        ({"hits": "hunter"}, {}, None),
        ({"changes": "player.health"}, {}, None),
        ({"changes": "boss"}, {}, "unknown name"),
        ({"monster_events": "noticed", "label": "tigrex"}, {"build": {"bridge": True}}, None),
        ({"monster_events": "noticed", "label": "tigrex"}, {}, "need build.bridge"),
        (
            {"monster_events": "nope", "label": "tigrex"},
            {"build": {"bridge": True}},
            "MONSTER_EVENT",
        ),
        (
            {"monster_events": "noticed", "label": "ghost"},
            {"build": {"bridge": True}},
            "label is a",
        ),
        ({"log": "a", "label": "tigrex"}, {}, "label goes with"),
        ({"log": "a", "hits": "hunter"}, {}, "exactly one of log"),
        ({}, {}, "exactly one of log"),
    ],
)
def test_sources(make, reasons, count, extra, part):
    expect = [{"name": "c", "count": count, "min": 0}]
    if part is None:
        assert make(expect=expect, **extra).sources()
    else:
        assert part in reasons(expect=expect, **extra)


def test_write_sources_capped(reasons):
    targets = ["player.health", "player.max_hp", "tigrex.health"]
    expect = [
        {"name": f"w{index}", "count": {"writes": target}, "min": 0}
        for index, target in enumerate(targets)
    ]
    assert "at most 2 writes" in reasons(expect=expect)


def test_sampled_and_sources(make):
    scenario = make(
        metric=[
            {"name": "a", "value": "player.health"},
            {"name": "b", "first_true": "player.health > 1"},
            {"name": "c", "count": {"log": "x"}},
        ],
        expect=[
            {"name": "1", "always": "player.health > 1"},
            {"name": "2", "at_end": "metric.a.last > 1"},
            {"name": "3", "count": {"changes": "t > 1"}, "min": 0},
            {"name": "4", "count": {"log": "y"}, "max": 0, "control": {"log": "z", "min": 2}},
        ],
    )
    assert scenario.sampled() == ["player.health", "player.health > 1", "t > 1"]
    assert scenario.at_end() == ["metric.a.last > 1"]
    assert [source.key for source in scenario.sources()] == [
        "log:x",
        "changes:t > 1",
        "log:y",
        "log:z",
    ]
    assert scenario.metric[0].kind == "value"
    assert scenario.metric[1].kind == "number"


def test_source_and_expect_kinds():
    assert Source().kind == "" and Source().key == ""
    assert Source(monster_events="noticed", label="t").key == "monster_events:noticed:t"
    assert Expect(name="x").kind == "" and Expect(name="x").expression is None


def test_problems_of_a_built_scenario(make):
    assert problems(make()) == []


def test_step_times(make):
    scenario = make(
        run={"seconds": 10.0},
        step=[
            {"at": 2.5, "rig": "hold"},
            {"every": 4.0, "until": 9.0, "rig": "hold"},
            {"every": 5.0, "rig": "hold"},
        ],
    )
    assert [step.times(10.0) for step in scenario.step] == [[2.5], [4.0, 8.0], [5.0, 10.0]]


def test_timeline_puts_steps_before_the_sample_of_the_same_instant(make):
    scenario = make(run={"seconds": 1.0, "sample_hz": 2.0}, step=[{"at": 0.5, "rig": "hold"}])
    assert scenario.timeline() == [
        (0.0, SAMPLE, 0),
        (0.5, STEP, 0),
        (0.5, SAMPLE, 1),
        (1.0, SAMPLE, 2),
    ]


def test_record_series_and_census_and_the_port_monster(make):
    scenario = make(
        monster=[{"label": "tigrex", "species": "Tigrex", "port": True}],
        record={
            "series": ["tigrex.clearance", "moves.end_counts", "own.tag_slot"],
            "census": "tigrex",
        },
        build={"native_mods": ["scenarios/mods/native_host.lua"], "bridge": True},
    )
    assert scenario.port_label == "tigrex"
    assert scenario.sampled()[-3:] == ["tigrex.clearance", "moves.end_counts", "own.tag_slot"]
    assert dumps(loads(dumps(scenario))) == dumps(scenario)
    assert make().port_label is None
