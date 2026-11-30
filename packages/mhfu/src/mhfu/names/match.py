# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which function is which between two builds of one module (the same source, linked at other
addresses): each function's instructions with what relocation changes masked out, aligned in
link order."""

from __future__ import annotations

import bisect
import hashlib
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property

from rabbitizer import InstrId, Instruction, OperandType

from ..memory import Memory
from ..mips import Code, Pair

__all__ = ["MIN_RATIO", "Match", "Side", "align", "similarity"]

MIN_RATIO = 0.5
"""Two functions in the same place of a changed stretch, or called from the same site, are
taken for one above this similarity."""
_IMM, _TARGET = 0xFFFF, 0x03FFFFFF


@dataclass(frozen=True)
class Function:
    start: int
    stop: int
    words: tuple[int, ...]
    """The instructions, relocated fields masked."""

    @cached_property
    def key(self) -> bytes:
        return hashlib.sha1(struct.pack(f"<{len(self.words)}I", *self.words)).digest()


@dataclass(frozen=True)
class Match:
    jp_start: int
    eu_start: int
    how: str
    """`exact` (the same code in the same place), `order` (the same place in a stretch that
    changed), `call` (called from the same site of matched code)."""
    ratio: float = 1.0


class Side:
    """One build of a module: its code split into functions."""

    def __init__(self, mem: Memory, text: range) -> None:
        self.code = Code(mem, text)
        starts = _starts(self.code)
        self.functions = tuple(
            Function(start, stop, _words(self.code, range(start, stop)))
            for start, stop in zip(starts, (*starts[1:], text.stop), strict=True)
        )
        self.starts = {function.start: function for function in self.functions}
        self._order = [function.start for function in self.functions]

    @property
    def text(self) -> range:
        return self.code.text

    def function_at(self, address: int) -> Function | None:
        """The function holding `address`."""
        if address not in self.text:
            return None
        return self.functions[bisect.bisect_right(self._order, address) - 1]

    def calls(self, function: Function) -> Iterator[tuple[int, int]]:
        """(offset, target) of each jal, and of each j that leaves the function."""
        for ins in self.code.span(range(function.start, function.stop)):
            if ins.uniqueId == InstrId.cpu_jal or ins.uniqueId == InstrId.cpu_j:
                target = ins.getInstrIndexAsVram()
                if ins.uniqueId == InstrId.cpu_jal or not function.start <= target < function.stop:
                    yield ins.vram - function.start, target

    def pairs(self, function: Function) -> dict[tuple[int, int], int]:
        """(lui offset, lo offset) -> the address each lui/lo pair in the function forms."""
        low = bisect.bisect_left(self._pairs_lo, function.start)
        high = bisect.bisect_left(self._pairs_lo, function.stop)
        return {
            (pair.lui_address - function.start, pair.low_address - function.start): pair.value
            for pair in self._pairs[low:high]
        }

    @cached_property
    def _pairs(self) -> tuple[Pair, ...]:
        return self.code.pairs

    @cached_property
    def _pairs_lo(self) -> list[int]:
        return [pair.low_address for pair in self._pairs]


def align(jp_side: Side, eu_side: Side) -> dict[int, Match]:
    """JP function start -> its match: identical code in the same order, then the same place
    in a stretch that changed between two such runs."""
    jp_functions, eu_functions = jp_side.functions, eu_side.functions
    out: dict[int, Match] = {}
    ops = SequenceMatcher(
        None,
        [function.key for function in jp_functions],
        [function.key for function in eu_functions],
        autojunk=False,
    )
    for tag, jp_start, jp_stop, eu_start, eu_stop in ops.get_opcodes():
        if tag == "equal":
            for jp_function, eu_function in zip(
                jp_functions[jp_start:jp_stop], eu_functions[eu_start:eu_stop], strict=True
            ):
                out[jp_function.start] = Match(jp_function.start, eu_function.start, "exact")
        elif tag == "replace" and jp_stop - jp_start == eu_stop - eu_start:
            for jp_function, eu_function in zip(
                jp_functions[jp_start:jp_stop], eu_functions[eu_start:eu_stop], strict=True
            ):
                ratio = similarity(jp_function, eu_function)
                if ratio > MIN_RATIO:
                    out[jp_function.start] = Match(
                        jp_function.start, eu_function.start, "order", round(ratio, 3)
                    )
    return out


def similarity(jp_function: Function, eu_function: Function) -> float:
    return SequenceMatcher(None, jp_function.words, eu_function.words, autojunk=False).ratio()


def _ends_flow(ins: Instruction) -> bool:
    return ins.isUnconditionalBranch() or (ins.isJump() and not ins.doesLink())


def _starts(code: Code) -> list[int]:
    """`Code.entries`, and code after a jump or return that nothing branches to: the leaf
    functions only a pointer reaches."""
    starts = set(code.entries)
    labels = code.labels
    ins = list(code)
    for index, instruction in enumerate(ins):
        if not _ends_flow(instruction):
            continue
        cursor = index + 2
        while cursor < len(ins) and ins[cursor].isNop():
            cursor += 1
        if cursor < len(ins) and ins[cursor].vram not in labels:
            starts.add(ins[cursor].vram)
    return sorted(starts)


def _words(code: Code, function_range: range) -> tuple[int, ...]:
    """The function's words with the fields relocation changes masked: every `lui` immediate,
    the immediate of an instruction based on a `lui` register (or on a sum with one), jal
    targets, and j targets outside the function (inside, the offset from the start)."""
    lui_registers: set[object] = set()
    out = []
    for ins in code.span(function_range):
        word, unique_id = ins.getRaw(), ins.uniqueId
        if unique_id == InstrId.cpu_jal:
            word &= ~_TARGET
        elif unique_id == InstrId.cpu_j:
            target = ins.getInstrIndexAsVram()
            word = word & ~_TARGET | (
                (target - function_range.start) >> 2 if target in function_range else _TARGET
            )
        elif unique_id == InstrId.cpu_lui or (
            ins.hasOperandAlias(OperandType.cpu_immediate)
            and ins.hasOperandAlias(OperandType.cpu_rs)
            and ins.rs in lui_registers
        ):
            word &= ~_IMM
        dest = ins.getDestinationGpr()
        if unique_id == InstrId.cpu_lui:
            lui_registers.add(ins.rt)
        elif dest is not None:
            if unique_id == InstrId.cpu_addu and (
                ins.rs in lui_registers or ins.rt in lui_registers
            ):
                lui_registers.add(dest)
            else:
                lui_registers.discard(dest)
        out.append(word & 0xFFFFFFFF)
    return tuple(out)
