# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import sys

import pytest
from mhp_formats.psp.color import Color, from_rgba, pack, to_rgba, unpack


@pytest.mark.parametrize(
    ("fmt", "value", "rgba"),
    [
        (Color.BGR5650, 0xFFFF, (255, 255, 255, 255)),
        (Color.BGR5650, 0x001F, (255, 0, 0, 255)),
        (Color.BGR5650, 0x07E0, (0, 255, 0, 255)),
        (Color.BGR5650, 0x0821, (8, 4, 8, 255)),
        (Color.ABGR5551, 0x8000, (0, 0, 0, 255)),
        (Color.ABGR5551, 0x7C00, (0, 0, 255, 0)),
        (Color.ABGR4444, 0x1234, (0x44, 0x33, 0x22, 0x11)),
        (Color.ABGR8888, 0x11223344, (0x44, 0x33, 0x22, 0x11)),
    ],
)
def test_color(fmt, value, rgba):
    assert unpack(value, fmt) == rgba
    assert pack(rgba, fmt) == value


@pytest.mark.parametrize("fmt", [Color.BGR5650, Color.ABGR5551, Color.ABGR4444])
def test_round_trip(fmt):
    for value in range(1 << 16):
        assert pack(unpack(value, fmt), fmt) == value


def test_rounds():
    assert pack((4, 0, 0, 255), Color.BGR5650) == 0
    assert pack((5, 0, 0, 255), Color.BGR5650) == 1
    # 70 is 9.08 of 31, and 8.98 if the scale were 256
    assert pack((70, 0, 0, 255), Color.BGR5650) == 9
    assert pack((0, 67, 0, 255), Color.BGR5650) >> 5 == 17
    assert pack((145, 0, 0, 255), Color.ABGR4444) & 15 == 9


@pytest.mark.parametrize(("alpha", "bit"), [(127, 0), (128, 1), (129, 1)])
def test_alpha_bit(alpha, bit):
    assert pack((0, 0, 0, alpha), Color.ABGR5551) >> 15 == bit


def test_bulk_rejects_part_pixels():
    with pytest.raises(ValueError):
        from_rgba(bytes(5), Color.BGR5650)


def test_big_endian_host(monkeypatch):
    red = bytes([255, 0, 0, 255])
    assert from_rgba(red, Color.BGR5650) == b"\x1f\x00"
    monkeypatch.setattr(sys, "byteorder", "big")  # the words are stored little-endian either way
    assert from_rgba(red, Color.BGR5650) == b"\x00\x1f"
    assert to_rgba(b"\x00\x1f", Color.BGR5650) == red


@pytest.mark.parametrize("fmt", list(Color))
def test_bulk(fmt):
    rgba = bytes([255, 0, 0, 255, 0, 255, 0, 255])
    assert to_rgba(from_rgba(rgba, fmt), fmt) == rgba
