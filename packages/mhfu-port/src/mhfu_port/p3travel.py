# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How the travel an MHP3rd handler makes by code goes by its target: which frame it is one path in
(`frame_of`) and what it adds when the target is near (`lunge_of`), told from the paths it came to
with the target at several places.

A path is the cumulative (x, z) every `KEY_STEP` of a step's clock (`p3hits.Step.travel`), here in
the monster's own frame as the step starts, z forward and x its left.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence

from mhfu.steering import Along, LungePath, Sight

from .p3motion import turned
from .travel import KEY_STEP

__all__ = ["Path", "frame_of", "lunge_of", "nearer", "placed", "same", "toward"]

Path = tuple[tuple[float, float], ...]

NEAR = 8.0
"""World units two paths may be apart and be one."""
FACED = 0.05
"""A lunge's share of its length it may be off the straight line between its ends."""


def _pairs(path: Path, other: Path) -> itertools.zip_longest[tuple[tuple[float, float], ...]]:
    """The two point by point, the shorter held at its end."""
    ends = (path or ((0.0, 0.0),))[-1], (other or ((0.0, 0.0),))[-1]
    return itertools.zip_longest(
        path, other, fillvalue=ends[0] if len(path) < len(other) else ends[1]
    )


def same(path: Path, other: Path) -> bool:
    """The two are one path, within `NEAR`."""
    return all(math.dist(left, right) <= NEAR for left, right in _pairs(path, other))


def placed(path: Path, along: Along, off: int, yaw: int = 0) -> Path:
    """What `path`, in the frame `along`, comes to in the monster's own frame at the step's start,
    for a target `off` YAW units to the left of its facing and a monster that faces `yaw`."""
    if along == "target":
        return tuple(turned(x, z, off) for x, z in path)
    if along == "target_z":
        return tuple(turned(0.0, turned(x, z, off + yaw)[1], -yaw) for x, z in path)
    return path


def frame_of(paths: Mapping[int, Path]) -> tuple[Along, Path] | None:
    """The frame the one path behind `paths`, each by how far off the facing its target stood, is
    in, and that path; None where no frame makes them one. A path that has no x at any bearing is
    taken to be the world's z of one toward the target, for a monster that faces 0."""
    first_off, first = next(iter(paths.items()))
    found: list[tuple[Along, Path]] = [
        ("start", first),
        ("target", tuple(turned(x, z, -first_off) for x, z in first)),
    ]
    if len(paths) > 1:
        found.append(("target_z", _unshadowed(paths)))
    for along, path in found:
        if all(same(placed(path, along, off), other) for off, other in paths.items()):
            return along, tuple((round(x, 2), round(z, 2)) for x, z in path)
    return None


def _unshadowed(paths: Mapping[int, Path]) -> Path:
    """The path toward the target of which `paths` keep only the z, from the two of them whose
    bearings are the nearest to a right angle apart."""

    def sine(pair: tuple[int, int]) -> float:
        return math.sin((pair[1] - pair[0]) * math.tau / 0x10000)

    left, right = max(itertools.combinations(paths, 2), key=lambda pair: abs(sine(pair)))
    across = sine((left, right))
    if abs(across) < 0.1:
        return ()
    (sin_left, cos_left), (sin_right, cos_right) = (turned(0.0, 1.0, off) for off in (left, right))
    return tuple(
        (
            (z_left * cos_right - z_right * cos_left) / across,
            (z_left * sin_right - z_right * sin_left) / across,
        )
        for (_, z_left), (_, z_right) in _pairs(paths[left], paths[right])
    )


def nearer(close: Mapping[float, Path], far: Path) -> dict[float, Path]:
    """What each path of `close`, by the distance of its target, comes to more than `far`; empty
    where they are all as far."""
    if all(same(path, far) for path in close.values()):
        return {}
    return {
        distance: tuple((x - x_far, z - z_far) for (x, z), (x_far, z_far) in _pairs(path, far))
        for distance, path in close.items()
    }


def toward(path: Path, along: Along, off: int) -> Path:
    """`path`, in the monster's own frame, with z toward its target at `off`; one that keeps only
    the world's z (`along`) stands for the whole of it."""
    if along == "target_z":
        return tuple((0.0, z / turned(0.0, 1.0, off)[1]) for _, z in path)
    return tuple(turned(x, z, -off) for x, z in path)


def lunge_of(extra: Mapping[float, Path], along: Along, off: int, start: float) -> LungePath | None:
    """The lunge that `extra` is, what a path in the frame `along` comes to more than from afar by
    the distance of the target at `off` (0 and two more at least): ahead where the path goes by the
    monster's own facing; the clip frame at the clock's 0 is `start`. None where it is none that a
    `LungePath` can say."""
    ahead = along == "start"
    if not ahead:
        extra = {distance: toward(path, along, off) for distance, path in extra.items()}
    ends = {distance: path[-1][1] if path else 0.0 for distance, path in extra.items()}
    whole, (near, middle) = ends[0.0], sorted(distance for distance in ends if distance)[:2]
    slope = (ends[near] - whole) / near
    if not slope or whole / slope > 0:
        return None
    span = round(-whole / slope, 1)
    if abs(whole + slope * min(middle, span) - ends[middle]) > NEAR:
        return None
    shares = [z / whole for _, z in extra[0.0]]
    low = max((index for index, share in enumerate(shares) if share <= FACED / 2), default=0)
    high = next(index for index, share in enumerate(shares) if share >= 1 - FACED / 2)
    straight = _straight(low, high, len(shares))
    if any(abs(share - line) > FACED for share, line in zip(shares, straight, strict=True)):
        return None
    window = start + KEY_STEP * low, start + KEY_STEP * high
    sight: Sight = "ahead" if ahead else "start"
    return LungePath(window, 0.0, span, round(whole, 1), round(-whole, 1), sight)


def _straight(low: int, high: int, count: int) -> Sequence[float]:
    """0 up to index `low`, 1 from `high` on and a straight line between."""
    return [min(1.0, max(0.0, (index - low) / max(high - low, 1))) for index in range(count)]
