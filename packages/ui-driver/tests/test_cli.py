# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from ui_driver.cli import main
from ui_driver.protocol import METHODS
from ui_driver.server import Dispatcher
from ui_driver.transport import Served, Session


@pytest.fixture
def session(short_dir: Path, dispatcher: Dispatcher) -> Iterator[Path]:
    serving = Served(Session(short_dir).create(), dispatcher.handle).start("fake")
    yield short_dir
    serving.close()


def test_call_prints_the_reply(session: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["call", str(session), "click", '{"target": "fake/save"}']) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["result"] == {"target": "fake/save"} and got["idle"]["ok"]


def test_call_exits_1_on_an_error_reply(session: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["call", str(session), "tree", '{"deep": 1}']) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "bad_params"


@pytest.mark.parametrize("params", ["{", "[1]"])
def test_call_refuses_bad_params(
    session: Path, params: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["call", str(session), "state", params]) == 2
    assert "PARAMS" in capsys.readouterr().err


def test_tree_outline(session: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tree", str(session), "--outline", "--depth", "1", "--all"]) == 0
    assert capsys.readouterr().out == 'fake [window] "Fake"\n  fake/save [button] "Save"\n'
    assert main(["tree", str(session)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["path"] == "fake"


def test_tree_says_an_error(session: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tree", str(session), "--root", "nowhere"]) == 1
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "not_found"


def test_no_app_exits_2(short_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["call", str(short_dir), "state", "--wait", "0.1"]) == 2
    assert "ready.json" in capsys.readouterr().err


def test_help_lists_every_method(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    assert all(f"  {name} {{" in out for name in METHODS)
