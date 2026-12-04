# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

from mhfu_port.cli import main

HERE = Path(__file__).parent
CARD = HERE / "corpus" / "scorecard.json"


def test_show_prints_the_markdown(capsys):
    assert main(["scorecard", "show", str(CARD)]) == 0
    assert capsys.readouterr().out == (HERE / "golden" / "scorecard.md").read_text(encoding="utf-8")


def test_check_accepts_valid_cards(capsys):
    other = HERE / "corpus" / "scorecard_incomplete.json"
    assert main(["scorecard", "check", str(CARD), str(other)]) == 0
    assert capsys.readouterr().out == f"ok {CARD}\nok {other}\n"


def test_check_reports_every_bad_card(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert main(["scorecard", "check", str(CARD), str(bad), str(tmp_path / "missing.json")]) == 1
    captured = capsys.readouterr()
    assert f"ok {CARD}" in captured.out
    assert "bad.json:" in captured.err and "missing.json" in captured.err


def test_show_of_a_bad_card_is_an_error_line(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert main(["scorecard", "show", str(bad)]) == 1
    assert "mhfu-port scorecard:" in capsys.readouterr().err
