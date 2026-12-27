# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses

import pytest
from mhfu.findings import Finding
from mhfu_port.rating.model import Metric, Part, RatingError
from mhfu_port.rating.score import (
    check_judgement,
    clip_score,
    finding_verdict,
    incomplete_part,
    marks,
    overall,
    render_part,
    score_part,
    verdict_of,
)


def rule_of(rubric, part, name):
    return rubric.rule(part, name)


def unweighted(rubric, name):
    """`rubric` with criterion `name` weighted 0."""
    criteria = [
        dataclasses.replace(criterion, weight=0.0) if criterion.id == name else criterion
        for criterion in rubric.render.criteria
    ]
    return dataclasses.replace(rubric, render=dataclasses.replace(rubric.render, criteria=criteria))


@pytest.mark.parametrize(
    ("name", "value", "verdict"),
    [
        ("fork_tear", 40, "pass"),
        ("fork_tear", 40.5, "warn"),
        ("fork_tear", 120, "warn"),
        ("fork_tear", 120.5, "fail"),
        ("crash_rules", 0, "pass"),
        ("crash_rules", 1, "fail"),
        ("pose", 1.0, "pass"),
        ("pose", 5, "warn"),
        ("pose", 6, "fail"),
        ("clip_coverage", 100, "pass"),
        ("clip_coverage", 95, "warn"),
        ("clip_coverage", 89.9, "fail"),
        ("own_motion", 39, "n/a"),
        ("hit_volume", 80, "pass"),
        ("hit_volume", 50, "warn"),
        ("hit_volume", 49, "fail"),
        ("tip", True, "pass"),
        ("tip", False, "fail"),
        ("fork_tear", None, "absent"),
    ],
)
def test_static_verdicts(rubric, name, value, verdict):
    assert verdict_of(rule_of(rubric, "static", name), value) == verdict


@pytest.mark.parametrize(
    ("name", "value", "reference", "verdict"),
    [
        ("moves_rate", 4, 8, "pass"),
        ("moves_rate", 3.9, 8, "fail"),
        ("moves_rate", 4, None, "absent"),
        ("pairs_held", 50, 60, "pass"),
        ("pairs_held", 49, 60, "fail"),
        ("sink", -60, -50, "pass"),
        ("sink", -75, -50, "warn"),
        ("sink", -81, -50, "fail"),
        ("stand", 10, 0, "pass"),
        ("stand", -16, 0, "fail"),
        ("stand", 5, None, "absent"),
        ("drawn", 20, None, "pass"),
        ("drawn", 21, None, "fail"),
        ("own_variety", 3, None, "n/a"),
    ],
)
def test_live_verdicts_against_the_native(rubric, name, value, reference, verdict):
    assert verdict_of(rule_of(rubric, "live", name), value, reference=reference) == verdict


def test_marks_are_numbers_where_the_native_is_known(rubric):
    assert marks(rule_of(rubric, "live", "moves_rate"), 10) == (5, None)
    assert marks(rule_of(rubric, "live", "sink"), -40) == (-50, -70)
    assert marks(rule_of(rubric, "live", "sink")) == (None, None)
    assert marks(rule_of(rubric, "static", "pose")) == (1.0, 5)


@pytest.mark.parametrize(
    ("invalid", "runs", "verdict"), [(0, 5, "pass"), (2, 5, "warn"), (3, 5, "fail")]
)
def test_invalid_runs_warn_up_to_half(rubric, invalid, runs, verdict):
    assert verdict_of(rule_of(rubric, "live", "valid_runs"), invalid, runs=runs) == verdict


def test_a_value_the_rule_cannot_read_is_an_error(rubric):
    with pytest.raises(ValueError, match="a number expected"):
        verdict_of(rule_of(rubric, "static", "pose"), "fast")
    with pytest.raises(ValueError, match="comes from findings"):
        verdict_of(rule_of(rubric, "static", "clip_health"), 1)


def test_findings_decide_by_their_worst_level():
    info, warning, error = (Finding(level, "X", "m") for level in ("info", "warning", "error"))
    assert finding_verdict([]) == "pass"
    assert finding_verdict([info]) == "pass"
    assert finding_verdict([info, warning]) == "warn"
    assert finding_verdict([warning, error]) == "fail"


def test_all_passing_static_part_scores_100(rubric, synthetic):
    part = score_part(rubric, "static", synthetic.passing("static"))
    assert (part.verdict, part.score, part.weight) == ("pass", 100.0, 0.3)


def test_a_warn_costs_half_a_metric_and_n_a_is_left_out(rubric, synthetic):
    part = score_part(rubric, "static", synthetic.passing("static", fork_tear="warn", skin="n/a"))
    scored = sum(rule.weight for rule in rubric.static) - 1
    assert part.score == pytest.approx(100 * (scored - 0.5) / scored, abs=1e-3)


def test_undecided_earns_half_a_point(rubric, synthetic):
    part = score_part(rubric, "live", synthetic.passing("live", moves_rate="undecided"))
    scored = sum(rule.weight for rule in rubric.live)
    assert part.score == pytest.approx(100 * (scored - 0.5) / scored, abs=1e-3)


def test_a_report_only_metric_has_no_weight(rubric, synthetic):
    metrics = synthetic.passing("live", own_variety="fail")
    assert score_part(rubric, "live", metrics).score == 100.0


def test_an_absent_metric_makes_the_part_incomplete(rubric, synthetic):
    part = score_part(rubric, "live", synthetic.passing("live", sink="absent"))
    assert (part.verdict, part.score) == ("incomplete", None)


def test_a_metric_left_out_counts_as_absent(rubric, synthetic):
    part = score_part(rubric, "static", synthetic.passing("static")[1:])
    assert part.verdict == "incomplete"


def test_a_failed_gate_fails_the_part_whatever_the_score(rubric, synthetic):
    part = score_part(rubric, "static", synthetic.passing("static", verify="fail"))
    assert part.verdict == "fail"
    assert part.score > 90


def test_a_failed_metric_that_is_no_gate_only_costs_points(rubric, synthetic):
    part = score_part(rubric, "static", synthetic.passing("static", pose="fail"))
    assert part.verdict == "pass"


def test_part_verdict_follows_the_score_thresholds(rubric, synthetic):
    names = [rule.id for rule in rubric.static if not rule.gate]
    warn = score_part(
        rubric, "static", synthetic.passing("static", **dict.fromkeys(names[:3], "fail"))
    )
    assert warn.verdict == "warn"
    fail = score_part(rubric, "static", synthetic.passing("static", **dict.fromkeys(names, "fail")))
    assert fail.verdict == "fail"


def test_unknown_metrics_and_the_render_part_are_refused(rubric, synthetic):
    with pytest.raises(RatingError, match="not in the rubric: invented"):
        score_part(rubric, "live", [*synthetic.passing("live"), Metric("invented", "pass")])
    with pytest.raises(RatingError, match="render_part"):
        score_part(rubric, "render", [])


def test_clip_score_is_the_weighted_mean_of_the_judged_criteria(rubric):
    scores = {"deformation": 5, "ground": 3, "tail": None, "silhouette": 1, "surface": 4}
    assert clip_score(rubric, scores) == pytest.approx(
        (0.3 * 5 + 0.2 * 3 + 0.2 * 1 + 0.1 * 4) / 0.8
    )
    assert clip_score(unweighted(rubric, "silhouette"), {"silhouette": 2}) is None
    with pytest.raises(RatingError, match="outside 1-5"):
        clip_score(rubric, {"tail": 6})


def test_render_all_fives_scores_100(rubric, synthetic):
    part = render_part(rubric, [synthetic.clip("idle"), synthetic.clip("roar")])
    assert (part.verdict, part.score, part.weight) == ("pass", 100.0, 0.3)
    assert [clip.score for clip in part.clips] == [5.0, 5.0]


def test_render_score_is_the_mean_clip_score_on_a_0_to_100_scale(rubric, synthetic):
    part = render_part(
        rubric,
        [synthetic.clip("a", synthetic.uniform(5)), synthetic.clip("b", synthetic.uniform(3))],
    )
    assert part.score == 75.0


def test_a_single_defect_among_many_clips_warns(rubric, synthetic):
    clips = [synthetic.clip(f"c{index}") for index in range(19)]
    clips.append(synthetic.clip("bad", {**synthetic.uniform(5), "ground": 2}))
    part = render_part(rubric, clips)
    assert part.verdict == "warn"


def test_exactly_a_tenth_of_clips_with_a_defect_still_warns(rubric, synthetic):
    clips = [synthetic.clip(f"c{index}") for index in range(9)]
    clips.append(synthetic.clip("bad", {**synthetic.uniform(5), "tail": 2}))
    assert render_part(rubric, clips).verdict == "warn"


def test_more_than_a_tenth_with_a_defect_fails(rubric, synthetic):
    clips = [synthetic.clip(f"c{index}") for index in range(8)]
    clips += [
        synthetic.clip(f"bad{index}", {**synthetic.uniform(5), "tail": 2}) for index in range(2)
    ]
    assert render_part(rubric, clips).verdict == "fail"


def test_one_criterion_at_1_fails_among_any_number_of_clips(rubric, synthetic):
    clips = [synthetic.clip(f"c{index}") for index in range(50)]
    clips.append(synthetic.clip("broken", {**synthetic.uniform(5), "deformation": 1}))
    assert render_part(rubric, clips).verdict == "fail"


def test_a_low_iou_warns_a_clean_part(rubric, synthetic):
    part = render_part(rubric, [synthetic.clip("a", iou=1.0), synthetic.clip("b", iou=0.94)])
    assert part.verdict == "warn"
    iou = part.metrics[-1]
    assert (iou.id, iou.verdict, iou.value) == ("silhouette_iou", "warn", 0.94)
    assert iou.detail == "1 of 2 clips below 0.95"


def test_a_criterion_weighted_0_is_reported_but_not_scored(rubric, synthetic):
    scores = {**synthetic.uniform(5), "silhouette": 1}
    part = render_part(unweighted(rubric, "silhouette"), [synthetic.clip("a", scores)])
    assert (part.verdict, part.score) == ("pass", 100.0)
    silhouette = next(metric for metric in part.metrics if metric.id == "silhouette")
    assert silhouette.verdict == "n/a"
    assert silhouette.value == 1


def test_a_sheet_that_shows_only_the_tail_scores_on_the_tail(rubric, synthetic):
    severed = synthetic.clip("severed", {"deformation": None, "ground": None, "tail": 4})
    part = render_part(rubric, [synthetic.clip("idle"), severed])
    assert [clip.score for clip in part.clips] == [5.0, 4.0]
    ground = next(metric for metric in part.metrics if metric.id == "ground")
    assert ground.samples == 1


def test_a_criterion_no_sheet_shows_is_n_a(rubric, synthetic):
    part = render_part(rubric, [synthetic.clip("a", {"tail": 5})])
    verdicts = {metric.id: metric.verdict for metric in part.metrics}
    assert (verdicts["surface"], verdicts["silhouette_iou"]) == ("n/a", "n/a")


def test_no_judged_clip_leaves_the_render_part_incomplete(rubric):
    assert render_part(rubric, []).verdict == "incomplete"
    assert render_part(rubric, []).score is None


def _parts(rubric, synthetic):
    return [
        score_part(rubric, "static", synthetic.passing("static")),
        render_part(rubric, [synthetic.clip("idle")]),
        score_part(rubric, "live", synthetic.passing("live")),
    ]


def test_overall_is_the_weighted_mean_of_the_parts(rubric, synthetic):
    parts = _parts(rubric, synthetic)
    parts[0] = dataclasses.replace(parts[0], score=90.0)
    parts[2] = dataclasses.replace(parts[2], score=75.0)
    result = overall(rubric, parts)
    assert result.score == pytest.approx(0.3 * 90 + 0.3 * 100 + 0.4 * 75)
    assert (result.verdict, result.gates) == ("pass", [])


@pytest.mark.parametrize(
    ("score", "verdict"), [(80.0, "pass"), (79.9, "warn"), (60.0, "warn"), (59.9, "fail")]
)
def test_overall_thresholds(rubric, score, verdict):
    parts = [Part(name, "pass", score, rubric.parts[name]) for name in ("static", "render", "live")]
    assert overall(rubric, parts).verdict == verdict


def test_a_failed_gate_fails_the_card_whatever_the_score(rubric, synthetic):
    parts = _parts(rubric, synthetic)
    parts[2] = score_part(rubric, "live", synthetic.passing("live", no_crash="fail"))
    result = overall(rubric, parts)
    assert (result.verdict, result.gates) == ("fail", ["no_crash"])
    assert result.score > 90


def test_a_failed_gate_wins_over_an_incomplete_part(rubric, synthetic):
    parts = _parts(rubric, synthetic)
    parts[0] = score_part(rubric, "static", synthetic.passing("static", tip="fail"))
    parts[1] = incomplete_part(rubric, "render")
    assert overall(rubric, parts).verdict == "fail"


def test_a_part_not_run_makes_the_card_incomplete(rubric, synthetic):
    parts = _parts(rubric, synthetic)
    assert overall(rubric, parts[:2]).verdict == "incomplete"
    parts[1] = incomplete_part(rubric, "render")
    result = overall(rubric, parts)
    assert result.verdict == "incomplete"
    assert result.score == pytest.approx((0.3 * 100 + 0.4 * 100) / 0.7)


def test_nothing_scored_is_incomplete_with_no_score(rubric):
    assert overall(rubric, []) == overall(rubric, [incomplete_part(rubric, "static")])
    assert overall(rubric, []).score is None


def test_a_valid_judgement_has_no_problems(rubric, synthetic):
    judgement = synthetic.judgement({"idle": 5, "roar": 3})
    requested = {sheet.clip: sheet.sheet_sha256 for sheet in judgement.sheets}
    assert check_judgement(judgement, rubric, requested) == []


def test_a_sheet_asked_for_some_criteria_needs_only_those(rubric, synthetic):
    judgement = synthetic.judgement({"severed": 5})
    judgement.sheets[0].scores = {"tail": 5}
    requested = {"severed": judgement.sheets[0].sheet_sha256}
    assert check_judgement(judgement, rubric, requested, {"severed": ["tail"]}) == []
    assert "severed: no score for ground" in check_judgement(judgement, rubric, requested)


def test_judgement_problems(rubric, synthetic):
    judgement = synthetic.judgement({"idle": 5, "roar": 3, "twice": 5, "extra": 5})
    judgement.sheets.append(judgement.sheets[2])
    judgement.sheets[0].sheet_sha256 = "other"
    judgement.sheets[1].scores["tail"] = 9
    judgement.sheets[1].scores.pop("ground")
    judgement.sheets[1].scores["invented"] = 2
    judgement.sheets[1].reasons.pop("surface")
    judgement.rubric = dataclasses.replace(judgement.rubric, sha256="0" * 64)
    requested = {"idle": judgement.sheets[2].sheet_sha256, "roar": judgement.sheets[2].sheet_sha256}
    requested |= {"twice": requested["idle"], "missing": requested["idle"]}
    requested["idle"] = judgement.sheets[2].sheet_sha256
    found = check_judgement(judgement, rubric, requested)
    for part in (
        f"rubric: judged with version {rubric.version} 00000000",
        "idle: sheet sha256 differs from the request",
        "roar: tail score 9 is outside 1-5",
        "roar: no score for ground",
        "roar: invented is no criterion",
        "roar: surface is 3 without a reason",
        "extra: not requested",
        "twice: judged 2 times",
        "missing: not judged",
    ):
        assert any(part in line for line in found), part


def test_an_incomplete_part_has_the_rubrics_weight(rubric):
    part = incomplete_part(rubric, "live")
    assert (part.verdict, part.score, part.weight, part.metrics) == ("incomplete", None, 0.4, [])
