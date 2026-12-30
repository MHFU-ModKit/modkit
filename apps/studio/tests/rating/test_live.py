# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from mhfu_live import hits
from mhfu_port.layout import Layout
from mhfu_port.model import ANIMATION
from mhfu_port.rating.model import Metric
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.testing import model_pac
from mhfu_studio.rating import flow, live, original
from mhfu_studio.rating.live import Run
from mhp_formats.anim import slot_offsets
from mhp_formats.pac import Pac

from .conftest import BASE, census, make_result, make_run, pair, row, write_run

RUBRIC = default_rubric()
OWN = int(addresses.OWN_MOVE_MAIN)
NATIVE_NODE = BASE - 0x100


def by_id(evidence: live.Evidence, cap: bool = False) -> dict[str, Metric]:
    return {metric.id: metric for metric in live.metrics(RUBRIC, evidence, cap=cap)}


def rated(fights: list[live.Run], **fields: Any) -> dict[str, Metric]:
    return by_id(live.Evidence(fights, [make_run()], **fields))


def test_a_crash_or_an_error_fails_the_gate():
    crashed = [make_run(1), make_run(2, "error"), make_run(3, guards=["G3"])]
    found = by_id(live.Evidence(crashed, []))["no_crash"]
    assert (found.verdict, found.value) == ("fail", 2)
    assert "seed 2" in found.detail and "15 emulated minutes" in found.detail


def test_clean_runs_pass_the_gate_and_a_hook_guard_is_a_crash():
    assert by_id(live.Evidence([make_run(1), make_run(2)], []))["no_crash"].verdict == "pass"
    assert by_id(live.Evidence([make_run(1, guards=["G4"])], []))["no_crash"].verdict == "fail"
    assert by_id(live.Evidence([make_run(1, guards=["G1"])], []))["no_crash"].verdict == "pass"


def test_invalid_runs_count_and_are_left_out_of_the_values():
    fights = [make_run(seed, moves=50) for seed in (1, 2)] + [make_run(3, "invalid", moves=0)]
    found = rated(fights)
    assert found["valid_runs"].verdict == "warn" and found["valid_runs"].value == 1
    assert found["moves_rate"].runs == [10.0, 10.0]


def test_more_than_half_invalid_fails():
    fights = [make_run(1, "invalid"), make_run(2, "invalid"), make_run(3)]
    assert rated(fights)["valid_runs"].verdict == "fail"


def test_drawn_is_the_slowest_run_and_a_run_that_never_draws_takes_its_whole_length():
    quick = [row(0.0, drawn=False), row(8.0, drawn=True)]
    slow = [row(0.0, drawn=False), row(30.0, drawn=True)]
    assert rated([make_run(1, series=quick)])["drawn"].verdict == "pass"
    found = rated([make_run(1, series=quick), make_run(2, series=slow)])["drawn"]
    assert (found.verdict, found.value) == ("fail", 30.0)
    never = rated([make_run(1, series=[row(0.0, drawn=False)])])["drawn"]
    assert never.value == 300.0 and never.verdict == "fail"


def test_a_rate_is_judged_against_the_native_median_over_the_runs():
    fights = [make_run(seed, moves=5 * rate) for seed, rate in enumerate([8, 12, 16, 22, 34], 1)]
    native = [make_run(seed, moves=5 * 30) for seed in range(1, 6)]
    found = rated(fights, native_fights=native)["moves_rate"]
    assert (found.value, found.interval, found.runs) == (16.0, (8.0, 34.0), [8, 12, 16, 22, 34])
    assert found.verdict == "undecided"
    assert "native median 30" in found.detail


def test_a_rate_without_a_native_baseline_is_absent():
    assert rated([make_run(1, moves=50)])["moves_rate"].verdict == "absent"


def test_a_clear_rate_passes_and_the_cap_settles_an_undecided_one():
    native = [make_run(seed, moves=50) for seed in range(1, 6)]
    quick = [make_run(seed, moves=5 * 20) for seed in range(1, 6)]
    assert rated(quick, native_fights=native)["moves_rate"].verdict == "pass"
    mixed = [make_run(seed, moves=5 * rate) for seed, rate in enumerate([2, 4, 11, 14, 30], 1)]
    assert rated(mixed, native_fights=native)["moves_rate"].verdict == "undecided"
    capped = by_id(live.Evidence(mixed, [], native_fights=native), cap=True)
    assert capped["moves_rate"].verdict == "warn"


def test_undecided_asks_for_more_runs_but_not_over_the_sever():
    metrics = [Metric("moves_rate", "undecided"), Metric("sever", "undecided")]
    assert live.undecided(metrics)
    assert not live.undecided([Metric("sever", "undecided"), Metric("drawn", "pass")])


def test_pairs_held_counts_host_entries_of_a_second_and_a_half():
    sheet = census({"1,2": pair([0.5, 2.0, 3.0]), f"{OWN},4": pair([0.1, 0.2]), "3,1": pair([1.5])})
    found = rated([make_run(1, census=sheet)])["pairs_held"]
    assert found.value == 75.0


def test_hits_damage_and_the_share_come_from_the_census():
    sheet = census(
        {"1,2": pair([], hits=3, damage=90, spawns=6), "2,1": pair([], hits=1, damage=10, spawns=2)}
    )
    run = make_run(1, minutes=2.0, census=sheet)
    native = [
        make_run(1, minutes=2.0, census=census({"1,2": pair([], hits=8, damage=200, spawns=8)}))
    ]
    found = rated([run], native_fights=native)
    assert found["hits_rate"].value == 2.0
    assert found["damage_rate"].value == 50.0
    assert found["hit_share"].value == 50.0
    assert found["hits_rate"].verdict == "undecided" or found["hits_rate"].verdict in (
        "pass",
        "fail",
    )


def test_own_played_is_the_share_of_ended_moves_that_played_through():
    ends = [
        row(0.0, ends={"clip": 0, "back": 0, "pair": 0}),
        row(9.0, ends={"clip": 6, "back": 2, "pair": 2}),
    ]
    found = rated([make_run(1, series=ends)], own_total=10)["own_played"]
    assert found.value == 80.0 and found.verdict in ("pass", "undecided")


def test_a_port_with_no_own_moves_has_no_own_played():
    assert rated([make_run(1)], own_total=0)["own_played"].verdict == "n/a"


def test_own_played_is_zero_when_nothing_ended():
    ends = [row(0.0, ends={"clip": 0}), row(9.0, ends={"clip": 0})]
    found = rated([make_run(1, series=ends)], own_total=3)["own_played"]
    assert (found.value, found.verdict) == (0.0, "fail")


def test_own_played_is_absent_without_a_series_to_read():
    assert rated([make_run(1)], own_total=3)["own_played"].verdict == "absent"


def test_own_variety_is_reported_not_scored():
    series = [row(0.0, tag=3), row(1.0, tag=0xFF), row(2.0, tag=7), row(3.0, tag=3)]
    found = rated([make_run(1, series=series)], own_total=4)["own_variety"]
    assert (found.verdict, found.value) == ("n/a", 50.0)


def clip(seconds: float, node: int, phase: float, end: float = 10.0) -> dict[str, Any]:
    return row(seconds, clip=[node, phase, end, 1.0], pac=[BASE, BASE + 1000])


def test_a_restarted_clip_is_a_new_run_and_a_node_outside_the_pac_is_no_provenance():
    series = [
        clip(0, BASE + 8, 9.0),
        clip(1, BASE + 8, 1.0),
        clip(2, BASE + 8, 10.0),
        clip(3, NATIVE_NODE, 0.0),
        clip(4, NATIVE_NODE, 1.0),
    ]
    found = rated([make_run(1, series=series)], pac_size=1000)
    assert found["clip_provenance"].value == pytest.approx(200 / 3, abs=1e-3)


@pytest.mark.parametrize("pac", [[BASE, BASE + 1016], [0, 0]], ids=["another", "not resident"])
def test_a_pac_that_is_not_the_built_one_is_no_provenance(pac: list[int]):
    series = [row(0.0, clip=[BASE + 8, 1.0, 10.0, 1.0], pac=pac)]
    assert rated([make_run(1, series=series)], pac_size=1000)["clip_provenance"].value == 0.0


def test_no_clip_node_means_no_provenance():
    series = [clip(0, 0, 0.0), clip(1, 0, 1.0)]
    found = rated([make_run(1, series=series)], pac_size=1000)
    assert found["clip_provenance"].verdict == "absent"


def test_sink_and_stand_read_the_clearance_against_the_native():
    heights = [0.5, 1.0, 2.0, 3.0, -1.0, 0.0]
    fights = [
        make_run(
            seed, series=[row(second, clearance=height) for second, height in enumerate(heights)]
        )
        for seed in range(1, 4)
    ]
    native = [
        make_run(
            seed, series=[row(second, clearance=height) for second, height in enumerate(heights)]
        )
        for seed in range(1, 4)
    ]
    found = rated(fights, native_fights=native)
    assert found["stand"].verdict == "pass" and found["stand"].value == 0.75
    assert found["sink"].verdict == "pass"
    deep = [
        make_run(
            seed,
            series=[row(second, clearance=height - 90) for second, height in enumerate(heights)],
        )
        for seed in range(1, 4)
    ]
    assert rated(deep, native_fights=native)["sink"].verdict == "fail"
    assert rated(deep, native_fights=native)["stand"].verdict == "fail"


def test_a_series_without_clearance_is_absent():
    assert rated([make_run(1, series=[row(0, drawn=True)])])["sink"].verdict == "absent"


def test_sever_passes_when_every_run_held():
    held = [
        make_run(seed, series=[row(0, cut=1, severed=False), row(3, cut=0, severed=True)])
        for seed in (1, 2, 3)
    ]
    found = by_id(live.Evidence([make_run()], held))["sever"]
    assert found.verdict == "pass" and found.runs == [True, True, True]


def test_one_run_that_did_not_hold_fails_the_sever_and_a_miss_is_no_fail():
    moved = [row(0, cut=1, severed=False), row(3, cut=0, severed=True)]
    runs = [make_run(1, series=moved), make_run(2, "fail", series=moved)]
    assert by_id(live.Evidence([make_run()], runs))["sever"].verdict == "fail"
    missed = [
        make_run(1, series=moved),
        make_run(2, "fail", series=[row(0, cut=1, severed=False)] * 3),
    ]
    found = by_id(live.Evidence([make_run()], missed))["sever"]
    assert found.verdict == "pass" and "never moved the cut counter" in found.detail
    only_missed = [make_run(2, "fail", series=[row(0, cut=1, severed=False)] * 3)]
    assert by_id(live.Evidence([make_run()], only_missed))["sever"].verdict == "undecided"


def test_the_rules_and_sources_are_written_into_the_metrics():
    found = live.metrics(
        RUBRIC,
        live.Evidence([make_run()], [], sources={"port_fights.toml": "ab" * 32}),
    )
    assert len(found) == len(RUBRIC.live)
    assert all(metric.rule for metric in found)
    assert found[0].source == RUBRIC.live[0].source


def test_runs_are_read_back_with_their_series_and_census(tmp_path: Path):
    run = make_run(3, series=[row(0.0, drawn=True)], census=census({"1,2": pair([1.0])}))
    write_run(tmp_path, 3, run)
    read = live.read_run(tmp_path, 3)
    assert read.series == run.series and read.census == run.census
    assert read.result.verdict == "pass"


def test_a_retried_run_is_read_from_its_retry_folder(tmp_path: Path):
    write_run(tmp_path, 1, make_run(1, "invalid"))
    (tmp_path / "seed-1").rename(tmp_path / "seed-1.retry")
    write_run(tmp_path, 1, make_run(1, "invalid"))
    assert live.read_run(tmp_path, 1).folder.name == "seed-1.retry"


def test_the_native_key_changes_with_every_identity():
    base = live.native_key(make_result())
    assert live.native_key(make_result()) == base
    assert live.native_key(make_result(prx="q" * 64)) != base
    assert live.native_key(make_result(scenario="a" * 64)) != base


PACK_AT = 0x9A00000
PAC = model_pac(carried=True)
TURN = slot_offsets(Pac.from_bytes(PAC).entries[ANIMATION])[0][1]
BITES = {1: [flow.OwnPlay("bite", 0.0, 60.0, (flow.Spawn(7, 20.0),))]}


def fought(spawn_at: float, left: float) -> Run:
    """A run that played `TURN` twice, its attack at `spawn_at`, and left it at `left`."""

    def event(kind: str, seconds: float, node: int, frame: float, **more: Any) -> dict[str, Any]:
        where = [0.0, 100.0 * seconds, 0, 0.0, 0.0]
        return {"k": kind, "t": seconds, "clip": [node, frame, 90.0, 0, 1], "at": where, **more}

    turn = PACK_AT + TURN
    events = [event(hits.CLIP, 1.0, 0, 0.0)]
    for start in (1.0, 9.0):
        events += [
            event(hits.SPAWN, start + 1, turn, spawn_at, id=7),
            event(hits.CLIP, start + 2, turn, left),
        ]
    return make_run(census=census({}) | {"events": events, "seconds": 300.0})


@pytest.mark.parametrize(
    ("spawn_at", "left", "verdicts"),
    [
        (20.0, 60.0, ("pass", "pass")),
        (40.0, 60.0, ("fail", "pass")),
        (20.0, 30.0, ("pass", "fail")),
    ],
    ids=["as-the-donor", "late", "cut"],
)
def test_the_clip_metrics_read_the_census(spawn_at, left, verdicts):
    port = flow.Monster.read(PAC, BITES)
    native = flow.Monster.read(PAC)
    found = rated(
        [fought(spawn_at, left)] * 5, port=port, host=native, native_fights=[fought(20, 60)]
    )
    assert (found["hit_window"].verdict, found["cut_short"].verdict) == verdicts
    assert found["silent_attack"].value == 0.0
    assert found["join_jump"].detail.startswith("native median")


def test_the_original_is_what_the_behaviour_metrics_compare_with():
    port = flow.Monster.read(PAC, BITES, placed=Layout({1: 200}))
    fights = [fought(20.0, 60.0)] * 5
    steps = original.shown(port.fight(fights[0].census or {}))
    assert [step.clip for step in steps.steps] == [200, 200]
    found = rated(fights, port=port, originals=[steps] * 3)
    assert {found[name].verdict for name in original.MEASURES} == {"pass"}
    other = original.Shown([step._replace(clip=9) for step in steps.steps], 300.0)
    found = rated(fights, port=port, originals=[other] * 3)
    assert (found["move_mix"].verdict, found["move_order"].verdict) == ("fail", "fail")
    few = rated(fights, port=port, originals=[steps] * 2)["move_mix"]
    assert (few.verdict, few.detail) == ("n/a", "needs 3 recorded fights of the original")


def test_the_clip_metrics_need_own_moves_and_a_census_with_clips():
    bare = flow.Monster.read(PAC)
    found = rated([fought(20.0, 60.0)], port=bare)
    assert {found[name].verdict for name in ("hit_window", "cut_short", "silent_attack")} == {"n/a"}
    assert rated([make_run()], port=bare)["join_jump"].verdict == "absent"
