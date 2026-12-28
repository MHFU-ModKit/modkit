# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu.em.moveset import Walker
from mhfu.em.vectors import lanes
from mhfu.memory import Image
from mhfu.mips import Code
from modkit_testing import mips as asm

BASE = 0x0010_0000
TURN = 0x0880_0000  # noaddr
FROM, TO = 0x100, 0x110
"""The cells a vector is read from and written to."""
COLUMN, NEXT_COLUMN = 0x00, 0x04
"""The operands C000 and C100."""
LENGTH, NONE = 0x01, 0x21
"""The scalars S010 and S011."""
IS_ZERO = 8

NORMALISE = (
    asm.vector("vdot.q", LENGTH, COLUMN, COLUMN),
    asm.vector("vzero.s", NONE),
    asm.vector("vcmp.s", IS_ZERO, LENGTH, LENGTH),
    asm.vector("vrsq.s", LENGTH, LENGTH),
    asm.vector("vcmovt.s", LENGTH, NONE),
    asm.VPFXD_WITHIN_1,
    asm.vector("vscl.q", COLUMN, COLUMN, LENGTH),
)


def worked(*words, given, **options):
    """What `words` make of the vector `given`."""
    words = (asm.lv_q(COLUMN, FROM, "a0"), *words, asm.sv_q(COLUMN, TO, "a0"), asm.RET, asm.NOP)
    image = Image(struct.pack(f"<{len(words)}I", *words), BASE)
    cells = {FROM + 4 * at: value for at, value in enumerate(given) if value is not None}
    code = Code(image, range(BASE, BASE + 4 * len(words)))
    Walker(code, {}, **options).run(BASE, cells=cells, persist={})
    return [cells.get(TO + 4 * at) for at in range(4)]


@pytest.mark.parametrize(
    ("register", "size", "cells"),
    [
        (0x21, 1, (0x21,)),
        (0x05, 4, (0x05, 0x25, 0x45, 0x65)),  # column 1 of matrix 1
        (0x25, 4, (0x24, 0x25, 0x26, 0x27)),  # its row 1
        (0x44, 2, (0x44, 0x64)),  # the lower half of a column
        (0x44, 3, (0x24, 0x44, 0x64)),
    ],
)
def test_an_operand_names_a_line_of_a_matrix(register, size, cells):
    assert lanes(register, size) == cells


@pytest.mark.parametrize(
    ("given", "length_1"),
    [
        ((3.0, 0.0, -4.0, 0.0), [0.6, 0.0, -0.8, 0.0]),
        ((0.0, 0.0, 0.0, 0.0), [0.0] * 4),
        ((3.0, None, 4.0, 0.0), [None] * 4),
    ],
)
def test_a_vector_is_brought_to_length_1(given, length_1):
    made = worked(*NORMALISE, given=given)
    assert made == (length_1 if None in length_1 else pytest.approx(length_1))


@pytest.mark.parametrize(
    ("name", "made"),
    [("vadd.t", [2.0, 4.0, 6.0, 9.0]), ("vsub.t", [0.0, 0.0, 0.0, 9.0]), ("vmul.t", [1, 4, 9, 9])],
)
def test_a_triple_leaves_the_fourth_lane_alone(name, made):
    second = asm.lv_q(NEXT_COLUMN, FROM, "a0")
    words = second, asm.vector(name, COLUMN, COLUMN, NEXT_COLUMN)
    assert worked(*words, given=(1.0, 2.0, 3.0, 9.0)) == made


def test_an_operation_it_does_not_know_leaves_nothing_known():
    assert worked(asm.vector("vsin.s", NEXT_COLUMN, NONE), given=(1.0,) * 4) == [None] * 4


@pytest.mark.parametrize(("angle", "made"), [(1.0, [4.0, 5.0, -3.0]), (None, [None, 5.0, None])])
def test_a_call_turns_a_vector_on_the_stack(angle, made):
    """x and z by $f12, here a quarter turn; y stays."""
    words = (
        asm.sv_q(COLUMN, 0, "sp"),
        asm.addu("s0", "a0", "zero"),
        asm.lwc1(12, FROM + 12, "a0"),
        asm.addu("a0", "sp", "zero"),
        asm.jal(TURN),
        asm.NOP,
        asm.addu("a0", "s0", "zero"),
        asm.lv_q(COLUMN, 0, "sp"),
    )
    turned = worked(*words, given=(3.0, 5.0, 4.0, angle), rotations={TURN: lambda x, z, _: (z, -x)})
    assert turned[:3] == made
