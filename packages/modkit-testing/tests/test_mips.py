# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from modkit_testing import mips as asm

rabbitizer = pytest.importorskip("rabbitizer")
Id, Gpr = rabbitizer.InstrId, rabbitizer.RegGprO32
BASE_ADDRESS = 0x0010_0000


def decode(word, opcode, address=BASE_ADDRESS, **regs):
    """The instruction, checked for `opcode`, no stray bits, and `regs` (rs, rt, rd)."""
    ins = rabbitizer.Instruction(word, address, category=rabbitizer.InstrCategory.R4000ALLEGREX)
    assert ins.isValid() and ins.uniqueId == opcode
    assert {reg: getattr(ins, reg) for reg in regs} == regs
    return ins


@pytest.mark.parametrize(
    ("word", "opcode", "regs", "imm"),
    [
        (asm.lui("a0", 0x1234), Id.cpu_lui, {"rt": Gpr.a0}, 0x1234),
        (asm.addiu("a1", "sp", -2), Id.cpu_addiu, {"rs": Gpr.sp, "rt": Gpr.a1}, -2),
        (asm.li("v1", 81), Id.cpu_addiu, {"rs": Gpr.zero, "rt": Gpr.v1}, 81),
        (asm.ori("v0", "a0", 0x8234), Id.cpu_ori, {"rs": Gpr.a0, "rt": Gpr.v0}, 0x8234),
        (asm.sltiu("at", "v0", 3), Id.cpu_sltiu, {"rs": Gpr.v0, "rt": Gpr.at}, 3),
        (asm.lw("t9", 0x88, "a0"), Id.cpu_lw, {"rs": Gpr.a0, "rt": Gpr.t9}, 0x88),
        (asm.lbu("v0", 0x298, "a0"), Id.cpu_lbu, {"rs": Gpr.a0, "rt": Gpr.v0}, 0x298),
        (asm.lhu("v0", 0xBC, "a0"), Id.cpu_lhu, {"rs": Gpr.a0, "rt": Gpr.v0}, 0xBC),
        (asm.sw("v0", -4, "sp"), Id.cpu_sw, {"rs": Gpr.sp, "rt": Gpr.v0}, -4),
        (asm.sb("a1", 0x280, "s0"), Id.cpu_sb, {"rs": Gpr.s0, "rt": Gpr.a1}, 0x280),
        (asm.sh("v1", 0xFF4, "a0"), Id.cpu_sh, {"rs": Gpr.a0, "rt": Gpr.v1}, 0xFF4),
    ],
)
def test_immediate(word, opcode, regs, imm):
    assert decode(word, opcode, **regs).getProcessedImmediate() == imm


@pytest.mark.parametrize(
    ("encode", "opcode"),
    [
        (asm.beq, Id.cpu_beq),
        (asm.bne, Id.cpu_bne),
        (lambda *args: asm.beq(*args, likely=True), Id.cpu_beql),
        (lambda *args: asm.bne(*args, likely=True), Id.cpu_bnel),
    ],
)
@pytest.mark.parametrize("target", [BASE_ADDRESS + 0x40, BASE_ADDRESS - 0x40])
def test_branch(encode, opcode, target):
    address = BASE_ADDRESS + 8
    ins = decode(encode("a0", "v1", target, address), opcode, address, rs=Gpr.a0, rt=Gpr.v1)
    assert ins.getBranchVramGeneric() == target


@pytest.mark.parametrize(("encode", "opcode"), [(asm.j, Id.cpu_j), (asm.jal, Id.cpu_jal)])
def test_jump(encode, opcode):
    assert decode(encode(BASE_ADDRESS + 0x40), opcode).getInstrIndexAsVram() == BASE_ADDRESS + 0x40


@pytest.mark.parametrize(
    ("word", "opcode", "regs"),
    [
        (asm.addu("v1", "v0", "a1"), Id.cpu_addu, {"rd": Gpr.v1, "rs": Gpr.v0, "rt": Gpr.a1}),
        (asm.or_("a0", "s0", "v0"), Id.cpu_or, {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0}),
        (asm.jr("t9"), Id.cpu_jr, {"rs": Gpr.t9}),
        (asm.RET, Id.cpu_jr, {"rs": Gpr.ra}),
        (asm.jalr("t9"), Id.cpu_jalr, {"rd": Gpr.ra, "rs": Gpr.t9}),
    ],
)
def test_register(word, opcode, regs):
    decode(word, opcode, **regs)


def test_float_compare_and_branch():
    less_than, less_equal = (
        decode(asm.c_lt_s(0, 20), Id.cpu_c_lt_s),
        decode(asm.c_le_s(0, 20), Id.cpu_c_le_s),
    )
    assert (
        (less_than.fs.value, less_than.ft.value)
        == (less_equal.fs.value, less_equal.ft.value)
        == (0, 20)
    )
    address = BASE_ADDRESS + 8
    for encode, opcode in ((asm.bc1t, Id.cpu_bc1t), (asm.bc1f, Id.cpu_bc1f)):
        assert (
            decode(encode(BASE_ADDRESS + 0x40, address), opcode, address).getBranchVramGeneric()
            == BASE_ADDRESS + 0x40
        )
        assert (
            decode(encode(BASE_ADDRESS - 0x40, address), opcode, address).getBranchVramGeneric()
            == BASE_ADDRESS - 0x40
        )


def test_shift_cop1_nop():
    assert decode(asm.sll("v1", "v0", 2), Id.cpu_sll, rd=Gpr.v1, rt=Gpr.v0).sa == 2
    assert decode(asm.mtc1("at", 12), Id.cpu_mtc1, rt=Gpr.at).fs.value == 12
    decode(asm.NOP, Id.cpu_nop)


@pytest.mark.parametrize("value", [0x0012_0040, 0x0010_8010, 0x0011_FFF0])
def test_hi_lo(value):
    upper = decode(asm.lui("a0", asm.hi(value)), Id.cpu_lui).getProcessedImmediate()
    lower = decode(asm.addiu("a0", "a0", asm.lo(value)), Id.cpu_addiu).getProcessedImmediate()
    assert (upper << 16) + lower == value


def test_register_numbers():
    assert asm.addiu(3, 2, 1) == asm.addiu("v1", "v0", 1)
    assert [asm.gpr(reg) for reg in ("zero", "t9", "sp", "ra")] == [0, 25, 29, 31]
    for bad in ("x0", 32):
        with pytest.raises(ValueError):
            asm.gpr(bad)
