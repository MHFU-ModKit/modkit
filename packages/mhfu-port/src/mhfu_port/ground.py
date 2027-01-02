# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a big monster walks straight in an area: no wall in the line, by the game's own test for
the stops of a way out (`HitManager::GetWallHitLine`), and no climb its own ways do not have.

    ground = Ground.for_area(game, 96, places)
    ground.walks(places, stops)[2, 0]       # from places[2] to stops[0]
"""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
from mhfu.files import Extracted
from mhfu.stage import WALL_CHUNK, Floor

__all__ = ["Ground", "Vector"]

Vector = tuple[float, float, float]

LINE_UP = (0.0, 100.0, 0.0)
"""How high the line lies: ten times what the game's scripts give `call_spot`."""
PASSES = 0x8092
"""A big monster passes a wall with one of these bits (ENTITY +0x27C)."""
CLIMB = 0.3
"""The steepest climb; that of the game's own ways out is 0.26, down they go by 0.82."""
STANDS = 100.0
"""How far off the floor a place on it may be."""
EDGE = 1.0


@dataclass(frozen=True)
class Ground:
    """An area's walls and the places in it a monster may stand at."""

    places: tuple[Vector, ...]
    corners: np.ndarray
    normals: np.ndarray
    offsets: np.ndarray

    @classmethod
    def for_area(cls, game: Extracted, area: int, places: Iterable[Vector]) -> Ground:
        """`area`'s, with those of `places` that are on its floor."""
        floor = Floor.from_file(game, area)
        walls = [
            wall
            for wall in Floor.from_file(game, area, WALL_CHUNK).triangles()
            if not wall.exclude & PASSES
        ]
        return cls(
            tuple(
                place
                for place in dict.fromkeys(places)
                if (height := floor.height(place[0], place[2], near=place[1])) is not None
                and abs(height - place[1]) <= STANDS
            ),
            np.array([wall.corners for wall in walls]).reshape(-1, 3, 3),
            np.array([wall.normal for wall in walls]).reshape(-1, 3),
            np.array([wall.plane_offset for wall in walls]),
        )

    def sees(self, starts: Sequence[Vector], ends: Sequence[Vector]) -> np.ndarray:
        """Whether no wall is between each of `starts` and each of `ends`, a row a start."""
        begin = np.array(starts).reshape(-1, 3)
        rows = [~self._walled(begin + LINE_UP, np.array(end) - begin) for end in ends]
        seen: np.ndarray = np.array(rows).reshape(-1, len(begin)).T
        return seen

    def walks(self, starts: Sequence[Vector], ends: Sequence[Vector]) -> np.ndarray:
        """Whether each of `starts` walks straight to each of `ends`, a row a start."""
        way = np.array(ends).reshape(1, -1, 3) - np.array(starts).reshape(-1, 1, 3)
        rises: np.ndarray = way[..., 1] - CLIMB * np.hypot(way[..., 0], way[..., 2])
        return self.sees(starts, ends) & (rises <= 0)

    def _walled(self, begin: np.ndarray, way: np.ndarray) -> np.ndarray:
        """Whether a wall is in each line from `begin` on by `way`."""
        before = begin @ self.normals.T + self.offsets
        along = way @ self.normals.T
        crosses = before * (before + along) < 0
        share = np.divide(-before, along, out=np.zeros_like(before), where=crosses)
        hits = begin[:, None] + way[:, None] * share[..., None]
        sides = [
            np.einsum(
                "lwi,wi->lw",
                np.cross(np.roll(self.corners, -1, 1)[:, side] - first, hits - first),
                self.normals,
            )
            for side, first in enumerate(self.corners.transpose(1, 0, 2))
        ]
        inside = (np.min(sides, axis=0) >= -EDGE) | (np.max(sides, axis=0) <= EDGE)
        walled: np.ndarray = (crosses & inside).any(axis=1)
        return walled

    def route(self, end: Vector, places: Sequence[Vector]) -> dict[int, list[int]]:
        """The shortest walk to `end` from each of `places` that has one, from place to place: their
        indices, the nearest to `end` first."""
        nodes = [*places, end]
        joined = self.walks(nodes, nodes)
        spans = np.linalg.norm(np.array(nodes)[:, None] - np.array(nodes)[None], axis=2)
        found: dict[int, list[int]] = {}
        todo: list[tuple[float, int, list[int]]] = [(0.0, len(places), [])]
        while todo:
            walked, here, route = heapq.heappop(todo)
            if here in found:
                continue
            found[here] = route
            for start in np.flatnonzero(joined[:, here]).tolist():
                if start not in found:
                    heapq.heappush(todo, (walked + spans[start, here], start, [*route, start]))
        del found[len(places)]
        return found
