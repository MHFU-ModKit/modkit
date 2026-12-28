# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's status block, found in the PRX image and read in one request."""

import struct

from mhfu import addresses, blocks
from mhfu.memory import Image
from mhfu_live import framework

PRX = int(addresses.FRAMEWORK_PRX)
BLOCK = PRX + 0x8F3A0
"""Where the block sits in the image: in its data, past the code."""
TABLE = PRX + 0x7A000
"""Where the address table keeps its copy of FW_CANARY."""
SIZE = addresses.FW_STATUS.size or 0


def image(beats: dict[str, int], *, layout: int = addresses.FW_LAYOUT, table: bool = True) -> bytes:
    """The PRX image: the block with these beats and `layout`, and the table's canary before it."""
    raw = bytearray(blocks.WINDOW)
    at = BLOCK - PRX
    struct.pack_into("<2I", raw, at, addresses.FW_CANARY, layout)
    for name, beat in beats.items():
        offset = addresses.FW_STATUS.BEATS + 4 * (addresses.FW_THREAD.number(name) - 1)
        struct.pack_into("<I", raw, at + offset, beat)
    if table:  # an entry {name, value, fields, names}: 0 where a block keeps its LAYOUT
        struct.pack_into("<4I", raw, TABLE - PRX, PRX + 0x100, addresses.FW_CANARY, 0, 0)
    return bytes(raw)


def test_found_past_the_address_table(counting_space) -> None:
    mem = counting_space([Image(image({"lua_host": 40}), PRX)])
    assert framework.locate(mem) == BLOCK
    block = framework.status(mem)
    assert block is not None and block.current and block.beats["lua_host"] == 40
    assert (BLOCK, SIZE) in mem.reads


def test_none_without_a_framework(counting_space) -> None:
    mem = counting_space([Image(bytes(blocks.WINDOW), PRX)])
    assert framework.status(mem) is None


def test_another_layout_is_found_but_not_current(counting_space) -> None:
    mem = counting_space([Image(image({}, layout=addresses.FW_LAYOUT + 1, table=False), PRX)])
    block = framework.status(mem)
    assert block is not None and not block.current


def test_stalled_names_threads_that_did_not_beat(counting_space) -> None:
    before = framework.read(counting_space([Image(image({"lua_host": 4}), PRX)]), BLOCK)
    after = framework.read(
        counting_space([Image(image({"lua_host": 9, "deferred": 2}), PRX)]), BLOCK
    )
    assert framework.stalled(before, after) == ["framework", "spawn_poll", "lua_exec"]
    assert framework.stalled(after, after) == list(addresses.FW_THREAD.names)
