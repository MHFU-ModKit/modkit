# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from hypothesis import settings

INNER = """
from hypothesis import settings

def test_profile():
    assert settings().max_examples == {examples}
"""

SLOW = """
import time

def test_slow():
    time.sleep(1)
"""


@pytest.mark.parametrize(("profile", "examples"), [("ci", 50), ("dev", 100), ("deep", 2000)])
def test_profiles(profile: str, examples: int) -> None:
    assert settings.get_profile(profile).max_examples == examples


@pytest.mark.parametrize(("environment", "examples"), [(None, 100), ("ci", 50), ("deep", 2000)])
def test_environment_picks_the_profile(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
    environment: str | None,
    examples: int,
) -> None:
    if environment is None:
        monkeypatch.delenv("HYPOTHESIS_PROFILE", raising=False)
    else:
        monkeypatch.setenv("HYPOTHESIS_PROFILE", environment)
    pytester.makepyfile(INNER.format(examples=examples))
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_the_option_wins(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPOTHESIS_PROFILE", "ci")
    pytester.makepyfile(INNER.format(examples=2000))
    pytester.runpytest_subprocess("--hypothesis-profile=deep").assert_outcomes(passed=1)


@pytest.mark.parametrize(("profile", "outcome"), [("ci", {"failed": 1}), ("deep", {"passed": 1})])
def test_deep_lifts_the_time_limit(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    outcome: dict[str, int],
) -> None:
    monkeypatch.setenv("HYPOTHESIS_PROFILE", profile)
    pytester.makepyfile(SLOW)
    pytester.runpytest_subprocess("--timeout=0.5").assert_outcomes(**outcome)
