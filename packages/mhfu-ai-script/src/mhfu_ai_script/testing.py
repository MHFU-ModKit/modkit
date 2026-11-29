# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A tiny synthetic AI script (two routines, a route, two lists, a header) for tests."""

from __future__ import annotations

import struct

from mhfu import addresses
from mhfu.testing import words_text

from mhfu_ai_script import asm, edit, ir, lift
from mhfu_ai_script.container import IMAGE_OFF
from mhfu_ai_script.disasm import SENTINEL, VARIANTS

FAKE_BASE = addresses.RAM.start + 0x1BB_0000
"""The first byte of a fake game's memory, below SCRIPT_HEADERS."""
NATIVE_BASE = FAKE_BASE + 0x1000
"""Where the synthetic native region sits."""
ENTITY_BASE = FAKE_BASE + 0x40000
"""Where a fake game's first entity sits."""
ROW = 5
"""The species row of the synthetic program."""
PUSH_ADDRESS = int(addresses.SCRIPT_PUSH)
LOAD_ADDRESS = PUSH_ADDRESS + IMAGE_OFF
"""Where a pushed container's image loads."""
HEADER_OFFSET = 56
"""The script header's offset in the image."""
FAKE_SIZE = int(addresses.CLI_BRIDGE_BLOCK) - FAKE_BASE
"""Bytes of a fake game's memory."""


def pack_words(*words: int) -> bytes:
    """`words` as little-endian u32s."""
    return struct.pack(f"<{len(words)}I", *words)


NATIVE_REGION = (
    bytes.fromhex("0500010005000200ff00")  # base_0: two enters, an end
    + bytes(6)
    + bytes.fromhex("3900050003003901050004003902ff00")  # base_1: if / else
    + bytes(range(1, 9))  # route
    + words_text([NATIVE_BASE, NATIVE_BASE + 0x10])  # base_l
    + words_text([NATIVE_BASE + 0x20, 0])  # walk_l
    + words_text([NATIVE_BASE + 0x28, 0, NATIVE_BASE + 0x30])  # h0: base, -, walk
    + bytes.fromhex("0000803f00000040")  # its floats
)
"""The game's bytes the program is lifted from."""


def sample_program() -> tuple[ir.Program, asm.Image]:
    """The synthetic program lifted from `NATIVE_REGION`, and its assembled image."""
    base = NATIVE_BASE

    def read(address: int) -> int:
        offset = address - base
        return NATIVE_REGION[offset] if 0 <= offset < len(NATIVE_REGION) else SENTINEL

    body0, end0 = lift.routine(read, base, ROW)
    body1, _ = lift.routine(read, base + 0x10, ROW)
    items: list[ir.Item] = [
        ir.Routine("base_0", body0, NATIVE_REGION[end0 - base : 0x10], base),
        ir.Routine("base_1", body1, b"", base + 0x10),
        ir.Data("route", NATIVE_REGION[0x20:0x28], {"route": 0}, base + 0x20),
        ir.Table("base_l", ["base_0", "base_1"], base + 0x28),
        ir.Table("walk_l", ["route", None], base + 0x30),
        ir.Header("h0", ["base_l", None, "walk_l"], tuple(range(17)), base + 0x38),
        ir.Blob(NATIVE_REGION[0x44:0x4C], base + 0x44),
    ]
    program = ir.Program(ROW, base, items, base + len(NATIVE_REGION))
    return program, asm.assemble(program)


TWO_HEADER_ROW = 0x2A
"""The species row of `two_header_program`."""
TWO_HEADER_BASE = int(addresses.AI_OVERLAY) + 0x1000
"""Where `two_header_program`'s native region sits."""
TWO_HEADER_REGION = (
    bytes.fromhex("0500010005000200ff00")  # r0: two enters and an end
    + bytes(6)
    + words_text([TWO_HEADER_BASE, 0])  # base_l: r0 and an empty slot
    + words_text([TWO_HEADER_BASE + 0x10, TWO_HEADER_BASE + 0x10])  # h0 and h1
)
"""The bytes `two_header_program` is lifted from."""


def two_header_program() -> tuple[ir.Program, asm.Image]:
    """Two headers over one list, for map types 0-4 and 5-16, and its assembled image."""
    base = TWO_HEADER_BASE

    def read(address: int) -> int:
        offset = address - base
        return TWO_HEADER_REGION[offset] if 0 <= offset < len(TWO_HEADER_REGION) else SENTINEL

    body, end = lift.routine(read, base, TWO_HEADER_ROW)
    items: list[ir.Item] = [
        ir.Routine("r0", body, TWO_HEADER_REGION[end - base : 0x10], base),
        ir.Table("base_l", ["r0", None], base + 0x10),
        ir.Header("h0", ["base_l"], tuple(range(5)), base + 0x18),
        ir.Header("h1", ["base_l"], tuple(range(5, VARIANTS)), base + 0x1C),
    ]
    program = ir.Program(TWO_HEADER_ROW, base, items, base + len(TWO_HEADER_REGION))
    return program, asm.assemble(program)


def edited_program() -> tuple[ir.Program, asm.Image]:
    """The program with a new enter in front of base_0, which moves its other instructions."""
    program, _ = sample_program()
    edit.put(program, "base_0", [edit.insn("enter", 0, 9, 0)], 0)
    return program, asm.assemble(program)


def poke_bytes(raw: bytes, offset: int, value: int, size: int = 4) -> bytes:
    """`raw` with `value` written little-endian over `size` bytes at `offset`."""
    out = bytearray(raw)
    out[offset : offset + size] = value.to_bytes(size, "little")
    return bytes(out)
