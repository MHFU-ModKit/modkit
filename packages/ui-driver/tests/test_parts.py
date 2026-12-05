# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The parts every backend shares: changed diff, node condition, find filter, queued wait."""

import threading
from concurrent.futures import Future
from typing import Any

import pytest
from ui_driver.parts import CHANGED_LIMIT, await_call, changed_events, fits, node_holds
from ui_driver.protocol import DriverError
from ui_driver.server import Gone


def test_changed_lists_the_differing_keys_sorted():
    before = {"b": 1, "a": 1, "gone": 1, "same": 1}
    now = {"b": 2, "a": 1, "new": 1, "same": 1}
    assert changed_events(before, now) == {"changed": ["b", "gone", "new"]}


def test_changed_is_cut_and_counted():
    now = {f"k{number:03}": 1 for number in range(CHANGED_LIMIT + 5)}
    got = changed_events({}, now)
    assert len(got["changed"]) == CHANGED_LIMIT and got["changed_count"] == CHANGED_LIMIT + 5
    assert changed_events(now, now) == {"changed": []}


def read(target: Any) -> dict[str, Any]:
    if target == "gone":
        raise DriverError("not_found", "no")
    if target == "bad":
        raise DriverError("hidden", "no")
    return {"enabled": True, "text": "Save"}


def test_node_holds():
    assert node_holds({"target": "x", "state": {"enabled": True, "text": "Save"}}, read)
    assert not node_holds({"target": "x", "state": {"enabled": False}}, read)
    assert node_holds({"target": "x", "state": {"exists": True}}, read)
    assert node_holds({"target": "x"}, read)


def test_a_missing_node_holds_for_exists_false_only():
    assert node_holds({"target": "gone", "state": {"exists": False}}, read)
    assert not node_holds({"target": "gone", "state": {"exists": True}}, read)
    with pytest.raises(DriverError) as error:
        node_holds({"target": "bad"}, read)
    assert error.value.code == "hidden"


@pytest.mark.parametrize(
    "condition", [{"state": {}}, {"target": "x", "extra": 1}, {"target": "x", "state": 3}]
)
def test_a_malformed_condition_is_bad_params(condition):
    with pytest.raises(DriverError) as error:
        node_holds(condition, read)
    assert error.value.code == "bad_params"


def test_fits():
    assert fits("button", "ok", {})
    assert fits("button", "ok", {"role": "button", "name": "ok", "text": "ignored"})
    assert not fits("button", "ok", {"role": "field"})
    assert not fits("button", "ok", {"name": "no"})


def test_await_call_returns_the_result_or_error():
    done: Future[int] = Future()
    done.set_result(4)
    assert await_call(done, 1.0, threading.Event(), "busy") == 4
    failed: Future[int] = Future()
    failed.set_exception(ZeroDivisionError())
    with pytest.raises(ZeroDivisionError):
        await_call(failed, 1.0, threading.Event(), "busy")


def test_await_call_times_out_and_cancels():
    waiting: Future[int] = Future()
    with pytest.raises(DriverError, match="did not answer in 0.1 s: it is busy") as error:
        await_call(waiting, 0.1, threading.Event(), "it is busy")
    assert error.value.code == "timeout" and waiting.cancelled()


def test_await_call_is_gone_when_the_app_closed_or_dropped_it():
    gone = threading.Event()
    gone.set()
    with pytest.raises(Gone):
        await_call(Future(), 5.0, gone, "busy")
    dropped: Future[int] = Future()
    dropped.cancel()
    with pytest.raises(Gone):
        await_call(dropped, 5.0, threading.Event(), "busy")
