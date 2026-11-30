# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Move an MWo3 overlay to another address, so overlays built for one load address (all 17 em
overlays share one) can be resident side by side.

An overlay is copied to its fixed address with no relocation table, so its references are found
by analysis: j/jal targets, lui/lo pairs and data words that point into its own image, from
`load` to the end of its bss, plus the header's load address and ctor list. Below an em
overlay's load address lies game_sub's bss, not the overlay's: references there stay.

    moved = relocate(game.species_overlay(75), 0x100000)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .mips import Code, decode
from .overlay import Overlay

__all__ = ["footprint", "relocate", "sites"]

ALIGN = 0x10000
"""A delta must be a multiple of this: every %lo then stays as it is and only the luis change."""

HEADER_ADDRESSES = (0x08, 0x18, 0x1C)
"""Header words holding addresses: the load address and the ctor list's start and end."""

_TARGET = 0x03FF_FFFF  # the instruction-index field of j and jal
_IMMEDIATE = 0xFFFF


@dataclass(frozen=True)
class Sites:
    """What a move rewrites, by address."""

    jumps: tuple[int, ...]
    his: tuple[int, ...]
    words: tuple[int, ...]


def footprint(overlay: Overlay) -> range:
    """The overlay's own memory: its image and bss."""
    return range(overlay.load, overlay.bss.stop)


def sites(overlay: Overlay, code: Code | None = None) -> Sites:
    """Every reference into the footprint; raises ValueError if a lui serves one inside and one
    outside, which no single delta can keep both right."""
    code = code or Code(overlay, overlay.text)
    foot = footprint(overlay)
    jumps = [
        instruction.vram
        for instruction in code
        if instruction.isJumpWithAddress() and instruction.getInstrIndexAsVram() in foot
    ]
    inside = {pair.lui_address for pair in code.pairs if pair.value in foot}
    torn = sorted(
        pair.lui_address
        for pair in code.pairs
        if pair.lui_address in inside and pair.value not in foot
    )
    if torn:
        raise ValueError(f"{overlay.name}: lui at 0x{torn[0]:08X} forms addresses in and out of it")
    words = [
        address
        for address in range(overlay.initialised.start, overlay.initialised.stop, 4)
        if overlay.u32(address) in foot
    ]
    return Sites(tuple(jumps), tuple(sorted(inside)), tuple(words))


def relocate(overlay: Overlay, delta: int, where: Sites | None = None) -> bytes:
    """The overlay file moved by `delta` bytes, its disc padding kept."""
    if delta % ALIGN:
        raise ValueError(f"delta 0x{delta:X} is not a multiple of 0x{ALIGN:X}")
    where = where or sites(overlay)
    out = bytearray(overlay.file)

    def put(address: int, word: int) -> None:
        struct.pack_into("<I", out, address - overlay.base, word & 0xFFFF_FFFF)

    for address in where.jumps:
        put(
            address,
            _with_target(
                overlay.u32(address),
                address,
                decode(overlay.u32(address), address).getInstrIndexAsVram() + delta,
            ),
        )
    for address in where.his:
        high_half = decode(overlay.u32(address), address).getProcessedImmediate()
        put(address, _with_immediate(overlay.u32(address), address, high_half + (delta >> 16)))
    for address in where.words:
        put(address, overlay.u32(address) + delta)
    foot = footprint(overlay)
    for offset in HEADER_ADDRESSES:
        value = overlay.u32(overlay.base + offset)
        if value in foot or value == foot.stop:  # an end may sit at the very end
            put(overlay.base + offset, value + delta)
    return bytes(out)


# rabbitizer only decodes, so the two field writes are checked by decoding them back
def _with_target(word: int, address: int, target: int) -> int:
    new = word & ~_TARGET | (target >> 2) & _TARGET
    if decode(new, address).getInstrIndexAsVram() != target:
        raise ValueError(f"0x{address:08X}: 0x{target:08X} is out of the jump's reach")
    return new


def _with_immediate(word: int, address: int, value: int) -> int:
    new = word & ~_IMMEDIATE | value & _IMMEDIATE
    if decode(new, address).getProcessedImmediate() != value & _IMMEDIATE:
        raise ValueError(f"0x{address:08X}: 0x{value:X} does not fit the immediate")
    return new
