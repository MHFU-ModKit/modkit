# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Scoring: a metric's verdict from its value, a part's score from its metrics, the overall.

    part = score_part(rubric, "static", metrics)
    part = render_part(rubric, clips)
    card_overall = overall(rubric, [part, ...])

Metric points come from the rubric: `n/a` is left out and `absent` makes the part incomplete. A
part's score is 100 times the weighted mean of its points; the render part's is from its clips.
A failed gate fails the card whatever the score; a part not run, or incomplete, makes it
incomplete.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace

from mhfu.findings import Finding, Level, worst

from .model import (
    ClipScore,
    Judgement,
    Metric,
    MetricVerdict,
    Overall,
    Part,
    PartName,
    RatingError,
    Scalar,
    Verdict,
)
from .rubric import Criterion, MetricRule, Rubric

__all__ = [
    "check_judgement",
    "clip_score",
    "finding_verdict",
    "incomplete_part",
    "marks",
    "overall",
    "render_part",
    "rule_text",
    "score_part",
    "verdict_of",
]

SCALE_MIN = 1
SCALE_MAX = 5
FINDING_VERDICTS: dict[Level | None, MetricVerdict] = {
    None: "pass",
    "info": "pass",
    "warning": "warn",
    "error": "fail",
}


def marks(rule: MetricRule, reference: float | None = None) -> tuple[float | None, float | None]:
    """The pass and warn marks of `rule` as numbers; None where the rule has none or needs a
    native `reference` that is missing."""
    if rule.scale == "absolute":
        return rule.pass_mark, rule.warn_mark
    if reference is None:
        return None, None
    return _anchored(rule, rule.pass_mark, reference), _anchored(rule, rule.warn_mark, reference)


def _anchored(rule: MetricRule, mark: float | None, reference: float) -> float | None:
    if mark is None:
        return None
    return mark * reference if rule.scale == "ratio" else reference + mark


def verdict_of(
    rule: MetricRule, value: Scalar | None, *, reference: float | None = None, runs: int = 0
) -> MetricVerdict:
    """The verdict of `value` under `rule`; `reference` is the native baseline's median and
    `runs` the number of runs, for a rule with `warn_share`. A findings rule has no value: see
    `finding_verdict`."""
    if value is None:
        return "absent"
    if rule.better == "report":
        return "n/a"
    if rule.better == "findings":
        raise ValueError(f"{rule.id}: its verdict comes from findings, not a value")
    if rule.better == "bool":
        return "pass" if value is True else "fail"
    if isinstance(value, bool | str):
        raise ValueError(f"{rule.id}: a number expected, got {value!r}")
    if rule.better == "band":
        if reference is None:
            return "absent"
        assert rule.pass_mark is not None
        return "pass" if abs(value - reference) <= rule.pass_mark else "fail"
    pass_mark, warn_mark = marks(rule, reference)
    if pass_mark is None:
        return "absent"
    if _reaches(rule, value, pass_mark):
        return "pass"
    if warn_mark is not None and _reaches(rule, value, warn_mark):
        return "warn"
    if rule.warn_share is not None and rule.better == "lower" and value <= rule.warn_share * runs:
        return "warn"
    return "fail"


def _reaches(rule: MetricRule, value: float, mark: float) -> bool:
    return value <= mark if rule.better == "lower" else value >= mark


def finding_verdict(findings: Iterable[Finding]) -> MetricVerdict:
    """The verdict of a findings metric: none or info passes, a warning warns, an error fails."""
    return FINDING_VERDICTS[worst(findings)]


def rule_text(rule: MetricRule) -> str:
    """The rule in words, made from the rubric's numbers."""
    if rule.better == "report":
        return "reported, not scored"
    if rule.better == "findings":
        text = "pass: no warning or error finding; warn: a warning; fail: an error"
    elif rule.better == "bool":
        text = "pass when true, else fail"
    elif rule.better == "band":
        text = f"pass within {_number(rule.pass_mark)} of native, else fail"
    else:
        sign = "<=" if rule.better == "lower" else ">="
        steps = [f"pass {sign} {_mark_text(rule, rule.pass_mark)}"]
        if rule.warn_mark is not None:
            steps.append(f"warn {sign} {_mark_text(rule, rule.warn_mark)}")
        if rule.warn_share is not None:
            steps.append(f"warn up to {rule.warn_share:.0%} of runs")
        text = ", ".join([*steps, "else fail"])
    return f"{text} (gate)" if rule.gate else text


def _number(value: float | None) -> str:
    return "?" if value is None else f"{value:g}"


def _mark_text(rule: MetricRule, mark: float | None) -> str:
    if mark is None or rule.scale == "absolute":
        return _number(mark)
    if rule.scale == "ratio":
        return f"{_number(mark)} x native"
    return f"native {'-' if mark < 0 else '+'} {_number(abs(mark))}"


def _points(rubric: Rubric) -> dict[MetricVerdict, float]:
    points = rubric.points
    return {
        "pass": points.pass_,
        "warn": points.warn,
        "undecided": points.undecided,
        "fail": points.fail,
    }


def score_part(rubric: Rubric, name: PartName, metrics: Sequence[Metric]) -> Part:
    """The static or live part of `metrics`; a metric of the rubric that is not listed is absent."""
    rules = {rule.id: rule for rule in rubric.metrics(name)}
    if not rules:
        raise RatingError(f"{name}: no metric rules; the render part is made by render_part")
    unknown = sorted({metric.id for metric in metrics} - set(rules))
    if unknown:
        raise RatingError(f"{name}: metrics not in the rubric: {', '.join(unknown)}")
    listed = {metric.id: metric for metric in metrics}
    missing = [rule_id for rule_id in rules if rule_id not in listed]
    points = _points(rubric)
    scored = [
        (rules[metric.id].weight, points[metric.verdict])
        for metric in metrics
        if metric.verdict in points
    ]
    absent = bool(missing) or any(metric.verdict == "absent" for metric in metrics)
    weight = sum(weight for weight, _ in scored)
    score = (
        None
        if absent or weight == 0
        else _percent(sum(weight * earned for weight, earned in scored) / weight)
    )
    gated = any(rules[metric.id].gate and metric.verdict == "fail" for metric in metrics)
    if gated:
        verdict: Verdict = "fail"
    elif score is None:
        verdict = "incomplete"
    else:
        verdict = _by_score(rubric, score)
    return Part(name, verdict, score, rubric.parts[name], list(metrics))


def incomplete_part(rubric: Rubric, name: PartName) -> Part:
    """A part that was not run."""
    return Part(name, "incomplete", None, rubric.parts[name])


def _percent(points: float) -> float:
    return round(100 * points, 4)


def _by_score(rubric: Rubric, score: float) -> Verdict:
    if score >= rubric.verdicts.pass_at:
        return "pass"
    return "warn" if score >= rubric.verdicts.warn_at else "fail"


def clip_score(rubric: Rubric, scores: Mapping[str, int | None]) -> float | None:
    """The weighted mean of a clip's criterion scores; criteria without a score or a weight
    are left out, and None when nothing is left."""
    pairs = []
    for criterion in rubric.render.criteria:
        score = scores.get(criterion.id)
        if score is None or criterion.weight == 0:
            continue
        if not SCALE_MIN <= score <= SCALE_MAX:
            raise RatingError(f"{criterion.id}: score {score} is outside {SCALE_MIN}-{SCALE_MAX}")
        pairs.append((criterion.weight, score))
    weight = sum(weight for weight, _ in pairs)
    return round(sum(weight * score for weight, score in pairs) / weight, 4) if weight else None


def render_part(rubric: Rubric, clips: Sequence[ClipScore]) -> Part:
    """The render part of judged clips: a score from their weighted means, a verdict from the
    defect rules, and a metric per criterion and for the silhouette IoU."""
    rules = rubric.render
    scored = [replace(clip, score=clip_score(rubric, clip.scores)) for clip in clips]
    weighted = [criterion for criterion in rules.criteria if criterion.weight > 0]
    metrics = [_criterion_metric(rubric, criterion.id, scored) for criterion in rules.criteria]
    metrics.append(_iou_metric(rubric, scored))
    composites = [clip.score for clip in scored if clip.score is not None]
    if not composites:
        return Part("render", "incomplete", None, rubric.parts["render"], metrics, scored)
    defects = [_lowest(clip, weighted) for clip in scored]
    broken = any(low is not None and low <= rules.fail_at for low in defects)
    defective = [low for low in defects if low is not None and low <= rules.defect_at]
    iou_low = any(clip.iou is not None and clip.iou < rules.iou_warn for clip in scored)
    if broken or len(defective) > rules.fail_share * len(scored):
        verdict: Verdict = "fail"
    else:
        verdict = "warn" if defective or iou_low else "pass"
    score = _percent((sum(composites) / len(composites) - SCALE_MIN) / (SCALE_MAX - SCALE_MIN))
    return Part("render", verdict, score, rubric.parts["render"], metrics, scored)


def _lowest(clip: ClipScore, criteria: Sequence[Criterion]) -> int | None:
    values = [clip.scores.get(criterion.id) for criterion in criteria]
    return min((value for value in values if value is not None), default=None)


def _criterion_metric(rubric: Rubric, criterion: str, clips: Sequence[ClipScore]) -> Metric:
    rules = rubric.render
    weight = next(item.weight for item in rules.criteria if item.id == criterion)
    values = [clip.scores[criterion] for clip in clips if clip.scores.get(criterion) is not None]
    text = (
        f"pass: no clip at {rules.defect_at} or less; warn: any; fail: a clip at {rules.fail_at}"
        f" or over {rules.fail_share:.0%} of clips at {rules.defect_at} or less"
    )
    if not values:
        return Metric(criterion, "n/a", unit="1-5", rule=text, source="judge")
    low = [value for value in values if value is not None and value <= rules.defect_at]
    detail = f"{len(low)} of {len(values)} clips at {rules.defect_at} or less"
    if weight == 0:
        verdict: MetricVerdict = "n/a"
        detail += "; reported, not scored"
    elif any(value <= rules.fail_at for value in low) or len(low) > rules.fail_share * len(values):
        verdict = "fail"
    else:
        verdict = "warn" if low else "pass"
    mean = round(sum(values) / len(values), 3)  # type: ignore[arg-type]  # None filtered above
    return Metric(
        criterion, verdict, mean, "1-5", text, "judge", samples=len(values), detail=detail
    )


def _iou_metric(rubric: Rubric, clips: Sequence[ClipScore]) -> Metric:
    limit = rubric.render.iou_warn
    values = [clip.iou for clip in clips if clip.iou is not None]
    text = f"pass: every clip at {limit:g} or more; warn: a clip below"
    if not values:
        return Metric("silhouette_iou", "n/a", unit="IoU", rule=text, source="sheets")
    below = [value for value in values if value < limit]
    return Metric(
        "silhouette_iou",
        "warn" if below else "pass",
        round(min(values), 4),
        "IoU",
        text,
        "sheets",
        samples=len(values),
        detail=f"{len(below)} of {len(values)} clips below {limit:g}",
    )


def overall(rubric: Rubric, parts: Sequence[Part]) -> Overall:
    """The card's verdict and score: a failed gate fails it, a part missing or incomplete leaves
    it incomplete, else the weighted mean of the part scores decides."""
    gates = [
        metric.id
        for part in parts
        for metric in part.metrics
        if (rule := rubric.rule(part.name, metric.id)) is not None
        and rule.gate
        and metric.verdict == "fail"
    ]
    by_name = {part.name: part for part in parts}
    pending = [name for name in rubric.parts if name not in by_name or by_name[name].score is None]
    pairs = [
        (rubric.parts[part.name], part.score)
        for part in parts
        if part.score is not None and part.name in rubric.parts
    ]
    weight = sum(part_weight for part_weight, _ in pairs)
    score = round(sum(weight * score for weight, score in pairs) / weight, 4) if weight else None
    if gates:
        verdict: Verdict = "fail"
    elif pending or score is None:
        verdict = "incomplete"
    else:
        verdict = _by_score(rubric, score)
    return Overall(verdict, score, gates)


def check_judgement(
    judgement: Judgement,
    rubric: Rubric,
    requested: Mapping[str, str],
    asked: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """What is wrong with a judge's file: another rubric, a sheet judged twice, missing or not
    requested, a hash that differs from `requested` (clip to sheet sha256), a score out of range,
    a criterion `asked` of the clip (every one by default) left out, a score below 5 without a
    reason."""
    found: list[str] = []
    if judgement.rubric != rubric.ref():
        found.append(
            f"rubric: judged with version {judgement.rubric.version}"
            f" {judgement.rubric.sha256[:8]}, scoring with {rubric.version} {rubric.sha256[:8]}"
        )
    criteria = [criterion.id for criterion in rubric.render.criteria]
    seen: dict[str, int] = {}
    for sheet in judgement.sheets:
        seen[sheet.clip] = seen.get(sheet.clip, 0) + 1
        if sheet.clip not in requested:
            found.append(f"{sheet.clip}: not requested")
        elif sheet.sheet_sha256 != requested[sheet.clip]:
            found.append(f"{sheet.clip}: sheet sha256 differs from the request")
        wanted = criteria if asked is None else list(asked.get(sheet.clip, criteria))
        found += _sheet_problems(sheet.clip, sheet.scores, sheet.reasons, criteria, wanted)
    found += [f"{clip}: judged {count} times" for clip, count in seen.items() if count > 1]
    found += [f"{clip}: not judged" for clip in requested if clip not in seen]
    return found


def _sheet_problems(
    clip: str,
    scores: Mapping[str, int | None],
    reasons: Mapping[str, str],
    criteria: list[str],
    wanted: list[str],
) -> list[str]:
    found = [f"{clip}: no score for {name}" for name in wanted if name not in scores]
    found += [f"{clip}: {name} is no criterion" for name in scores if name not in criteria]
    for name, score in scores.items():
        if score is None:
            continue
        if not SCALE_MIN <= score <= SCALE_MAX:
            found.append(f"{clip}: {name} score {score} is outside {SCALE_MIN}-{SCALE_MAX}")
        elif score < SCALE_MAX and not reasons.get(name):
            found.append(f"{clip}: {name} is {score} without a reason")
    return found
