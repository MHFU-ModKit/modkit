# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Regressions: what got worse between two cards of one port.

    found = compare(rubric, now, before)
    found.regressions            # [Regression, ...], a REGRESSED line each, exit code 1
    found.skipped                # parts that cannot be compared, and why

Static parts compare always; render parts when rubric, judge definition and model match; live
parts when the emulator, the PRX and the save match, metric by metric where the scenario files
do too.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from mhfu_port.rating.model import Metric, Part, Regression, Scalar, Scorecard
from mhfu_port.rating.rubric import MetricRule, Rubric

from mhfu_studio.rating.stats import ALPHA, DROP, regressed

__all__ = ["Comparison", "IOU_DROP", "TOLERANCES", "compare"]

TOLERANCES: dict[str, float] = {
    "fork_tear": 5.0,
    "stretch": 25.0,
    "pose": 0.5,
    "clip_coverage": 1.0,
    "own_motion": 5.0,
}
"""How far a static number may worsen before it is a regression, by metric; 0 for the others."""
IOU_DROP = 0.02
"""A clip's silhouette IoU falling by this much is a render regression."""
SCORE_DROP = 1
"""A criterion falling by this many points on a clip is a render regression."""
RANK = {"pass": 0, "warn": 1, "fail": 2}


@dataclass
class Comparison:
    regressions: list[Regression] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def compare(rubric: Rubric, now: Scorecard, before: Scorecard) -> Comparison:
    """The regressions of `now` against `before`, the previous build's card of the same port."""
    found = Comparison()
    earlier = {part.name: part for part in before.parts}
    for part in now.parts:
        old = earlier.get(part.name)
        if old is None or part.verdict == "incomplete" or old.verdict == "incomplete":
            continue
        if part.name == "static":
            found.regressions += _static(rubric, part, old)
        elif part.name == "render":
            _render(found, now, before, part, old)
        else:
            _live(found, rubric, now, before, part, old)
    return found


def _by_id(part: Part) -> dict[str, Metric]:
    return {metric.id: metric for metric in part.metrics}


def _numbers(value: Scalar | None) -> float | None:
    return None if value is None or isinstance(value, bool | str) else float(value)


def _static(rubric: Rubric, now: Part, before: Part) -> list[Regression]:
    out = []
    old = _by_id(before)
    for metric in now.metrics:
        previous = old.get(metric.id)
        rule = rubric.rule("static", metric.id)
        if previous is None or rule is None:
            continue
        if RANK.get(metric.verdict, -1) > RANK.get(previous.verdict, 9):
            test = f"verdict {previous.verdict} -> {metric.verdict}"
            out.append(
                Regression(metric.id, previous.value, metric.value, test, "a verdict worsens")
            )
            continue
        if worse := _worse_number(rule, metric, previous):
            out.append(worse)
    return out


def _worse_number(rule: MetricRule, metric: Metric, previous: Metric) -> Regression | None:
    if rule.better not in ("lower", "higher"):
        return None
    now, was = _numbers(metric.value), _numbers(previous.value)
    if now is None or was is None:
        return None
    tolerance = TOLERANCES.get(rule.id, 0.0)
    change = now - was if rule.better == "lower" else was - now
    if change <= tolerance:
        return None
    return Regression(
        rule.id,
        previous.value,
        metric.value,
        f"{change:+.4g} {rule.unit}".strip(),
        f"a number worsens by more than {tolerance:g}",
    )


def _render(found: Comparison, now: Scorecard, before: Scorecard, part: Part, old: Part) -> None:
    if now.rubric != before.rubric or now.judge != before.judge:
        found.skipped.append("render: another rubric, judge definition or model")
        return
    previous = {clip.clip: clip for clip in old.clips}
    for clip in part.clips:
        was = previous.get(clip.clip)
        if was is None:
            continue
        for name, score in clip.scores.items():
            old_score = was.scores.get(name)
            if score is not None and old_score is not None and old_score - score >= SCORE_DROP:
                found.regressions.append(
                    Regression(
                        f"{name} {clip.clip}",
                        old_score,
                        score,
                        f"{old_score - score} points",
                        "a clip drops one or more on a criterion",
                    )
                )
        if clip.iou is not None and was.iou is not None and was.iou - clip.iou >= IOU_DROP:
            found.regressions.append(
                Regression(
                    f"silhouette_iou {clip.clip}",
                    was.iou,
                    clip.iou,
                    f"{was.iou - clip.iou:.3f} lower",
                    f"the IoU drops {IOU_DROP:g} or more",
                )
            )


def _alike(now: Scorecard, before: Scorecard) -> bool:
    return all(
        getattr(now.build, name) == getattr(before.build, name)
        for name in ("prx_sha256", "emulator", "save_sha256", "scenario_sha256")
    )


def _live(
    found: Comparison, rubric: Rubric, now: Scorecard, before: Scorecard, part: Part, old: Part
) -> None:
    if not _alike(now, before):
        found.skipped.append(
            "live: another emulator, PRX build, save or scenario file: not comparable"
        )
        return
    previous = _by_id(old)
    for metric in part.metrics:
        was = previous.get(metric.id)
        rule = rubric.rule("live", metric.id)
        if was is None or rule is None:
            continue
        if rule.better == "bool":
            if was.value is True and metric.value is False:
                found.regressions.append(
                    Regression(
                        metric.id,
                        was.value,
                        metric.value,
                        "held -> not held",
                        "a step no longer holds",
                    )
                )
        elif rule.better in ("lower", "higher") and metric.runs and was.runs:
            if rule.gate or rule.id == "valid_runs":
                now_count, was_count = _numbers(metric.value), _numbers(was.value)
                worse = now_count is not None and now_count > (was_count or 0.0)
                text, words = "count rises", "a gate counts one more"
            else:
                worse, text = regressed(
                    rule.better,
                    [float(run) for run in was.runs],
                    [float(run) for run in metric.runs],
                )
                words = f"p < {ALPHA:g} and the median {DROP:.0%} worse"
            if worse:
                found.regressions.append(
                    Regression(metric.id, was.value, metric.value, text, words)
                )


def regressed_ids(found: Sequence[Regression]) -> list[str]:
    """The metrics of `found`."""
    return [item.metric for item in found]
