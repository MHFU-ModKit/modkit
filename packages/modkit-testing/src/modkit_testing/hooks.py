# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hook contracts: code with a hook in and without it, run in unicorn from the same registers,
and what the hook must keep: its helpers get the arguments, the hooked function gets the same
calls, the registers and the caller's frame survive, and control comes back where it does
without the hook, with the displaced words' stores made."""

from __future__ import annotations

import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from unicorn import (
    UC_ARCH_MIPS,
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_MODE_LITTLE_ENDIAN,
    UC_MODE_MIPS32,
    mips_const,
)
from unicorn.unicorn_py3 import unicorn as binding

from modkit_testing import mips as asm

__all__ = ["EVERY", "KEPT", "REGS", "RESULTS", "Contract", "Result", "Trap", "run"]

KEPT = ("s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "gp", "sp", "fp")
"""What a call keeps: o32's callee-saved registers."""
RESULTS = ("v0", "v1")
EVERY = tuple(reg for reg in asm.GPRS if reg not in ("zero", "k0", "k1"))
"""What the rest of a function gets from a detour: every register the displaced words left."""
REGS = (
    "at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 t8 t9 s0 s1 s2 s3 s4 s5 s6 s7 hi lo ra sp pc"
).split()
"""mhfu_regs_t (mhfu/hooks.h) in field order: what a wrap helper's a0 points at."""
ARGS = ("a0", "a1", "a2", "a3")
VFPU = frozenset({0x18, 0x19, 0x1B, 0x32, 0x34, 0x35, 0x36, 0x37, 0x3A, 0x3C, 0x3E, 0x3F})
"""The VFPU's opcodes, which unicorn's MIPS32 does not run: a NOP stands in for each."""
PAGE = 0x1000
STACK_SPAN = 0x4000
"""Mapped below and above the entry sp."""
Unicorn: Any = binding.Uc
"""unicorn's binding carries no annotations: its machine is typed Any here."""


@dataclass(frozen=True)
class Trap:
    """A function the code may call: it notes its arguments and returns `returns` in v0 and
    `returns + 1` in v1, so a stub must hand back both result registers as they come."""

    address: int
    returns: int = 0
    regs: bool = False
    """A wrap helper: a0 points at an mhfu_regs_t, whose a0..a3 and pc are its arguments."""

    def words(self) -> list[int]:
        return [
            asm.lui("v0", self.returns >> 16),
            asm.ori("v0", "v0", self.returns),
            asm.jr("ra"),
            asm.addiu("v1", "v0", 1),
        ]


@dataclass(frozen=True)
class Contract:
    """One hook: memory without it (`unpatched`) and with it (`patched`), as address -> words,
    entered at `entry` with `registers` until control reaches `end`."""

    entry: int
    end: int
    args: int
    """Argument registers the hooked function takes."""
    registers: Mapping[str, int]
    unpatched: Mapping[int, Sequence[int]]
    patched: Mapping[int, Sequence[int]]
    traps: Sequence[Trap] = ()
    helpers: Mapping[int, int | None] = field(default_factory=dict)
    """Traps only the patch calls: the pc a regs helper must see, None for a direct one."""
    keeps: Sequence[str] = KEPT + RESULTS
    """The registers that must match at `end`."""
    memory: Sequence[tuple[int, int]] = ()
    """(address, size) spans to map, zeroed, besides the code, the traps and the stack."""
    limit: int = 20_000


@dataclass
class _Hit:
    address: int
    args: tuple[int, ...]
    pc: int | None


@dataclass
class _Run:
    hits: list[_Hit] = field(default_factory=list)
    writes: dict[int, int] = field(default_factory=dict)
    """byte address -> its value at the end"""
    stood_in: list[int] = field(default_factory=list)
    reached: set[int] = field(default_factory=set)
    registers: dict[str, int] = field(default_factory=dict)
    error: str = ""


@dataclass(frozen=True)
class Result:
    problems: list[str]
    """What the patched run breaks; empty when the contract holds."""
    reached: frozenset[int]
    """Code addresses the patched run executed."""


def _uid(reg: str) -> int:
    return int(getattr(mips_const, f"UC_MIPS_REG_{asm.gpr(reg)}"))


def _map(machine: Any, mapped: set[int], start: int, size: int) -> None:
    first, last = start // PAGE, (start + max(size, 1) - 1) // PAGE
    page = first
    while page <= last:
        if page in mapped:
            page += 1
            continue
        run_end = page
        while run_end + 1 <= last and run_end + 1 not in mapped:
            run_end += 1
        machine.mem_map(page * PAGE, (run_end - page + 1) * PAGE)
        mapped.update(range(page, run_end + 1))
        page = run_end + 1


def _code(contract: Contract, memory: Mapping[int, Sequence[int]]) -> dict[int, Sequence[int]]:
    """The traps' words and `memory`; ValueError when two of them overlap."""
    spans = [(trap.address, trap.words()) for trap in contract.traps] + list(memory.items())
    ordered = sorted(spans, key=lambda span: span[0])
    for (start, words), (following, _) in zip(ordered, ordered[1:], strict=False):
        if start + 4 * len(words) > following:
            raise ValueError(f"the code at {start:#010x} and at {following:#010x} overlap")
    return dict(spans)


def _execute(contract: Contract, memory: Mapping[int, Sequence[int]]) -> _Run:
    """Runs `memory` from the contract's entry state until its end."""
    machine = Unicorn(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    mapped: set[int] = set()
    sp = contract.registers.get("sp", 0)
    for start, size in (*contract.memory, (sp - STACK_SPAN, 2 * STACK_SPAN), (contract.end, 4)):
        _map(machine, mapped, start, size)
    code = _code(contract, memory)
    result = _Run()
    for address, words in code.items():
        _map(machine, mapped, address, 4 * len(words))
        for index, word in enumerate(words):
            at = address + 4 * index
            if word >> 26 in VFPU:
                machine.hook_add(
                    UC_HOOK_CODE,
                    lambda *_, stood=word: result.stood_in.append(stood),
                    begin=at,
                    end=at,
                )
                word = asm.NOP
            machine.mem_write(at, struct.pack("<I", word))
    for trap in contract.traps:
        machine.hook_add(UC_HOOK_CODE, _noter(result, trap), begin=trap.address, end=trap.address)
    machine.hook_add(UC_HOOK_CODE, lambda _machine, address, *_: result.reached.add(address))
    machine.hook_add(
        UC_HOOK_CODE, lambda running, *_: running.emu_stop(), begin=contract.end, end=contract.end
    )
    machine.hook_add(UC_HOOK_MEM_WRITE, _writer(result))
    for reg, value in contract.registers.items():
        machine.reg_write(_uid(reg), value & 0xFFFFFFFF)
    try:
        machine.emu_start(contract.entry, 0, count=contract.limit)  # the end's hook stops it
    except binding.UcError as error:
        pc = machine.reg_read(mips_const.UC_MIPS_REG_PC)
        result.error = f"{error} at {pc:#010x}"
    if not result.error and contract.end not in result.reached:
        result.error = f"{contract.end:#010x} not reached in {contract.limit} instructions"
    for address in result.writes:
        result.writes[address] = machine.mem_read(address, 1)[0]
    result.registers = {reg: int(machine.reg_read(_uid(reg))) for reg in EVERY}
    return result


def _noter(result: _Run, trap: Trap) -> Callable[..., None]:
    def note(machine: Any, *_: object) -> None:
        args = tuple(int(machine.reg_read(_uid(reg))) for reg in ARGS)
        pc = None
        if trap.regs:
            saved = struct.unpack(f"<{len(REGS)}I", machine.mem_read(args[0], 4 * len(REGS)))
            args = tuple(saved[REGS.index(reg)] for reg in ARGS)
            pc = saved[REGS.index("pc")]
        result.hits.append(_Hit(trap.address, args, pc))

    return note


def _writer(result: _Run) -> Callable[..., None]:
    def write(_machine: Any, _access: int, address: int, size: int, *_: object) -> None:
        for offset in range(size):
            result.writes.setdefault(address + offset, 0)

    return write


def run(contract: Contract) -> Result:
    """Runs the contract's code without and with the hook; the problems the hook brings."""
    before, after = _execute(contract, contract.unpatched), _execute(contract, contract.patched)
    problems = [f"without the hook: {before.error}"] if before.error else []
    if after.error:
        problems.append(f"does not come back: {after.error}")
    args = contract.args

    def calls(execution: _Run) -> list[tuple[int, tuple[int, ...]]]:
        return [
            (hit.address, hit.args[:args])
            for hit in execution.hits
            if hit.address not in contract.helpers
        ]

    if calls(after) != calls(before):
        problems.append(f"calls {calls(after)}, not {calls(before)}")
    entry = tuple(contract.registers.get(reg, 0) for reg in ARGS[:args])
    for address, pc in contract.helpers.items():
        seen = [hit for hit in after.hits if hit.address == address]
        if not seen:
            problems.append(f"helper {address:#010x} is not called")
        for hit in seen:
            if hit.args[:args] != entry or (pc is not None and hit.pc != pc):
                problems.append(f"helper {address:#010x} gets {hit.args[:args]}, pc {hit.pc}")
    changed = [
        reg for reg in contract.keeps if after.registers.get(reg) != before.registers.get(reg)
    ]
    if changed:
        problems.append(f"{', '.join(changed)} not as without the hook")
    lost = sorted(
        address
        for address, value in before.writes.items()
        if address not in after.writes or after.writes[address] != value
    )
    if lost:
        problems.append(
            f"the stores at {', '.join(f'{address:#010x}' for address in lost[:4])} are lost"
        )
    sp = contract.registers.get("sp", 0)
    frame = sorted(
        address
        for address in after.writes
        if sp <= address < sp + STACK_SPAN and address not in before.writes
    )
    if frame:
        problems.append(f"writes the caller's frame at {frame[0]:#010x}")
    if after.stood_in != before.stood_in:
        problems.append(f"runs the VFPU words {after.stood_in}, not {before.stood_in}")
    return Result(problems, frozenset(after.reached))
