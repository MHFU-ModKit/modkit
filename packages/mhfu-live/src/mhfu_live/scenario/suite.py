# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Scenario suites: `smoke` and `full`, run over lanes with the scenarios of one cache key together.

    summary = suite.run_suite("smoke", directory=Path("scenarios"), lanes=[4, 5], out=out)
    print(summary.table())
    raise SystemExit(summary.exit_code)

A file lists the suites it is in (`smoke`); `full` is every file, the smoke ones three times, a
lockstep one twice with equal metrics. Each lane runs one scenario at a time, the files of one
start together so its cold boot happens once per lane, and an `invalid` run is retried once from
a cold boot. The suite holds the heavy lock (`HEAVY_LOCK`) and every lane's lock while it runs.
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from mhfu import codec
from mhfu.scenario import Result, Scenario, load
from ppsspp_debug import Lane

from mhfu_live.scenario import run
from mhfu_live.session import Launcher

__all__ = [
    "FULL_REPEAT",
    "HEAVY_LOCK",
    "SUITES",
    "Job",
    "Outcome",
    "SuiteBusy",
    "Summary",
    "heavy_lock",
    "lane_stick",
    "members",
    "plan",
    "run_suite",
    "schedule",
]

SUITES: Final = ("smoke", "full")
FULL_REPEAT: Final = 3
"""Runs of a smoke file in `full`, every one of which must pass."""
HEAVY_LOCK: Final = Path("~/.cache/modkit/heavy.lock")
"""The file every heavy job (pytest, mutmut, a PRX build, a suite) holds `flock` on."""
RUN_FILE = Callable[..., Result]
CACHE_KEY = Callable[[Scenario, Path], str]


class SuiteBusy(RuntimeError):
    """The heavy lock or a lane is held by another process."""


@dataclass(frozen=True)
class Job:
    """One file of a suite: what runs, how often, and the cache key it starts from."""

    path: Path
    scenario: Scenario
    repeat: int = 1
    again: bool = False
    """A lockstep file in `full`: run twice, the metrics of both must be equal."""
    key: str = ""

    @property
    def weight(self) -> float:
        """Emulated seconds the job covers, for balancing lanes."""
        return self.scenario.run.seconds * self.repeat * (2 if self.again else 1)


@dataclass(frozen=True)
class Outcome:
    """How one file ended."""

    name: str
    lane: int | None
    verdict: str
    """`pass`, `fail`, `invalid` (twice) or `error`."""
    attempts: int
    """Runs of the file, with the retry of an `invalid` one and a lockstep file's second."""
    seconds: float
    """Wall seconds."""
    note: str = ""


@dataclass
class Summary:
    """What a suite did, in the order its files ran by key."""

    suite: str
    outcomes: list[Outcome] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        """0 when every file passed, else 1: a fail, an error or a second invalid."""
        return int(any(outcome.verdict != "pass" for outcome in self.outcomes))

    def table(self) -> str:
        """One line per file, then the totals."""
        width = max([len(outcome.name) for outcome in self.outcomes] + [len("scenario")])
        lines = [f"{'scenario':<{width}}  lane  verdict  runs  seconds  note"]
        for outcome in self.outcomes:
            lane = "-" if outcome.lane is None else str(outcome.lane)
            lines.append(
                f"{outcome.name:<{width}}  {lane:>4}  {outcome.verdict:<7}  {outcome.attempts:>4}"
                f"  {outcome.seconds:>7.0f}  {outcome.note}".rstrip()
            )
        passed = sum(outcome.verdict == "pass" for outcome in self.outcomes)
        lines.append(f"{self.suite}: {passed} of {len(self.outcomes)} passed")
        return "\n".join(lines)

    def dumps(self) -> str:
        """The `summary.json` text."""
        return json.dumps(codec.encode(self, defaults=True), indent=2) + "\n"


@contextmanager
def heavy_lock(path: Path = HEAVY_LOCK) -> Iterator[None]:
    """Hold the heavy lock for the block; SuiteBusy while another heavy job has it."""
    lock = path.expanduser()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SuiteBusy(f"another heavy job holds {lock}") from error
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def lane_stick(lane: int | None) -> Path:
    """The memory stick lane `lane` runs on; `None` is the launcher's own (docker)."""
    return dataclasses.replace(Launcher.from_env(), lane=lane).stick()


def lock_lane(lane: int) -> AbstractContextManager[None]:
    """`Lane.lock`, the lock of lane `lane`."""
    return Lane(lane).lock()


def members(suite: str, directory: Path, only: str | None = None) -> list[tuple[Path, Scenario]]:
    """The files of `suite` in `directory`, by name; `only` keeps the one scenario of that name.

    Raises ScenarioError for a file that does not load and LookupError when nothing is left.
    """
    if suite not in SUITES:
        raise ValueError(f"suite {suite!r} is one of {', '.join(SUITES)}")
    found = [(path, load(path)) for path in sorted(directory.glob("*.toml"))]
    chosen = [
        (path, scenario)
        for path, scenario in found
        if (suite == "full" or "smoke" in scenario.suites)
        and (only is None or scenario.name == only)
    ]
    if not chosen:
        raise LookupError(f"no scenario in {suite}" + (f" named {only!r}" if only else ""))
    return chosen


def plan(
    suite: str,
    chosen: Sequence[tuple[Path, Scenario]],
    stick: Path,
    cache_key: CACHE_KEY = run.cache_key,
) -> list[Job]:
    """The jobs of `chosen`, each with its cache key, in key order (then by name)."""
    jobs = [
        Job(
            path,
            scenario,
            repeat=FULL_REPEAT if suite == "full" and "smoke" in scenario.suites else 1,
            again=suite == "full" and scenario.run.lockstep,
            key=cache_key(scenario, stick),
        )
        for path, scenario in chosen
    ]
    return sorted(jobs, key=lambda job: (job.key, job.scenario.name))


def schedule(jobs: Sequence[Job], lanes: Sequence[int | None]) -> dict[int | None, list[Job]]:
    """Each lane's jobs in order. The files of one key stay together on the lane with the least
    emulated time so far, so a cold boot happens once per key and lane."""
    groups: dict[str, list[Job]] = defaultdict(list)
    for job in jobs:
        groups[job.key].append(job)
    plan_by_lane: dict[int | None, list[Job]] = {lane: [] for lane in lanes}
    load_by_lane = dict.fromkeys(lanes, 0.0)
    for key in sorted(groups):
        lane = min(lanes, key=lambda candidate: load_by_lane[candidate])
        plan_by_lane[lane] += groups[key]
        load_by_lane[lane] += sum(job.weight for job in groups[key])
    return plan_by_lane


def _why(result: Result) -> str:
    """The first reasons a run is not a pass: guards, then checks."""
    reasons = [f"{trip.guard}: {trip.reason}" for trip in result.guards]
    reasons += [
        f"{check.name}: {check.verdict}" for check in result.checks if check.verdict != "pass"
    ]
    return "; ".join(reasons[:3])


def _differs(first: Result, second: Result) -> list[str]:
    """The metrics and counts that two runs of a lockstep file report differently."""
    keys = set(first.metrics) | set(second.metrics)
    named = [("metric", key, first.metrics, second.metrics) for key in sorted(keys)]
    named += [
        ("count", key, first.counts, second.counts)
        for key in sorted(set(first.counts) | set(second.counts))
    ]
    return [f"{kind} {key}" for kind, key, one, two in named if one.get(key) != two.get(key)]


class _Runner:
    """Runs the jobs of one lane, carrying out the suite's rules about retries and repeats."""

    def __init__(self, run_file: RUN_FILE, out: Path, lane: int | None) -> None:
        self.run_file, self.out, self.lane = run_file, out, lane

    def _once(self, job: Job, folder: str, *, cold: bool) -> Result:
        return self.run_file(
            job.path, lane=self.lane, out=self.out / folder, cold=cold, repeat=job.repeat
        )

    def _attempt(self, job: Job, folder: str) -> tuple[Result, int]:
        """The run, once more from a cold boot when it was `invalid`; and how many runs."""
        result = self._once(job, folder, cold=False)
        if result.verdict != "invalid":
            return result, 1
        return self._once(job, f"{folder}.retry", cold=True), 2

    def job(self, job: Job) -> Outcome:
        name, started = job.scenario.name, time.monotonic()
        attempts, note, verdict = 0, "", "error"
        try:
            result, attempts = self._attempt(job, name)
            verdict, note = result.verdict, _why(result)
            if job.again and verdict == "pass":
                again, more = self._attempt(job, f"{name}.again")
                attempts += more
                verdict, note = again.verdict, _why(again)
                if verdict == "pass" and (found := _differs(result, again)):
                    verdict, note = "fail", f"lockstep runs differ: {', '.join(found[:3])}"
        except Exception as error:  # noqa: BLE001 - one broken scenario must not stop the suite
            verdict, note = "error", f"{type(error).__name__}: {error}"
        return Outcome(name, self.lane, verdict, attempts, time.monotonic() - started, note)

    def jobs(self, jobs: Sequence[Job]) -> list[Outcome]:
        return [self.job(job) for job in jobs]


def run_suite(
    suite: str,
    *,
    directory: Path,
    lanes: Sequence[int | None],
    out: Path,
    only: str | None = None,
    run_file: RUN_FILE = run.run_file,
    cache_key: CACHE_KEY = run.cache_key,
    stick_of: Callable[[int | None], Path] = lane_stick,
    lock_of: Callable[[int], AbstractContextManager[None]] = lock_lane,
    heavy: Path = HEAVY_LOCK,
) -> Summary:
    """Run `suite` over `lanes` (`[None]` for docker) and write `summary.json` into `out`.

    Raises SuiteBusy when the heavy lock or a lane is held, before anything runs.
    """
    if not lanes:
        raise ValueError("a suite needs a lane (None for docker)")
    chosen = members(suite, directory, only)
    with ExitStack() as held:
        held.enter_context(heavy_lock(heavy))
        for lane in lanes:
            if lane is not None:
                try:
                    held.enter_context(lock_of(lane))
                except BlockingIOError as error:
                    raise SuiteBusy(f"lane {lane} is in use") from error
        jobs = plan(suite, chosen, stick_of(lanes[0]), cache_key)
        by_lane = schedule(jobs, lanes)
        with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
            futures = [
                pool.submit(_Runner(run_file, out, lane).jobs, lane_jobs)
                for lane, lane_jobs in by_lane.items()
            ]
            outcomes = [outcome for future in futures for outcome in future.result()]
    order = {job.scenario.name: index for index, job in enumerate(jobs)}
    summary = Summary(suite, sorted(outcomes, key=lambda outcome: order[outcome.name]))
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(summary.dumps(), encoding="utf-8")
    return summary
