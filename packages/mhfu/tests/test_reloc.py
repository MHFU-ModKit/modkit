# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import files, reloc
from mhfu.mips import Code
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm

LOAD = 0x0012_0180
CODE = LOAD + TEXT + 0x40
OUTSIDE = 0x0011_0000


def overlay():
    data_at = CODE + 4 * 16
    ptr, outside_address = data_at + 8, OUTSIDE + 0x760
    words = [
        asm.lui("a0", asm.hi(ptr)),
        asm.jal(CODE + 4 * 14),  # 1 into the image
        asm.addiu("a0", "a0", asm.lo(ptr)),
        asm.lui("v0", asm.hi(outside_address)),
        asm.jal(OUTSIDE),  # 4 out of it
        asm.lw("a1", asm.lo(outside_address), "v0"),  # below load: another overlay's bss
        asm.beq("a0", "zero", CODE + 4 * 10, CODE + 4 * 6, likely=True),
        asm.lui("v1", asm.hi(ptr)),  # 7 only on the taken path
        asm.RET,
        asm.NOP,
        asm.lw("a1", asm.lo(ptr), "v1"),  # 10 pairs with the lui in the branch-likely slot
        asm.RET,
        asm.NOP,
        asm.NOP,
        asm.RET,  # 14
        asm.NOP,
    ]
    text = bytes(0x40) + struct.pack(f"<{len(words)}I", *words)
    data = struct.pack("<4I", data_at + 12, OUTSIDE, 7, CODE)  # the last word: a ctor list
    ctors = (data_at + 12, data_at + 16)
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, len(text), len(data), 0x10, *ctors)
    return Overlay(header.ljust(TEXT, b"\0") + text + data, "em99.ovl")


def test_sites():
    built_overlay = overlay()
    sites = reloc.sites(built_overlay)
    assert sites.jumps == (CODE + 4,)
    assert sites.his == (CODE, CODE + 4 * 7)
    assert sites.words == (CODE + 4 * 16, CODE + 4 * 19)


def test_relocate():
    built_overlay, delta = overlay(), 0x20000
    moved = Overlay(reloc.relocate(built_overlay, delta))
    moves_by(built_overlay, moved, delta)
    calls = [
        insn.getInstrIndexAsVram() for insn in Code(moved, moved.text) if insn.isJumpWithAddress()
    ]
    assert calls == [CODE + 4 * 14 + delta, OUTSIDE]
    assert moved.load == LOAD + delta
    assert moved.ctors == range(built_overlay.ctors.start + delta, built_overlay.ctors.stop + delta)


def test_round_trip():
    built_overlay = overlay()
    assert reloc.relocate(built_overlay, 0) == built_overlay.file
    there = Overlay(reloc.relocate(built_overlay, -0x30000))
    assert reloc.relocate(there, 0x30000) == built_overlay.file
    with pytest.raises(ValueError):
        reloc.relocate(built_overlay, 0x8000)


def moves_by(built_overlay, moved, delta):
    """Every reference into the footprint moved by delta, nothing else changed."""
    foot = reloc.footprint(built_overlay)
    before, after = Code(built_overlay, built_overlay.text), Code(moved, moved.text)
    for before_pair, after_pair in zip(before.pairs, after.pairs, strict=True):
        assert (before_pair.lui_address + delta, before_pair.low_address + delta) == (
            after_pair.lui_address,
            after_pair.low_address,
        )
        assert after_pair.value == (
            before_pair.value + delta if before_pair.value in foot else before_pair.value
        )
    for address in range(built_overlay.initialised.start, built_overlay.initialised.stop, 4):
        word = built_overlay.u32(address)
        assert moved.u32(address + delta) == (word + delta if word in foot else word)


@pytest.mark.parametrize("species", files.EM_SPECIES[::4])
def test_em_overlays(game, species):
    built_overlay = game.species_overlay(species)
    moved = Overlay(reloc.relocate(built_overlay, 0x100000))
    moves_by(built_overlay, moved, 0x100000)
    assert reloc.relocate(moved, -0x100000) == built_overlay.file
