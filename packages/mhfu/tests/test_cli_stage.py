# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import asyncio
import struct
import threading
from collections.abc import Iterator

import pytest
from mhfu import addresses, files, stage
from mhfu.cli import main
from ppsspp_debug.testing import FakePPSSPP

HEAP = addresses.USER_RAM + 0x10_0000
SPOTS = addresses.USER_RAM + 0x20_0000
SPAWNS = addresses.USER_RAM + 0x30_0000
POPO = addresses.USER_RAM + 0x40_0000


class Game:
    """A FakePPSSPP over the user partition on its own loop thread, for the blocking client."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.fake = FakePPSSPP(
            base=addresses.USER_RAM, size=addresses.USER_RAM_END - addresses.USER_RAM
        )
        self.run(self.fake.__aenter__())

    def run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def put(self, address: int, data: bytes) -> None:
        offset = address - addresses.USER_RAM
        self.fake.memory[offset : offset + len(data)] = data

    def close(self) -> None:
        self.run(self.fake.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


@pytest.fixture
def live(monkeypatch) -> Iterator[Game]:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    game = Game()
    game.put(addresses.MAP_MANAGER_PTR, u32(HEAP))
    game.put(HEAP + addresses.MAP_MANAGER.ROW, u32(11))
    game.put(HEAP + addresses.MAP_MANAGER.STAGE, struct.pack("<H", 98))
    game.put(addresses.PLAYER_ENTITY + addresses.ENTITY.POSITION, struct.pack("<3f", 1000, 0, 2000))
    game.put(addresses.RESOURCE_TABLE, u32(HEAP + 0x1000))
    slot = struct.pack("<HHII", 2, files.engine_id(files.stage_pac(98)), HEAP + 0x8000, 0)
    game.put(HEAP + 0x1000, slot)
    for index in range(10):
        x, radius = (stage.SPOT_END_X, 0.0) if index % 5 == 4 else (1000.0 + index, 200.0)
        game.put(
            SPOTS + 0x18 * index,
            struct.pack("<4f4H", x, 0, 2000, radius, index - index // 5, 6, 3, 2),
        )
    game.put(addresses.GATHER_SPOT_CURRENT, u32(SPOTS + 0x18))
    for index, (health, ent) in enumerate(((54, 2), (stage.NO_HP, stage.NO_ENTITY))):
        rec = struct.pack("<I3f6H", 7, 5000, 50, 7000, index, 2, 100, health, ent, 0)
        game.put(SPAWNS + 0x40 * index, rec)
    game.put(addresses.ENTITY_REGISTRY + 4 * 3, u32(POPO))
    game.put(POPO, u32(addresses.POPO_VTABLE))
    game.put(POPO + addresses.ENTITY.HP, struct.pack("<H", 54))
    yield game
    game.close()


def test_spots(live, capsys):
    assert main(["stage", "spots", "--port", str(live.fake.port)]) == 0
    out = capsys.readouterr().out
    assert "stage st098 (row 11)" in out
    assert f"{files.stage_pac(98)}@{HEAP + 0x8000:08X}" in out
    assert f"at 0x{HEAP + 0x8000:08X}" in out
    assert f"8 slots at 0x{SPOTS:08X}" in out
    assert f"{SPOTS + 0x18:08X}   1" in out and "the hunter is here" in out


def test_spawns(live, capsys):
    assert main(["stage", "spawns", "--port", str(live.fake.port)]) == 0
    out = capsys.readouterr().out
    assert f"2 records from 0x{SPAWNS:08X}" in out
    assert f"popo       {POPO:08X}" in out and "hp=54" in out
    assert "1 records belong to other areas" in out


def test_ids(game, capsys):
    assert main(["stage", "ids", "--data", str(game.root)]) == 0
    out = capsys.readouterr().out
    assert "st046_4d" in out and "267 overlays, 282 PACs" in out


def test_maps_exits_surfaces(game, capsys):
    data = ["--data", str(game.root)]
    assert main(["stage", "maps", *data]) == 0
    assert "row 11 n=10 entry=st098" in capsys.readouterr().out
    assert main(["stage", "exits", "98", "--check", *data]) == 0
    out = capsys.readouterr().out
    assert "-> st099" in out and "flagged: 0" in out
    assert main(["stage", "exits", *data]) == 0
    assert "555 exits over 226 stages" in capsys.readouterr().out
    assert main(["stage", "surfaces", "98", *data]) == 0
    assert "id 7" in capsys.readouterr().out
    assert main(["stage", "surfaces", *data]) == 0
    assert "0x0080" in capsys.readouterr().out
