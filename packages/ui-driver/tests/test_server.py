# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from pathlib import Path
from typing import Any

import pytest
from ui_driver.protocol import ERRORS, PROTOCOL, DriverError, load_transcript, request
from ui_driver.server import Dispatcher, Gone


def reply(dispatcher: Dispatcher, method: str, **params: Any) -> dict[str, Any]:
    return dispatcher.dispatch(request(1, method, params))


def test_hello(dispatcher: Dispatcher) -> None:
    got = reply(dispatcher, "hello", protocol=PROTOCOL)["result"]
    assert got["protocol"] == PROTOCOL and got["app"] == "fake" and got["methods"][0] == "hello"


def test_hello_refuses_another_protocol(dispatcher: Dispatcher) -> None:
    error = reply(dispatcher, "hello", protocol=2)["error"]
    assert error["code"] == "protocol" and error["data"] == PROTOCOL


def test_a_lookup_answers_at_once(dispatcher: Dispatcher, fake: Any) -> None:
    got = reply(dispatcher, "find", text="Save")
    assert got["result"] == {"method": "find", "params": {"text": "Save"}}
    assert "idle" not in got and fake.acted == []


def test_an_action_settles_after_quiet_polls(dispatcher: Dispatcher, fake: Any) -> None:
    fake.busy_polls = 3
    got = reply(dispatcher, "click", target="fake/save")
    assert got["result"] == {"target": "fake/save"}
    assert got["idle"] == {"ok": True, "ms": 80, "busy": []}  # three busy polls, two quiet
    assert got["events"]["errors"] == [] and fake.acted == [("click", {"target": "fake/save"})]


def test_an_action_stops_at_a_modal(dispatcher: Dispatcher, fake: Any) -> None:
    fake.modal = "w9"
    got = reply(dispatcher, "click", target="fake/save")
    assert got["idle"] == {"ok": True, "ms": 0, "busy": []} and got["events"]["modal"] == "w9"


def test_an_action_that_stays_busy_times_out(dispatcher: Dispatcher, fake: Any) -> None:
    fake.busy_polls = -1
    got = reply(dispatcher, "click", target="fake/save", timeout=0.1)
    assert got["idle"]["ok"] is False and got["idle"]["busy"] == ["job"]
    assert got["idle"]["ms"] >= 100


def test_a_short_timeout_still_lets_a_busy_ui_thread_answer(
    dispatcher: Dispatcher, fake: Any, pump: Any
) -> None:
    pump.answer_seconds, fake.busy_polls = 1.0, -1
    got = reply(dispatcher, "click", target="fake/save", timeout=0.1)
    assert got["idle"]["ok"] is False and got["idle"]["busy"] == ["job"]
    assert reply(dispatcher, "wait", timeout=0.1)["error"]["data"]["busy"] == ["job"]


def test_wait_for_idle(dispatcher: Dispatcher, fake: Any) -> None:
    fake.busy_polls = 1
    assert reply(dispatcher, "wait")["result"]["idle"]["ok"]
    fake.busy_polls = -1
    error = reply(dispatcher, "wait", timeout=0.1)["error"]
    assert error["code"] == "timeout" and error["data"]["busy"] == ["job"]


def test_wait_for_a_change(dispatcher: Dispatcher, fake: Any) -> None:
    fake.changed_after = 2
    got = reply(dispatcher, "wait", timeout=1, **{"for": "change"})["result"]
    assert got["ms"] == 200 and got["events"]["changed"] == ["fake/save"]
    fake.changed_after, fake.looks = -1, 0
    assert reply(dispatcher, "wait", timeout=0.3, **{"for": "change"})["error"]["code"] == "timeout"


def test_wait_for_a_node_state(dispatcher: Dispatcher, fake: Any) -> None:
    fake.holds_after = 1
    state = {"target": "fake/save", "state": {"enabled": True}}
    assert reply(dispatcher, "wait", **{"for": state})["result"]["ms"] == 20
    assert reply(dispatcher, "wait", **{"for": {"state": {}}})["error"]["code"] == "bad_params"
    assert reply(dispatcher, "wait", **{"for": "soon"})["error"]["code"] == "bad_params"


@pytest.mark.parametrize("code", ERRORS)
def test_every_error_code_reaches_the_client(dispatcher: Dispatcher, fake: Any, code: str) -> None:
    fake.fault = DriverError(code, f"a {code}", {"code": code})
    error = reply(dispatcher, "click", target="fake/save")["error"]
    assert error == {"code": code, "message": f"a {code}", "data": {"code": code}}


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("not json", "protocol"),
        ('{"jsonrpc": "2.0", "id": 3, "method": "tap"}', "unsupported"),
        ('{"jsonrpc": "2.0", "id": 3, "method": "tree", "params": {"deep": 1}}', "bad_params"),
        ('{"jsonrpc": "2.0", "id": 3, "method": "click", "params": {"timeout": -1}}', "bad_params"),
        (
            '{"jsonrpc": "2.0", "id": 3, "method": "tree", "params": {"root": "nowhere"}}',
            "not_found",
        ),
    ],
)
def test_a_bad_line_is_an_error_reply(dispatcher: Dispatcher, line: str, code: str) -> None:
    got = json.loads(dispatcher.handle(line))
    assert got["error"]["code"] == code and got["id"] == (None if code == "protocol" else 3)


def test_a_method_the_app_does_not_serve(dispatcher: Dispatcher, fake: Any) -> None:
    fake.served = ("tree",)
    assert reply(dispatcher, "drag", target="x")["error"]["code"] == "unsupported"
    assert dispatcher.methods() == ["hello", "tree"]


def test_a_driver_fault_is_internal(dispatcher: Dispatcher, fake: Any) -> None:
    fake.fault = RuntimeError("broken")
    error = reply(dispatcher, "click", target="fake/save")["error"]
    assert error["code"] == "internal" and error["message"] == "RuntimeError: broken"
    assert any("broken" in row for row in error["data"])


def test_a_closed_app_is_internal(dispatcher: Dispatcher, pump: Any) -> None:
    pump.gone = True
    error = reply(dispatcher, "state")["error"]
    assert error == {"code": "internal", "message": "the app closed"}


def test_quit_answers_closed(dispatcher: Dispatcher, fake: Any, pump: Any) -> None:
    def gone(mark: Any) -> Any:
        pump.gone = True
        raise Gone

    fake.settle = gone
    got = reply(dispatcher, "quit")
    assert got["result"] == {"closed": True} and got["idle"]["ok"]


def test_the_transcript_holds_every_line(dispatcher: Dispatcher, tmp_path: Path) -> None:
    reply(dispatcher, "state")
    dispatcher.handle("not json")
    entries = load_transcript(tmp_path / "transcript.jsonl")
    assert [entry.request is not None for entry in entries] == [True, False, True, False]
    assert entries[0].request == request(1, "state")
    assert entries[2].request == {"jsonrpc": "2.0", "id": None, "raw": "not json"}
    assert entries[3].reply is not None and entries[3].reply["error"]["code"] == "protocol"


def test_wait_for_idle_reports_what_failed_meanwhile(dispatcher: Dispatcher, fake: Any) -> None:
    fake.errors = [{"source": "app", "message": "job failed"}]
    got = reply(dispatcher, "wait")["result"]
    assert got["events"]["errors"] == [{"source": "app", "message": "job failed"}]
