# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The resident-file table: which files the game holds, and where."""

from __future__ import annotations

from . import addresses, files
from .memory import Image, Memory
from .views import View, ptr, u16

__all__ = ["FREE_FILE", "LOADED", "ResourceSlot", "resident_files"]

FREE_FILE = 0xFFFF
"""RESOURCE_SLOT.FILE_ID of a free slot."""
LOADED = 0x0002
"""RESOURCE_SLOT.FLAGS bit of a slot whose file is in."""


class ResourceSlot(View):
    """One row of the resident-file table."""

    struct = addresses.RESOURCE_SLOT
    flags = u16(addresses.RESOURCE_SLOT.FLAGS)
    file_id = u16(addresses.RESOURCE_SLOT.FILE_ID)
    """Engine file id; `files` ids are ENGINE_SKEW lower."""
    data = ptr(addresses.RESOURCE_SLOT.DATA)


def resident_files(mem: Memory) -> dict[int, ResourceSlot]:
    """The loaded files by extracted file id: slots flagged LOADED, with a buffer. A copy, read
    in one go: on a running game every read stops the CPU for some 10 ms."""
    base = mem.u32(addresses.RESOURCE_TABLE)
    if not base:
        return {}
    step = addresses.RESOURCE_SLOT.step
    table = Image(mem.read(base, addresses.RESOURCE_SLOTS * step), base)
    out = {}
    for slot_index in range(addresses.RESOURCE_SLOTS):
        slot = ResourceSlot(table, base + slot_index * step)
        if slot.file_id != FREE_FILE and slot.data and slot.flags & LOADED:
            out[slot.file_id - files.ENGINE_SKEW] = slot
    return out
