# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
# SPDX-FileCopyrightText: 2013 Seth VanHeulen
"""The GE vertex type (the VTYPE command) and the vertex buffers it describes.

Layout and normalisation follow PPSSPP's `VertexDecoderCommon.cpp`: attributes in the order
weights, texture, colour, normal, position, each aligned to its component size, the vertex padded
to its largest alignment, and `morph_count` such vertices back to back per vertex.
"""

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from itertools import chain
from typing import Self

from .._base import FormatError
from .color import Color, Rgba, pack, unpack

__all__ = [
    "BITS16",
    "BITS8",
    "COLOR_4444",
    "COLOR_5650",
    "COLOR_8888",
    "FLOAT",
    "NONE",
    "Row",
    "VertexType",
    "Vertices",
    "quantize",
    "quantize_vertices",
    "quantize_weights",
]

NONE, BITS8, BITS16, FLOAT = 0, 1, 2, 3
"""Component format of weights, texture, normal and position (8/16-bit are fixed point)."""
COLOR_5650, COLOR_5551, COLOR_4444, COLOR_8888 = 4, 5, 6, 7
"""Colour formats; 1 to 3 are reserved and take no bytes."""

_SPARE = (1 << 13) | (1 << 17) | (1 << 21) | (1 << 22)
_TEXTURE = {BITS8: "BB", BITS16: "HH", FLOAT: "ff"}
_COLOR = {COLOR_5650: "H", COLOR_5551: "H", COLOR_4444: "H", COLOR_8888: "I"}
_NORMAL = {BITS8: "bbb", BITS16: "hhh", FLOAT: "fff"}
# position 0 is not a format, but PPSSPP still reserves 3 bytes for it (and culls the vertex)
_POSITION = {NONE: "BBB", BITS8: "bbb", BITS16: "hhh", FLOAT: "fff"}
_THROUGH = {NONE: "BBB", BITS8: "bbB", BITS16: "hhH", FLOAT: "fff"}
_WEIGHT = {BITS8: "B", BITS16: "H", FLOAT: "f"}
_INDEX = {BITS8: "B", BITS16: "H", FLOAT: "I"}
_UNIT = {"b": 128.0, "B": 128.0, "h": 32768.0, "H": 32768.0, "f": 1.0}
_FIXED = {"b": (-128, 127), "B": (0, 255), "h": (-32768, 32767), "H": (0, 65535)}
_ATTRIBUTES = ("weight", "texture", "color", "normal", "position")

Row = tuple[float, ...]
"""One attribute of one vertex: ints for fixed-point formats, floats for float formats."""


def _align_up(value: int, align: int) -> int:
    return -(-value // align) * align


@dataclass(frozen=True)
class Field:
    """One attribute inside a vertex: a struct code per component, starting at `offset`."""

    offset: int
    codes: str

    @property
    def size(self) -> int:
        return struct.calcsize("<" + self.codes)


@dataclass(frozen=True)
class Layout:
    """Where each attribute sits in one vertex; `None` for an attribute the type lacks."""

    weight: Field | None
    texture: Field | None
    color: Field | None
    normal: Field | None
    position: Field
    size: int
    """One vertex, padded to its largest component alignment (one morph target)."""


@dataclass(frozen=True)
class VertexType:
    """The argument of a VTYPE command. Enum fields hold the raw bit values."""

    texture: int = NONE
    color: int = NONE
    normal: int = NONE
    position: int = BITS16
    weight: int = NONE
    index: int = NONE
    """0 none, 1 u8, 2 u16, 3 u32."""
    weight_count: int = 1
    morph_count: int = 1
    through: bool = False
    """Screen-space vertices: no transform, raw 16-bit positions and texture coordinates."""
    spare: int = 0
    """Argument bits no field uses, kept so `to_word` gives back what was read."""

    def __post_init__(self) -> None:
        enums = (self.texture, self.normal, self.position, self.weight, self.index)
        if not all(0 <= enum_value <= 3 for enum_value in enums) or not 0 <= self.color <= 7:
            raise ValueError(f"vertex type field out of range: {self}")
        if not (1 <= self.weight_count <= 8 and 1 <= self.morph_count <= 8):
            raise ValueError(f"weight and morph counts are 1..8: {self}")
        if self.spare & ~_SPARE:
            raise ValueError(f"spare bits overlap a field: {self.spare:#x}")

    @classmethod
    def from_word(cls, word: int) -> Self:
        """Decode a VTYPE argument (the low 24 bits of the command)."""
        if not 0 <= word < 1 << 24:
            raise FormatError(f"a VTYPE argument has 24 bits, not {word:#x}")
        return cls(
            texture=word & 3,
            color=word >> 2 & 7,
            normal=word >> 5 & 3,
            position=word >> 7 & 3,
            weight=word >> 9 & 3,
            index=word >> 11 & 3,
            weight_count=(word >> 14 & 7) + 1,
            morph_count=(word >> 18 & 7) + 1,
            through=bool(word >> 23 & 1),
            spare=word & _SPARE,
        )

    def to_word(self) -> int:
        return (
            self.texture
            | self.color << 2
            | self.normal << 5
            | self.position << 7
            | self.weight << 9
            | self.index << 11
            | (self.weight_count - 1) << 14
            | (self.morph_count - 1) << 18
            | int(self.through) << 23
            | self.spare
        )

    @cached_property
    def layout(self) -> Layout:
        size = biggest = 0

        def place(codes: str) -> Field:
            nonlocal size, biggest
            align = struct.calcsize("<" + codes[0])
            size = _align_up(size, align)
            biggest = max(biggest, align)
            placed = Field(size, codes)
            size += placed.size
            return placed

        weight = place(_WEIGHT[self.weight] * self.weight_count) if self.weight else None
        texture = place(_TEXTURE[self.texture]) if self.texture else None
        color = place(_COLOR[self.color]) if self.color in _COLOR else None
        normal = place(_NORMAL[self.normal]) if self.normal else None
        position = place((_THROUGH if self.through else _POSITION)[self.position])
        return Layout(weight, texture, color, normal, position, _align_up(size, biggest))

    @property
    def stride(self) -> int:
        """Bytes per vertex, all morph targets included: what a PRIM advances VADDR by."""
        return self.layout.size * self.morph_count

    @property
    def index_code(self) -> str:
        """The struct code of one index, `""` when the draws are not indexed."""
        return _INDEX.get(self.index, "")

    @property
    def index_size(self) -> int:
        return (0, 1, 2, 4)[self.index]


@dataclass
class Vertices:
    """A vertex buffer, one row per attribute per vertex; with morphing, `morph_count` rows per
    vertex, targets of a vertex adjacent. An attribute the type lacks is an empty list."""

    vtype: VertexType
    weight: list[Row] = field(default_factory=list)
    texture: list[Row] = field(default_factory=list)
    color: list[int] = field(default_factory=list)
    normal: list[Row] = field(default_factory=list)
    position: list[Row] = field(default_factory=list)
    padding: bytes = b""
    """The alignment bytes of every row in order, or `b""` when they are all zero."""

    @classmethod
    def from_bytes(cls, data: bytes, vtype: VertexType, count: int, offset: int = 0) -> Self:
        """Decode `count` vertices at `offset`."""
        codec = _codec(vtype)
        end = offset + count * vtype.stride
        if count < 0 or offset < 0 or end > len(data):
            raise FormatError(f"{count} vertices at {offset:#x} run past {len(data):#x}")
        region = memoryview(data)[offset:end]
        rows = list(codec.values.iter_unpack(region))
        out = cls(vtype)
        for name, start, stop in codec.columns:
            if name == "color":
                out.color = [row[start] for row in rows]
            else:
                setattr(out, name, [row[start:stop] for row in rows])
        if codec.gaps:
            padding = b"".join(chain.from_iterable(codec.pads.iter_unpack(region)))
            if padding.count(0) != len(padding):
                out.padding = padding
        if codec.floats and out.to_bytes() != region:
            raise FormatError("a float component is a signalling NaN, which Python cannot keep")
        return out

    def to_bytes(self) -> bytes:
        codec = _codec(self.vtype)
        columns: list[list[Row]] = []
        for name, _, _ in codec.columns:
            columns.append(
                [(colour,) for colour in self.color] if name == "color" else getattr(self, name)
            )
        rows = len(self.position)
        if any(len(column) != rows for column in columns):
            raise ValueError("every attribute of the vertex type needs one row per vertex")
        try:
            out = bytearray().join(
                codec.values.pack(*chain.from_iterable(parts))
                for parts in zip(*columns, strict=True)
            )
        except struct.error as error:
            raise ValueError(f"a row does not fit the vertex type: {error}") from error
        if self.padding:
            per = sum(gap_size for _, gap_size in codec.gaps)
            if len(self.padding) != per * rows:
                raise ValueError(f"padding is {per} bytes a row, not {len(self.padding)}/{rows}")
            cursor = 0
            for row in range(0, len(out), codec.values.size):
                for start, gap_size in codec.gaps:
                    out[row + start : row + start + gap_size] = self.padding[
                        cursor : cursor + gap_size
                    ]
                    cursor += gap_size
        return bytes(out)

    def __len__(self) -> int:
        return len(self.position) // self.vtype.morph_count

    def positions(self, scale: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> list[Row]:
        """Model-space positions times `scale`; in through mode screen x, y and depth."""
        vtype = self.vtype
        if vtype.position == NONE:
            raise FormatError("the vertex type has no position")
        scale_x, scale_y, scale_z = scale
        if vtype.through:
            if vtype.position == BITS8:  # the GE reads 8-bit through-mode positions as zero
                return [(0.0, 0.0, 0.0)] * len(self.position)
            return [
                (x * scale_x, y * scale_y, min(max(z, 0.0), 65535.0) * scale_z)
                for x, y, z in self.position
            ]
        unit = _UNIT[vtype.layout.position.codes[0]]
        scale_x, scale_y, scale_z = scale_x / unit, scale_y / unit, scale_z / unit
        return [(x * scale_x, y * scale_y, z * scale_z) for x, y, z in self.position]

    def normals(self) -> list[Row]:
        return _scaled(self.normal, self.vtype.layout.normal)

    def uvs(self) -> list[Row]:
        """Texture coordinates; through mode keeps 16-bit ones in texels, as the GE does."""
        if self.vtype.through and self.vtype.texture == BITS16:
            return [(float(tex_u), float(tex_v)) for tex_u, tex_v in self.texture]
        return _scaled(self.texture, self.vtype.layout.texture)

    def weights(self) -> list[Row]:
        """Blend weights, 1.0 at the fixed-point unit (the GE allows up to 2.0)."""
        return _scaled(self.weight, self.vtype.layout.weight)

    def colors(self) -> list[Rgba]:
        return [unpack(colour, Color(self.vtype.color - COLOR_5650)) for colour in self.color]


@dataclass(frozen=True)
class _Codec:
    values: struct.Struct
    pads: struct.Struct
    columns: tuple[tuple[str, int, int], ...]
    gaps: tuple[tuple[int, int], ...]
    """(offset, length) of each run of alignment bytes in a row."""
    floats: bool


# struct, not construct: a vertex buffer is a homogeneous run, and the games ship millions
@lru_cache(maxsize=256)
def _codec(vtype: VertexType) -> _Codec:
    layout = vtype.layout
    values = pads = "<"
    columns, gaps = [], []
    field_end = index = 0
    for name in _ATTRIBUTES:
        fld: Field | None = getattr(layout, name)
        if fld is None:
            continue
        if fld.offset > field_end:
            gaps.append((field_end, fld.offset - field_end))
            values, pads = (
                values + f"{fld.offset - field_end}x",
                pads + f"{fld.offset - field_end}s",
            )
        values, pads = values + fld.codes, pads + f"{fld.size}x"
        columns.append((name, index, index + len(fld.codes)))
        index += len(fld.codes)
        field_end = fld.offset + fld.size
    if layout.size > field_end:
        gaps.append((field_end, layout.size - field_end))
        values, pads = values + f"{layout.size - field_end}x", pads + f"{layout.size - field_end}s"
    floats = "f" in values
    return _Codec(struct.Struct(values), struct.Struct(pads), tuple(columns), tuple(gaps), floats)


def _scaled(rows: list[Row], fld: Field | None) -> list[Row]:
    if fld is None:
        return []
    unit = _UNIT[fld.codes[0]]
    return [tuple(component / unit for component in row) for row in rows]


def quantize_vertices(
    vtype: VertexType,
    positions: Sequence[Sequence[float]],
    scale: Sequence[float] = (1.0, 1.0, 1.0),
    *,
    normals: Sequence[Sequence[float]] | None = None,
    uvs: Sequence[Sequence[float]] | None = None,
    weights: Sequence[Sequence[float]] | None = None,
    colors: Sequence[Rgba] | None = None,
) -> Vertices:
    """Vertices of `vtype` from floats, the inverse of `Vertices.positions` and its kin: fixed
    point rounds and clamps, weights through `quantize_weights`. Give exactly the attributes the
    type has."""
    if vtype.through or vtype.morph_count != 1:
        raise ValueError("only transformed vertices without morphing quantise")
    lay = vtype.layout
    given = {"weight": weights, "texture": uvs, "color": colors, "normal": normals}
    for name, rows in given.items():
        if (getattr(lay, name) is None) != (rows is None):
            raise ValueError(f"the vertex type {'lacks' if rows else 'needs'} {name}s")
        if rows is not None and len(rows) != len(positions):
            raise ValueError(f"{len(rows)} {name}s for {len(positions)} vertices")
    one = (1.0,) * 8
    out = Vertices(vtype, position=quantize(positions, scale, lay.position))
    if weights is not None and lay.weight is not None:
        if any(len(weight_row) != vtype.weight_count for weight_row in weights):
            raise ValueError(f"every vertex takes {vtype.weight_count} weights")
        out.weight = quantize_weights(weights, lay.weight)
    if uvs is not None and lay.texture is not None:
        out.texture = quantize(uvs, one, lay.texture)
    if normals is not None and lay.normal is not None:
        out.normal = quantize(normals, one, lay.normal)
    if colors is not None:
        out.color = [pack(colour, Color(vtype.color - COLOR_5650)) for colour in colors]
    return out


def quantize(
    rows: Sequence[Sequence[float]], scale: Sequence[float], fld: Field
) -> list[tuple[float, ...]]:
    """Floats to the raw components `Vertices` keeps for `fld`."""
    code = fld.codes[0]
    if code == "f":
        return [
            tuple(value / axis_scale for value, axis_scale in zip(row, scale, strict=False))
            for row in rows
        ]
    low, high = _FIXED[code]
    unit = _UNIT[code]
    return [
        tuple(
            min(max(round(value / axis_scale * unit), low), high)
            for value, axis_scale in zip(row, scale, strict=False)
        )
        for row in rows
    ]


def quantize_weights(rows: Sequence[Sequence[float]], fld: Field) -> list[tuple[float, ...]]:
    """Blend weights to the raw components `Vertices` keeps for `fld`. A fixed-point row keeps
    its total: the largest remainders round up, so weights summing to 1.0 sum to the unit
    exactly, as the games' own do."""
    code = fld.codes[0]
    if code == "f":
        return [tuple(float(weight) for weight in row) for row in rows]
    low, high = _FIXED[code]
    unit = _UNIT[code]
    out: list[tuple[float, ...]] = []
    for row in rows:
        scaled = [min(max(weight * unit, low), high) for weight in row]
        raw = [math.floor(x) for x in scaled]
        short = round(sum(scaled)) - sum(raw)
        for index in sorted(range(len(raw)), key=lambda index: raw[index] - scaled[index])[:short]:
            raw[index] += 1
        out.append(tuple(raw))
    return out
