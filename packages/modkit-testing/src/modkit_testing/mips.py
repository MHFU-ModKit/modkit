# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MIPS encoders for test code: registers by ABI name (`"a0"`) or number, immediates masked to
16 bits, a branch from its own address `at` to `target`."""

GPRS = (
    "zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 "
    "s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra"
).split()

Reg = str | int


def gpr(reg: Reg) -> int:
    """The register's number."""
    if isinstance(reg, str):
        return GPRS.index(reg)
    if not 0 <= reg < 32:
        raise ValueError(f"no register {reg}")
    return reg


def hi(value: int) -> int:
    """%hi: the `lui` half, carrying for the sign of `lo`."""
    return (value + 0x8000) >> 16 & 0xFFFF


def lo(value: int) -> int:
    """%lo: the low half, sign-extended."""
    return (value & 0xFFFF) - (value & 0x8000) * 2


def _encode_immediate(opcode: int, rs: Reg, rt: Reg, imm: int) -> int:
    return opcode << 26 | gpr(rs) << 21 | gpr(rt) << 16 | imm & 0xFFFF


def _encode_register(
    funct: int, rd: Reg = 0, rs: Reg = 0, rt: Reg = 0, shift_amount: int = 0
) -> int:
    return gpr(rs) << 21 | gpr(rt) << 16 | gpr(rd) << 11 | (shift_amount & 0x1F) << 6 | funct


def _jump(opcode: int, target: int) -> int:
    return opcode << 26 | target >> 2 & 0x03FF_FFFF


def _branch(opcode: int, rs: Reg, rt: Reg, target: int, address: int) -> int:
    return _encode_immediate(opcode, rs, rt, (target - address - 4) >> 2)


def lui(rt: Reg, imm: int) -> int:
    return _encode_immediate(0x0F, 0, rt, imm)


def addiu(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x09, rs, rt, imm)


def li(rt: Reg, imm: int) -> int:
    """`addiu rt, zero, imm`."""
    return addiu(rt, 0, imm)


def ori(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0D, rs, rt, imm)


def sltiu(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0B, rs, rt, imm)


def lw(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x23, base, rt, offset)


def lbu(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x24, base, rt, offset)


def lhu(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x25, base, rt, offset)


def sw(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x2B, base, rt, offset)


def sb(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x28, base, rt, offset)


def sh(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x29, base, rt, offset)


def beq(rs: Reg, rt: Reg, target: int, address: int, likely: bool = False) -> int:
    return _branch(0x14 if likely else 0x04, rs, rt, target, address)


def bne(rs: Reg, rt: Reg, target: int, address: int, likely: bool = False) -> int:
    return _branch(0x15 if likely else 0x05, rs, rt, target, address)


def j(target: int) -> int:
    return _jump(0x02, target)


def jal(target: int) -> int:
    return _jump(0x03, target)


def jr(rs: Reg) -> int:
    return _encode_register(0x08, rs=rs)


def jalr(rs: Reg) -> int:
    """`jalr rs`, linking in ra."""
    return _encode_register(0x09, "ra", rs)


def addu(rd: Reg, rs: Reg, rt: Reg) -> int:
    return _encode_register(0x21, rd, rs, rt)


def or_(rd: Reg, rs: Reg, rt: Reg) -> int:
    return _encode_register(0x25, rd, rs, rt)


def sll(rd: Reg, rt: Reg, shift_amount: int) -> int:
    return _encode_register(0x00, rd, rt=rt, shift_amount=shift_amount)


def mtc1(rt: Reg, float_source: int) -> int:
    """`mtc1 rt, $f<fs>`."""
    return 0x11 << 26 | 0x04 << 21 | gpr(rt) << 16 | (float_source & 0x1F) << 11


def mfc1(rt: Reg, float_source: int) -> int:
    """`mfc1 rt, $f<fs>`."""
    return 0x11 << 26 | gpr(rt) << 16 | (float_source & 0x1F) << 11


def lwc1(float_target: int, offset: int, base: Reg) -> int:
    """`lwc1 $f<ft>, offset(base)`."""
    return _encode_immediate(0x31, base, float_target, offset)


def swc1(float_target: int, offset: int, base: Reg) -> int:
    """`swc1 $f<ft>, offset(base)`."""
    return _encode_immediate(0x39, base, float_target, offset)


def _single(funct: int, float_dest: int, float_source: int, float_target: int = 0) -> int:
    return (
        0x11 << 26
        | 0x10 << 21
        | (float_target & 0x1F) << 16
        | (float_source & 0x1F) << 11
        | (float_dest & 0x1F) << 6
        | funct
    )


def add_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _single(0x00, float_dest, float_source, float_target)


def sub_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _single(0x01, float_dest, float_source, float_target)


def mov_s(float_dest: int, float_source: int) -> int:
    return _single(0x06, float_dest, float_source)


def mul_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _single(0x02, float_dest, float_source, float_target)


def div_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _single(0x03, float_dest, float_source, float_target)


def trunc_w_s(float_dest: int, float_source: int) -> int:
    return _single(0x0D, float_dest, float_source)


def c_lt_s(float_source: int, float_target: int) -> int:
    """`c.lt.s $f<fs>, $f<ft>`."""
    return _single(0x3C, 0, float_source, float_target)


def c_le_s(float_source: int, float_target: int) -> int:
    """`c.le.s $f<fs>, $f<ft>`."""
    return _single(0x3E, 0, float_source, float_target)


def c_eq_s(float_source: int, float_target: int) -> int:
    """`c.eq.s $f<fs>, $f<ft>`."""
    return _single(0x32, 0, float_source, float_target)


def bc1t(target: int, address: int) -> int:
    """Branch if the float compare held."""
    return 0x11 << 26 | 0x08 << 21 | 1 << 16 | (target - address - 4) >> 2 & 0xFFFF


def bc1f(target: int, address: int) -> int:
    """Branch if the float compare did not hold."""
    return 0x11 << 26 | 0x08 << 21 | (target - address - 4) >> 2 & 0xFFFF


NOP = 0
RET = jr("ra")
