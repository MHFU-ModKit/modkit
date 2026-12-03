# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hook contract runner (harness.py) over hand-assembled stubs: what it passes and what it
catches."""

from pathlib import Path
from typing import Any

import pytest
from modkit_testing import mips as asm
from modkit_testing import scripts

harness = scripts.load(Path(__file__).parent / "harness.py")

ORIGINAL, HELPER, STUB, CALLER, SLOT, SITE = 0x20000, 0x21000, 0x30000, 0x40000, 0x50000, 0x60000
STACK, PC = 0x80000, 0x12345678
REGISTERS = {
    **{reg: 0x1000 * index for index, reg in enumerate(asm.GPRS) if reg not in ("zero", "sp")},
    "sp": STACK,
}
VFPU_STORE = 0xF8800000  # sv.q c000, 0(a0): a VFPU store
CALL_SLOT = [asm.lui("t9", asm.hi(SLOT)), asm.lw("t9", asm.lo(SLOT), "t9"), asm.jalr("t9"), asm.NOP]
DISPLACED = [asm.addiu("sp", "sp", -0x20), asm.sw("ra", 0x1C, "sp")]


def _slot(stub: list[int], **fields: Any) -> harness.Result:
    """A vtable slot that held ORIGINAL, pointed at `stub`, called with two arguments."""
    contract = harness.Contract(
        entry=CALLER,
        end=CALLER + 16,
        args=2,
        registers=REGISTERS,
        unpatched={CALLER: CALL_SLOT, SLOT: [ORIGINAL]},
        patched={CALLER: CALL_SLOT, SLOT: [STUB], STUB: stub},
        traps=[
            harness.Trap(ORIGINAL, returns=0xBEEF),
            harness.Trap(HELPER),
            harness.Trap(PC, regs=True),
        ],
        **fields,
    )
    return harness.check(contract)


def _detour(stub: list[int], displaced: list[int] = DISPLACED) -> harness.Result:
    """A detour over `displaced` at SITE, resuming at SITE + 8."""
    contract = harness.Contract(
        entry=SITE,
        end=SITE + 8,
        args=0,
        registers=REGISTERS,
        unpatched={SITE: displaced},
        patched={SITE: [asm.j(STUB), asm.NOP], STUB: stub},
        keeps=harness.EVERY,
        memory=[(REGISTERS["a0"], 0x100)],
    )
    return harness.check(contract)


def _calling_helper(regs: bool) -> list[int]:
    """A stub that calls HELPER, directly or with an mhfu_regs_t holding a0..a3 and PC, then
    tail-calls ORIGINAL."""
    frame = 4 * len(harness.REGS) + 8
    offset = {reg: 4 * harness.REGS.index(reg) for reg in harness.REGS}
    saves = [asm.sw(reg, offset[reg], "sp") for reg in ("a0", "a1", "a2", "a3", "ra")]
    point = [*asm.load_word("t0", PC), asm.sw("t0", offset["pc"], "sp")] if regs else []
    argument = asm.addu("a0", "sp", "zero") if regs else asm.NOP
    restores = [asm.lw(reg, offset[reg], "sp") for reg in ("a0", "a1", "a2", "a3", "ra")]
    return [
        asm.addiu("sp", "sp", -frame),
        *saves,
        *point,
        asm.jal(HELPER),
        argument,
        *restores,
        asm.addiu("sp", "sp", frame),
        asm.j(ORIGINAL),
        asm.NOP,
    ]


def test_a_slot_tail_call_keeps_the_contract() -> None:
    result = _slot([asm.j(ORIGINAL), asm.NOP])
    assert result.problems == [] and ORIGINAL in result.reached


def test_a_clobbered_callee_saved_register_is_caught() -> None:
    assert _slot([asm.li("s0", 1), asm.j(ORIGINAL), asm.NOP]).problems == [
        "s0 not as without the hook"
    ]


def test_a_changed_argument_is_caught() -> None:
    (problem,) = _slot([asm.li("a1", 7), asm.j(ORIGINAL), asm.NOP]).problems
    assert problem.startswith("calls [(131072, (16384, 7))]")


def test_a_stub_that_skips_the_function_is_caught() -> None:
    problems = _slot([asm.jr("ra"), asm.NOP]).problems
    assert problems[0].startswith("calls [], not")
    assert problems[1] == "v0, v1 not as without the hook"


def test_a_direct_helper_gets_the_arguments() -> None:
    assert _slot(_calling_helper(regs=False), helpers={HELPER: None}).problems == []


def test_a_missing_helper_is_caught() -> None:
    result = _slot([asm.j(ORIGINAL), asm.NOP], helpers={HELPER: None})
    assert result.problems == [f"helper {HELPER:#010x} is not called"]


def test_a_regs_helper_reads_its_arguments_and_pc_from_the_frame() -> None:
    stub = _calling_helper(regs=True)
    contract_traps = [harness.Trap(ORIGINAL, returns=0xBEEF), harness.Trap(HELPER, regs=True)]
    contract = harness.Contract(
        entry=CALLER,
        end=CALLER + 16,
        args=4,
        registers=REGISTERS,
        unpatched={CALLER: CALL_SLOT, SLOT: [ORIGINAL]},
        patched={CALLER: CALL_SLOT, SLOT: [STUB], STUB: stub},
        traps=contract_traps,
        helpers={HELPER: PC},
    )
    assert harness.check(contract).problems == []
    wrong = harness.Contract(**{**contract.__dict__, "helpers": {HELPER: PC + 4}})
    (problem,) = harness.check(wrong).problems
    assert problem.startswith(f"helper {HELPER:#010x} gets") and problem.endswith(f"pc {PC}")


def test_a_detour_that_reruns_the_displaced_words_keeps_the_contract() -> None:
    assert _detour([*DISPLACED, asm.j(SITE + 8), asm.NOP]).problems == []


def test_a_detour_that_drops_a_store_is_caught() -> None:
    (problem,) = _detour([DISPLACED[0], asm.j(SITE + 8), asm.NOP]).problems
    assert problem.startswith(f"the stores at {STACK - 4:#010x}")


def test_a_detour_that_skips_the_displaced_words_is_caught() -> None:
    problems = _detour([asm.j(SITE + 8), asm.NOP]).problems
    assert problems[0] == "sp not as without the hook" and "lost" in problems[1]


def test_a_vfpu_word_stands_in_and_must_be_run() -> None:
    displaced = [VFPU_STORE, asm.NOP]
    assert _detour([VFPU_STORE, asm.NOP, asm.j(SITE + 8), asm.NOP], displaced).problems == []
    (problem,) = _detour([asm.j(SITE + 8), asm.NOP], displaced).problems
    assert problem == f"runs the VFPU words [], not [{VFPU_STORE}]"


def test_a_stub_that_never_comes_back_is_caught() -> None:
    (problem,) = _slot([asm.j(STUB), asm.NOP]).problems[:1]
    assert problem.startswith("does not come back") and "not reached" in problem


def test_a_fault_is_caught_with_its_pc() -> None:
    problems = _slot([asm.lw("t0", 0, "zero"), asm.j(ORIGINAL), asm.NOP]).problems
    assert problems[0].startswith("does not come back") and problems[0].endswith(f"{STUB:#010x}")


def test_a_write_to_the_callers_frame_is_caught() -> None:
    problems = _slot([asm.sw("zero", 0, "sp"), asm.j(ORIGINAL), asm.NOP]).problems
    assert problems == [f"writes the caller's frame at {STACK:#010x}"]


def test_overlapping_code_is_refused() -> None:
    words = [asm.j(SITE + 8), asm.NOP]
    contract = harness.Contract(
        entry=SITE,
        end=SITE + 8,
        args=0,
        registers=REGISTERS,
        unpatched={SITE: words},
        patched={SITE: words},
        traps=[harness.Trap(SITE + 4)],
    )
    with pytest.raises(ValueError, match="overlap"):
        harness.check(contract)


def test_a_contract_whose_unpatched_code_fails_says_so() -> None:
    words = [asm.j(SITE), asm.NOP]
    contract = harness.Contract(
        entry=SITE,
        end=SITE + 8,
        args=0,
        registers=REGISTERS,
        unpatched={SITE: words},
        patched={SITE: words},
        limit=100,
    )
    assert harness.check(contract).problems[0].startswith("without the hook")
