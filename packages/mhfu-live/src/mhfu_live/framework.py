# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's status block, FW_STATUS, read from game memory: is the framework alive.

`locate` finds the block by its canary in the PRX image (it moves with the build), `read` takes
it in one request. Its beats advance while the framework's threads run, so two reads a second or
two apart tell a live framework from a dead one (`stalled`), after a savestate load too.
"""

from __future__ import annotations

from mhfu import addresses
from mhfu.memory import Image, Memory
from mhfu.structs import FrameworkStatus

from mhfu_live import blocks

__all__ = ["WINDOW", "locate", "read", "stalled", "status"]

WINDOW = 0x100000
"""Bytes from `FRAMEWORK_PRX` the scan covers: the PRX image, which its build budget keeps under
576 KB."""


def locate(mem: Memory) -> int | None:
    """The block's address, or None when no framework is loaded. The address table in the PRX
    holds FW_CANARY too, followed by a 0 where a block has its LAYOUT: that one is refused."""
    low = int(addresses.FRAMEWORK_PRX)
    return blocks.locate(
        mem,
        addresses.FW_CANARY,
        addresses.FW_STATUS.CANARY,
        [(low, low + WINDOW)],
        lambda address: mem.u32(address + addresses.FW_STATUS.LAYOUT) != 0,
    )


def read(mem: Memory, address: int) -> FrameworkStatus:
    """The block at `address`, copied in one request. Check `current` before its counters: a
    block of another layout is read with this one's offsets."""
    size = addresses.FW_STATUS.size or 0
    return FrameworkStatus(Image(mem.read(address, size), address), address)


def status(mem: Memory) -> FrameworkStatus | None:
    """The block, found and read; None when no framework is loaded."""
    address = locate(mem)
    return None if address is None else read(mem, address)


def stalled(earlier: FrameworkStatus, later: FrameworkStatus) -> list[str]:
    """The threads (FW_THREAD names) whose beat did not advance between two reads. `lua_exec`
    beats per request served, so it stands still while no game-thread event reaches Lua."""
    return [name for name, beat in later.beats.items() if beat == earlier.beats[name]]
