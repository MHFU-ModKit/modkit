# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import fcntl
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu.scenario import Result, ScenarioError
from mhfu.scenario.result import (
    BuildRef,
    ClockRef,
    EmulatorRef,
    GuardReport,
    ScenarioRef,
    StartRef,
)
from mhfu.scenario.verdict import CheckResult, Evidence
from mhfu_live.scenario import suite
from mhfu_live.session import Launcher
from ppsspp_debug import Lane, hold_lock

TEMPLATE = """
schema = 1
name = "{name}"
suites = [{suites}]
[start]
quest = "Giadrome"
[run]
seconds = {seconds}
lockstep = {lockstep}
[[expect]]
name = "alive"
always = "player.health > 0"
"""


def write(
    folder: Path, name: str, *, smoke: bool = True, lockstep: bool = False, seconds: float = 60.0
) -> Path:
    text = TEMPLATE.format(
        name=name,
        suites='"smoke"' if smoke else "",
        seconds=seconds,
        lockstep=str(lockstep).lower(),
    )
    path = folder / f"{name}.toml"
    path.write_text(text, encoding="utf-8")
    return path


def result(verdict: str = "pass", **fields: Any) -> Result:
    return Result(
        scenario=ScenarioRef("x.toml", "0" * 64, "x"),
        build=BuildRef(),
        emulator=EmulatorRef("local"),
        save_sha256="",
        start=StartRef("cold", "key", 1.0),
        clock=ClockRef(1.0, 1.0, 100),
        verdict=verdict,  # type: ignore[arg-type]
        **fields,
    )


class Fake:
    """A stand-in for `run.run_file` and `run.cache_key`: scripted verdicts, every call kept."""

    def __init__(self, keys: dict[str, str] | None = None) -> None:
        self.keys = keys or {}
        self.script: dict[str, list[Result]] = {}
        self.calls: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def run_file(self, path: Path, **kwargs: Any) -> Result:
        name = Path(path).stem
        with self.lock:
            self.calls.append({"name": name, **kwargs})
            queue = self.script.get(name)
            return queue.pop(0) if queue else result()

    def cache_key(self, scenario: Any, stick: Path, **kwargs: Any) -> str:
        return self.keys.get(scenario.name, "key")

    def names(self, lane: int | None) -> list[str]:
        return [call["name"] for call in self.calls if call["lane"] == lane]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    return directory


@pytest.fixture
def fake() -> Fake:
    return Fake()


@pytest.fixture
def out(tmp_path: Path) -> Path:
    return tmp_path / "out"


@pytest.fixture
def lane_root(tmp_path: Path) -> Path:
    return tmp_path / "lanes"


@pytest.fixture
def heavy(tmp_path: Path) -> Path:
    return tmp_path / "heavy.lock"


@pytest.fixture
def run(
    folder: Path, fake: Fake, out: Path, lane_root: Path, heavy: Path, tmp_path: Path
) -> Callable[..., suite.Summary]:
    def run_it(
        name: str = "smoke", lanes: tuple[int | None, ...] = (4,), **extra: Any
    ) -> suite.Summary:
        return suite.run_suite(
            name,
            directory=folder,
            lanes=list(lanes),
            out=out,
            run_file=fake.run_file,
            cache_key=fake.cache_key,
            stick_of=lambda launcher, lane: tmp_path,
            lock_of=lambda lane: Lane(lane, root=lane_root).lock(),
            heavy=heavy,
            **extra,
        )

    return run_it


class TestMembers:
    def test_smoke_is_the_files_that_say_so(self, folder: Path) -> None:
        write(folder, "alpha")
        write(folder, "beta", smoke=False)
        assert [path.stem for path, _ in suite.members("smoke", folder)] == ["alpha"]

    def test_full_is_every_file(self, folder: Path) -> None:
        write(folder, "alpha")
        write(folder, "beta", smoke=False)
        assert [path.stem for path, _ in suite.members("full", folder)] == ["alpha", "beta"]

    def test_only_names_one(self, folder: Path) -> None:
        write(folder, "alpha")
        write(folder, "beta")
        assert [scenario.name for _, scenario in suite.members("full", folder, "beta")] == ["beta"]

    def test_nothing_chosen_is_an_error(self, folder: Path) -> None:
        write(folder, "beta", smoke=False)
        with pytest.raises(LookupError):
            suite.members("smoke", folder)
        with pytest.raises(LookupError):
            suite.members("full", folder, "gamma")

    def test_an_unknown_suite(self, folder: Path) -> None:
        with pytest.raises(ValueError, match="nightly"):
            suite.members("nightly", folder)

    def test_a_broken_file_stops_the_suite(self, folder: Path) -> None:
        (folder / "broken.toml").write_text("schema = 1\n", encoding="utf-8")
        with pytest.raises(ScenarioError):
            suite.members("full", folder)


class TestPlan:
    def test_jobs_come_in_key_order_then_by_name(self, folder: Path, fake: Fake) -> None:
        for name in ("alpha", "beta", "gamma"):
            write(folder, name)
        fake.keys = {"alpha": "b", "beta": "a", "gamma": "b"}
        jobs = suite.plan("smoke", suite.members("smoke", folder), folder, fake.cache_key)
        assert [(job.key, job.scenario.name) for job in jobs] == [
            ("a", "beta"),
            ("b", "alpha"),
            ("b", "gamma"),
        ]

    def test_full_repeats_smoke_files_and_doubles_lockstep(self, folder: Path, fake: Fake) -> None:
        write(folder, "alpha")
        write(folder, "beta", smoke=False)
        write(folder, "gamma", smoke=False, lockstep=True)
        by_name = {
            job.scenario.name: job
            for job in suite.plan("full", suite.members("full", folder), folder, fake.cache_key)
        }
        assert [(by_name[name].repeat, by_name[name].again) for name in sorted(by_name)] == [
            (suite.FULL_REPEAT, False),
            (1, False),
            (1, True),
        ]

    def test_smoke_runs_each_file_once(self, folder: Path, fake: Fake) -> None:
        write(folder, "alpha", lockstep=True)
        (job,) = suite.plan("smoke", suite.members("smoke", folder), folder, fake.cache_key)
        assert (job.repeat, job.again) == (1, False)


class TestSchedule:
    def jobs(self, folder: Path, keys: dict[str, str], seconds: float = 60.0) -> list[suite.Job]:
        for name in keys:
            write(folder, name, seconds=seconds)
        fake = Fake(keys)
        return suite.plan("smoke", suite.members("smoke", folder), folder, fake.cache_key)

    def test_the_files_of_one_key_share_a_lane(self, folder: Path) -> None:
        jobs = self.jobs(folder, {"a1": "x", "a2": "x", "b1": "y", "b2": "y"})
        by_lane = suite.schedule(jobs, [4, 5])
        assert {lane: [job.scenario.name for job in group] for lane, group in by_lane.items()} == {
            4: ["a1", "a2"],
            5: ["b1", "b2"],
        }

    def test_the_least_loaded_lane_takes_the_next_key(self, folder: Path) -> None:
        jobs = self.jobs(folder, {"a1": "x", "a2": "x", "b1": "y", "c1": "z"})
        by_lane = suite.schedule(jobs, [4, 5])
        assert [job.scenario.name for job in by_lane[4]] == ["a1", "a2"]
        assert [job.scenario.name for job in by_lane[5]] == ["b1", "c1"]

    def test_one_lane_gets_every_key_in_order(self, folder: Path) -> None:
        jobs = self.jobs(folder, {"a1": "y", "b1": "x"})
        assert [job.scenario.name for job in suite.schedule(jobs, [None])[None]] == ["b1", "a1"]


class TestRun:
    def test_each_scenario_runs_in_its_lane_in_key_order(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        for name in ("a1", "a2", "b1"):
            write(folder, name)
        fake.keys = {"a1": "2", "a2": "2", "b1": "1"}
        summary = run(lanes=(4, 5))
        assert fake.names(4) == ["b1"] and fake.names(5) == ["a1", "a2"]
        assert [outcome.name for outcome in summary.outcomes] == ["b1", "a1", "a2"]
        assert summary.exit_code == 0

    def test_the_suite_writes_its_summary(
        self, folder: Path, run: Callable[..., suite.Summary], out: Path
    ) -> None:
        write(folder, "alpha")
        summary = run()
        written = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert written["suite"] == "smoke"
        assert [row["name"] for row in written["outcomes"]] == ["alpha"]
        assert summary.dumps() == (out / "summary.json").read_text(encoding="utf-8")

    def test_a_scenario_gets_its_own_output_and_the_repeat(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], out: Path
    ) -> None:
        write(folder, "alpha")
        run()
        (call,) = fake.calls
        assert (call["out"], call["cold"], call["repeat"]) == (out / "alpha", False, 1)

    def test_full_runs_a_smoke_file_three_times(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        write(folder, "beta", smoke=False)
        run("full")
        assert {call["name"]: call["repeat"] for call in fake.calls} == {
            "alpha": suite.FULL_REPEAT,
            "beta": 1,
        }

    def test_only_runs_one_file(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        write(folder, "beta")
        run(only="beta")
        assert fake.names(4) == ["beta"]

    def test_docker_runs_in_no_lane(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], lane_root: Path
    ) -> None:
        write(folder, "alpha")
        summary = run(lanes=(None,), launcher=Launcher(docker=True))
        assert fake.names(None) == ["alpha"] and summary.outcomes[0].lane is None
        assert fake.calls[0]["launcher"].docker
        assert not lane_root.exists()

    def test_no_lane_without_docker_is_refused(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        with pytest.raises(ValueError, match="local PPSSPP"):
            run(lanes=(None,), launcher=Launcher(docker=False))
        assert fake.calls == []

    def test_no_lane_is_refused(self, folder: Path, run: Callable[..., suite.Summary]) -> None:
        write(folder, "alpha")
        with pytest.raises(ValueError, match="lane"):
            run(lanes=())


class TestVerdicts:
    def test_a_fail_exits_1_without_a_retry(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        checks = [CheckResult("close in", "holds", "fail", Evidence())]
        fake.script["alpha"] = [result("fail", checks=checks)]
        summary = run()
        assert len(fake.calls) == 1
        assert (summary.exit_code, summary.outcomes[0].verdict) == (1, "fail")
        assert summary.outcomes[0].note == "close in: fail"

    def test_an_invalid_run_is_retried_once_from_a_cold_boot(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], out: Path
    ) -> None:
        write(folder, "alpha")
        fake.script["alpha"] = [result("invalid"), result("pass")]
        summary = run()
        assert [(call["cold"], call["out"]) for call in fake.calls] == [
            (False, out / "alpha"),
            (True, out / "alpha.retry"),
        ]
        assert (summary.exit_code, summary.outcomes[0].attempts) == (0, 2)

    def test_a_second_invalid_fails_the_suite_and_is_not_retried_again(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        guards = [GuardReport("G1", "the hunter died at 3.0 s")]
        fake.script["alpha"] = [result("invalid"), result("invalid", guards=guards)]
        summary = run()
        assert len(fake.calls) == 2
        outcome = summary.outcomes[0]
        assert (summary.exit_code, outcome.verdict) == (1, "invalid")
        assert outcome.note == "G1: the hunter died at 3.0 s"

    def test_an_error_is_kept_and_the_suite_goes_on(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        write(folder, "beta")
        original = fake.run_file

        def broken(path: Path, **kwargs: Any) -> Result:
            if Path(path).stem == "alpha":
                raise RuntimeError("the debugger went away")
            return original(path, **kwargs)

        fake.run_file = broken  # type: ignore[method-assign]
        summary = run()
        assert {outcome.name: outcome.verdict for outcome in summary.outcomes} == {
            "alpha": "error",
            "beta": "pass",
        }
        assert summary.exit_code == 1
        assert "RuntimeError: the debugger went away" in summary.outcomes[0].note

    def test_an_error_result_fails_the_suite(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        fake.script["alpha"] = [result("error")]
        assert run().exit_code == 1


class TestLockstep:
    def test_a_lockstep_file_runs_twice_in_full_and_equal_series_pass(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], out: Path
    ) -> None:
        write(folder, "alpha", smoke=False, lockstep=True)
        fake.script["alpha"] = [result(series_sha256="a"), result(series_sha256="a")]
        summary = run("full")
        assert [call["out"] for call in fake.calls] == [out / "alpha", out / "alpha.again"]
        assert (summary.exit_code, summary.outcomes[0].attempts) == (0, 2)

    def test_different_series_fail(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha", smoke=False, lockstep=True)
        fake.script["alpha"] = [result(series_sha256="a"), result(series_sha256="b")]
        summary = run("full")
        assert (summary.exit_code, summary.outcomes[0].verdict) == (1, "fail")
        assert summary.outcomes[0].note == "lockstep runs differ: sample series"

    def test_a_failed_first_run_is_not_run_again(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha", smoke=False, lockstep=True)
        fake.script["alpha"] = [result("fail")]
        run("full")
        assert len(fake.calls) == 1

    def test_smoke_runs_a_lockstep_file_once(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha", lockstep=True)
        run()
        assert len(fake.calls) == 1


class TestLocks:
    def test_a_held_lane_refuses_the_suite_before_anything_runs(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], lane_root: Path
    ) -> None:
        write(folder, "alpha")
        with Lane(5, root=lane_root).lock(), pytest.raises(suite.SuiteBusy, match="lane 5"):
            run(lanes=(4, 5))
        assert fake.calls == []

    def test_the_lanes_are_free_again_afterwards(
        self, folder: Path, run: Callable[..., suite.Summary], lane_root: Path
    ) -> None:
        write(folder, "alpha")
        run(lanes=(4, 5))
        for number in (4, 5):
            with Lane(number, root=lane_root).lock():
                pass

    def test_the_lanes_are_held_while_a_scenario_runs(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], lane_root: Path
    ) -> None:
        write(folder, "alpha")
        held: list[bool] = []

        def watch(path: Path, **kwargs: Any) -> Result:
            try:
                with Lane(4, root=lane_root).lock():
                    held.append(False)
            except BlockingIOError:
                held.append(True)
            return result()

        fake.run_file = watch  # type: ignore[method-assign]
        run()
        assert held == [True]

    def test_the_heavy_lock_is_held_and_refuses_a_second_job(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], heavy: Path
    ) -> None:
        write(folder, "alpha")
        with heavy.open("w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            with pytest.raises(suite.SuiteBusy, match="heavy"):
                run()
        assert fake.calls == []
        run()
        assert len(fake.calls) == 1

    def test_the_heavy_lock_is_taken_while_a_scenario_runs(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary], heavy: Path
    ) -> None:
        write(folder, "alpha")
        busy: list[bool] = []

        def watch(path: Path, **kwargs: Any) -> Result:
            with pytest.raises(BlockingIOError):
                with hold_lock(heavy):
                    pass
            busy.append(True)
            return result()

        fake.run_file = watch  # type: ignore[method-assign]
        run()
        assert busy == [True]


class TestSummary:
    def test_the_table_has_a_line_per_scenario_and_the_totals(
        self, folder: Path, fake: Fake, run: Callable[..., suite.Summary]
    ) -> None:
        write(folder, "alpha")
        write(folder, "beta")
        fake.script["beta"] = [result("fail")]
        lines = run().table().splitlines()
        assert lines[0].split() == ["scenario", "lane", "verdict", "runs", "seconds", "note"]
        assert [line.split()[:3] for line in lines[1:3]] == [
            ["alpha", "4", "pass"],
            ["beta", "4", "fail"],
        ]
        assert lines[-1] == "smoke: 1 of 2 passed"


def test_a_lane_runs_on_its_own_stick() -> None:
    assert suite.lane_stick(Launcher(), 4) == Lane(4).stick


PORT_FILE = """
schema = 1
name = "ported"
monster = [{ label = "port", species = "Tigrex", port = true }]
[start]
quest = "Giadrome"
[[expect]]
name = "alive"
always = "player.health > 0"
"""


@pytest.fixture
def manifests(folder: Path) -> list[Path]:
    """`ports/` beside the scenarios directory, with two manifests."""
    (folder.parent / "ports").mkdir()
    found = [folder.parent / "ports" / f"{name}.toml" for name in ("brute", "zinogre")]
    for path in found:
        path.write_text("", encoding="utf-8")
    return found


class TestPorts:
    def test_a_port_file_is_one_job_per_manifest(
        self, folder: Path, fake: Fake, manifests: list[Path]
    ) -> None:
        (folder / "ported.toml").write_text(PORT_FILE, encoding="utf-8")
        write(folder, "plain", smoke=False)
        jobs = suite.plan(
            "full", suite.members("full", folder), folder, fake.cache_key, ports=manifests
        )
        assert [(job.name, job.port) for job in jobs] == [
            ("plain", None),
            ("ported.brute", manifests[0]),
            ("ported.zinogre", manifests[1]),
        ]

    def test_a_port_file_without_manifests_runs_the_native_host_once(
        self, folder: Path, fake: Fake
    ) -> None:
        (folder / "ported.toml").write_text(PORT_FILE, encoding="utf-8")
        (job,) = suite.plan("full", suite.members("full", folder), folder, fake.cache_key)
        assert (job.name, job.port) == ("ported", None)

    def test_the_suite_runs_each_port_in_its_own_folder(
        self,
        folder: Path,
        fake: Fake,
        run: Callable[..., suite.Summary],
        manifests: list[Path],
        out: Path,
    ) -> None:
        (folder / "ported.toml").write_text(PORT_FILE, encoding="utf-8")
        summary = run("full", lanes=(4, 5))
        assert {(call["out"], call["port"]) for call in fake.calls} == {
            (out / "ported.brute", manifests[0]),
            (out / "ported.zinogre", manifests[1]),
        }
        assert sorted(outcome.name for outcome in summary.outcomes) == [
            "ported.brute",
            "ported.zinogre",
        ]
        assert fake.names(4) != fake.names(5), "two keys, two lanes"


class TestSeeds:
    @pytest.fixture
    def seeds(
        self, folder: Path, fake: Fake, out: Path, lane_root: Path, heavy: Path, tmp_path: Path
    ) -> Callable[..., dict[int, Result]]:
        write(folder, "alpha")
        fake.run_file = lambda path, **kwargs: (  # type: ignore[method-assign]
            fake.calls.append({"name": Path(path).stem, **kwargs})
            or result(series_sha256=str(kwargs["seed"]))
        )

        def run_it(
            numbers: tuple[int, ...] = (1, 2, 3, 4, 5),
            lanes: tuple[int | None, ...] = (4, 5),
            **extra: Any,
        ) -> dict[int, Result]:
            return suite.run_seeds(
                folder / "alpha.toml",
                numbers,
                list(lanes),
                out,
                run_file=fake.run_file,
                cache_key=fake.cache_key,
                stick_of=lambda launcher, lane: tmp_path,
                lock_of=lambda lane: Lane(lane, root=lane_root).lock(),
                heavy=heavy,
                **extra,
            )

        return run_it

    def test_the_seeds_are_dealt_over_the_lanes_and_come_back_by_seed(
        self, seeds: Callable[..., dict[int, Result]], fake: Fake, out: Path
    ) -> None:
        results = seeds()
        assert list(results) == [1, 2, 3, 4, 5]
        assert [results[number].series_sha256 for number in results] == ["1", "2", "3", "4", "5"]
        by_lane = {
            lane: [call["seed"] for call in fake.calls if call["lane"] == lane] for lane in (4, 5)
        }
        assert by_lane == {4: [1, 3, 5], 5: [2, 4]}
        assert {call["out"] for call in fake.calls} == {
            out / f"seed-{number}" for number in results
        }

    def test_one_lane_runs_every_seed_in_order(
        self, seeds: Callable[..., dict[int, Result]], fake: Fake
    ) -> None:
        seeds((7, 3), lanes=(4,))
        assert [call["seed"] for call in fake.calls] == [7, 3]

    def test_a_port_and_the_native_host(
        self, seeds: Callable[..., dict[int, Result]], fake: Fake
    ) -> None:
        seeds((1,), port=Path("ports/zinogre.toml"))
        seeds((2,))
        assert [call["port"] for call in fake.calls] == [Path("ports/zinogre.toml"), None]

    def test_an_invalid_run_is_retried_from_a_cold_boot_in_its_folder(
        self, seeds: Callable[..., dict[int, Result]], fake: Fake, out: Path
    ) -> None:
        answers = iter([result("invalid"), result("pass", series_sha256="again")])
        fake.run_file = lambda path, **kwargs: (  # type: ignore[method-assign]
            fake.calls.append(kwargs) or next(answers)
        )
        results = seeds((4,), lanes=(4,))
        assert results[4].series_sha256 == "again"
        assert [(call["cold"], call["out"]) for call in fake.calls] == [
            (False, out / "seed-4"),
            (True, out / "seed-4.retry"),
        ]

    def test_the_locks_are_held_while_a_seed_runs_and_a_busy_lane_refuses(
        self, seeds: Callable[..., dict[int, Result]], fake: Fake, lane_root: Path
    ) -> None:
        with Lane(5, root=lane_root).lock(), pytest.raises(suite.SuiteBusy, match="lane 5"):
            seeds()
        assert fake.calls == []
        held: list[bool] = []

        def watch(path: Path, **kwargs: Any) -> Result:
            try:
                with Lane(4, root=lane_root).lock():
                    held.append(False)
            except BlockingIOError:
                held.append(True)
            return result()

        fake.run_file = watch  # type: ignore[method-assign]
        seeds((1,), lanes=(4,))
        assert held == [True]

    def test_no_seeds_and_a_seed_twice_are_refused(
        self, seeds: Callable[..., dict[int, Result]]
    ) -> None:
        with pytest.raises(ValueError, match="seeds"):
            seeds(())
        with pytest.raises(ValueError, match="seeds"):
            seeds((1, 1))
        with pytest.raises(ValueError, match="lane"):
            seeds((1,), lanes=())


def test_the_heavy_lock_is_held_for_the_block_and_busy_for_another(tmp_path: Path):
    lock = tmp_path / "heavy.lock"
    with suite.heavy_lock(lock):
        with pytest.raises(suite.SuiteBusy), suite.heavy_lock(lock):
            pass
    with suite.heavy_lock(lock):
        pass
