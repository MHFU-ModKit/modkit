# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The PSP's vector unit, as far as the arithmetic a handler has inlined uses it.

`moveset.Walker` keeps the unit's 128 scalar registers among its own, as bits; what is not
known is no int.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, MutableMapping
from typing import Any, NamedTuple

from rabbitizer import Instruction

from ..mips import SIGN, float_of, word_of

__all__ = ["KEYS", "Transfer", "lanes", "operation", "transfer"]

REGISTERS = 128
KEYS = REGISTERS + 2
"""What the unit takes of a walker's registers: the scalars, the condition and the clamp."""
_CONDITION, _CLAMP = REGISTERS, REGISTERS + 1
_SIZES = {"s": 1, "p": 2, "t": 3, "q": 4}
_IS_ZERO = 8
"""The condition `ez` of a `vcmp`."""
_CLAMPS = {1: 0.0, 3: -1.0}
"""The least a lane is clamped to by the clamp's two bits for it; the most is 1."""

Registers = MutableMapping[int, Any]


class Transfer(NamedTuple):
    """A load into the unit, or a store out of it: consecutive words from `offset`."""

    registers: tuple[int, ...]
    offset: int
    loads: bool


def lanes(register: int, size: int) -> tuple[int, ...]:
    """The scalar registers an operand of `size` lanes names: a column of a 4x4 matrix, or a row."""
    matrix, line = register & 0x1C, register & 3
    if size == 1:
        return (register,)
    first = register >> 6 & 1 if size == 3 else register >> 5 & 2
    cells = [(first + lane) & 3 for lane in range(size)]
    if register >> 5 & 1:
        return tuple(matrix + cell + line * 32 for cell in cells)
    return tuple(matrix + line + cell * 32 for cell in cells)


def transfer(ins: Instruction) -> Transfer | None:
    """The transfer `ins` is; None: it is none."""
    name, _, suffix = ins.getOpcodeName().partition(".")
    if name not in ("lv", "sv") or suffix not in ("s", "q"):
        return None
    raw = ins.getRaw()
    high = raw & 3 if suffix == "s" else raw & 1
    offset = (raw & 0xFFFC ^ 0x8000) - 0x8000
    return Transfer(lanes(raw >> 16 & 0x1F | high << 5, _SIZES[suffix]), offset, name == "lv")


def _inverse_root(x: float) -> float:
    return math.inf if not x else 1 / math.sqrt(x) if x > 0 else math.nan


_EACH: dict[str, tuple[int, Callable[..., float]]] = {
    "vadd": (2, operator.add),
    "vsub": (2, operator.sub),
    "vmul": (2, operator.mul),
    "vrsq": (1, _inverse_root),
    "vzero": (0, float),
}
"""How many operands an operation takes, and what it makes of a lane of each."""


def operation(ins: Instruction, first: int) -> Callable[[Registers], None]:
    """What `ins` does to registers that hold the unit's from the key `first` on. One it does not
    know leaves nothing of the unit known."""
    name, _, suffix = ins.getOpcodeName().partition(".")
    raw, size = ins.getRaw(), _SIZES.get(suffix, 1)
    dest, left, right = (raw >> shift & 0x7F for shift in (0, 8, 16))

    def read(held: Registers, register: int, count: int = size) -> list[int | None]:
        values = [held.get(first + lane) for lane in lanes(register, count)]
        return [value if isinstance(value, int) else None for value in values]

    def write(held: Registers, values: list[int | None]) -> None:
        clamp = held.pop(first + _CLAMP, 0)
        for index, lane in enumerate(lanes(dest, len(values))):
            value = values[index]
            least = _CLAMPS.get(clamp >> 2 * index & 3)
            if value is not None and least is not None:
                value = word_of(max(least, min(1.0, float_of(value))))
            if value is None:
                held.pop(first + lane, None)
            else:
                held[first + lane] = value

    def lanewise(held: Registers) -> None:
        count, compute = _EACH[name]
        operands = [read(held, register) for register in (left, right)[:count]]
        lane_values = [[operand[lane] for operand in operands] for lane in range(size)]
        write(held, [_told(compute, values) for values in lane_values])

    def scale(held: Registers) -> None:
        (factor,) = read(held, right, 1)
        write(held, [_told(operator.mul, [value, factor]) for value in read(held, left)])

    def dot(held: Registers) -> None:
        pairs = zip(read(held, left), read(held, right), strict=True)
        products = [_told(operator.mul, list(pair)) for pair in pairs]
        write(held, [_told(lambda *values: math.fsum(values), products)])

    def absolute(held: Registers) -> None:
        write(held, [None if value is None else value & ~SIGN for value in read(held, left)])

    def compare(held: Registers) -> None:
        (value,) = read(held, left)
        held[first + _CONDITION] = None if value is None else not value & ~SIGN

    def move_if(held: Registers) -> None:
        holds = held.get(first + _CONDITION)
        if holds is None:
            write(held, [None] * size)
        elif holds:
            write(held, read(held, left))

    def limit(held: Registers) -> None:
        held[first + _CLAMP] = raw & 0xFF

    def lose(held: Registers) -> None:
        for key in range(first, first + KEYS):
            held.pop(key, None)

    if name in _EACH:
        return lanewise
    if name == "vcmp":
        return compare if size == 1 and raw & 0xF == _IS_ZERO else lose
    if name == "vcmovt":
        return move_if if not right & 7 else lose
    if name == "vpfxd":
        return limit if not raw & 0xF00 else lose
    return {"vscl": scale, "vdot": dot, "vabs": absolute}.get(name, lose)


def _told(compute: Callable[..., float], values: list[int | None]) -> int | None:
    """`compute` on the floats whose bits `values` are; None where one is not known."""
    known = [float_of(value) for value in values if value is not None]
    if len(known) < len(values):
        return None
    try:
        return word_of(compute(*known))
    except ArithmeticError:
        return None
