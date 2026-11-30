# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A big monster's AI frames as measured, cut into legs and kept as a csv file; no game needed."""

from __future__ import annotations

import csv
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Frame", "Leg", "legs", "read_frames", "write_frames"]

FRAME_FIELDS: tuple[str, ...] = ("t", "main", "sub", "x", "y", "z", "yaw", "walls", "stuck")
FRAME_FIELDS += ("clip", "speed", "entry", "scale")
_FRAME_ATTRIBUTES = {"t": "time"}
"""Columns named apart from their `Frame` field: files already written keep the short name."""


@dataclass(frozen=True)
class Frame:
    """A big monster as MONSTER_STEP calls its AI step: the position, walls and clip the frame
    before left, which is what a step running there reads."""

    time: float
    """Emulated seconds since the first frame."""
    main: int
    sub: int
    x: float
    y: float
    z: float
    yaw: int
    walls: int
    stuck: int
    clip: float
    """Part 0's clip cursor."""
    speed: float
    entry: int
    """The executor entry part 0 plays."""
    scale: float


@dataclass(frozen=True)
class Leg:
    """Consecutive frames playing one entry, its cursor rising: one play of a clip."""

    entry: int
    frames: tuple[Frame, ...]

    @property
    def path(self) -> float:
        """Units travelled in x and z."""
        leg_frames = self.frames
        return sum(
            math.hypot(later.x - earlier.x, later.z - earlier.z)
            for earlier, later in zip(leg_frames, leg_frames[1:], strict=False)
        )

    @property
    def turn(self) -> int:
        """YAW units turned, signed, the short way each frame."""
        leg_frames = self.frames
        return sum(
            ((later.yaw - earlier.yaw + 0x8000) & 0xFFFF) - 0x8000
            for earlier, later in zip(leg_frames, leg_frames[1:], strict=False)
        )

    @property
    def wall(self) -> Frame | None:
        """The first frame with a wall touched."""
        return next((frame for frame in self.frames if frame.walls), None)


def legs(frames: Sequence[Frame]) -> list[Leg]:
    """`frames` cut wherever the entry changes or its clip restarts."""
    out: list[list[Frame]] = []
    for frame in frames:
        last = out[-1][-1] if out else None
        if last is None or frame.entry != last.entry or frame.clip < last.clip:
            out.append([frame])
        else:
            out[-1].append(frame)
    return [Leg(leg_frames[0].entry, tuple(leg_frames)) for leg_frames in out]


def write_frames(frames: Iterable[Frame], path: Path) -> None:
    """`frames` as a csv file, one row each."""
    with path.open("w", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(FRAME_FIELDS)
        for frame in frames:
            out.writerow(
                [getattr(frame, _FRAME_ATTRIBUTES.get(name, name)) for name in FRAME_FIELDS]
            )


def read_frames(path: Path) -> list[Frame]:
    """`write_frames`' file."""
    with path.open(newline="") as handle:
        return [_frame(row) for row in csv.DictReader(handle)]


def _frame(row: Mapping[str, str]) -> Frame:
    i, x = int, float
    return Frame(
        x(row["t"]),
        i(row["main"]),
        i(row["sub"]),
        x(row["x"]),
        x(row["y"]),
        x(row["z"]),
        i(row["yaw"]),
        i(row["walls"]),
        i(row["stuck"]),
        x(row["clip"]),
        x(row["speed"]),
        i(row["entry"]),
        x(row["scale"]),
    )
