# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import gc
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from mhfu import files
from mhfu.memory import Image, Unmapped
from mhfu.mips import (
    EQUALITY_BRANCHES,
    IMMEDIATE_OPS,
    REGISTER_OPS,
    SHIFT_OPS,
    SIGN_BRANCHES,
    WORD_MASK,
    Code,
    Fpr,
    Gpr,
    decode,
    float_of,
    is_prologue,
    move_source,
    signed,
    word_of,
    writes,
)
from modkit_testing import mips as asm
from rabbitizer import InstrId, Instruction

BASE = 0x0010_0000
PROLOGUE = asm.PROLOGUE


def build(*words, data=b""):
    blob = struct.pack(f"<{len(words)}I", *words) + data
    return Code(Image(blob, BASE), range(BASE, BASE + 4 * len(words)))


def word_address(index):
    return BASE + 4 * index


def test_decode_fields():
    ins = decode(asm.li("a1", -2), BASE)
    assert ins.rt == Gpr.a1 and ins.getProcessedImmediate() == -2
    assert is_prologue(decode(PROLOGUE, BASE))
    assert not is_prologue(decode(asm.addiu("sp", "sp", 0x10), BASE))
    assert writes(decode(asm.jal(BASE), BASE), Gpr.ra)
    assert writes(decode(asm.mtc1("at", 12), BASE), Fpr.fa0)
    assert move_source(decode(asm.or_("a0", "s0", "zero"), BASE)) == Gpr.s0  # or: the move pseudo
    assert move_source(decode(asm.addu("a0", "zero", "s1"), BASE)) == Gpr.s1


def test_functions():
    code = build(
        PROLOGUE,  # 0 caller
        asm.jal(word_address(6)),
        asm.NOP,
        *asm.EPILOGUE,
        asm.NOP,  # 5 padding
        asm.RET,  # 6 leaf, found by the jal
        asm.li("v0", 1),
        asm.lui("v1", 1),  # 8 scheduled ahead of its prologue
        PROLOGUE,
        asm.RET,
        asm.NOP,
    )
    assert code.entries == (word_address(0), word_address(6), word_address(8))
    assert code.function(word_address(2)) == range(word_address(0), word_address(6))
    assert code.function(word_address(9)) == range(word_address(8), word_address(12))
    with pytest.raises(Unmapped):
        code.instruction_at(word_address(12))


def test_tail_called_function():
    code = build(
        PROLOGUE,
        asm.li("v0", 1),
        asm.li("v1", 2),  # 2
        asm.j(word_address(2)),  # into the middle of a run: not a call
        asm.NOP,
        asm.j(word_address(8)),  # a tail call to the next function
        asm.addiu("sp", "sp", 0x10),
        asm.NOP,  # padding
        asm.RET,  # 8 reached only by the j
        asm.NOP,
    )
    assert code.entries == (word_address(0), word_address(8))


def test_second_frame_is_not_a_function():
    code = build(
        PROLOGUE,
        asm.beq("a0", "zero", word_address(3), word_address(1)),
        asm.NOP,
        PROLOGUE,  # 3 a branch target: inside the function
        asm.RET,
        asm.NOP,
    )
    assert code.entries == (word_address(0),)


def test_pairs():
    code = build(
        asm.lui("a0", 0x0012),
        asm.addiu("a0", "a0", -0x10),
        asm.lw("a1", 8, "a0"),  # a0 now holds the address: a struct offset, not a %lo
        asm.lui("t0", 0x0013),
        asm.lw("a2", 0x20, "t0"),  # one lui shared by two loads
        asm.lw("a3", 0x24, "t0"),
        asm.lui("v0", 0x4270),
        asm.ori("v0", "v0", 0x1234),  # a constant
        asm.RET,
        asm.NOP,
    )
    found = {(pair.lui_address, pair.low_address, pair.value) for pair in code.pairs}
    assert found == {
        (word_address(0), word_address(1), 0x0011_FFF0),
        (word_address(3), word_address(4), 0x0013_0020),
        (word_address(3), word_address(5), 0x0013_0024),
        (word_address(6), word_address(7), 0x4270_1234),
    }


def pairs_of(*words):
    code = build(*words)
    return sorted((pair.lui_address, pair.low_address, pair.value) for pair in code.pairs)


def test_pair_through_branch():
    found = pairs_of(
        asm.lui("t0", 0x0012),
        asm.beq("a0", "zero", word_address(6), word_address(1)),
        asm.NOP,
        asm.lw("a1", 0x20, "t0"),
        asm.RET,
        asm.NOP,
        asm.lw("a2", 0x24, "t0"),  # 6 the branch target, after the return
        asm.RET,
        asm.NOP,
    )
    assert found == [
        (word_address(0), word_address(3), 0x0012_0020),
        (word_address(0), word_address(6), 0x0012_0024),
    ]


def test_call_clobbers():
    def after_a_call(register):
        return pairs_of(
            asm.lui(register, 0x0012),
            asm.jal(word_address(8)),
            asm.NOP,
            asm.lw("a1", 0x20, register),
            asm.RET,
            asm.NOP,
        )

    assert after_a_call("t0") == []
    assert after_a_call("s0") == [(word_address(0), word_address(3), 0x0012_0020)]


def test_tail_jump_resets():
    found = pairs_of(
        asm.lui("s0", 0x0012),
        asm.j(word_address(40)),
        asm.NOP,
        asm.lw("a1", 0x20, "s0"),
        asm.RET,
        asm.NOP,
    )
    assert found == []


def test_a_return_forgets_the_registers():
    found = pairs_of(
        asm.lui("s0", 0x0012),
        asm.RET,
        asm.NOP,
        asm.lw("a1", 0x20, "s0"),
        asm.RET,
        asm.NOP,
    )
    assert found == []


def test_branch_before_start():
    found = pairs_of(
        PROLOGUE,
        asm.lui("t0", 0x0012),
        asm.beq("a0", "zero", word_address(0) - 8, word_address(2)),
        asm.NOP,
        asm.lw("a1", 0x20, "t0"),
        asm.RET,
        asm.NOP,
    )
    assert found == [(word_address(1), word_address(4), 0x0012_0020)]


def switch_code(bias):
    table = word_address(16)
    words = [
        PROLOGUE,
        *asm.switch_dispatch(word_address(1), 0x298, 3, table, word_address(13), first=bias),
        *asm.EPILOGUE,  # 13 default and every case
        asm.NOP,
    ]
    return build(
        *words,
        data=struct.pack("<4I", word_address(13), word_address(13), word_address(13), 0xFFFF),
    )


@pytest.mark.parametrize("bias", [0, 2])
def test_switch(bias):
    code = switch_code(bias)
    switch = code.switch(word_address(11))
    assert switch is not None
    assert (
        switch.table == word_address(16)
        and switch.targets == (word_address(13),) * 3
        and switch.first == bias
    )
    assert switch.operand is not None and switch.operand.getProcessedImmediate() == 0x298
    assert word_address(13) in code.labels
    assert all(call.site != word_address(11) for call in code.calls)
    assert code.table(word_address(10)) == word_address(16)  # lw v1, 0(table + index)


def test_constant_arguments():
    code = build(
        PROLOGUE,
        asm.li("a1", 5),
        asm.lui("a2", 0x0012),
        asm.addiu("a2", "a2", 0x40),
        asm.addu("s0", "a1", "zero"),  # 4 a move
        asm.jal(word_address(20)),
        asm.li("a3", 7),  # 6 the delay slot runs before the call
        asm.addu("a1", "s0", "zero"),
        asm.jal(word_address(20)),
        asm.NOP,
        asm.lui("at", 0x4270),
        asm.mtc1("at", 12),
        asm.jal(word_address(20)),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    assert code.constant(word_address(5), Gpr.a1) == 5
    assert code.constant(word_address(5), Gpr.a2) == 0x0012_0040
    assert code.constant(word_address(5), Gpr.a3) == 7
    assert code.source(word_address(5), Gpr.a3) == code.instruction_at(word_address(6))
    assert code.constant(word_address(8), Gpr.a1) == 5  # s0 survives the call
    assert code.constant(word_address(8), Gpr.a2) is None  # a2 does not
    assert code.source(word_address(8), Gpr.a2) == code.instruction_at(word_address(5))
    assert code.constant(word_address(12), Fpr.fa0) == 0x4270_0000
    assert code.constant(word_address(5), Gpr.a0) is None  # from the caller


def test_constant_stops_at_a_label():
    code = build(
        PROLOGUE,
        asm.li("a1", 1),
        asm.beq("a0", "zero", word_address(5), word_address(2)),
        asm.NOP,
        asm.li("a1", 2),
        asm.jal(word_address(8)),  # 5 reached with a1 = 1 or 2
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    assert code.constant(word_address(5), Gpr.a1) is None
    assert code.constant(word_address(4), Gpr.a1) == 1  # past the branch, on its fall-through


def test_virtual_call_after_a_label():
    code = build(
        PROLOGUE,
        asm.beq(
            "a1", "zero", word_address(4), word_address(1), likely=True
        ),  # the vptr loads on both paths
        asm.lw("t9", 0, "a0"),
        asm.lw("t9", 0, "a0"),
        asm.lw("t9", 0x28, "t9"),  # 4
        asm.jalr("t9"),
        asm.NOP,
        asm.RET,
        asm.NOP,
    )
    (call,) = code.calls
    assert (call.site, call.slot) == (word_address(5), 0x28)


def test_calls():
    code = build(
        PROLOGUE,
        asm.lw("t9", 0, "a0"),
        asm.lw("t9", 0x88, "t9"),
        asm.jalr("t9"),
        asm.NOP,
        asm.jal(word_address(9)),
        asm.NOP,
        asm.j(word_address(9)),  # a tail call
        asm.NOP,
        asm.RET,  # 9
        asm.NOP,
    )
    virtual, direct, tail = code.calls
    assert (virtual.site, virtual.slot, virtual.target) == (word_address(3), 0x88, None)
    assert (direct.target, direct.link) == (word_address(9), True)
    assert (tail.target, tail.link) == (word_address(9), False)
    assert code.callers(word_address(9)) == [word_address(5), word_address(7)]


def test_game_code(game):
    for species in files.EM_SPECIES:
        ovl = game.species_overlay(species)
        code = Code(ovl, ovl.text)
        assert all(ins.isValid() for ins in code)
        assert set(code.entries) >= {
            call.target for call in code.calls if call.link and call.target in ovl.text
        }
        for switch in code.switches.values():
            assert switch.targets and all(
                target in code.function(switch.jump_address) for target in switch.targets
            )


PACKAGES = Path(__file__).resolve().parents[2]


def test_hashing_an_enum_keeps_no_memory():
    keys = {Gpr.a0: 1}
    gc.collect()
    before = sys.getallocatedblocks()
    for _ in range(10_000):
        keys.get(Gpr.a1)
        hash(InstrId.cpu_sb)
    gc.collect()
    assert sys.getallocatedblocks() - before < 100


def test_an_operand_finds_its_register_key():
    ins = Instruction(0x8FA40010)  # lw a0, 0x10(sp)
    assert {Gpr.a0: 1}[ins.rt] == 1 and ins.uniqueId in {InstrId.cpu_lw}


def test_every_module_that_imports_rabbitizer_loads_the_hash():
    names = []
    for path in sorted(PACKAGES.glob("*/src/**/*.py")):
        if re.search(r"^(import|from) rabbitizer", path.read_text(encoding="utf-8"), re.M):
            src = next(parent for parent in path.parents if parent.name == "src")
            names.append(
                ".".join(x for x in path.relative_to(src).with_suffix("").parts if x != "__init__")
            )
    assert names
    for (
        module_name
    ) in names:  # each alone: once any has loaded mhfu.mips the rest would pass for free
        check = f"import importlib, sys; importlib.import_module({module_name!r}); "
        check += "assert 'mhfu.mips' in sys.modules"
        subprocess.run([sys.executable, "-c", check], check=True)


def test_words_as_values():
    assert (signed(0xFFFFFFFE), signed(5), signed(-1)) == (-2, 5, -1)
    assert float_of(0x3FC00000) == 1.5 and word_of(1.5) == 0x3FC00000
    assert float_of(word_of(0.1)) != 0.1 and word_of(float_of(0x12345678)) == 0x12345678


def test_alu_tables():
    assert IMMEDIATE_OPS[InstrId.cpu_addiu](0xFFFFFFFF, 2) == 1
    assert IMMEDIATE_OPS[InstrId.cpu_sltiu](0xFFFFFFFF, -1) == 0 and (
        IMMEDIATE_OPS[InstrId.cpu_slti](0xFFFFFFFF, 0) == 1
    )
    assert REGISTER_OPS[InstrId.cpu_nor](0xF0, 0x0F) & WORD_MASK == 0xFFFFFF00
    assert REGISTER_OPS[InstrId.cpu_sltu](0x1_0000_0001, 2) == 1
    assert REGISTER_OPS[InstrId.cpu_sllv](33, 3) == 6
    assert REGISTER_OPS[InstrId.r4000allegrex_srlv](28, -1) == 0xF
    assert REGISTER_OPS[InstrId.cpu_srav](1, -8) == -4
    assert SHIFT_OPS[InstrId.cpu_srl](-1, 28) == 0xF and SHIFT_OPS[InstrId.cpu_sra](-8, 1) == -4
    assert EQUALITY_BRANCHES[InstrId.cpu_beqz] and not EQUALITY_BRANCHES[InstrId.cpu_bnez]
    taken, when, otherwise = SIGN_BRANCHES[InstrId.cpu_bltz]
    assert taken(-1) and not taken(0) and (when, otherwise) == ("<0", ">=0")


@pytest.mark.parametrize(
    ("encode", "result"), [(asm.sll, 0xFFFFFF00), (asm.srl, 0x0FFFFFFF), (asm.sra, 0xFFFFFFFF)]
)
def test_decoded_shifts(encode, result):
    shift = decode(encode("a1", "v0", 4), BASE)
    assert SHIFT_OPS[shift.uniqueId](-16, shift.sa) & WORD_MASK == result
