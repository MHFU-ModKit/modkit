# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_port.rating.markdown import markdown
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.testing import Synthetic
from mhfu_studio import cli
from mhfu_studio.monster import commands
from mhfu_studio.rating import rate


def parse(*argv: str):
    return cli.parser().parse_args(["port", "rate", "ports/z.toml", *argv])


def test_the_defaults_are_every_part_on_lanes_4_and_5():
    args = parse()
    assert (args.parts, args.lanes, args.runs, args.max_runs) == (
        ("static", "render", "live"),
        (4, 5),
        5,
        9,
    )
    assert args.out is None and args.against is None and not args.partial


def test_the_flags_are_read():
    args = parse("--parts", "static,live", "--lanes", "2", "--runs", "7", "--partial", "--out", "x")
    assert (args.parts, args.lanes, args.runs, args.partial, args.out) == (
        ("static", "live"),
        (2,),
        7,
        True,
        Path("x"),
    )


def test_a_part_that_is_none_is_refused(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit):
        parse("--parts", "static,sheets")
    assert "parts are static, render, live" in capsys.readouterr().err


def test_a_rating_prints_the_card_and_returns_its_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
):
    card = Synthetic(default_rubric()).card()
    seen = {}

    def fake(manifest: Path, options: rate.Options, games: object) -> rate.Outcome:
        seen["options"] = options
        return rate.Outcome(card, tmp_path, 1, ["live: another PRX"])

    monkeypatch.setattr(rate, "rate", fake)
    monkeypatch.setattr(commands, "_games", lambda args: "games")
    assert cli.main(["port", "rate", "ports/z.toml", "--lanes", "2", "--partial"]) == 1
    out = capsys.readouterr().out
    assert out.startswith(markdown(card)) and "not compared: live: another PRX" in out
    assert f"card: {tmp_path / rate.CARD}" in out
    options = seen["options"]
    assert (options.lanes, options.partial, options.out) == ((2,), True, rate.DEFAULT_OUT)


def test_a_failure_to_rate_is_exit_3_with_the_reason_on_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def broken(*args: object) -> rate.Outcome:
        raise RuntimeError("the lane is gone")

    monkeypatch.setattr(rate, "rate", broken)
    monkeypatch.setattr(commands, "_games", lambda args: "games")
    assert cli.main(["port", "rate", "ports/z.toml"]) == 3
    assert "RuntimeError: the lane is gone" in capsys.readouterr().err
