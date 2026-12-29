# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The C overlay relocator (src/core/ovl_reloc.cpp) against mhfu.reloc, byte for byte."""

import ctypes
import random
import struct

import pytest
from mhfu import files, reloc
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import overlay_image, words_text
from modkit_testing import mips as asm

LOAD = 0x0012_0180
CODE = LOAD + TEXT + 0x40
BELOW = LOAD - 0x5080  # the em overlays' neighbour: game_sub's bss ends at their load address
DELTAS = (0x10000, -0x30000, 0xB00000)
DIRTY, GUARD = 0xA5A5_A5A5, 16


class Stats(ctypes.Structure):
    """mhfu_ovl_reloc_stats_t"""

    _fields_ = [
        ("ok", ctypes.c_int),
        ("n_jump", ctypes.c_uint32),
        ("n_hi", ctypes.c_uint32),
        ("n_data", ctypes.c_uint32),
        ("new_base", ctypes.c_uint32),
    ]


@pytest.fixture(scope="module")
def relocate(host_lib):
    """relocate(image, delta, room) -> (moved bytes or None, Stats), from the C with room bytes of
    scratch (default: what it asks for), dirty before and guarded behind."""
    lib = host_lib("src/core/ovl_reloc.cpp")
    relocate_func = lib.mhfu_ovl_relocate
    relocate_func.restype = Stats
    relocate_func.argtypes = [
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    lib.mhfu_ovl_scratch_size.restype = ctypes.c_uint32

    def run(image: bytes, delta: int, room: int | None = None) -> tuple[bytes | None, Stats]:
        buffer = ctypes.create_string_buffer(image, len(image))
        size = lib.mhfu_ovl_scratch_size(len(Overlay(image).text)) if room is None else room
        scratch = (ctypes.c_uint32 * (size // 4 + GUARD))(*[DIRTY] * (size // 4 + GUARD))
        status = relocate_func(buffer, len(image), delta, scratch, size)
        assert scratch[-GUARD + 1 :] == [DIRTY] * (GUARD - 1)
        return (buffer.raw[: len(image)] if status.ok else None), status

    return run


def python(overlay: Overlay, delta: int) -> bytes | None:
    try:
        return reloc.relocate(overlay, delta)
    except ValueError:
        return None


def build(words: list[int], data: list[int], bss: int, ctors=(0, 0), padding=0) -> bytes:
    text = words_text(words, lead=0x40)
    raw = struct.pack(f"<{len(data)}I", *data)
    return overlay_image("", text, raw, load=LOAD, bss=bss, ctors=ctors, tail=bytes(padding)).file


def rules() -> tuple[bytes, int]:
    """One reference of each kind the relocator must get right, and the footprint's end."""
    data_at = CODE + 4 * 16
    stop = data_at + 16 + 0x20  # data, then bss
    words = [
        asm.lui("a0", asm.hi(BELOW)),  # 0 below the load address: stays
        asm.lw("a1", asm.lo(BELOW), "a0"),
        asm.lui("v0", asm.hi(stop - 4)),  # 2 the bss's last word: moves
        asm.sw("zero", asm.lo(stop - 4), "v0"),
        asm.lui("v1", asm.hi(stop + 0x100)),  # 4 past the bss, in the file's padding: stays
        asm.lw("a2", asm.lo(stop + 0x100), "v1"),
        asm.beq("a1", "zero", CODE + 4 * 10, CODE + 4 * 6, likely=True),
        asm.lui("t0", asm.hi(data_at)),  # 7 only on the taken path: pairs at the target
        asm.jal(CODE + 4 * 14),  # 8 into the image: moves
        asm.NOP,
        asm.lw("a3", asm.lo(data_at), "t0"),  # 10
        asm.j(LOAD - 0x100),  # 11 out of it: stays
        asm.NOP,
        asm.NOP,
        asm.RET,  # 14
        asm.NOP,
    ]
    data = [data_at + 8, BELOW, stop, CODE]
    return build(words, data, 0x20, ctors=(data_at + 16, data_at + 16), padding=0x680), stop


def test_rules(relocate):
    image, stop = rules()
    overlay, delta = Overlay(image), 0x20000
    moved, status = relocate(image, delta)
    assert moved == python(overlay, delta)
    before, after = (struct.unpack_from("<16I", blob, TEXT + 0x40) for blob in (image, moved))
    assert [index for index in range(16) if before[index] != after[index]] == [2, 7, 8]
    assert after[2] == before[2] + (delta >> 16) and after[7] == before[7] + (delta >> 16)
    assert after[8] == asm.jal(CODE + 4 * 14 + delta)
    assert (status.n_jump, status.n_hi, status.n_data, status.new_base) == (1, 2, 2, LOAD + delta)
    there = Overlay(moved)
    assert there.ctors == range(overlay.ctors.start + delta, overlay.ctors.stop + delta)
    assert there.bss.stop == stop + delta


def test_scratch(relocate):
    image, _ = rules()
    marks = len(Overlay(image).text) // 4 + 1
    assert relocate(image, 0x20000, marks - 1)[0] is None
    assert relocate(image, 0x20000, marks)[0] is None  # room for no branch
    assert relocate(image, 0x20000, marks + 2048)[0] == python(Overlay(image), 0x20000)


def test_rejects(relocate):
    image, _ = rules()
    assert relocate(image, 0x8000)[0] is None
    lui = asm.lui("a0", asm.hi(LOAD))  # forms the load address and one below it
    torn = build([lui, asm.addiu("a1", "a0", asm.lo(LOAD)), asm.lw("a2", -0x80, "a0")], [], 0)
    assert python(Overlay(torn), 0x10000) is None
    assert relocate(torn, 0x10000)[0] is None


REGS = ["zero", "at", "v0", "v1", "a0", "a1", "t0", "s0", "gp", "sp", "ra", "t9"]


def program(rng: random.Random, count: int = 300) -> bytes:
    """Random code over what the walk tracks: luis and lo pairs, moves, likely and plain
    branches, calls, returns, prologues; addresses around the footprint's edges."""
    stop = CODE + 4 * count + 128 + 0x100
    marks = [BELOW, LOAD - 4, LOAD, CODE + 8, CODE + 4 * count + 12, stop - 4, stop, stop + 0x680]

    def reg() -> str:
        return rng.choice(REGS)

    def addr() -> int:
        return rng.choice(marks) + rng.choice([0, 0, 4, -8, 0x7FF0])

    def code() -> int:
        return CODE + 4 * rng.randrange(-2, count + 2)

    words = []
    for index in range(count):
        address, roll = CODE + 4 * index, rng.random()
        if roll < 0.18:
            word = asm.lui(reg(), asm.hi(addr()))
        elif roll < 0.30:
            word = asm.addiu(reg(), reg(), asm.lo(addr()))
        elif roll < 0.38:
            word = rng.choice([asm.lw, asm.lbu, asm.lhu, asm.sw, asm.sb])(
                reg(), asm.lo(addr()), reg()
            )
        elif roll < 0.42:
            word = asm.ori(reg(), reg(), addr() & 0xFFFF)
        elif roll < 0.50:
            word = rng.choice([asm.addu, asm.or_])(reg(), reg(), rng.choice([reg(), "zero"]))
        elif roll < 0.62:
            branch = rng.choice([asm.beq, asm.bne])
            word = branch(
                reg(), rng.choice([reg(), "zero"]), code(), address, likely=rng.random() < 0.4
            )
        elif roll < 0.66:
            word = asm.beq("zero", "zero", code(), address)
        elif roll < 0.70:
            word = asm.RET
        elif roll < 0.74:
            word = asm.jal(rng.choice([code(), LOAD - 0x100, addr() & ~3]))
        elif roll < 0.77:
            word = asm.j(rng.choice([code(), LOAD - 0x100]))
        elif roll < 0.80:
            word = rng.choice([asm.jalr, asm.jr])(reg())
        elif roll < 0.84:
            word = asm.addiu("sp", "sp", -0x20)
        elif roll < 0.88:
            word = asm.sll(reg(), reg(), 2)
        elif roll < 0.91:
            word = asm.mtc1(reg(), 12)
        else:
            word = asm.NOP
        words.append(word)
    data = [rng.choice([addr(), rng.getrandbits(32)]) & 0xFFFF_FFFF for _ in range(32)]
    end = CODE + 4 * count + 128
    ctors = rng.choice([(end - 8, end), (end, end), (0, 0)])
    return build(words, data, 0x100, ctors, padding=rng.choice([0, 0x680]))


def test_random_programs(relocate):
    moved = 0
    for seed in range(200):
        image = program(random.Random(seed))
        for delta in (0x20000, -0x10000):
            expected = python(Overlay(image), delta)
            assert relocate(image, delta)[0] == expected, f"seed {seed} delta {delta:#x}"
            moved += expected is not None
    assert moved > 250  # most programs relocate; the rest are torn in both


def check(relocate, overlay: Overlay) -> None:
    where = reloc.sites(overlay)
    for delta in DELTAS:
        moved, status = relocate(overlay.file, delta)
        assert moved == reloc.relocate(overlay, delta, where), f"{overlay.name} by {delta:#x}"
        counts = tuple(map(len, (where.jumps, where.his, where.words)))
        assert (status.n_jump, status.n_hi, status.n_data) == counts


@pytest.mark.parametrize("species", files.EM_SPECIES)
def test_em_overlays(relocate, game, species):
    check(relocate, game.species_overlay(species))


def test_stage_overlays(relocate, game):
    for stage in files.STAGES:
        check(relocate, game.overlay(files.stage_overlay(stage)))
