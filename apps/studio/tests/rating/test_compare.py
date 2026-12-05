# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace

from mhfu_port.rating.model import JudgeRef, Metric, Scorecard
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.rating.score import score_part
from mhfu_port.testing import Synthetic
from mhfu_studio.rating import compare

RUBRIC = default_rubric()
SYNTHETIC = Synthetic(RUBRIC)


def card(**static: str) -> Scorecard:
    return SYNTHETIC.card(**static)  # type: ignore[arg-type]


def with_static(base: Scorecard, **values: float) -> Scorecard:
    """`base` with the static metrics of `values` set (their verdict from the rubric)."""
    metrics = []
    for item in base.parts[0].metrics:
        if item.id in values:
            rule = RUBRIC.rule("static", item.id)
            assert rule is not None
            tear = values[item.id]
            verdict = "pass" if tear <= (rule.pass_mark or 0) else "warn"
            item = replace(item, value=tear, verdict=verdict)
        metrics.append(item)
    return replace(base, parts=[score_part(RUBRIC, "static", metrics), *base.parts[1:]])


def with_live(base: Scorecard, **runs: list[float]) -> Scorecard:
    metrics = [
        Metric(
            item.id,
            "pass",
            sorted(runs[item.id])[len(runs[item.id]) // 2],
            runs=list(runs[item.id]),
            source="census",
        )
        if item.id in runs
        else item
        for item in base.parts[2].metrics
    ]
    return replace(base, parts=[*base.parts[:2], score_part(RUBRIC, "live", metrics)])


def identity(base: Scorecard, **fields: str) -> Scorecard:
    return replace(base, build=replace(base.build, **fields))


def test_two_identical_cards_have_no_regression():
    found = compare.compare(RUBRIC, card(), card())
    assert (found.regressions, found.skipped) == ([], [])


def test_a_worse_static_verdict_is_a_regression():
    found = compare.compare(RUBRIC, card(tip="fail"), card())
    assert [(item.metric, item.test) for item in found.regressions] == [
        ("tip", "verdict pass -> fail")
    ]


def test_a_better_verdict_is_none():
    assert compare.compare(RUBRIC, card(), card(tip="fail")).regressions == []


def test_a_number_worsening_past_the_tolerance_is_a_regression_and_within_it_is_not():
    before = with_static(card(), fork_tear=30.0)
    assert compare.compare(RUBRIC, with_static(card(), fork_tear=35.0), before).regressions == []
    found = compare.compare(RUBRIC, with_static(card(), fork_tear=35.5), before)
    assert [(item.metric, item.before, item.now) for item in found.regressions] == [
        ("fork_tear", 30.0, 35.5)
    ]


def test_a_pass_that_becomes_a_warn_is_one_regression_not_two():
    found = compare.compare(
        RUBRIC, with_static(card(), fork_tear=94.0), with_static(card(), fork_tear=30.0)
    )
    assert [item.test for item in found.regressions] == ["verdict pass -> warn"]


def test_an_incomplete_part_compares_to_nothing():
    broken = replace(
        card(), parts=[replace(card().parts[0], verdict="incomplete"), *card().parts[1:]]
    )
    assert compare.compare(RUBRIC, broken, card()).regressions == []


def test_a_clip_that_drops_a_criterion_regresses_when_judge_and_rubric_match():
    before = SYNTHETIC.card([SYNTHETIC.clip("idle", iou=1.0), SYNTHETIC.clip("roar", iou=1.0)])
    worse = SYNTHETIC.card(
        [
            SYNTHETIC.clip("idle", iou=1.0),
            SYNTHETIC.clip("roar", {**SYNTHETIC.uniform(5), "tail": 3}, 1.0),
        ]
    )
    found = compare.compare(RUBRIC, worse, before)
    assert [(item.metric, item.before, item.now) for item in found.regressions] == [
        ("tail roar", 5, 3)
    ]


def test_a_silhouette_drop_of_two_hundredths_regresses():
    before = SYNTHETIC.card([SYNTHETIC.clip("idle", iou=1.0)])
    assert (
        compare.compare(
            RUBRIC, SYNTHETIC.card([SYNTHETIC.clip("idle", iou=0.985)]), before
        ).regressions
        == []
    )
    found = compare.compare(RUBRIC, SYNTHETIC.card([SYNTHETIC.clip("idle", iou=0.97)]), before)
    assert [item.metric for item in found.regressions] == ["silhouette_iou idle"]


def test_a_render_part_judged_by_another_judge_is_not_compared():
    before = SYNTHETIC.card([SYNTHETIC.clip("idle", iou=1.0)])
    worse = replace(
        SYNTHETIC.card([SYNTHETIC.clip("idle", SYNTHETIC.uniform(2), 1.0)]),
        judge=JudgeRef("x", "other"),
    )
    found = compare.compare(RUBRIC, worse, before)
    assert found.regressions == [] and "render" in found.skipped[0]


def test_a_shifted_live_sample_regresses_and_an_unchanged_one_does_not():
    base = replace(
        card(), build=replace(card().build, prx_sha256="p", emulator="e", save_sha256="s")
    )
    before = with_live(base, hits_rate=[16, 22, 8, 34, 12])
    found = compare.compare(RUBRIC, with_live(base, hits_rate=[3, 5, 4, 6, 2]), before)
    assert [(item.metric, item.test) for item in found.regressions] == [
        ("hits_rate", "mann-whitney p=0.004")
    ]
    assert (
        compare.compare(RUBRIC, with_live(base, hits_rate=[16, 22, 8, 34, 12]), before).regressions
        == []
    )


def test_a_gate_that_counts_one_more_regresses():
    base = identity(card(), prx_sha256="p")
    before = with_live(base, no_crash=[0, 0, 0, 0, 0])
    found = compare.compare(RUBRIC, with_live(base, no_crash=[1, 1, 1, 1, 1]), before)
    assert [item.metric for item in found.regressions] == ["no_crash"]


def test_live_parts_of_another_prx_or_emulator_are_not_comparable():
    before = with_live(identity(card(), prx_sha256="old"), hits_rate=[16, 22, 8, 34, 12])
    now = with_live(identity(card(), prx_sha256="new"), hits_rate=[3, 5, 4, 6, 2])
    found = compare.compare(RUBRIC, now, before)
    assert found.regressions == [] and "not comparable" in found.skipped[0]


def test_a_live_part_of_another_scenario_file_is_not_compared():
    before = with_live(identity(card(), prx_sha256="p"), hits_rate=[16, 22, 8, 34, 12])
    now = with_live(identity(card(), prx_sha256="p"), hits_rate=[3, 5, 4, 6, 2])
    now = replace(now, build=replace(now.build, scenario_sha256={"port_fights.toml": "f" * 64}))
    found = compare.compare(RUBRIC, now, before)
    assert found.regressions == [] and "scenario file" in found.skipped[0]


def test_a_sever_step_that_stops_holding_regresses():
    base = identity(card(), prx_sha256="p")

    def with_sever(card_: Scorecard, held: bool) -> Scorecard:
        metrics = [
            Metric("sever", "pass" if held else "fail", held) if item.id == "sever" else item
            for item in card_.parts[2].metrics
        ]
        return replace(card_, parts=[*card_.parts[:2], replace(card_.parts[2], metrics=metrics)])

    found = compare.compare(RUBRIC, with_sever(base, False), with_sever(base, True))
    assert [item.metric for item in found.regressions] == ["sever"]
