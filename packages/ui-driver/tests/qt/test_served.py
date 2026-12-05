# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The served driver: the client on another thread, modals as nodes it answers."""

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ui_driver import server
from ui_driver.client import Client
from ui_driver.protocol import DriverError, encode, request
from ui_driver.qt.serve import Driven, serve
from ui_driver.qt.testing import Plain, off_thread
from ui_driver.transport import Session


@pytest.fixture
def driven(plain: Plain, short_dir: Path) -> Iterator[Driven]:
    served = Driven(plain, Session(short_dir).create())
    yield served
    served.close()


def test_a_modal_is_a_node_to_answer(driven: Driven, plain: Plain) -> None:
    client = Client(driven.handle)

    def script() -> Any:
        asked = client.call("click", target="plain/panel/ask")
        modal = asked.events["modal"]
        with pytest.raises(DriverError) as blocked:
            client.call("click", target="plain/panel/apply")
        buttons = client.call("find", within=modal, role="button").result
        answered = client.call("click", target={"within": modal, "role": "button", "text": "Yes"})
        return asked, blocked.value.code, buttons, answered

    asked, blocked, buttons, answered = off_thread(script)
    assert asked.idle["ok"] and asked.events["modal"] is not None
    assert blocked == "blocked_by_modal" and {"Yes", "No"} <= {node["text"] for node in buttons}
    assert answered.events["modal"] is None and plain.window.answers == ["yes"]


def test_a_slow_job_is_named_while_it_runs(driven: Driven) -> None:
    client = Client(driven.handle)

    def script() -> Any:
        started = client.call("click", target="plain/panel/slow", timeout=0.05)
        busy = client.call("state").result["busy"]
        return started, busy, client.call("wait").result

    started, busy, waited = off_thread(script)
    assert not started.idle["ok"] and started.idle["busy"] == ["slow job"]
    assert busy == ["slow job"] and waited["idle"]["ok"]


def click_while_blocked(driven: Driven, qtbot: Any) -> dict[str, Any]:
    """A click with timeout 0.1 while the GUI thread runs no loop for 0.5 s; its reply."""
    client = Client(driven.handle)
    box: dict[str, Any] = {}

    def body() -> None:
        box["reply"] = client.raw("click", {"target": "plain/panel/apply", "timeout": 0.1})

    thread = threading.Thread(target=body)
    thread.start()
    time.sleep(0.5)
    qtbot.waitUntil(lambda: "reply" in box, timeout=5000)
    thread.join(5.0)
    return box["reply"]


def test_a_briefly_busy_gui_thread_answers_late(qtbot: Any, driven: Driven) -> None:
    reply = click_while_blocked(driven, qtbot)
    assert "error" not in reply and reply["idle"]["ok"]


def test_a_gui_thread_busy_past_the_answer_limit_times_out(
    qtbot: Any, driven: Driven, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "TIMEOUT", 0.2)
    assert click_while_blocked(driven, qtbot)["error"]["code"] == "timeout"


def test_on_the_gui_thread_it_answers_in_place(driven: Driven) -> None:
    line = driven.handle(encode(request(1, "click", {"target": "plain/panel/later"})))
    assert '"ok":true' in line


def test_a_request_from_the_client_thread_is_quick(driven: Driven) -> None:
    def script() -> float:
        client, start = Client(driven.handle), time.monotonic()
        for _ in range(20):
            client.call("state")
        return time.monotonic() - start

    assert off_thread(script) < 1.0  # ~5 ms; polling the loop with qWait took 2.4 s


def test_a_client_past_its_time_is_an_error() -> None:
    with pytest.raises(TimeoutError, match="still runs"):
        off_thread(lambda: time.sleep(1.0), timeout=0.1)


def test_a_stopped_app_is_gone(driven: Driven) -> None:
    driven.pump.stop()
    reply = off_thread(lambda: Client(driven.handle).raw("state"))
    assert reply["error"] == {"code": "internal", "message": "the app closed"}


def test_serve_on_a_socket(plain: Plain, short_dir: Path) -> None:
    driven, served = serve(plain, short_dir, "plain")
    try:

        def script() -> Any:
            with Client.session(short_dir, timeout=5.0, reply_timeout=10.0) as client:
                return client.call("hello").result

        assert off_thread(script)["app"] == "plain"
        assert (short_dir / "ready.json").is_file()
    finally:
        served.close()
        driven.close()
    entries = (short_dir / "transcript.jsonl").read_text().splitlines()
    assert len(entries) == 2
