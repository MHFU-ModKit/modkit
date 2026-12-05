# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import json
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest
from ui_driver import runner
from ui_driver.cli import main
from ui_driver.protocol import load_transcript
from ui_driver.tasks import Budget, Game, Start, Step, Success, Task, fill, load

Launch = Callable[[Task, Path, Mapping[str, object]], Sequence[str]]
FAKE = Path(__file__).parent / "fake_app.py"
TASK = """\
schema = 1
name = "fake_task"
app = "studio"
goal = "Click save."
budget = { actions = 5, minutes = 1 }

[start]
args = ["--workspace", "map"]
copy = [{ source = "data/in.txt", target = "brains/in.txt" }]

[[success]]
command = "test -f {session}/brains/in.txt"

[[success]]
node = "studio/save"
state = { enabled = true }

[[step]]
method = "click"
params = { target = "studio/save" }
"""


def launch(*flags: str) -> Launch:
    def command(task: Task, session: Path, fields: Mapping[str, object]) -> Sequence[str]:
        args = [fill(each, **fields) for each in task.start.args]
        return [sys.executable, str(FAKE), str(session), *flags, *args]

    return command


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "in.txt").write_text("hello", encoding="utf-8")
    return tmp_path


@pytest.fixture
def session() -> Iterator[Path]:
    """A session directory short enough for a socket, outside any repository."""
    with tempfile.TemporaryDirectory(prefix="ud-run-") as root:
        yield Path(root) / "session"


@pytest.fixture
def task(tmp_path: Path) -> Task:
    path = tmp_path / "fake_task.toml"
    path.write_text(TASK, encoding="utf-8")
    return load(path)


def test_a_replay_copies_starts_sends_and_checks(checkout: Path, session: Path, task: Task) -> None:
    run = runner.start(task, session, root=checkout, launch=launch(), ready_timeout=20)
    try:
        assert (session / "brains" / "in.txt").read_text(encoding="utf-8") == "hello"
        outcome = runner.replay(task, session, root=checkout)
    finally:
        run.stop()
    assert outcome.ok and outcome.sent == 1 and all(each.ok for each in outcome.checks)
    assert (session / "args.txt").read_text(encoding="utf-8") == "--workspace map"
    assert run.process.poll() == 0  # it quit on its own request
    methods = [
        each.request["method"]
        for each in load_transcript(session / "transcript.jsonl")
        if each.request
    ]
    assert methods[:2] == ["click", "tree"]


def test_a_failing_step_stops_the_replay(checkout: Path, session: Path, task: Task) -> None:
    steps = (Step("click", {"target": "studio/gone"}), Step("click", {"target": "studio/save"}))
    run = runner.start(task, session, root=checkout, launch=launch(), ready_timeout=20)
    try:
        outcome = runner.replay(dataclasses.replace(task, step=steps), session, root=checkout)
    finally:
        run.stop()
    assert not outcome.ok and outcome.sent == 1 and "not_found" in str(outcome.failed)


def test_an_app_error_stops_the_replay(checkout: Path, session: Path, task: Task) -> None:
    steps = (Step("click", {"target": "studio/boom"}), Step("click", {"target": "studio/save"}))
    run = runner.start(task, session, root=checkout, launch=launch(), ready_timeout=20)
    try:
        outcome = runner.replay(dataclasses.replace(task, step=steps), session, root=checkout)
    finally:
        run.stop()
    assert outcome.sent == 1 and "app error" in str(outcome.failed)


def test_an_app_that_dies_before_it_is_ready_is_reported(
    checkout: Path, session: Path, task: Task
) -> None:
    with pytest.raises(runner.RunError, match="exited 3.*crashing"):
        runner.start(task, session, root=checkout, launch=launch("--crash"), ready_timeout=20)


def test_an_app_that_never_serves_times_out(checkout: Path, session: Path, task: Task) -> None:
    with pytest.raises(runner.RunError, match="not ready in 0.5 s"):
        runner.start(task, session, root=checkout, launch=launch("--hang"), ready_timeout=0.5)


def test_a_missing_copy_source_is_refused(checkout: Path, session: Path, task: Task) -> None:
    (checkout / "data" / "in.txt").unlink()
    with pytest.raises(runner.RunError, match="no file data/in.txt"):
        runner.start(task, session, root=checkout, launch=launch())


def test_a_lane_task_needs_a_lane(checkout: Path, session: Path, task: Task) -> None:
    live = dataclasses.replace(task, game=Game(lane=True))
    with pytest.raises(runner.RunError, match="--lane"):
        runner.start(live, session, root=checkout, launch=launch())


def test_the_lane_is_prepared_and_named_to_the_app(
    checkout: Path, session: Path, task: Task
) -> None:
    prepare = "sh -c 'echo $MHFU_LANE-{lane} > {session}/lane.txt'"
    live = dataclasses.replace(task, game=Game(True, (prepare,)))
    run = runner.start(live, session, root=checkout, lane=3, launch=launch(), ready_timeout=20)
    run.stop()
    assert (session / "lane.txt").read_text(encoding="utf-8") == "3-3\n"


def test_a_failing_prepare_is_refused(checkout: Path, session: Path, task: Task) -> None:
    live = dataclasses.replace(task, game=Game(True, ("false",)))
    with pytest.raises(runner.RunError, match="prepare 'false' exited 1"):
        runner.start(live, session, root=checkout, lane=3, launch=launch())


def test_the_default_launch_command_per_app() -> None:
    task = Task("t", "hud", "g", Budget(1, 1), (), (), start=Start(("--port", "{lane}")))
    assert runner.launch_command(task, Path("/s"), {"lane": 4}) == [
        "hud",
        "--agent",
        "/s",
        "--port",
        "4",
    ]
    studio = Task("t", "studio", "g", Budget(1, 1), (), (), start=Start(("--workspace", "map")))
    assert runner.launch_command(studio, Path("/s"), {}) == [
        "studio",
        "open",
        "--agent",
        "/s",
        "--workspace",
        "map",
    ]


def test_run_through_the_cli(
    checkout: Path,
    session: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(runner, "launch_command", launch())
    task_file = tmp_path / "fake_task.toml"
    task_file.write_text(TASK, encoding="utf-8")
    argv = ["run", str(task_file), "--session", str(session), "--root", str(checkout)]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "1 of 1 steps sent; 1 actions" in out and "ok   node studio/save" in out


def test_report_through_the_cli(
    checkout: Path, session: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_file = tmp_path / "fake_task.toml"
    task_file.write_text(TASK, encoding="utf-8")
    task = load(task_file)
    run = runner.start(task, session, root=checkout, launch=launch(), ready_timeout=20)
    runner.replay(task, session, root=checkout)
    out = tmp_path / "out"
    try:
        code = main(
            [
                "report",
                str(session),
                "--task",
                str(task_file),
                "--out",
                str(out),
                "--root",
                str(checkout),
            ]
        )
    finally:
        run.stop()
    assert code == 0 and json.loads(capsys.readouterr().out)["metrics"]["actions"] == 1
    assert (out / "report.json").is_file()


def test_no_steps_leaves_the_app_up(
    checkout: Path,
    session: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(runner, "launch_command", launch())
    task_file = tmp_path / "fake_task.toml"
    task_file.write_text(TASK, encoding="utf-8")
    argv = ["run", str(task_file), "--session", str(session), "--root", str(checkout), "--no-steps"]
    assert main(argv) == 0
    assert "serving" in capsys.readouterr().out
    assert main(["call", str(session), "quit"]) == 0  # still answering; ends the fake


def test_a_failed_run_exits_1_and_says_why(
    checkout: Path,
    session: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(runner, "launch_command", launch())
    task_file = tmp_path / "fake_task.toml"
    task_file.write_text(TASK.replace('studio/save" }', 'studio/gone" }'), encoding="utf-8")
    argv = ["run", str(task_file), "--session", str(session), "--root", str(checkout)]
    assert main(argv) == 1
    assert "failed: step 1 click: not_found" in capsys.readouterr().out


def test_run_refuses_an_unsound_task_and_a_failed_start(
    checkout: Path, session: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_file = tmp_path / "fake_task.toml"
    task_file.write_text(TASK.replace("[[step]]", "[[step]]\nbogus = 1\n"), encoding="utf-8")
    assert main(["run", str(task_file), "--session", str(session)]) == 2
    task_file.write_text(TASK.replace('"--workspace", "map"', '"--x"'), encoding="utf-8")
    (checkout / "data" / "in.txt").unlink()
    argv = ["run", str(task_file), "--session", str(session), "--root", str(checkout)]
    assert main(argv) == 2
    assert "no file data/in.txt" in capsys.readouterr().err


def test_check_reads_files_and_says_every_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app = tmp_path / "app"
    (app / "tasks").mkdir(parents=True)
    (app / "tests" / "ui" / "golden").mkdir(parents=True)
    (app / "tests" / "ui" / "golden" / "names.txt").write_text("studio/save\n", encoding="utf-8")
    good = app / "tasks" / "good.toml"
    good.write_text(TASK.replace("fake_task", "good"), encoding="utf-8")
    bad = app / "tasks" / "bad.toml"
    bad.write_text(TASK.replace('studio/save" }', 'studio/nope" }'), encoding="utf-8")
    broken = app / "tasks" / "broken.toml"
    broken.write_text("schema = 3\n", encoding="utf-8")
    assert main(["check", str(good)]) == 0
    assert "ok (1 steps)" in capsys.readouterr().out
    assert main(["check", str(good), str(bad), str(broken)]) == 1
    err = capsys.readouterr().err
    assert "studio/nope" in err and "schema must be 1" in err
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    free = elsewhere / "free.toml"
    free.write_text(TASK.replace("fake_task", "free"), encoding="utf-8")
    assert main(["check", str(free)]) == 0
    assert "paths unchecked" in capsys.readouterr().out


def test_stop_terminates_an_app_that_does_not_quit(
    session: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.mkdir(parents=True)
    monkeypatch.setattr(runner, "STOP_TIMEOUT", 0.5)
    process = subprocess.Popen([sys.executable, str(FAKE), str(session), "--hang"])
    runner.Run(process, session).stop()
    assert process.poll() == -signal.SIGTERM


HELPER = Path(__file__).parent / "fake_helper.py"


def served(task: Task, *flags: str) -> Task:
    command = f"{sys.executable} {HELPER} {' '.join(flags)}"
    return dataclasses.replace(
        task,
        game=Game(serve=(command,)),
        start=Start(("--port", "{port}")),
        success=(Success(command="test {port} = 4242"),),
    )


def test_a_serve_helper_feeds_the_port_and_ends_with_the_app(
    checkout: Path, session: Path, task: Task
) -> None:
    task = served(task)
    run = runner.start(task, session, root=checkout, launch=launch(), ready_timeout=20)
    try:
        assert run.port == 4242 and run.helper is not None
        assert (session / "args.txt").read_text(encoding="utf-8") == "--port 4242"
        outcome = runner.replay(task, session, root=checkout, port=run.port)
    finally:
        run.stop()
    assert outcome.ok and run.helper.poll() == 0


def test_a_serve_helper_that_prints_no_port_is_refused(
    checkout: Path, session: Path, task: Task, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "SERVE_TIMEOUT", 0.5)
    with pytest.raises(runner.RunError, match="printed no port"):
        runner.start(served(task, "--silent"), session, root=checkout, launch=launch())


def test_the_helper_is_ended_when_the_app_fails_to_start(
    checkout: Path, session: Path, task: Task
) -> None:
    with pytest.raises(runner.RunError, match="exited 3"):
        runner.start(
            served(task), session, root=checkout, launch=launch("--crash"), ready_timeout=20
        )
