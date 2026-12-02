# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim import cli


def run(tmp_path: Path, code: str, *options: str) -> int:
    path = tmp_path / "cli_mod.lua"
    path.write_text(code, encoding="utf-8")
    return cli.main(["run", str(path), *options])


def test_run_prints_the_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = 'mhfu.log("ready")\nfunction mhfu_tick() mhfu.log("tick") end'
    assert run(tmp_path, code, "--seconds", "1") == 0
    assert capsys.readouterr().out.splitlines() == ["ready", "tick", "tick"]
    assert run(tmp_path, code, "--screen", "title") == 0
    assert capsys.readouterr().out.splitlines() == ["--- held until ms0 was safe ---", "ready"]


def test_run_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "x = = 1") == 1
    assert "compile FAILED" in capsys.readouterr().out
    assert run(tmp_path, 'mhfu.log("a"); mhfu.read_u8(1, 2)') == 1
    printed = capsys.readouterr()
    assert (printed.out, printed.err) == (
        "a\n",
        "mhfu-sim: SimError: mhfu.read_u8 takes 1 argument(s), not 2\n",
    )
