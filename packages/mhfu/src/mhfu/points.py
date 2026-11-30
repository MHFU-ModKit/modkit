# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Named points on stages: the `[[point]]` tables of a map document's `map.toml`, which the
studio's map editor writes and `mhfu rig walk|goto` reads.

    [[point]]
    name = "tigrex_wall"
    stage = 97                    # the stage it was set on; its day/night twin shares the frame
    at = [11000.0, 360.0, 5000.0] # world x, y (the floor), z
    kind = "point"                # or "waypoint", or "climb" with a heading
    heading = 157.0               # climb only: degrees in the game's atan2(dx, dz), into the face
    note = "where the Tigrex gets stuck"
"""

from __future__ import annotations

import functools
import math
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import files
from .files import Extracted
from .stage import StageOverlay

__all__ = ["Point", "PointError", "Vec3", "dump", "find", "frame", "load", "on_stage", "parse"]

MANIFEST = "map.toml"
KINDS = ("point", "waypoint", "climb")
"""A destination; a stop on the way; a stop at the foot of a ledge, climbed facing `heading`."""
Vec3 = tuple[float, float, float]


class PointError(ValueError):
    """A `[[point]]` table that does not describe a point."""


@dataclass(frozen=True)
class Point:
    name: str
    stage: int
    position: Vec3
    kind: str = "point"
    heading: float | None = None
    note: str = ""

    @property
    def ground_point(self) -> tuple[float, float]:
        return self.position[0], self.position[2]

    def check(self) -> None:
        """Raise PointError unless every field is in range."""
        if not self.name or self.name != self.name.strip():
            raise PointError(f"point name {self.name!r} is empty or padded")
        if self.stage not in files.STAGES:
            raise PointError(f"{self.name}: no stage {self.stage}")
        if len(self.position) != 3 or not all(math.isfinite(value) for value in self.position):
            raise PointError(f"{self.name}: `at` needs three finite numbers")
        if self.kind not in KINDS:
            raise PointError(f"{self.name}: kind {self.kind!r} is not one of {', '.join(KINDS)}")
        if (self.kind == "climb") != (self.heading is not None):
            raise PointError(f"{self.name}: a heading is for a climb, and a climb needs one")
        if self.heading is not None and not math.isfinite(self.heading):
            raise PointError(f"{self.name}: heading is not a number")


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def parse(tables: object) -> list[Point]:
    """The points of a `point` array as TOML parsed it; raises PointError naming the table."""
    if not isinstance(tables, list):
        raise PointError("`point` must be an array of tables")
    out: list[Point] = []
    for index, table in enumerate(tables):
        if not isinstance(table, Mapping):
            raise PointError(f"[[point]] {index} is not a table")
        unknown = set(table) - {"name", "stage", "at", "kind", "heading", "note"}
        stage, position, heading = table.get("stage"), table.get("at"), table.get("heading")
        if unknown:
            raise PointError(f"[[point]] {index}: unknown keys {sorted(unknown)}")
        if not isinstance(table.get("name"), str):
            raise PointError(f"[[point]] {index} needs a string `name`")
        if not isinstance(stage, int) or isinstance(stage, bool):
            raise PointError(f"[[point]] {index} needs an integer `stage`")
        if not isinstance(position, list) or len(position) != 3 or not all(map(_number, position)):
            raise PointError(f"[[point]] {index} needs `at = [x, y, z]`")
        if heading is not None and not _number(heading):
            raise PointError(f"[[point]] {index}: heading must be a number")
        point = Point(
            table["name"],
            stage,
            (float(position[0]), float(position[1]), float(position[2])),
            str(table.get("kind", "point")),
            None if heading is None else float(heading),
            str(table.get("note", "")),
        )
        point.check()
        out.append(point)
    names = [point.name for point in out]
    if dup := sorted({name for name in names if names.count(name) > 1}):
        raise PointError(f"point names used twice: {', '.join(dup)}")
    return out


def dump(points: Iterable[Point]) -> list[dict[str, Any]]:
    """The `point` array for TOML, the inverse of `parse`."""
    out = []
    for point in points:
        table: dict[str, Any] = {
            "name": point.name,
            "stage": point.stage,
            "at": list(point.position),
        }
        if point.kind != "point":
            table["kind"] = point.kind
        if point.heading is not None:
            table["heading"] = point.heading
        if point.note:
            table["note"] = point.note
        out.append(table)
    return out


def load(path: str | Path) -> list[Point]:
    """The points of a `map.toml`, or of the map document folder holding one."""
    manifest_path = Path(path).expanduser()
    if manifest_path.is_dir():
        manifest_path = manifest_path / MANIFEST
    try:
        data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise PointError(f"{manifest_path}: {error}") from None
    try:
        return parse(data.get("point", []))
    except PointError as error:
        raise PointError(f"{manifest_path}: {error}") from None


@functools.cache
def frame(game: Extracted, stage: int) -> tuple[tuple[float, ...], ...]:
    """What two stages of one world frame share: their exit triggers. A day stage and its
    night twin match, so a point set on either is on both."""
    exits = StageOverlay.read(game, stage).exits()
    return tuple(
        sorted((*exit_point.trigger, exit_point.radius, exit_point.height) for exit_point in exits)
    )


def on_stage(points: Iterable[Point], stage: int, game: Extracted | None) -> list[Point]:
    """The points set on `stage`, or (with the game) on a stage of the same frame."""

    def same(other: int) -> bool:
        if other == stage:
            return True
        if game is None:
            return False
        try:
            here = frame(game, stage)
            return bool(here) and frame(game, other) == here
        except (OSError, ValueError):
            return False

    return [point for point in points if same(point.stage)]


def find(points: Iterable[Point], name: str) -> Point:
    points = list(points)
    for point in points:
        if point.name == name:
            return point
    known = ", ".join(point.name for point in points) or "none"
    raise KeyError(f"no point {name!r} (known: {known})")
