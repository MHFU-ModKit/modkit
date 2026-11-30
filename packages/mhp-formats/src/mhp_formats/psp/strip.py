# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Greedy stripifier that hands out strips of a requested length.

A mesh edited into an existing display list has to fit the PRIMs already there, each drawing a
fixed count, so the caller asks for "a strip of at most N vertices" (or N loose triangles for a
list) rather than for the stripifier's own decomposition.
"""

from collections.abc import Iterable

__all__ = ["Stripper"]

Triangle = tuple[int, int, int]


class Stripper:
    """Hands out each triangle once, in strips or loose, wound as `ge.triangles` reads them."""

    def __init__(self, triangles: Iterable[Triangle]) -> None:
        self._tris = list(triangles)
        self._alive = [True] * len(self._tris)
        self._left = len(self._tris)
        self._next = 0
        self._by_edge: dict[tuple[int, int], list[int]] = {}
        for tri_index, (first, second, third) in enumerate(self._tris):
            if (
                len({first, second, third}) == 3
            ):  # a degenerate one only ever starts a strip, drawn as given
                for edge in ((first, second), (second, third), (third, first)):
                    self._by_edge.setdefault(edge, []).append(tri_index)

    def __len__(self) -> int:
        """Triangles not handed out yet."""
        return self._left

    def strip(self, max_vertices: int, face_order: int = 0) -> list[int]:
        """A strip of at most `max_vertices` indices, `[]` when none is left or it is under 3.

        The first triangle starts in whichever of its rotations has a neighbour to go on to,
        so a quad given as (a, b, c), (a, c, d) still makes one strip; winding is kept."""
        if max_vertices < 3 or not self._left:
            return []
        first, second, third = self._tris[self._take(self._first())]
        rotations = [
            [y, x, z] if face_order & 1 else [x, y, z] for x, y, z in _turns(first, second, third)
        ]
        out = next(
            (
                rotation
                for rotation in rotations
                if self._follow(rotation, 1, face_order) is not None
            ),
            rotations[0],
        )
        step = 1
        while len(out) < max_vertices:
            nxt = self._follow(out, step, face_order)
            if nxt is None:
                break
            out.append(self._third(self._take(nxt), out[-2], out[-1]))
            step += 1
        return out

    def _follow(self, out: list[int], step: int, face_order: int) -> int | None:
        """A live triangle that can be triangle `step` of the strip `out`."""
        edge_start, edge_end = out[-2], out[-1]
        # triangle k of a strip is (p, q, x), or (q, p, x) when its winding flips
        edge = (edge_end, edge_start) if (step + face_order) & 1 else (edge_start, edge_end)
        return next(
            (tri_index for tri_index in self._by_edge.get(edge, ()) if self._alive[tri_index]), None
        )

    def loose(self, count: int, face_order: int = 0) -> list[Triangle]:
        """Up to `count` triangles for a triangle-list PRIM."""
        out: list[Triangle] = []
        while self._left and len(out) < count:
            first, second, third = self._tris[self._take(self._first())]
            out.append((second, first, third) if face_order & 1 else (first, second, third))
        return out

    def _first(self) -> int:
        while not self._alive[self._next]:
            self._next += 1
        return self._next

    def _take(self, tri_index: int) -> int:
        self._alive[tri_index] = False
        self._left -= 1
        return tri_index

    def _third(self, tri_index: int, edge_start: int, edge_end: int) -> int:
        return next(x for x in self._tris[tri_index] if x != edge_start and x != edge_end)


def _turns(first: int, second: int, third: int) -> list[Triangle]:
    """The three rotations of a triangle, the given one first: all wound alike."""
    return [(first, second, third), (second, third, first), (third, first, second)]
