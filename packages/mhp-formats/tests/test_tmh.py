# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from mhp_formats import FormatError
from mhp_formats.pac import Pac, walk
from mhp_formats.psp.color import Rgba
from mhp_formats.psp.swizzle import swizzle
from mhp_formats.tmh import MAGIC, Clut, TextureImage, Tmh, TmhImage, quantize

BPP = (16, 16, 16, 32, 4, 8, 16, 32, 4, 8, 8)

# one raw colour per direct format and the RGBA8 the GE widens it to
ANCHORS = {
    0: [(0x0000, (0, 0, 0, 255)), (0xFFFF, (255, 255, 255, 255)), (0x0821, (8, 4, 8, 255)),
        (0x8410, (132, 130, 132, 255)), (0x0003, (24, 0, 0, 255))],
    1: [(0x8000, (0, 0, 0, 255)), (0x7FFF, (255, 255, 255, 0)), (0x0003, (24, 0, 0, 0)),
        (0x0220, (0, 140, 0, 0)), (0xC210, (132, 132, 132, 255))],
    2: [(0x1234, (68, 51, 34, 17)), (0xF00F, (255, 0, 0, 255)), (0x0FF0, (0, 255, 255, 0))],
    3: [(0x04030201, (1, 2, 3, 4)), (0xFF00FF00, (0, 255, 0, 255))],
}  # fmt: skip


def _raw(mode: int, values: list[int]) -> bytes:
    """Pack pixel values at a mode's bit depth, low nibble first."""
    if BPP[mode] == 4:
        values = values + [0] * (len(values) % 2)
        return bytes(
            low_value | high_value << 4
            for low_value, high_value in zip(values[0::2], values[1::2], strict=True)
        )
    return b"".join(value.to_bytes(BPP[mode] // 8, "little") for value in values)


def _stored(mode: int, width: int, height: int, values: list[int]) -> bytes:
    """Pixel values as a bank stores them: swizzled when the rows are whole blocks."""
    linear = _raw(mode, values)
    pitch = width * BPP[mode] // 8
    if width * BPP[mode] % 128:
        return linear
    return swizzle(linear, pitch)


def _palette(clut_mode: int, colour_count: int) -> tuple[Clut, list[Rgba]]:
    """n distinct colours in a CLUT format, and what each decodes to."""
    if clut_mode == 3:
        rgba = [
            (index & 255, index >> 8, index * 13 & 255, 255 - index % 256)
            for index in range(colour_count)
        ]
        return Clut(3, b"".join(bytes(colour) for colour in rgba)), rgba
    raw = [index * 0x9E37 & 0xFFFF for index in range(colour_count)]
    clut = Clut(clut_mode, _raw(clut_mode, raw))
    return clut, clut.colours()


def _pattern(width: int, height: int, colour_count: int) -> list[int]:
    return [(pixel * 5 + pixel // width) % colour_count for pixel in range(width * height)]


def test_layout_without_clut():
    data = Tmh([TmhImage(3, 2, 1, bytes(8))]).to_bytes()
    assert struct.unpack_from("<4I", data, 16) == (32 + 8, 0, 1, 0)
    assert Tmh.from_bytes(data).images[0].clut is None


def test_layout():
    img = TmhImage(4, 32, 8, bytes(range(128)), Clut(3, bytes(64)), reserved=7)
    data = Tmh([img], reserved=9, tail=b"xy").to_bytes()
    assert data[:16] == MAGIC + struct.pack("<2I", 1, 9)
    assert struct.unpack_from("<4I", data, 16) == (32 + 128 + 16 + 64, 7, 1, 1)
    assert struct.unpack_from("<3I2H", data, 32) == (144, 1, 4, 32, 8)
    assert data[48:176] == bytes(range(128))
    assert struct.unpack_from("<4I", data, 176) == (80, 2, 3, 16)
    assert data.endswith(bytes(64) + b"xy")
    assert Tmh.from_bytes(data) == Tmh([img], 9, b"xy")


def test_round_trip():
    bank = Tmh(
        [
            TmhImage(3, 4, 8, bytes(range(128))),
            TmhImage(5, 16, 8, bytes(128), Clut(1, bytes(512))),
            TmhImage(8, 4, 4, bytes(8)),
            TmhImage(4, 0, 0, b"", Clut(0, b"")),
        ]
    )
    data = bank.to_bytes()
    assert Tmh.sniff(data)
    assert Tmh.from_bytes(data) == bank
    assert Tmh.from_bytes(Tmh().to_bytes()) == Tmh()


def _valid() -> bytearray:
    return bytearray(Tmh([TmhImage(4, 32, 8, bytes(128), Clut(1, bytes(32)))]).to_bytes())


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (0, 0x30484D54),  # magic
        (8, 2),  # count past the end
        (16, 999),  # image size
        (24, 2),  # image header +0x08
        (28, 2),  # CLUT flag
        (36, 2),  # pixel block tag
        (40, 11),  # pixel format
        (180, 3),  # CLUT block tag
        (184, 4),  # CLUT format
        (188, 17),  # CLUT entries
    ],
)
def test_rejects(offset, value):
    data = _valid()
    struct.pack_into("<I", data, offset, value)
    with pytest.raises(FormatError, match="^not a TMH bank: "):
        Tmh.from_bytes(bytes(data))


def test_rejects_short():
    assert not Tmh.sniff(b".TMH0.1")
    with pytest.raises(FormatError):
        Tmh.from_bytes(bytes(_valid()[:-1]))
    with pytest.raises(FormatError):
        Tmh.from_bytes(bytes(_valid()[:100]))
    with pytest.raises(FormatError, match="^not a TMH bank: "):
        Tmh([TmhImage(12, 1, 1, b"")]).to_bytes()


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
@pytest.mark.parametrize(("width", "height", "swizzled"), [(None, 16, True), (3, 5, False)])
def test_decode_direct(mode, width, height, swizzled):
    width = width or 256 // BPP[mode]  # two blocks across
    anchors = ANCHORS[mode]
    picks = _pattern(width, height, len(anchors))
    img = TmhImage(
        mode, width, height, _stored(mode, width, height, [anchors[pick][0] for pick in picks])
    )
    assert img.swizzled == swizzled
    assert img.decode() == b"".join(bytes(anchors[pick][1]) for pick in picks)
    assert img.encode(img.decode()) == img


@pytest.mark.parametrize("mode", [4, 5, 6, 7])
@pytest.mark.parametrize("clut_mode", [0, 1, 2, 3])
@pytest.mark.parametrize(("width", "height", "swizzled"), [(None, 16, True), (5, 3, False)])
def test_decode_indexed(mode, clut_mode, width, height, swizzled):
    width = width or 256 // BPP[mode]
    colour_count = 16 if mode == 4 else 64
    clut, colours = _palette(clut_mode, colour_count)
    indices = _pattern(width, height, colour_count)
    img = TmhImage(mode, width, height, _stored(mode, width, height, indices), clut)
    assert img.swizzled == swizzled
    assert img.decode() == b"".join(bytes(colours[index]) for index in indices)
    assert img.palette_colours() == colours
    assert img.encode(img.decode(), colours=colours) == img


def test_palettes():
    clut, colours = _palette(3, 48)
    img = TmhImage(4, 32, 8, _stored(4, 32, 8, _pattern(32, 8, 16)), clut)
    assert img.palette_colours(2) == colours[32:]
    assert img.decode(1) == b"".join(bytes(colours[16 + index]) for index in _pattern(32, 8, 16))
    for palette in (3, 4, -1):
        with pytest.raises(ValueError, match=f"no palette {palette}") as raised:
            img.decode(palette)
        assert not isinstance(raised.value, FormatError)
    # an 8-bit index image holds palettes of 256
    clut, colours = _palette(3, 512)
    wide = TmhImage(5, 16, 8, bytes(128), clut)
    assert wide.palette_colours(1) == colours[256:]


def test_short_band():
    # 12 rows: the second band stores its left block and stops, the GE reads on past the data
    width, height = 64, 12
    clut, colours = _palette(1, 16)
    whole = _pattern(width, 16, 15)
    pixels = swizzle(_raw(4, [index + 1 for index in whole]), 32)[: 32 * height]
    img = TmhImage(4, width, height, pixels, clut)
    got = img.decode()
    for y in range(height):
        for x in range(width):
            want = 0 if y >= 8 and x >= 32 else whole[y * width + x] + 1
            assert got[4 * (y * width + x) : 4 * (y * width + x + 1)] == bytes(colours[want])
    assert img.encode(got, colours=colours) == img


def test_linear_padding():
    img = TmhImage(4, 5, 3, _raw(4, _pattern(5, 3, 16)) + b"\xaa" * 8, _palette(0, 16)[0])
    out = img.encode(bytes(4 * 15))
    assert len(out.pixels) == len(img.pixels)
    assert out.pixels.endswith(b"\xaa" * 8)


def _dxt1_block(lines: bytes, first_colour: int, second_colour: int) -> bytes:
    return lines + struct.pack("<2H", first_colour, second_colour)


def test_decode_dxt1():
    lines = bytes((0b11100100, 0x00, 0xFF, 0b00011011))
    four = _dxt1_block(lines, 0xF800, 0x001F)  # c1 > c2: two thirds between the ends
    three = _dxt1_block(lines, 0x07E0, 0xFFFF)  # c1 <= c2: a midpoint and transparent black
    first_palette = [(248, 0, 0, 255), (0, 0, 248, 255), (165, 0, 82, 255), (82, 0, 165, 255)]
    second_palette = [(0, 252, 0, 255), (248, 252, 248, 255), (124, 252, 124, 255), (0, 0, 0, 0)]
    rows = [[0, 1, 2, 3], [0, 0, 0, 0], [3, 3, 3, 3], [3, 2, 1, 0]]
    want = [
        [first_palette[pick] for pick in pick_row] + [second_palette[pick] for pick in pick_row]
        for pick_row in rows
    ]
    img = TmhImage(8, 8, 4, four + three)
    assert not img.swizzled
    assert img.decode() == b"".join(bytes(colour) for row in want for colour in row)
    cropped = TmhImage(8, 6, 3, four + three)
    assert cropped.decode() == b"".join(bytes(colour) for row in want[:3] for colour in row[:6])


@pytest.mark.parametrize(
    ("first_end", "second_end", "colours"),
    [
        (
            0xABCD,
            0x1234,
            [(168, 120, 104, 255), (16, 68, 160, 255), (117, 102, 122, 255), (66, 85, 141, 255)],
        ),
        (
            0x1234,
            0xABCD,
            [(16, 68, 160, 255), (168, 120, 104, 255), (92, 94, 132, 255), (0, 0, 0, 0)],
        ),
        (
            0x1234,
            0x1234,
            [(16, 68, 160, 255), (16, 68, 160, 255), (16, 68, 160, 255), (0, 0, 0, 0)],
        ),
    ],
)
def test_dxt1_ends_and_blends(first_end, second_end, colours):
    lines = bytes((0b11100100,) * 4)  # every row picks colours 0, 1, 2, 3
    img = TmhImage(8, 4, 4, _dxt1_block(lines, first_end, second_end))
    assert img.decode() == b"".join(bytes(colour) for colour in colours) * 4


@pytest.mark.parametrize("mode", [9, 10])
def test_dxt3_dxt5_not_decoded(mode):
    with pytest.raises(NotImplementedError, match="DXT3 and DXT5 are not decoded"):
        TmhImage(mode, 4, 4, bytes(16)).decode()


def test_textures_skip_what_does_not_decode():
    good = TmhImage(3, 2, 1, bytes((1, 2, 3, 4, 5, 6, 7, 8)))
    indexed = TmhImage(4, 32, 1, bytes(16), Clut(3, bytes(64)))
    bank = Tmh([good, TmhImage(9, 4, 4, bytes(16)), TmhImage(4, 32, 8, bytes(128)), indexed])
    notes: list[str] = []
    textures = bank.textures(notes)
    assert textures == [
        TextureImage(0, 2, 1, bytes((1, 2, 3, 4, 5, 6, 7, 8)), 3, None),
        TextureImage(3, 32, 1, bytes(128), 4, 16),
    ]
    assert [note.split(" does")[0] for note in notes] == ["texture 1", "texture 2"]


@pytest.mark.parametrize(
    ("img", "match"),
    [
        (
            TmhImage(5, 16, 8, bytes(127), Clut(3, bytes(1024))),
            "127 pixel bytes, the image needs 128",
        ),
        (TmhImage(5, 16, 8, b"\x10" * 128, Clut(3, bytes(64))), "colour 16 of 16$"),
        (TmhImage(4, 32, 8, bytes(128)), "has no CLUT"),
        (TmhImage(11, 4, 4, bytes(64)), "format 11 is not a GE format"),
        # DXT1 stores whole 4x4 blocks of 8 bytes, however small the image
        (TmhImage(8, 20, 4, bytes(39)), "needs 40"),
        (TmhImage(8, 4, 20, bytes(39)), "needs 40"),
        (TmhImage(8, 5, 5, bytes(31)), "needs 32"),
    ],
)
def test_decode_rejects(img, match):
    with pytest.raises(FormatError, match=match):
        img.decode()


def test_decode_dxt1_blocks():
    # 5 x 2 blocks, every block alternating its two ends (red, green, blue, white, by block)
    ends = [0xF800, 0x07E0, 0x001F, 0xFFFF]
    shades = [(248, 0, 0, 255), (0, 252, 0, 255), (0, 0, 248, 255), (248, 252, 248, 255)]
    lines = bytes((0b01000100,) * 4)
    blocks = [(index % 4, (index + 1) % 4) for index in range(10)]
    pixels = b"".join(_dxt1_block(lines, ends[first], ends[second]) for first, second in blocks)
    rows = [
        b"".join(bytes(shades[end]) for pair in blocks[5 * band :][:5] for end in pair * 2)
        for band in (0, 1)
    ]
    want = rows[0] * 4 + rows[1] * 4
    assert TmhImage(8, 20, 8, pixels).decode() == want
    # a cut-off image reads the same blocks
    assert TmhImage(8, 18, 6, pixels).decode() == b"".join(
        want[y * 80 : y * 80 + 72] for y in range(6)
    )


@pytest.mark.parametrize("palette", [0, 1])
def test_encode_quantises(palette):
    width, height = 64, 8
    used = [(index * 16, 255 - index * 16, index, 255) for index in range(16)]
    rgba = b"".join(bytes(used[(x // 4 + y) % 16]) for y in range(height) for x in range(width))
    clut, colours = _palette(3, 32)
    img = TmhImage(4, width, height, bytes(256), clut)
    out = img.encode(rgba, palette=palette)
    assert out.pixels != img.pixels and out.clut != clut
    assert len(out.pixels) == len(img.pixels) and len(out.clut.data) == len(clut.data)
    assert out.decode(palette) == rgba  # at most 16 colours: nothing is lost
    other = 1 - palette
    assert out.palette_colours(other) == colours[16 * other :][:16]
    assert len(Tmh([out]).to_bytes()) == len(Tmh([img]).to_bytes())


def test_wide_index():
    # index 39999 needs all of mode 6's 16 bits, little-endian
    clut, colours = _palette(3, 40000)
    img = TmhImage(6, 1, 1, bytes(2), clut)
    wide = img.encode(bytes(colours[39999]), colours=colours)
    assert wide.pixels == (39999).to_bytes(2, "little")
    assert wide.decode() == bytes(colours[39999])


def test_big_endian_host(monkeypatch):
    clut, colours = _palette(3, 2)
    img = TmhImage(6, 1, 1, b"\x00\x01", clut)
    with pytest.raises(FormatError, match="colour 256 of 2$"):
        img.decode()
    monkeypatch.setattr(sys, "byteorder", "big")  # index words are stored little-endian either way
    assert img.decode() == bytes(colours[1])


def test_encode_rejects():
    img = TmhImage(4, 32, 8, bytes(128), _palette(3, 16)[0])
    with pytest.raises(ValueError, match="32x8 takes 1024 B"):
        img.encode(bytes(4 * 255))
    with pytest.raises(ValueError, match="no palette 1"):
        img.encode(bytes(4 * 256), palette=1)
    with pytest.raises(ValueError, match="17 colours, the mode holds 16"):
        img.encode(bytes(4 * 256), colours=[(0, 0, 0, 0)] * 17)
    with pytest.raises(ValueError, match="DXT is not encoded"):
        TmhImage(8, 4, 4, bytes(8)).encode(bytes(64))
    with pytest.raises(FormatError, match="format 5 has no CLUT"):
        TmhImage(5, 4, 4, bytes(16)).encode(bytes(64))


def test_quantize():
    rgba = b"".join(bytes((x * 8, y * 8, x ^ y, 255)) for y in range(32) for x in range(32))
    for colour_count in (16, 256):
        indices, palette = quantize(rgba, colour_count)
        assert (
            len(palette) == colour_count and len(indices) == 32 * 32 and max(indices) < colour_count
        )
    # few enough colours are kept exactly, in order
    indices, palette = quantize(bytes((9, 9, 9, 9, 1, 2, 3, 4)) * 3, 4)
    assert palette == [(1, 2, 3, 4), (9, 9, 9, 9), (0, 0, 0, 0), (0, 0, 0, 0)]
    assert indices == [1, 0] * 3
    # given colours, each pixel maps to the nearest
    red = [(0, 0, 0, 0), (255, 0, 0, 255)]
    indices, palette = quantize(bytes((250, 0, 0, 255, 5, 5, 5, 0)), 4, red)
    assert indices == [1, 0] and palette == red + [(0, 0, 0, 0)] * 2


def _banks(data_dir: Path) -> Iterator[tuple[str, bytes]]:
    for path in sorted(data_dir.glob("file_*")):
        data = path.read_bytes()
        if path.suffix == ".tmh":
            assert Tmh.sniff(data), path.name
        for name, blob in walk(data, path.name):
            if Tmh.sniff(blob):
                yield name, blob
            elif not Pac.sniff(blob) and (offset := blob.find(MAGIC)) > 0:
                yield f"{name}@{offset}", blob[offset:]  # a bank closing some other structure


def _check(data_dir: Path) -> tuple[int, int]:
    banks = images = 0
    for name, data in _banks(data_dir):
        bank = Tmh.from_bytes(data)
        assert bank.to_bytes() == data, name
        for index, img in enumerate(bank.images):
            rgba = img.decode()
            assert len(rgba) == 4 * img.width * img.height, (name, index)
            # re-encoding onto its own palette gives the shipped bytes back, unless the palette
            # holds a colour twice and the choice between the two is the image's own
            if img.mode in (4, 5):
                colours = img.palette_colours()
                if len(set(colours)) == len(colours):
                    assert img.encode(rgba, colours=colours) == img, (name, index)
        banks += 1
        images += len(bank.images)
    return banks, images


def test_round_trip_mhfu(mhfu_data):
    banks, images = _check(mhfu_data)
    assert banks > 4000 and images > 10000


def test_round_trip_mhp3rd(mhp3rd_data):
    banks, images = _check(mhp3rd_data)
    assert banks > 2000 and images > 9000


def _pixels(*colours_and_counts):
    return b"".join(bytes(colour) * count for colour, count in colours_and_counts)


def test_cut_few_colours():
    green_wide = [(200, 0, 0, 255), (10, 90, 0, 255)]
    indices, palette = quantize(_pixels((green_wide[0], 1), (green_wide[1], 1)), 2)
    assert palette == [(10, 90, 0, 255), (200, 0, 0, 255)] and indices == [1, 0]
    # exactly as many colours as the mode holds: sorted as colours, whatever the widest channel
    unsorted = _pixels(((6, 0, 0, 255), 1), ((5, 200, 0, 255), 1))
    assert quantize(unsorted, 2)[1] == [(5, 200, 0, 255), (6, 0, 0, 255)]


def test_cut_widest_box():
    # [a b] spans 100 in red and [c d] 10 in alpha: the wider box is the one cut again
    pixels = _pixels(
        *[((red, 0, 0, alpha), 1) for red, alpha in [(0, 0), (100, 0), (200, 0), (200, 10)]]
    )
    assert sorted(quantize(pixels, 3)[1]) == [(0, 0, 0, 0), (100, 0, 0, 0), (200, 0, 0, 5)]
    # a channel is wide by its range, not by how high it sits
    high = _pixels(((250, 0, 0, 0), 1), ((251, 100, 0, 0), 1), ((252, 50, 0, 0), 1))
    assert sorted(quantize(high, 2)[1]) == [(251, 25, 0, 0), (251, 100, 0, 0)]


def test_cut_keeps_every_box():
    pixels = _pixels(*[((value, 0, 0, 255), 1) for value in (0, 10, 20, 30)])
    palette = quantize(pixels, 3)[1]
    assert sorted(palette) == [(0, 0, 0, 255), (10, 0, 0, 255), (25, 0, 0, 255)]


def test_cut_skips_one_colour_boxes():
    # [heavy] and [b c d]: the lone colour is never cut again, even beside a spread of 1
    pixels = _pixels(((0, 0, 0, 0), 100), ((1, 0, 0, 0), 1), ((1, 1, 0, 0), 1), ((1, 1, 1, 0), 1))
    assert quantize(pixels, 3)[1] == [(0, 0, 0, 0), (1, 0, 0, 0), (1, 1, 1, 0)]


def test_cut_splits_at_half():
    ramp = [((value, 0, 0, 255), 1) for value in (0, 10, 20, 30)] + [((40, 0, 0, 255), 100)]
    indices, palette = quantize(_pixels(*ramp), 2)
    assert palette == [(15, 0, 0, 255), (40, 0, 0, 255)]
    assert indices == [0, 0, 0, 1] + [1] * 100  # 30 is nearer 40 than 15


def test_cut_weighted_mean():
    ramp = [
        ((0, 0, 0, 255), 3),
        ((100, 0, 0, 255), 1),
        ((200, 0, 0, 255), 1),
        ((250, 0, 0, 255), 1),
    ]
    _, palette = quantize(_pixels(*ramp), 2)
    assert palette == [(0, 0, 0, 255), (183, 0, 0, 255)]


@pytest.mark.parametrize("channel", [0, 1, 2, 3])
def test_cut_widest_channel(channel):
    low, high = [9, 9, 9, 9], [9, 9, 9, 9]
    low[channel], high[channel] = 0, 200
    near = [9, 9, 9, 9]
    near[(channel + 1) % 4] = 20
    _, palette = quantize(_pixels((low, 1), (high, 1), (near, 1)), 2)
    merged = [9, 9, 9, 9]
    merged[channel], merged[(channel + 1) % 4] = 4, 14  # (0 + 9) / 2 and (9 + 20) / 2, rounded
    assert palette == [tuple(merged), tuple(high)]


def test_cut_alpha():
    pixels = _pixels(((1, 2, 3, 0), 1), ((1, 2, 3, 100), 1), ((1, 2, 3, 255), 1))
    assert quantize(pixels, 2)[1] == [(1, 2, 3, 50), (1, 2, 3, 255)]


def test_quantize_colour_limit():
    with pytest.raises(ValueError, match="3 colours, the mode holds 2"):
        quantize(bytes(4), 2, [(1, 1, 1, 1), (2, 2, 2, 2), (3, 3, 3, 3)])
    with pytest.raises(ValueError, match="^RGBA8 comes in 4-byte pixels$"):
        quantize(bytes(5), 2)


def test_nearest_colour_all_channels():
    palette = [(0, 0, 0, 0), (100, 100, 100, 255)]
    indices, _ = quantize(_pixels(((0, 0, 0, 200), 1), ((90, 90, 90, 10), 1)), 2, palette)
    assert indices == [1, 0]  # alpha counts: 200 is nearer 255, 10 nearer 0
