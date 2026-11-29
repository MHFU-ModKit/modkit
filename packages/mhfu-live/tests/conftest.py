# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A scripted game for the live flows: a FakePPSSPP whose memory tests change on presses and
reads, served from its own loop thread, and a clock that jumps on sleep."""

import struct
from collections.abc import Callable
from typing import Any

import pytest
from mhfu import addresses
from mhfu.fixtures import game as game
from mhfu.fixtures import ram as ram
from mhfu.memory import Image, Space
from mhfu.testing import RAM_BASE, RAM_SIZE
from mhfu_live import Session, session
from mhfu_live import navigation as nav
from mhfu_live.session import LAUNCHER_ENV
from ppsspp_debug.testing import FakePPSSPP, ThreadedFake

PLAYER_AT = addresses.PLAYER_ENTITY + addresses.ENTITY.TRANSLATION


class Scripted(FakePPSSPP):
    """A fake PPSSPP with `on_press(button)` and `on_read(address)` hooks that change memory."""

    def __init__(self, patched: bool = False) -> None:
        super().__init__(base=RAM_BASE, size=RAM_SIZE, patched=patched)
        self.presses: list[str] = []
        self.on_press: list[Callable[[str], None]] = []
        self.on_read: list[Callable[[int], None]] = []

    def poke(self, fmt: str, address: int, *values: object) -> None:
        struct.pack_into("<" + fmt, self.memory, address - self.base, *values)

    def place_player(self, x: float, z: float) -> None:
        """Put the player at ground point (x, z)."""
        self.poke("3f", PLAYER_AT, x, 0.0, z)

    def peek(self, fmt: str, address: int) -> tuple:
        return struct.unpack_from("<" + fmt, self.memory, address - self.base)

    async def _press(self, websocket, msg):
        self.presses.append(msg["button"])
        for hook in self.on_press:
            hook(msg["button"])
        await self._reply(websocket, msg)

    async def _read(self, websocket, msg):
        for hook in self.on_read:
            hook(msg["address"])
        await super()._read(websocket, msg)


class Counting(Space):
    """A memory that records every read it is asked for, as (address, size)."""

    def __init__(self, images: list[Image]) -> None:
        super().__init__(images)
        self.reads: list[tuple[int, int]] = []

    def read(self, address: int, size: int) -> bytes:
        self.reads.append((address, size))
        return super().read(address, size)

    def unpack(self, fmt: struct.Struct, address: int) -> tuple[Any, ...]:
        self.reads.append((address, fmt.size))  # a Space reads without `read`; Live does not
        return super().unpack(fmt, address)


class Clock:
    """monotonic() and sleep() for the session module: sleeping only moves the time on."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def fake(request):
    """Stock PPSSPP; the modkit's build with `@pytest.mark.parametrize("fake", [True],
    indirect=True)`."""
    with ThreadedFake(Scripted(patched=getattr(request, "param", False))) as served:
        yield served.fake


@pytest.fixture
def no_launcher_env(monkeypatch) -> None:
    """The environment `Launcher.from_env` reads, cleared."""
    for name in LAUNCHER_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def counting_space() -> type[Counting]:
    """`Counting`, for tests that build their own fake memory."""
    return Counting


class Walks(list[tuple[float, float]]):
    """Where walks and creeps went; a creep toward a point in `misses` stops short."""

    def __init__(self) -> None:
        super().__init__()
        self.misses: set[tuple[float, float]] = set()


@pytest.fixture
def walks(monkeypatch, fake) -> Walks:
    """Walks and creeps teleport the player to their end and are recorded."""
    log = Walks()

    def walk_to(live_session, x, z, **kwargs):
        log.append((x, z))
        fake.place_player(x, z)
        return nav.Walk(True, (x, z), 0.0, 0.0, "arrived")

    def creep_to(live_session, x, z, **kwargs):
        if (x, z) in log.misses:
            return False
        walk_to(live_session, x, z)
        return True

    monkeypatch.setattr(nav, "walk_to", walk_to)
    monkeypatch.setattr(
        nav,
        "walk_path",
        lambda session, points, **kwargs: [walk_to(session, *point) for point in points],
    )
    monkeypatch.setattr(nav, "creep_to", creep_to)
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM)
    return log


@pytest.fixture
def clock(monkeypatch) -> Clock:
    fake_clock = Clock()
    monkeypatch.setattr(session, "time", fake_clock)
    return fake_clock


@pytest.fixture
def live_session(fake, clock):
    with Session.attach(fake.port, timeout=5) as live:
        yield live
