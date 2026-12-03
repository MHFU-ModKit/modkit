# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
# SPDX-FileCopyrightText: 2013 Seth VanHeulen
"""TMH, the texture bank of both games: a list of images, each GE pixel data plus, for an indexed
format, its own CLUT. Colours decode the way PPSSPP's GE texture decoder does."""

from __future__ import annotations

import sys
from array import array
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Self

from construct import (
    Array,
    Bytes,
    Check,
    Const,
    ConstructError,
    GreedyBytes,
    If,
    Int16ul,
    Int32ul,
    OneOf,
    Rebuild,
    Struct,
    len_,
    this,
)

from ._base import FormatError
from .psp.color import Color, Rgba, from_rgba, to_rgba
from .psp.swizzle import BLOCK_ROWS, swizzle, unswizzle

__all__ = ["Clut", "MAGIC", "TextureImage", "Tmh", "TmhImage", "quantize"]

MAGIC = b".TMH0.14"


# GE texture formats: 0-3 direct 5650/5551/4444/8888, 4-7 CLUT indices, 8-10 DXT1/DXT3/DXT5.
# A CLUT is stored in one of the four direct formats.
_BPP = (16, 16, 16, 32, 4, 8, 16, 32, 4, 8, 8)
_DXT1 = 8


def _whole_entries(mode: int, data: bytes) -> bool:
    return len(data) * 8 % _BPP[mode] == 0


def _entries(mode: int, data: bytes) -> int:
    return len(data) * 8 // _BPP[mode]


def _image_size(context: Any) -> int:
    clut = context.clut
    return 32 + len(context.pixels) + (16 + len(clut["data"]) if clut is not None else 0)


_CLUT = Struct(
    "size" / Rebuild(Int32ul, lambda context: 16 + len(context.data)),
    Const(2, Int32ul),  # block tag: CLUT
    "mode" / OneOf(Int32ul, range(4)),
    "entries" / Rebuild(Int32ul, lambda context: _entries(context.mode, context.data)),
    "data" / Bytes(this.size - 16),
    Check(
        lambda context: (
            _whole_entries(context.mode, context.data)
            and context.entries == _entries(context.mode, context.data)
        )
    ),
)
_IMAGE = Struct(
    "size" / Rebuild(Int32ul, _image_size),
    "reserved" / Int32ul,
    Const(1, Int32ul),  # 1 in every shipped image
    "has_clut" / Rebuild(OneOf(Int32ul, (0, 1)), lambda context: int(context.clut is not None)),
    "pixel_size" / Rebuild(Int32ul, lambda context: 16 + len(context.pixels)),
    Const(1, Int32ul),  # block tag: pixels
    "mode" / OneOf(Int32ul, range(len(_BPP))),
    "width" / Int16ul,
    "height" / Int16ul,
    "pixels" / Bytes(this.pixel_size - 16),
    "clut" / If(this.has_clut == 1, _CLUT),
    Check(lambda context: context.size == _image_size(context)),
)
_BANK = Struct(
    Const(MAGIC),
    "count" / Rebuild(Int32ul, len_(this.images)),
    "reserved" / Int32ul,
    "images" / Array(this.count, _IMAGE),
    "tail" / GreedyBytes,
)


@dataclass
class Clut:
    """A palette of `entries` colours in GE format `mode` (0-3)."""

    mode: int
    data: bytes

    @property
    def entries(self) -> int:
        return _entries(self.mode, self.data)

    def colours(self) -> list[Rgba]:
        rgba = to_rgba(self.data, Color(self.mode))
        return [
            (rgba[offset], rgba[offset + 1], rgba[offset + 2], rgba[offset + 3])
            for offset in range(0, len(rgba), 4)
        ]


@dataclass
class TmhImage:
    mode: int
    """GE texture format, 0-10."""
    width: int
    height: int
    pixels: bytes
    """As stored: swizzled when `swizzled`, and possibly padded past the image."""
    clut: Clut | None = None
    reserved: int = 0
    """Image header +0x04, 0 in every shipped image."""

    @property
    def swizzled(self) -> bool:
        """The bank has no swizzle flag: an image is swizzled exactly when its rows are whole
        16-byte blocks, which every shipped image bears out."""
        return self.mode < _DXT1 and self.width > 0 and self.width * _bpp(self.mode) % 128 == 0

    def palette_colours(self, palette: int = 0) -> list[Rgba]:
        """The colours of one palette; a CLUT may hold several of 16 or 256, one after another."""
        rgba = self._palette(palette)
        return [
            (rgba[offset], rgba[offset + 1], rgba[offset + 2], rgba[offset + 3])
            for offset in range(0, len(rgba), 4)
        ]

    def decode(self, palette: int = 0) -> bytes:
        """RGBA8, `width * height * 4` bytes, top row first, through CLUT palette `palette`."""
        need = self._stored_size()
        if self.mode >= _DXT1:
            return self._dxt(need)
        stream = self._unswizzled()[:need] if self.swizzled else self.pixels[:need]
        if self.mode < 4:
            return to_rgba(stream, Color(self.mode))
        indices = _indices(self.mode, stream)[: self.width * self.height]
        return _lookup(indices, self._palette(palette))

    def encode(
        self, rgba: bytes, colours: Sequence[Rgba] | None = None, palette: int = 0
    ) -> TmhImage:
        """This image with its pixels replaced from RGBA8, at its own mode and every size kept.

        An indexed image is quantised to a median-cut palette of its own, or mapped onto
        `colours`, and that palette is written over CLUT palette `palette`."""
        self._stored_size()
        if len(rgba) != 4 * self.width * self.height:
            raise ValueError(f"{self.width}x{self.height} takes {4 * self.width * self.height} B")
        if self.mode >= _DXT1:
            raise ValueError("DXT is not encoded")
        clut = self.clut
        if self.mode < 4:
            stream = from_rgba(rgba, Color(self.mode))
        else:
            colour_count = len(self._palette(palette)) // 4
            assert clut is not None  # _palette raised otherwise
            indices, pal = quantize(rgba, colour_count, colours)
            stream = _pack_indices(self.mode, indices)
            size = _BPP[clut.mode] // 8
            start, end = palette * colour_count * size, (palette + 1) * colour_count * size
            packed = from_rgba(
                bytes(channel for colour in pal for channel in colour), Color(clut.mode)
            )
            clut = Clut(clut.mode, clut.data[:start] + packed + clut.data[end:])
        if self.swizzled:
            # bytes a short last band stores past the image stay as they were
            pitch = self.width * _BPP[self.mode] // 8
            stream = swizzle(stream + self._unswizzled()[len(stream) :], pitch)
        pixels = stream[: len(self.pixels)] + self.pixels[len(stream) :]
        return replace(self, pixels=pixels, clut=clut)

    def _palette(self, palette: int) -> bytes:
        """One palette of the CLUT as RGBA8."""
        if self.clut is None:
            raise FormatError(f"format {self.mode} has no CLUT to index")
        colour_count = 1 << _BPP[self.mode] if self.mode in (4, 5) else self.clut.entries
        if palette < 0 or palette * colour_count >= self.clut.entries:
            raise ValueError(f"the image has no palette {palette}")
        return to_rgba(self.clut.data, Color(self.clut.mode))[
            palette * colour_count * 4 : (palette + 1) * colour_count * 4
        ]

    def _stored_size(self) -> int:
        """Bytes of `pixels` the image needs; a swizzled image may stop inside its last band."""
        bpp = _bpp(self.mode)
        if self.mode >= _DXT1:
            need = -(-self.width // 4) * -(-self.height // 4) * 2 * bpp
        else:
            need = -(-self.width * self.height * bpp // 8)
        if len(self.pixels) < need:
            raise FormatError(f"{len(self.pixels)} pixel bytes, the image needs {need}")
        return need

    def _unswizzled(self) -> bytes:
        """The stored blocks as rows, in whole bands: the GE reads a short last band on past the
        data, into what is not the image's, and that reads as zeros here."""
        pitch = self.width * _BPP[self.mode] // 8
        size = pitch * _round8(self.height)
        return unswizzle(self.pixels[:size].ljust(size, b"\0"), pitch)

    def _dxt(self, need: int) -> bytes:
        if self.mode != _DXT1:
            raise NotImplementedError("DXT3 and DXT5 are not decoded: neither game ships them")
        across = -(-self.width // 4)
        pitch = across * 16
        out = bytearray(pitch * 4 * -(-self.height // 4))
        for offset in range(0, need, 8):
            colours = _dxt1_colours(self.pixels, offset)
            down, left = divmod(offset // 8, across)
            for y in range(4):
                bits = self.pixels[offset + y]
                row = (down * 4 + y) * pitch + left * 16
                out[row : row + 16] = b"".join(colours[bits >> shift & 3] for shift in (0, 2, 4, 6))
        return b"".join(out[y * pitch : y * pitch + self.width * 4] for y in range(self.height))


@dataclass
class TextureImage:
    """One image of a bank, decoded."""

    index: int
    """The image's number in the bank."""
    width: int
    height: int
    rgba: bytes
    """Row-major, 4 bytes per pixel, row 0 at the top."""
    mode: int
    colours: int | None
    """Palette entries; None for a direct-colour image."""


@dataclass
class Tmh:
    images: list[TmhImage] = field(default_factory=list)
    reserved: int = 0
    """Bank header +0x0C, 0 in every shipped bank."""
    tail: bytes = b""
    """Bytes after the last image: a standalone bank runs on to the end of its 2048-byte sector."""

    @staticmethod
    def sniff(data: bytes) -> bool:
        return data[:8] == MAGIC

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        try:
            bank = _BANK.parse(data)
        except ConstructError as error:
            raise FormatError(f"not a TMH bank: {error}") from error
        images = [
            TmhImage(
                image.mode,
                image.width,
                image.height,
                image.pixels,
                Clut(image.clut.mode, image.clut.data) if image.clut is not None else None,
                image.reserved,
            )
            for image in bank.images
        ]
        return cls(images, bank.reserved, bank.tail)

    def textures(self, notes: list[str]) -> list[TextureImage]:
        """Every image that decodes; one that does not is skipped and named in `notes`."""
        out = []
        for index, image in enumerate(self.images):
            try:
                rgba = image.decode()
            except (NotImplementedError, ValueError) as error:
                notes.append(f"texture {index} does not decode: {error}")
                continue
            colours = image.clut.entries if image.clut else None
            out.append(TextureImage(index, image.width, image.height, rgba, image.mode, colours))
        return out

    def to_bytes(self) -> bytes:
        images = [
            {
                "reserved": image.reserved,
                "mode": image.mode,
                "width": image.width,
                "height": image.height,
                "pixels": image.pixels,
                "clut": {"mode": image.clut.mode, "data": image.clut.data} if image.clut else None,
            }
            for image in self.images
        ]
        try:
            return _BANK.build({"reserved": self.reserved, "images": images, "tail": self.tail})
        except ConstructError as error:
            raise FormatError(f"not a TMH bank: {error}") from error


def quantize(
    rgba: bytes, colour_count: int, colours: Sequence[Rgba] | None = None
) -> tuple[list[int], list[Rgba]]:
    """RGBA8 -> (an index per pixel, `colour_count` colours).

    Without `colours`, a median cut over the distinct colours weighted by how often each occurs,
    so a mostly flat texture does not spend half its palette on one colour."""
    if len(rgba) % 4:
        raise ValueError("RGBA8 comes in 4-byte pixels")
    words = memoryview(rgba).cast("I")
    hist = Counter(words)
    rgbas = {word: _word_rgba(word) for word in hist}
    if colours is None:
        colours = _median_cut([(rgbas[word], count) for word, count in hist.items()], colour_count)
    palette = [
        (int(colour[0]), int(colour[1]), int(colour[2]), int(colour[3])) for colour in colours
    ]
    if len(palette) > colour_count:
        raise ValueError(f"{len(palette)} colours, the mode holds {colour_count}")
    exact = {colour: index for index, colour in enumerate(palette)}
    # matched once per distinct colour, not per pixel
    nearest = {
        word: exact[colour] if colour in exact else _nearest(palette, colour)
        for word, colour in rgbas.items()
    }
    return list(map(nearest.__getitem__, words)), palette + [(0, 0, 0, 0)] * (
        colour_count - len(palette)
    )


def _nearest(palette: list[Rgba], colour: Rgba) -> int:
    return min(
        range(len(palette)),
        key=lambda index: sum(
            (palette_channel - colour_channel) ** 2
            for palette_channel, colour_channel in zip(palette[index], colour, strict=True)
        ),
    )


def _median_cut(weighted: list[tuple[Rgba, int]], colour_count: int) -> list[Rgba]:
    if len(weighted) <= colour_count:
        return sorted(colour for colour, _ in weighted)
    boxes = [weighted]
    while len(boxes) < colour_count:
        # equivalent mutants: a one-colour box never wins, its spread is not compared
        spreads = [_spread(box) if len(box) > 1 else (-1, 0) for box in boxes]  # pragma: no mutate
        widest = max(range(len(boxes)), key=lambda index: spreads[index][0])
        # equivalent mutants: unreachable, there are more colours than boxes
        if spreads[widest][0] < 0:  # pragma: no mutate
            break  # pragma: no mutate
        channel = spreads[widest][1]
        box = sorted(boxes.pop(widest), key=lambda entry: entry[0][channel])
        # equivalent mutants: the loop always cuts
        total, acc, cut = sum(count for _, count in box), 0, 1  # pragma: no mutate
        for index, (_, count) in enumerate(box):
            acc += count
            if acc * 2 >= total:
                cut = max(1, min(index + 1, len(box) - 1))
                break
        boxes += [box[:cut], box[cut:]]
    out = []
    for box in boxes:
        total = sum(count for _, count in box)
        red, green, blue, alpha = (
            round(sum(colour[channel] * count for colour, count in box) / total)
            for channel in range(4)
        )
        out.append((red, green, blue, alpha))
    return out


def _spread(box: list[tuple[Rgba, int]]) -> tuple[int, int]:
    """(widest channel range, that channel)."""
    ranges = [
        max(colour[channel] for colour, _ in box) - min(colour[channel] for colour, _ in box)
        for channel in range(4)
    ]
    widest = max(range(4), key=ranges.__getitem__)
    return ranges[widest], widest


def _bpp(mode: int) -> int:
    if not 0 <= mode < len(_BPP):
        raise FormatError(f"texture format {mode} is not a GE format")
    return _BPP[mode]


def _round8(rows: int) -> int:
    return -(-rows // BLOCK_ROWS) * BLOCK_ROWS


def _word_rgba(word: int) -> Rgba:
    word_bytes = word.to_bytes(4, sys.byteorder)
    return (word_bytes[0], word_bytes[1], word_bytes[2], word_bytes[3])


def _little_endian(typecode: str, data: bytes | list[int]) -> array[int]:
    """A little-endian array: `data` as bytes to read, as ints to write."""
    words = array(typecode, data)
    if sys.byteorder == "big":
        words.byteswap()
    return words


_LOW = bytes(value & 15 for value in range(256))
_HIGH = bytes(value >> 4 for value in range(256))


def _indices(mode: int, stream: bytes) -> bytes | array[int]:
    if mode == 4:
        out = bytearray(2 * len(stream))
        out[0::2] = stream.translate(_LOW)
        out[1::2] = stream.translate(_HIGH)
        return bytes(out)
    if mode == 5:
        return stream
    return _little_endian("H" if mode == 6 else "I", stream)


def _pack_indices(mode: int, indices: list[int]) -> bytes:
    if mode == 4:
        low = bytes(indices[0::2])
        high = bytes(indices[1::2]).ljust(len(low), b"\0")
        return bytes(
            low_value | high_value << 4 for low_value, high_value in zip(low, high, strict=True)
        )
    if mode == 5:
        return bytes(indices)
    return _little_endian("H" if mode == 6 else "I", indices).tobytes()


def _lookup(indices: bytes | array[int], palette: bytes) -> bytes:
    """Palette indices -> RGBA8, `palette` being RGBA8 too."""
    # equivalent mutants: whole RGBA8 pixels
    if indices and max(indices) >= len(palette) // 4:  # pragma: no mutate
        raise FormatError(f"a pixel indexes colour {max(indices)} of {len(palette) // 4}")
    if isinstance(indices, bytes):
        out = bytearray(4 * len(indices))
        for channel in range(4):
            out[channel::4] = indices.translate(palette[channel::4].ljust(256, b"\0"))
        return bytes(out)
    return b"".join(palette[4 * index : 4 * index + 4] for index in indices)


def _dxt1_colours(data: bytes, block_offset: int) -> list[bytes]:
    """A DXT1 block's four colours. The PSP stores the index lines first, then the two ends, and
    widens the ends by a plain shift, not by bit replication."""
    ends = [
        int.from_bytes(data[block_offset + offset : block_offset + offset + 2], "little")
        for offset in (4, 6)
    ]
    first_end, second_end = (
        [end_word >> 8 & 0xF8, end_word >> 3 & 0xFC, end_word << 3 & 0xF8] for end_word in ends
    )
    if ends[0] > ends[1]:
        third_colour = (
            bytes(
                (2 * first_channel + second_channel) // 3
                for first_channel, second_channel in zip(first_end, second_end, strict=True)
            )
            + b"\xff"
        )
        fourth_colour = (
            bytes(
                (first_channel + 2 * second_channel) // 3
                for first_channel, second_channel in zip(first_end, second_end, strict=True)
            )
            + b"\xff"
        )
    else:
        third_colour = (
            bytes(
                (first_channel + second_channel) // 2
                for first_channel, second_channel in zip(first_end, second_end, strict=True)
            )
            + b"\xff"
        )
        fourth_colour = bytes(4)
    return [bytes(first_end) + b"\xff", bytes(second_end) + b"\xff", third_colour, fourth_colour]
