# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port.rating.rubric import MetricRule
from mhfu_studio.rating import stats

ZINOGRE = [8, 12, 16, 22, 34]


def rule(better: str = "higher", mark: float = 10.0, **fields: object) -> MetricRule:
    return MetricRule("m", "a metric", better, pass_mark=mark, **fields)  # type: ignore[arg-type]


def test_five_runs_give_their_extremes():
    spread = stats.summarise(ZINOGRE)
    assert (spread.median, spread.interval, spread.size) == (16.0, (8.0, 34.0), 5)


def test_nine_runs_give_the_order_statistics_2_and_8():
    assert stats.summarise(list(range(1, 10))).interval == (2.0, 8.0)


def test_a_small_sample_gives_its_range():
    assert stats.summarise([4.0, 9.0]).interval == (4.0, 9.0)
    assert stats.summarise([7.0]).interval == (7.0, 7.0)


def test_no_values_is_an_error():
    with pytest.raises(ValueError, match="no values"):
        stats.summarise([])


def test_a_mark_inside_the_interval_is_undecided_until_the_cap():
    assert stats.verdict_over_runs(rule(), ZINOGRE) == "undecided"
    assert stats.verdict_over_runs(rule(), ZINOGRE, cap=True) == "warn"


def test_an_interval_above_the_mark_passes_and_below_it_fails():
    assert stats.verdict_over_runs(rule(), [12, 14, 20, 30, 40]) == "pass"
    assert stats.verdict_over_runs(rule(), [1, 2, 3, 4, 5]) == "fail"


def test_a_lower_is_better_metric_reads_the_other_end():
    lower = rule("lower")
    assert stats.verdict_over_runs(lower, [1, 2, 3, 4, 5]) == "pass"
    assert stats.verdict_over_runs(lower, [11, 12, 13, 14, 15]) == "fail"
    assert stats.verdict_over_runs(lower, ZINOGRE) == "undecided"


def test_a_ratio_mark_needs_the_native_reference():
    ratio = rule(scale="ratio", mark=0.5)
    assert stats.verdict_over_runs(ratio, [10, 11, 12, 13, 14]) == "absent"
    assert stats.verdict_over_runs(ratio, [10, 11, 12, 13, 14], reference=16.0) == "pass"
    assert stats.verdict_over_runs(ratio, [1, 2, 3, 4, 5], reference=16.0) == "fail"


def test_a_band_passes_inside_and_fails_wholly_outside():
    band = rule("band", 15.0, scale="offset")
    assert stats.verdict_over_runs(band, [0, 2, 4, 6, 8], reference=0.0) == "pass"
    assert stats.verdict_over_runs(band, [40, 41, 42, 43, 44], reference=0.0) == "fail"
    assert stats.verdict_over_runs(band, [0, 10, 20, 30, 40], reference=0.0) == "undecided"
    assert stats.verdict_over_runs(band, [1, 2, 3, 4, 5]) == "absent"


def test_no_runs_is_absent():
    assert stats.verdict_over_runs(rule(), []) == "absent"


def test_a_shifted_sample_is_a_regression():
    worse, text = stats.regressed("higher", [16, 22, 8, 34, 12], [3, 5, 4, 6, 2])
    assert worse
    assert text == "mann-whitney p=0.004"


def test_the_same_sample_and_a_small_drop_are_not():
    assert not stats.regressed("higher", ZINOGRE, ZINOGRE)[0]
    assert not stats.regressed("higher", [20, 21, 22, 23, 24], [19, 20, 21, 22, 23])[0]


def test_a_lower_is_better_metric_regresses_upward():
    assert stats.regressed("lower", [1, 2, 3, 2, 1], [9, 8, 9, 10, 8])[0]
    assert not stats.regressed("lower", [9, 8, 9, 10, 8], [1, 2, 3, 2, 1])[0]


def test_two_runs_are_too_few_to_test():
    assert stats.regressed("higher", [5], [1, 2, 3]) == (False, "too few runs to test")


def test_a_significant_drop_under_the_share_is_no_regression():
    before, now = [100, 101, 102, 103, 104], [90, 91, 92, 93, 94]
    assert not stats.regressed("higher", before, now)[0]
