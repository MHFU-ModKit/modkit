# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The dispatcher: one request in, one reply out, the wait for idle and the transcript.

It holds no toolkit. A `Backend` does what a method asks on the app's UI thread; a `Pump` gets
there (a queued call from the transport thread, or a direct call on it) and waits between
polls. An action is a mark, the posted input, polls of `Backend.settle` until the app is idle
twice in a row (or a modal or popup came up, or the timeout), then the events since the mark.
"""

from __future__ import annotations

import threading
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

from ui_driver.protocol import (
    JSONRPC,
    METHODS,
    PROTOCOL,
    TIMEOUT,
    DriverError,
    Entry,
    check_request,
    decode,
    encode,
)

Result = TypeVar("Result")

POLL: float = 0.02
"""Seconds between two polls of the app while an action settles."""
QUIET_POLLS = 2
"""Idle polls in a row that count as idle: a 0 ms post seen in one shows in the next."""
CHANGE_POLL = 0.1
"""Seconds between two looks for a change (`wait {for: change}`), which walk the tree."""


def answer_limit(timeout: float) -> float:
    """Seconds the UI thread may take to answer one call of an action or a wait: their `timeout`
    is how long they wait for the app, and a busy UI thread answers late, not never."""
    return max(timeout, TIMEOUT)


@dataclass(frozen=True)
class Settle:
    """The app between polls: idle or not, why not, and a modal or popup new since the mark."""

    idle: bool
    busy: tuple[str, ...] = ()
    modal: str | None = None
    popup: str | None = None


class Backend(Protocol):
    """The app side of the dispatcher; every method runs on the UI thread."""

    def info(self) -> dict[str, Any]:
        """`hello`'s answer beside the protocol: app, version, platform, gl."""

    def methods(self) -> Sequence[str]:
        """The methods this app serves."""

    def query(self, method: str, params: Mapping[str, Any]) -> Any:
        """A lookup's result (`state`, `tree`, `find`, `items`, `shot`)."""

    def act(self, method: str, params: Mapping[str, Any]) -> Any:
        """Checks the target and posts the input; returns the action's result at once."""

    def mark(self) -> Any:
        """What the app shows now, for `events` and `settle` to compare with."""

    def settle(self, mark: Any) -> Settle:
        """Whether the app is idle, else why not."""

    def events(self, mark: Any) -> dict[str, Any]:
        """What happened since `mark`: errors, warnings, modal, popup, message, changed."""

    def holds(self, condition: Mapping[str, Any]) -> bool:
        """Whether a node state `wait` waits for holds now; `bad_params` for one it cannot read."""


class Pump(Protocol):
    """How the dispatcher reaches the UI thread and waits between polls."""

    def run(self, call: Callable[[], Result], timeout: float) -> Result:
        """`call()` on the UI thread, its result here; `timeout` when it does not answer."""

    def pause(self, seconds: float) -> None:
        """Lets the UI thread work for `seconds`."""


class Gone(Exception):
    """The app closed while a call waited for it."""


def number(params: Mapping[str, Any], key: str, default: float) -> float:
    """A non-negative number parameter, else `bad_params`."""
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise DriverError("bad_params", f"{key} must be a number >= 0, not {value!r}")
    return float(value)


class Transcript:
    """Every request and reply, one JSON line each, appended as it happens."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()

    def write(
        self, *, request: dict[str, Any] | None = None, reply: dict[str, Any] | None = None
    ) -> None:
        """Appends a request or a reply line."""
        line = Entry(self.clock(), request, reply).line()
        with self._lock, self.path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")


class Dispatcher:
    """Answers requests from one client at a time."""

    def __init__(
        self,
        backend: Backend,
        pump: Pump,
        transcript: Transcript | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.backend = backend
        self.pump = pump
        self.transcript = transcript
        self.clock = clock
        self._lock = threading.Lock()

    # ---- lines ------------------------------------------------------------------------- #

    def handle(self, line: str) -> str:
        """One request line in, its reply line out (no newline either way)."""
        try:
            message = decode(line)
        except DriverError as error:
            reply = {"jsonrpc": JSONRPC, "id": None, "error": error.payload()}
            if self.transcript is not None:
                self.transcript.write(request={"jsonrpc": JSONRPC, "id": None, "raw": line[:500]})
                self.transcript.write(reply=reply)
            return encode(reply)
        return encode(self.dispatch(message))

    def dispatch(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """One request message in, its reply message out; never raises."""
        with self._lock:
            if self.transcript is not None:
                self.transcript.write(request=dict(message))
            reply = self._reply(message)
            if self.transcript is not None:
                self.transcript.write(reply=reply)
            return reply

    def _reply(self, message: Mapping[str, Any]) -> dict[str, Any]:
        reply: dict[str, Any] = {"jsonrpc": JSONRPC, "id": message.get("id")}
        try:
            method, params = check_request(message)
            if method not in self.methods():
                raise DriverError("unsupported", f"this app does not serve {method}")
            reply.update(self.call(method, params))
        except DriverError as error:
            reply["error"] = error.payload()
        except Gone:
            reply["error"] = DriverError("internal", "the app closed").payload()
        except Exception as error:  # a fault of the driver: said, not fatal to the session
            trace = traceback.format_exc().splitlines()[-6:]
            reply["error"] = DriverError(
                "internal", f"{type(error).__name__}: {error}", trace
            ).payload()
        return reply

    def methods(self) -> list[str]:
        """What the backend serves, `hello` always."""
        return ["hello", *(name for name in self.backend.methods() if name != "hello")]

    # ---- methods ----------------------------------------------------------------------- #

    def call(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        """The reply members (`result`, and for an action `idle` and `events`) of a checked
        request; raises `DriverError`."""
        if method == "hello":
            return {"result": self.hello(params)}
        if method == "wait":
            return {"result": self.wait(params)}
        timeout = number(params, "timeout", TIMEOUT)
        if not METHODS[method].action:
            return {"result": self.pump.run(lambda: self.backend.query(method, params), timeout)}
        backend = self.backend
        limit = answer_limit(timeout)
        mark = self.pump.run(backend.mark, limit)
        result = self.pump.run(lambda: backend.act(method, params), limit)
        try:
            idle = self.settle(mark, timeout)
            events = self.pump.run(lambda: backend.events(mark), limit)
        except Gone:
            if method != "quit":
                raise
            return {"result": {"closed": True}, "idle": {"ok": True, "ms": 0, "busy": []}}
        return {"result": result, "idle": idle, "events": events}

    def hello(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """The handshake: `protocol` must be ours when given."""
        asked = params.get("protocol", PROTOCOL)
        if asked != PROTOCOL:
            raise DriverError(
                "protocol", f"this driver speaks protocol {PROTOCOL}, not {asked!r}", PROTOCOL
            )
        info = self.pump.run(self.backend.info, TIMEOUT)
        return {"protocol": PROTOCOL, **info, "methods": self.methods()}

    def settle(self, mark: Any, timeout: float) -> dict[str, Any]:
        """Polls until the app is idle `QUIET_POLLS` times in a row, a modal or popup came up,
        or `timeout`: `{ok, ms, busy}`."""
        start = self.clock()
        quiet = 0
        while True:
            state = self.pump.run(lambda: self.backend.settle(mark), answer_limit(timeout))
            quiet = quiet + 1 if state.idle else 0
            elapsed = self.clock() - start
            if quiet >= QUIET_POLLS or state.modal or state.popup or elapsed >= timeout:
                done = quiet >= QUIET_POLLS or bool(state.modal or state.popup)
                return {"ok": done, "ms": round(elapsed * 1000), "busy": list(state.busy)}
            self.pump.pause(POLL)

    def wait(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """`for`: "idle", "change" (any event since the call) or a node state
        (`{"target": ..., "state": {...}}`); `timeout` when it does not come. The reply's `events`
        are those of the wait: a job that fails while it waits shows there."""
        timeout = number(params, "timeout", TIMEOUT)
        condition = params.get("for", "idle")
        backend = self.backend
        limit = answer_limit(timeout)
        mark = self.pump.run(backend.mark, limit)
        if condition == "idle":
            idle = self.settle(mark, timeout)
            if not idle["ok"]:
                raise DriverError("timeout", f"not idle after {timeout:g} s", idle)
            return {"idle": idle, "events": self.pump.run(lambda: backend.events(mark), timeout)}
        start = self.clock()
        if condition == "change":
            check: Callable[[], bool] = lambda: _changed(backend.events(mark))  # noqa: E731
            every = CHANGE_POLL
        elif isinstance(condition, dict):
            check, every = (lambda: backend.holds(condition)), POLL
        else:
            raise DriverError("bad_params", 'for is "idle", "change" or a node state object')
        while not self.pump.run(check, limit):
            if self.clock() - start >= timeout:
                raise DriverError("timeout", f"{condition!r} did not come in {timeout:g} s")
            self.pump.pause(every)
        waited = round((self.clock() - start) * 1000)
        return {"ms": waited, "events": self.pump.run(lambda: backend.events(mark), limit)}


def _changed(events: Mapping[str, Any]) -> bool:
    """Something new since the mark; a modal or popup already open does not count."""
    return any(events.get(key) for key in ("errors", "message", "changed"))
