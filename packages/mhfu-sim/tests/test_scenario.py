# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
from pathlib import Path
from typing import Any

import pytest
import tomli_w
from mhfu.scenario import ScenarioError, load_result, tiers
from mhfu_sim import cli
from mhfu_sim import scenario as sim_scenario
from mhfu_sim.scenario import SimRefused, run_file

EXAMPLE = Path(__file__).resolve().parents[3] / "scenarios" / "example.toml"
CLOSE_IN = """
local tigrex
function mhfu_tick()
  for _, ent in ipairs(mhfu.entities_of_type(mhfu.MON_TIGREX)) do
    mhfu.entity_set_pos(ent, 100.0, 0.0, 100.0)
    mhfu.entity_set_size(ent, 0.5)
  end
end
mhfu.log("[probe] ready")
"""
BASE: dict[str, Any] = {
    "schema": 1,
    "name": "probe",
    "build": {"mods": ["probe.lua"]},
    "start": {"quest": "Giadrome"},
    "player": {"health": "max", "position": [100.0, 100.0], "facing": 90.0, "weapon": "drawn"},
    "monster": [{"label": "tigrex", "species": "Tigrex", "summon": {"distance": 500.0}}],
    "run": {"seconds": 4.0, "sample_hz": 2.0},
    "metric": [
        {"name": "size", "value": "tigrex.size_scale"},
        {"name": "close_after", "first_true": "dist(player, tigrex) < 50"},
    ],
    "expect": [
        {"name": "alive", "always": "player.health > 0"},
        {"name": "armed", "at_end": "game.weapon_drawn == 1"},
        {"name": "shrinks", "at_end": "metric.size.last == 0.5"},
        {"name": "comes close", "eventually": "dist(player, tigrex) < 50", "within": 2.0},
        {"name": "loaded", "count": {"log": "ready"}, "min": 1},
    ],
}


@pytest.fixture
def make(tmp_path: Path):
    """Writes the probe mod and a scenario of BASE with `changes` merged over it; its path."""

    def write(mod: str = CLOSE_IN, **changes: Any) -> Path:
        (tmp_path / "probe.lua").write_text(mod, encoding="utf-8")
        path = tmp_path / "probe.toml"
        path.write_text(tomli_w.dumps(copy.deepcopy(BASE) | changes), encoding="utf-8")
        return path

    return write


def test_a_passing_run(make, tmp_path):
    result = run_file(make(), root=tmp_path)
    assert [(check.name, check.verdict) for check in result.checks] == [
        ("alive", "pass"),
        ("armed", "pass"),
        ("shrinks", "pass"),
        ("comes close", "pass"),
        ("loaded", "pass"),
    ]
    assert (result.verdict, result.exit_code, result.guards) == ("pass", 0, [])
    assert result.metrics["close_after"] == 0.5
    assert result.metrics["size"]["n"] == 9
    assert result.emulator.launcher == "sim"
    assert result.build.manifest.keys() == {"probe.lua"}


def test_a_failing_check(make, tmp_path):
    expect = [{"name": "far", "always": "dist(player, tigrex) > 1000"}]
    result = run_file(make(expect=expect), root=tmp_path)
    assert (result.verdict, result.exit_code) == ("fail", 1)
    assert result.checks[0].evidence.time is not None


def test_a_check_without_a_reading_is_invalid(make, tmp_path):
    expect = [{"name": "never reads", "eventually": "tigrex.engage > 5", "within": 100.0}]
    result = run_file(make(expect=expect), root=tmp_path)
    assert (result.checks[0].verdict, result.verdict) == ("inconclusive", "invalid")


def test_steps_and_writes_fire_at_their_times(make, tmp_path):
    steps = [
        {"at": 1.0, "rig": "teleport", "args": [0.0, 0.0]},
        {"at": 2.0, "write": "player.health", "value": 7},
        {"every": 1.0, "until": 3.0, "rig": "summon"},
    ]
    expect = [
        {"name": "home", "at_end": "dist(player, tigrex) == 600.0"},
        {"name": "hurt", "eventually": "player.health == 7", "within": 3.0, "after": 2.0},
        {"name": "moved", "count": {"changes": "player.health"}, "min": 1, "max": 1},
    ]
    result = run_file(make("", step=steps, expect=expect), root=tmp_path)
    assert [check.verdict for check in result.checks] == ["pass", "pass", "pass"]


def test_a_guard_makes_the_run_invalid(make, tmp_path):
    steps = [{"at": 1.0, "write": "player.health", "value": 0}]
    result = run_file(make(step=steps), root=tmp_path)
    assert [guard.guard for guard in result.guards] == ["G1"]
    assert result.verdict == "invalid"


def test_leaving_the_area_is_invalid_unless_free(make, tmp_path):
    leave = "function mhfu_tick() mhfu.write_u16(mhfu.addr.AREA_INDEX, 3) end"
    moved = run_file(make(leave), root=tmp_path)
    assert ([guard.guard for guard in moved.guards], moved.verdict) == (["G2"], "invalid")
    free = run_file(make(leave, run=BASE["run"] | {"area": "free"}), root=tmp_path)
    assert (free.guards, free.verdict) == ([], "fail")


def test_a_mod_that_does_not_compile_is_an_error(make, tmp_path):
    result = run_file(make("x = = 1"), root=tmp_path)
    assert (result.verdict, [guard.guard for guard in result.guards]) == ("error", ["G4"])
    assert result.exit_code == 3


def test_a_sim_crash_is_an_error(make, tmp_path):
    result = run_file(make("function mhfu_tick() mhfu.read_u8(1, 2) end"), root=tmp_path)
    assert result.verdict == "error"
    assert "SimError" in result.guards[0].reason


def test_a_fault_in_the_log_is_an_error(make, tmp_path):
    result = run_file(make('mhfu.log("exec entry not original")'), root=tmp_path)
    assert (result.verdict, result.guards[0].reason) == ("error", "exec entry not original")


def test_libraries_are_staged_like_the_stick(make, tmp_path):
    (tmp_path / "answer.lua").write_text("return { value = 42 }", encoding="utf-8")
    mod = 'mhfu.log("[probe] ready " .. require("answer").value)'
    expect = [{"name": "required", "count": {"log": "ready 42"}, "min": 1}]
    path = make(mod, build={"mods": ["probe.lua"], "libs": ["answer.lua"]}, expect=expect)
    assert run_file(path, root=tmp_path).verdict == "pass"


def test_the_village_runs_a_village_screen(make, tmp_path):
    expect = [{"name": "screen", "at_end": "game.screen_state == 22"}]
    path = make("", start={"quest": "Giadrome", "until": "village"}, expect=expect)
    assert run_file(path, root=tmp_path).verdict == "pass"


def test_a_scenario_the_sim_cannot_run_is_refused(make, tmp_path):
    with pytest.raises(SimRefused, match="build.bridge"):
        run_file(make(build={"mods": ["probe.lua"], "bridge": True}), root=tmp_path)


def test_a_file_that_is_no_scenario(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text('schema = 2\nname = "X"\n', encoding="utf-8")
    with pytest.raises(ScenarioError, match="bad.toml"):
        run_file(path, root=tmp_path)


def test_every_action_the_tier_names_is_played():
    assert set(sim_scenario.ACTIONS) == set(tiers.SIM_ACTIONS)


def test_the_result_is_valid_json(make, tmp_path):
    out = tmp_path / "result.json"
    assert cli.main(["scenario", str(make()), "--root", str(tmp_path), "--json", str(out)]) == 0
    assert load_result(out).verdict == "pass"


def test_the_cli_prints_the_verdict(make, tmp_path, capsys):
    assert cli.main(["scenario", str(make()), "--root", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "probe: pass"
    assert lines[1].split()[:2] == ["pass", "alive"]


def test_the_cli_refuses_the_example_and_says_why(capsys):
    assert cli.main(["scenario", str(EXAMPLE)]) == cli.EXIT_REFUSED
    reasons = capsys.readouterr().err
    assert "step[0].rig = 'aim'" in reasons
    assert "framework: the simulator keeps no framework status block" in reasons


def test_the_cli_reports_a_missing_mod(make, tmp_path, capsys):
    assert cli.main(["scenario", str(make()), "--root", str(tmp_path / "elsewhere")]) == 3
    assert "probe.lua" in capsys.readouterr().err
