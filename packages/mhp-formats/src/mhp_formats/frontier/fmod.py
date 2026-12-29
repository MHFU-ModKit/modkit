# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""FMOD, Frontier's model: nested sections `u32 tag, u32 count, u32 size` (size includes the
header) under a root of tag 1. `Fmod` keeps the tree as stored; `meshes`, `materials` and
`textures` read what a port needs from it.
"""

import struct
from dataclasses import dataclass, field
from typing import Self

from .._base import FormatError, Vec3
from ..pmo import Influence, Triangle

__all__ = ["Fmod", "Mesh", "Section"]

_HEADER = struct.Struct("<3I")
_ROOT = 1
_MESHES, _MESH, _STRIPS = 0x2, 0x4, 0x5
_MATERIALS, _TEXTURES = 0x9, 0xA
_MESH_MATERIALS, _STRIP_MATERIALS = 0x50000, 0x60000
_POSITIONS, _NORMALS, _UVS, _WEIGHTS, _PALETTE = 0x70000, 0x80000, 0xA0000, 0xC0000, 0x100000
_NESTED = (_ROOT, _MESHES, _MESH, _STRIPS)
"""Sections of sections; the others hold data."""
_MATERIAL_TEXTURES = (52, 256)
"""In a material: the texture count, and the texture indices."""


@dataclass
class Section:
    """One section of the tree, its size left out: `to_bytes` works it out."""

    tag: int
    count: int
    """Children, or entries of `data`."""
    data: bytes = b""
    children: list["Section"] = field(default_factory=list)

    @classmethod
    def read(cls, view: bytes, start: int, end: int) -> tuple[Self, int]:
        """The section at `start` and where it ends, at `end` at the latest."""
        if start + _HEADER.size > end:
            raise FormatError(f"FMOD section at {start:#x} runs past its parent")
        tag, count, size = _HEADER.unpack_from(view, start)
        stop, cursor = start + size, start + _HEADER.size
        if not cursor <= stop <= end:
            raise FormatError(f"FMOD section at {start:#x}: size {size:#x}")
        if tag not in _NESTED:
            return cls(tag, count, view[cursor:stop]), stop
        out = cls(tag, count)
        for _ in range(count):
            child, cursor = cls.read(view, cursor, stop)
            out.children.append(child)
        if cursor != stop:
            raise FormatError(f"FMOD section at {start:#x} ends at {cursor:#x}, not {stop:#x}")
        return out, stop

    def to_bytes(self) -> bytes:
        """The section and its children, as stored."""
        body = self.data + b"".join(child.to_bytes() for child in self.children)
        return _HEADER.pack(self.tag, self.count, _HEADER.size + len(body)) + body

    def find(self, tag: int) -> "Section | None":
        """The first child with `tag`."""
        return next((child for child in self.children if child.tag == tag), None)

    def child(self, tag: int) -> "Section":
        """`find`, raising without one."""
        found = self.find(tag)
        if found is None:
            raise FormatError(f"FMOD section {self.tag:#x} has no {tag:#x}")
        return found

    def unpack(self, layout: str) -> list[tuple[float, ...]]:
        """`count` entries of `layout` from the start of the data."""
        entry = struct.Struct(layout)
        if self.count * entry.size > len(self.data):
            raise FormatError(f"FMOD section {self.tag:#x} is shorter than its {self.count}")
        return list(entry.iter_unpack(self.data[: self.count * entry.size]))

    def words(self) -> list[int]:
        """`count` `u32`."""
        return [int(word) for (word,) in self.unpack("<I")]


@dataclass
class Mesh:
    """One mesh's geometry, in model units."""

    positions: list[Vec3]
    normals: list[Vec3]
    uvs: list[tuple[float, float]]
    influences: list[list[Influence]]
    """Per vertex, (skeleton bone, weight)."""
    triangles: dict[int, list[Triangle]]
    """By material index, wound as drawn; degenerate ones left out."""


@dataclass
class Fmod:
    """A model file."""

    root: Section

    @staticmethod
    def sniff(data: bytes) -> bool:
        """Whether a root section spans `data`."""
        if len(data) < 2 * _HEADER.size:
            return False
        tag, _, size = _HEADER.unpack_from(data)
        return bool(tag == _ROOT and size == len(data))

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        """The model in `data`; raises FormatError where the sections do not nest."""
        if not cls.sniff(data):
            raise FormatError("not an FMOD: the root section does not span the file")
        return cls(Section.read(data, 0, len(data))[0])

    def to_bytes(self) -> bytes:
        """The file as read."""
        return self.root.to_bytes()

    def meshes(self) -> list[Mesh]:
        """Every mesh, in file order."""
        return [_mesh(section) for section in self.root.child(_MESHES).children]

    def materials(self) -> list[int | None]:
        """Each material's first texture, an index into `textures`; None for an untextured one."""
        count_at, first_at = _MATERIAL_TEXTURES
        out: list[int | None] = []
        for data in _records(self.root.child(_MATERIALS)):
            (count,) = struct.unpack_from("<I", data, count_at)
            out.append(int(struct.unpack_from("<I", data, first_at)[0]) if count else None)
        return out

    def textures(self) -> list[int]:
        """Each texture's image, an index into the monster's texture files."""
        return [
            int(struct.unpack_from("<I", data)[0]) for data in _records(self.root.child(_TEXTURES))
        ]


def _records(table: Section) -> list[bytes]:
    """The data of a table's entries, which carry section headers but tags of their own."""
    out, cursor = [], 0
    for _ in range(table.count):
        _, _, size = _HEADER.unpack_from(table.data, cursor)
        if size < _HEADER.size or cursor + size > len(table.data):
            raise FormatError(f"FMOD section {table.tag:#x}: an entry of size {size:#x}")
        out.append(table.data[cursor + _HEADER.size : cursor + size])
        cursor += size
    return out


def _mesh(section: Section) -> Mesh:
    materials = section.child(_MESH_MATERIALS).words()
    strip_materials = section.child(_STRIP_MATERIALS).words()
    palette, weights = section.find(_PALETTE), section.find(_WEIGHTS)
    positions = section.child(_POSITIONS).unpack("<3f")
    triangles: dict[int, list[Triangle]] = {}
    for strip_index, (flipped, strip) in enumerate(_strips(section.child(_STRIPS))):
        drawn = triangles.setdefault(materials[strip_materials[strip_index]], [])
        for index, (first, second, third) in enumerate(
            zip(strip, strip[1:], strip[2:], strict=False)
        ):
            if len({first, second, third}) == 3:
                turned = (index + flipped) % 2
                drawn.append((second, first, third) if turned else (first, second, third))
    return Mesh(
        positions=[(x, y, z) for x, y, z in positions],
        normals=[(x, y, z) for x, y, z in section.child(_NORMALS).unpack("<3f")],
        uvs=[(across, down) for across, down in section.child(_UVS).unpack("<2f")],
        influences=[[] for _ in positions]
        if weights is None
        else _influences(weights, None if palette is None else palette.words()),
        triangles={material: rows for material, rows in triangles.items() if rows},
    )


def _strips(section: Section) -> list[tuple[int, tuple[int, ...]]]:
    """Every strip: `u32` with the winding in bit 31 and the length below it, then the vertices."""
    out = []
    for block in section.children:
        cursor = 0
        for _ in range(block.count):
            (head,) = struct.unpack_from("<I", block.data, cursor)
            length = head & 0x7FFFFFFF
            out.append((head >> 31, struct.unpack_from(f"<{length}I", block.data, cursor + 4)))
            cursor += 4 + 4 * length
    return out


def _influences(section: Section, palette: list[int] | None) -> list[list[Influence]]:
    """Per vertex `u32 count`, then `u32 slot, f32 percent` each: a slot of the palette, or a bone
    in a mesh without one."""
    out: list[list[Influence]] = []
    cursor = 0
    for _ in range(section.count):
        (count,) = struct.unpack_from("<I", section.data, cursor)
        row = struct.iter_unpack("<If", section.data[cursor + 4 : cursor + 4 + 8 * count])
        out.append(
            [(palette[slot] if palette else slot, share / 100) for slot, share in row if share > 0]
        )
        cursor += 4 + 8 * count
    return out
