# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Wavefront OBJ an op names: world-space positions, optional UVs, faces fanned."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ObjMesh",
    "read_obj",
]

Vec3 = tuple[float, float, float]
Triangle = tuple[int, int, int]


@dataclass
class ObjMesh:
    """One vertex per distinct (position, uv) corner, so a seam keeps both UVs."""

    positions: list[Vec3]
    uvs: list[tuple[float, float]] | None
    """Per vertex, (0, 0) where a corner has none; None when no face corner has one."""
    triangles: list[Triangle]

    def corners(self) -> list[tuple[Vec3, Vec3, Vec3]]:
        return [
            (self.positions[first_index], self.positions[second_index], self.positions[third_index])
            for first_index, second_index, third_index in self.triangles
        ]


def read_obj(path: Path) -> ObjMesh:
    """Only `v`, `vt` and `f` are read; a polygon is fanned from its first corner."""
    pos: list[Vec3] = []
    tex_coords: list[tuple[float, float]] = []
    corners: dict[tuple[int, int | None], int] = {}
    order: list[tuple[int, int | None]] = []
    tris: list[Triangle] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "v":
            pos.append((float(words[1]), float(words[2]), float(words[3])))
        elif words[0] == "vt":
            tex_coords.append((float(words[1]), float(words[2])))
        elif words[0] == "f":
            face = []
            for token in words[1:]:
                parts = token.split("/")
                position_index = _index(int(parts[0]), len(pos))
                uv_index = (
                    _index(int(parts[1]), len(tex_coords)) if len(parts) > 1 and parts[1] else None
                )
                key = (position_index, uv_index)
                if key not in corners:
                    corners[key] = len(order)
                    order.append(key)
                face.append(corners[key])
            tris += [(face[0], face[index], face[index + 1]) for index in range(1, len(face) - 1)]
    has_uv = any(uv_index is not None for _, uv_index in order)
    return ObjMesh(
        [pos[position_index] for position_index, _ in order],
        [tex_coords[uv_index] if uv_index is not None else (0.0, 0.0) for _, uv_index in order]
        if has_uv
        else None,
        tris,
    )


def _index(number: int, count: int) -> int:
    """OBJ indices count from 1; a negative one counts back from the last seen."""
    index = number - 1 if number > 0 else count + number
    if not 0 <= index < count:
        raise ValueError(f"an OBJ face names element {number} of {count}")
    return index
