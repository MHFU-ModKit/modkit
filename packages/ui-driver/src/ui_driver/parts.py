# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What every backend does the same way, toolkit-free: the `changed` diff, `wait`'s node
condition, `find`'s role and name filter and the wait for a call queued onto the UI thread."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError, Future, wait
from typing import Any, Final, TypeVar

from ui_driver.protocol import DriverError
from ui_driver.server import Gone

Result = TypeVar("Result")

CHECK: Final = 0.05
"""Seconds between two looks at whether the app closed while a queued call waits."""
CHANGED_LIMIT: Final = 40
"""Paths an action's `changed` lists; `changed_count` says how many there were."""
FIND_LIMIT: Final = 50
"""Nodes `find` returns."""
SHAPE: Final = 'a node state is {"target": T, "state": {...}}'


def changed_events(before: Mapping[str, object], now: Mapping[str, object]) -> dict[str, Any]:
    """The `changed` (and `changed_count`) members of an action's `events`: the keys whose
    value differs between two `shown` maps, sorted, cut at `CHANGED_LIMIT`."""
    keys = sorted(key for key in now.keys() | before.keys() if now.get(key) != before.get(key))
    out: dict[str, Any] = {"changed": keys[:CHANGED_LIMIT]}
    if len(keys) > CHANGED_LIMIT:
        out["changed_count"] = len(keys)
    return out


def node_holds(condition: Mapping[str, Any], read: Callable[[Any], Mapping[str, Any]]) -> bool:
    """Whether `wait`'s node condition {"target": T, "state": {...}} holds. `read(target)` is
    the node's state and `text`, or raises `not_found`, which holds for `exists: False`;
    `bad_params` for a malformed condition."""
    if "target" not in condition or not set(condition) <= {"target", "state"}:
        raise DriverError("bad_params", SHAPE)
    wanted = condition.get("state", {})
    if not isinstance(wanted, dict):
        raise DriverError("bad_params", SHAPE)
    try:
        have = {**read(condition["target"]), "exists": True}
    except DriverError as error:
        if error.code != "not_found":
            raise
        return wanted.get("exists") is False
    return all(have.get(key) == value for key, value in wanted.items())


def fits(role: str | None, name: str | None, params: Mapping[str, Any]) -> bool:
    """Whether a node's role and name are the ones `params` asks for (a missing one asks for
    nothing)."""
    asked = {"role": role, "name": name}
    return all(asked[key] == params[key] for key in asked if params.get(key) is not None)


def await_call(future: Future[Result], timeout: float, gone: threading.Event, busy: str) -> Result:
    """The result of a call queued onto the UI thread, waited for up to `timeout` seconds;
    `Gone` when the app closed first, `timeout` (saying `busy`) when it did not answer."""
    deadline = time.monotonic() + timeout
    while not future.done():
        left = deadline - time.monotonic()
        if gone.is_set() or left <= 0:
            future.cancel()
            if gone.is_set():
                raise Gone()
            raise DriverError("timeout", f"the app did not answer in {timeout:g} s: {busy}")
        wait([future], timeout=min(CHECK, left))
    try:
        return future.result()
    except CancelledError:  # the pump dropped it unrun
        raise Gone() from None
