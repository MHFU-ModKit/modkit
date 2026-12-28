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
        (asm.slti("at", "v0", -3), Id.cpu_slti, {"rs": Gpr.v0, "rt": Gpr.at}, -3),
        (asm.andi("a1", "v0", 0x8003), Id.cpu_andi, {"rs": Gpr.v0, "rt": Gpr.a1}, 0x8003),
        (asm.xori("a1", "v0", 3), Id.cpu_xori, {"rs": Gpr.v0, "rt": Gpr.a1}, 3),
        (asm.lb("v0", -4, "a0"), Id.cpu_lb, {"rs": Gpr.a0, "rt": Gpr.v0}, -4),
        (asm.lh("v0", 0x40, "a0"), Id.cpu_lh, {"rs": Gpr.a0, "rt": Gpr.v0}, 0x40),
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


@pytest.mark.parametrize(
    ("encode", "opcode"),
    [
        (asm.blez, Id.cpu_blez),
        (asm.bgtz, Id.cpu_bgtz),
        (asm.bltz, Id.cpu_bltz),
        (asm.bgez, Id.cpu_bgez),
    ],
)
def test_sign_branch(encode, opcode):
    address, target = BASE_ADDRESS + 8, BASE_ADDRESS - 0x40
    ins = decode(encode("a0", target, address), opcode, address, rs=Gpr.a0)
    assert ins.getBranchVramGeneric() == target


@pytest.mark.parametrize(("encode", "opcode"), [(asm.j, Id.cpu_j), (asm.jal, Id.cpu_jal)])
def test_jump(encode, opcode):
    assert decode(encode(BASE_ADDRESS + 0x40), opcode).getInstrIndexAsVram() == BASE_ADDRESS + 0x40


@pytest.mark.parametrize(
    ("word", "opcode", "regs"),
    [
        (asm.addu("v1", "v0", "a1"), Id.cpu_addu, {"rd": Gpr.v1, "rs": Gpr.v0, "rt": Gpr.a1}),
        (asm.or_("a0", "s0", "v0"), Id.cpu_or, {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0}),
        (asm.subu("a0", "s0", "v0"), Id.cpu_subu, {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0}),
        (asm.negu("a0", "v0"), Id.cpu_negu, {"rd": Gpr.a0, "rt": Gpr.v0}),
        (asm.and_("a0", "s0", "v0"), Id.cpu_and, {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0}),
        (
            asm.max_("a0", "s0", "v0"),
            Id.r4000allegrex_max,
            {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0},
        ),
        (
            asm.min_("a0", "s0", "v0"),
            Id.r4000allegrex_min,
            {"rd": Gpr.a0, "rs": Gpr.s0, "rt": Gpr.v0},
        ),
        (asm.seb("a1", "v0"), Id.r4000allegrex_seb, {"rd": Gpr.a1, "rt": Gpr.v0}),
        (asm.seh("a1", "v0"), Id.r4000allegrex_seh, {"rd": Gpr.a1, "rt": Gpr.v0}),
        (asm.jr("t9"), Id.cpu_jr, {"rs": Gpr.t9}),
        (asm.RET, Id.cpu_jr, {"rs": Gpr.ra}),
        (asm.jalr("t9"), Id.cpu_jalr, {"rd": Gpr.ra, "rs": Gpr.t9}),
        (asm.mfhi("k0"), Id.cpu_mfhi, {"rd": Gpr.k0}),
        (asm.mflo("v1"), Id.cpu_mflo, {"rd": Gpr.v1}),
        (asm.mthi("t0"), Id.cpu_mthi, {"rs": Gpr.t0}),
        (asm.mtlo("t1"), Id.cpu_mtlo, {"rs": Gpr.t1}),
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
    convert = decode(asm.cvt_s_w(2, 1), Id.cpu_cvt_s_w)
    assert (convert.fd.value, convert.fs.value) == (2, 1)
    decode(asm.NOP, Id.cpu_nop)


@pytest.mark.parametrize(
    ("word", "opcode", "text"),
    [
        (asm.lv_q(0x24, -16, "sp"), Id.r4000allegrex_lv_q, "R100, -0x10($sp)"),
        (asm.sv_q(0x04, 32, "a0"), Id.r4000allegrex_sv_q, "C100, 0x20($a0)"),
        (asm.vector("vdot.q", 1, 0, 4), Id.r4000allegrex_vdot_q, "S010, C000, C100"),
        (asm.vector("vscl.t", 0, 4, 1), Id.r4000allegrex_vscl_t, "C000, C100, S010"),
        (asm.vector("vrsq.s", 1, 0x21), Id.r4000allegrex_vrsq_s, "S010, S011"),
        (asm.vector("vcmp.s", 8, 1), Id.r4000allegrex_vcmp_s, "ez, S010"),
        (asm.VPFXD_WITHIN_1, Id.r4000allegrex_vpfxd, "1, 1, 1, 1"),
    ],
)
def test_vector_unit(word, opcode, text):
    assert text.replace(" ", "") in decode(word, opcode).disassemble().replace(" ", "")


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


def test_control_register_moves():
    assert "$k0, $FpcCsr" in decode(asm.cfc1("k0", 31), Id.cpu_cfc1, rt=Gpr.k0).disassemble()
    assert "$zero, $FpcCsr" in decode(asm.ctc1("zero", 31), Id.cpu_ctc1, rt=Gpr.zero).disassemble()


def test_load_word():
    upper, lower = asm.load_word("v0", 0x600D_0001)
    assert decode(upper, Id.cpu_lui, rt=Gpr.v0).getProcessedImmediate() == 0x600D
    assert decode(lower, Id.cpu_ori, rs=Gpr.v0, rt=Gpr.v0).getProcessedImmediate() == 1


def test_frame_words():
    decode(asm.PROLOGUE, Id.cpu_addiu, rs=Gpr.sp, rt=Gpr.sp)
    assert asm.EPILOGUE == (asm.RET, asm.addiu("sp", "sp", 0x10))
    assert asm.LEAF == (asm.RET, asm.NOP)


def test_pad_to():
    assert asm.pad_to([asm.RET], 3) == [asm.RET, asm.NOP, asm.NOP]
    assert asm.pad_to([asm.RET] * 3, 3) == [asm.RET] * 3


@pytest.mark.parametrize("first", [None, 2])
def test_switch_dispatch(first):
    start, table, default = BASE_ADDRESS + 4, BASE_ADDRESS + 0x40, BASE_ADDRESS + 0x20
    words = asm.switch_dispatch(start, 0x298, 3, table, default, first=first)
    ops = [
        rabbitizer.Instruction(word, start + 4 * index).uniqueId for index, word in enumerate(words)
    ]
    head = [Id.cpu_lbu] + ([Id.cpu_addiu] if first is not None else [])
    assert ops == head + [Id.cpu_sltiu, Id.cpu_beqz, Id.cpu_nop] + [
        Id.cpu_lui, Id.cpu_addiu, Id.cpu_sll, Id.cpu_addu, Id.cpu_lw, Id.cpu_jr, Id.cpu_nop,
    ]  # fmt: skip
    branch_index = len(head) + 1
    branch = rabbitizer.Instruction(words[branch_index], start + 4 * branch_index)
    assert branch.getBranchVramGeneric() == default
