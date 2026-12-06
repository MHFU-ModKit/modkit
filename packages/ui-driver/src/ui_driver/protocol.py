# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The wire: JSON lines in the JSON-RPC 2.0 shape, the methods, the error codes, the transcript.

One request line, one reply line. A reply carries `result` or `error` (`code`, `message`,
`data`); an action's reply also carries `idle` and `events` beside `result`. A new method or
field keeps `PROTOCOL`; a removal or rename bumps it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

PROTOCOL: Final = 1
JSONRPC: Final = "2.0"

ERRORS: Final = (
    "not_found",
    "ambiguous",
    "hidden",
    "disabled",
    "not_interactive",
    "blocked_by_modal",
    "bad_params",
    "timeout",
    "protocol",
    "unsupported",
    "internal",
)
"""Every error code a reply can carry; `internal` is a fault of the driver itself."""

TIMEOUT: Final = 10.0
"""Seconds an action waits for the app to settle, unless its `timeout` says otherwise."""


@dataclass(frozen=True)
class Method:
    """A method: what it does, its parameters, and whether it is an action (input, then a
    wait for idle)."""

    about: str
    params: tuple[str, ...]
    action: bool = False


def _method(about: str, *params: str, action: bool = False) -> Method:
    return Method(about, params, action)


METHODS: Final[Mapping[str, Method]] = {
    "hello": _method("the handshake: app, version, platform, methods", "protocol"),
    "state": _method("workspace, document, status message, hint, next steps, busy"),
    "tree": _method(
        "the nodes on screen (hidden ones too with all); `control` marks what needs a name",
        "root",
        "depth",
        "all",
    ),
    "find": _method(
        "controls whose text or name holds `text`", "text", "role", "name", "within", "all"
    ),
    "items": _method(
        "rows of a list, table, tree, combo, tab bar, canvas or menu (a menu's rows carry the "
        "`target` that clicks them)",
        "target",
        "start",
        "count",
    ),
    "click": _method(
        "a click on a control, an item of it, or a point `at` in it",
        "target",
        "item",
        "button",
        "modifiers",
        "at",
        "double",
        "timeout",
        action=True,
    ),
    "type": _method(
        "text into a field; `replace` selects all first",
        "target",
        "text",
        "replace",
        "submit",
        "timeout",
        action=True,
    ),
    "key": _method(
        'keys like "Ctrl+Z" to the target or the focused control',
        "target",
        "keys",
        "timeout",
        action=True,
    ),
    "select": _method(
        "a combo's item, a view's row or a tab",
        "target",
        "item",
        "modifiers",
        "timeout",
        action=True,
    ),
    "drag": _method(
        "press, moves, release from a point or item to another",
        "target",
        "from",
        "to",
        "button",
        "modifiers",
        "steps",
        "timeout",
        action=True,
    ),
    "scroll": _method(
        "a wheel turn; `delta` in eighths of a degree",
        "target",
        "delta",
        "at",
        "timeout",
        action=True,
    ),
    "shot": _method('a PNG of a control, "window" or "screen"; its path', "target"),
    "wait": _method('until "idle", "change" or {"target": T, "state": {...}}', "for", "timeout"),
    "reset": _method("a fresh window, as at start", "args", "timeout", action=True),
    "quit": _method("closes the app; unsaved edits ask first", "timeout", action=True),
}
"""Protocol 1's methods; an app serves the subset its `hello` lists."""

LOOKUPS: Final = frozenset({"state", "tree", "find", "items", "shot"})
"""Methods that read and change nothing."""


class DriverError(Exception):
    """An error reply: `code` is one of `ERRORS`."""

    def __init__(self, code: str, message: str, data: Any = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data

    def payload(self) -> dict[str, Any]:
        """The reply's `error` member."""
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            out["data"] = self.data
        return out


def request(
    ident: int | str, method: str, params: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """A request message."""
    return {"jsonrpc": JSONRPC, "id": ident, "method": method, "params": dict(params or {})}


def encode(message: Mapping[str, Any]) -> str:
    """`message` as one line, without the newline."""
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False)


def decode(line: str) -> dict[str, Any]:
    """One line as a message object; `protocol` when it is not one."""
    try:
        message = json.loads(line)
    except json.JSONDecodeError as error:
        raise DriverError("protocol", f"not JSON: {error}") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != JSONRPC:
        raise DriverError("protocol", f'not a JSON-RPC {JSONRPC} message (needs "jsonrpc")')
    return message


def check_request(message: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The method and parameters of a request, refused with `unsupported` (no such method) or
    `bad_params` (a parameter the method does not take)."""
    method = message.get("method")
    if not isinstance(method, str):
        raise DriverError("protocol", 'a request needs a "method" string')
    params = message.get("params", {})
    if not isinstance(params, dict):
        raise DriverError("bad_params", "params must be an object")
    known = METHODS.get(method)
    if known is None:
        raise DriverError("unsupported", f"no method {method!r}", sorted(METHODS))
    unknown = sorted(set(params) - set(known.params))
    if unknown:
        raise DriverError("bad_params", f"{method} takes no {', '.join(unknown)}", known.params)
    return method, params


def events_in(message: Mapping[str, Any]) -> Mapping[str, Any]:
    """The events a reply message carries: an action's beside its `result`, a `wait`'s inside it;
    empty when there are none."""
    nested = message.get("result")
    found = message.get("events") or (nested.get("events") if isinstance(nested, dict) else None)
    return found if isinstance(found, dict) else {}


@dataclass(frozen=True)
class Reply:
    """A reply as the client sees it: `result`, and for an action `idle` and `events`."""

    result: Any
    idle: Mapping[str, Any] | None = None
    events: Mapping[str, Any] | None = None

    @property
    def shown(self) -> Mapping[str, Any]:
        """The events of the call, wherever the reply carries them."""
        return events_in({"result": self.result, "events": self.events})


def reply_of(message: Mapping[str, Any]) -> Reply:
    """`message`'s result; raises its error as a `DriverError`."""
    error = message.get("error")
    if isinstance(error, dict):
        raise DriverError(
            str(error.get("code", "internal")), str(error.get("message", "")), error.get("data")
        )
    if "result" not in message:
        raise DriverError("protocol", 'a reply needs "result" or "error"')
    return Reply(message["result"], message.get("idle"), message.get("events"))


# ---- transcript -------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Entry:
    """One transcript line: a request or a reply, and when (Unix seconds)."""

    at: float
    request: dict[str, Any] | None = None
    reply: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def line(self) -> str:
        """The entry as a transcript line, without the newline."""
        body: dict[str, Any] = {"at": round(self.at, 3)}
        if self.request is not None:
            body["request"] = self.request
        if self.reply is not None:
            body["reply"] = self.reply
        return encode({**body, **self.extra})


def entry_of(line: str) -> Entry:
    """A transcript line read back; ValueError when it is not one."""
    try:
        body = json.loads(line)
    except json.JSONDecodeError as error:
        raise ValueError(f"not JSON: {error}") from None
    if not isinstance(body, dict) or not isinstance(body.get("at"), int | float):
        raise ValueError('an entry is an object with a number "at"')
    request_message, reply_message = body.pop("request", None), body.pop("reply", None)
    if (request_message is None) == (reply_message is None):
        raise ValueError('an entry holds exactly one of "request" and "reply"')
    for message in (request_message, reply_message):
        if message is not None and (
            not isinstance(message, dict) or message.get("jsonrpc") != JSONRPC
        ):
            raise ValueError(f"not a JSON-RPC {JSONRPC} message: {message!r}")
    at = float(body.pop("at"))
    return Entry(at, request_message, reply_message, body)


def load_transcript(path: Path | str) -> list[Entry]:
    """A session's `transcript.jsonl`; ValueError names the first bad line."""
    entries = []
    text = Path(path).read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(entry_of(line))
        except ValueError as error:
            raise ValueError(f"{path}:{number}: {error}") from None
    return entries
