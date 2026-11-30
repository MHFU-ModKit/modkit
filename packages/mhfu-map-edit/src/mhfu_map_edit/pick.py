# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A ray against the section's faces, and a screen rectangle against its vertices.

A vectorised Moller-Trumbore over every drawn face is well under a millisecond on a section,
so there is no acceleration structure. Two-sided, as the game draws.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from mhfu_map_edit.scene import Array, Key, MapScene

__all__ = [
    "Hit",
    "in_rect",
    "pick",
    "pick_collision",
    "ray_faces",
]


@dataclass
class Hit:
    key: Key
    face: int
    distance: float
    point: Array


def ray_faces(
    origin: Sequence[float] | Array,
    direction: Sequence[float] | Array,
    verts: Array,
    tris: Array,
    eps: float = 1e-9,
) -> tuple[Array, Array]:
    """`distance` per face (inf where missed) and the mask of hits."""
    origin_array = np.asarray(origin, np.float64)
    direction_array = np.asarray(direction, np.float64)
    first_vertex = verts[tris[:, 0]].astype(np.float64)
    edge_first = verts[tris[:, 1]].astype(np.float64) - first_vertex
    edge_second = verts[tris[:, 2]].astype(np.float64) - first_vertex
    cross_direction = np.cross(direction_array, edge_second)
    det = (edge_first * cross_direction).sum(1)
    ok = np.abs(det) > eps
    inv = np.zeros_like(det)
    inv[ok] = 1.0 / det[ok]
    offset = origin_array - first_vertex
    bary_u = (offset * cross_direction).sum(1) * inv
    cross_offset = np.cross(offset, edge_first)
    bary_v = (direction_array * cross_offset).sum(1) * inv
    distance = (edge_second * cross_offset).sum(1) * inv
    hit = (
        ok
        & (bary_u >= -1e-6)
        & (bary_v >= -1e-6)
        & (bary_u + bary_v <= 1 + 1e-6)
        & (distance > 1e-6)
    )
    return np.where(hit, distance, np.inf), hit


def pick(
    scene: MapScene,
    origin: Sequence[float] | Array,
    direction: Sequence[float] | Array,
    *,
    keys: Iterable[Key] | None = None,
    hidden: Iterable[Key] = (),
    backdrop: bool = False,
) -> Hit | None:
    """The nearest face under the ray among the groups that are drawn."""
    skip = set(hidden)
    want = None if keys is None else set(keys)
    best: Hit | None = None
    for group in scene.groups:
        if (
            not group.face_count
            or group.key in skip
            or (want is not None and group.key not in want)
        ):
            continue
        if group.backdrop and not backdrop:
            continue
        distances, hit = ray_faces(origin, direction, group.positions, group.triangles)
        if not hit.any():
            continue
        index = int(np.argmin(distances))
        if best is None or distances[index] < best.distance:
            point = (
                np.asarray(origin, np.float64)
                + np.asarray(direction, np.float64) * distances[index]
            )
            best = Hit(group.key, index, float(distances[index]), point)
    return best


def pick_collision(
    scene: MapScene,
    origin: Sequence[float] | Array,
    direction: Sequence[float] | Array,
    chunks: Sequence[int] | None = None,
) -> tuple[int, int, float] | None:
    """(chunk, triangle, t) of the nearest live collision triangle under the ray."""
    best = None
    for chunk in scene.collision:
        if (chunks is not None and chunk.index not in chunks) or not chunk.triangle_count:
            continue
        tris = np.arange(chunk.triangle_count * 3).reshape(-1, 3)
        distances, hit = ray_faces(origin, direction, chunk.verts.reshape(-1, 3), tris)
        distances = np.where(hit & chunk.alive, distances, np.inf)
        if np.isfinite(distances).any():
            index = int(np.argmin(distances))
            if best is None or distances[index] < best[2]:
                best = (chunk.index, index, float(distances[index]))
    return best


def in_rect(projected: Array, left: float, top: float, right: float, bottom: float) -> Array:
    """Projected points (`camera.project` rows) inside a screen rectangle, in front of the eye."""
    lo_x, hi_x = min(left, right), max(left, right)
    lo_y, hi_y = min(top, bottom), max(top, bottom)
    points = projected
    out: Array = (
        (points[:, 0] >= lo_x)
        & (points[:, 0] <= hi_x)
        & (points[:, 1] >= lo_y)
        & (points[:, 1] <= hi_y)
        & (points[:, 2] >= 0.0)
        & (points[:, 2] <= 1.0)
    )
    return out
