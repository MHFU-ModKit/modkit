# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a species number stands for: whose code it runs and what it is called. Its rows in the
game's tables are its own number's.

A port's hit block, led to by its row, names the port: `read_block`.
"""

from __future__ import annotations

import difflib

from . import addresses
from .files import em_label
from .memory import Memory, Unmapped
from .views import View, u16, u32

__all__ = [
    "SPECIES_IDS",
    "SPECIES_NAMES",
    "HitBlock",
    "family",
    "name",
    "read_block",
    "species_id",
    "species_label",
]


def _named(suffix: str) -> dict[int, str]:
    table = addresses.table().addresses
    return {
        int(value): name.removesuffix(suffix)
        for name, value in table.items()
        if name.endswith(suffix)
    }


SPECIES_NAMES = {value: name.replace("_", " ").title() for value, name in _named("_VTABLE").items()}
"""Entity vtable -> name; the vtable tells a species apart better than ENTITY.SPECIES."""

SPECIES_IDS = {
    0x01: "Rathian",
    0x05: "Bullfango",
    0x06: "Yian Kut-Ku",
    0x08: "Cephadrome",
    0x0B: "Rathalos",
    0x0E: "Diablos",
    0x0F: "Khezu",
    0x11: "Gravios",
    0x13: "Vespoid",
    0x14: "Gypceros",
    0x15: "Plesioth",
    0x16: "Basarios",
    0x1A: "Monoblos",
    0x1B: "Velocidrome",
    0x1C: "Gendrome",
    0x1F: "Iodrome",
    0x21: "Kirin",
    0x23: "Giaprey",
    0x25: "Pink Rathian",
    0x26: "Blue Yian Kut-Ku",
    0x27: "Purple Gypceros",
    0x28: "Yian Garuga",
    0x29: "Silver Rathalos",
    0x2A: "Gold Rathian",
    0x2B: "Black Diablos",
    0x2D: "Red Khezu",
    0x2E: "Green Plesioth",
    0x2F: "Black Gravios",
    0x30: "Daimyo Hermitaur",
    0x31: "Azure Rathalos",
    0x33: "Blangonga",
    0x34: "Congalala",
    0x35: "Rajang",
    0x3D: "Blango",
    0x43: "Shogun Ceanataur",
    0x45: "Anteka",
    0x46: "Popo",
    0x4B: "Tigrex",
    0x4C: "Akantor",
    0x4D: "Giadrome",
    0x51: "Nargacuga",
}
"""ENTITY.SPECIES (the em id) -> name, for the ids checked in the game."""


def family(number: int) -> int:
    """The species whose code, overlay and disc tables `number` runs with."""
    return addresses.OWN_SPECIES_FAMILY if number == addresses.OWN_SPECIES else number


class HitBlock(View):
    """The HIT_BLOCK at `base`."""

    struct = addresses.HIT_BLOCK
    canary = u32(addresses.HIT_BLOCK.CANARY)
    size = u32(addresses.HIT_BLOCK.BYTES)
    attacks = u16(addresses.HIT_BLOCK.ATTACKS)
    sets = u16(addresses.HIT_BLOCK.SETS)

    @property
    def port(self) -> str:
        """The port's name."""
        count = addresses.HIT_BLOCK.NAME.count or 0
        return self.mem.cstr(self.base + addresses.HIT_BLOCK.NAME, count)


def read_block(mem: Memory, number: int) -> HitBlock | None:
    """The block the hurtbox pointer of `number`'s species row leads into, else None."""
    row = addresses.SPECIES_TABLE + number * addresses.SPECIES.stride
    try:
        hurtboxes = mem.u32(row + addresses.SPECIES.HURTBOX_SET)
        if hurtboxes not in addresses.RAM:
            return None
        start = max(addresses.RAM.start, hurtboxes - addresses.RESERVED_BYTES) & ~3
        held = mem.read(start, hurtboxes - start)
    except Unmapped:
        return None
    canary = int(addresses.BLOCK_CANARY).to_bytes(4, "little")
    at = len(held)
    while (at := held.rfind(canary, 0, at)) >= 0:
        block = HitBlock(mem, start + at)
        if (
            at % 4 == 0
            and hurtboxes < block.base + block.size <= block.base + addresses.RESERVED_BYTES
        ):
            return block
    return None


def name(number: int, vtable: int = 0, mem: Memory | None = None) -> str:
    """What to show for a monster of `number` and class `vtable`: the port's name where `mem`
    holds its block, else the game's."""
    if mem is not None and (block := read_block(mem, number)) is not None:
        return block.port
    if number == addresses.OWN_SPECIES:
        return f"port ({SPECIES_IDS[family(number)]})"
    return SPECIES_NAMES.get(vtable) or SPECIES_IDS.get(number) or em_label(number)


def species_label(number: int) -> str:
    """`SPECIES_IDS`'s name, else the number."""
    return SPECIES_IDS.get(number, str(number))


def _folded(name: str) -> str:
    return "".join(filter(str.isalnum, name.lower()))


def species_id(word: str) -> int:
    """A species by number or by its `SPECIES_IDS` name (the lowest of a shared one), spaces and
    dashes left out; ValueError lists the close names."""
    try:
        number = int(word, 0)
    except ValueError:
        ids = {_folded(name): number for number, name in reversed(SPECIES_IDS.items())}
        if _folded(word) in ids:
            return ids[_folded(word)]
        close = difflib.get_close_matches(_folded(word), ids, n=5, cutoff=0.5)
        near = ", ".join(SPECIES_IDS[ids[name]] for name in close) or "no name is close"
        raise ValueError(f"unknown monster {word!r}: {near} (or give its number)") from None
    if not 0 < number <= 0xFF:
        raise ValueError(f"unknown monster {word!r}: a number is 1..255")
    return number
