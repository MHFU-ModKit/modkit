# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A run's result as JSON: what ran, how it started, what the checks found.

    result = result_from_text(path.read_text())      # raises ResultError
    path.write_text(dumps_result(result))
    sys.exit(result.exit_code)

`RESULT_VERSION` rises with any change to a field; a file of another version is refused rather
than read wrongly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from mhfu import codec
from mhfu.scenario.verdict import EXIT_CODES, CheckResult, RunVerdict

__all__ = [
    "RESULT_VERSION",
    "Result",
    "ResultError",
    "dumps_result",
    "load_result",
    "result_from_text",
]

RESULT_VERSION = 1


class ResultError(ValueError):
    """A file that is no result of this version."""


@dataclass(frozen=True)
class ScenarioRef:
    path: str
    sha256: str
    name: str


@dataclass(frozen=True)
class BuildRef:
    manifest: dict[str, str] = field(default_factory=dict)
    """Path -> sha256 of every file on the stick."""
    prx_sha256: str | None = None
    modules: dict[str, str] = field(default_factory=dict)
    """Module -> version."""


@dataclass(frozen=True)
class EmulatorRef:
    launcher: str
    lane: int | None = None
    commit: str = ""
    patch_stamp: str = ""


@dataclass(frozen=True)
class StartRef:
    mode: Literal["state", "cold"]
    key: str
    ready_seconds: float
    fallback: str | None = None
    """Why a cached state was not used."""


@dataclass(frozen=True)
class ClockRef:
    emulated: float
    wall: float
    speed: int | Literal["fast"]


@dataclass(frozen=True)
class GuardReport:
    guard: str
    reason: str


@dataclass(frozen=True)
class FrameworkRef:
    """FrameworkStatus fields (counters, beats, events) at the start and the end of the run."""

    start: dict[str, Any] | None = None
    end: dict[str, Any] | None = None


@dataclass(frozen=True)
class Result:
    """One run: what ran, how it started, the verdict and the evidence."""

    scenario: ScenarioRef
    build: BuildRef
    emulator: EmulatorRef
    save_sha256: str
    start: StartRef
    clock: ClockRef
    verdict: RunVerdict
    guards: list[GuardReport] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    counts: dict[str, int | None] = field(default_factory=dict)
    framework: FrameworkRef = field(default_factory=FrameworkRef)
    log: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    """Paths relative to the out directory."""
    series_sha256: str = ""
    """`verdict.series_sha256` of the run's samples; empty for a result without one."""
    version: int = RESULT_VERSION

    @property
    def exit_code(self) -> int:
        """0 pass, 1 fail, 2 invalid, 3 error."""
        return EXIT_CODES[self.verdict]


def result_from_text(text: str) -> Result:
    """A result from JSON text; raises ResultError listing every problem."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ResultError(f"not JSON: {error}") from error
    found: list[str] = []
    result = codec.decode(Result, data, "result", found)
    if result is not None and result.version != RESULT_VERSION:
        found.append(f"version {result.version}: this reader knows {RESULT_VERSION}")
    if found or result is None:
        raise ResultError("\n".join(found))
    return result


def load_result(path: str | Path) -> Result:
    """`result_from_text` of a file; the error names the file."""
    try:
        return result_from_text(Path(path).read_text(encoding="utf-8"))
    except ResultError as error:
        raise ResultError(f"{path}:\n{error}") from error


def dumps_result(result: Result) -> str:
    """The JSON text: every field, in declaration order, two-space indent, a final newline."""
    return json.dumps(codec.encode(result, defaults=True), indent=2) + "\n"
