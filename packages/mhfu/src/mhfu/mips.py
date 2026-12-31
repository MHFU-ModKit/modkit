# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MIPS as the PSP's Allegrex CPU runs it, decoded by rabbitizer, and the analyses the tools that
read the game's code share. Registers are rabbitizer enums (`Gpr.a1`, `Fpr.fa0`); read an
instruction through its fields (`uniqueId`, `rs`, `getProcessedImmediate()`), never its text.
`uniqueId` names pseudo-instructions (`cpu_b`, `cpu_beqz`, `cpu_nop`, `cpu_move`, `cpu_negu`),
so test a kind with `isBranch()`, `isUnconditionalBranch()` or `move_source()` where one exists.

    code = Code(eboot, eboot.text)          # any Memory and the range holding its code
    code.instruction_at(va)                             # the instruction at va
    code.function(va)                       # the range of the function holding va
    code.callers(target)                    # sites that jal or tail-jump to target
    [c for c in code.calls if c.slot == 0x88]       # virtual calls through vtable + 0x88
    [p for p in code.pairs if p.value == address]   # lui/lo pairs that form address
    code.switch(jr)                         # the jump table a `jr` dispatches through
    code.constant(call, Gpr.a1)             # the literal a1 the call passes, or None
    code.table(load)                        # the table `lw v0, 0(table + index)` reads
"""

from __future__ import annotations

import bisect
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cached_property

import rabbitizer
from rabbitizer import InstrId, Instruction, OperandType, RegistersTracker

from .memory import Memory, Unmapped

__all__ = [
    "CALL_CLOBBERS",
    "Call",
    "Code",
    "EQUALITY_BRANCHES",
    "EXTEND_WIDTHS",
    "Fpr",
    "Gpr",
    "IMMEDIATE_OPS",
    "Pair",
    "REGISTER_OPS",
    "Register",
    "SHIFT_OPS",
    "SIGN_BRANCHES",
    "Switch",
    "WORD_MASK",
    "ZERO_BRANCHES",
    "decode",
    "float_of",
    "instructions",
    "is_prologue",
    "move_source",
    "sign_extend",
    "signed",
    "word_of",
    "writes",
]

ALLEGREX = rabbitizer.InstrCategory.R4000ALLEGREX
Gpr = rabbitizer.RegGprO32
Fpr = rabbitizer.RegCop1O32
Register = rabbitizer.Enum
"""A GPR (`Gpr.a1`) or an FPU register (`Fpr.fa0`, which is $f12)."""


def _value_hash(self: rabbitizer.Enum) -> int:
    return hash(self.value)


# rabbitizer 1.16's Enum.__hash__ leaks an object a call, and the walkers hash registers and
# instruction ids in every dict and set they touch (10+ GB in one port's derivation). Equal enums
# have equal values, so this hash agrees with ==.
rabbitizer.Enum.__hash__ = _value_hash  # type: ignore[method-assign]

WORD_MASK = 0xFFFFFFFF
"""The bits of a 32-bit word."""
CALL_CLOBBERS = frozenset(
    [Gpr.at, Gpr.v0, Gpr.v1, Gpr.a0, Gpr.a1, Gpr.a2, Gpr.a3, Gpr.t8, Gpr.t9, Gpr.ra]
    + [getattr(Gpr, f"t{number}") for number in range(8)]
    + [
        register
        for register in vars(Fpr).values()
        if isinstance(register, Register) and register.value < 20
    ]
)
"""What a call may change: the caller-saved GPRs and $f0-$f19."""


def signed(word: int) -> int:
    """The two's-complement value of the low 32 bits of `word`."""
    word &= WORD_MASK
    return word - (1 << 32) if word & 0x80000000 else word


def float_of(word: int) -> float:
    """The single-precision float the low 32 bits of `word` hold."""
    return float(struct.unpack("<f", struct.pack("<I", word & WORD_MASK))[0])


def word_of(value: float) -> int:
    """`value` rounded to single precision, as the word a float register holds."""
    return int(struct.unpack("<I", struct.pack("<f", value))[0])


SIGN = 0x80000000
"""The sign bit of a float's word."""


def _set_less(x: int, y: int) -> int:
    return int(signed(x) < signed(y))


def _set_less_unsigned(x: int, y: int) -> int:
    return int((x & WORD_MASK) < (y & WORD_MASK))


IMMEDIATE_OPS: dict[rabbitizer.Enum, Callable[[int, int], int]] = {
    InstrId.cpu_addiu: lambda x, immediate: (x + immediate) & WORD_MASK,
    InstrId.cpu_addi: lambda x, immediate: (x + immediate) & WORD_MASK,
    InstrId.cpu_andi: lambda x, immediate: x & immediate,
    InstrId.cpu_ori: lambda x, immediate: x | immediate,
    InstrId.cpu_xori: lambda x, immediate: x ^ immediate,
    InstrId.cpu_slti: _set_less,
    InstrId.cpu_sltiu: _set_less_unsigned,
}
"""What an I-type ALU instruction computes from rs and its immediate."""


def _shift_right(x: int, amount: int) -> int:
    return (x & WORD_MASK) >> amount


REGISTER_OPS: dict[rabbitizer.Enum, Callable[[int, int], int]] = {
    InstrId.cpu_addu: lambda x, y: x + y,
    InstrId.cpu_add: lambda x, y: x + y,
    InstrId.cpu_subu: lambda x, y: x - y,
    InstrId.cpu_sub: lambda x, y: x - y,
    InstrId.cpu_and: lambda x, y: x & y,
    InstrId.cpu_or: lambda x, y: x | y,
    InstrId.cpu_xor: lambda x, y: x ^ y,
    InstrId.cpu_nor: lambda x, y: ~(x | y),
    InstrId.cpu_slt: _set_less,
    InstrId.cpu_sltu: _set_less_unsigned,
    InstrId.cpu_sllv: lambda amount, x: x << (amount & 31),
    InstrId.r4000allegrex_srlv: lambda amount, x: _shift_right(x, amount & 31),
    InstrId.cpu_srav: lambda amount, x: signed(x) >> (amount & 31),
}
"""What an R-type ALU instruction computes from rs and rt; the caller masks the result."""
SHIFT_OPS: dict[rabbitizer.Enum, Callable[[int, int], int]] = {
    InstrId.cpu_sll: lambda x, amount: x << amount,
    InstrId.cpu_srl: _shift_right,
    InstrId.r4000allegrex_srl: _shift_right,  # srl as `decode` names it (rotr shares its encoding)
    InstrId.cpu_sra: lambda x, amount: signed(x) >> amount,
}
"""What a shift computes from rt and its amount; the caller masks the result."""
EXTEND_WIDTHS: dict[rabbitizer.Enum, int] = {
    InstrId.r4000allegrex_seb: 1,
    InstrId.r4000allegrex_seh: 2,
}
"""The bytes of rt that seb and seh sign-extend."""


def sign_extend(x: int, width: int) -> int:
    """The low `width` bytes of x as a signed number."""
    bits = 8 * width
    x &= (1 << bits) - 1
    return x - (1 << bits) if x >> (bits - 1) else x


EQUALITY_BRANCHES: dict[rabbitizer.Enum, bool] = {
    InstrId.cpu_beq: True,
    InstrId.cpu_beql: True,
    InstrId.cpu_beqz: True,
    InstrId.cpu_bne: False,
    InstrId.cpu_bnel: False,
    InstrId.cpu_bnez: False,
}
"""Branches on (in)equality of rs and rt (zero for beqz, bnez): True when they branch on equal."""
ZERO_BRANCHES = frozenset([InstrId.cpu_beqz, InstrId.cpu_bnez])
"""The equality branches whose second operand is the constant zero, not rt."""
SIGN_BRANCHES: dict[rabbitizer.Enum, tuple[Callable[[int], bool], str, str]] = {
    InstrId.cpu_blez: (lambda x: x <= 0, "<=0", ">0"),
    InstrId.cpu_blezl: (lambda x: x <= 0, "<=0", ">0"),
    InstrId.cpu_bgtz: (lambda x: x > 0, ">0", "<=0"),
    InstrId.cpu_bgtzl: (lambda x: x > 0, ">0", "<=0"),
    InstrId.cpu_bltz: (lambda x: x < 0, "<0", ">=0"),
    InstrId.cpu_bltzl: (lambda x: x < 0, "<0", ">=0"),
    InstrId.cpu_bgez: (lambda x: x >= 0, ">=0", "<0"),
    InstrId.cpu_bgezl: (lambda x: x >= 0, ">=0", "<0"),
}
"""Branches comparing rs (signed) with zero: (taken, guard if taken, guard if not)."""


def decode(word: int, address: int) -> Instruction:
    return Instruction(word, vram=address, category=ALLEGREX)


def instructions(mem: Memory, start: int, stop: int) -> Iterator[Instruction]:
    """The instructions from `start` up to `stop`, one per word."""
    for index, (word,) in enumerate(struct.iter_unpack("<I", mem.read(start, stop - start))):
        yield decode(word, start + 4 * index)


def is_prologue(ins: Instruction) -> bool:
    """`addiu sp, sp, -N`: a stack frame opens."""
    return (
        ins.uniqueId == InstrId.cpu_addiu
        and ins.rt == Gpr.sp
        and ins.rs == Gpr.sp
        and ins.getProcessedImmediate() < 0
    )


def writes(ins: Instruction, reg: Register) -> bool:
    """Whether `ins` itself sets `reg` (a call's effect on the callee's registers aside)."""
    if reg == Gpr.ra and ins.doesLink():
        return True
    if ins.getDestinationGpr() == reg:
        return True
    return (
        (ins.modifiesFd() and ins.fd == reg)
        or (ins.modifiesFt() and ins.ft == reg)
        or (ins.modifiesFs() and ins.fs == reg)
    )


def move_source(ins: Instruction) -> Register | None:
    """The register a move copies: `move`, or `addu`/`or` with $zero; else None."""
    if ins.uniqueId == InstrId.cpu_move:
        return ins.rs
    if ins.uniqueId in (InstrId.cpu_addu, InstrId.cpu_or) and Gpr.zero in (ins.rs, ins.rt):
        return ins.rt if ins.rs == Gpr.zero else ins.rs
    return None


def _ends_flow(ins: Instruction) -> bool:
    """Control never falls through past this instruction's delay slot."""
    return ins.isUnconditionalBranch() or (ins.isJump() and not ins.doesLink())


def _bound_check(ins: Instruction, index: Register | None) -> bool:
    """`sltiu at, index, N`, the guard in front of a jump table."""
    return ins.uniqueId == InstrId.cpu_sltiu and (index is None or ins.rs == index)


@dataclass(frozen=True)
class Call:
    """A jal, jalr, or a tail call (j out of the function, or a jr that is not a switch)."""

    site: int
    target: int | None
    """The callee when known: the jump target, or a register holding a literal address."""
    slot: int | None = None
    """For a virtual call, `lw R, slot(vptr)` with vptr loaded from +0: the byte offset."""
    link: bool = True


@dataclass(frozen=True)
class Pair:
    """A `lui` and an instruction taking the low half from its register."""

    lui_address: int
    low_address: int
    value: int


@dataclass(frozen=True)
class Switch:
    """A jump table and the `jr` that dispatches through it."""

    jump_address: int
    table: int
    targets: tuple[int, ...]
    first: int
    """The case value of `targets[0]` (the bias the code subtracts before the bound check)."""
    operand: Instruction | None
    """What computed the switched value, before the bias and any mask: often a load."""


class Code:
    """The instructions in `text` of `mem`, decoded once, with the analyses over them."""

    def __init__(self, mem: Memory, text: range) -> None:
        self.mem = mem
        self.text = text
        self._ins = list(instructions(mem, text.start, text.stop))
        self._busy: set[tuple[int, int]] = set()

    def __iter__(self) -> Iterator[Instruction]:
        return iter(self._ins)

    def instruction_at(self, address: int) -> Instruction:
        """The instruction at `address`."""
        if address not in self.text or address % 4:
            raise Unmapped(f"0x{address:08X} is not an instruction in {self!r}")
        return self._ins[(address - self.text.start) // 4]

    def span(self, where: range) -> list[Instruction]:
        """The instructions in `where` (clipped to the code)."""
        start = max(where.start, self.text.start) - self.text.start
        return self._ins[start // 4 : (min(where.stop, self.text.stop) - self.text.start) // 4]

    def __repr__(self) -> str:
        return f"<Code 0x{self.text.start:08X}-0x{self.text.stop:08X}>"

    # --- functions ---

    @cached_property
    def _branch_targets(self) -> frozenset[int]:
        return frozenset(
            instruction.getBranchVramGeneric()
            for instruction in self._ins
            if instruction.isBranch()
        )

    @cached_property
    def entries(self) -> tuple[int, ...]:
        """Function starts: jal targets, the run of code each stack-frame prologue opens, and
        tail-call targets: a `j` to a run no branch reaches, in another function or right after
        the `j` and any padding (a jump there calls the function the linker placed next).

        A prologue scheduled after a few instructions starts its function where that straight
        run begins; one reached by a branch is a second frame inside a function, not a start.
        """
        starts = {self.text.start}
        for ins in self._ins:
            if ins.uniqueId == InstrId.cpu_jal and ins.getInstrIndexAsVram() in self.text:
                starts.add(ins.getInstrIndexAsVram())
        for ins in self._ins:
            if is_prologue(ins):
                start = self._run_start(ins.vram)
                if start is not None:
                    starts.add(start)
        known = sorted(starts)
        for ins in self._ins:
            if ins.uniqueId != InstrId.cpu_j:
                continue
            target = ins.getInstrIndexAsVram()
            if target not in self.text or target in starts or self._run_start(target) != target:
                continue
            index = bisect.bisect_right(known, ins.vram)
            elsewhere = (
                not known[index - 1]
                <= target
                < (known[index] if index < len(known) else self.text.stop)
            )
            if elsewhere or all(x.isNop() for x in self.span(range(ins.vram + 8, target))):
                starts.add(target)
        return tuple(sorted(starts))

    def _run_start(self, address: int) -> int | None:
        """Where the straight run of code holding `address` starts, or None if a branch enters
        it."""
        cursor = address
        while cursor - 4 >= self.text.start and not (
            cursor - 8 >= self.text.start and _ends_flow(self.instruction_at(cursor - 8))
        ):
            if cursor in self._branch_targets:
                return None
            cursor -= 4
        while cursor < address and self.instruction_at(cursor).isNop():
            cursor += 4
        return None if cursor in self._branch_targets else cursor

    def function(self, address: int) -> range:
        """From the entry at or before `address` to the next entry."""
        self.instruction_at(address)
        index = bisect.bisect_right(self.entries, address)
        stop = self.entries[index] if index < len(self.entries) else self.text.stop
        return range(self.entries[index - 1], stop)

    @cached_property
    def functions(self) -> tuple[range, ...]:
        starts = self.entries
        return tuple(
            range(start, stop)
            for start, stop in zip(starts, (*starts[1:], self.text.stop), strict=True)
        )

    # --- lui/lo pairs and jump tables, as spimdisasm finds them ---

    @cached_property
    def _tracked(self) -> tuple[tuple[Pair, ...], dict[int, int]]:
        pairs: dict[tuple[int, int], int] = {}
        tables: dict[int, int] = {}
        for function_range in self.functions:
            _Walk(self, function_range, pairs, tables).run()
        found = (
            Pair(lui_address, low_address, value)
            for (lui_address, low_address), value in pairs.items()
        )
        return tuple(sorted(found, key=lambda pair: (pair.low_address, pair.lui_address))), tables

    @property
    def pairs(self) -> tuple[Pair, ...]:
        """Every lui/lo pair, by rabbitizer's RegistersTracker; `ori` forms a constant."""
        return self._tracked[0]

    @cached_property
    def switches(self) -> dict[int, Switch]:
        """Every jump-table dispatch, by its `jump_address`."""
        out = {}
        for jump_address, table in self._tracked[1].items():
            out[jump_address] = self._switch(jump_address, table)
        return out

    def switch(self, jump_address: int) -> Switch | None:
        return self.switches.get(jump_address)

    def _switch(self, jump_address: int, table: int) -> Switch:
        """Without a bound check, the table runs while its entries stay in the function."""
        count, first, operand = self._bound(jump_address)
        function_range, targets = self.function(jump_address), list[int]()
        while count is None or len(targets) < count:
            try:
                target = self.mem.u32(table + 4 * len(targets))
            except Unmapped:
                break
            if count is None and target not in function_range:
                break
            targets.append(target)
        return Switch(jump_address, table, tuple(targets), first, operand)

    def _bound(self, jump_address: int) -> tuple[int | None, int, Instruction | None]:
        """(case count, first case, operand) from the `sltiu` that guards the table index:
        the one on the index that the dispatch shifts, else the nearest before the
        `jump_address`."""
        shift = self._shift(jump_address)
        check = None
        if shift is not None:
            index = shift.rt
            check = self._search(
                shift.vram, index, lambda instruction: _bound_check(instruction, index)
            )
        if check is None:
            check = self._search(
                jump_address, None, lambda instruction: _bound_check(instruction, None)
            )
        if check is None:
            return None, 0, None
        first, reg = 0, check.rs
        operand = self._unique(check.vram, reg, self._into_branches)
        while operand is not None:
            unique_id = operand.uniqueId
            if unique_id in (InstrId.cpu_addiu, InstrId.cpu_andi) and operand.rs != Gpr.zero:
                reg = operand.rs
                if unique_id == InstrId.cpu_addiu:
                    first -= operand.getProcessedImmediate()
            elif (moved := move_source(operand)) is not None:
                reg = moved
            else:
                break
            operand = self._unique(operand.vram, reg, self._into_branches)
        return check.getProcessedImmediate(), first, operand

    def _shift(self, jump_address: int) -> Instruction | None:
        """The `sll t, index, 2` of the dispatch `lw t, 0(table + t); jr t`."""
        into = self._into_branches
        load = self._unique(jump_address, self.instruction_at(jump_address).rs, into)
        if load is None or not load.doesLoad():
            return None
        add = self._unique(load.vram, load.rs, into)
        if add is None or add.uniqueId != InstrId.cpu_addu:
            return None
        for reg in (add.rs, add.rt):
            shift = self._unique(add.vram, reg, into)
            if shift is not None and shift.uniqueId == InstrId.cpu_sll and shift.sa == 2:
                return shift
        return None

    def _search(
        self, site: int, reg: Register | None, match: Callable[[Instruction], bool]
    ) -> Instruction | None:
        """The first instruction satisfying `match` on some path back from `site`, on which
        nothing writes `reg` in between."""
        found, _ = self._back(site, reg, match, self._into_branches)
        return next((instruction for instruction in found if match(instruction)), None)

    # --- data flow backwards from a site ---

    @cached_property
    def _into_branches(self) -> dict[int, list[int]]:
        """Branch and jump sites by target."""
        out: dict[int, list[int]] = {}
        for ins in self._ins:
            if (ins.isBranch() or ins.isJumpWithAddress()) and not ins.doesLink():
                out.setdefault(ins.getBranchVramGeneric(), []).append(ins.vram)
        return out

    @cached_property
    def _into(self) -> dict[int, list[int]]:
        """Branch, jump and jump-table sites by target."""
        out = {target: list(sites) for target, sites in self._into_branches.items()}
        for switch in self.switches.values():
            for target in dict.fromkeys(switch.targets):
                out.setdefault(target, []).append(switch.jump_address)
        return out

    @cached_property
    def labels(self) -> frozenset[int]:
        """Where control arrives other than by falling through: branch, jump and case targets
        and function entries."""
        return frozenset(self._into) & frozenset(self.text) | frozenset(self.entries)

    def _back(
        self,
        site: int,
        reg: Register | None,
        match: Callable[[Instruction], bool] | None,
        into: dict[int, list[int]],
    ) -> tuple[list[Instruction], bool]:
        """Every path back from `site` inside its function, to the first instruction on each
        that writes `reg` or satisfies `match`: those, and whether some path got to the
        function's entry without one. Past a call, the call sets what it may clobber."""

        def hit(ins: Instruction) -> bool:
            return (reg is not None and writes(ins, reg)) or (match is not None and match(ins))

        function_range = self.function(site)
        if (
            self.instruction_at(site).isJump()
            and site + 4 in function_range
            and hit(self.instruction_at(site + 4))
        ):
            return [self.instruction_at(site + 4)], False
        found: dict[int, Instruction] = {}
        open_ = False
        todo, seen = [site], {site}
        while todo:
            address = todo.pop()
            open_ |= address == function_range.start
            paths = [
                ([source + 4, source], source)
                for source in into.get(address, ())
                if source in function_range
            ]
            owner = (
                self.instruction_at(address - 8) if address - 8 >= function_range.start else None
            )
            if owner is None or not owner.hasDelaySlot():
                if address - 4 >= function_range.start:
                    paths.append(([address - 4], address - 4))
            elif owner.doesLink() and reg in CALL_CLOBBERS:
                found[owner.vram] = owner
            elif not _ends_flow(owner):
                paths.append(
                    (
                        [address - 8] if owner.isBranchLikely() else [address - 4, address - 8],
                        address - 8,
                    )
                )
            for ran, back in paths:
                for ins in map(self.instruction_at, ran):
                    if hit(ins):
                        found[ins.vram] = ins
                        break
                else:
                    if back not in seen:
                        seen.add(back)
                        todo.append(back)
        return list(found.values()), open_

    def _unique(self, site: int, reg: Register, into: dict[int, list[int]]) -> Instruction | None:
        found, open_ = self._back(site, reg, None, into)
        return found[0] if len(found) == 1 and not open_ else None

    def source(self, site: int, reg: Register) -> Instruction | None:
        """The instruction whose write to `reg` reaches `site` on every path inside its
        function; None where paths disagree or one starts at the function's entry. For a jump
        or call, as its target sees `reg`: after the delay slot. Past a call, the call itself
        sets what it may clobber."""
        return self._unique(site, reg, self._into)

    def table(self, site: int) -> int | None:
        """The literal address the load or store at `site` reads from, or for `off(table +
        index)` the table's: what `lw v0, 0(v0)` after `addu v0, table, index` indexes."""
        ins = self.instruction_at(site)
        offset = ins.getProcessedImmediate()
        base = self.constant(site, ins.rs)
        if base is None:
            add = self.source(site, ins.rs)
            if add is None or add.uniqueId != InstrId.cpu_addu:
                return None
            base = self.constant(add.vram, add.rs)
            if base is None:
                base = self.constant(add.vram, add.rt)
        return None if base is None else (base + offset) & WORD_MASK

    def constant(self, site: int, reg: Register) -> int | None:
        """The literal `reg` holds at `site` on every path (the writes `source` would see),
        unsigned 32-bit, or None.

        Follows `lui`, `addiu`, `ori`, register moves and `mtc1`; an FPU register's value is
        its bits."""
        if reg == Gpr.zero:
            return 0
        if (site, reg.value) in self._busy:
            return None  # a loop feeding the register back into itself
        self._busy.add((site, reg.value))
        try:
            found, open_ = self._back(site, reg, None, self._into)
            values = {self._value(ins) for ins in found}
        finally:
            self._busy.discard((site, reg.value))
        return values.pop() if len(values) == 1 and not open_ else None

    def _value(self, ins: Instruction) -> int | None:
        unique_id, address = ins.uniqueId, ins.vram
        if unique_id == InstrId.cpu_lui:
            return (ins.getProcessedImmediate() << 16) & WORD_MASK
        if unique_id in (InstrId.cpu_addiu, InstrId.cpu_ori):
            base = self.constant(address, ins.rs)
            if base is None:
                return None
            imm = ins.getProcessedImmediate()
            return (base | imm) if unique_id == InstrId.cpu_ori else (base + imm) & WORD_MASK
        if (moved := move_source(ins)) is not None:
            return self.constant(address, moved)
        if unique_id == InstrId.cpu_mtc1:
            return self.constant(address, ins.rt)
        return None

    # --- calls ---

    @cached_property
    def calls(self) -> tuple[Call, ...]:
        out = []
        for ins in self._ins:
            unique_id, site = ins.uniqueId, ins.vram
            if unique_id == InstrId.cpu_jal:
                out.append(Call(site, ins.getInstrIndexAsVram()))
            elif unique_id == InstrId.cpu_j:
                target = ins.getInstrIndexAsVram()
                if target not in self.function(site):
                    out.append(Call(site, target, link=False))
            elif unique_id == InstrId.cpu_jalr or (
                unique_id == InstrId.cpu_jr and not ins.isReturn()
            ):
                if site in self.switches:
                    continue
                reg = ins.rs
                out.append(
                    Call(
                        site,
                        self.constant(site, reg),
                        self._slot(site, reg),
                        unique_id != InstrId.cpu_jr,
                    )
                )
        return tuple(out)

    def _slot(self, site: int, reg: Register) -> int | None:
        """`lw reg, slot(vptr)` with vptr from `lw vptr, 0(object)`, on every path."""
        loads, open_ = self._back(site, reg, None, self._into)
        if (
            open_
            or not loads
            or any(instruction.uniqueId != InstrId.cpu_lw for instruction in loads)
        ):
            return None
        slots = {instruction.getProcessedImmediate() for instruction in loads}
        if len(slots) != 1:
            return None
        for load in loads:
            vptrs, open_ = self._back(load.vram, load.rs, None, self._into)
            if (
                open_
                or not vptrs
                or any(
                    load.uniqueId != InstrId.cpu_lw or load.getProcessedImmediate()
                    for load in vptrs
                )
            ):
                return None
        return int(slots.pop())

    @cached_property
    def _callers(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for call in self.calls:
            if call.target is not None:
                out.setdefault(call.target, []).append(call.site)
        return out

    def callers(self, target: int) -> list[int]:
        """Sites that call or tail-jump to `target`, directly or through a literal register."""
        return list(self._callers.get(target, ()))


@dataclass
class _Frame:
    tracker: RegistersTracker
    address: int
    likely: bool
    resumed: bool = False


class _Walk:
    """spimdisasm's per-function RegistersTracker walk: the straight line plus a look-ahead
    into every branch target, each with the registers as they were at the branch."""

    def __init__(
        self,
        code: Code,
        function_range: range,
        pairs: dict[tuple[int, int], int],
        tables: dict[int, int],
    ) -> None:
        self.code, self.function_range, self.pairs, self.tables = (
            code,
            function_range,
            pairs,
            tables,
        )
        self.luis: dict[int, Instruction] = {}
        self.taken: set[tuple[int, bool]] = set()

    def run(self) -> None:
        tracker = RegistersTracker()
        prev: Instruction | None = None
        for ins in self.code.span(self.function_range):
            if prev is None or not (prev.isBranchLikely() or prev.isUnconditionalBranch()):
                self.process(tracker, ins, prev)
            if prev is not None:
                self.look_ahead(ins, prev, tracker, prev.isBranchLikely())
                if (
                    prev.isJumpWithAddress()
                    and not prev.doesLink()
                    and prev.getBranchVramGeneric() not in self.function_range
                ):
                    tracker = RegistersTracker()
                tracker.unsetRegistersAfterFuncCall(ins, prev)
                if _ends_flow(prev) or prev.isReturn():
                    tracker = RegistersTracker()
            prev = ins

    def look_ahead(
        self, ins: Instruction, prev: Instruction, outer: RegistersTracker, likely: bool
    ) -> None:
        """Depth first, in spimdisasm's order; a stack instead of recursion, which runs past
        Python's limit in BOOT.BIN."""
        stack: list[_Frame] = []
        self.enter(stack, ins, prev, outer, likely)
        while stack:
            frame = stack[-1]
            if frame.resumed:
                came, landed = (
                    self.code.instruction_at(frame.address - 4),
                    self.code.instruction_at(frame.address),
                )
                if came.isUnconditionalBranch() or (came.isJump() and not came.doesLink()):
                    stack.pop()
                    continue
                frame.tracker.unsetRegistersAfterFuncCall(landed, came)
                frame.address += 4
                frame.resumed = False
            if frame.address >= self.function_range.stop:
                stack.pop()
                continue
            first = frame.address - 4 < self.code.text.start
            before, target = (
                None if first else self.code.instruction_at(frame.address - 4),
                self.code.instruction_at(frame.address),
            )
            self.process(frame.tracker, target, before)
            if before is None:
                frame.address += 4
                continue
            frame.resumed = True
            self.enter(
                stack, target, before, frame.tracker, frame.likely or before.isBranchLikely()
            )

    def enter(
        self,
        stack: list[_Frame],
        ins: Instruction,
        prev: Instruction,
        outer: RegistersTracker,
        likely: bool,
    ) -> None:
        if not (prev.isBranch() or prev.isUnconditionalBranch()):
            return
        target = prev.getBranchVramGeneric()
        if target < self.function_range.start:
            return
        tracker = RegistersTracker(outer)
        self.process(tracker, ins, None)
        if (ins.vram, likely) in self.taken:
            return
        self.taken.add((ins.vram, likely))
        stack.append(_Frame(tracker, target, likely))

    def process(
        self, tracker: RegistersTracker, ins: Instruction, prev: Instruction | None
    ) -> None:
        address = ins.vram
        if ins.isBranch() or ins.isUnconditionalBranch():
            tracker.processBranch(ins, address)
        elif ins.isJumpWithAddress():
            pass
        elif ins.hasOperandAlias(OperandType.cpu_immediate):
            self.symbol(tracker, ins, prev, address)
        elif ins.isJumptableJump():
            jump_register = tracker.getJrRegData(ins)
            if jump_register.hasInfo() and not jump_register.checkedForBranching():
                self.tables.setdefault(address, jump_register.address())
        tracker.overwriteRegisters(ins, address)

    def symbol(
        self, tracker: RegistersTracker, ins: Instruction, prev: Instruction | None, address: int
    ) -> None:
        if ins.canBeHi():
            if prev is None:
                tracker.processLui(ins, address)
            else:
                tracker.processLui(ins, address, prev)
            self.luis[address] = ins
            return
        if not ins.canBeLo():
            return
        if ins.isUnsigned():
            lui_address = tracker.getLuiOffsetForConstant(ins)
            if lui_address is None or lui_address not in self.luis:
                return
            value = (
                self.luis[lui_address].getProcessedImmediate() << 16
            ) | ins.getProcessedImmediate()
            self.pairs[(lui_address, address)] = value
            tracker.processConstant(ins, value, address)
            return
        info = tracker.preprocessLoAndGetInfo(ins, address)
        if not info.shouldProcess or info.isGpRel or info.isGpGot:
            return
        value = (info.value + ins.getProcessedImmediate()) & WORD_MASK
        self.pairs[(info.instrOffset, address)] = value
        tracker.processLo(ins, value, address)
