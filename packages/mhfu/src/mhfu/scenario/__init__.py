# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Scenario files: the model the live runner and the simulator both read.

    from mhfu import scenario
    run = scenario.load("scenarios/example.toml")        # checked offline, raises ScenarioError
    checks = scenario.evaluate(run, samples, counts, final)
    scenario.dumps_result(result)                        # JSON, RESULT_VERSION 1

The registry names `load` and `dumps` (the `scenario` schema) and `load_result` and
`dumps_result` (the `scenario-result` schema).
"""

from mhfu.scenario.expr import Context, Expression, ExpressionError, Scope, metric_scope
from mhfu.scenario.model import Scenario, ScenarioError, dumps, load, loads, problems
from mhfu.scenario.result import (
    RESULT_VERSION,
    Result,
    ResultError,
    dumps_result,
    load_result,
    result_from_text,
)
from mhfu.scenario.verdict import (
    EXIT_CODES,
    GUARDS,
    CheckResult,
    Evidence,
    GuardTrip,
    Sample,
    aggregate,
    compute_metrics,
    evaluate,
    run_verdict,
    series_sha256,
)

__all__ = [
    "EXIT_CODES",
    "GUARDS",
    "RESULT_VERSION",
    "CheckResult",
    "Context",
    "Evidence",
    "Expression",
    "ExpressionError",
    "GuardTrip",
    "Result",
    "ResultError",
    "Sample",
    "Scenario",
    "ScenarioError",
    "Scope",
    "aggregate",
    "compute_metrics",
    "dumps",
    "dumps_result",
    "evaluate",
    "load",
    "load_result",
    "loads",
    "metric_scope",
    "problems",
    "result_from_text",
    "run_verdict",
    "series_sha256",
]
