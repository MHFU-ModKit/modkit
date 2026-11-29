# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import ctypes
from types import SimpleNamespace

import pytest
from mhfu import addresses
from modkit_testing.host_entity import HostEntity, bind_host

SPEED = 2.0
CLIP_END = 5.0


class Entity(HostEntity):
    def frame(self) -> None:
        self.advance_clips(SPEED)


@pytest.fixture
def entity() -> Entity:
    memory = (ctypes.c_uint8 * 0x4000)()
    hunter = (ctypes.c_uint8 * 0x300)()
    log = [ord("E"), 0, 0, 3, 7, ord("X"), 1, 2, 3, 4]

    def host_calls(out: ctypes.Array[ctypes.c_uint32]) -> int:
        for index, value in enumerate(log):
            out[index] = value
        return 2

    def host_break_row(*_args: int) -> None:
        pass

    lib = SimpleNamespace(
        host_mem=lambda: ctypes.addressof(memory),
        host_hunter=lambda: ctypes.addressof(hunter),
        host_break_row=host_break_row,
        host_calls=host_calls,
    )
    bind_host(lib)  # type: ignore[arg-type]
    return Entity(lib)  # type: ignore[arg-type]


def start_clip(entity: Entity, index: int, blend: int = 0) -> int:
    assert addresses.CLIP_BLOCK.size
    block = int(addresses.ENTITY.CLIP_BLOCKS) + index * addresses.CLIP_BLOCK.size
    entity.poke(block + addresses.CLIP_BLOCK.END, "f", CLIP_END)
    entity.poke(block + addresses.CLIP_BLOCK.FLAGS, "H", 1)
    entity.poke(block + addresses.CLIP_BLOCK.BLEND, "i", blend)
    return block


def test_pair_round_trips_through_memory(entity: Entity) -> None:
    entity.pair = (3, 6)
    assert entity.pair == (3, 6)
    assert entity.peek(addresses.ENTITY.MAIN_STATE, "BB") == (3, 6)


def test_hunter_stands_where_it_is_put(entity: Entity) -> None:
    entity.hunter_at(5.0, 6.0)
    assert bytes(entity.hunter[addresses.ENTITY.POSITION :][:12]) == (
        b"\x00\x00\xa0\x40\x00\x00\x00\x00\x00\x00\xc0\x40"
    )


def test_a_clip_advances_to_its_end_and_stops(entity: Entity) -> None:
    block = start_clip(entity, 0)
    for _ in range(3):
        entity.frame()
    assert entity.peek(block + addresses.CLIP_BLOCK.PHASE, "f") == (CLIP_END,)
    assert entity.peek(block + addresses.CLIP_BLOCK.FLAGS, "H") == (0,)


def test_a_clip_is_held_while_its_blend_counts_down(entity: Entity) -> None:
    block = start_clip(entity, 1, blend=2)
    entity.frame()
    assert entity.peek(block + addresses.CLIP_BLOCK.PHASE, "f") == (0.0,)
    entity.frame()
    assert entity.peek(block + addresses.CLIP_BLOCK.PHASE, "f") == (SPEED,)


def test_calls_come_back_as_letters_and_arguments(entity: Entity) -> None:
    assert entity.calls() == [("E", 0, 0, 3, 7), ("X", 1, 2, 3, 4)]
    assert entity.entered() == [(0, 3)]
    assert entity.frames_calls(2) == [entity.calls()] * 2


def test_a_flinch_sets_its_count_and_its_mask(entity: Entity) -> None:
    entity.flinch_part(4, 2)
    count_at = (
        addresses.ENTITY.FLINCH_PARTS + 4 * addresses.FLINCH_PART.size + addresses.FLINCH_PART.COUNT
    )
    assert entity.peek(count_at, "B") == (2,)
    assert entity.peek(addresses.ENTITY.FLINCH_MASK, "B") == (1 << 4,)
