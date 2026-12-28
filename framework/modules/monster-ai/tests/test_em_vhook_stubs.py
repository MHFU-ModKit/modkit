# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""em_vhook's stubs, assembled on the host and checked word by word, and the slot-29 and slot-30
ones run in unicorn: a stub bug shows up in the game as a spin, not a crash."""

import ctypes
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import pytest
from mhfu import addresses
from mhfu.mips import decode
from modkit_testing import mips as asm
from rabbitizer import Instruction
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UcError

BASE = int(addresses.USER_RAM) + 0x100000  # where the words are decoded
CFG = BASE + 0x4000
RET = BASE + 0x3000
ORIG_AI = int(addresses.USER_RAM) + 0x200000
ORIG_ACT = ORIG_AI + 0x100
BRAIN_FN = ORIG_AI + 0x200
ORIG_QRY = ORIG_AI + 0x300
CHG = BASE + 0x5000
SP, T7 = 29, 15

SHIM = """
#include "em_vhook_stubs.h"
extern "C" {
int ai(uint32_t *o, uint32_t cfg, uint32_t orig, uint32_t ret, uint32_t brain, int *ov)
{ return emv_build_ai_stub(o, STUB_AI_INSNS, cfg, orig, ret, brain, ov); }
int act(uint32_t *o, uint32_t cfg, uint32_t orig, uint32_t moves, int *ov)
{ return emv_build_act_stub(o, STUB_ACT_INSNS, cfg, orig, moves, ov); }
int qry_cap(void) { return STUB_QRY_INSNS; }
int qry(uint32_t *o, uint32_t chg, uint32_t orig, uint32_t ret, int *ov)
{ return emv_build_query_stub(o, STUB_QRY_INSNS, chg, orig, ret, ov); }
int cfg_size(void) { return CFG_SIZE; }
int cfg_step(void) { return CFG_STEP_FN; }
int evt(uint32_t *o, uint32_t cfg, uint32_t orig, uint32_t ret, int *ov)
{ return emv_build_events_stub(o, STUB_EVT_INSNS, cfg, orig, ret, ov); }
int cfg_mute(void) { return CFG_MUTE_ENT; }
int cfg_muted(void) { return CFG_MUTED; }
int act_frame(void) { return ACT_FRAME; }
int cfg_react(void) { return CFG_REACT_ENT; }
int cfg_sub(void) { return CFG_SUB_BASE; }
int cfg_req(void) { return CFG_REQ_PENDING; }
int cfg_own_enters(void) { return CFG_OWN_ENTERS; }
int cfg_own_last(void) { return CFG_OWN_LAST; }
int cfg_ring(void) { return CFG_RING; }
int cfg_ring_idx(void) { return CFG_RING_IDX; }
int cfg_want(void) { return CFG_WANT_MAIN; }
int cfg_patch(void) { return CFG_PATCH_OFF; }
int cfg_sink(void) { return CFG_SINK; }
int sub_any(void) { return SUB_ANY; }
int ret_stub(uint32_t *o) { return emv_build_ret_stub(o); }
}
"""


class Stubs:
    def __init__(
        self, lib: ctypes.CDLL, ai_words: list[int], act: list[int], qry: list[int]
    ) -> None:
        self.lib, self.ai_words, self.act, self.qry = lib, ai_words, act, qry
        self.cfg_size, self.act_frame = lib.cfg_size(), lib.act_frame()
        out = (ctypes.c_uint32 * 4)()
        self.return_stub = list(out[: lib.ret_stub(out)])  # the stub the others return by


@pytest.fixture(scope="module")
def stubs(host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory) -> Stubs:
    shim = tmp_path_factory.mktemp("shim") / "shim.cpp"
    shim.write_text(SHIM)
    lib = host_lib(str(shim))  # an absolute path overrides the framework/ prefix
    out, overflow = (ctypes.c_uint32 * 1024)(), ctypes.c_int(0)
    ai_count = lib.ai(out, CFG, ORIG_AI, RET, BRAIN_FN, ctypes.byref(overflow))
    ai_words = list(out[:ai_count])
    act_count = lib.act(out, CFG, ORIG_ACT, BASE + 0x8000, ctypes.byref(overflow))
    act = list(out[:act_count])
    qry_count = lib.qry(out, CHG, ORIG_QRY, RET, ctypes.byref(overflow))
    assert not overflow.value, "a stub outgrew its slot"
    return Stubs(lib, ai_words, act, list(out[:qry_count]))


def _ins(words: list[int]) -> list[Instruction]:
    return [decode(word, BASE + 4 * index) for index, word in enumerate(words)]


def _sp_uses(words: list[int]) -> list[int]:
    """Words naming $sp as a GPR: FPU arithmetic and J-type have none; lwc1/swc1 only a base."""
    uses = []
    for word in words:
        opcode = word >> 26
        if opcode in (0x02, 0x03) or (opcode == 0x11 and (word >> 21) & 31 not in (0, 4)):
            continue
        regs = (
            {(word >> 21) & 31}
            if opcode in (0x31, 0x39)
            else {(word >> 21) & 31, (word >> 16) & 31}
        )
        if opcode == 0:
            regs.add((word >> 11) & 31)
        if SP in regs:
            uses.append(word)
    return uses


def _imm(word: int) -> int:
    return ctypes.c_int16(word & 0xFFFF).value


def test_branchless(stubs: Stubs) -> None:
    for words in (stubs.ai_words, stubs.act, stubs.qry):
        assert not any(instruction.isBranch() for instruction in _ins(words))


def test_ai_stub_is_frame_free_and_ends_in_one_jr(stubs: Stubs) -> None:
    assert _sp_uses(stubs.ai_words) == []
    ins = _ins(stubs.ai_words)
    assert not any(instruction.isJumpWithAddress() for instruction in ins)
    assert ins[-2].isJump() and not ins[-2].isJrRa() and ins[-1].isNop()
    for index, instruction in enumerate(ins):
        if instruction.isJump():  # the calls' jalr and the tail's jr
            assert ins[index + 1].isNop()


# the slot-29 stub run in unicorn, at addresses inside the machine
STUB, RUN_CFG, RUN_RET, RUN_ORIG = 0x10000, 0x14000, 0x13000, 0x20000
STEP, SEEN, ENTITY, CALLER = 0x30000, 0x7F00, 0x40000, 0x50000  # SEEN: a 16-bit offset
BRAIN, BRAIN_SEEN, BRAIN_CALLS, ORDER = 0x31000, 0x7F10, 0x7F14, 0x7F18


def _run_ai(stubs: Stubs, mips: Any, step: int | None, request: bool = False) -> tuple[Any, int]:
    """Runs the stub as the engine calls the AI step; returns the machine and where it went.
    The step keeps the brain's call count at ORDER; `request` leaves one pending in the block."""
    out, overflow = (ctypes.c_uint32 * 1024)(), ctypes.c_int(0)
    word_count = stubs.lib.ai(out, RUN_CFG, RUN_ORIG, RUN_RET, BRAIN, ctypes.byref(overflow))
    machine = mips()
    player = int(addresses.PLAYER_ENTITY) & ~0xFFF
    machine.unicorn.mem_map(player, 0x1000)
    machine.write(STUB, list(out[:word_count]))
    machine.write(RUN_RET, stubs.return_stub)
    machine.write(RUN_CFG, [0] * (stubs.cfg_size // 4))
    machine.write(  # the brain: remember a0, count the calls, clobber the argument registers
        BRAIN,
        [
            asm.sw("a0", BRAIN_SEEN, "zero"),
            asm.lw("t0", BRAIN_CALLS, "zero"),
            asm.addiu("t0", "t0", 1),
            asm.sw("t0", BRAIN_CALLS, "zero"),
            asm.addiu("a0", "zero", 0x77),
            asm.addiu("a1", "zero", 0x77),
            asm.jr("ra"),
            asm.NOP,
        ],
    )
    if step is not None:  # v0 = step; remember a0 and how often the brain ran before
        machine.write(
            STEP,
            [
                asm.sw("a0", SEEN, "zero"),
                asm.lw("t0", BRAIN_CALLS, "zero"),
                asm.sw("t0", ORDER, "zero"),
                asm.jr("ra"),
                asm.addiu("v0", "zero", step),
            ],
        )
        machine.write(RUN_CFG + stubs.lib.cfg_step(), [STEP])
    if request:  # (3, 6) mode 1
        machine.write(RUN_CFG + stubs.lib.cfg_req(), [1, 0x010603])
    for reg, value in (("a0", ENTITY), ("a1", 0x11), ("a2", 0x22), ("a3", 0x33), ("ra", CALLER)):
        machine.set_reg(reg, value)
    machine.set_reg("sp", 0x3F000)
    went: list[int] = []
    for stop in (RUN_ORIG, CALLER):
        machine.on_address(
            stop, lambda machine, address=stop: (went.append(address), machine.unicorn.emu_stop())
        )
    with suppress(UcError):
        machine.unicorn.emu_start(STUB, 0xFFFFFFF0, count=5000)
    assert len(went) == 1
    return machine, went[0]


def test_ai_stub_without_a_step_tail_calls_the_original(stubs: Stubs, mips: Any) -> None:
    machine, went = _run_ai(stubs, mips, None)
    assert went == RUN_ORIG
    assert [machine.reg(reg) for reg in ("a0", "a1", "a2", "a3", "ra")] == [
        ENTITY,
        0x11,
        0x22,
        0x33,
        CALLER,
    ]
    assert machine.read(BRAIN_SEEN, 2) == [ENTITY, 1]  # the brain once, with the entity


def test_ai_stub_step_that_declines_runs_the_original(stubs: Stubs, mips: Any) -> None:
    machine, went = _run_ai(stubs, mips, 0)
    assert went == RUN_ORIG and machine.read(SEEN) == [ENTITY] and machine.reg("a0") == ENTITY


def test_ai_stub_step_that_takes_the_frame_returns(stubs: Stubs, mips: Any) -> None:
    machine, went = _run_ai(stubs, mips, 1)
    assert went == CALLER and machine.read(SEEN) == [ENTITY] and machine.reg("v0") == 0


def test_ai_stub_leaves_the_request_to_the_brain_then_steps(stubs: Stubs, mips: Any) -> None:
    """The brain issues a request (the dispatcher is unmapped here), then the step runs."""
    machine, went = _run_ai(stubs, mips, 0, request=True)
    assert went == RUN_ORIG and machine.read(ORDER) == [1]
    assert machine.read(RUN_CFG + stubs.lib.cfg_req()) == [1]


def test_act_stub_uses_only_its_frame(stubs: Stubs) -> None:
    uses = _sp_uses(stubs.act)
    adjusts = sorted(_imm(word) for word in uses if word >> 26 == 0x09)  # addiu sp, sp, imm
    assert adjusts == [-stubs.act_frame, stubs.act_frame]
    assert all(0 <= _imm(word) < stubs.act_frame for word in uses if word >> 26 in (0x23, 0x2B))
    ins = _ins(stubs.act)
    calls = [
        instruction.getInstrIndexAsVram() for instruction in ins if instruction.isJumpWithAddress()
    ]
    assert calls == [ORIG_ACT] and ins[-2].isJrRa()


def test_config_offsets_in_block(stubs: Stubs) -> None:
    for words in (stubs.ai_words, stubs.act):
        for word, instruction in zip(words, _ins(words), strict=True):
            if (instruction.doesLoad() or instruction.doesStore()) and (word >> 21) & 31 == T7:
                assert 0 <= _imm(word) < stubs.cfg_size


def _run_events(stubs: Stubs, mips: Any, muted: int) -> tuple[Any, int]:
    out, overflow = (ctypes.c_uint32 * 64)(), ctypes.c_int(0)
    word_count = stubs.lib.evt(out, RUN_CFG, RUN_ORIG, RUN_RET, ctypes.byref(overflow))
    assert not overflow.value
    words = list(out[:word_count])
    assert not any(instruction.isBranch() for instruction in _ins(words)) and _sp_uses(words) == []
    machine = mips()
    machine.write(STUB, words)
    machine.write(RUN_RET, stubs.return_stub)
    machine.write(RUN_CFG, [0] * (stubs.cfg_size // 4))
    machine.write(RUN_CFG + stubs.lib.cfg_mute(), [muted])
    machine.set_reg("a0", ENTITY)
    machine.set_reg("ra", CALLER)
    went: list[int] = []
    for stop in (RUN_ORIG, CALLER):
        machine.on_address(
            stop, lambda machine, address=stop: (went.append(address), machine.unicorn.emu_stop())
        )
    with suppress(UcError):
        machine.unicorn.emu_start(STUB, 0xFFFFFFF0, count=200)
    assert len(went) == 1
    return machine, went[0]


def test_events_stub_skips_the_muted_entity(stubs: Stubs, mips: Any) -> None:
    machine, went = _run_events(stubs, mips, ENTITY)
    assert went == CALLER and machine.read(RUN_CFG + stubs.lib.cfg_muted()) == [1]


def test_events_stub_runs_any_other(stubs: Stubs, mips: Any) -> None:
    for muted in (0, ENTITY + 0x800):
        machine, went = _run_events(stubs, mips, muted)
        assert went == RUN_ORIG and machine.reg("a0") == ENTITY
        assert machine.read(RUN_CFG + stubs.lib.cfg_muted()) == [0]


def _run_act(
    stubs: Stubs,
    mips: Any,
    sub: int,
    gate: int,
    table: bool = False,
    parts: int = 0xFF,
    budget: tuple[int, int] = (0xFF, 0xFF),
) -> tuple[Any, list[int]]:
    """Runs the slot-32 stub on an enter-action (ENTITY, 4, sub, 2) with the reaction entry armed
    for ENTITY's flinch of `parts` and BUDGET_VALUE stored for an entered pair `budget`; returns
    the machine and the (main, sub) the original got."""
    out, overflow = (ctypes.c_uint32 * 1024)(), ctypes.c_int(0)
    word_count = stubs.lib.act(out, RUN_CFG, RUN_ORIG, MOVES, ctypes.byref(overflow))
    machine = mips()
    machine.write(STUB, list(out[:word_count]))
    machine.write(RUN_ORIG, [asm.jr("ra"), asm.NOP])
    machine.write(RUN_CFG, [0] * (stubs.cfg_size // 4))
    react_address = RUN_CFG + stubs.lib.cfg_react()
    gate_off = int(addresses.ENTITY.FLINCH_MASK)
    to_word = 4 | (0 << 8) | (2 << 16) | (parts << 24)  # main, to (0, 2), parts
    machine.write(react_address, [ENTITY, 0b100100011, to_word, gate_off])
    machine.unicorn.mem_write(ENTITY + gate_off, bytes([gate]))
    if table:  # a standing substitution of main 4, any sub, to (1, 3)
        machine.write(RUN_CFG + stubs.lib.cfg_sub(), [0x0301FE10, 0xFFFFFFFF])
    machine.unicorn.mem_write(RUN_CFG + stubs.lib.cfg_want(), bytes(budget))
    machine.write(RUN_CFG + stubs.lib.cfg_patch(), [BUDGET | 0x801, BUDGET_VALUE])  # bounded
    got: list[int] = []
    machine.on_address(RUN_ORIG, lambda machine: got.extend([machine.reg("a1"), machine.reg("a2")]))
    for reg, value in (("a0", ENTITY), ("a1", 4), ("a2", sub), ("a3", 2), ("ra", CALLER)):
        machine.set_reg(reg, value)
    machine.set_reg("sp", 0x3F000)
    machine.run(STUB, CALLER, count=2000)
    return machine, got


def test_act_stub_replaces_a_flinch(stubs: Stubs, mips: Any) -> None:
    machine, got = _run_act(stubs, mips, 1, 1)
    hits, last = machine.read(RUN_CFG + stubs.lib.cfg_react() + 0x10, 2)
    assert got == [0, 2] and (hits, last) == (1, 0x20401)


def test_act_stub_leaves_the_rest(stubs: Stubs, mips: Any) -> None:
    for sub, gate, table, want in (
        (1, 0, False, [4, 1]),
        (4, 1, False, [4, 4]),
        (1, 1, True, [1, 3]),
    ):
        machine, got = _run_act(stubs, mips, sub, gate, table)
        assert got == want and machine.read(RUN_CFG + stubs.lib.cfg_react() + 0x10) == [0]


BUDGET, BUDGET_VALUE = int(addresses.ENTITY.ACTION_BUDGET), 30


@pytest.mark.parametrize(
    ("sub", "gate", "want", "stored"),
    [
        (1, 0, (4, 1), True),
        (1, 0, (4, "any"), True),
        (1, 0, (4, 2), False),
        (1, 1, (0, 2), True),  # the pair entered: the flinch's replacement
        (1, 1, (4, 1), False),
    ],
)
def test_act_stub_stores_the_budget_for_the_pair_entered(
    stubs: Stubs, mips: Any, sub: int, gate: int, want: tuple[int, Any], stored: bool
) -> None:
    budget = (want[0], stubs.lib.sub_any() if want[1] == "any" else want[1])
    machine, _ = _run_act(stubs, mips, sub, gate, budget=budget)
    entity, sink = machine.read(ENTITY + BUDGET)[0], machine.read(RUN_CFG + stubs.lib.cfg_sink())[0]
    assert (entity == BUDGET_VALUE, sink == BUDGET_VALUE) == (stored, not stored)


def test_act_stub_takes_only_its_parts(stubs: Stubs, mips: Any) -> None:
    for gate, parts, want in ((0b10, 0b01, [4, 1]), (0b11, 0b01, [0, 2]), (0b10, 0, [4, 1])):
        _, got = _run_act(stubs, mips, 1, gate, parts=parts)
        assert got == want


MOVES = 0x60000  # the own-move registry in the machine
OWN, COMBO = int(addresses.OWN_MOVE_MAIN), int(addresses.OWN_COMBO_MAIN)
COMBO_ID = int(addresses.EM_COMBO_ID)
SLOTS = addresses.EM_MOVES.MOVES.count or 0
HUB = (0, 2)


def _run_own(
    stubs: Stubs, mips: Any, main: int, sub: int, valid: tuple[int, ...] = (), moves: int = MOVES
) -> tuple[Any, list[int], list[int]]:
    """Runs the slot-32 stub on an enter-action (ENTITY, main, sub, 1) with a registry whose slots
    in `valid` hold a move riding carrier (3, 10 + slot); `moves` 0 builds it with no registry.
    Returns the machine, what the original got (a0..a3) and the addresses read past the registry."""
    out, overflow = (ctypes.c_uint32 * 1024)(), ctypes.c_int(0)
    word_count = stubs.lib.act(out, RUN_CFG, RUN_ORIG, moves, ctypes.byref(overflow))
    assert not overflow.value
    machine = mips()
    machine.write(STUB, list(out[:word_count]))
    machine.write(RUN_ORIG, [asm.jr("ra"), asm.NOP])
    machine.write(RUN_CFG, [0] * (stubs.cfg_size // 4))
    size = int(addresses.EM_OWN.size)
    for slot in range(256):  # a word the stub must not trust past the registry
        address = MOVES + int(addresses.EM_MOVES.MOVES) + slot * size
        if slot in valid or slot >= SLOTS:
            machine.write(address + int(addresses.EM_OWN.VALID), [1])
        machine.unicorn.mem_write(
            address + int(addresses.EM_OWN.MOVE) + int(addresses.MOVE.CARRIER_MAIN),
            bytes([3, (10 + slot) & 0xFF]),
        )
    got: list[int] = []
    machine.on_address(
        RUN_ORIG,
        lambda machine: got.extend(machine.reg(register) for register in ("a0", "a1", "a2", "a3")),
    )
    strays: list[int] = []
    past = MOVES + int(addresses.EM_MOVES.size)
    machine.unicorn.hook_add(
        UC_HOOK_MEM_READ,
        lambda _unicorn, _access, addr, _size, _value, _user_data: strays.append(addr),
        begin=past,
        end=past + 0x8000,
    )
    for reg, value in (("a0", ENTITY), ("a1", main), ("a2", sub), ("a3", 1), ("ra", CALLER)):
        machine.set_reg(reg, value)
    machine.set_reg("sp", 0x3F000)
    machine.run(STUB, CALLER, count=2000)
    return machine, got, strays


def _req(stubs: Stubs, machine: Any) -> list[int]:
    """The play filed (EM_MOVES REQ_ENT, REQ_SLOT, REQ_FORCE), then own_enters and own_last."""
    reg = (addresses.EM_MOVES.REQ_ENT, addresses.EM_MOVES.REQ_SLOT, addresses.EM_MOVES.REQ_FORCE)
    last = machine.read(RUN_CFG + stubs.lib.cfg_own_last())[0]
    return [
        *(machine.read(MOVES + int(offset))[0] for offset in reg),
        machine.read(RUN_CFG + stubs.lib.cfg_own_enters())[0],
        last,
    ]


def test_own_enter_enters_the_carrier_and_files_the_play(stubs: Stubs, mips: Any) -> None:
    machine, got, strays = _run_own(stubs, mips, OWN, 3, valid=(3,))
    assert got == [ENTITY, 3, 13, 1]  # the carrier (3, 13), the mode as the script gave it
    assert _req(stubs, machine) == [ENTITY, 3, 1, 1, 4]  # own_last is slot + 1
    ring = machine.read(
        RUN_CFG + stubs.lib.cfg_ring() + 4 * machine.read(RUN_CFG + stubs.lib.cfg_ring_idx())[0]
    )
    assert ring == [(1 << 16) | (OWN << 8) | 3]  # the ring keeps (16, 3)
    assert strays == []


def test_own_enter_of_an_empty_slot_goes_to_the_hub(stubs: Stubs, mips: Any) -> None:
    machine, got, _ = _run_own(stubs, mips, OWN, 5, valid=(3,))
    assert got == [ENTITY, *HUB, 1]
    assert _req(stubs, machine) == [0, 0, 0, 1, 0]  # counted, no play filed


@pytest.mark.parametrize(("main", "sub"), [(COMBO, 0), (COMBO, 3), (COMBO, 255), (OWN, SLOTS)])
def test_a_combo_enters_the_hub_and_files_the_play(
    stubs: Stubs, mips: Any, main: int, sub: int
) -> None:
    """A combo's enter: em75's hub, no main 17, its id filed as a slot is (the brain refuses an
    id with no combo), and nothing read past the registry; a slot past it is filed the same way."""
    machine, got, strays = _run_own(stubs, mips, main, sub, valid=(0, 3))  # slot 0 holds a move
    assert got == [ENTITY, *HUB, 1]
    ident = sub + COMBO_ID * (main == COMBO)
    assert _req(stubs, machine) == [ENTITY, ident, 1, 1, ident + 1]
    assert strays == []
    ring = machine.read(
        RUN_CFG + stubs.lib.cfg_ring() + 4 * machine.read(RUN_CFG + stubs.lib.cfg_ring_idx())[0]
    )
    assert ring == [(1 << 16) | (main << 8) | sub]


def test_a_combo_with_no_registry_goes_to_the_hub(stubs: Stubs, mips: Any) -> None:
    machine, got, _ = _run_own(stubs, mips, COMBO, 3, moves=0)
    assert got == [ENTITY, *HUB, 1] and _req(stubs, machine) == [0, 0, 0, 1, 0]


def test_a_second_combo_enter_replaces_the_play(stubs: Stubs, mips: Any) -> None:
    machine, _, _ = _run_own(stubs, mips, COMBO, 3, valid=(3,))
    machine.set_reg("a0", ENTITY)
    for reg, value in (("a1", OWN), ("a2", 3), ("a3", 1), ("ra", CALLER), ("sp", 0x3F000)):
        machine.set_reg(reg, value)
    machine.run(STUB, CALLER, count=2000)
    assert _req(stubs, machine) == [
        ENTITY,
        3,
        1,
        2,
        4,
    ]  # a slot's enter after a combo's: the slot's


def test_own_enter_without_a_registry_goes_to_the_hub(stubs: Stubs, mips: Any) -> None:
    machine, got, _ = _run_own(stubs, mips, OWN, 3, valid=(3,), moves=0)
    assert got == [ENTITY, *HUB, 1] and _req(stubs, machine) == [0, 0, 0, 1, 0]


@pytest.mark.parametrize("main", [0, 1, 4, 7, 15, 18, 255])
@pytest.mark.parametrize("sub", [3, SLOTS, 255])
def test_any_other_main_is_left_alone(stubs: Stubs, mips: Any, main: int, sub: int) -> None:
    machine, got, _ = _run_own(stubs, mips, main, sub, valid=(3,))
    assert got == [ENTITY, main, sub, 1] and _req(stubs, machine) == [0, 0, 0, 0, 0]


def test_a_second_own_enter_replaces_the_play(stubs: Stubs, mips: Any) -> None:
    machine, _, _ = _run_own(stubs, mips, OWN, 3, valid=(3, 7))
    machine.set_reg("a0", ENTITY)
    for reg, value in (("a1", OWN), ("a2", 7), ("a3", 1), ("ra", CALLER), ("sp", 0x3F000)):
        machine.set_reg(reg, value)
    machine.run(STUB, CALLER, count=2000)
    assert _req(stubs, machine) == [ENTITY, 7, 1, 2, 8]


# --- the species' query, MONSTER_VTABLE.QUERY, answered for the charge block's monster

QRY_RET = 0x13000  # the ret stub
CHG_AT = 0x70000  # the charge block in the machine
OWNER = ENTITY + 0x1000
SAVED = (
    "s0",
    "s1",
    "s2",
    "s3",
    "s4",
    "s5",
    "s6",
    "s7",
    "gp",
    "sp",
    "fp",
    "ra",
    "a0",
    "a1",
    "a2",
    "a3",
)


def _run_query(
    stubs: Stubs,
    mips: Any,
    entity: int,
    arg: int,
    owner: int = OWNER,
    answers: tuple[int, ...] = (),
) -> tuple[Any, int, list[int]]:
    """Runs the query stub as the AI script's switch_query calls it: (entity, arg), the block's
    monster `owner` with `answers`. Returns the machine, where it went (the species' own query or
    the caller) and the data addresses it touched."""
    out, overflow = (ctypes.c_uint32 * 64)(), ctypes.c_int(0)
    word_count = stubs.lib.qry(out, CHG_AT, RUN_ORIG, QRY_RET, ctypes.byref(overflow))
    assert not overflow.value
    machine = mips()
    machine.write(STUB, list(out[:word_count]))
    machine.write(QRY_RET, stubs.return_stub)
    machine.write(CHG_AT + int(addresses.CHARGE.ANSWERS), [*answers, *[0] * (8 - len(answers))])
    machine.write(CHG_AT + int(addresses.CHARGE.ENTITY), [owner])
    touched: list[int] = []
    machine.unicorn.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
        lambda _unicorn, _access, addr, _size, _value, _user_data: touched.append(addr),
    )
    for index, reg in enumerate(SAVED):
        machine.set_reg(reg, 0x1000 + index if reg not in ("a0", "a1", "ra", "sp") else 0)
    for reg, value in (("a0", entity), ("a1", arg), ("ra", CALLER), ("sp", 0x3F000)):
        machine.set_reg(reg, value)
    went: list[int] = []
    for stop in (RUN_ORIG, CALLER):
        machine.on_address(
            stop, lambda machine, address=stop: (went.append(address), machine.unicorn.emu_stop())
        )
    with suppress(UcError):
        machine.unicorn.emu_start(STUB, 0xFFFFFFF0, count=200)
    assert len(went) == 1
    return machine, went[0], touched


def _asked(machine: Any) -> int:
    return int(machine.read(CHG_AT + int(addresses.CHARGE.ASKED))[0])


def test_query_stub_is_frame_free_and_ends_in_one_jr(stubs: Stubs) -> None:
    assert _sp_uses(stubs.qry) == [] and len(stubs.qry) <= stubs.lib.qry_cap()
    ins = _ins(stubs.qry)
    assert not any(instruction.isJumpWithAddress() for instruction in ins)
    assert ins[-2].isJump() and not ins[-2].isJrRa() and ins[-1].isNop()
    assert sum(1 for instruction in ins if instruction.isJump()) == 1


def test_query_answers_the_blocks_monster_from_its_table(stubs: Stubs, mips: Any) -> None:
    table = (1, 0, 5, 0, 7, 0, 1, 9)
    for arg, want in enumerate(table):
        machine, went, _ = _run_query(stubs, mips, OWNER, arg, answers=table)
        assert went == CALLER and machine.reg("v0") == want, arg
        assert _asked(machine) == 1


def test_query_past_the_table_answers_0(stubs: Stubs, mips: Any) -> None:
    for arg in (8, 9, 15, 16, 0x100, 0x7FFFFFFF, 0xFFFFFFFF):
        machine, went, _ = _run_query(stubs, mips, OWNER, arg, answers=(1,) * 8)
        assert went == CALLER and machine.reg("v0") == 0, arg


def test_query_of_any_other_entity_runs_the_species_own(stubs: Stubs, mips: Any) -> None:
    for entity in (ENTITY, OWNER + 0x800, OWNER - 4, 0):
        machine, went, _ = _run_query(stubs, mips, entity, 6, answers=(1,) * 8)
        assert went == RUN_ORIG and machine.reg("a0") == entity and machine.reg("a1") == 6
        assert _asked(machine) == 0


def test_query_with_no_monster_runs_the_species_own(stubs: Stubs, mips: Any) -> None:
    for entity in (0, ENTITY, OWNER):
        machine, went, _ = _run_query(stubs, mips, entity, 0, owner=0, answers=(1,) * 8)
        assert went == RUN_ORIG and _asked(machine) == 0


def test_query_keeps_the_callers_registers(stubs: Stubs, mips: Any) -> None:
    for entity in (OWNER, ENTITY):
        machine, _, _ = _run_query(stubs, mips, entity, 6, answers=(1,) * 8)
        want = {
            reg: 0x1000 + index
            for index, reg in enumerate(SAVED)
            if reg not in ("a0", "a1", "ra", "sp")
        }
        assert {reg: machine.reg(reg) for reg in want} == want
        assert (machine.reg("a0"), machine.reg("a1"), machine.reg("ra"), machine.reg("sp")) == (
            entity,
            6,
            CALLER,
            0x3F000,
        )


def test_query_touches_only_its_block(stubs: Stubs, mips: Any) -> None:
    size = int(addresses.CHARGE.size or 0)
    for entity, arg in ((OWNER, 3), (OWNER, 0xFFFFFFFF), (ENTITY, 6)):
        _, _, touched = _run_query(stubs, mips, entity, arg, answers=(1,) * 8)
        assert touched and all(CHG_AT <= address < CHG_AT + size for address in touched), (
            entity,
            arg,
        )
