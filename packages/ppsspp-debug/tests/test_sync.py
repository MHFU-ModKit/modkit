# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import threading
import time

import pytest
from ppsspp_debug import AsyncClient, Client, Disconnected
from ppsspp_debug.testing import ThreadedFake

BASE = 0x1000_0000


@pytest.fixture
def served():
    with ThreadedFake() as instance:
        yield instance


def test_round_trip(served):
    with Client.connect(port=served.fake.port) as client:
        client.write_u32(BASE, 42)
        assert client.read_u32(BASE) == 42
        assert client.server == "PPSSPP v1.20.4-fake"
    assert client.closed


def test_breakpoint_hits(served):
    with Client.connect(port=served.fake.port) as client:
        with client.breakpoint(BASE) as hits:
            served.run(served.fake.execute(BASE))
            assert hits.next(1).stopped
            client.resume()
        assert not served.fake.breakpoints


def test_events_iterate(served):
    with Client.connect(port=served.fake.port) as client, client.events("log") as events:
        served.run(served.fake.log("x"))
        assert next(events).message == "x"


def test_call_from_its_own_loop_raises(served):
    with Client.connect(port=served.fake.port) as client:

        async def inside():
            client.status()

        with pytest.raises(RuntimeError, match="deadlock"):
            client._loop.run(inside())


def test_close_fails_a_call_waiting_in_another_thread(served):
    client = Client.connect(port=served.fake.port)
    served.fake.stepping = True  # gpu.stats.get never answers while stopped
    errors = []

    def wait():
        try:
            client.frame_stats()
        except Exception as error:
            errors.append(error)

    waiter = threading.Thread(target=wait)
    waiter.start()
    time.sleep(0.1)
    client.close()
    waiter.join(2)
    assert [type(error) for error in errors] == [Disconnected]
    with pytest.raises(Disconnected):
        client.status()


def test_close_from_many_threads(served):
    errors: list[BaseException] = []

    def close(client: Client) -> None:
        try:
            client.close()
        except BaseException as error:
            errors.append(error)

    for _ in range(40):
        client = Client.connect(port=served.fake.port)
        closers = [threading.Thread(target=close, args=(client,), daemon=True) for _ in range(4)]
        for thread in closers:
            thread.start()
        for thread in closers:
            thread.join(2)
        assert not any(thread.is_alive() for thread in closers)
        assert client.closed
    assert errors == []


def test_every_async_method_is_mirrored():
    public = {
        name
        for name, value in vars(AsyncClient).items()
        if not name.startswith("_") and callable(value)
    }
    assert public <= set(vars(Client))
