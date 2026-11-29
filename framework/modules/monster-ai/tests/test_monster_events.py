# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The monster events (monster_events.cpp) on the host: the step's frame call against game memory
(move_host.cpp), and the poll's raising."""

import ctypes
import struct
from collections.abc import Callable

import pytest
from mhfu import addresses
from mhfu_live import monster_events

BASE = 0x09000000  # move_host.cpp's memory; noaddr
ENT = BASE + 0x1000
NOTICED, ENTERED, LEFT, FLINCH, BROKEN, TAIL = range(1, 7)
ENRAGED, CALMED = (
    addresses.MONSTER_EVENT_KIND.number("enraged"),
    addresses.MONSTER_EVENT_KIND.number("calmed"),
)


class Event(ctypes.Structure):
    _fields_ = [
        ("entity", ctypes.c_uint32),
        ("frame", ctypes.c_uint32),
        ("usec", ctypes.c_uint32),
        ("kind", ctypes.c_uint8),
        ("part", ctypes.c_uint8),
        ("main", ctypes.c_uint8),
        ("sub", ctypes.c_uint8),
        ("data", ctypes.c_uint16),
        ("_pad", ctypes.c_uint16),
    ]


class Ctx(ctypes.Structure):
    _fields_ = [("event_id", ctypes.c_int), ("ev", Event), ("delay", ctypes.c_uint32)]


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib(
        "modules/monster-ai/src/monster_events.cpp",
        "modules/monster-ai/src/move.cpp",
        "src/core/steer.cpp",
        "modules/monster-ai/tests/move_host.cpp",
    )
    lib.host_mem.restype = ctypes.c_void_p
    lib.host_set.argtypes = [ctypes.c_int, ctypes.c_float]
    lib.mhfu_monster_events_frame.argtypes = [
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    lib.host_break_row.argtypes = [
        ctypes.c_int,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint16,
    ]
    lib.mhfu_monster_events_frame.restype = ctypes.c_uint16
    lib.mhfu_monster_events.restype = ctypes.c_void_p
    return lib


class Game:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        self.mem = (ctypes.c_uint8 * 0x4000).from_address(lib.host_mem())

    def poke(self, off: int, fmt: str, *values: int) -> None:
        struct.pack_into("<" + fmt, self.mem, ENT - BASE + off, *values)

    def frame(self, stale: int = 0) -> tuple[int, int]:
        """(edges, parts) of one frame; self.broke the parts that broke in it."""
        parts, broke = ctypes.c_uint8(), ctypes.c_uint8()
        edges = self.lib.mhfu_monster_events_frame(
            ENT, stale, ctypes.byref(parts), ctypes.byref(broke)
        )
        self.broke = broke.value
        return int(edges), parts.value

    def flinch_part(self, part: int, count: int) -> None:
        """A flinch of `part` that took its flinch count to `count`."""
        self.poke(
            addresses.ENTITY.FLINCH_PARTS
            + part * addresses.FLINCH_PART.size
            + addresses.FLINCH_PART.COUNT,
            "B",
            count,
        )
        self.poke(addresses.ENTITY.FLINCH_MASK, "B", 1 << part)

    def raised(self) -> list[tuple[int, int, int, int]]:
        """(kind, part, data, frame) of each event the poll raises."""
        self.lib.mhfu_monster_events_drain()
        out = (Ctx * 64)()
        count = self.lib.host_raised(out)
        return [
            (record.ev.kind, record.ev.part, record.ev.data, record.ev.frame)
            for record in out[:count]
        ]


@pytest.fixture
def game(lib: ctypes.CDLL) -> Game:
    lib.mhfu_move_init()
    lib.host_set(1, ctypes.c_float(228.0))
    game = Game(lib)
    ctypes.memset(ctypes.addressof(game.mem), 0, 0x4000)
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8)
    game.frame()  # the baseline
    return game


def test_first_sight_raises_nothing(game: Game) -> None:
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8 | 0x20)
    game.poke(addresses.ENTITY.BROKEN, "H", 4)
    game.lib.mhfu_monster_events_host_quest()
    game.frame()
    assert game.raised() == []


def test_notice_once(game: Game) -> None:
    game.poke(addresses.ENTITY.AWARE, "B", 2)  # the Felyne's bit
    game.frame()
    game.poke(addresses.ENTITY.AWARE, "B", 3)
    game.frame()
    game.frame()
    assert game.raised() == [(NOTICED, 0xFF, 3, 3)]


def test_combat_follows_the_eye_rule(game: Game) -> None:
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.poke(addresses.ENTITY.COMBAT_MODE, "B", 1)
    game.frame()
    game.poke(addresses.ENTITY.SECTION, "H", 99)  # the player is elsewhere
    game.frame()
    game.poke(addresses.ENTITY.SECTION, "H", 0)
    game.frame()
    game.poke(addresses.ENTITY.MAIN_STATE, "B", 5)  # dead
    game.frame()
    kinds = [row[0] for row in game.raised()]
    assert kinds == [NOTICED, ENTERED, LEFT, ENTERED, LEFT]


def test_flinch_with_part_and_pair(game: Game) -> None:
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b1010)
    game.poke(addresses.ENTITY.MAIN_STATE, "BB", 4, 1)
    game.frame()
    game.frame(stale=1)  # the host step did not run: the mask is left over
    out = game.raised()
    assert out == [(FLINCH, 1, 0b1010, 2)]


def test_break_and_tail_once(game: Game) -> None:
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 1)
    game.poke(addresses.ENTITY.BROKEN, "H", 4)
    game.poke(addresses.ENTITY.SEVERED, "B", 1)
    game.poke(addresses.ENTITY.SEVER_COUNT, "B", 1)
    game.frame()
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0)
    game.frame()
    assert game.raised() == [(FLINCH, 0, 1, 2), (BROKEN, 0, 4, 2), (TAIL, 0xFF, 1, 2)]


def test_enraged_and_calmed_once(game: Game) -> None:
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8 | 0x20)
    game.frame()
    game.frame()
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8)
    game.frame()
    assert game.raised() == [(ENRAGED, 0xFF, 1, 2), (CALMED, 0xFF, 0, 4)]


def test_parts_sharing_a_break_id_each_break(game: Game) -> None:
    """em75's forelegs break at their first flinch with one BREAK_ID, so ENTITY.BROKEN gains a bit
    for the first only; the head breaks at its second, with another."""
    game.lib.host_break_row(0, 0x4B, 4, 1, 1)
    game.lib.host_break_row(1, 0x4B, 6, 1, 1)
    game.lib.host_break_row(2, 0x4B, 0, 2, 2)
    game.poke(addresses.ENTITY.SPECIES, "B", 0x4B)
    game.flinch_part(4, 1)
    game.poke(addresses.ENTITY.BROKEN, "H", 0b10)
    game.frame()
    assert game.broke == 1 << 4
    game.flinch_part(6, 1)  # BROKEN has the bit already
    game.frame()
    assert game.broke == 1 << 6
    game.flinch_part(0, 1)  # the head's first flinch breaks nothing
    game.frame()
    assert game.broke == 0
    game.flinch_part(0, 2)
    game.poke(addresses.ENTITY.BROKEN, "H", 0b110)
    game.frame()
    assert game.broke == 1 << 0
    kinds = [(row[0], row[1], row[2]) for row in game.raised() if row[0] == BROKEN]
    assert kinds == [(BROKEN, 4, 0b10), (BROKEN, 6, 0b10), (BROKEN, 0, 0b100)]


def test_a_part_breaks_once(game: Game) -> None:
    game.lib.host_break_row(0, 0x4B, 6, 1, 1)
    game.poke(addresses.ENTITY.SPECIES, "B", 0x4B)
    game.flinch_part(6, 1)
    game.frame()
    for count in (2, 3):  # later flinches pass the row's count
        game.flinch_part(6, count)
        game.frame()
    assert [row[0] for row in game.raised()].count(BROKEN) == 1


def test_another_species_row_or_a_stale_frame_breaks_nothing(game: Game) -> None:
    game.lib.host_break_row(0, 0x4C, 6, 1, 1)
    game.poke(addresses.ENTITY.SPECIES, "B", 0x4B)
    game.flinch_part(6, 1)
    game.frame()
    game.lib.host_break_row(1, 0x4B, 6, 1, 1)
    game.frame(stale=1)  # the host step did not run: the mask is left over
    assert BROKEN not in [row[0] for row in game.raised()]


def test_a_break_the_table_does_not_explain_is_still_raised(game: Game) -> None:
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b100)
    game.poke(addresses.ENTITY.BROKEN, "H", 0b100)
    game.frame()
    assert game.broke == 0b100 and game.raised()[-1][:3] == (BROKEN, 2, 0b100)


def test_a_full_ring_drops(game: Game) -> None:
    for index in range(40):
        game.poke(addresses.ENTITY.FLINCH_MASK, "B", 1 + index % 2)
        game.frame()
    block = int(game.lib.mhfu_monster_events())
    (dropped,) = struct.unpack_from(
        "<I", ctypes.string_at(block + addresses.MONSTER_EVENTS.DROPPED, 4)
    )
    assert len(game.raised()) == addresses.MONSTER_EVENTS.RING.count and dropped == 8


def test_frame_returns_edges_and_parts(game: Game) -> None:
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b100)
    game.poke(addresses.ENTITY.BROKEN, "H", 2)
    assert game.frame() == ((1 << FLINCH) | (1 << BROKEN), 0b100)
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0)
    assert game.frame() == (0, 0)


def test_the_names_are_the_hosts(lib: ctypes.CDLL) -> None:
    """Lua takes a manifest's `on` by these names: mhfu's, kind for kind, then a terminator."""
    count = len(monster_events.KINDS)
    names = (ctypes.c_char_p * (count + 1)).in_dll(lib, "mhfu_monster_event_names")
    assert tuple(names[index].decode() for index in range(count)) == monster_events.KINDS
    assert names[count] is None
