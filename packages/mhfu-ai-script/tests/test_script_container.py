# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The AI script container: golden bytes, reading it back, refusing what is no container."""

import hashlib
import struct

import pytest
from mhfu_ai_script import container as container_module
from mhfu_ai_script.container import Container, ContainerError, Kind, container
from mhfu_ai_script.testing import (
    HEADER_OFFSET,
    LOAD_ADDRESS,
    NATIVE_BASE,
    ROW,
    edited_program,
    poke_bytes,
    sample_program,
)

STICK = bytes.fromhex(
    ""
    "4d48414901000500a321a31300000000400000004c0000009000000005000000"
    "a800000001000000b000000000000000b0000000000000000000000000000000"
    "0500010005000200ff000000000000003900050003003901050004003902ff00"
    "0102030405060708000000001000000020000000000000002800000000000000"
    "300000000000803f0000004000000000280000002c0000003000000038000000"
    "40000000000000003810bb0938000000"
)
FULL = bytes.fromhex(
    ""
    "4d48414901000500a321a3134000700a400000004c0000009000000005000000"
    "a800000001000000b00000000b00000008010000070000000000000000000000"
    "0500010005000200ff000000000000003900050003003901050004003902ff00"
    "01020304050607084000700a5000700a6000700a000000006800700a00000000"
    "7000700a0000803f0000004000000000280000002c0000003000000038000000"
    "40000000000000003810bb09380000000010bb09000000000410bb0904000000"
    "0810bb09080000000a10bb090a0000001010bb09100000001210bb0912000000"
    "1610bb09160000001810bb09180000001c10bb091c0000001e10bb091e000000"
    "2010bb09200000000010bb090000000010000000000000001010bb0910000000"
    "10000000000000002010bb092000000008000000020000002810bb0928000000"
    "08000000010000003010bb093000000008000000010000003810bb0938000000"
    "0c000000030000004410bb09440000000800000004000000"
)


# ---- the container


def fields(raw):
    """The header words after magic, version and row: id, load, then offset and size or count of
    the image, relocs, patches, origin and items."""
    magic, version, row, *words = struct.unpack_from("<4sHH12I", raw)
    return magic, version, row, words


def test_golden_stick():
    ir_program, img = sample_program()
    assert container(ir_program, img, 0, origin=False) == STICK
    magic, version, row, words = fields(STICK)
    assert (magic, version, row, words[1]) == (b"MHAI", 1, ROW, 0)
    assert words[2:] == [0x40, 76, 0x90, 5, 0xA8, 1, 0xB0, 0, 0xB0, 0]
    assert len(STICK) == 0xB0
    assert STICK[0x38:0x40] == bytes(8)


def test_golden_full():
    ir_program, img = sample_program()
    assert container(ir_program, img, LOAD_ADDRESS) == FULL
    magic, version, row, words = fields(FULL)
    assert (magic, version, row, words[1]) == (b"MHAI", 1, ROW, LOAD_ADDRESS)
    assert words[0] == int.from_bytes(hashlib.sha1(img.placed_at(0)).digest()[:4], "little")
    assert words[2:] == [0x40, 76, 0x90, 5, 0xA8, 1, 0xB0, 11, 0x108, 7]
    assert len(FULL) == 0x108 + 7 * 16


def test_the_id_is_the_images_at_base_0():
    ir_program, img = sample_program()
    ids = {
        fields(container(ir_program, img, load))[3][0] for load in (0, LOAD_ADDRESS, NATIVE_BASE)
    }
    assert len(ids) == 1
    other, other_img = edited_program()
    assert fields(container(other, other_img))[3][0] not in ids


def test_read_back():
    read_container = Container.read(FULL)
    ir_program, img = sample_program()
    assert (
        read_container.row,
        read_container.load,
        read_container.head.extent,
        read_container.image,
    ) == (ROW, LOAD_ADDRESS, len(FULL), img.placed_at(LOAD_ADDRESS))
    assert read_container.relocs == tuple(img.relocs) == (40, 44, 48, 56, 64)
    assert read_container.patches == (
        (NATIVE_BASE + 0x38, HEADER_OFFSET),
    ) and read_container.headers == {NATIVE_BASE + 0x38: LOAD_ADDRESS + HEADER_OFFSET}
    assert (
        read_container.origin == tuple(sorted(img.origin.items()))
        and len(read_container.origin) == 11
    )
    assert [
        (item.native - NATIVE_BASE, item.offset, item.size, item.kind)
        for item in read_container.items
    ] == [
        (0x00, 0, 16, Kind.ROUTINE),
        (0x10, 16, 16, Kind.ROUTINE),
        (0x20, 32, 8, Kind.DATA),
        (0x28, 40, 8, Kind.TABLE),
        (0x30, 48, 8, Kind.TABLE),
        (0x38, 56, 12, Kind.HEADER),
        (0x44, 68, 8, Kind.BLOB),
    ]
    assert read_container.entry(LOAD_ADDRESS + HEADER_OFFSET) == LOAD_ADDRESS


def test_read_ignores_what_follows():
    assert Container.read(FULL + bytes(64)).image == Container.read(FULL).image


def test_a_stick_container_has_no_maps_and_loads_anywhere():
    read_container = Container.read(STICK)
    assert (read_container.load, read_container.origin, read_container.items) == (0, (), ())
    assert (
        read_container.patches == ((NATIVE_BASE + 0x38, HEADER_OFFSET),)
        and read_container.entry(HEADER_OFFSET) == 0
    )
    ir_program, img = sample_program()
    placed = read_container.place(LOAD_ADDRESS)
    assert placed == container(ir_program, img, LOAD_ADDRESS, origin=False)
    assert Container.read(placed).image == img.placed_at(LOAD_ADDRESS)
    assert read_container.place(0) == STICK


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (b"XHAI" + FULL[4:], "MHAI"),
        (poke_bytes(FULL, 4, 2, 2), "version 2"),
        (FULL[:20], "shorter"),
        (FULL[:-8], "needs 376 bytes and 368"),
        (poke_bytes(FULL, 0x42, 0xFF), "its id is not"),
        (poke_bytes(FULL, 0x90, 74), "relocation"),
        (poke_bytes(FULL, 0xB4, 77), "offset lies outside"),
        (poke_bytes(FULL, 0xAC, 77), "offset lies outside"),
        (poke_bytes(FULL, 0x108 + 8, 99), "item lies outside"),
        (poke_bytes(FULL, 0x108 + 12, 9), "unknown kind"),
    ],
)
def test_read_refuses(raw, why):
    with pytest.raises(ContainerError, match=why):
        Container.read(raw)


def test_rebase_and_native():
    read_container = Container.read(FULL)
    address = LOAD_ADDRESS
    found = {
        NATIVE_BASE: address,  # an instruction start
        NATIVE_BASE + 0x04: address + 4,
        NATIVE_BASE + 0x0A: address + 0x0A,  # the end of base_0's last instruction
        NATIVE_BASE + 0x16: address + 0x16,  # a marker
        NATIVE_BASE + 0x24: address + 0x24,  # inside the route
        NATIVE_BASE + 0x2C: address + 0x2C,  # inside a list
        NATIVE_BASE + 0x38: address + 0x38,  # a header
    }
    for native, image in found.items():
        assert read_container.rebase(native) == image
        assert read_container.native(image) == native
    for native in (
        NATIVE_BASE + 0x0C,
        NATIVE_BASE + 0x13,
        NATIVE_BASE + 0x40,
        NATIVE_BASE + 0x44,
        NATIVE_BASE - 4,
        NATIVE_BASE + 0x4C,
        NATIVE_BASE + 0x1000,
    ):
        assert (
            read_container.rebase(native) is None
        )  # a tail, mid-instruction, a header's inside, a blob, out
    for image in (
        address + 0x0C,
        address + 0x13,
        address + 0x44,
        address - 4,
        address + 76,
        address + 0x1000,
    ):
        assert read_container.native(image) is None
    assert all(
        read_container.native(read_container.rebase(native_address)) == native_address
        for native_address, _ in read_container.origin
    )


def test_native_is_the_lowest_of_several():
    image = bytes(16)
    pack, image_id = container_module._pack, container_module._id
    raw = pack(ROW, image_id(image), 0, image, (), (), [(100, 8), (104, 8)], ())
    assert Container.read(raw).native(8) == 100
