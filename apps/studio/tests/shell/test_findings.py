# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The findings' own clock: how often a re-check runs, and what a slow one does to it."""

from __future__ import annotations

import pytest
from mhfu_studio.shell import studio
from mhfu_studio.shell.findings import Finding
from mhfu_studio.shell.studio import SLOW_COST, SLOW_EVERY, Findings


class Clock:
    """`time.monotonic`, moved by the checks themselves."""

    def __init__(self) -> None:
        self.time = 0.0

    def __call__(self) -> float:
        return self.time


class Doc:
    """A document whose check costs `cost` seconds on `clock`."""

    def __init__(self, clock: Clock, cost: float) -> None:
        self.clock, self.cost, self.calls = clock, cost, 0

    def findings(self) -> list[Finding]:
        self.calls += 1
        self.clock.time += self.cost
        return []


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake_clock = Clock()
    monkeypatch.setattr(studio.time, "monotonic", fake_clock)
    return fake_clock


def run(findings_store: Findings, doc: Doc, secs: float, step: float = 0.25) -> list[float]:
    """The times in the next `secs` seconds (the window ticks every `step`) a check ran."""
    ran, now = [], 0.0
    while now <= secs:
        before = doc.calls
        findings_store.get(doc, now=now)
        if doc.calls > before:
            ran.append(now)
        now += step
    return ran


def test_a_cheap_check_repeats_every_second(clock: Clock) -> None:
    doc = Doc(clock, 0.005)
    assert run(Findings(), doc, 5) == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]


def test_a_check_dearer_than_a_tenth_of_its_interval_waits_longer_as_before(clock: Clock) -> None:
    doc = Doc(clock, 0.04)
    assert SLOW_COST > 0.04 and run(Findings(), doc, 3) == [0.0, 1.0, 2.0, 3.0]


def test_a_slow_check_is_not_repeated_for_a_minute(clock: Clock) -> None:
    doc = Doc(clock, 0.4)
    assert SLOW_COST < 0.4
    ran = run(Findings(), doc, 130)
    assert ran == [0.0, SLOW_EVERY, 2 * SLOW_EVERY]


def test_a_change_still_re_checks_at_once_however_slow_the_last_was(clock: Clock) -> None:
    findings_store, doc = Findings(), Doc(clock, 0.4)
    findings_store.get(doc, now=0.0)
    findings_store.get(doc, now=10.0)
    assert doc.calls == 1
    findings_store.stale()
    findings_store.get(doc, now=10.25)
    assert doc.calls == 2


def test_a_cheap_check_after_a_slow_one_brings_the_interval_back(clock: Clock) -> None:
    findings_store, doc = Findings(), Doc(clock, 0.4)
    findings_store.get(doc, now=0.0)
    doc.cost = 0.005  # the cache is warm
    findings_store.stale()
    findings_store.get(doc, now=1.0)
    assert doc.calls == 2
    findings_store.get(doc, now=1.5)
    findings_store.get(doc, now=2.0)
    assert doc.calls == 3


def test_another_document_is_checked_at_once(clock: Clock) -> None:
    findings_store = Findings()
    findings_store.get(Doc(clock, 0.4), now=0.0)
    other = Doc(clock, 0.4)
    findings_store.get(other, now=1.0)
    assert other.calls == 1


def test_a_check_that_fails_says_so_and_a_slow_failure_backs_off_too(clock: Clock) -> None:
    class Bad(Doc):
        def findings(self) -> list[Finding]:
            self.calls += 1
            self.clock.time += self.cost
            raise ValueError("no")

    findings_store, bad = Findings(), Bad(clock, 0.4)
    assert [finding.code for finding in findings_store.get(bad, now=0.0)] == ["check-failed"]
    findings_store.get(bad, now=5.0)
    assert bad.calls == 1
    findings_store.get(bad, now=SLOW_EVERY)
    assert bad.calls == 2
