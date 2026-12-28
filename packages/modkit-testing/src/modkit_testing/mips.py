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


def load_word(rt: Reg, value: int) -> list[int]:
    """`lui rt, value >> 16` then `ori rt, rt, value`: any 32-bit constant, two words."""
    return [lui(rt, value >> 16), ori(rt, rt, value)]


def ori(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0D, rs, rt, imm)


def sltiu(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0B, rs, rt, imm)


def slti(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0A, rs, rt, imm)


def andi(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0C, rs, rt, imm)


def xori(rt: Reg, rs: Reg, imm: int) -> int:
    return _encode_immediate(0x0E, rs, rt, imm)


def lw(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x23, base, rt, offset)


def lbu(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x24, base, rt, offset)


def lhu(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x25, base, rt, offset)


def lb(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x20, base, rt, offset)


def lh(rt: Reg, offset: int, base: Reg) -> int:
    return _encode_immediate(0x21, base, rt, offset)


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


def blez(rs: Reg, target: int, address: int) -> int:
    return _branch(0x06, rs, 0, target, address)


def bgtz(rs: Reg, target: int, address: int) -> int:
    return _branch(0x07, rs, 0, target, address)


def bltz(rs: Reg, target: int, address: int) -> int:
    return _branch(0x01, rs, 0, target, address)


def bgez(rs: Reg, target: int, address: int) -> int:
    return _branch(0x01, rs, 1, target, address)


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


def subu(rd: Reg, rs: Reg, rt: Reg) -> int:
    return _encode_register(0x23, rd, rs, rt)


def negu(rd: Reg, rt: Reg) -> int:
    """`subu rd, zero, rt`."""
    return subu(rd, 0, rt)


def and_(rd: Reg, rs: Reg, rt: Reg) -> int:
    return _encode_register(0x24, rd, rs, rt)


def max_(rd: Reg, rs: Reg, rt: Reg) -> int:
    """Allegrex `max`."""
    return _encode_register(0x2C, rd, rs, rt)


def min_(rd: Reg, rs: Reg, rt: Reg) -> int:
    """Allegrex `min`."""
    return _encode_register(0x2D, rd, rs, rt)


def _sign_extend(selector: int, rd: Reg, rt: Reg) -> int:
    return 0x1F << 26 | gpr(rt) << 16 | gpr(rd) << 11 | selector << 6 | 0x20


def seb(rd: Reg, rt: Reg) -> int:
    """Allegrex `seb`: the low byte of rt, sign-extended."""
    return _sign_extend(0x10, rd, rt)


def seh(rd: Reg, rt: Reg) -> int:
    """Allegrex `seh`: the low half of rt, sign-extended."""
    return _sign_extend(0x18, rd, rt)


def sll(rd: Reg, rt: Reg, shift_amount: int) -> int:
    return _encode_register(0x00, rd, rt=rt, shift_amount=shift_amount)


def srl(rd: Reg, rt: Reg, shift_amount: int) -> int:
    return _encode_register(0x02, rd, rt=rt, shift_amount=shift_amount)


def sra(rd: Reg, rt: Reg, shift_amount: int) -> int:
    return _encode_register(0x03, rd, rt=rt, shift_amount=shift_amount)


def mfhi(rd: Reg) -> int:
    return _encode_register(0x10, rd)


def mflo(rd: Reg) -> int:
    return _encode_register(0x12, rd)


def mthi(rs: Reg) -> int:
    return _encode_register(0x11, rs=rs)


def mtlo(rs: Reg) -> int:
    return _encode_register(0x13, rs=rs)


def _coprocessor1_move(selector: int, rt: Reg, float_register: int) -> int:
    return 0x11 << 26 | selector << 21 | gpr(rt) << 16 | (float_register & 0x1F) << 11


def cfc1(rt: Reg, float_control: int) -> int:
    """`cfc1 rt, $<fcr>`."""
    return _coprocessor1_move(0x02, rt, float_control)


def ctc1(rt: Reg, float_control: int) -> int:
    """`ctc1 rt, $<fcr>`."""
    return _coprocessor1_move(0x06, rt, float_control)


def mtc1(rt: Reg, float_source: int) -> int:
    """`mtc1 rt, $f<fs>`."""
    return _coprocessor1_move(0x04, rt, float_source)


def mfc1(rt: Reg, float_source: int) -> int:
    """`mfc1 rt, $f<fs>`."""
    return _coprocessor1_move(0x00, rt, float_source)


def lwc1(float_target: int, offset: int, base: Reg) -> int:
    """`lwc1 $f<ft>, offset(base)`."""
    return _encode_immediate(0x31, base, float_target, offset)


def swc1(float_target: int, offset: int, base: Reg) -> int:
    """`swc1 $f<ft>, offset(base)`."""
    return _encode_immediate(0x39, base, float_target, offset)


_SINGLE, _WORD = 0x10, 0x14
"""The cop1 formats `.s` and `.w`."""


def _float_op(
    funct: int, float_dest: int, float_source: int, float_target: int = 0, fmt: int = _SINGLE
) -> int:
    return (
        0x11 << 26
        | fmt << 21
        | (float_target & 0x1F) << 16
        | (float_source & 0x1F) << 11
        | (float_dest & 0x1F) << 6
        | funct
    )


def add_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _float_op(0x00, float_dest, float_source, float_target)


def sub_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _float_op(0x01, float_dest, float_source, float_target)


def mov_s(float_dest: int, float_source: int) -> int:
    return _float_op(0x06, float_dest, float_source)


def mul_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _float_op(0x02, float_dest, float_source, float_target)


def div_s(float_dest: int, float_source: int, float_target: int) -> int:
    return _float_op(0x03, float_dest, float_source, float_target)


def trunc_w_s(float_dest: int, float_source: int) -> int:
    return _float_op(0x0D, float_dest, float_source)


def cvt_s_w(float_dest: int, float_source: int) -> int:
    """`cvt.s.w`: the word in $f<fs> as a single."""
    return _float_op(0x20, float_dest, float_source, fmt=_WORD)


def c_lt_s(float_source: int, float_target: int) -> int:
    """`c.lt.s $f<fs>, $f<ft>`."""
    return _float_op(0x3C, 0, float_source, float_target)


def c_le_s(float_source: int, float_target: int) -> int:
    """`c.le.s $f<fs>, $f<ft>`."""
    return _float_op(0x3E, 0, float_source, float_target)


def c_eq_s(float_source: int, float_target: int) -> int:
    """`c.eq.s $f<fs>, $f<ft>`."""
    return _float_op(0x32, 0, float_source, float_target)


def bc1t(target: int, address: int) -> int:
    """Branch if the float compare held."""
    return 0x11 << 26 | 0x08 << 21 | 1 << 16 | (target - address - 4) >> 2 & 0xFFFF


def bc1f(target: int, address: int) -> int:
    """Branch if the float compare did not hold."""
    return 0x11 << 26 | 0x08 << 21 | (target - address - 4) >> 2 & 0xFFFF


def _vector_word(opcode: int, vector: int, offset: int, base: Reg) -> int:
    return opcode << 26 | gpr(base) << 21 | (vector & 0x1F) << 16 | offset & 0xFFFC | vector >> 5


def lv_s(vector: int, offset: int, base: Reg) -> int:
    """`lv.s vector, offset(base)`: a float into the vector unit."""
    return _vector_word(0x32, vector, offset, base)


def sv_s(vector: int, offset: int, base: Reg) -> int:
    """`sv.s vector, offset(base)`: a float out of the vector unit."""
    return _vector_word(0x3A, vector, offset, base)


def lv_q(vector: int, offset: int, base: Reg) -> int:
    """`lv.q vector, offset(base)`: four floats into the vector unit."""
    return _vector_word(0x36, vector, offset, base)


def sv_q(vector: int, offset: int, base: Reg) -> int:
    """`sv.q vector, offset(base)`: four floats out of the vector unit."""
    return _vector_word(0x3E, vector, offset, base)


_VECTOR_OPS = {
    "vadd": 0x6000_0000,
    "vsub": 0x6080_0000,
    "vmul": 0x6400_0000,
    "vdot": 0x6480_0000,
    "vscl": 0x6500_0000,
    "vcmp": 0x6C00_0000,
    "vabs": 0xD001_0000,
    "vzero": 0xD006_0000,
    "vrsq": 0xD011_0000,
    "vsin": 0xD012_0000,
    "vcmovt": 0xD2A0_0000,
}
_VECTOR_SIZES = {"s": 0, "p": 0x80, "t": 0x8000, "q": 0x8080}


def vector(name: str, dest: int, left: int = 0, right: int = 0) -> int:
    """`name dest, left, right`, as `vector("vdot.q", 1, 0, 0)`; `dest` is a `vcmp`'s condition."""
    operation, _, size = name.partition(".")
    return _VECTOR_OPS[operation] | _VECTOR_SIZES[size] | right << 16 | left << 8 | dest


VPFXD_WITHIN_1 = 0xDE00_00FF
"""`vpfxd [-1:1,-1:1,-1:1,-1:1]`: the next operation's result is clamped."""


NOP = 0
RET = jr("ra")
# a frame of 0x10 bytes (the epilogue's `addiu` fills the return's delay slot) and a bodyless leaf
PROLOGUE = addiu("sp", "sp", -0x10)
EPILOGUE = (RET, addiu("sp", "sp", 0x10))
LEAF = (RET, NOP)


def pad_to(words: list[int], index: int) -> list[int]:
    """`words` followed by nops up to word `index`, where the next function starts."""
    return words + [NOP] * (index - len(words))


def switch_dispatch(
    address: int, offset: int, count: int, table: int, default: int, first: int | None = None
) -> list[int]:
    """A jump through `table` on the byte at `offset(a0)`, placed at `address`.

    Out of range (`count` entries, or `first` entries below the byte when given) it branches
    to `default`; the table is word-sized absolute targets."""
    words = [lbu("v0", offset, "a0")]
    if first is not None:
        words.append(addiu("v0", "v0", -first))
    words.append(sltiu("at", "v0", count))
    words.append(beq("at", "zero", default, address + 4 * len(words)))
    words += [
        NOP,
        lui("a1", hi(table)),
        addiu("a1", "a1", lo(table)),
        sll("v1", "v0", 2),
        addu("v1", "v1", "a1"),
        lw("v1", 0, "v1"),
        jr("v1"),
        NOP,
    ]
    return words
