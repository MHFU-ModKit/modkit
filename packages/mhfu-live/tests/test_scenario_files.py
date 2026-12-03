# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from pathlib import Path

import pytest
from mhfu.scenario import Scenario, load, names
from mhfu_live.scenario import run, suite

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = ROOT / "scenarios"
FILES = sorted(SCENARIOS.glob("*.toml"))
SCENARIO_BY_NAME = {scenario.name: scenario for scenario in map(load, FILES)}
SMOKE = {"boot_core", "events_reach_lua", "em_vhook_rule", "port_rides", "hot_reload"}
FAULT_CHECK = "no fault line"
"""The name of the check that no `names.FAULT_LINES` line appears."""
FIGHT_SECONDS = 300.0
"""A port in `ports/` fights this long in `full`."""


def built(attribute: str) -> set[str]:
    """What the scenarios put on the stick under `attribute` of their build."""
    return {
        path
        for scenario in SCENARIO_BY_NAME.values()
        for path in getattr(scenario.build, attribute)
    }


def sources(scenario: Scenario) -> list[str]:
    return [source.log for source in scenario.sources() if source.log is not None]


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_a_scenario_passes_the_offline_checks(path: Path) -> None:
    scenario = load(path)
    assert path.stem == scenario.name
    assert run.check(scenario, ROOT) == []


def test_smoke_holds_the_five_of_the_spec() -> None:
    members = {scenario.name for _, scenario in suite.members("smoke", SCENARIOS)}
    assert SMOKE <= members


def test_full_is_every_file() -> None:
    assert len(suite.members("full", SCENARIOS)) == len(FILES)


def test_every_probe_mod_is_in_a_build() -> None:
    probes = {f"scenarios/mods/{path.name}" for path in (SCENARIOS / "mods").glob("probe_*.lua")}
    assert probes and probes <= built("mods")
    assert {
        f"scenarios/mods/lib/{path.name}" for path in (SCENARIOS / "mods/lib").glob("*.lua")
    } <= (built("libs"))


def test_every_example_runs_in_a_scenario() -> None:
    examples = {
        f"framework/lua/examples/{path.name}"
        for path in (ROOT / "framework/lua/examples").glob("*.lua")
    }
    assert examples <= built("mods")


def test_every_port_fights_for_five_minutes() -> None:
    for manifest in (ROOT / "ports").glob("*.toml"):
        fights = [
            scenario
            for scenario in SCENARIO_BY_NAME.values()
            if f"ports/{manifest.name}" in scenario.build.ports
            and scenario.run.seconds >= FIGHT_SECONDS
        ]
        assert fights, manifest.name


def test_every_brain_is_deployed() -> None:
    brains = {f"brains/{path.name}" for path in (ROOT / "brains").glob("em*.toml")}
    assert brains <= built("brains")


def test_a_log_check_and_a_hot_reload_run_in_a_quest() -> None:
    """In the village the framework holds log lines and skips the hot-reload scan."""
    for scenario in SCENARIO_BY_NAME.values():
        reloads = any("reloads" in text for text in scenario.sampled())
        if sources(scenario) or reloads:
            assert scenario.start.until == "quest", scenario.name


def test_a_fault_check_catches_every_fault_line() -> None:
    assert any(
        check.name == FAULT_CHECK
        for scenario in SCENARIO_BY_NAME.values()
        for check in scenario.expect
    )
    for scenario in SCENARIO_BY_NAME.values():
        for check in scenario.expect:
            if check.name == FAULT_CHECK:
                assert check.count is not None and check.count.log
                assert all(re.search(check.count.log, line) for line in names.FAULT_LINES)
