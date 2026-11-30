# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Checks across the game's stages that need their collision: where each exit lands, the
surface classes the triangles use, and the writers' self-checks."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from mhfu import files
from mhfu import stage as mhfu_stage
from mhfu.files import Extracted
from mhp_formats.fu.stage import Hits, Stage
from mhp_formats.pmo import Pmo

from mhfu_map_edit.collision import FLOOR
from mhfu_map_edit.file import MESHES, StageFile

__all__ = [
    "PLANE_FLOOR",
    "census",
    "floor_at",
    "inplace",
    "landings",
    "planes",
    "surface_ids",
]

LANDING_TOLERANCE = 60.0
"""How far from a floor an exit's destination may be and still stand on it."""

Vec3 = tuple[float, float, float]


class Landing(NamedTuple):
    stage: int
    target: int
    dest: Vec3
    floor: float | None
    """The target's floor under the destination nearest its height; None for no floor."""
    fault: str
    """`mhfu.stage.exit_fault`'s, else why it does not land; "" when it does."""

    @property
    def lands(self) -> bool:
        return not self.fault


class _Floor:
    """A chunk's triangles as arrays, for many height queries."""

    def __init__(self, hits: Hits) -> None:
        tris = [tri for tri in hits.tris if abs(tri.normal[1]) >= 1e-6]
        self.corners = np.asarray(
            [(tri.first_vertex, tri.second_vertex, tri.third_vertex) for tri in tris], np.float64
        ).reshape(-1, 3, 3)
        self.normals = np.asarray([tri.normal for tri in tris], np.float64).reshape(-1, 3)
        self.plane_offsets = np.asarray([tri.plane_offset for tri in tris], np.float64)

    def heights(self, x: float, z: float) -> np.ndarray:
        """Every floor height under (x, z): the triangles whose xz projection holds it."""
        vertex_first, vertex_second, vertex_third = (
            self.corners[:, 0],
            self.corners[:, 1],
            self.corners[:, 2],
        )

        def side(start: np.ndarray, end: np.ndarray) -> np.ndarray:
            out: np.ndarray = (x - end[:, 0]) * (start[:, 2] - end[:, 2]) - (
                start[:, 0] - end[:, 0]
            ) * (z - end[:, 2])
            return out

        sides = np.stack(
            [
                side(vertex_first, vertex_second),
                side(vertex_second, vertex_third),
                side(vertex_third, vertex_first),
            ]
        )
        inside = ~((sides < 0).any(axis=0) & (sides > 0).any(axis=0))
        normals, offsets = self.normals[inside], self.plane_offsets[inside]
        heights: np.ndarray = -(normals[:, 0] * x + normals[:, 2] * z + offsets) / normals[:, 1]
        return heights


def floor_at(hits: Hits, x: float, z: float, near: float) -> float | None:
    """The floor under (x, z) nearest height `near`, or None."""
    heights = _Floor(hits).heights(x, z)
    return float(heights[np.argmin(np.abs(heights - near))]) if len(heights) else None


def landings(game: Extracted, stages: Iterable[int] = files.STAGES) -> list[Landing]:
    """Every exit of `stages`, its destination checked against the target's floor chunk."""
    table = mhfu_stage.read_map_table(game)
    floors: dict[int, _Floor | None] = {}
    out = []
    for stage_number in stages:
        for stage_exit in mhfu_stage.StageOverlay.read(game, stage_number).exits():
            dest = stage_exit.dest
            fault = mhfu_stage.exit_fault(stage_number, stage_exit.target, table)
            y = None
            if not fault:
                if stage_exit.target not in floors:
                    chunks = StageFile.read(game, stage_exit.target).chunks
                    floors[stage_exit.target] = (
                        _Floor(chunks[FLOOR]) if len(chunks) > FLOOR else None
                    )
                floor = floors[stage_exit.target]
                heights = floor.heights(dest[0], dest[2]) if floor else np.zeros(0)
                if len(heights):
                    y = float(heights[np.argmin(np.abs(heights - dest[1]))])
                    if abs(y - dest[1]) > LANDING_TOLERANCE:
                        fault = f"the floor there is {y:.0f}, {y - dest[1]:+.0f} off"
                else:
                    fault = "no floor under the destination"
            out.append(Landing(stage_number, stage_exit.target, dest, y, fault))
    return out


@dataclass
class Census:
    triangles: int = 0
    stages: set[int] = field(default_factory=set)


def surface_ids(stage: Stage) -> Counter[tuple[int, int]]:
    """Triangles per (chunk, surface id)."""
    out: Counter[tuple[int, int]] = Counter()
    for chunk_index, hits in enumerate(stage.collision.chunks if stage.collision else []):
        out.update((chunk_index, tri.flags.surface_id) for tri in hits.tris)
    return out


def census(game: Extracted, stages: Iterable[int] = files.STAGES[1:]) -> dict[int | None, Census]:
    """Triangles and stages per surface mask (None: an id past the overlay's table)."""
    out: dict[int | None, Census] = {}
    for stage_number in stages:
        table = mhfu_stage.StageOverlay.read(game, stage_number).surface_table()
        stage = StageFile.read(game, stage_number).stage
        if table is None or stage.collision is None:
            continue
        for (_, sid), count in surface_ids(stage).items():
            entry = out.setdefault(table[sid] if sid < len(table) else None, Census())
            entry.triangles += count
            entry.stages.add(stage_number)
    return out


class Planes(NamedTuple):
    stages: int
    failing: list[tuple[int, float]]
    """(stage, fraction of triangles whose plane checks out) under `PLANE_FLOOR`."""


PLANE_FLOOR = 0.98


def planes(game: Extracted, stages: Iterable[int] = files.STAGES[1:]) -> Planes:
    """The plane self-check (unit normal, v0 on the plane) of every stage with collision."""
    checked_count, failing = 0, []
    for stage_number in stages:
        stage = StageFile.read(game, stage_number).stage
        if stage.collision is None:
            continue
        checked_count += 1
        frac = stage.verify().frac
        if frac < PLANE_FLOOR:
            failing.append((stage_number, frac))
    return Planes(checked_count, failing)


def inplace(game: Extracted, stages: Iterable[int] = files.STAGES[1:]) -> tuple[int, list[str]]:
    """Every stage PMO laid out over itself unedited, which the mesh writer relies on giving
    back the shipped bytes. Returns (PMOs checked, the ones that do not)."""
    checked_count, bad = 0, []
    for stage_number in stages:
        stage_file = StageFile.read(game, stage_number)
        for sub in MESHES:
            data = stage_file.entry(sub)
            if not Pmo.sniff(data):
                continue
            checked_count += 1
            if Pmo.from_bytes(data).to_bytes_inplace(data) != (data, []):
                bad.append(f"{stage_file.label} sub {sub}")
    return checked_count, bad
