# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Finding text and the worst-level pick."""

from __future__ import annotations

from mhfu.findings import Finding, worst


def test_str_names_level_place_and_code() -> None:
    finding = Finding("error", "bad-clip", "no frames", where="clip 12")
    assert str(finding) == "error clip 12: no frames [bad-clip]"


def test_str_without_place() -> None:
    assert str(Finding("info", "note", "fine")) == "info fine [note]"


def test_worst_picks_the_most_severe() -> None:
    findings = [Finding("info", "a", ""), Finding("warning", "b", ""), Finding("error", "c", "")]
    assert worst(findings) == "error"
    assert worst(findings[:2]) == "warning"


def test_worst_of_nothing_is_none() -> None:
    assert worst([]) is None
