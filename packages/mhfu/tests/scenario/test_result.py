# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from pathlib import Path

import pytest
from mhfu.scenario import (
    RESULT_VERSION,
    CheckResult,
    Evidence,
    Result,
    ResultError,
    dumps_result,
    load_result,
    result_from_text,
)
from mhfu.scenario.result import (
    BuildRef,
    ClockRef,
    EmulatorRef,
    FrameworkRef,
    GuardReport,
    ScenarioRef,
    StartRef,
)

RESULTS = Path(__file__).parent / "results"


def synthetic(verdict="pass", **changes) -> Result:
    """A result of the example scenario with made-up numbers."""
    fields = {
        "scenario": ScenarioRef("scenarios/example.toml", "0" * 64, "example"),
        "build": BuildRef(
            {"PLUGINS/mhfu_framework/mhfu_framework.prx": "1" * 64}, "1" * 64, {"mhfu": "0.2.0"}
        ),
        "emulator": EmulatorRef("lane", 4, "a" * 40, "b" * 12),
        "save_sha256": "2" * 64,
        "start": StartRef("state", "k" * 16, 4.5),
        "clock": ClockRef(60.0, 31.2, "fast"),
        "verdict": verdict,
        "checks": [
            CheckResult("notices", "eventually", "pass", Evidence(12.4, True, "tigrex.engage > 0")),
            CheckResult(
                "quiet", "count", "pass", Evidence(None, 0, "log:compile FAILED in [-inf, 0]")
            ),
        ],
        "metrics": {
            "ticks": {"first": 3, "last": 123, "delta": 120, "n": 300},
            "notice_after": 12.4,
        },
        "counts": {"log:compile FAILED": 0, "log:VM ready": 1},
        "framework": FrameworkRef({"ticks": 3, "beats": {"lua_host": 1}}, {"ticks": 123}),
        "log": ["[lua_host] VM ready"],
        "artifacts": ["result.json"],
    }
    return Result(**(fields | changes))


def test_round_trip():
    result = synthetic()
    text = dumps_result(result)
    assert result_from_text(text) == result
    assert dumps_result(result_from_text(text)) == text
    assert text.endswith("}\n") and text.isascii()


def test_every_field_is_written():
    data = json.loads(dumps_result(synthetic("invalid", guards=[GuardReport("G3", "no beat")])))
    assert data["version"] == RESULT_VERSION
    assert data["start"]["fallback"] is None
    assert data["guards"] == [{"guard": "G3", "reason": "no beat"}]


@pytest.mark.parametrize(
    ("verdict", "code"), [("pass", 0), ("fail", 1), ("invalid", 2), ("error", 3)]
)
def test_exit_code(verdict, code):
    assert synthetic(verdict).exit_code == code


def test_refusals(tmp_path):
    data = json.loads(dumps_result(synthetic()))
    with pytest.raises(ResultError, match="not JSON"):
        result_from_text("{")
    with pytest.raises(ResultError, match="version 2"):
        result_from_text(json.dumps(data | {"version": 2}))
    with pytest.raises(ResultError, match="verdict: 'maybe'"):
        result_from_text(json.dumps(data | {"verdict": "maybe"}))
    with pytest.raises(ResultError, match="unknown key 'extra'"):
        result_from_text(json.dumps(data | {"extra": 1}))
    path = tmp_path / "r.json"
    path.write_text("{}")
    with pytest.raises(ResultError, match="r.json"):
        load_result(path)


def test_corpus_is_current():
    """The committed synthetic results are what `synthetic` builds: a format change shows here."""
    for name, result in {"pass": synthetic(), "fail": synthetic("fail")}.items():
        assert (RESULTS / f"{name}.json").read_text(encoding="utf-8") == dumps_result(result)
        assert load_result(RESULTS / f"{name}.json") == result
