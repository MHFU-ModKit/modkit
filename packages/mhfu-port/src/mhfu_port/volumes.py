# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hit volumes in space, spheres and capsules: a row each, its two ends (x, y, z twice, the same for
a sphere) and its radius; and `ride`, a donor's volume as the host's tables hold one."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal, NamedTuple, Protocol

import numpy as np
from mhfu import hitzone
from numpy.typing import NDArray

__all__ = [
    "ALONG",
    "AROUND",
    "Bound",
    "Floats",
    "Point",
    "Prim",
    "Ridden",
    "distance",
    "place",
    "reach",
    "ride",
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


class Donated(Protocol):
    """A volume as a donor's record has it."""

    @property
    def bone(self) -> int: ...
    @property
    def bone2(self) -> int: ...
    @property
    def shape(self) -> str: ...
    @property
    def radius(self) -> float: ...
    @property
    def offset(self) -> Point: ...
    @property
    def far(self) -> Point: ...


class Ridden(NamedTuple):
    """One donor volume, or half of one, on a joint of the port's rig."""

    joint: int
    shape: Literal["sphere", "capsule"]
    radius: float
    offset: list[float]
    far: list[float] | None

    @classmethod
    def between(cls, joint: int, radius: float, start: Floats, end: Floats | None) -> Ridden:
        """A sphere, or the capsule to `end`."""
        far = None if end is None else end.tolist()
        return cls(joint, "sphere" if end is None else "capsule", radius, start.tolist(), far)


def ride(
    volume: Donated,
    joint_of: Mapping[int, int],
    bind: Floats,
    halved: bool = True,
    stands: Sequence[float] = (0.0, 0.0, 0.0),
) -> list[Ridden]:
    """A donor's volume on the port's joints, joint 0 being at `stands`; none for an empty one or
    one off the rig. The host has no capsule across two bones: one becomes two, each on its bone
    from its own end to the middle of both in bind pose, or without `halved` one on the first."""
    joint = joint_of.get(volume.bone)
    if volume.bone in hitzone.MARKER_BONES or volume.radius <= 0 or joint is None:
        return []
    radius, start = float(volume.radius), np.asarray(volume.offset, float)
    far = np.asarray(volume.far, float)
    second = joint_of.get(volume.bone2) if volume.shape == "capsule2" else None
    if second is None:
        if joint == 0:
            start, far = start - stands, far - stands
        return [Ridden.between(joint, radius, start, far if volume.shape == "capsule" else None)]
    across = bind[second] + far - bind[joint]
    if not halved:
        return [Ridden.between(joint, radius, start, across)]
    middle = (start + across) / 2
    back = bind[joint] + middle - bind[second]
    return [
        Ridden.between(joint, radius, start, middle),
        Ridden.between(second, radius, far, back),
    ]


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
