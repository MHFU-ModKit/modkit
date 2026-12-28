# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from types import SimpleNamespace

import pytest
from mhfu import addresses, blocks
from mhfu.scenario import model, names, verdict
from mhfu.structs import BigMonster, EmMoves, Screen
from mhfu_live import framework as framework_status
from mhfu_live import hits, moves
from mhfu_live.scenario import run

TEXT = """
schema = 1
name = "executed"
monster = [{ label = "giadrome", species = "Giadrome" }]
metric = [{ name = "hp", value = "player.health" }]
[start]
rank = 1
quest = "Giadrome"
[[expect]]
name = "alive"
always = "player.health > 0"
[[expect]]
name = "near"
always = "giadrome.engage >= 0"
"""
MONSTER = addresses.RAM.start + 0x90_0000
PLAYER_HP = addresses.PLAYER_ENTITY + addresses.ENTITY.HP


class Sources:
    def __init__(self):
        self.log_lines = []
        self.seen = []

    def observe(self, values):
        self.seen.append(values)

    def poll(self):
        pass


ALL = {name: 1 for name in addresses.FW_THREAD.names}


@pytest.fixture
def execution(live_session, fake, clock, tmp_path):
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 9 + [MONSTER] + [0] * 11))
    fake.poke("H", PLAYER_HP, 100)
    fake.poke("H", addresses.AREA_INDEX, 98)
    rig = SimpleNamespace(session=live_session, teleports=[])
    rig.teleport = lambda *args: rig.teleports.append(args)
    world = run.World(rig, model.loads(TEXT), tmp_path)
    world.monsters["giadrome"] = BigMonster(live_session.mem, MONSTER)
    return run.Execution(world, Sources(), tmp_path, None)


def test_a_sample_reads_every_expression_at_its_time(execution):
    execution.sample(1.5)
    [sample] = execution.samples
    assert sample.time == 1.5
    assert sample.values == {
        "player.health": 100,
        "player.health > 0": True,
        "giadrome.engage >= 0": True,
    }
    assert execution.sources.seen == [sample.values] and execution.trips == []


def test_the_hunter_dying_is_g1(execution, fake):
    fake.poke("H", PLAYER_HP, 0)
    execution.sample(2.0)
    assert [trip.guard for trip in execution.trips] == ["G1"] and execution.stopped


def test_fainting_is_g1_unless_allowed(execution, fake):
    fake.poke("B", addresses.SCREEN_STATE, Screen.CART)
    execution.sample(1.0)
    assert [trip.guard for trip in execution.trips] == ["G1"]


def test_death_allowed_is_not_a_trip(live_session, fake, clock, tmp_path):
    fake.poke("H", PLAYER_HP, 0)
    scenario = model.loads(TEXT.replace("[start]", '[run]\ndeath = "allowed"\n[start]'))
    world = run.World(SimpleNamespace(session=live_session), scenario, tmp_path)
    world.monsters["giadrome"] = BigMonster(live_session.mem, MONSTER)
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 9 + [MONSTER] + [0] * 11))
    other = run.Execution(world, Sources(), tmp_path, None)
    other.sample(1.0)
    assert other.trips == []


def test_leaving_the_area_is_g2_and_a_goto_moves_the_baseline(execution, fake):
    fake.poke("H", addresses.AREA_INDEX, 99)
    execution.sample(1.0)
    assert [trip.guard for trip in execution.trips] == ["G2"]
    assert "98 became 99" in execution.trips[0].reason


def test_area_free_allows_a_change(live_session, fake, clock, tmp_path):
    scenario = model.loads(TEXT.replace("[start]", '[run]\narea = "free"\n[start]'))
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 9 + [MONSTER] + [0] * 11))
    fake.poke("H", PLAYER_HP, 100)
    world = run.World(SimpleNamespace(session=live_session), scenario, tmp_path)
    world.monsters["giadrome"] = BigMonster(live_session.mem, MONSTER)
    other = run.Execution(world, Sources(), tmp_path, None)
    fake.poke("H", addresses.AREA_INDEX, 120)
    other.sample(1.0)
    assert other.trips == []


def test_a_standing_beat_is_g3_only_after_two_seconds(execution, monkeypatch, status):
    readings = iter([status(ALL), status(ALL), status(ALL)])
    monkeypatch.setattr(framework_status, "read", lambda mem, address: next(readings))
    execution.status_at = 0x1000
    execution.sample(0.0)
    execution.sample(1.0)
    assert execution.trips == []
    execution.sample(2.5)
    [trip] = execution.trips
    assert trip.guard == "G3" and "lua_host" in trip.reason and "lua_exec" not in trip.reason


def test_samples_that_catch_up_are_judged_by_measured_time(execution, monkeypatch, status):
    readings = iter([status(ALL), status(ALL), status(ALL)])
    monkeypatch.setattr(framework_status, "read", lambda mem, address: next(readings))
    execution.status_at = 0x1000
    execution.sample(20.0, 23.6)  # a goto that overran: the next samples come at once
    execution.sample(22.5, 23.7)
    assert execution.trips == []
    execution.sample(26.0, 26.1)
    assert [trip.guard for trip in execution.trips] == ["G3"]
    assert "in 2.5 s" in execution.trips[0].reason


def test_moving_beats_and_a_quiet_lua_exec_are_fine(execution, monkeypatch, status):
    moving = {name: 1 for name in addresses.FW_THREAD.names}
    later = {name: 9 for name in addresses.FW_THREAD.names if name != "lua_exec"} | {"lua_exec": 1}
    readings = iter([status(moving), status(later)])
    monkeypatch.setattr(framework_status, "read", lambda mem, address: next(readings))
    execution.status_at = 0x1000
    execution.sample(0.0)
    execution.sample(2.5)
    assert execution.trips == []


def test_a_block_of_another_layout_is_g3(execution, monkeypatch, status):
    monkeypatch.setattr(framework_status, "read", lambda mem, address: status(ALL, layout=99))
    execution.status_at = 0x1000
    execution.sample(0.0)
    assert [trip.guard for trip in execution.trips] == ["G3"]


@pytest.mark.parametrize("marker", names.FAULT_LINES)
def test_a_fault_line_in_the_log_is_g4(execution, marker):
    execution.sources.log_lines.append(f"[mhfu] {marker}: hook")
    execution.poll_sources()
    assert [trip.guard for trip in execution.trips] == ["G4"]


def test_a_monster_leaving_the_registry_is_g6_and_blanks_its_checks(execution, fake):
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 21))
    execution.sample(3.0)
    [trip] = execution.trips
    assert trip.guard == "G6" and "giadrome" in trip.reason
    assert execution.samples[0].values["giadrome.engage >= 0"] is None
    assert execution.samples[0].values["player.health > 0"] is True
    assert not execution.stopped, "G6 only makes the checks about the monster inconclusive"
    execution.sample(3.2)
    assert len(execution.trips) == 1
    checks = verdict.evaluate(execution.world.scenario, execution.samples, {}, {})
    assert {check.name: check.verdict for check in checks} == {
        "alive": "pass",
        "near": "inconclusive",
    }


def test_an_expression_that_cannot_be_read_is_none(execution, monkeypatch):
    execution.expressions["player.health"].evaluate = lambda scope: 1 / 0
    execution.sample(1.0)
    assert execution.samples[0].values["player.health"] is None


def test_a_debugger_error_is_not_swallowed(execution):
    def boom(scope):
        raise TimeoutError("late")

    execution.expressions["player.health"].evaluate = boom
    with pytest.raises(TimeoutError):
        execution.sample(1.0)


SERIES = TEXT.replace(
    "[start]",
    '[record]\nseries = ["giadrome.clip_player[1]", "moves.started", "own.plays"]\n[start]',
)


@pytest.fixture
def series_execution(live_session, fake, clock, tmp_path, monkeypatch):
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 9 + [MONSTER] + [0] * 11))
    fake.poke("H", PLAYER_HP, 100)
    fake.poke("H", addresses.AREA_INDEX, 98)
    block, registry = MONSTER + 0x1000, MONSTER + 0x2000
    fake.poke("I", block + addresses.MOVE_STATE.STARTED, 7)
    fake.poke("I", registry + addresses.EM_MOVES.PLAYS, 3)
    state = moves.MoveState(live_session.mem, block)
    monkeypatch.setattr(moves, "published", lambda session: state)
    monkeypatch.setattr(blocks, "own_registry", lambda mem: EmMoves(mem, registry))
    world = run.World(SimpleNamespace(session=live_session), model.loads(SERIES), tmp_path)
    world.monsters["giadrome"] = BigMonster(live_session.mem, MONSTER)
    return run.Execution(world, Sources(), tmp_path, None)


def test_a_sample_reads_the_move_player_and_the_own_registry(series_execution):
    series_execution.sample(0.5)
    [sample] = series_execution.samples
    assert (sample.values["moves.started"], sample.values["own.plays"]) == (7, 3)
    assert sample.values["giadrome.clip_player[1]"] == 0.0


def test_a_view_the_expressions_do_not_read_is_not_looked_for(execution, monkeypatch):
    monkeypatch.setattr(moves, "published", lambda session: pytest.fail("looked for moves"))
    monkeypatch.setattr(blocks, "own_registry", lambda mem: pytest.fail("scanned for own"))
    execution.bind_views()
    execution.sample(0.5)
    assert execution.moves is None and execution.own is None


def test_a_move_player_published_late_is_found_by_a_later_sample(series_execution, monkeypatch):
    series_execution.moves = None
    asked = iter([None, moves.MoveState(series_execution.world.session.mem, MONSTER + 0x1000)])
    monkeypatch.setattr(moves, "published", lambda session: next(asked))
    series_execution.sample(0.5)
    series_execution.sample(1.0)
    values = [sample.values["moves.started"] for sample in series_execution.samples]
    assert values == [None, 7]


def test_the_series_and_the_census_are_written_beside_the_result(tmp_path):
    scenario = model.loads(SERIES.replace("series =", 'census = "giadrome"\nseries ='))
    samples = [
        verdict.Sample(
            0.0, {"giadrome.clip_player[1]": 1.5, "moves.started": None, "own.plays": 3}
        ),
        verdict.Sample(0.2, {"giadrome.clip_player[1]": 2.5, "moves.started": 4, "own.plays": 3}),
    ]
    census = hits.census([], 10.0)
    written = run._write_records(scenario, samples, census, tmp_path)
    assert written == [run.SERIES_FILE, run.CENSUS_FILE]
    rows = [json.loads(line) for line in (tmp_path / run.SERIES_FILE).read_text().splitlines()]
    assert rows[0] == {
        "t": 0.0,
        "giadrome.clip_player[1]": 1.5,
        "moves.started": None,
        "own.plays": 3,
    }
    assert [row["t"] for row in rows] == [0.0, 0.2]
    document = json.loads((tmp_path / run.CENSUS_FILE).read_text())
    assert document["label"] == "giadrome" and document["seconds"] == 10.0


def test_nothing_is_written_for_a_record_that_asks_for_nothing(tmp_path):
    assert run._write_records(model.loads(TEXT), [], None, tmp_path) == []
    assert list(tmp_path.iterdir()) == []
