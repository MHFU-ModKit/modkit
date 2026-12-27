# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Everything drawn that is not the section's mesh: the collision by class, and the geometry
of the lattice, exits, arrivals and overlay spheres.

Colours read against snow and jungle alike: saturated, never terrain green or brown for the
classes that matter (climbable is gold).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import moderngl
import numpy as np
from mhfu_map_edit.scene import (
    CLASSES,
    CLIMB,
    FLOOR,
    SINK,
    WADE,
    WALL,
    Array,
    CollisionChunk,
    ExitRecord,
    MapScene,
    Sphere,
)

from mhfu_studio.shell.camera import Mat, gl_bytes
from mhfu_studio.shell.lines import Geometry, Lines, circle_geometry, tinted
from mhfu_studio.shell.shaders import line_program, uniform

Pair = tuple[int, int]
RGBA = tuple[float, float, float, float]

CLASS_COLORS: dict[str, tuple[float, float, float]] = {
    FLOOR: (0.25, 0.80, 0.45),
    WALL: (0.90, 0.35, 0.30),
    CLIMB: (1.00, 0.82, 0.10),
    SINK: (0.30, 0.50, 0.95),
    WADE: (0.30, 0.85, 0.90),
}
EXIT_COLOR: RGBA = (1.00, 0.55, 0.15, 1.0)
ARRIVAL_COLOR: RGBA = (0.35, 0.95, 0.55, 1.0)
SPHERE_COLOR: RGBA = (0.80, 0.45, 0.95, 1.0)
LATTICE_COLOR: RGBA = (0.55, 0.58, 0.66, 0.35)
LATTICE_MAJOR: RGBA = (0.70, 0.72, 0.80, 0.55)
OUTLINE: RGBA = (1.0, 1.0, 1.0, 1.0)
SELECTED_LIFT = 0.25
"""How much brighter a picked triangle's fill is than its class colour."""
DEPTH_BIAS = (-1.0, -2.0)
"""Pulls the overlay toward the eye, so the drawn floor does not z-fight a collision floor."""


class CollisionOverlay:
    """The `HITS` chunks as translucent triangles and edges, coloured by class."""

    def __init__(self, ctx: moderngl.Context, scene: MapScene) -> None:
        self.ctx = ctx
        self.scene = scene
        self.prog = line_program(ctx)
        self.fill_alpha = 0.28
        self.edge_alpha = 0.55
        self.show_chunk = {chunk.index: True for chunk in scene.collision}
        self.show_class = dict.fromkeys(CLASSES, True)
        self.selected: set[Pair] = set()
        self.hovered: Pair | None = None
        self._fill: dict[int, tuple[moderngl.Buffer, moderngl.VertexArray, int]] = {}
        self._edges: dict[int, Lines] = {}
        self._outline = Lines(ctx)
        self._colours: dict[int, Array] = {}
        self.rebuild()

    def rebuild(self) -> None:
        """Every chunk from the scene again: at load, and after the collision was re-derived."""
        self._release()
        for chunk in self.scene.collision:
            if not chunk.triangle_count:
                continue
            col = np.zeros((chunk.triangle_count, 4), np.float32)
            for kind in CLASSES:
                col[chunk.klass == kind, :3] = CLASS_COLORS[kind]
            col[:, 3] = 1.0
            self._colours[chunk.index] = col
            vbo = self.ctx.buffer(reserve=chunk.triangle_count * 3 * 7 * 4, dynamic=True)
            vao = self.ctx.vertex_array(self.prog, [(vbo, "3f 4f", "in_pos", "in_color")])
            self._fill[chunk.index] = (vbo, vao, chunk.triangle_count * 3)
            self._edges[chunk.index] = Lines(self.ctx)
            self._refresh(chunk.index)
        self._refresh_outline()

    def key(self) -> list[tuple[str, RGBA]]:
        """The classes drawn now, each with its colour, for the view's legend."""
        drawn = [chunk for chunk in self.scene.collision if self.show_chunk.get(chunk.index, True)]
        return [
            (kind, (*CLASS_COLORS[kind], 1.0))
            for kind in CLASSES
            if self.show_class.get(kind, True)
            and any(np.any(chunk.alive & (chunk.klass == kind)) for chunk in drawn)
        ]

    def _refresh(self, chunk: int) -> None:
        """Colour and alpha per triangle (class toggles, deleted ones, selection, hover) and
        the positions (a preview moves them)."""
        collision_chunk = self.scene.chunk(chunk)
        if len(self._colours.get(chunk, ())) != collision_chunk.triangle_count:
            self.rebuild()
            return
        col = self._colours[chunk].copy()
        visible = np.isin(
            collision_chunk.klass, [kind for kind in CLASSES if self.show_class.get(kind, True)]
        )
        col[~(visible & collision_chunk.alive), 3] = 0.0
        for chunk_index, tri_index in self.selected:
            if chunk_index == chunk and 0 <= tri_index < collision_chunk.triangle_count:
                col[tri_index, :3] = np.minimum(col[tri_index, :3] + SELECTED_LIFT, 1.0)
        if self.hovered is not None and self.hovered[0] == chunk:
            tri_index = self.hovered[1]
            if 0 <= tri_index < collision_chunk.triangle_count:
                col[tri_index, :3] = np.minimum(col[tri_index, :3] + 0.45, 1.0)
        pos = collision_chunk.verts.reshape(-1, 3).astype("f4")
        self._fill[chunk][0].write(
            np.concatenate([pos, np.repeat(col, 3, axis=0)], 1).astype("f4").tobytes()
        )
        self._edges[chunk].set(tri_edges(collision_chunk.verts), np.repeat(col, 6, axis=0))

    def _refresh_outline(self) -> None:
        """The picked triangles' edges, white over their class colour."""
        verts = [
            self.scene.chunk(chunk_index).verts[tri_index]
            for chunk_index, tri_index in sorted(self.selected)
            if chunk_index in self._fill
            and 0 <= tri_index < self.scene.chunk(chunk_index).triangle_count
        ]
        edges = tri_edges(np.array(verts, "f4")) if verts else np.zeros((0, 3), "f4")
        self._outline.set(edges, OUTLINE)

    def refresh_all(self) -> None:
        for chunk in list(self._fill):
            self._refresh(chunk)
        self._refresh_outline()

    def set_class(self, klass: str, enabled: bool) -> None:
        if self.show_class.get(klass) != enabled:
            self.show_class[klass] = enabled
            self.refresh_all()

    def select(self, tris: Iterable[Pair] | None) -> None:
        new = {(int(chunk_index), int(tri_index)) for chunk_index, tri_index in tris or ()}
        if new != self.selected:
            touched = {chunk_index for chunk_index, _ in self.selected | new}
            self.selected = new
            for chunk_index in touched & set(self._fill):
                self._refresh(chunk_index)
            self._refresh_outline()

    def hover(self, pair: Pair | None) -> None:
        if pair != self.hovered:
            old, self.hovered = self.hovered, pair
            for chunk_index in {x[0] for x in (old, pair) if x is not None} & set(self._fill):
                self._refresh(chunk_index)

    def render(self, mvp: Mat, *, fill: bool = True, edges: bool = True) -> None:
        ctx = self.ctx
        uniform(self.prog, "u_mvp").write(gl_bytes(mvp))
        ctx.polygon_offset = DEPTH_BIAS
        try:
            for chunk, (_, vao, vertex_count) in self._fill.items():
                if not self.show_chunk.get(chunk, True):
                    continue
                if fill:
                    uniform(self.prog, "u_alpha").value = float(self.fill_alpha)
                    vao.render(mode=ctx.TRIANGLES, vertices=vertex_count)
                if edges:
                    chunk_edges = self._edges[chunk]
                    chunk_edges.alpha = self.edge_alpha
                    chunk_edges.render(mvp)
        finally:
            ctx.polygon_offset = (0.0, 0.0)

    def render_outline(self, mvp: Mat) -> None:
        """The picked triangles' edges, for a pass of its own over everything."""
        self._outline.render(mvp)

    def _release(self) -> None:
        for vbo, vao, _ in self._fill.values():
            vao.release()
            vbo.release()
        for edges in self._edges.values():
            edges.release()
        self._fill, self._edges, self._colours = {}, {}, {}

    def release(self) -> None:
        self._release()
        self._outline.release()


def tri_edges(verts: Array) -> Array:
    triangles = np.asarray(verts, "f4").reshape(-1, 3, 3)
    out: Array = np.stack(
        [
            triangles[:, 0],
            triangles[:, 1],
            triangles[:, 1],
            triangles[:, 2],
            triangles[:, 2],
            triangles[:, 0],
        ],
        1,
    ).reshape(-1, 3)
    return out


def lattice_geometry(chunk: CollisionChunk, y: float = 0.0, major: int = 5) -> Geometry:
    """The broadphase grid on the plane `y`, every `major`th line brighter."""
    (cells_x, cells_z), (cell_x, cell_z), (origin_x, origin_z) = (
        chunk.grid,
        chunk.cell,
        chunk.origin,
    )
    pos: list[tuple[float, float, float]] = []
    col: list[RGBA] = []
    for column in range(cells_x + 1):
        x = origin_x + column * cell_x
        pos += [(x, y, origin_z), (x, y, origin_z + cells_z * cell_z)]
        col += [LATTICE_MAJOR if column % major == 0 else LATTICE_COLOR] * 2
    for row in range(cells_z + 1):
        z = origin_z + row * cell_z
        pos += [(origin_x, y, z), (origin_x + cells_x * cell_x, y, z)]
        col += [LATTICE_MAJOR if row % major == 0 else LATTICE_COLOR] * 2
    return np.array(pos, "f4").reshape(-1, 3), np.array(col, "f4").reshape(-1, 4)


def exit_geometry(stage_exit: ExitRecord, color: RGBA = EXIT_COLOR) -> Geometry:
    """The trigger cylinder: two rings, four uprights, a cross on the floor."""
    center_x, center_y, center_z = stage_exit.exit.trigger
    radius, height = stage_exit.exit.radius, stage_exit.exit.height
    parts = [
        circle_geometry((center_x, center_y, center_z), radius),
        circle_geometry((center_x, center_y + height, center_z), radius),
    ]
    for angle in (0, 90, 180, 270):
        x, z = (
            center_x + radius * math.cos(math.radians(angle)),
            center_z + radius * math.sin(math.radians(angle)),
        )
        parts.append(np.array([(x, center_y, z), (x, center_y + height, z)], "f4"))
    cross = [
        (center_x - radius, center_y, center_z),
        (center_x + radius, center_y, center_z),
        (center_x, center_y, center_z - radius),
        (center_x, center_y, center_z + radius),
    ]
    parts.append(np.array(cross, "f4"))
    return tinted(np.concatenate(parts), color)


def sphere_geometry(sphere: Sphere, color: RGBA = SPHERE_COLOR) -> Geometry:
    """Three great circles."""
    return tinted(
        np.concatenate([circle_geometry(sphere.pos, sphere.radius, axis=axis) for axis in "xyz"]),
        color,
    )


def arrival_geometry(
    dest: Sequence[float], yaw_deg: float, color: RGBA = ARRIVAL_COLOR, size: float = 250.0
) -> Geometry:
    """Where the hunter lands and which way he faces: a ring, a pole, an arrow."""
    x, y, z = dest
    yaw_radians = math.radians(yaw_deg)
    forward_x, forward_z = math.sin(yaw_radians), math.cos(yaw_radians)
    right_x, right_z = math.cos(yaw_radians), -math.sin(yaw_radians)
    tip = (x + forward_x * size * 1.6, y + 20, z + forward_z * size * 1.6)
    back = (x + forward_x * size * 1.1, y + 20, z + forward_z * size * 1.1)
    wing = size * 0.3
    arrow = [
        (x, y + 20, z),
        tip,
        tip,
        (back[0] + right_x * wing, back[1], back[2] + right_z * wing),
        tip,
        (back[0] - right_x * wing, back[1], back[2] - right_z * wing),
    ]
    parts = [
        circle_geometry((x, y + 20, z), size * 0.6),
        np.array([(x, y, z), (x, y + size * 0.8, z)], "f4"),
        np.array(arrow, "f4"),
    ]
    return tinted(np.concatenate(parts), color)
