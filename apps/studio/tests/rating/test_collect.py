# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu.scenario import Result
from mhfu_live.scenario import suite
from mhfu_port.rating.rubric import default_rubric
from mhfu_studio.rating import live, rate

from .conftest import MOVED, STICK, STUCK, Fake, make_run, staged

RUBRIC = default_rubric()


@pytest.fixture
def plan(tmp_path: Path) -> live.Plan:
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    for name in (live.FIGHTS, live.SEVER):
        (scenarios / name).write_text(f"# {name}\n", encoding="utf-8")
    return live.Plan(
        tmp_path / "ports" / "zinogre.toml",
        scenarios,
        [2],
        tmp_path / "card" / "live",
        tmp_path / "native",
        staged,
    )


def test_it_runs_the_port_then_the_native_baseline_once_and_keeps_both(plan: live.Plan):
    fake = Fake(lambda seed: 50)
    first = live.collect(plan, fake, RUBRIC)
    assert [call["file"] for call in fake.calls] == [
        "port_fights",
        "port_sever",
        "port_fights",
        "port_sever",
    ]
    assert [call["port"] is not None for call in fake.calls] == [True, True, False, False]
    assert [len(run.series) for run in first.sever] == [2, 2, 2]
    assert len(first.native_fights) == live.NATIVE_RUNS and len(first.native_sever) == 3
    again = Fake(lambda seed: 50)
    live.collect(plan, again, RUBRIC)
    assert again.calls == []


def test_a_baseline_missing_some_seeds_is_run_for_those_only(plan: live.Plan):
    live.collect(plan, Fake(lambda seed: 50), RUBRIC)
    natives = sorted((plan.native).glob("*/port_fights/seed-5"))
    assert len(natives) == 1
    for path in natives[0].iterdir():
        path.unlink()
    natives[0].rmdir()
    fake = Fake(lambda seed: 50)
    live.collect(plan, fake, RUBRIC)
    assert [(call["file"], call["seeds"]) for call in fake.calls if call["port"] is None] == [
        ("port_fights", [5])
    ]


def test_undecided_metrics_get_two_more_runs_up_to_the_cap(plan: live.Plan):
    spread = {1: 8, 2: 12, 3: 16, 4: 22, 5: 34}
    fake = Fake(lambda seed: 5 * spread.get(seed, 20))
    evidence = live.collect(live.Plan(**{**plan.__dict__, "max_runs": 9}), fake, RUBRIC)
    asked = [call["seeds"] for call in fake.calls if call["file"] == "port_fights" and call["port"]]
    assert asked == [[1, 2, 3, 4, 5], [6, 7], [8, 9]]
    assert len(evidence.fights) == 9


def test_a_sever_run_that_never_moved_the_cut_counter_is_run_once_more(plan: live.Plan):
    fake = Fake(lambda seed: 50, sever=lambda seed: STUCK if seed == 2 else MOVED)
    evidence = live.collect(plan, fake, RUBRIC)
    sever_calls = [
        call["seeds"] for call in fake.calls if call["file"] == "port_sever" and call["port"]
    ]
    assert sever_calls == [[1, 2, 3], [4]]
    assert sorted(run.seed for run in evidence.sever) == [1, 3, 4]


def test_runs_that_disagree_on_the_prx_are_refused():
    runs = [make_run(1, prx="a" * 64), make_run(2, prx="b" * 64)]
    with pytest.raises(ValueError, match="disagree"):
        live._identity(runs)


def test_a_busy_suite_is_waited_out_and_a_stuck_one_gives_up():
    calls = []

    def busy(*args: Any, **kwargs: Any) -> dict[int, Result]:
        calls.append(1)
        if len(calls) < 3:
            raise suite.SuiteBusy("lane 2")
        return {}

    assert rate.waiting(busy, wait=5.0, poll=0.0)() == {}
    assert len(calls) == 3
    stuck = rate.waiting(lambda: (_ for _ in ()).throw(suite.SuiteBusy("x")), wait=0.0, poll=0.0)
    with pytest.raises(suite.SuiteBusy):
        stuck()


def test_fresh_runs_are_kept_and_a_run_of_an_edited_file_is_run_again(plan: live.Plan):
    live.collect(plan, Fake(lambda seed: 50), RUBRIC)
    kept = Fake(lambda seed: 50)
    live.collect(plan, kept, RUBRIC)
    assert kept.calls == []
    (plan.scenarios / live.FIGHTS).write_text("# edited\n", encoding="utf-8")
    edited = Fake(lambda seed: 50)
    live.collect(plan, edited, RUBRIC)
    assert [call["file"] for call in edited.calls if call["port"]] == ["port_fights"]


def test_a_port_run_on_another_stick_is_run_again(plan: live.Plan):
    live.collect(plan, Fake(lambda seed: 50), RUBRIC)
    spliced = {**STICK, "brain/brain_row_75.mhai": "b" * 64}

    def with_brain(path: Path, port: Path | None) -> dict[str, str]:
        return spliced if port else STICK

    again = Fake(lambda seed: 50, stick=with_brain)
    live.collect(live.Plan(**{**plan.__dict__, "staged": with_brain}), again, RUBRIC)
    assert [(call["file"], call["seeds"], call["port"] is None) for call in again.calls] == [
        ("port_fights", [1, 2, 3, 4, 5], False),
        ("port_sever", [1, 2, 3], False),
    ]


def test_a_baseline_on_another_stick_is_run_again(plan: live.Plan):
    live.collect(plan, Fake(lambda seed: 50), RUBRIC)
    native = {**STICK, "mods/native.lua": "n" * 64}

    def changed(path: Path, port: Path | None) -> dict[str, str]:
        return STICK if port else native

    again = Fake(lambda seed: 50, stick=changed)
    live.collect(live.Plan(**{**plan.__dict__, "staged": changed}), again, RUBRIC)
    assert [(call["file"], call["seeds"], call["port"] is None) for call in again.calls] == [
        ("port_fights", [1, 2, 3, 4, 5], True),
        ("port_sever", [1, 2, 3], True),
    ]
