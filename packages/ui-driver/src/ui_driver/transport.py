# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The session directory and the Unix socket an app serves the driver on, one client at a time.

A session directory holds `ready.json` (protocol, pid, socket) once the app serves, the socket,
`transcript.jsonl`, `stderr.log`, `settings.ini` and `shots/`. It is private (0700, the socket
0600).
"""

from __future__ import annotations

import json
import os
import socket
import socketserver
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ui_driver.protocol import JSONRPC, PROTOCOL, DriverError, encode

SOCKET_LIMIT: Final = 104
"""Bytes in macOS's `sun_path`, the terminating NUL included (Linux has 108)."""
READY: Final = "ready.json"
SOCKET: Final = "driver.sock"
TRANSCRIPT: Final = "transcript.jsonl"
STDERR: Final = "stderr.log"
SETTINGS: Final = "settings.ini"
SHOTS: Final = "shots"
LINE_LIMIT: Final = 1 << 20
"""Bytes in one request line; a longer one is refused."""
CLOSE_WAIT: Final = 5.0
"""Seconds `Served.close` waits for the reply in flight, then for the serving thread."""


@dataclass(frozen=True)
class Session:
    """A session directory's files."""

    root: Path

    @property
    def ready(self) -> Path:
        return self.root / READY

    @property
    def socket(self) -> Path:
        return self.root / SOCKET

    @property
    def transcript(self) -> Path:
        return self.root / TRANSCRIPT

    @property
    def stderr(self) -> Path:
        return self.root / STDERR

    @property
    def settings(self) -> Path:
        return self.root / SETTINGS

    @property
    def shots(self) -> Path:
        return self.root / SHOTS

    def create(self) -> Session:
        """The directory made private (0700), the socket path checked, a stale socket and
        `ready.json` removed."""
        check_socket_path(self.socket)
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        for stale in (self.socket, self.ready):
            stale.unlink(missing_ok=True)
        return self

    def read_ready(self) -> dict[str, Any] | None:
        """`ready.json` once the app serves, else None."""
        try:
            got = json.loads(self.ready.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return got if isinstance(got, dict) else None


def check_socket_path(path: Path) -> Path:
    """`path`, or ValueError when it is too long for a Unix socket on macOS."""
    size = len(os.fsencode(str(path.absolute())))
    if size + 1 > SOCKET_LIMIT:
        raise ValueError(
            f"the socket path {path} is {size} bytes; a Unix socket takes at most"
            f" {SOCKET_LIMIT - 1}: use a shorter session directory (~/.cache/modkit/agent/NAME)"
        )
    return path


class _Handler(socketserver.StreamRequestHandler):
    """Reads request lines and writes reply lines until the client goes; refuses a second
    client while one is connected."""

    server: _Server

    def setup(self) -> None:
        super().setup()
        with self.server.clients_lock:
            self.server.clients.add(self.connection)

    def finish(self) -> None:
        with self.server.clients_lock:
            self.server.clients.discard(self.connection)
        super().finish()

    def handle(self) -> None:
        server = self.server
        if not server.claim.acquire(blocking=False):
            refused = DriverError("protocol", "another client is connected; one at a time")
            self._send(encode({"jsonrpc": JSONRPC, "id": None, "error": refused.payload()}))
            return
        try:
            while not server.closing.is_set():
                line = self.rfile.readline(LINE_LIMIT + 1)
                if not line:
                    return
                if len(line) > LINE_LIMIT:
                    too_long = DriverError("protocol", f"a line holds at most {LINE_LIMIT} bytes")
                    self._send(
                        encode({"jsonrpc": JSONRPC, "id": None, "error": too_long.payload()})
                    )
                    return
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    with server.answering:
                        self._send(server.answer(text))
        finally:
            server.claim.release()

    def _send(self, line: str) -> None:
        try:
            self.wfile.write(line.encode("utf-8") + b"\n")
            self.wfile.flush()
        except OSError:
            pass  # the client went away; the reply is in the transcript


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = True

    def __init__(self, path: Path, answer: Callable[[str], str]) -> None:
        self.answer = answer
        self.claim = threading.Lock()
        self.closing = threading.Event()
        self.answering = threading.Lock()
        self.clients: set[socket.socket] = set()
        self.clients_lock = threading.Lock()
        super().__init__(str(path), _Handler)

    def drop_clients(self) -> None:
        """Ends every connection, so no handler waits on a line past `close`."""
        with self.clients_lock:
            for client in self.clients:
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # already gone


class Served:
    """The socket of one session, served on a thread of its own until `close`."""

    def __init__(self, session: Session, answer: Callable[[str], str]) -> None:
        self.session = session
        self._server = _Server(session.socket, answer)
        session.socket.chmod(0o600)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="ui-driver", daemon=True
        )

    def start(self, app: str) -> Served:
        """Serves, then writes `ready.json`."""
        self._thread.start()
        ready = {"protocol": PROTOCOL, "pid": os.getpid(), "socket": str(self.session.socket)}
        partial = self.session.ready.with_suffix(".tmp")
        partial.write_text(json.dumps({**ready, "app": app}), encoding="utf-8")
        partial.replace(self.session.ready)  # whole or absent: a client polls for it
        return self

    def close(self) -> None:
        """Stops serving, lets the reply in flight out, ends the connections, removes the
        socket and `ready.json`."""
        server = self._server
        server.closing.set()
        server.shutdown()
        answered = server.answering.acquire(timeout=CLOSE_WAIT)
        try:
            server.drop_clients()
        finally:
            if answered:
                server.answering.release()
        server.server_close()
        self._thread.join(CLOSE_WAIT)
        self.session.socket.unlink(missing_ok=True)
        self.session.ready.unlink(missing_ok=True)


def connect(path: Path, timeout: float | None = None) -> socket.socket:
    """A connected client socket to `path`."""
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        client.connect(str(path))
    except OSError:
        client.close()
        raise
    return client
