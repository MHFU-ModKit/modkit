# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu.cli import main
from mhfu.scenario import verdict
from mhfu_live.cli import scenario as cli
from mhfu_live.scenario import cache, run, suite
from ppsspp_debug import CACHE_ENV, Lane

GOOD = """
schema = 1
name = "cli"
[build]
prx = "none"
[start]
quest = "Giadrome"
rank = 1
[[expect]]
name = "clock"
always = "t >= 0.0"
"""


@pytest.fixture
def files(tmp_path, no_launcher_env, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.setattr(cli, "Lane", lambda number: Lane(number, tmp_path / "lanes"))
    (tmp_path / "good.toml").write_text(GOOD)
    (tmp_path / "bad.toml").write_text(GOOD.replace("rank = 1", "rank = 99"))
    (tmp_path / "broken.toml").write_text("schema = 7")
    return tmp_path


def test_check_passes_good_files_and_names_the_bad(files, capsys):
    assert main(["scenario", "check", str(files / "good.toml"), "--root", str(files)]) == 0
    code = main(
        [
            "scenario",
            "check",
            str(files / "bad.toml"),
            str(files / "broken.toml"),
            "--root",
            str(files),
        ]
    )
    assert code == 1
    error = capsys.readouterr().err
    assert "bad.toml: start.rank 99" in error and "broken.toml" in error


def test_check_names_the_tiers(files, capsys):
    (files / "sim.toml").write_text(GOOD.replace('prx = "none"', 'prx = "checkout"'))
    paths = [str(files / "good.toml"), str(files / "sim.toml")]
    assert main(["scenario", "check", *paths, "--root", str(files)]) == 0
    out = capsys.readouterr().out
    assert "good.toml: tier B; not in the simulator: build.prx" in out
    assert "sim.toml: tiers A and B" in out


class Ran:
    def __init__(self, files, monkeypatch, verdict_name="pass"):
        self.calls = []
        self.exit_code = {"pass": 0, "fail": 1}[verdict_name]
        monkeypatch.setattr(run, "run_file", self)
        self.files = files

    def __call__(self, path, **kwargs):
        self.calls.append((path, kwargs))
        out = kwargs["out"]
        out.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(
            scenario=SimpleNamespace(name="cli"),
            verdict="pass" if not self.exit_code else "fail",
            start=SimpleNamespace(mode="state"),
            guards=[SimpleNamespace(guard="G3", reason="stood still")],
            checks=[verdict.CheckResult("always", "always", "pass", verdict.Evidence())],
            exit_code=self.exit_code,
        )


def test_run_takes_the_lane_and_passes_the_options_on(files, monkeypatch, capsys):
    ran = Ran(files, monkeypatch)
    code = main(
        [
            "scenario",
            "run",
            str(files / "good.toml"),
            "--lane",
            "2",
            "--out",
            str(files / "out"),
            "--cold",
            "--repeat",
            "3",
            "--seed",
            "9",
            "--port",
            "ports/zinogre.toml",
        ]
    )
    assert code == 0
    [(path, kwargs)] = ran.calls
    assert (kwargs["lane"], kwargs["cold"], kwargs["repeat"], kwargs["seed"]) == (2, True, 3, 9)
    assert kwargs["port"] == Path("ports/zinogre.toml")
    assert kwargs["launcher"].lane == 2
    text = capsys.readouterr().out
    assert "cli: pass (state start)" in text and "G3: stood still" in text and "result:" in text


def test_the_exit_code_is_the_verdicts(files, monkeypatch):
    Ran(files, monkeypatch, "fail")
    assert main(["scenario", "run", str(files / "good.toml"), "--out", str(files / "o")]) == 1


def test_a_busy_lane_is_refused(files, monkeypatch, capsys):
    ran = Ran(files, monkeypatch)
    with Lane(2, files / "lanes").lock():
        code = main(["scenario", "run", str(files / "good.toml"), "--lane", "2"])
    assert code == cli.ERROR_EXIT and ran.calls == []
    assert "lane 2 is in use" in capsys.readouterr().err


def test_a_refused_file_is_an_error_not_a_traceback(files, capsys):
    code = main(["scenario", "run", str(files / "bad.toml"), "--out", str(files / "o")])
    assert code == cli.ERROR_EXIT and "start.rank" in capsys.readouterr().err


def test_default_out_is_under_the_cache(files):
    out = cli.default_out("runs", "good")
    assert out.parts[-3:-1] == ("runs", "good")


class Suite:
    def __init__(self, monkeypatch, outcome="pass", error=None):
        self.calls = []
        self.outcome, self.error = outcome, error
        monkeypatch.setattr(suite, "run_suite", self)

    def __call__(self, name, **kwargs):
        self.calls.append({"name": name, **kwargs})
        if self.error is not None:
            raise self.error
        return suite.Summary(name, [suite.Outcome("alpha", 4, self.outcome, 1, 1.0)])


def test_suite_runs_on_the_lanes_and_exits_with_its_code(files, monkeypatch, capsys):
    ran = Suite(monkeypatch, "fail")
    code = main(["scenario", "suite", "smoke", "--lanes", "4,5", "--out", str(files / "o")])
    assert code == 1 and ran.calls[0]["lanes"] == [4, 5]
    assert not ran.calls[0]["launcher"].docker
    assert "smoke: 0 of 1 passed" in capsys.readouterr().out


def test_suite_on_docker_runs_in_no_lane(files, monkeypatch):
    ran = Suite(monkeypatch)
    assert main(["scenario", "suite", "full", "--docker", "--out", str(files / "o")]) == 0
    assert ran.calls[0]["lanes"] == [None] and ran.calls[0]["launcher"].docker


def test_a_busy_suite_is_an_error(files, monkeypatch, capsys):
    Suite(monkeypatch, error=suite.SuiteBusy("lane 4 is in use"))
    assert main(["scenario", "suite", "smoke", "--out", str(files / "o")]) == cli.ERROR_EXIT
    assert "lane 4 is in use" in capsys.readouterr().err


def test_lanes_are_numbers(files):
    with pytest.raises(SystemExit):
        main(["scenario", "suite", "smoke", "--lanes", "4,x"])


def test_states_lists_and_prunes(files, monkeypatch, capsys):
    directory = cache.state_dir(
        cli.launcher(SimpleNamespace(docker=None, container=None, lane=None))
    )
    directory.mkdir(parents=True)
    for name in ("a" * 20, "b" * 20):
        cache.state_path(directory, name).write_bytes(bytes(600))
        cache.write_sidecar(directory, cache.Sidecar(name, "cli", None, "alive"))
    assert main(["scenario", "states", "--list"]) == 0
    assert capsys.readouterr().out.count("cli framework alive") == 2
    monkeypatch.setattr(cache, "CAP_BYTES", 900)
    assert main(["scenario", "states", "--prune"]) == 0
    assert capsys.readouterr().out.count("pruned") == 1 and len(cache.entries(directory)) == 1


def test_start_takes_a_lane_and_leaves_it_up(files, monkeypatch, capsys):
    calls = []

    def started(path, **kwargs):
        calls.append((path, kwargs))
        return SimpleNamespace(mode="cold", ready_seconds=61.0)

    monkeypatch.setattr(run, "start_file", started)
    argv = ["scenario", "start", str(files / "good.toml"), "--lane", "3", "--cold"]
    assert main([*argv, "--port", "ports/zinogre.toml"]) == 0
    [(path, kwargs)] = calls
    assert (kwargs["lane"], kwargs["cold"], kwargs["port"]) == (3, True, Path("ports/zinogre.toml"))
    assert kwargs["launcher"].lane == 3
    assert "good: lane 3 up (cold start, 61 s)" in capsys.readouterr().out


def test_start_without_a_lane_or_on_a_busy_one_is_an_error(files, monkeypatch, capsys):
    monkeypatch.setattr(run, "start_file", lambda *args, **kwargs: pytest.fail("started"))
    assert main(["scenario", "start", str(files / "good.toml")]) == cli.ERROR_EXIT
    assert "--lane N" in capsys.readouterr().err
    with Lane(3, files / "lanes").lock():
        assert (
            main(["scenario", "start", str(files / "good.toml"), "--lane", "3"]) == cli.ERROR_EXIT
        )
    assert "lane 3 is in use" in capsys.readouterr().err


def test_start_says_a_refused_file(files, capsys):
    assert main(["scenario", "start", str(files / "bad.toml"), "--lane", "3"]) == cli.ERROR_EXIT
    assert "start.rank" in capsys.readouterr().err
