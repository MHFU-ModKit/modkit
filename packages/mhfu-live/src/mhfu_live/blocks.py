# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's blocks in game memory, found by a canary word: they move with the PRX build.

`scan` lists the candidates in a range and `locate` takes the first one a check accepts, window
by window. Each read is one request of at most `CHUNK` bytes: a request stops the emulator.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, Iterator

from mhfu.memory import Memory, Unmapped

__all__ = ["CHUNK", "locate", "scan"]

CHUNK = 0x40000
"""Bytes per request while scanning."""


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
