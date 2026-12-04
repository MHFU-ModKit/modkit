# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Verdicts: what a run's samples and counts say about each check, and what the run is.

    samples = [Sample(0.0, {"tigrex.engage > 0": False}), Sample(0.2, {"tigrex.engage > 0": True})]
    metrics = compute_metrics(scenario, samples, counts)
    checks = evaluate(scenario, samples, counts, final)      # final: the at_end expressions
    verdict = run_verdict(checks, trips)

A sample's `values` are keyed by expression text; None means the expression could not be read
then (a monster that left the registry), and such a sample says nothing. A check that has nothing
to say, or whose evidence cannot show what it claims, is `inconclusive`, never `pass` or `fail`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from mhfu.scenario.model import Expect, Metric, Scenario, Source

__all__ = [
    "EXIT_CODES",
    "GUARDS",
    "CheckResult",
    "Evidence",
    "Guard",
    "GuardTrip",
    "Sample",
    "aggregate",
    "changes",
    "compute_metrics",
    "count_log",
    "evaluate",
    "run_verdict",
    "series_sha256",
]

Outcome = Literal["pass", "fail", "inconclusive"]
RunVerdict = Literal["pass", "fail", "invalid", "error"]
EXIT_CODES: Final[dict[str, int]] = {"pass": 0, "fail": 1, "invalid": 2, "error": 3}


@dataclass(frozen=True)
class Guard:
    """A guard that trips when a run measured nothing; `verdict` is what it makes of the run."""

    code: str
    doc: str
    verdict: Literal["invalid", "error", "inconclusive"]


GUARDS: Final = {
    guard.code: guard
    for guard in (
        Guard(
            "G1", "the player died or the cart counter moved: the world frame shifted", "invalid"
        ),
        Guard("G2", "the area changed without a step that moves it", "invalid"),
        Guard("G3", "the framework's worker heartbeat did not advance", "invalid"),
        Guard("G4", "a hook is inert (exec entry not original) or a mod did not compile", "error"),
        Guard("G5", "a debugger request timed out", "error"),
        Guard(
            "G6",
            "a labelled monster left the registry: its checks have nothing to read",
            "inconclusive",
        ),
    )
}
"""The guards of the spec, by code; G6 makes its checks `inconclusive`, the others the run."""


@dataclass(frozen=True)
class GuardTrip:
    """A guard that tripped, with the reason."""

    guard: str
    reason: str


@dataclass(frozen=True)
class Sample:
    """The values of every sampled expression at one emulated time."""

    time: float
    """Emulated seconds since the run started."""
    values: dict[str, Any]


@dataclass(frozen=True)
class Evidence:
    """What a check saw: when, the value, and what it expected."""

    time: float | None = None
    value: Any = None
    expected: str = ""


@dataclass(frozen=True)
class CheckResult:
    """One check's verdict with its evidence."""

    name: str
    kind: str
    verdict: Outcome
    evidence: Evidence


Judgement = tuple[Outcome, Evidence]


def _window(
    samples: Sequence[Sample], expression: str, start: float | None, stop: float | None
) -> list[Sample]:
    """The samples in [start, stop] that read `expression`."""
    return [
        sample
        for sample in samples
        if sample.values.get(expression) is not None
        and (start is None or sample.time >= start)
        and (stop is None or sample.time <= stop)
    ]


def series_sha256(samples: Sequence[Sample]) -> str:
    """The sha256 of the samples' times and values: two runs of a lockstep file that agree have
    the same series."""
    series = [[sample.time, sample.values] for sample in samples]
    return hashlib.sha256(json.dumps(series, sort_keys=True, default=repr).encode()).hexdigest()


def changes(values: Sequence[Any]) -> int:
    """How many values differ from the one before."""
    return sum(old != new for old, new in zip(values, values[1:], strict=False))


def count_log(source: Source, lines: Sequence[str]) -> int:
    """How many of `lines` a `log` source's regex matches."""
    return sum(re.search(source.log or "", line) is not None for line in lines)


def _stats(values: list[Any]) -> dict[str, Any]:
    numbers = [value for value in values if isinstance(value, int | float)]
    numeric = len(numbers) == len(values) and bool(values)
    return {
        "first": values[0] if values else None,
        "last": values[-1] if values else None,
        "delta": values[-1] - values[0] if numeric else None,
        "min": min(numbers) if numeric else None,
        "max": max(numbers) if numeric else None,
        "mean": sum(numbers) / len(numbers) if numeric else None,
        "changes": changes(values),
        "n": len(values),
    }


def _first_true(samples: Sequence[Sample], expression: str) -> float | None:
    return next(
        (sample.time for sample in samples if sample.values.get(expression)),
        None,
    )


def compute_metrics(
    scenario: Scenario, samples: Sequence[Sample], counts: Mapping[str, int | None]
) -> dict[str, Any]:
    """Each metric of the run: statistics for `value`, seconds (or None) for `first_true`, a
    number (or None, the instrument did not report) for `count`. Never averaged across runs."""
    return {item.name: _metric(item, samples, counts) for item in scenario.metric}


def _metric(item: Metric, samples: Sequence[Sample], counts: Mapping[str, int | None]) -> Any:
    if item.value is not None:
        return _stats(
            [sample.values[item.value] for sample in _window(samples, item.value, None, None)]
        )
    if item.first_true is not None:
        return _first_true(samples, item.first_true)
    assert item.count is not None
    return counts.get(item.count.key)


def evaluate(
    scenario: Scenario,
    samples: Sequence[Sample],
    counts: Mapping[str, int | None],
    final: Mapping[str, Any],
) -> list[CheckResult]:
    """Every check of `scenario`; `final` holds its at_end expressions, read after the metrics."""
    return [_check(item, samples, counts, final) for item in scenario.expect]


def _check(
    item: Expect,
    samples: Sequence[Sample],
    counts: Mapping[str, int | None],
    final: Mapping[str, Any],
) -> CheckResult:
    if item.kind == "count":
        verdict, evidence = _count(item, counts)
    elif item.kind == "at_end":
        verdict, evidence = _at_end(item, final)
    else:
        expression = item.expression or ""
        usable = _window(samples, expression, item.after, item.before)
        handler = _WINDOWED[item.kind]
        verdict, evidence = handler(item, expression, usable, samples)
    return CheckResult(item.name, item.kind, verdict, evidence)


def _always(item: Expect, expression: str, usable: list[Sample], _: Sequence[Sample]) -> Judgement:
    if not usable:
        return "inconclusive", Evidence(expected=f"{expression} at every sample")
    bad = next((sample for sample in usable if not sample.values[expression]), None)
    if bad is not None:
        return "fail", Evidence(bad.time, bad.values[expression], f"{expression} at every sample")
    return "pass", Evidence(usable[-1].time, usable[-1].values[expression], expression)


def _never(item: Expect, expression: str, usable: list[Sample], _: Sequence[Sample]) -> Judgement:
    if not usable:
        return "inconclusive", Evidence(expected=f"{expression} at no sample")
    hit = next((sample for sample in usable if sample.values[expression]), None)
    if hit is not None:
        return "fail", Evidence(hit.time, hit.values[expression], f"{expression} at no sample")
    return "pass", Evidence(usable[-1].time, usable[-1].values[expression], f"not {expression}")


def _eventually(
    item: Expect, expression: str, usable: list[Sample], samples: Sequence[Sample]
) -> Judgement:
    start = item.after or 0.0
    stop = start + (item.within or 0.0)
    expected = f"{expression} within {item.within} s of {start}"
    hit = next(
        (sample for sample in usable if start <= sample.time <= stop and sample.values[expression]),
        None,
    )
    if hit is not None:
        return "pass", Evidence(hit.time, hit.values[expression], expected)
    covered = bool(samples) and samples[-1].time >= stop
    if not usable or not covered:
        return "inconclusive", Evidence(expected=expected + " (the run ended before the window)")
    return "fail", Evidence(usable[-1].time, usable[-1].values[expression], expected)


def _holds(item: Expect, expression: str, usable: list[Sample], _: Sequence[Sample]) -> Judgement:
    needed = item.for_seconds or 0.0
    expected = f"{expression} for {needed} s"
    if not usable:
        return "inconclusive", Evidence(expected=expected)
    longest, began = 0.0, None
    for sample in usable:
        if not sample.values[expression]:
            began = None
            continue
        began = sample.time if began is None else began
        longest = max(longest, sample.time - began)
        if longest >= needed:
            return "pass", Evidence(sample.time, longest, expected)
    if usable[-1].values[expression]:  # still true when the window ended: too short to say
        return "inconclusive", Evidence(usable[-1].time, longest, expected)
    return "fail", Evidence(usable[-1].time, longest, expected)


_WINDOWED = {"always": _always, "never": _never, "eventually": _eventually, "holds": _holds}


def _at_end(item: Expect, final: Mapping[str, Any]) -> Judgement:
    expression = item.at_end or ""
    value = final.get(expression)
    if value is None:
        return "inconclusive", Evidence(expected=expression)
    return ("pass" if value else "fail"), Evidence(value=value, expected=expression)


def _count(item: Expect, counts: Mapping[str, int | None]) -> Judgement:
    source = item.count
    assert source is not None
    value = counts.get(source.key)
    low = "-inf" if item.minimum is None else item.minimum
    high = "inf" if item.maximum is None else item.maximum
    expected = f"{source.key} in [{low}, {high}]"
    if value is None:
        return "inconclusive", Evidence(expected=expected)
    if item.control is not None:
        proof = counts.get(item.control.key)
        if proof is None or proof < item.control.minimum:
            return "inconclusive", Evidence(
                value=proof, expected=f"control {item.control.key} >= {item.control.minimum}"
            )
    inside = (item.minimum is None or value >= item.minimum) and (
        item.maximum is None or value <= item.maximum
    )
    return ("pass" if inside else "fail"), Evidence(value=value, expected=expected)


def run_verdict(checks: Sequence[CheckResult], trips: Sequence[GuardTrip]) -> RunVerdict:
    """The run's verdict: an `error` guard, an `invalid` guard, a failed check, then a check that
    could not say (the run measured nothing), else pass."""
    kinds = {GUARDS[trip.guard].verdict for trip in trips}
    if "error" in kinds:
        return "error"
    if "invalid" in kinds:
        return "invalid"
    outcomes = {check.verdict for check in checks}
    if "fail" in outcomes:
        return "fail"
    if "inconclusive" in outcomes or not checks:
        return "invalid"
    return "pass"


def aggregate(verdicts: Sequence[RunVerdict], rule: str) -> RunVerdict:
    """The verdict of `repeat` runs under `pass` = "all" or "k/n": enough passes pass; else an
    error, else a failure that makes k unreachable, else invalid."""
    total = len(verdicts)
    match = re.fullmatch(r"(\d+)/(\d+)", rule)
    needed = int(match[1]) if match else total
    if verdicts.count("pass") >= needed:
        return "pass"
    if "error" in verdicts:
        return "error"
    return "fail" if verdicts.count("fail") > total - needed else "invalid"
