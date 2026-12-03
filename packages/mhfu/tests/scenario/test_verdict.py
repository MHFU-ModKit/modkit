# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu.scenario import (
    EXIT_CODES,
    GUARDS,
    CheckResult,
    Evidence,
    GuardTrip,
    Sample,
    Scenario,
    aggregate,
    compute_metrics,
    evaluate,
    run_verdict,
)
from mhfu.scenario.model import Expect, Source
from mhfu.scenario.verdict import changes, count_log, series_sha256

EXPRESSION = "player.health > 1"


def series(*flags, step=1.0, expression=EXPRESSION):
    return [Sample(index * step, {expression: flag}) for index, flag in enumerate(flags)]


def verdict_of(make, expect, samples, counts=None, final=None):
    scenario = make(expect=[{"name": "c", **expect}])
    (result,) = evaluate(scenario, samples, counts or {}, final or {})
    return result.verdict


@pytest.mark.parametrize(
    ("kind", "flags", "verdict"),
    [
        ("always", [True, True], "pass"),
        ("always", [True, False], "fail"),
        ("always", [], "inconclusive"),
        ("always", [None, None], "inconclusive"),
        ("never", [False, False], "pass"),
        ("never", [False, True], "fail"),
        ("never", [], "inconclusive"),
    ],
)
def test_always_and_never(make, kind, flags, verdict):
    assert verdict_of(make, {kind: EXPRESSION}, series(*flags)) == verdict


def test_unreadable_samples_are_skipped(make):
    assert verdict_of(make, {"always": EXPRESSION}, series(True, None, True)) == "pass"


@pytest.mark.parametrize(
    ("flags", "extra", "verdict"),
    [
        ([False, True], {}, "pass"),
        ([False, False, False, False], {}, "fail"),
        ([False, False], {}, "inconclusive"),  # the run ends before the window does
        ([False, False, False, True], {}, "fail"),  # the hit is past the window
        ([False, False, True, True], {"after": 2.0}, "pass"),
        ([], {}, "inconclusive"),
    ],
)
def test_eventually(make, flags, extra, verdict):
    spec = {"eventually": EXPRESSION, "within": 2.0} | extra
    assert verdict_of(make, spec, series(*flags)) == verdict


@pytest.mark.parametrize(
    ("flags", "verdict"),
    [
        ([True, True, True], "pass"),
        ([True, True, False, True], "inconclusive"),  # true again when the run ends, too short
        ([True, True, False, False], "fail"),
        ([False, False, False], "fail"),
        ([], "inconclusive"),
    ],
)
def test_holds(make, flags, verdict):
    assert verdict_of(make, {"holds": EXPRESSION, "for": 2.0}, series(*flags)) == verdict


def test_window_limits_samples(make):
    spec = {"always": EXPRESSION, "after": 2.0, "before": 3.0}
    assert verdict_of(make, spec, series(False, False, True, True, False)) == "pass"
    assert verdict_of(make, spec, series(True)) == "inconclusive"


def test_at_end(make):
    expression = "metric.ticks.delta > 3"
    spec = {"at_end": expression}
    assert verdict_of(make, spec, [], final={expression: True}) == "pass"
    assert verdict_of(make, spec, [], final={expression: False}) == "fail"
    assert verdict_of(make, spec, [], final={expression: None}) == "inconclusive"
    assert verdict_of(make, spec, []) == "inconclusive"


@pytest.mark.parametrize(
    ("spec", "counts", "verdict"),
    [
        ({"min": 2}, {"log:a": 2}, "pass"),
        ({"min": 2}, {"log:a": 1}, "fail"),
        ({"max": 1}, {"log:a": 2}, "fail"),
        ({"min": 1, "max": 3}, {"log:a": 3}, "pass"),
        ({"min": 1}, {}, "inconclusive"),
        ({"min": 1}, {"log:a": None}, "inconclusive"),
        ({"max": 0, "control": {"log": "b", "min": 1}}, {"log:a": 0, "log:b": 1}, "pass"),
        ({"max": 0, "control": {"log": "b", "min": 2}}, {"log:a": 0, "log:b": 1}, "inconclusive"),
        ({"max": 0, "control": {"log": "b", "min": 1}}, {"log:a": 0}, "inconclusive"),
        ({"max": 0, "control": {"log": "b", "min": 1}}, {"log:a": 3, "log:b": 1}, "fail"),
    ],
)
def test_count(make, spec, counts, verdict):
    assert verdict_of(make, {"count": {"log": "a"}} | spec, [], counts) == verdict


def test_evidence(make):
    scenario = make(expect=[{"name": "c", "never": EXPRESSION}])
    (result,) = evaluate(scenario, series(False, True), {}, {})
    assert result.evidence == Evidence(1.0, True, f"{EXPRESSION} at no sample")
    assert (result.name, result.kind) == ("c", "never")


def test_metrics(make):
    scenario = make(
        metric=[
            {"name": "hp", "value": "player.health"},
            {"name": "late", "first_true": "player.health > 5"},
            {"name": "never", "first_true": "player.health > 99"},
            {"name": "hits", "count": {"hits": "hunter"}},
            {"name": "mixed", "value": "player.position"},
            {"name": "gone", "value": "tigrex.health"},
        ]
    )
    samples = [
        Sample(
            0.0,
            {
                "player.health": 4,
                "player.health > 5": False,
                "player.health > 99": False,
                "player.position": (1, 2, 3),
            },
        ),
        Sample(
            1.0,
            {
                "player.health": 8,
                "player.health > 5": True,
                "player.health > 99": False,
                "player.position": (1, 2, 4),
            },
        ),
        Sample(
            2.0,
            {
                "player.health": 8,
                "player.health > 5": True,
                "player.health > 99": False,
                "player.position": None,
            },
        ),
    ]
    got = compute_metrics(scenario, samples, {"hits:hunter": 3})
    assert got["hp"] == {
        "first": 4,
        "last": 8,
        "delta": 4,
        "min": 4,
        "max": 8,
        "mean": 20 / 3,
        "changes": 1,
        "n": 3,
    }
    assert (got["late"], got["never"], got["hits"]) == (1.0, None, 3)
    assert got["mixed"]["delta"] is None and got["mixed"]["changes"] == 1
    assert got["gone"] == {
        "first": None,
        "last": None,
        "delta": None,
        "min": None,
        "max": None,
        "mean": None,
        "changes": 0,
        "n": 0,
    }


def check(verdict):
    return CheckResult("c", "always", verdict, Evidence())


@pytest.mark.parametrize(
    ("checks", "trips", "expected"),
    [
        (["pass"], [], "pass"),
        (["pass", "fail"], [], "fail"),
        (["pass", "inconclusive"], [], "invalid"),
        (["fail", "inconclusive"], [], "fail"),
        ([], [], "invalid"),
        (["fail"], ["G3"], "invalid"),
        (["pass"], ["G4"], "error"),
        (["pass"], ["G1", "G5"], "error"),
        (["pass"], ["G6"], "pass"),
    ],
)
def test_run_verdict(checks, trips, expected):
    results = [check(verdict) for verdict in checks]
    assert run_verdict(results, [GuardTrip(code, "why") for code in trips]) == expected


def test_guards_and_exit_codes():
    assert list(GUARDS) == ["G1", "G2", "G3", "G4", "G5", "G6"]
    assert {guard.verdict for guard in GUARDS.values()} == {"invalid", "error", "inconclusive"}
    assert EXIT_CODES == {"pass": 0, "fail": 1, "invalid": 2, "error": 3}


@pytest.mark.parametrize(
    ("verdicts", "rule", "expected"),
    [
        (["pass"] * 3, "all", "pass"),
        (["pass", "fail", "pass"], "all", "fail"),
        (["pass", "fail", "pass"], "2/3", "pass"),
        (["pass", "fail", "fail"], "2/3", "fail"),
        (["pass", "invalid", "invalid"], "2/3", "invalid"),
        (["pass", "invalid", "error"], "2/3", "error"),
        (["pass", "invalid"], "all", "invalid"),
    ],
)
def test_aggregate(verdicts, rule, expected):
    assert aggregate(verdicts, rule) == expected


@given(st.lists(st.booleans(), max_size=12), st.integers(0, 4))
def test_holds_matches_a_plain_scan(flags, needed):
    """`holds` passes exactly when some run of consecutive true samples spans `needed` seconds."""
    samples = series(*flags, expression="x")
    spans, start = [], None
    for sample in samples:
        start = (sample.time if start is None else start) if sample.values["x"] else None
        if start is not None:
            spans.append(sample.time - start)
    scenario = Scenario(
        schema=1, name="h", expect=[Expect(name="h", holds="x", for_seconds=float(needed))]
    )
    (result,) = evaluate(scenario, samples, {}, {})
    assert (result.verdict == "pass") == any(span >= needed for span in spans)


def test_changes_counts_differences_from_the_one_before():
    assert (changes([]), changes([1]), changes([1, 1, 2, 2, 1])) == (0, 0, 2)


def test_count_log_matches_the_regex():
    source = Source(log=r"tick \d")
    assert count_log(source, ["tick 1", "tock", "tick x", "a tick 2"]) == 2


def test_series_hash_follows_the_samples():
    first = [Sample(0.0, {"a": 1}), Sample(0.2, {"a": None})]
    assert series_sha256(first) == series_sha256([Sample(0.0, {"a": 1}), Sample(0.2, {"a": None})])
    assert series_sha256(first) != series_sha256([Sample(0.0, {"a": 1}), Sample(0.2, {"a": 2})])
    assert series_sha256(first) != series_sha256(first[:1])
