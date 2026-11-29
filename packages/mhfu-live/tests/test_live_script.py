# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A big monster's script state, read from a fake memory."""

import struct
from typing import Any

import pytest
from mhfu import addresses
from mhfu.memory import Image, Space
from mhfu.views import layout
from mhfu_live import script

E = addresses.ENTITY
SIZE = 0x800
HEADER = addresses.USER_RAM + 0x9000


class Counting(Space):
    """A memory that counts the requests it is asked."""

    def __init__(self, images: list[Image]) -> None:
        super().__init__(images)
        self.reads: list[tuple[int, int]] = []

    def read(self, address: int, size: int) -> bytes:
        self.reads.append((address, size))
        return super().read(address, size)

    def unpack(self, fmt: struct.Struct, address: int) -> tuple[Any, ...]:
        self.reads.append((address, fmt.size))  # a Space reads without `read`; Live does not
        return super().unpack(fmt, address)


def entity(**fields: Any) -> bytes:
    """An entity image with the fields (`SCRIPT_PCS=(1, 2, 3, 4)`) set by name."""
    raw = bytearray(SIZE)
    for name, value in fields.items():
        field = getattr(E, name)
        values = value if isinstance(value, tuple) else (value,)
        fmt = layout(field.type)
        assert fmt is not None
        fmt.pack_into(raw, field, *values)
    return bytes(raw)


def entity_address(index: int) -> int:
    return addresses.USER_RAM + 0x10000 * (index + 1)


def memory(*entities: bytes) -> Counting:
    """The entity registry (slot 1 on) and an image per entity at `at(k)`."""
    slots = [entity_address(index) for index in range(len(entities))]
    registry = struct.pack("<21I", 0, *slots, *[0] * (20 - len(slots)))
    images = [Image(registry, int(addresses.ENTITY_REGISTRY))]
    return Counting(
        images + [Image(raw, entity_address(index)) for index, raw in enumerate(entities)]
    )


FIELDS: dict[str, Any] = dict(
    SPECIES=75,
    SCRIPT_WAKE=1,
    SCRIPT_PENDING=0x12,
    SCRIPT_CONTEXT=0x20,
    SCRIPT_HEADER=HEADER,
    SCRIPT_PCS=(
        addresses.USER_RAM + 0x100,
        addresses.USER_RAM + 0x200,
        addresses.USER_RAM + 0x300,
        addresses.USER_RAM + 0x400,
    ),
    SCRIPT_INT_08=addresses.USER_RAM + 0x508,
    SCRIPT_INT_02=addresses.USER_RAM + 0x502,
    SCRIPT_INT_04=addresses.USER_RAM + 0x504,
    SCRIPT_CALL_RETURN=addresses.USER_RAM + 0x601,
    SCRIPT_RET_RETURN=addresses.USER_RAM + 0x602,
    SCRIPT_ROUTE=addresses.USER_RAM + 0x603,
    SCRIPT_DEEP_RETURN=addresses.USER_RAM + 0x604,
    SCRIPT_LOOP_RETURN=addresses.USER_RAM + 0x605,
    SCRIPT_SPOT_RETURN=addresses.USER_RAM + 0x606,
    SCRIPT_BASE=3,
    SCRIPT_WAIT=-5,
    MAIN_STATE=1,
    SUB_STATE=4,
)


def test_one_request_reads_every_field() -> None:
    mem = memory(entity(**FIELDS))
    state = script.read(mem, entity_address(0))
    assert mem.reads == [(entity_address(0) + E.SPECIES, E.SCRIPT_WAIT + 2 - E.SPECIES)]
    assert state == script.ScriptState(
        entity_address(0),
        75,
        HEADER,
        FIELDS["SCRIPT_PCS"],
        0x20,
        0x12,
        1,
        -5,
        {
            0x08: addresses.USER_RAM + 0x508,
            0x02: addresses.USER_RAM + 0x502,
            0x04: addresses.USER_RAM + 0x504,
        },
        addresses.USER_RAM + 0x601,
        addresses.USER_RAM + 0x602,
        addresses.USER_RAM + 0x603,
        addresses.USER_RAM + 0x604,
        addresses.USER_RAM + 0x605,
        3,
        addresses.USER_RAM + 0x606,
        1,
        4,
    )
    assert state.pair == (1, 4)


@pytest.mark.parametrize(
    ("context", "index"),
    [(0x00, 0), (0x20, 1), (0x10, 2), (0x01, 3), (0x08, 0), (0x80, 0), (0x30, 1), (0x19, 2)],
)
def test_pc_is_the_running_contexts(context: int, index: int) -> None:
    state = script.read(memory(entity(**{**FIELDS, "SCRIPT_CONTEXT": context})), entity_address(0))
    assert state.pc == FIELDS["SCRIPT_PCS"][index]


def test_contexts_follow_the_pc_words() -> None:
    assert script.CONTEXTS == (0x00, 0x20, 0x10, 0x01)
    assert E.SCRIPT_PCS.count == len(script.CONTEXTS)


def test_monsters_with_a_script() -> None:
    bare = entity(SPECIES=5)
    stray = entity(SPECIES=6, SCRIPT_HEADER=0x1234)
    mem = memory(entity(**FIELDS), bare, stray, entity(**{**FIELDS, "SPECIES": 76}))
    found = script.monsters(mem)
    assert {slot: monster_script.species for slot, monster_script in found.items()} == {
        1: 75,
        4: 76,
    }
    assert found[1].entity == entity_address(0) and found[4].entity == entity_address(3)
    assert len(mem.reads) == 1 + 4  # the registry, then an entity at a time


def test_no_monsters() -> None:
    assert script.monsters(memory()) == {}
