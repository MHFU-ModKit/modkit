# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The wrapper builder (wrap.cpp): wrappers emitted at a 32-bit base and run in unicorn."""

import ctypes
from collections.abc import Callable
from typing import Any

import pytest

Mips = Any  # the conftest's Mips class, handed in by the mips fixture

# mhfu_regs_t, in field order
REGS = (
    "at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 t8 t9 s0 s1 s2 s3 s4 s5 s6 s7 hi lo ra sp pc"
).split()
# what a C helper or callee may change
SCRATCH = "at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 t8 t9".split()
KEPT = SCRATCH + "s0 s1 s2 s3 s4 s5 s6 s7 hi lo".split()
FPR_COUNT = 20
FPRS = [f"f{index}" for index in range(FPR_COUNT)]

COMMON, WRAPPER = 0x10000, 0x11000
PRE, POST, CALLEE = 0x12000, 0x12400, 0x12800
SITE, END = 0x13000, 0x13800
SETUP = 0x14000
# register dumps and the FPU's start values, below 0x8000 so code addresses them off $zero
DUMP_CALL, DUMP_RESUME, INIT = 0x1000, 0x1200, 0x1400
STACK = 0x3F0000
CALLER_RA = 0x00ABC000


class Wrap(ctypes.Structure):
    _fields_ = [
        ("pre", ctypes.c_void_p),
        ("call", ctypes.c_uint32),
        ("post", ctypes.c_void_p),
        ("pc", ctypes.c_uint32),
        ("tail", ctypes.c_uint32 * 2),
        ("tail_count", ctypes.c_int),
        ("resume", ctypes.c_uint32),
    ]


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("src/core/wrap.cpp")
    words = ctypes.POINTER(ctypes.c_uint32)
    lib.mhfu_wrap_emit_common.argtypes = [words, ctypes.c_int, ctypes.c_uint32]
    lib.mhfu_wrap_emit.argtypes = [
        words,
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(Wrap),
    ]
    return lib


def emit(lib: ctypes.CDLL, base: int, spec: Wrap, cap: int = 64) -> list[int]:
    out = (ctypes.c_uint32 * cap)()
    word_count = lib.mhfu_wrap_emit(out, cap, base, COMMON, ctypes.byref(spec))
    return list(out[:word_count])


def emit_common(lib: ctypes.CDLL) -> list[int]:
    out = (ctypes.c_uint32 * 256)()
    word_count = lib.mhfu_wrap_emit_common(out, 256, COMMON)
    assert word_count
    return list(out[:word_count])


def start_values() -> dict[str, int]:
    values = {reg: 0x10000000 + 0x010101 * index for index, reg in enumerate(KEPT, 1)}
    values |= {fpr: 0x3F800000 + 0x1111 * index for index, fpr in enumerate(FPRS, 1)}
    values["fcsr"] = 0x00800002  # condition bit set, round toward +inf
    return values


def probe(machine_class: Mips, area: int) -> list[int]:
    """Stores every register at area (only k0 changes): 32 GPRs, hi, lo, f0-f19, FCR31."""
    words = [
        machine_class.sw(reg, area + 4 * reg, "zero")
        for reg in range(1, 32)
        if reg != machine_class.GPR["k0"]
    ]
    words += [machine_class.mfhi("k0"), machine_class.sw("k0", area + 0x80, "zero")]
    words += [machine_class.mflo("k0"), machine_class.sw("k0", area + 0x84, "zero")]
    words += [machine_class.swc1(fpr, area + 0x88 + 4 * fpr, "zero") for fpr in range(FPR_COUNT)]
    words += [
        machine_class.cfc1("k0", 31),
        machine_class.sw("k0", area + 0x88 + 4 * FPR_COUNT, "zero"),
    ]
    return words


def dumped(machine: Any, area: int) -> dict[str, int]:
    words = machine.read(area, 0x22 + FPR_COUNT + 1)
    values = {name: words[index] for name, index in machine.GPR.items()}
    values |= {"hi": words[0x20], "lo": words[0x21], "fcsr": words[0x22 + FPR_COUNT]}
    values |= {fpr: words[0x22 + index] for index, fpr in enumerate(FPRS)}
    return values


def clobber(machine_class: Mips) -> list[int]:
    """What a C function may do: every scratch register, HI/LO, f0-f19 and FCR31 change."""
    words: list[int] = []
    for reg in SCRATCH:
        words += machine_class.li(reg, 0xDEAD0000 | machine_class.GPR[reg])
    words += [machine_class.mthi("t0"), machine_class.mtlo("t1")]
    words += [machine_class.mtc1("t2", fpr) for fpr in range(FPR_COUNT)]
    words += [machine_class.ctc1("zero", 31)]
    return words


class Rig:
    """A caller at SITE, the wrapper at WRAPPER, and fake pre, callee and post helpers."""

    def __init__(self, machine_class: Mips, lib: ctypes.CDLL, spec: Wrap, site: list[int]) -> None:
        self.machine = machine = machine_class()
        self.seen: dict[str, dict[str, int]] = {}
        self.edits: dict[str, dict[str, int]] = {}
        machine.write(COMMON, emit_common(lib))
        self.words = emit(lib, WRAPPER, spec)
        assert self.words
        machine.write(WRAPPER, self.words)
        return_words = [machine_class.jr("ra"), machine_class.NOP]
        for name, addr in (("pre", PRE), ("post", POST)):
            machine.write(addr, clobber(machine_class) + return_words)
            machine.on_address(addr, self._helper(name))
        results = machine_class.li("v0", 0x600D0000) + machine_class.li("v1", 0x600D0001)
        results += machine_class.li("k0", 0x40490FDB) + [machine_class.mtc1("k0", 0)]
        machine.write(
            CALLEE,
            probe(machine_class, DUMP_CALL) + clobber(machine_class) + results + return_words,
        )
        caller = site + probe(machine_class, DUMP_RESUME)
        machine.write(SITE, caller + [machine_class.NOP])
        self.end = SITE + 4 * len(caller)

        self.start = start_values()
        machine.write(INIT, [self.start[fpr] for fpr in FPRS] + [self.start["fcsr"]])
        setup = [machine_class.lwc1(fpr, INIT + 4 * fpr, "zero") for fpr in range(FPR_COUNT)]
        setup += [
            machine_class.lw("k0", INIT + 4 * FPR_COUNT, "zero"),
            machine_class.ctc1("k0", 31),
        ]
        machine.write(SETUP, setup)
        machine.run(SETUP, SETUP + 4 * len(setup))
        for reg in KEPT:
            machine.set_reg(reg, self.start[reg])
        machine.set_reg("sp", STACK)
        machine.set_reg("ra", CALLER_RA)

    def _helper(self, name: str) -> Callable[[Any], None]:
        def hook(machine: Any) -> None:
            regs = machine.reg("a0")
            self.seen[name] = dict(zip(REGS, machine.read(regs, len(REGS)), strict=True))
            for field, value in self.edits.get(name, {}).items():
                machine.write(regs + 4 * REGS.index(field), [value])

        return hook

    def run(self) -> dict[str, int]:
        self.machine.run(SITE, self.end)
        return dumped(self.machine, DUMP_RESUME)


def wrap(**kwargs: Any) -> Wrap:
    spec = Wrap()
    for name, value in kwargs.items():
        if name == "tail":
            spec.tail[: len(value)] = value
            spec.tail_count = len(value)
        else:
            setattr(spec, name, value)
    return spec


@pytest.fixture
def call_rig(mips: Mips, lib: ctypes.CDLL) -> Rig:
    spec = wrap(pre=PRE, call=CALLEE, post=POST, pc=SITE)
    return Rig(mips, lib, spec, [mips.jal(WRAPPER), mips.NOP])


@pytest.fixture
def detour_rig(mips: Mips, lib: ctypes.CDLL) -> Rig:
    tail = [mips.sw("s0", 0, "sp"), mips.addiu("v1", "v1", 1)]
    spec = wrap(pre=PRE, pc=SITE, tail=tail, resume=SITE + 8)
    return Rig(mips, lib, spec, [mips.j(WRAPPER), mips.NOP])


def test_pre_sees_the_callers_registers(call_rig: Rig) -> None:
    call_rig.run()
    seen = call_rig.seen["pre"]
    assert {reg: seen[reg] for reg in KEPT} == {reg: call_rig.start[reg] for reg in KEPT}
    assert (seen["sp"], seen["pc"], seen["ra"]) == (STACK, SITE, SITE + 8)


def test_call_gets_every_register_and_the_edit(call_rig: Rig) -> None:
    call_rig.edits["pre"] = {"a1": 0x0A1ED17}
    call_rig.run()
    at_call = dumped(call_rig.machine, DUMP_CALL)
    want = call_rig.start | {"a1": 0x0A1ED17}
    names = KEPT + FPRS + ["fcsr"]
    assert {reg: at_call[reg] for reg in names} == {reg: want[reg] for reg in names}
    assert at_call["sp"] % 16 == 0 and at_call["sp"] < STACK


def test_call_results_reach_post_and_the_caller(call_rig: Rig) -> None:
    call_rig.edits["pre"] = {"a1": 0x0A1ED17}
    call_rig.edits["post"] = {"v0": 0x0E0E0E0E}
    back = call_rig.run()
    post = call_rig.seen["post"]
    assert (post["v0"], post["v1"], post["a1"]) == (0x600D0000, 0x600D0001, 0x0A1ED17)
    want = call_rig.start | {"v0": 0x0E0E0E0E, "v1": 0x600D0001, "a1": 0x0A1ED17}
    want |= {"f0": 0x40490FDB}
    names = KEPT + FPRS + ["fcsr"]
    assert {reg: back[reg] for reg in names} == {reg: want[reg] for reg in names}
    assert (back["sp"], back["ra"]) == (STACK, SITE + 8)


def test_detour_runs_the_tail_and_resumes(detour_rig: Rig) -> None:
    detour_rig.edits["pre"] = {"a1": 0x0A1ED17}
    back = detour_rig.run()
    seen = detour_rig.seen["pre"]
    assert (seen["sp"], seen["pc"], seen["ra"]) == (STACK, SITE, CALLER_RA)
    want = detour_rig.start | {"a1": 0x0A1ED17, "v1": detour_rig.start["v1"] + 1}
    names = KEPT + FPRS + ["fcsr"]
    assert {reg: back[reg] for reg in names} == {reg: want[reg] for reg in names}
    assert (back["sp"], back["ra"]) == (STACK, CALLER_RA)
    # the tail's store used the caller's sp
    assert detour_rig.machine.read(STACK)[0] == detour_rig.start["s0"]


def test_no_conditional_branches(call_rig: Rig, detour_rig: Rig, lib: ctypes.CDLL) -> None:
    for words in (call_rig.words, detour_rig.words, emit_common(lib)):
        for word in words:
            opcode = word >> 26
            assert opcode not in (0x01, 0x04, 0x05, 0x06, 0x07, 0x14, 0x15, 0x16, 0x17)
            assert not (opcode == 0x11 and (word >> 21) & 0x1F == 0x08)
    assert len(detour_rig.words) < 30 and len(call_rig.words) < 30


def test_refuses_what_does_not_fit(lib: ctypes.CDLL) -> None:
    spec = wrap(pre=PRE, call=CALLEE, post=POST, pc=SITE)
    word_count = len(emit(lib, WRAPPER, spec))
    assert emit(lib, WRAPPER, spec, cap=word_count - 1) == []
    # j keeps the delay slot's top 4 bits: a target in another 256 MB region is out of reach
    assert emit(lib, WRAPPER, wrap(pre=PRE, pc=SITE, resume=0x10000000 + SITE)) == []
