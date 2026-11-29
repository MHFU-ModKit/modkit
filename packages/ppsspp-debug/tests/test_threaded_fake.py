# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from ppsspp_debug import Client
from ppsspp_debug.testing import FakePPSSPP, ThreadedFake

BASE = 0x2000_0000


@pytest.fixture
def threaded():
    with ThreadedFake(base=BASE, size=0x100, timeout=10) as instance:
        yield instance


def test_options_shape_the_fake(threaded):
    assert threaded.fake.base == BASE
    assert len(threaded.fake.memory) == 0x100


def test_runs_a_given_fake():
    given = FakePPSSPP(patched=True)
    with ThreadedFake(given) as instance:
        assert instance.fake is given
        with Client.connect(port=given.port) as client:
            assert client.read_u32(given.base) == 0


def test_put_and_get_use_absolute_addresses(threaded):
    threaded.put(BASE + 8, b"abcd")
    assert threaded.get(BASE + 8, 4) == b"abcd"
    with Client.connect(port=threaded.fake.port) as client:
        client.write_u32(BASE + 16, 7)
    assert threaded.get(BASE + 16, 4) == (7).to_bytes(4, "little")


def test_events_list_the_requests(threaded):
    with Client.connect(port=threaded.fake.port) as client:
        client.read_u32(BASE)
    assert "memory.read_u32" in threaded.events()


def test_until_waits_then_fails(threaded):
    seen = []
    threaded.until(lambda: seen.append(1) or len(seen) > 2)
    with pytest.raises(AssertionError, match="timed out"):
        threaded.until(lambda: False, timeout=0.05)


def test_watch_acts_once_ready(threaded):
    hits = []
    thread = threaded.watch(lambda: bool(threaded.get(BASE, 1)[0]), lambda: hits.append(1))
    threaded.put(BASE, b"\x01")
    thread.join(5)
    assert hits == [1]


def test_watch_gives_up_after_its_timeout(threaded):
    hits = []
    threaded.watch(lambda: False, lambda: hits.append(1), timeout=0.05).join(5)
    assert hits == []


def test_trip_executes_the_armed_breakpoint(threaded):
    with Client.connect(port=threaded.fake.port) as client:
        with client.trace([BASE], log_format="a") as hits:
            thread = threaded.trip(BASE)
            assert hits.next(5).message == "a"
        thread.join(5)
    assert len(threaded.tripped) == 1
