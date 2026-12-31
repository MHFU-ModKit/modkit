# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu.scenario import Scenario, load
from mhfu_live.scenario import run, suite

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = ROOT / "scenarios"
FILES = sorted(SCENARIOS.glob("*.toml"))
SCENARIO_BY_NAME = {scenario.name: scenario for scenario in map(load, FILES)}
SMOKE = {"boot_core", "events_reach_lua", "em_vhook_rule", "port_rides", "hot_reload"}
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


def test_every_rewrite_is_written_by_a_step() -> None:
    rewrites = {
        f"scenarios/mods/rewrites/{path.name}"
        for path in (SCENARIOS / "mods/rewrites").glob("*.lua")
    }
    written = {
        str(step.args[1])
        for scenario in SCENARIO_BY_NAME.values()
        for step in scenario.step
        if step.rig == "rewrite_mod"
    }
    assert rewrites and rewrites <= written


def test_every_example_runs_in_a_scenario() -> None:
    examples = {
        f"framework/lua/examples/{path.name}"
        for path in (ROOT / "framework/lua/examples").glob("*.lua")
    }
    assert examples <= built("mods")


def test_every_manifest_is_planned_for_a_fight_and_a_sever() -> None:
    manifests = sorted((ROOT / "ports").glob("*.toml"))
    jobs = suite.plan(
        "full",
        suite.members("full", SCENARIOS),
        ROOT,
        lambda scenario, stick, **kwargs: "key",
        ports=manifests,
    )
    for manifest in manifests:
        planned = {job.scenario.name: job for job in jobs if job.port == manifest}
        assert {"port_fights", "port_sever"} <= set(planned), manifest.name
        assert planned["port_fights"].scenario.run.seconds >= FIGHT_SECONDS, manifest.name


def test_a_port_file_takes_its_port_from_the_command_line() -> None:
    ported = [scenario for scenario in SCENARIO_BY_NAME.values() if scenario.takes_port]
    assert {scenario.name for scenario in ported} == {"port_fights", "port_sever"}
    for scenario in ported:
        assert not scenario.build.ports and scenario.build.native_mods and scenario.build.bridge


def test_a_file_that_builds_a_port_on_the_tigrex_binds_it() -> None:
    """Its monster goes by the port's own number, which a plain species does not find."""
    built = {
        scenario.name
        for scenario in SCENARIO_BY_NAME.values()
        if scenario.port_label and not scenario.takes_port
    }
    assert built == {"port_rides", "example_ported_brute", "example_ported_zinogre"}


def test_the_recorded_series_and_census_name_the_port() -> None:
    fights = SCENARIO_BY_NAME["port_fights"]
    assert fights.record.census == fights.port_label
    assert {"port.clearance", "port.clip_player", "moves.end_counts", "own.tag_slot"} <= set(
        fights.record.series
    )


def test_every_brain_is_deployed() -> None:
    brains = {f"brains/{path.name}" for path in (ROOT / "brains").glob("em*.toml")}
    assert brains <= built("brains")


def test_a_log_check_and_a_hot_reload_run_in_a_quest() -> None:
    """In the village the framework holds log lines and skips the hot-reload scan."""
    for scenario in SCENARIO_BY_NAME.values():
        reloads = any("reloads" in text for text in scenario.sampled())
        if sources(scenario) or reloads:
            assert scenario.start.until == "quest", scenario.name
