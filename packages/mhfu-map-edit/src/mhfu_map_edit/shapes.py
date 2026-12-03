# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Basic geometry for the Add panel, as the OBJ files a `pack` op names.

Every builder returns world-space vertices (v, 3), triangles (f, 3) and UVs (v, 2) in 0..1:
a plain unwrap that the op's `uv: obj` takes and `planar` ignores.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from mhfu_map_edit.scene import Array, Key, MapScene, Point

__all__ = [
    "SHAPES",
    "box",
    "from_group",
    "make",
    "next_asset_name",
    "triangle_count",
    "write_obj",
]

Mesh = tuple[Array, Array, Array]
SHAPES = ("box", "plane", "ramp", "cylinder", "sphere")
_QUAD_UVS = [(0, 1), (1, 1), (1, 0), (0, 0)]


def _finish(verts: Any, tris: Any, uvs: Any, position: Point, rotate_y: float = 0.0) -> Mesh:
    # numpy infers float64 from the values and reads any negative reshape size as -1
    verts_array = np.asarray(verts, np.float64).reshape(-1, 3)  # pragma: no mutate
    if rotate_y:
        angle = math.radians(rotate_y)
        cos_angle, sin_angle = math.cos(angle), math.sin(angle)
        verts_array = (
            verts_array
            @ np.array([[cos_angle, 0, sin_angle], [0, 1, 0], [-sin_angle, 0, cos_angle]]).T
        )
    verts_array = verts_array + np.asarray(position, np.float64)  # pragma: no mutate
    return (
        verts_array.astype(np.float32),
        np.asarray(tris, np.int32).reshape(-1, 3),
        np.asarray(uvs, np.float32).reshape(-1, 2),
    )


def _add_quad(verts: list[Any], uvs: list[Any], tris: list[Any], corners: list[Any]) -> None:
    """Corners clockwise seen from outside -> two triangles wound outward, as retail collision."""
    base = len(verts)
    verts.extend(corners)
    uvs.extend(_QUAD_UVS)
    tris.extend([(base, base + 2, base + 1), (base, base + 3, base + 2)])


def box(
    size: Point = (400.0, 300.0, 400.0), position: Point = (0, 0, 0), rotate_y: float = 0.0
) -> Mesh:
    """A closed box standing on `position`, 24 vertices so every face has its own UVs."""
    half_x, half_y, half_z = (float(size_value) / 2.0 for size_value in size)
    height = 2 * half_y
    quads: list[list[tuple[float, float, float]]] = [
        [
            (half_x, 0, -half_z),
            (half_x, 0, half_z),
            (half_x, height, half_z),
            (half_x, height, -half_z),
        ],
        [
            (-half_x, 0, half_z),
            (-half_x, 0, -half_z),
            (-half_x, height, -half_z),
            (-half_x, height, half_z),
        ],
        [
            (-half_x, height, -half_z),
            (half_x, height, -half_z),
            (half_x, height, half_z),
            (-half_x, height, half_z),
        ],
        [(-half_x, 0, half_z), (half_x, 0, half_z), (half_x, 0, -half_z), (-half_x, 0, -half_z)],
        [
            (half_x, 0, half_z),
            (-half_x, 0, half_z),
            (-half_x, height, half_z),
            (half_x, height, half_z),
        ],
        [
            (-half_x, 0, -half_z),
            (half_x, 0, -half_z),
            (half_x, height, -half_z),
            (-half_x, height, -half_z),
        ],
    ]
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    uvs: list[tuple[int, int]] = []
    for quad in quads:
        _add_quad(verts, uvs, tris, quad)
    return _finish(verts, tris, uvs, position, rotate_y)


def plane(
    size: Point = (1000.0, 1000.0),
    position: Point = (0, 0, 0),
    divisions: int = 1,
    rotate_y: float = 0.0,
) -> Mesh:
    """A horizontal quad, or an n x n grid of them, centred on `position`."""
    steps = max(1, int(divisions))
    size_x, size_z = float(size[0]), float(size[1])
    verts, uvs = [], []
    for row in range(steps + 1):
        for column in range(steps + 1):
            tex_u, tex_v = column / steps, row / steps
            verts.append((-size_x / 2 + tex_u * size_x, 0.0, -size_z / 2 + tex_v * size_z))
            uvs.append((tex_u, tex_v))
    tris = []
    for row in range(steps):
        for column in range(steps):
            first = row * (steps + 1) + column
            second, third, fourth = first + 1, first + steps + 1, first + steps + 2
            tris += [(first, third, second), (second, third, fourth)]
    return _finish(verts, tris, uvs, position, rotate_y)


def ramp(
    size: Point = (400.0, 200.0, 800.0), position: Point = (0, 0, 0), rotate_y: float = 0.0
) -> Mesh:
    """A wedge rising along +Z to `size[1]`, standing on `position`."""
    half_x, height, half_z = float(size[0]) / 2, float(size[1]), float(size[2]) / 2
    corners = [
        (-half_x, 0, -half_z),
        (half_x, 0, -half_z),
        (half_x, 0, half_z),
        (-half_x, 0, half_z),
        (half_x, height, half_z),
        (-half_x, height, half_z),
    ]
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    uvs: list[tuple[float, float]] = []

    def quad(first: int, second: int, third: int, fourth: int) -> None:
        _add_quad(verts, uvs, tris, [corners[index] for index in (first, second, third, fourth)])

    def tri(first: int, second: int, third: int) -> None:
        base = len(verts)
        verts.extend([corners[first], corners[second], corners[third]])
        uvs.extend([(0, 1), (1, 1), (0.5, 0)])
        tris.append((base, base + 2, base + 1))

    quad(0, 1, 4, 5)  # the slope
    quad(3, 2, 1, 0)  # the underside
    quad(2, 3, 5, 4)  # the tall back
    tri(1, 2, 4)
    tri(3, 0, 5)
    return _finish(verts, tris, uvs, position, rotate_y)


def cylinder(
    radius: float = 200.0,
    height: float = 400.0,
    position: Point = (0, 0, 0),
    segments: int = 8,
    closed: bool = True,
) -> Mesh:
    """A vertical cylinder standing on `position`."""
    segment_count = max(3, int(segments))
    verts, uvs, tris = [], [], []
    for segment in range(segment_count + 1):
        angle = 2 * math.pi * (segment % segment_count) / segment_count
        x, z = radius * math.cos(angle), radius * math.sin(angle)
        verts += [(x, 0.0, z), (x, height, z)]
        uvs += [(segment / segment_count, 1.0), (segment / segment_count, 0.0)]
    for segment in range(segment_count):
        base = 2 * segment
        tris += [(base, base + 3, base + 2), (base, base + 1, base + 3)]
    if closed:
        top, bot = len(verts), len(verts) + 1
        verts += [(0.0, height, 0.0), (0.0, 0.0, 0.0)]
        uvs += [(0.5, 0.5), (0.5, 0.5)]
        for segment in range(segment_count):
            tris += [(top, 2 * segment + 3, 2 * segment + 1), (bot, 2 * segment, 2 * segment + 2)]
    return _finish(verts, tris, uvs, position)


def sphere(
    radius: float = 200.0, position: Point = (0, 0, 0), rings: int = 6, segments: int = 8
) -> Mesh:
    """A UV sphere centred on `position`."""
    ring_count, segment_count = max(2, int(rings)), max(3, int(segments))
    verts, uvs = [], []
    for ring in range(ring_count + 1):
        phi = math.pi * ring / ring_count
        for segment in range(segment_count + 1):
            theta = 2 * math.pi * (segment % segment_count) / segment_count
            ring_radius = radius * math.sin(phi)
            verts.append(
                (
                    ring_radius * math.cos(theta),
                    radius * math.cos(phi),
                    ring_radius * math.sin(theta),
                )
            )
            uvs.append((segment / segment_count, ring / ring_count))
    tris = []
    for ring in range(ring_count):
        for segment in range(segment_count):
            first = ring * (segment_count + 1) + segment
            second, third, fourth = first + 1, first + segment_count + 1, first + segment_count + 2
            if ring:
                tris.append((first, second, third))
            if ring < ring_count - 1:
                tris.append((second, fourth, third))
    return _finish(verts, tris, uvs, position)


def make(kind: str, **kwargs: Any) -> Mesh:
    builders = {"box": box, "plane": plane, "ramp": ramp, "cylinder": cylinder, "sphere": sphere}
    out: Mesh = builders[kind](**kwargs)  # type: ignore[operator]
    return out


def triangle_count(kind: str, **kwargs: Any) -> int:
    """Without building it: what the budget readout shows while the user types."""
    if kind == "box":
        return 12
    if kind == "plane":
        count = max(1, int(kwargs.get("divisions", 1)))
        return 2 * count * count
    if kind == "ramp":
        return 8
    if kind == "cylinder":
        count = max(3, int(kwargs.get("segments", 8)))
        return 2 * count + (2 * count if kwargs.get("closed", True) else 0)
    if kind == "sphere":
        ring_count, count = (
            max(2, int(kwargs.get("rings", 6))),
            max(3, int(kwargs.get("segments", 8))),
        )
        return 2 * ring_count * count - 2 * count
    raise KeyError(kind)


def from_group(
    scene: MapScene,
    key: Key,
    vertex_ids: Array,
    position: Point | None = None,
    scale: float = 1.0,
    rotate_y: float = 0.0,
) -> Mesh:
    """A native object (the faces whose corners are all in `vertex_ids`) re-based so its
    bottom centre sits on `position`: a crate copied from another section, or duplicated here."""
    group = scene.group(*key)
    # the marked lines: numpy infers the same dtypes, and the face_count guard skips a no-op
    ids = np.asarray(vertex_ids, np.int64)  # pragma: no mutate
    found = (
        np.nonzero(np.isin(group.triangles, ids).all(1))[0]
        if group.face_count  # pragma: no mutate
        else np.zeros(0, int)
    )
    used = np.unique(group.triangles[found]) if len(found) else ids
    remap = {int(old_index): new_index for new_index, old_index in enumerate(used)}
    old_index = group.positions[used].astype(np.float64)  # pragma: no mutate
    low, high = old_index.min(0), old_index.max(0)
    centre = np.array([(low[0] + high[0]) / 2, low[1], (low[2] + high[2]) / 2])
    old_index = (old_index - centre) * float(scale)
    tris = [
        [remap[int(new_index)] for new_index in triangle] for triangle in group.triangles[found]
    ]
    uvs = (
        group.uvs[used]  # pragma: no mutate
        if group.uvs is not None
        else np.zeros((len(used), 2), np.float32)  # pragma: no mutate
    )
    return _finish(old_index, tris, uvs, centre if position is None else position, rotate_y)


def write_obj(
    path: Path, verts: Array, tris: Array, uvs: Array | None = None, name: str = "shape"
) -> Path:
    """`v`, `vt` and `f a/a b/b c/c`, 1-based: what `stage.obj.read_obj` reads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# mhfu studio shape", f"o {name}"]
    # the formats round to the same text whatever the dtype, and the text is ASCII
    lines += [
        f"v {x:.3f} {y:.3f} {z:.3f}"
        for x, y, z in np.asarray(verts, np.float64)  # pragma: no mutate
    ]
    has_uv = uvs is not None and len(uvs) == len(verts)
    if has_uv and uvs is not None:
        lines += [
            f"vt {tex_u:.5f} {tex_v:.5f}"
            for tex_u, tex_v in np.asarray(uvs, np.float64)  # pragma: no mutate
        ]
    for first, second, third in np.asarray(tris, np.int64).reshape(-1, 3) + 1:  # pragma: no mutate
        lines.append(
            f"f {first}/{first} {second}/{second} {third}/{third}"
            if has_uv
            else f"f {first} {second} {third}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")  # pragma: no mutate
    return path


def next_asset_name(directory: Path, stem: str, extension: str = ".obj") -> str:
    """`assets/<stem>_<n><ext>`, the first n not taken, relative to `directory`."""
    number = 1
    while (directory / "assets" / f"{stem}_{number}{extension}").exists():
        number += 1
    return f"assets/{stem}_{number}{extension}"
