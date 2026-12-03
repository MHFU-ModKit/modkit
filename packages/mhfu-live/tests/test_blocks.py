# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Finding a block by its canary word."""

import struct

from mhfu.memory import Image
from mhfu_live import blocks

CANARY, OFFSET = 0x4B4E4C42, 8
LOW = 0x2000_0000


def window(*canaries: int, size: int = 3 * blocks.CHUNK) -> bytearray:
    """`size` bytes from LOW with CANARY at each of these offsets."""
    raw = bytearray(size)
    for at in canaries:
        struct.pack_into("<I", raw, at, CANARY)
    return raw


def test_scan_finds_aligned_canaries_across_chunks(counting_space) -> None:
    across = blocks.CHUNK - 4  # the last word of the first chunk
    mem = counting_space([Image(bytes(window(0x100, 0x203, across)), LOW)])
    found = list(blocks.scan(mem, CANARY, OFFSET, LOW, LOW + 3 * blocks.CHUNK))
    assert found == [LOW + 0x100 - OFFSET, LOW + across - OFFSET]
    assert all(size <= blocks.CHUNK for _, size in mem.reads)


def test_scan_skips_unmapped_chunks(counting_space) -> None:
    mem = counting_space([Image(bytes(window(0x40, size=blocks.CHUNK)), LOW + blocks.CHUNK)])
    assert list(blocks.scan(mem, CANARY, 0, LOW, LOW + 2 * blocks.CHUNK)) == [
        LOW + blocks.CHUNK + 0x40
    ]


def test_locate_takes_the_first_accepted(counting_space) -> None:
    mem = counting_space([Image(bytes(window(0x100, 0x200)), LOW)])
    second = LOW + 0x200 - OFFSET
    windows = [(LOW, LOW + blocks.CHUNK), (LOW + blocks.CHUNK, LOW + 2 * blocks.CHUNK)]
    assert blocks.locate(mem, CANARY, OFFSET, windows, lambda address: address == second) == second


def test_locate_stops_after_a_refused_window(counting_space) -> None:
    mem = counting_space([Image(bytes(window(0x100, blocks.CHUNK + 0x100)), LOW)])
    windows = [(LOW, LOW + blocks.CHUNK), (LOW + blocks.CHUNK, LOW + 2 * blocks.CHUNK)]
    assert (
        blocks.locate(mem, CANARY, OFFSET, windows, lambda address: address > LOW + 0x1000) is None
    )
    assert max(address for address, _ in mem.reads) < LOW + blocks.CHUNK


def test_locate_searches_on_through_empty_windows(counting_space) -> None:
    mem = counting_space([Image(bytes(window(blocks.CHUNK + 0x100)), LOW)])
    windows = [(LOW, LOW + blocks.CHUNK), (LOW + blocks.CHUNK, LOW + 2 * blocks.CHUNK)]
    assert (
        blocks.locate(mem, CANARY, 0, windows, lambda address: True) == LOW + blocks.CHUNK + 0x100
    )
