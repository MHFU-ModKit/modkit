# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hook arbitration (hooks.cpp) on the host: owners, the when-quiet queue, detours."""

import ctypes
from collections.abc import Callable
from typing import Any

import pytest

OK, CONFLICT, NOSPACE, BADARG = 0, -1, -2, -3
PRE = ctypes.c_void_p(0x4000)  # any non-null helper; the host build never calls it
X, Y, D, S = 0x100, 0x200, 0x300, 0x400
SW_RA = 0xAFBF001C  # sw ra, 0x1c(sp)
ADDIU_SP = 0x27BDFFE0  # addiu sp, sp, -0x20


class Hooks:
    def __init__(self, lib: ctypes.CDLL, mips: Any) -> None:
        self.lib, self.mips = lib, mips
        lib.mhfu_hook_init()
        lib.host_reset()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.lib, name)

    def peek(self, addr: int) -> int:
        return int(self.lib.host_peek(addr))

    def poke(self, addr: int, *words: int) -> None:
        for index, word in enumerate(words):
            self.lib.host_poke(addr + 4 * index, word)

    def logged(self, needle: str) -> int:
        return int(self.lib.host_log_drain(needle.encode()))


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("src/core/hooks.cpp", "tests/hooks_host.cpp")
    u32, own = ctypes.c_uint32, ctypes.c_char_p
    lib.host_peek.restype = u32
    lib.host_peek.argtypes = [u32]
    lib.host_poke.argtypes = [u32, u32]
    lib.host_last_wrapper.restype = u32
    lib.host_log_drain.argtypes = [own]
    lib.mhfu_hook_word.argtypes = [u32, u32, own]
    lib.mhfu_hook_vtable.argtypes = [u32, u32, own]
    lib.mhfu_hook_word_when_quiet.argtypes = [u32, u32, u32, own]
    lib.mhfu_hook_call.argtypes = [u32, u32, ctypes.c_void_p, ctypes.c_void_p, own]
    lib.mhfu_hook_detour.argtypes = [u32, u32, u32, ctypes.c_void_p, own]
    lib.mhfu_hook_detour_now.argtypes = [u32, u32, u32, ctypes.c_void_p, own]
    lib.mhfu_hook_release.argtypes = [own]
    return lib


@pytest.fixture
def hooks(lib: ctypes.CDLL, mips: Any) -> Hooks:
    return Hooks(lib, mips)


def test_a_second_owner_conflicts_when_queueing(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    assert hooks.mhfu_hook_word_when_quiet(X, 1, 0xA, b"a") == OK
    assert hooks.mhfu_hook_word_when_quiet(X, 1, 0xB, b"b") == CONFLICT
    assert hooks.mhfu_hook_word(X, 0xB, b"b") == CONFLICT
    assert hooks.mhfu_hook_detour_now(X - 4, 0, 1, PRE, b"b") == CONFLICT
    assert hooks.mhfu_hook_word_when_quiet(X, 1, 0xA2, b"a") == OK  # the owner's update
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(X) == 0xA2


def test_a_mismatch_waits_and_logs_once(hooks: Hooks) -> None:
    hooks.poke(X, 7)
    assert hooks.mhfu_hook_word_when_quiet(X, 1, 0xA, b"a") == OK
    hooks.logged("")
    for _ in range(3):
        hooks.mhfu_hook_land_queued()
    assert (hooks.peek(X), hooks.logged("waits")) == (7, 1)
    hooks.poke(X, 1)
    hooks.mhfu_hook_land_queued()
    assert hooks.peek(X) == 0xA


def test_a_conflict_on_landing_drops_the_entry(hooks: Hooks) -> None:
    # the only way left to meet one: the owner took the address in another shape meanwhile
    assert hooks.mhfu_hook_word_when_quiet(X, 5, 0xA, b"a") == OK
    assert hooks.mhfu_hook_vtable(X, 5, b"a") == OK
    hooks.logged("")
    hooks.mhfu_hook_land_queued()
    hooks.mhfu_hook_land_queued()
    assert (hooks.logged("dropped"), hooks.peek(X)) == (1, 5)


def test_release_restores_and_unqueues(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    hooks.poke(Y, 2)
    assert hooks.mhfu_hook_word(X, 0xA, b"a") == OK
    assert hooks.mhfu_hook_word_when_quiet(Y, 2, 0xA, b"a") == OK
    hooks.mhfu_hook_release(b"a")
    hooks.mhfu_hook_land_queued()
    assert (hooks.peek(X), hooks.peek(Y)) == (1, 2)
    assert hooks.mhfu_hook_word(X, 0xB, b"b") == OK


def test_detour_now_reuses_its_wrapper(hooks: Hooks) -> None:
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"a") == OK
    wrapper = hooks.host_last_wrapper()
    patched = [hooks.mips.j(wrapper), 0]
    assert [hooks.peek(D), hooks.peek(D + 4)] == patched
    assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"a") == OK
    hooks.poke(D, ADDIU_SP, SW_RA)  # the overlay reloaded
    assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"a") == OK
    assert [hooks.peek(D), hooks.peek(D + 4)] == patched
    assert hooks.host_last_wrapper() == wrapper
    assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"b") == CONFLICT
    hooks.poke(D, 0x68000001, SW_RA)  # neither ours nor the expected words
    hooks.logged("")
    assert all(
        hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"a") == BADARG for _ in range(3)
    )
    assert hooks.logged("detour") == 1


def test_detour_refuses_displacing_a_branch(hooks: Hooks) -> None:
    beq, jal, jr_ra = 0x10400003, hooks.mips.jal(0x1000), hooks.mips.jr("ra")
    for word in (beq, jal, jr_ra):
        assert hooks.mhfu_hook_detour(D, word, SW_RA, PRE, b"a") == BADARG
        assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, word, PRE, b"a") == BADARG


def test_queued_detour_lands_both_words(hooks: Hooks) -> None:
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.mhfu_hook_detour(D, ADDIU_SP, SW_RA, PRE, b"a") == OK
    hooks.mhfu_hook_land_queued()
    assert [hooks.peek(D), hooks.peek(D + 4)] == [hooks.mips.j(hooks.host_last_wrapper()), 0]
    hooks.mhfu_hook_release(b"a")
    assert [hooks.peek(D), hooks.peek(D + 4)] == [ADDIU_SP, SW_RA]


def test_call_hook_lands_once(hooks: Hooks) -> None:
    target = 0x1000
    hooks.poke(S, hooks.mips.jal(target))
    assert hooks.mhfu_hook_call(S, target, PRE, None, b"a") == OK
    hooks.mhfu_hook_land_queued()
    wrapper = hooks.host_last_wrapper()
    assert hooks.peek(S) == hooks.mips.jal(wrapper)
    assert hooks.mhfu_hook_call(S, target, PRE, None, b"a") == OK  # again, same helper
    hooks.logged("")
    hooks.mhfu_hook_land_queued()
    assert (hooks.peek(S), hooks.host_last_wrapper()) == (hooks.mips.jal(wrapper), wrapper)
    assert hooks.logged("waits") == 0


def test_release_all_restores_every_owner(hooks: Hooks) -> None:
    hooks.poke(X, 1)
    hooks.poke(Y, 2)
    hooks.poke(D, ADDIU_SP, SW_RA)
    assert hooks.mhfu_hook_word(X, 0xA, b"a") == OK
    assert hooks.mhfu_hook_vtable(Y, 0xB, b"b") == OK
    assert hooks.mhfu_hook_detour_now(D, ADDIU_SP, SW_RA, PRE, b"mhfu_events") == OK
    hooks.mhfu_hook_release_all()
    assert [hooks.peek(X), hooks.peek(Y), hooks.peek(D), hooks.peek(D + 4)] == [
        1,
        2,
        ADDIU_SP,
        SW_RA,
    ]
