# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The collision half of an edit list, as a plan: triangles rewritten in place, triangles added,
and the cell lists that change.

The engine reads `HITS` out of the resident PAC on every query, through pointers the loader
fixed up, so the plan needs no room in the chunk: a moved triangle keeps its record, an added
one and every changed cell list go anywhere in RAM, and one grid word per cell links them in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from mhfu import addresses
from mhfu.findings import Finding, Level
from mhfu.stage import CLIMB_CLASS, CLIMB_MAX_UP, climb_ids
from mhp_formats import Vec3
from mhp_formats.fu.stage import Collision, Hits, Tri, TriFlags, cells_for_tri

from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.mesh import select, transform_matrix
from mhfu_map_edit.obj import read_obj

__all__ = [
    "CLIMB_MATERIALS",
    "FLOOR",
    "Plan",
    "Ref",
    "box_tris",
    "flags_of",
    "plan",
    "serialise",
]

LIST_CAP = 124
"""The longest cell list retail ships; whether the engine minds a longer one is unknown."""
CLIMB_MATERIALS = (9, 10)
"""What the shipped climbable walls wear, rock and vines: how they sound, not what climbs."""
SURFACES = addresses.STAGE_PARAMS.WALL_CLASSES.count or 0
"""Surface ids that have a wall class."""
FLOOR = 1
"""The chunk an added triangle goes to when it faces up (|n.y| > 0.5); walls go to 0."""


class Ref(NamedTuple):
    """A cell-list entry: shipped triangle `number` of the chunk, or the plan's `added[number]`."""

    added: bool
    number: int


@dataclass
class Plan:
    """`cells` holds every changed list whole, per chunk; triangles past a chunk's shipped
    count are numbered in the order the list added them."""

    stage: int
    shipped: Collision
    moved: list[tuple[int, int, Tri]] = field(default_factory=list)
    added: list[tuple[int, Tri]] = field(default_factory=list)
    deleted: list[tuple[int, int]] = field(default_factory=list)
    cells: dict[int, dict[int, list[Ref]]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    shipped_classes: tuple[int, ...] = ()
    """The stage overlay's wall class per surface id."""
    wall_classes: dict[int, int] = field(default_factory=dict)
    """Surface id -> the wall class the overlay has to hold for the plan's climbable walls."""

    @property
    def chunks(self) -> list[Hits]:
        return self.shipped.chunks

    @property
    def empty(self) -> bool:
        return not (self.moved or self.added or any(self.cells.values()))

    @property
    def climb_ids(self) -> tuple[int, ...]:
        """The surface ids that climb once the plan is in."""
        shipped = self.shipped_classes or (0,) * SURFACES
        return climb_ids(
            self.wall_classes.get(surface, word) for surface, word in enumerate(shipped)
        )

    def collision(self) -> Collision:
        """The edited collision as a file: added triangles appended, deleted ones unlisted."""
        chunks = []
        for chunk_index, hits in enumerate(self.chunks):
            tris = list(hits.tris)
            for chunk_number, tri_index, tri in self.moved:
                if chunk_number == chunk_index:
                    tris[tri_index] = tri
            address_of: dict[int, int] = {}
            for added_index, (chunk_number, tri) in enumerate(self.added):
                if chunk_number == chunk_index:
                    address_of[added_index] = len(tris)
                    tris.append(tri)
            cells = [list(run) for run in hits.cells]
            for cell, refs in self.cells.get(chunk_index, {}).items():
                cells[cell] = [address_of[ref.number] if ref.added else ref.number for ref in refs]
            chunks.append(replace(hits, cells=cells, tris=tris))
        return replace(self.shipped, chunks=chunks)


def box_tris(
    min_corner: Sequence[float],
    max_corner: Sequence[float],
    flags: TriFlags | None = None,
    inflate: float = 0.0,
) -> list[Tri]:
    """A closed box as 12 triangles wound outward; a flat box leaves its zero-area faces out."""
    low = [min_corner[axis] - inflate for axis in range(3)]
    high = [max_corner[axis] + inflate for axis in range(3)]
    corners = [
        (x, y, z)
        for y in (low[1], high[1])
        for x, z in ((low[0], low[2]), (high[0], low[2]), (high[0], high[2]), (low[0], high[2]))
    ]
    quads = ((4, 5, 6, 7), (1, 0, 3, 2), (0, 1, 5, 4), (2, 3, 7, 6), (3, 0, 4, 7), (1, 2, 6, 5))
    centre = np.add(low, high) / 2.0
    out = []
    for first, second, third, fourth in quads:
        for first_index, second_index, axis in ((first, second, third), (first, third, fourth)):
            try:
                tri = Tri.from_verts(
                    corners[first_index], corners[second_index], corners[axis], flags
                )
            except ValueError:
                continue
            mid = (np.add(np.add(corners[first_index], corners[second_index]), corners[axis])) / 3.0
            if float(np.dot(mid - centre, tri.normal)) < 0:
                tri = Tri.from_verts(
                    corners[first_index], corners[axis], corners[second_index], flags
                )
            out.append(tri)
    return out


def flags_of(operation: stage_ops.EditOperation, base: TriFlags | None = None) -> TriFlags:
    """An op's `flags` over `base`: the fields it names change, the others stay. `climb` takes
    the stage to resolve (`_Planner.flags`)."""
    flag_values = operation.get("flags", {})
    if isinstance(flag_values, int):
        return TriFlags.from_word(flag_values)
    base = base or TriFlags()
    return TriFlags(
        flag_values.get("surface", base.surface_id),
        flag_values.get("material", base.material),
        flag_values.get("exclude", base.exclude),
    )


def plan(
    stage: StageFile, ops: Sequence[stage_ops.EditOperation], base_dir: Path, pad: float = 0.0
) -> Plan:
    """What the list does to the stage's collision, op by op; later ops see earlier ones."""
    return _Planner(stage, base_dir, pad).run(ops)


def _corners_inside(verts: np.ndarray, kind: str, vol: Sequence[float]) -> np.ndarray:
    """Per triangle of `verts` (n, 3, 3), how many corners lie in the sphere or box."""
    x, y, z = verts[..., 0], verts[..., 1], verts[..., 2]
    if kind == "sphere":
        center_x, center_y, center_z, radius = vol
        inside = (x - center_x) ** 2 + (y - center_y) ** 2 + (z - center_z) ** 2 <= radius * radius
    else:
        min_x, min_y, min_z, max_x, max_y, max_z = vol
        inside = (
            (min_x <= x) & (x <= max_x) & (min_y <= y) & (y <= max_y) & (min_z <= z) & (z <= max_z)
        )
    counts: np.ndarray = inside.sum(axis=1)
    return counts


def _volume(operation: stage_ops.EditOperation) -> tuple[str, Sequence[float]] | None:
    """The collision selection: the op's `collision` sphere or box, else its own."""
    for source in (operation.get("collision") or {}, operation):
        for kind in ("sphere", "box"):
            if kind in source:
                return kind, source[kind]
    return None


def _coords(tris: Sequence[Tri]) -> np.ndarray:
    return np.asarray(
        [(tri.first_vertex, tri.second_vertex, tri.third_vertex) for tri in tris], np.float64
    ).reshape(-1, 3, 3)


def _bbox(points: Any) -> tuple[list[float], list[float]] | None:
    if not len(points):
        return None
    points_array = np.asarray(points, np.float64)
    return points_array.min(axis=0).tolist(), points_array.max(axis=0).tolist()


class _Planner:
    def __init__(self, stage: StageFile, base_dir: Path, pad: float) -> None:
        self.stage, self.base_dir, self.pad = stage, base_dir, pad
        self.out = Plan(
            stage.number,
            stage.stage.collision or Collision(),
            shipped_classes=stage.wall_classes,
        )
        self.chunks = self.out.chunks
        self.shipped = [len(chunk.tris) for chunk in self.chunks]
        self.live: dict[tuple[int, int], Tri] = {
            (chunk_index, tri_index): tri
            for chunk_index, chunk in enumerate(self.chunks)
            for tri_index, tri in enumerate(chunk.tris)
        }
        self.owner: list[dict[int, set[int]]] = []
        for chunk in self.chunks:
            owner: dict[int, set[int]] = {}
            for cell, run in enumerate(chunk.cells):
                for tri_index in run:
                    owner.setdefault(tri_index, set()).add(cell)
            self.owner.append(owner)
        self.added_at: dict[tuple[int, int], int] = {}
        self.coords = [_coords(chunk.tris) for chunk in self.chunks]
        """Per chunk, the corners of every triangle as it is now, row = triangle number."""
        self.dead = [np.zeros(len(chunk.tris), bool) for chunk in self.chunks]
        self.operation_index = 0

    def run(self, ops: Sequence[stage_ops.EditOperation]) -> Plan:
        for index, operation in enumerate(ops):
            self.operation_index = index
            if not stage_ops.touches_collision(operation):
                continue
            if not self.chunks:
                self.say("error", "no-collision", f"{self.stage.label} has no collision")
                break
            kind = operation["op"]
            if why := stage_ops.malformed(operation):
                self.say("error", "refused", f"{kind}: {why}")
                continue
            try:
                if kind == "collision":
                    self.collision(operation)
                elif kind == "move":
                    self.move(operation)
                elif kind == "transform":
                    self.transform(operation)
                elif kind in ("pack", "sculpt", "replace"):
                    self.from_obj(operation)
                elif kind == "clear":
                    self.clear(operation)
            except (ValueError, OSError) as error:
                self.say("error", "refused", f"{kind}: {error}")
        long = [
            (chunk_index, cell, len(ref))
            for chunk_index, cells in self.out.cells.items()
            for cell, ref in cells.items()
            if len(ref) > LIST_CAP
        ]
        if long:
            self.say(
                "warning",
                "long-cell-list",
                f"{len(long)} cell lists pass the retail {LIST_CAP} entries: {long[:4]}",
            )
        return self.out

    def say(self, level: Level, code: str, message: str) -> None:
        where, target = (
            stage_ops.place(self.stage.label, self.operation_index),
            (self.stage.number, self.operation_index),
        )
        self.out.findings.append(Finding(level, code, message, where, target))

    def log(self, line: str) -> None:
        self.out.log.append(f"{stage_ops.place(self.stage.label, self.operation_index)}: {line}")

    # flags

    def flags(self, operation: stage_ops.EditOperation, base: TriFlags | None = None) -> TriFlags:
        """`flags_of` with `climb` made the surface id that climbs (true) or 0 (false)."""
        flags = flags_of(operation, base)
        named = operation.get("flags")
        climb = named.get("climb") if isinstance(named, Mapping) else None
        if climb:
            return replace(flags, surface_id=self.climb_surface())
        if climb is not None and flags.surface_id in self.out.climb_ids:
            return replace(flags, surface_id=0)
        return flags

    def climb_surface(self) -> int:
        """The surface id a climbable wall gets: one that climbs already, else the first no
        near-vertical triangle of the file wears, whose wall class the plan then sets."""
        if self.out.climb_ids:
            return self.out.climb_ids[0]
        worn = {
            tri.flags.surface_id
            for chunk in self.chunks
            for tri in chunk.tris
            if abs(tri.normal[1]) < CLIMB_MAX_UP
        }
        shipped = self.out.shipped_classes or (0,) * SURFACES
        for surface, word in enumerate(shipped):
            if surface and not word and surface not in worn:
                self.out.wall_classes[surface] = CLIMB_CLASS
                return surface
        raise ValueError(f"{self.stage.label} has no surface id left for a climbable wall")

    def only_sounds_climbable(self, operation: stage_ops.EditOperation, tri: Tri) -> bool:
        """The op gives a wall a climbing material and nothing that lets the hunter climb it."""
        named = operation.get("flags")
        return (
            isinstance(named, Mapping)
            and named.get("material") in CLIMB_MATERIALS
            and abs(tri.normal[1]) < CLIMB_MAX_UP
            and tri.flags.surface_id not in self.out.climb_ids
        )

    # cell bookkeeping

    def cell(self, chunk_index: int, cell: int) -> list[Ref]:
        cells = self.out.cells.setdefault(chunk_index, {})
        if cell not in cells:
            cells[cell] = [
                Ref(False, tri_index) for tri_index in self.chunks[chunk_index].cells[cell]
            ]
        return cells[cell]

    def ref(self, chunk_index: int, tri_index: int) -> Ref:
        return (
            Ref(True, self.added_at[(chunk_index, tri_index)])
            if tri_index >= self.shipped[chunk_index]
            else Ref(False, tri_index)
        )

    def cells_of(self, chunk_index: int, tri_index: int) -> set[int]:
        """Where the triangle is listed now."""
        ref = self.ref(chunk_index, tri_index)
        changed = self.out.cells.get(chunk_index, {})
        now = {cell for cell, refs in changed.items() if ref in refs}
        if not ref.added:
            now |= {
                cell for cell in self.owner[chunk_index].get(tri_index, ()) if cell not in changed
            }
        return now

    def overlap(self, chunk_index: int, tri: Tri) -> set[int]:
        chunk = self.chunks[chunk_index]
        return set(cells_for_tri(tri, chunk.grid, chunk.cell, chunk.origin, self.pad))

    def relink(self, chunk_index: int, tri_index: int, now: set[int]) -> None:
        ref, was = self.ref(chunk_index, tri_index), self.cells_of(chunk_index, tri_index)
        for cell in was - now:
            self.cell(chunk_index, cell).remove(ref)
        for cell in sorted(now - was):
            self.cell(chunk_index, cell).append(ref)

    def sort(self, operation: stage_ops.EditOperation, tri: Tri) -> int:
        chunk_index = operation.get("chunk")
        if chunk_index is None:
            chunk_index = FLOOR if abs(tri.normal[1]) > 0.5 else 0
        return chunk_index if 0 <= chunk_index < len(self.chunks) else 0

    def add(self, chunk_index: int, tri: Tri) -> int:
        added_index = len(self.out.added)
        tri_index = self.shipped[chunk_index] + sum(
            added_chunk == chunk_index for added_chunk, _ in self.out.added
        )
        self.out.added.append((chunk_index, tri))
        self.added_at[(chunk_index, tri_index)] = added_index
        self.live[(chunk_index, tri_index)] = tri
        self.coords[chunk_index] = np.concatenate([self.coords[chunk_index], _coords([tri])])
        self.dead[chunk_index] = np.append(self.dead[chunk_index], False)
        for cell in sorted(self.overlap(chunk_index, tri)):
            self.cell(chunk_index, cell).append(Ref(True, added_index))
        return tri_index

    def set(self, chunk_index: int, tri_index: int, tri: Tri) -> None:
        self.live[(chunk_index, tri_index)] = tri
        self.coords[chunk_index][tri_index] = (
            tri.first_vertex,
            tri.second_vertex,
            tri.third_vertex,
        )
        if tri_index >= self.shipped[chunk_index]:
            self.out.added[self.added_at[(chunk_index, tri_index)]] = (chunk_index, tri)
        else:
            self.out.moved = [
                moved
                for moved in self.out.moved
                if (moved[0], moved[1]) != (chunk_index, tri_index)
            ]
            self.out.moved.append((chunk_index, tri_index, tri))
        self.relink(chunk_index, tri_index, self.overlap(chunk_index, tri))

    def unlink(self, chunk_index: int, tri_index: int) -> None:
        self.relink(chunk_index, tri_index, set())
        self.out.deleted.append((chunk_index, tri_index))
        self.dead[chunk_index][tri_index] = True

    def within(
        self, operation: stage_ops.EditOperation, kind: str, vol: Sequence[float]
    ) -> tuple[list[tuple[int, int, Tri]], int]:
        """The live triangles of the chunks the op names (all when it names none) wholly inside
        the volume, in the order the list knows them, and how many it cuts."""
        which = (operation.get("collision") or {}).get("chunks", operation.get("chunks"))
        whole: list[tuple[int, int]] = []
        cut = 0
        for chunk_index, verts in enumerate(self.coords):
            if which is not None and chunk_index not in which:
                continue
            inside_count = _corners_inside(verts, kind, vol)
            live = ~self.dead[chunk_index]
            cut += int((live & (inside_count > 0) & (inside_count < 3)).sum())
            whole += [
                (chunk_index, int(tri_index))
                for tri_index in np.flatnonzero(live & (inside_count == 3))
            ]
        whole.sort(key=self.order)
        return [
            (chunk_index, tri_index, self.live[(chunk_index, tri_index)])
            for chunk_index, tri_index in whole
        ], cut

    def order(self, key: tuple[int, int]) -> tuple[int, int, int]:
        """Shipped triangles chunk by chunk, then added ones as they were added."""
        chunk_index, tri_index = key
        return (
            (1, self.added_at[key], 0)
            if tri_index >= self.shipped[chunk_index]
            else (0, chunk_index, tri_index)
        )

    def add_box(
        self, operation: stage_ops.EditOperation, low: Sequence[float], high: Sequence[float]
    ) -> None:
        for tri in box_tris(low, high, self.flags(operation), operation.get("inflate", 0.0)):
            self.add(self.sort(operation, tri), tri)
        size = " x ".join(f"{high[axis] - low[axis]:.0f}" for axis in range(3))
        self.log(f"collision box {size}")

    # the ops

    def collision(self, operation: stage_ops.EditOperation) -> None:
        set_count = deleted_count = added_count = 0
        if "solid_box" in operation:
            box = operation["solid_box"]
            self.add_box(operation, box[:3], box[3:])
            added_count += 12
        mute = False
        for corners in operation.get("add", []):
            tri = self._tri(corners, self.flags(operation))
            if tri is not None:
                self.add(self.sort(operation, tri), tri)
                added_count += 1
                mute = mute or self.only_sounds_climbable(operation, tri)
        chunk_index = operation.get("chunk", FLOOR)
        for triangle in ([operation["tri"]] if "tri" in operation else []) + list(
            operation.get("tris", [])
        ):
            if chunk_index is None or (chunk_index, triangle) not in self.live:
                self.say("error", "no-triangle", f"chunk {chunk_index} has no triangle {triangle}")
                continue
            if operation.get("delete"):
                self.unlink(chunk_index, triangle)
                deleted_count += 1
                continue
            old = self.live[(chunk_index, triangle)]
            flags = self.flags(operation, old.flags)
            corners = operation.get("verts")
            # its own plane: a derived one rounds differently, which would count as a move
            tri = self._tri(corners, flags) if corners else replace(old, flags=flags)
            if tri is not None:
                self.set(chunk_index, triangle, tri)
                set_count += 1
                mute = mute or self.only_sounds_climbable(operation, tri)
        if mute:
            self.say(
                "warning",
                "climb-material",
                "material 9 or 10 is only how a wall sounds: mark it climbable to have it climbed",
            )
        self.log(f"collision {set_count} set, {deleted_count} deleted, {added_count} added")

    def _tri(self, corners: Any, flags: TriFlags) -> Tri | None:
        """A record over three corners (any 3 x 3 of numbers); None, said, when degenerate."""
        first_corner, second_corner, third_corner = (
            (float(corner[0]), float(corner[1]), float(corner[2])) for corner in corners
        )
        try:
            return Tri.from_verts(first_corner, second_corner, third_corner, flags)
        except ValueError as error:
            self.say("warning", "degenerate", str(error))
            return None

    def move(self, operation: stage_ops.EditOperation) -> None:
        vol = _volume(operation)
        if vol is None:
            return
        shift = np.asarray(operation["by"], np.float64)
        moved_count = 0
        whole, cut = self.within(operation, *vol)
        for chunk_index, tri_index, tri in whole:
            if new := self._tri(
                np.add([tri.first_vertex, tri.second_vertex, tri.third_vertex], shift), tri.flags
            ):
                self.set(chunk_index, tri_index, new)
                moved_count += 1
        if operation.get("solid"):
            box = _bbox(self.visual(operation))
            if box:
                self.add_box(
                    operation,
                    (np.asarray(box[0]) + shift).tolist(),
                    (np.asarray(box[1]) + shift).tolist(),
                )
        self.log(
            f"collision move {moved_count} triangles by {operation['by']}, {cut} straddling (left "
            "alone)"
        )

    def transform(self, operation: stage_ops.EditOperation) -> None:
        matrix = transform_matrix(operation)
        pts = self.visual(operation)
        box = _bbox(pts)
        if box is None:
            return
        margin = operation.get("margin", 2.0)
        vol = [*(bound - margin for bound in box[0]), *(bound + margin for bound in box[1])]
        moved_count = 0
        whole, cut = self.within(operation, "box", vol)
        for chunk_index, tri_index, tri in whole:
            new = self._tri(
                np.asarray([tri.first_vertex, tri.second_vertex, tri.third_vertex])
                @ matrix[:3, :3].T
                + matrix[:3, 3],
                tri.flags,
            )
            if new:
                self.set(chunk_index, tri_index, new)
                moved_count += 1
        if operation.get("solid"):
            self.add_box(
                operation, *_bbox(np.asarray(pts) @ matrix[:3, :3].T + matrix[:3, 3]) or ([], [])
            )
        self.log(f"collision transform {moved_count} triangles, {cut} straddling (left alone)")

    def visual(self, operation: stage_ops.EditOperation) -> list[Vec3]:
        """The shipped positions of the visible vertices the op selects."""
        group = operation.get("group")
        if group is None:
            return []
        positions = self.stage.positions(operation.get("sub", 0), group)
        return [positions[index] for index in select(operation, positions)]

    def from_obj(self, operation: stage_ops.EditOperation) -> None:
        name = operation.get("collision_obj") or operation["obj"]
        mesh = read_obj(self.base_dir / name)
        corners = mesh.corners()
        if operation["solid"] == "box":
            # the broadphase needs no silhouette; a box keeps the cell lists retail-short
            box = _bbox([point for triangle in corners for point in triangle])
            if box:
                self.add_box(operation, *box)
            return
        count = 0
        for triangle in corners:
            tri = self._tri(triangle, self.flags(operation))
            if tri is not None:
                self.add(self.sort(operation, tri), tri)
                count += 1
        self.log(f"collision +{count} triangles from {name}")

    def clear(self, operation: stage_ops.EditOperation) -> None:
        if not operation.get("solid"):
            return
        vol = _volume(operation)
        whole = self.within(operation, *vol)[0] if vol else []
        for chunk_index, tri_index, _ in whole:
            self.unlink(chunk_index, tri_index)
        self.log(f"collision clear {len(whole)} triangles unlinked")


def serialise(plan: Plan) -> dict[str, Any]:
    """The plan as JSON: what an exported map carries for a loader to apply."""

    def tri(triangle: Tri) -> dict[str, Any]:
        return {
            "flags": triangle.flags.word,
            "v0": list(triangle.first_vertex),
            "v1": list(triangle.second_vertex),
            "v2": list(triangle.third_vertex),
            "normal": list(triangle.normal),
            "plane_d": triangle.plane_offset,
        }

    return {
        "moved": [
            {"chunk": chunk_index, "tri": tri_index, "record": tri(moved_tri)}
            for chunk_index, tri_index, moved_tri in plan.moved
        ],
        "added": [
            {"chunk": chunk_index, "record": tri(added_tri)}
            for chunk_index, added_tri in plan.added
        ],
        "deleted": [
            {"chunk": chunk_index, "tri": tri_index} for chunk_index, tri_index in plan.deleted
        ],
        "cells": {
            str(chunk_index): {
                str(cell): [[int(ref.added), ref.number] for ref in refs]
                for cell, refs in cells.items()
            }
            for chunk_index, cells in plan.cells.items()
        },
        "wall_classes": {str(surface): word for surface, word in plan.wall_classes.items()},
    }
