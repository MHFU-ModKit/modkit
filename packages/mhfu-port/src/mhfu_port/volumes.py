# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hit volumes in space, spheres and capsules: a row each, its two ends (x, y, z twice, the same for
a sphere) and its radius."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "ALONG",
    "AROUND",
    "Bound",
    "Floats",
    "Point",
    "Prim",
    "distance",
    "place",
    "reach",
    "rows",
]

Floats = NDArray[np.float64]
Point = tuple[float, float, float]
Prim = tuple[Point, Point, float]
"""One volume: its two ends and its radius."""


AROUND, ALONG = -1, -2
"""What a `Bound` rides instead of a joint: the attack's own place, or from there to its other."""


class Bound(NamedTuple):
    """One volume as a game's data has it, each end from a joint."""

    bone: int
    """Or `AROUND` or `ALONG`."""
    offset: Point
    far_bone: int
    far: Point
    radius: float


WIDTH = 7
BODY = np.array([30.0, 70.0, 110.0, 150.0])
"""A standing hunter, about: spheres of `BODY_RADIUS` at these heights."""
BODY_RADIUS = 30.0
CELL = 25.0
"""How far apart the hunters `reach` tries stand."""


def rows(prims: Iterable[Prim]) -> Floats:
    """The volumes as an array, (0, 7) for none."""
    return np.array([(*start, *end, radius) for start, end, radius in prims], float).reshape(
        -1, WIDTH
    )


def place(volumes: Sequence[Bound], joints: Floats, size: float, attack: Floats) -> Floats:
    """`volumes` where the joints' world matrices, whose rows are axes and then the place, put
    them on a monster of `size`; `attack` is the attack's own place and its other."""
    out = np.zeros((len(volumes), WIDTH))
    for row, one in zip(out, volumes, strict=True):
        if one.bone == ALONG:
            row[:] = *attack[0], *attack[1], one.radius
        elif one.bone == AROUND:
            row[:] = *(attack[0] + one.offset), *(attack[0] + one.far), one.radius
        else:
            near, far = joints[one.bone], joints[one.far_bone]
            row[:3] = one.offset @ near[:3, :3] + near[3, :3]
            row[3:6] = one.far @ far[:3, :3] + far[3, :3]
            row[6] = one.radius * size
    return out


def distance(points: Floats, volumes: Floats) -> Floats:
    """How far each point is outside the nearest of `volumes`; negative inside one."""
    start, radius = volumes[:, :3], volumes[:, 6]
    axis = volumes[:, 3:6] - start
    length = np.einsum("vi,vi->v", axis, axis)
    off = points[:, None] - start
    along = np.einsum("pvi,vi->pv", off, axis) / np.where(length > 0, length, 1.0)
    off -= np.clip(along, 0, 1)[..., None] * axis
    gaps: Floats = (np.sqrt(np.einsum("pvi,pvi->pv", off, off)) - radius).min(axis=1)
    return gaps


def _bodies(volumes: Floats) -> Floats:
    """Hunters standing all over the ground `volumes` cover: (places, `BODY`, 3)."""
    ends = volumes[:, [[0, 2], [3, 5]]]
    margin = volumes[:, 6, None] + BODY_RADIUS
    low = (ends.min(axis=1) - margin).min(axis=0)
    high = (ends.max(axis=1) + margin).max(axis=0)
    x, y, z = np.meshgrid(
        np.arange(low[0], high[0] + CELL, CELL),
        BODY,
        np.arange(low[1], high[1] + CELL, CELL),
        indexing="ij",
    )
    return np.stack([x, y, z], axis=-1).transpose(0, 2, 1, 3).reshape(-1, len(BODY), 3)


def _misses(bodies: Floats, frames: Iterable[Floats]) -> Floats:
    """How far each hunter stays clear of the volumes of all `frames`; 0 or less is a hit."""
    points = bodies.reshape(-1, 3)
    clear = np.full(len(points), np.inf)
    for volumes in frames:
        np.minimum(clear, distance(points, volumes), out=clear)
    nearest: Floats = clear.reshape(len(bodies), -1).min(axis=1) - BODY_RADIUS
    return nearest


def reach(left: Sequence[Floats], right: Sequence[Floats]) -> float:
    """By how much one hit at most misses a hunter whom the other catches, standing anywhere on
    the ground at y 0; each hit is its volumes frame by frame, none of them empty."""
    worst = 0.0
    for ours, theirs in ((left, right), (right, left)):
        bodies = _bodies(np.concatenate(ours))
        caught = bodies[_misses(bodies, ours) <= 0]
        if len(caught):
            worst = max(worst, float(_misses(caught, theirs).max()))
    return worst
