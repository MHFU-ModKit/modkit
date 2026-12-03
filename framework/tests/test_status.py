# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The status block (src/core/internal.h) built on the host, read through FrameworkStatus."""

import ctypes
from collections.abc import Callable

import pytest
from mhfu import addresses
from mhfu.memory import Image
from mhfu.structs import FrameworkStatus

BASE = int(addresses.FRAMEWORK_PRX)
"""Where the reads place the block; any address does."""
LAST_EVENT = addresses.FW_EVENT.names[-1]


@pytest.fixture
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("tests/status_host.cpp")
    lib.host_status.restype = ctypes.c_void_p
    lib.host_status_add.argtypes = [ctypes.c_uint32]
    return lib


def status(lib: ctypes.CDLL) -> FrameworkStatus:
    raw = ctypes.string_at(lib.host_status(), addresses.FW_STATUS.size or 0)
    return FrameworkStatus(Image(raw, BASE), BASE)


def test_layout_matches(lib: ctypes.CDLL) -> None:
    block = status(lib)
    assert lib.host_status_size() == addresses.FW_STATUS.size
    assert block.current
    assert (block.ticks, sum(block.beats.values()), sum(block.events.values())) == (0, 0, 0)


def test_counters_move(lib: ctypes.CDLL) -> None:
    lib.host_status_add(addresses.FW_STATUS.TICKS)
    lib.host_status_add(addresses.FW_STATUS.HOOKS_FAILED)
    lib.host_status_beat(addresses.FW_THREAD.number("lua_exec"))
    lib.host_status_beat(addresses.FW_THREAD.number("lua_exec"))
    lib.host_status_event(addresses.FW_EVENT.number(LAST_EVENT) - 1)
    block = status(lib)
    assert (block.ticks, block.hooks_failed, block.hooks_ok) == (1, 1, 0)
    assert block.beats == {name: 2 * (name == "lua_exec") for name in addresses.FW_THREAD.names}
    assert block.events == {name: int(name == LAST_EVENT) for name in addresses.FW_EVENT.names}


def test_unknown_event_counts_nothing(lib: ctypes.CDLL) -> None:
    lib.host_status_event(len(addresses.FW_EVENT.names))
    lib.host_status_event(-1)
    block = status(lib)
    assert sum(block.beats.values()) + sum(block.events.values()) == 0
