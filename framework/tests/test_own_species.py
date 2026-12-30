# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The second species number (own_species.cpp) over synthetic overlays in host memory."""

import ctypes
import re
import struct
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from mhfu import addresses
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
SITES = (FRAMEWORK / "src/core/own_species_sites.inc").read_text(encoding="utf-8")
OWN = int(addresses.OWN_SPECIES)
TIGREX = int(addresses.OWN_SPECIES_FAMILY)
SPECIES = int(addresses.ENTITY.SPECIES)
FAMILY = int(addresses.ENTITY.FAMILY)
GROUPS = int(addresses.SPECIES_GROUPS)
MAGIC = int(addresses.OVERLAY_MAGIC)
CHUNK = 0x20000
PATH = b"ms0:/monster.pac"


def _listed(name: str) -> list[int]:
    body = re.search(rf"k_{name}_loads\[\] = \{{(.*?)\}};", SITES, re.S)
    assert body
    return [int(word, 16) for word in re.findall(r"0x([0-9a-f]+)u", body.group(1))]


LOADS = {name: _listed(name) for name in ("game_task", "game_sub", "em")}
TABLES = [
    (int(at, 16), int(stride, 16))
    for at, stride in re.findall(r"\{0x([0-9a-f]+)u, 0x([0-9a-f]+)u\}", SITES)
]
# name, load address, text + data bytes: enough for every listed address
MODULES = {
    "game_task": (b"game_task.ovl", 0x09A5F200, 0x1B1D00),  # noaddr
    "game_sub": (b"game_sub.ovl", 0x09C19000, 0xE2780),  # noaddr
    "em": (b"em75.ovl", 0x09D1A180, 0x48D80),  # noaddr
}
LBU = 0x90000000 | 2 << 16 | 4 << 21 | SPECIES


def pattern(address: int) -> int:
    return (address * 31 + 7) & 0xFF


class Game:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.host_ram.restype = ctypes.c_void_p
        lib.host_log.restype = ctypes.c_char_p
        lib.host_served.restype = ctypes.c_char_p
        lib.host_reset()

    def write(self, address: int, data: bytes) -> None:
        ctypes.memmove(self.lib.host_ram(address), data, len(data))

    def read(self, address: int, length: int) -> bytes:
        return ctypes.string_at(self.lib.host_ram(address), length)

    def u32(self, address: int) -> int:
        return int.from_bytes(self.read(address, 4), "little")

    @property
    def log(self) -> str:
        return str(self.lib.host_log().decode())

    def claim(self, family: int = TIGREX, path: bytes = PATH) -> int:
        return int(self.lib.mhfu_own_species_claim(family, path))

    def boot(self) -> None:
        """BOOT.BIN's tables, as the game start leaves them."""
        for at, stride in TABLES:
            if at < MODULES["game_task"][1]:
                self.fill(at, stride)

    def fill(self, at: int, stride: int) -> None:
        for number in (OWN, TIGREX):
            start = at + number * stride
            self.write(start, bytes(pattern(start + index) for index in range(stride)))

    def disc(self, name: str, damaged: int = 0) -> bytes:
        """The module as the disc holds it: its loads, and rows for both numbers."""
        title, load, size = MODULES[name]
        data = bytearray(0x40 + size)
        struct.pack_into("<IIIII", data, 0, MAGIC, 1, load, size, 0)
        data[32 : 32 + len(title)] = title
        for at in LOADS[name]:
            struct.pack_into("<I", data, at - load, LBU)
        for at, stride in TABLES:
            if load <= at < load + len(data):
                for number in (OWN, TIGREX):
                    start = at + number * stride
                    data[start - load : start - load + stride] = bytes(
                        pattern(start + index) for index in range(stride)
                    )
        if damaged:
            struct.pack_into("<I", data, damaged - load, 0x24020000)
        return bytes(data)

    def overlay(self, name: str, damaged: int = 0) -> Iterator[int]:
        """Reads the module chunk by chunk as the loader does, yielding after each."""
        load = MODULES[name][1]
        data = self.disc(name, damaged)
        for offset in range(0, len(data), CHUNK):
            piece = data[offset : offset + CHUNK]
            self.write(load + offset, piece)
            self.lib.mhfu_own_species_chunk(load + offset, len(piece))
            yield load + offset + len(piece)

    def load(self, name: str, damaged: int = 0) -> None:
        for _ in self.overlay(name, damaged):
            pass

    def patched(self, name: str) -> list[int]:
        return [at for at in LOADS[name] if self.u32(at) & 0xFFFF == FAMILY]


@pytest.fixture(scope="module")
def own_lib(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("own")
    rows = tool.load(FRAMEWORK / "hooks.toml")
    (gen / "hooks.gen.h").write_text(tool.render_ids(rows), encoding="utf-8")
    return host_lib("tests/own_species_host.cpp", flags=[f"-I{gen}"])


@pytest.fixture
def game(own_lib: ctypes.CDLL) -> Game:
    game = Game(own_lib)
    game.boot()
    return game


def check_rows(game: Game, lows: int, highs: int) -> None:
    for at, stride in TABLES:
        if not lows <= at < highs:
            continue
        family = at + TIGREX * stride
        want = bytes(pattern(family + index) for index in range(stride))
        assert at == GROUPS or game.read(at + OWN * stride, stride) == want, hex(at)


def test_the_claim_serves_the_file_and_gives_one_number(game: Game) -> None:
    assert game.claim() == OWN
    assert game.claim() == OWN
    assert game.claim(path=b"ms0:/other.pac") == 0
    served = ctypes.c_uint32()
    assert game.lib.host_served(ctypes.byref(served)) == PATH
    assert served.value == OWN + int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
    assert game.lib.mhfu_own_species_family(OWN) == TIGREX
    assert game.lib.mhfu_own_species_family(77) == 77


def test_only_the_tigrex_can_be_the_family(game: Game) -> None:
    assert game.claim(family=1) == 0
    assert "no load list" in game.log
    assert game.lib.mhfu_own_species_family(OWN) == OWN


@pytest.mark.parametrize("hooks, inject", [(1, 0), (0, 1)])
def test_a_refused_hook_or_file_claims_nothing(game: Game, hooks: int, inject: int) -> None:
    game.lib.host_fail(hooks, inject)
    assert game.claim() == 0
    assert game.lib.mhfu_own_species_family(OWN) == OWN


def test_every_chunk_is_patched_as_it_lands(game: Game) -> None:
    game.claim()
    for name in MODULES:
        for end in game.overlay(name):
            start = MODULES[name][1]
            assert game.patched(name) == [at for at in LOADS[name] if at < end and at >= start]
    for name in MODULES:
        assert game.patched(name) == LOADS[name]
        assert all(game.u32(at) == LBU & ~0xFFFF | FAMILY for at in LOADS[name])
        check_rows(game, MODULES[name][1], MODULES[name][1] + MODULES[name][2])
    check_rows(game, 0, MODULES["game_task"][1])
    assert game.u32(GROUPS + OWN * 4)


def test_the_rows_wait_for_the_family_row(game: Game) -> None:
    game.claim()
    for end in game.overlay("game_task"):
        for at, stride in TABLES:
            if MODULES["game_task"][1] <= at < MODULES["game_task"][1] + MODULES["game_task"][2]:
                copied = game.read(at + OWN * stride, stride) == game.read(
                    at + TIGREX * stride, stride
                )
                if at + (TIGREX + 1) * stride <= end:
                    assert copied, hex(at)


def test_the_group_row_is_a_list_of_its_own(game: Game) -> None:
    game.claim()
    game.load("game_task")
    listed = game.u32(GROUPS + OWN * 4)
    game.lib.host_list.restype = ctypes.c_char_p
    assert game.lib.host_list(listed) == bytes([TIGREX, OWN, 0xFF])


def test_two_quests_in_one_boot(game: Game) -> None:
    game.claim()
    for _ in range(2):
        for name in MODULES:
            game.load(name)
            assert game.patched(name) == LOADS[name]
            check_rows(game, MODULES[name][1], MODULES[name][1] + MODULES[name][2])


@pytest.mark.parametrize("claimed, landed", [(False, (1, 1)), (True, (0, 1)), (True, (1, 0))])
def test_nothing_is_written_without_a_claim_and_both_wrappers(
    game: Game, claimed: bool, landed: tuple[int, int]
) -> None:
    if claimed:
        game.claim()
    game.lib.host_land(*landed)
    for name in MODULES:
        game.load(name)
        assert game.patched(name) == []
    for at, stride in TABLES:
        own = at + OWN * stride
        assert game.read(own, stride) == bytes(pattern(own + index) for index in range(stride))


@pytest.mark.parametrize("name", list(MODULES))
def test_one_wrong_word_leaves_its_chunk_and_refuses_the_number(game: Game, name: str) -> None:
    game.claim()
    wrong = LOADS[name][-1]
    game.load(name, damaged=wrong)
    first = MODULES[name][1]
    chunk = (wrong - first) // CHUNK * CHUNK + first
    assert not [at for at in game.patched(name) if at >= chunk]
    assert game.log.count("refused") == 1
    assert game.claim() == 0
    for other in MODULES:
        game.load(other)
        assert game.patched(other) == []
    assert game.log.count("refused") == 1


def test_another_overlay_at_the_same_address_is_left_alone(game: Game) -> None:
    game.claim()
    game.load("game_task")
    load = MODULES["game_task"][1]
    header = struct.pack("<IIIII", MAGIC, 2, load, 0x1000, 0) + bytes(12) + b"lobby_task.ovl\0"
    lobby = bytearray(0x1000)
    lobby[: len(header)] = header
    at = LOADS["game_task"][0]
    game.write(load, bytes(lobby))
    game.write(at, struct.pack("<I", LBU))
    game.lib.mhfu_own_species_chunk(load, len(lobby))
    game.lib.mhfu_own_species_chunk(at - at % CHUNK, CHUNK)
    assert game.u32(at) == LBU
