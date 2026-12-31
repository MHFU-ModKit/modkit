# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hook arbitration (hooks.cpp) on the host, over a table of its own: owners, the when-quiet
queue, detours written at once, the stubs rows build, and targets that do not fit their row."""

import ctypes
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from modkit_testing import mips as asm
from modkit_testing import scripts

tool = scripts.load(Path(__file__).parents[1] / "tools" / "hooks.py")

Status = tool.Status
PRE, POST = 0x4000, 0x4400  # helpers by address; the host build never calls them
X, Y, D, S, B, SLOT, CALLEE = 0x100, 0x200, 0x300, 0x400, 0x500, 0x8, 0x1000
P, Q, J, ORIGINAL, INPUTS = 0x600, 0x700, 0x800, 0x2000, 0x3000
PICKER = int(addresses.ACTION_PICKER)  # the original of the "picker" row
SW_RA = 0xAFBF001C  # sw ra, 0x1c(sp)
ADDIU_SP = 0x27BDFFE0  # addiu sp, sp, -0x20
DEFINES = {
    "X": X,
    "W": X - 4,
    "Y": Y,
    "D": D,
    "S": S,
    "P": P,
    "Q": Q,
    "J": J,
    "CALLEE": CALLEE,
    "SLOT": SLOT,
    "NONE": 0,
}
WRAP_WORDS = 32  # MHFU_WRAP_WORDS
# each status as the compiler sees it, for the parse of hooks.h
STATUS_SHIM = '#include "mhfu/hooks.h"\n' + "".join(
    f'extern "C" int status_{name.lower()}(void) {{ return MHFU_HOOK_{name}; }}\n'
    for name in Status.__members__
)
# stands for a row's own builder: the inputs word, then NOPs, into the row's place
BUILDER_SHIM = """
#include "hooks.gen.h"
extern "C" uint32_t mhfu_em_build_query(uint32_t /*original*/, const mhfu_hook_target_t *target)
{
    if (target->cap < 8) return 0;
    for (int index = 0; index < target->cap; index++) target->at[index] = 0;
    target->at[0] = (uint32_t)(uintptr_t)target->inputs;
    return (uint32_t)(uintptr_t)target->at;
}
"""


def _row(site: str, kind: str, when: str, **fields: Any) -> dict[str, Any]:
    code = "data" if kind == "vtable" else "eboot"
    row = {"site": site, "kind": kind, "when": when, "code": code, "thread": "game"}
    return {**row, "stub": "function", "args": 0, "module": "framework", **fields}


DETOUR = {"stub": "wrap.pre_detour", "displaced": [ADDIU_SP, SW_RA]}
PRE_CALL_POST = "wrap.pre_call_post"
PLAIN_SLOT = _row("TEST_P", "vtable", "now", slot="TEST.NONE", stub=PRE_CALL_POST)
TABLE = tool.parse(
    {
        "hook": {
            "word_quiet": _row("TEST_X", "word", "quiet", displaced=[1]),
            "word_now": _row("TEST_Y", "word", "now", displaced=[2]),
            "over_x": _row("TEST_W", "detour", "now", **DETOUR),
            "vtable_x": _row("TEST_X", "vtable", "now", slot="TEST.NONE"),
            "vtable_y": _row("TEST_Y", "vtable", "now", slot="TEST.NONE"),
            "field": _row("TEST.BASE", "vtable", "now", slot="TEST.SLOT"),
            "detour_quiet": _row("TEST_D", "detour", "quiet", **DETOUR),
            "detour_now": _row("TEST_D", "detour", "overlay_load", **DETOUR),
            "call": _row("TEST_S", "call", "quiet", callee="TEST_CALLEE", stub="wrap.pre_call"),
            "slot_p": PLAIN_SLOT,
            "slot_q": _row("TEST_Q", "vtable", "now", slot="TEST.NONE", stub=PRE_CALL_POST),
            "picker": {**PLAIN_SLOT, "original": "ACTION_PICKER"},
            "built": _row("TEST_J", "word", "now", displaced=[3], stub="em_vhook.query"),
        }
    }
)
ID = {hook.name: index for index, hook in enumerate(TABLE)}


class Target(ctypes.Structure):
    _fields_ = [
        ("owner", ctypes.c_char_p),
        ("pre", ctypes.c_void_p),
        ("post", ctypes.c_void_p),
        ("call", ctypes.c_uint32),
        ("base", ctypes.c_uint32),
        ("at", ctypes.POINTER(ctypes.c_uint32)),
        ("cap", ctypes.c_int),
        ("inputs", ctypes.c_void_p),
    ]


def _place(words: int) -> tuple[Any, int]:
    """A buffer for a stub built in place, and its address as the host build writes it."""
    buffer = (ctypes.c_uint32 * words)()
    return buffer, ctypes.addressof(buffer) & 0xFFFFFFFF


class Hooks:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.mhfu_hook_init()
        lib.host_reset()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.lib, name)

    def install(self, row: str, owner: bytes | None, **target: Any) -> int:
        return int(self.lib.mhfu_hook_install(ID[row], ctypes.byref(Target(owner, **target))))

    def pristine(self, row: str) -> int:
        return int(self.lib.mhfu_hook_pristine(ID[row], 0))

    def peek(self, addr: int, count: int = 1) -> list[int]:
        return [int(self.lib.host_peek(addr + 4 * index)) for index in range(count)]

    def poke(self, addr: int, *words: int) -> None:
        for index, word in enumerate(words):
            self.lib.host_poke(addr + 4 * index, word)

    def logged(self, needle: str) -> int:
        return int(self.lib.host_log_drain(needle.encode()))

    def cave(self, addr: int, count: int) -> list[int]:
        words = ctypes.POINTER(ctypes.c_uint32)()
        base = self.lib.host_cave(ctypes.byref(words))
        return [words[(addr - base) // 4 + index] for index in range(count)]


@pytest.fixture(scope="module")
def lib(host_compile: Callable[..., None], tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("hooks")
    (gen / "hooks.gen.h").write_text(tool.render_ids(TABLE), encoding="utf-8")
    (gen / "hooks.gen.inc").write_text(tool.render_rows(TABLE), encoding="utf-8")
    (gen / "status.cpp").write_text(STATUS_SHIM, encoding="utf-8")
    (gen / "builder.cpp").write_text(BUILDER_SHIM, encoding="utf-8")
    header = addresses.RENDER["c"](addresses.table()) + "".join(
        f"#define MHFU_TEST_{name} {value:#x}u\n" for name, value in DEFINES.items()
    )
    out = gen / "lib.so"
    framework = Path(__file__).parents[1]
    sources = [
        framework / "src/core/hooks.cpp",
        framework / "src/core/wrap.cpp",
        framework / "tests/hooks_host.cpp",
        gen / "status.cpp",
        gen / "builder.cpp",
    ]
    host_compile(sources, "-shared", "-fPIC", "-O1", f"-I{gen}", "-o", str(out), header=header)
    lib = ctypes.CDLL(str(out))
    u32 = ctypes.c_uint32
    lib.host_peek.restype = u32
    lib.host_peek.argtypes = [u32]
    lib.host_poke.argtypes = [u32, u32]
    lib.host_last_wrapper.restype = u32
    lib.host_cave.restype = u32
    lib.host_cave.argtypes = [ctypes.POINTER(ctypes.POINTER(u32))]
    lib.host_log_drain.argtypes = [ctypes.c_char_p]
    lib.mhfu_hook_install.argtypes = [ctypes.c_int, ctypes.POINTER(Target)]
    lib.mhfu_hook_original.restype = u32
    lib.mhfu_hook_original.argtypes = [u32]
    lib.mhfu_hook_address.restype = u32
    lib.mhfu_hook_address.argtypes = [ctypes.c_int, u32]
    lib.mhfu_hook_pristine.argtypes = [ctypes.c_int, u32]
    lib.mhfu_hook_release.argtypes = [ctypes.c_char_p]
    return lib


@pytest.fixture
def hooks(lib: ctypes.CDLL) -> Hooks:
    return Hooks(lib)


def test_a_second_owner_conflicts_when_queueing(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    assert hooks.install("word_quiet", b"a", call=0xA0) == Status.OK
    assert hooks.install("word_quiet", b"b", call=0xB0) == Status.CONFLICT
    assert hooks.install("over_x", b"b", pre=PRE) == Status.CONFLICT
    assert hooks.install("word_quiet", b"a", call=0xA4) == Status.OK  # the owner's update
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(X) == [asm.j(0xA4)]


def test_a_mismatch_waits_and_logs_once(hooks: Hooks) -> None:
    hooks.poke(X, 7)
    assert hooks.install("word_quiet", b"a", call=0xA0) == Status.OK
    hooks.logged("")
    for _ in range(3):
        hooks.mhfu_hook_land_queued()
    assert (hooks.peek(X), hooks.logged("waits")) == ([7], 1)
    hooks.poke(X, 1)
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(X) == [asm.j(0xA0)]


def test_a_conflict_on_landing_drops_the_entry(hooks: Hooks) -> None:
    # the owner took the address in another shape meanwhile, leaving the expected word
    hooks.poke(X, 1)
    assert hooks.install("word_quiet", b"a", call=0xA0) == Status.OK
    assert hooks.install("vtable_x", b"a", call=1) == Status.OK
    hooks.logged("")
    hooks.mhfu_hook_land_queued()
    hooks.mhfu_hook_land_queued()
    assert (hooks.logged("dropped"), hooks.peek(X)) == (1, [1])


def test_release_restores_and_unqueues(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    hooks.poke(Y, 2)
    assert hooks.install("word_now", b"a", call=0xA0) == Status.OK
    assert hooks.peek(Y) == [asm.j(0xA0)]
    assert hooks.install("word_quiet", b"a", call=0xA0) == Status.OK
    hooks.mhfu_hook_release(b"a")
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(X) + hooks.peek(Y) == [1, 2]
    assert hooks.install("word_now", b"b", call=0xB0) == Status.OK


def test_a_detour_written_at_once_reuses_its_wrapper(hooks: Hooks) -> None:
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.pristine("detour_now") == 1
    assert hooks.install("detour_now", b"a", pre=PRE) == Status.OK
    wrapper = hooks.host_last_wrapper()
    patched = [asm.j(wrapper), 0]
    assert (hooks.peek(D, 2), hooks.pristine("detour_now")) == (patched, 0)
    hooks.poke(D, 0x68000001)  # a JIT marker over our J
    assert hooks.install("detour_now", b"a", pre=PRE) == Status.OK
    hooks.poke(D, ADDIU_SP, SW_RA)  # the overlay reloaded
    assert hooks.install("detour_now", b"a", pre=PRE) == Status.OK
    assert (hooks.peek(D, 2), hooks.host_last_wrapper()) == (patched, wrapper)
    assert hooks.install("detour_now", b"b", pre=PRE) == Status.CONFLICT


def test_a_detour_over_other_words_is_refused_and_logged_once(hooks: Hooks) -> None:
    hooks.poke(D, 0x68000001, SW_RA)
    hooks.logged("")
    assert [hooks.install("detour_now", b"a", pre=PRE) for _ in range(3)] == [Status.BADARG] * 3
    assert (hooks.logged("expected"), hooks.peek(D)) == (1, [0x68000001])


def test_a_queued_detour_lands_both_words(hooks: Hooks) -> None:
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.install("detour_quiet", b"a", pre=PRE) == Status.OK
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(D, 2) == [asm.j(hooks.host_last_wrapper()), 0]
    hooks.mhfu_hook_release(b"a")
    assert hooks.peek(D, 2) == [ADDIU_SP, SW_RA]


def test_a_call_lands_once(hooks: Hooks) -> None:
    hooks.poke(S, asm.jal(CALLEE))
    assert hooks.pristine("call") == 1
    assert hooks.install("call", b"a", pre=PRE) == Status.OK
    hooks.mhfu_hook_land_queued()
    wrapper = hooks.host_last_wrapper()
    assert hooks.peek(S) == [asm.jal(wrapper)]
    assert hooks.install("call", b"a", pre=PRE) == Status.OK  # again, same helper
    hooks.logged("")
    hooks.mhfu_hook_land_queued()
    assert (hooks.peek(S), hooks.host_last_wrapper()) == ([asm.jal(wrapper)], wrapper)
    assert hooks.logged("waits") == 0


def test_a_field_row_patches_its_base_plus_the_slot(hooks: Hooks) -> None:
    assert hooks.mhfu_hook_address(ID["field"], B) == B + SLOT
    assert hooks.install("field", b"a", call=0xA0, base=B) == Status.OK
    assert hooks.peek(B + SLOT) == [0xA0]


def test_a_slot_wrapper_calls_what_the_slot_held(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    wrapper = hooks.host_last_wrapper()
    words = hooks.cave(wrapper, WRAP_WORDS)
    assert hooks.peek(P) == [wrapper]
    assert {asm.jal(PRE), asm.jal(ORIGINAL), asm.jal(POST)} <= set(words)


def test_the_original_of_a_hooked_word_is_what_it_held(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    hooks.poke(Q, 0x1234)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    assert hooks.mhfu_hook_original(P) == ORIGINAL != hooks.peek(P)[0]
    assert hooks.mhfu_hook_original(Q) == 0x1234


def test_a_released_hooks_words_are_no_longer_originals(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    hooks.mhfu_hook_release(b"a")
    hooks.poke(P, 0x1234)
    assert hooks.mhfu_hook_original(P) == 0x1234


def test_slots_of_one_shape_share_their_wrapper(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    hooks.poke(Q, ORIGINAL)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    assert hooks.install("slot_q", b"a", pre=PRE, post=POST) == Status.OK
    assert hooks.peek(P) == hooks.peek(Q) == [hooks.host_last_wrapper()]


def test_a_reverted_slot_gets_its_wrapper_back(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    wrapper = hooks.host_last_wrapper()
    hooks.poke(P, ORIGINAL)  # the game wrote the slot back
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST) == Status.OK
    assert (hooks.peek(P), hooks.host_last_wrapper()) == ([wrapper], wrapper)
    hooks.mhfu_hook_release(b"a")
    assert hooks.peek(P) == [ORIGINAL]


def test_a_slot_holding_its_original_is_taken(hooks: Hooks) -> None:
    hooks.poke(P, PICKER)
    assert hooks.install("picker", b"a", pre=PRE, post=POST) == Status.OK
    wrapper = hooks.host_last_wrapper()
    assert hooks.peek(P) == [wrapper] and asm.jal(PICKER) in hooks.cave(wrapper, WRAP_WORDS)


def test_a_slot_holding_another_word_is_refused_and_logged_once(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    hooks.logged("")
    refused = [hooks.install("picker", b"a", pre=PRE, post=POST) for _ in range(3)]
    line = f"picker @0x{P:08x}: found 0x{ORIGINAL:08x}, expected the original 0x{PICKER:08x}"
    assert refused == [Status.NOT_ORIGINAL] * 3
    assert (hooks.logged(line), hooks.peek(P), hooks.host_cave_used()) == (1, [ORIGINAL], 0)


def test_a_reinstall_holds_to_the_original(hooks: Hooks) -> None:
    hooks.poke(P, PICKER)
    assert hooks.install("picker", b"a", pre=PRE, post=POST) == Status.OK
    wrapper = hooks.host_last_wrapper()
    assert hooks.install("picker", b"a", pre=PRE, post=POST) == Status.OK  # over its own stub
    hooks.poke(P, PICKER)  # the game wrote the slot back
    assert hooks.install("picker", b"a", pre=PRE, post=POST) == Status.OK
    assert hooks.peek(P) == [wrapper]
    hooks.poke(P, ORIGINAL)  # another function took the slot
    assert hooks.install("picker", b"a", pre=PRE, post=POST) == Status.NOT_ORIGINAL
    assert hooks.peek(P) == [ORIGINAL]


def test_a_slot_wrapper_built_in_place(hooks: Hooks) -> None:
    hooks.poke(P, ORIGINAL)
    buffer, address = _place(WRAP_WORDS)
    assert hooks.install("slot_p", b"a", pre=PRE, post=POST, at=buffer, cap=WRAP_WORDS) == Status.OK
    assert hooks.peek(P) == [address] and hooks.host_last_wrapper() == 0
    assert {asm.jal(PRE), asm.jal(ORIGINAL), asm.jal(POST)} <= set(buffer)


def test_a_builder_row_builds_in_its_place(hooks: Hooks) -> None:
    buffer, address = _place(20)
    assert hooks.install("built", b"a", at=buffer, cap=20, inputs=INPUTS) == Status.OK
    assert hooks.peek(J) == [asm.j(address)]
    assert list(buffer) == [INPUTS] + [asm.NOP] * 19


def test_a_builder_that_does_not_fit_is_refused(hooks: Hooks) -> None:
    buffer, _ = _place(4)
    hooks.poke(J, 3)
    assert hooks.install("built", b"a", at=buffer, cap=4, inputs=INPUTS) == Status.NOSPACE
    assert hooks.peek(J) == [3]


def test_release_all_restores_every_owner(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    hooks.poke(Y, 2)
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.install("vtable_x", b"a", call=0xA0) == Status.OK
    assert hooks.install("vtable_y", b"b", call=0xB0) == Status.OK
    assert hooks.install("detour_now", b"mhfu_events", pre=PRE) == Status.OK
    hooks.mhfu_hook_release_all()
    assert hooks.peek(X) + hooks.peek(Y) + hooks.peek(D, 2) == [1, 2, ADDIU_SP, SW_RA]


@pytest.mark.parametrize(
    ("row", "owner", "target"),
    [
        ("word_now", None, {"call": 0xA0}),
        ("word_now", b"a", {}),
        ("word_now", b"a", {"call": 0xA0, "pre": PRE}),
        ("vtable_x", b"a", {"call": 0xA0, "base": B}),
        ("field", b"a", {"call": 0xA0}),
        ("detour_now", b"a", {}),
        ("detour_now", b"a", {"pre": PRE, "call": 0xA0}),
        ("call", b"a", {"pre": PRE, "post": PRE}),
        ("call", b"a", {"pre": PRE, "call": 0xA0}),
        ("detour_now", b"a", {"pre": PRE, "at": "place", "cap": WRAP_WORDS}),
        ("slot_p", b"a", {"pre": PRE, "post": POST, "at": "place", "cap": WRAP_WORDS - 1}),
        ("slot_p", b"a", {"pre": PRE, "post": POST, "inputs": INPUTS}),
        ("built", b"a", {"at": "place", "cap": 16}),
        ("built", b"a", {"cap": 16, "inputs": INPUTS}),
        ("built", b"a", {"at": "place", "inputs": INPUTS}),
        ("word_now", b"a", {"call": 0xA0, "at": "place", "cap": 16}),
    ],
)
def test_a_target_that_does_not_fit_its_row_is_refused(
    hooks: Hooks, row: str, owner: bytes | None, target: dict[str, Any]
) -> None:
    buffer, _ = _place(WRAP_WORDS)
    fields = {name: buffer if value == "place" else value for name, value in target.items()}
    assert hooks.install(row, owner, **fields) == Status.BADARG


def test_the_statuses_are_the_compiled_ones(lib: ctypes.CDLL) -> None:
    compiled = {name: getattr(lib, f"status_{name.lower()}")() for name in Status.__members__}
    assert compiled == {name: int(status) for name, status in Status.__members__.items()}


@pytest.mark.parametrize("row_id", [-1, len(TABLE)])
def test_no_row_is_refused(hooks: Hooks, row_id: int) -> None:
    target = Target(b"a", call=0xA0)
    assert hooks.mhfu_hook_install(row_id, ctypes.byref(target)) == Status.BADARG
    assert hooks.mhfu_hook_address(row_id, 0) == 0
