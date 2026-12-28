# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A synthetic em overlay with an attack table, for the tests of hitbox, parts and intel."""

from __future__ import annotations

import struct
from collections.abc import Sequence

from mhfu import addresses, hitzone
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import LOAD, overlay_image, words_text

from . import mips as asm

SETTER_WORDS = 10
"""Words of the setter block: the call, the volume-table store and the return."""
HANDLE_AT = 0x58
"""Data offset of the table handle, where the three records end."""
TABLE_AT = 0x80
"""Data offset of the volume-set pointer table."""
SET_OFFSETS = (0x100, 0x180)
"""Data offsets of the two volume sets: bones 3 and 5, then one capsule on bone 0x7E."""


def attack_table_overlay(
    *,
    setter: bool = True,
    store: bool = True,
    pointers: Sequence[int] = SET_OFFSETS,
    kind: int = 0,
    extra_code: Sequence[int] = (),
) -> Overlay:
    """An em75 overlay whose attack records 1 and 2 (power 50 and 70) use volume sets 0 and 1.

    `setter` calls the table setter with the handle; `store` also stores the
    table entry at the node's VOLUME_SET; `pointers` are the data offsets in the pointer table;
    `kind` is each record's kind; `extra_code` follows the setter block.
    """
    data_at = LOAD + TEXT + 4 * (SETTER_WORDS + len(extra_code))
    table, handle = data_at + TABLE_AT, data_at + HANDLE_AT
    code = [
        asm.lui("a3", asm.hi(handle)),
        asm.jal(addresses.ATTACK_TABLE_SETTER) if setter else asm.NOP,
        asm.addiu("a3", "a3", asm.lo(handle)),
        *(
            [
                asm.lui("t0", asm.hi(table)),
                asm.addiu("t0", "t0", asm.lo(table)),
                asm.addu("t0", "t0", "t1"),
                asm.lw("v0", 0, "t0"),
                asm.sw("v0", addresses.ATTACK_NODE.VOLUME_SET, "s0"),
            ]
            if store
            else [asm.NOP] * 5
        ),
        asm.RET,
        asm.NOP,
        *extra_code,
    ]
    data = bytearray(0x200)
    struct.pack_into("<I", data, HANDLE_AT, data_at + 0x10)
    attack = addresses.ATTACK_RECORD
    for offset, power, volume in ((0x28, 50, 0), (0x40, 70, 1)):
        data[offset + attack.POWER] = power
        data[offset + attack.VOLUME_SET] = volume
        data[offset + attack.KIND] = kind
    struct.pack_into(f"<{len(pointers)}I", data, TABLE_AT, *(data_at + at for at in pointers))
    for offset, bone, shape in ((0x100, 3, 0), (0x128, 5, 0), (0x180, 0x7E, 1)):
        data[offset : offset + hitzone.STRIDE] = struct.pack(
            "<4HIf6f", bone, shape, shape, 0, 0, 90, *[0] * 6
        )
    for offset in (0x150, 0x1A8):
        struct.pack_into("<H", data, offset, hitzone.SENTINEL_BONE)
    return overlay_image("em75.ovl", words_text(code), bytes(data))
