# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's blocks in game memory, found by a canary word: they move with the PRX build.

`scan` lists the candidates in a range and `locate` takes the first one a check accepts, window
by window. Each read is one request of at most `CHUNK` bytes: a request stops the emulator.

    own_registry(mem)    # em_vhook's own moves
    move_player(mem)     # the move it plays
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, Iterator

from . import addresses
from .memory import Memory, Unmapped
from .structs import NO_OWN_MOVE, EmMoves, MoveState

__all__ = ["CHUNK", "WINDOW", "in_framework", "locate", "move_player", "own_registry", "scan"]

CHUNK = 0x40000
"""Bytes per request while scanning."""
WINDOW = 0x100000
"""Bytes from `FRAMEWORK_PRX` that hold the PRX image, which its build budget (framework/Makefile)
bounds, and the blocks it allocates first."""
MOVE_STATES = 5
"""The values MOVE_STATE.STATE takes."""


def scan(mem: Memory, canary: int, offset: int, low: int, high: int) -> Iterator[int]:
    """Blocks in [low, high) whose u32 at `offset` is `canary`; the word is aligned, so no chunk
    splits it. An unmapped chunk is skipped."""
    word = struct.pack("<I", canary)
    for address in range(low, high, CHUNK):
        try:
            raw = mem.read(address, min(CHUNK, high - address))
        except Unmapped:
            continue
        position = raw.find(word)
        while position >= 0:
            if (address + position) % 4 == 0:
                yield address + position - offset
            position = raw.find(word, position + 1)


def locate(
    mem: Memory,
    canary: int,
    offset: int,
    windows: Iterable[tuple[int, int]],
    accept: Callable[[int], bool],
) -> int | None:
    """The first block `accept` takes, scanning `windows` in turn; None when none is found, and
    once a window held a candidate that was refused: the block is there, so the rest holds no
    other."""
    for low, high in windows:
        seen = False
        for address in scan(mem, canary, offset, low, high):
            seen = True
            if accept(address):
                return address
        if seen:
            return None
    return None


def in_framework(
    mem: Memory, canary: int, offset: int, accept: Callable[[int], bool]
) -> int | None:
    """`locate` in the framework's image and first blocks; None when no framework is loaded. The
    image's own constants hold the canaries too, each in a row with a pointer to its name, so
    `accept` tests a field that no pointer passes for."""
    low = int(addresses.FRAMEWORK_PRX)
    return locate(mem, canary, offset, [(low, low + WINDOW)], accept)


def own_registry(mem: Memory) -> EmMoves | None:
    """em_vhook's own-move registry (nothing publishes its address)."""
    struct_ = addresses.EM_MOVES
    address = in_framework(
        mem,
        addresses.EM_MOVES_CANARY,
        struct_.MAGIC,
        lambda found: mem.u32(found + struct_.TAG_SLOT) <= NO_OWN_MOVE,
    )
    return None if address is None else EmMoves(mem, address)


def move_player(mem: Memory) -> MoveState | None:
    """The move player's block, with no need of cli_bridge.lua to publish it."""
    struct_ = addresses.MOVE_STATE
    address = in_framework(
        mem,
        addresses.MOVE_STATE_CANARY,
        struct_.MAGIC,
        lambda found: (
            mem.u8(found + struct_.STATE) < MOVE_STATES and mem.u8(found + struct_.OVER) <= 1
        ),
    )
    return None if address is None else MoveState(mem, address)
