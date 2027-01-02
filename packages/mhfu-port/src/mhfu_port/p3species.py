# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MHP3rd's species table, and the one script word the splice answers: what the AI script lifter
(`brain.p3`) and the hit walker (`p3hits`) both read, so neither imports the other.

    from mhfu_port.p3species import Species

    Species.read(extracted).slots[23]       # Brute Tigrex: one descriptor per overlay slot
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

from mhfu.files import ENGINE_SKEW, Extracted

__all__ = ["BLOCK", "GAME_TASK", "GLOBAL_540", "IDS", "Species", "low_hp", "wall"]

GAME_TASK = 99
"""MHP3rd's game_task.ovl, by extracted file id: the species table, and the lengths."""
SPECIES_TABLE = 0x09D78C04  # noaddr: MHP3rd game_task
IDS = range(1, 75)
"""The monster ids with a row in the species table; the records follow its last row."""
RESIDENT = 0xFFFF
"""The engine file id of a descriptor that sits in game_task."""
GLOBAL_540 = 2
"""The one value of the word `switch_global_540` reads that the donors' scripts test for."""
BLOCK = 0xA4
"""The species descriptor's pointer to its parameter block (the hit block's too)."""
WALL = 0x50
"""The descriptor's pointer to the ball walls hold off: its centre, then at `WALL_RADIUS` its
radius."""
WALL_RADIUS = 0x30
LOW_HP_ROW = 0x54
"""The block's pointer to the low-HP bytes."""
LOW_HP_AT = 4
"""The one of them that is the percent while `GLOBAL_540` holds; 2 with any other value."""


@dataclass(frozen=True)
class Slot:
    """One descriptor of a species: where it is and which overlay holds it."""

    addr: int
    """The species descriptor's address."""
    file: int
    """The extracted file of the overlay that holds it."""


@dataclass(frozen=True)
class Species:
    """The species table: each monster id's descriptors, one per overlay slot (m0, m1, ...)."""

    slots: Mapping[int, tuple[Slot, ...]]

    @classmethod
    def read(cls, extracted: Extracted) -> Species:
        """The table as `extracted` has it."""
        game_task = extracted.overlay(GAME_TASK)
        out: dict[int, tuple[Slot, ...]] = {}
        for ident in IDS:
            records, info = struct.unpack("<II", game_task.read(SPECIES_TABLE + 8 * ident, 8))
            pairs = [
                struct.unpack("<II", game_task.read(records + 8 * index, 8))
                for index in range(info & 0xFF if records else 0)
            ]
            out[ident] = tuple(
                Slot(addr, GAME_TASK if file == RESIDENT else file - ENGINE_SKEW)
                for addr, file in pairs
            )
        return cls(out)

    def descriptors(self, file: int) -> list[int]:
        """Every descriptor in that overlay, of all ids: they share lists and items."""
        return sorted(
            {slot.addr for slots in self.slots.values() for slot in slots if slot.file == file}
        )


def wall(extracted: Extracted, monster: int, slot: int = 0) -> tuple[float, ...]:
    """The ball walls hold off `monster`, as the game's own SPECIES.WALL has one."""
    found = Species.read(extracted).slots[monster][slot]
    overlay = extracted.overlay(found.file)
    ball = overlay.u32(found.addr + WALL)
    return struct.unpack("<5f", overlay.read(ball, 16) + overlay.read(ball + WALL_RADIUS, 4))


def low_hp(extracted: Extracted, monster: int, slot: int = 0) -> int:
    """The HP percent at or below which `monster` has little left; 0 for a species without one."""
    found = Species.read(extracted).slots[monster][slot]
    overlay = extracted.overlay(found.file)
    block = overlay.u32(found.addr + BLOCK)
    row = overlay.u32(block + LOW_HP_ROW) if block in overlay.initialised else 0
    return max(0, overlay.s8(row + LOW_HP_AT)) if row in overlay.initialised else 0
