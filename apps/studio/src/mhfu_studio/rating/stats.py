# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The statistics of a rating: a median's interval, a verdict over runs, the regression test.

    spread = summarise([8, 12, 16, 22, 34])            # median 16, interval [8, 34]
    verdict = verdict_over_runs(rule, [8, 12, 16, 22, 34], cap=False)     # "undecided" or a verdict
    worse = regressed(rule.better, before_runs, now_runs)

All of it is scipy's (`quantile_test`, `mannwhitneyu`): nothing is hand-rolled.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from mhfu_port.rating.model import MetricVerdict
from mhfu_port.rating.rubric import MetricRule
from mhfu_port.rating.score import verdict_of
from scipy import stats

__all__ = [
    "ALPHA",
    "CONFIDENCE",
    "DROP",
    "Spread",
    "regressed",
    "summarise",
    "verdict_over_runs",
]

CONFIDENCE = 0.90
"""The interval's level: at 5 runs the order statistics [min, max] cover 93.75 %."""
ALPHA = 0.05
"""A regression's one-sided p-value must be below this."""
DROP = 0.25
"""A regression's median must also be this share or more worse."""


@dataclass(frozen=True)
class Spread:
    """A sample's median and the distribution-free interval of it."""

    median: float
    low: float
    high: float
    size: int

    @property
    def interval(self) -> tuple[float, float]:
        return (self.low, self.high)


def summarise(values: Sequence[float]) -> Spread:
    """The median of `values` and its `CONFIDENCE` interval from `quantile_test`; [min, max] while
    the sample is too small for the interval to exist (fewer than 5)."""
    if not values:
        raise ValueError("no values")
    median = float(np.median(values))
    low, high = min(values), max(values)
    if len(values) > 1:
        found: Any = stats.quantile_test(values, q=median, p=0.5).confidence_interval(CONFIDENCE)
        if not (math.isnan(found.low) or math.isnan(found.high)):
            low, high = float(found.low), float(found.high)
    return Spread(median, float(low), float(high), len(values))


def verdict_over_runs(
    rule: MetricRule,
    values: Sequence[float],
    *,
    reference: float | None = None,
    cap: bool = False,
) -> MetricVerdict:
    """The verdict of a metric over its per-run `values`: its worst end of the interval's verdict
    when both ends agree, else `undecided`, which `cap` (the most runs were made) makes `warn`."""
    if not values:
        return "absent"
    spread = summarise(values)
    ends = (spread.low, spread.high)
    if rule.better == "band":
        verdict = _band(rule, ends, reference)
    else:
        worst, best = ends[::-1] if rule.better == "lower" else ends
        verdicts = {
            verdict_of(rule, worst, reference=reference),
            verdict_of(rule, best, reference=reference),
        }
        verdict = verdicts.pop() if len(verdicts) == 1 else "undecided"
    return "warn" if verdict == "undecided" and cap else verdict


def _band(rule: MetricRule, ends: tuple[float, float], reference: float | None) -> MetricVerdict:
    """A band metric passes when the whole interval is inside it and fails when it is wholly
    outside on one side."""
    if reference is None or rule.pass_mark is None:
        return "absent"
    low, high = (end - reference for end in ends)
    if -rule.pass_mark <= low and high <= rule.pass_mark:
        return "pass"
    if high < -rule.pass_mark or low > rule.pass_mark:
        return "fail"
    return "undecided"


def regressed(better: str, before: Sequence[float], now: Sequence[float]) -> tuple[bool, str]:
    """Whether `now` is worse than `before`: one-sided exact Mann-Whitney below `ALPHA` and the
    median `DROP` worse; and the test in words."""
    if len(before) < 2 or len(now) < 2:
        return False, "too few runs to test"
    higher = better != "lower"
    result = stats.mannwhitneyu(
        before, now, alternative="greater" if higher else "less", method="exact"
    )
    before_median, now_median = float(np.median(before)), float(np.median(now))
    change = before_median - now_median if higher else now_median - before_median
    share = change / abs(before_median) if before_median else (math.inf if change > 0 else 0.0)
    text = f"mann-whitney p={result.pvalue:.3f}"
    return bool(result.pvalue < ALPHA and share >= DROP), text
