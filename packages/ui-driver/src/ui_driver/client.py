# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The client: requests by method and parameters, over a session's socket or in memory."""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ui_driver.protocol import Reply, decode, encode, reply_of, request
from ui_driver.transport import Session, connect

READY_TIMEOUT = 60.0
"""Seconds `Client.session` waits for an app to write `ready.json`."""


class Client:
    """Sends one request at a time through `send` (a line in, a line out)."""

    def __init__(self, send: Callable[[str], str], close: Callable[[], None] | None = None) -> None:
        self._send = send
        self._close = close
        self._ids = itertools.count(1)

    @classmethod
    def session(
        cls, root: Path, timeout: float = READY_TIMEOUT, reply_timeout: float | None = None
    ) -> Client:
        """Connected to the app serving session directory `root`, once it is ready."""
        session = Session(root)
        end = time.monotonic() + timeout
        while (ready := session.read_ready()) is None:
            if time.monotonic() >= end:
                raise TimeoutError(f"no app serves {root} ({session.ready.name} is missing)")
            time.sleep(0.05)
        return cls.unix(Path(str(ready.get("socket", session.socket))), reply_timeout)

    @classmethod
    def unix(cls, path: Path, reply_timeout: float | None = None) -> Client:
        """Connected to the socket at `path`."""
        connection = connect(path, reply_timeout)
        reader = connection.makefile("r", encoding="utf-8", newline="\n")

        def send(line: str) -> str:
            connection.sendall(line.encode("utf-8") + b"\n")
            got = reader.readline()
            if not got:
                raise ConnectionError("the app closed the connection")
            return got

        def close() -> None:
            reader.close()
            connection.close()

        return cls(send, close)

    def raw(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """The reply message, error replies included."""
        line = encode(request(next(self._ids), method, params))
        try:
            got = self._send(line)
        except OSError as error:
            raise ConnectionError(f"{method}: {error}") from error
        return decode(got)

    def call(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> Reply:
        """The reply to `method` with `params` and `more`; an error reply raises
        `protocol.DriverError`."""
        return reply_of(self.raw(method, {**(params or {}), **more}))

    def close(self) -> None:
        """Closes the connection; the app goes on serving the next client."""
        if self._close is not None:
            self._close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
