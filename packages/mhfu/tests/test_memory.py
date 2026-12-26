# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import addresses
from mhfu.memory import Image, Live, Space, Unmapped
from ppsspp_debug import Client
from ppsspp_debug.testing import ThreadedFake


def test_typed_reads():
    img = Image(struct.pack("<IhfB", 0xDEADBEEF, -2, 1.5, 7) + b"hi\0x", 0x1000)
    assert img.u32(0x1000) == 0xDEADBEEF
    assert img.s16(0x1004) == -2
    assert img.f32(0x1006) == 1.5
    assert img.u8(0x100A) == 7
    assert img.cstr(0x100B, 4) == "hi"


def test_writes_stay_in_the_copy():
    source = bytes(8)
    img = Image(source, 0x1000)
    img.write_u32(0x1004, 5)
    assert img.u32(0x1004) == 5
    assert source == bytes(8)


def test_unmapped():
    img = Image(bytes(8), 0x1000)
    with pytest.raises(Unmapped):
        img.u32(0x1006)
    with pytest.raises(Unmapped):
        img.u8(0xFFF)


def test_space():
    space = Space([Image(b"\1\0\0\0", 0x2000), Image(b"\2\0\0\0", 0x1000)])
    assert (space.u32(0x1000), space.u32(0x2000)) == (2, 1)
    assert 0x1800 not in space
    with pytest.raises(Unmapped):
        space.u8(0x1800)
    with pytest.raises(ValueError):
        Space([Image(bytes(8), 0x1000), Image(bytes(8), 0x1004)])


def test_space_reader_is_u8():
    space = Space([Image(b"\1\2", 0x2000), Image(b"\3", 0x1000)])
    read = space.reader()
    assert [read(address) for address in (0x1000, 0x2000, 0x2001)] == [
        space.u8(address) for address in (0x1000, 0x2000, 0x2001)
    ]
    for outside in (0x1001, 0x2002):
        with pytest.raises(Unmapped):
            read(outside)


def test_paused_is_one_stop_of_the_running_game():
    game = ThreadedFake(base=addresses.USER_RAM, size=0x1000, timeout=10)
    try:
        with Client.connect(port=game.fake.port, timeout=10) as client:
            mem = Live(client)
            with mem.paused():
                mem.write_u32(addresses.USER_RAM + 0x10, 7)
                assert game.fake.stepping and mem.u32(addresses.USER_RAM + 0x10) == 7
            assert not game.fake.stepping
    finally:
        game.close()
