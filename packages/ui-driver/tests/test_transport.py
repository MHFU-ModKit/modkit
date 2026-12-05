# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from ui_driver.client import Client
from ui_driver.protocol import JSONRPC, PROTOCOL, DriverError, decode, encode
from ui_driver.server import Dispatcher
from ui_driver.transport import LINE_LIMIT, Served, Session, check_socket_path, connect


@pytest.fixture
def served(short_dir: Path, dispatcher: Dispatcher) -> Iterator[Served]:
    serving = Served(Session(short_dir).create(), dispatcher.handle).start("fake")
    yield serving
    serving.close()


def test_a_session_is_private_and_fresh(short_dir: Path) -> None:
    short_dir.mkdir()
    (short_dir / "ready.json").write_text("{}")
    (short_dir / "driver.sock").write_text("")
    session = Session(short_dir).create()
    assert stat.S_IMODE(short_dir.stat().st_mode) == 0o700
    assert not session.ready.exists() and not session.socket.exists()
    assert session.read_ready() is None


def test_a_long_socket_path_is_refused(tmp_path: Path) -> None:
    deep = tmp_path / ("d" * 120) / "driver.sock"
    with pytest.raises(ValueError, match="shorter session directory"):
        check_socket_path(deep)
    with pytest.raises(ValueError):
        Session(deep.parent).create()


def test_ready_names_the_socket(served: Served) -> None:
    ready = served.session.read_ready()
    assert ready is not None and ready["protocol"] == PROTOCOL and ready["app"] == "fake"
    assert Path(ready["socket"]) == served.session.socket
    assert stat.S_IMODE(served.session.socket.stat().st_mode) == 0o600


def test_a_client_calls(served: Served) -> None:
    with Client.session(served.session.root, timeout=1.0, reply_timeout=5.0) as client:
        assert client.call("hello").result["app"] == "fake"
        with pytest.raises(DriverError, match="unsupported"):
            client.call("tap")


def test_a_second_client_is_refused(served: Served) -> None:
    with Client.unix(served.session.socket, 5.0) as first:
        first.call("state")
        second = connect(served.session.socket, 5.0)
        refused = decode(second.makefile("r").readline())
        assert (
            refused["error"]["code"] == "protocol"
            and "one at a time" in refused["error"]["message"]
        )
        assert second.recv(1) == b""  # and closed
        second.close()
        assert first.call("state").result["method"] == "state"
    with Client.unix(served.session.socket, 5.0) as third:  # free again once the first left
        assert third.call("hello").result["protocol"] == PROTOCOL


def test_a_long_line_is_refused(served: Served) -> None:
    client = connect(served.session.socket, 5.0)
    client.sendall(b"x" * (LINE_LIMIT + 10) + b"\n")
    got = json.loads(client.makefile("r").readline())
    assert got["error"]["code"] == "protocol"
    client.close()


def test_close_ends_a_connected_client(short_dir: Path, dispatcher: Dispatcher) -> None:
    serving = Served(Session(short_dir).create(), dispatcher.handle).start("fake")
    client = Client.unix(serving.session.socket, 5.0)
    client.call("state")
    serving.close()  # returns although the client still holds its connection
    assert not serving.session.socket.exists() and not serving.session.ready.exists()
    with pytest.raises(ConnectionError):
        client.call("state")
    client.close()


def test_close_lets_the_reply_in_flight_out(short_dir: Path) -> None:
    entered, release = threading.Event(), threading.Event()

    def answer(line: str) -> str:
        entered.set()
        release.wait(5.0)
        return encode({"jsonrpc": JSONRPC, "id": decode(line)["id"], "result": {"closed": True}})

    serving = Served(Session(short_dir).create(), answer).start("fake")
    client = Client.unix(serving.session.socket, 5.0)
    replies: list[object] = []
    caller = threading.Thread(target=lambda: replies.append(client.call("quit").result))
    caller.start()
    assert entered.wait(5.0)
    closing = threading.Thread(target=serving.close)
    closing.start()
    closing.join(1.0)  # past shutdown's poll: without the wait, the connection is gone by now
    release.set()
    closing.join(5.0)
    caller.join(5.0)
    client.close()
    assert replies == [{"closed": True}]


def test_a_client_waits_for_ready(short_dir: Path) -> None:
    with pytest.raises(TimeoutError, match="ready.json"):
        Client.session(short_dir, timeout=0.1)
