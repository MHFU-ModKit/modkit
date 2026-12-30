# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The quest's monster list (quest.cpp) over host memory."""

import ctypes
import struct
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from mhfu import addresses
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
TABLE = addresses.table()
DATA = TABLE.structs["QUEST_DATA"]
QUEST = TABLE.structs["QUEST"].fields
NODE = TABLE.structs["QUEST_LIST_NODE"]
RECORD = TABLE.structs["QUEST_RECORD"]
HEADER = TABLE.structs["QUEST_MONSTER_HEADER"]

QUEST_AT = int(addresses.QUEST_SINGLETON)
BUFFER = int(addresses.QUEST_DATA_BUFFER)
SCRATCH = BUFFER + DATA.fields["SCRATCH"]
LIST, HEADERS, RECORDS = 0x200, 0x400, 0x800
OK, NOSPACE, BADARG = 0, -2, -3
TIGREX, GIADROME, RATHIAN = 75, 77, 1
NONE = 0xFFFFFFFF


class Game:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.host_ram.restype = ctypes.c_void_p
        lib.host_log.restype = ctypes.c_char_p
        lib.mhfu_quest_add_monster.argtypes = [
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_float,
            ctypes.c_float,
        ]
        lib.host_reset()

    def write(self, address: int, data: bytes) -> None:
        ctypes.memmove(self.lib.host_ram(address), data, len(data))

    def read(self, address: int, length: int) -> bytes:
        return ctypes.string_at(self.lib.host_ram(address), length)

    def u32(self, address: int) -> int:
        return int.from_bytes(self.read(address, 4), "little")

    @property
    def log(self) -> str:
        return self.lib.host_log().decode()

    def load(self, data: bytes) -> None:
        """A quest file, decoded as the game leaves it: the tail of the buffer is kept."""
        self.lib.host_new_quest()
        self.write(BUFFER, data)
        self.write(QUEST_AT + QUEST["RECORDS"], struct.pack("<I", BUFFER))

    def add(self, species: int, x: float = 0.0, z: float = 0.0) -> int:
        return int(self.lib.mhfu_quest_add_monster(QUEST_AT, species, x, z))


def record(species: int, fill: int = 0) -> bytes:
    """A monster record with `fill` in every byte but the species."""
    return struct.pack("<H", species) + bytes([fill]) * (RECORD.size - 2)


def quest_file(*rows: Sequence[bytes]) -> bytes:
    """Rows of monster records, as the quest files hold them."""
    data = bytearray(0x1000)
    struct.pack_into("<I", data, DATA.fields["LIST_A"], LIST)
    at = RECORDS
    for index, records in enumerate(rows):
        header = HEADERS + index * HEADER.size
        ids = [struct.unpack_from("<H", one)[0] for one in records]
        struct.pack_into("<4I", data, header, *ids, *[NONE] * (4 - len(ids)))
        struct.pack_into("<4I", data, LIST + index * NODE.size, 1, 0, header, at)
        blob = b"".join(records) + b"\xff\xff\0\0"
        data[at : at + len(blob)] = blob
        at += len(blob)
    return bytes(data)


@pytest.fixture(scope="module")
def quest_lib(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("quest")
    (gen / "hooks.gen.h").write_text(tool.render_ids(tool.load(FRAMEWORK / "hooks.toml")), "utf-8")
    return host_lib("tests/quest_host.cpp", flags=(f"-I{gen}",))


@pytest.fixture
def game(quest_lib: ctypes.CDLL) -> Game:
    return Game(quest_lib)


# --- the scratch ---


def test_add_leaves_long_quest_data_alone(game: Game) -> None:
    data = bytearray(quest_file([record(TIGREX)]))
    data += bytes([0xAB]) * (DATA.fields["SCRATCH"] - len(data))  # as long as a file may be
    game.load(bytes(data))
    assert game.add(TIGREX) == OK
    after = game.read(BUFFER, len(data))
    changed = [at for at in range(len(data)) if after[at] != data[at]]
    assert all(LIST <= at < HEADERS for at in changed)


def test_add_refuses_a_scratch_in_use(game: Game) -> None:
    game.load(quest_file([record(TIGREX)]))
    game.write(SCRATCH + 0x40, b"\x01")
    before = game.read(BUFFER, DATA.size)
    assert game.add(TIGREX) == NOSPACE
    assert game.read(BUFFER, DATA.size) == before and "scratch is in use" in game.log


def test_the_next_quest_writes_over_our_own_scratch(game: Game) -> None:
    for _ in range(2):
        game.load(quest_file([record(TIGREX)]))
        assert game.add(TIGREX) == OK
