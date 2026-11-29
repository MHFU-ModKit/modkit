# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Flat-coloured line and point batches, and the generic wire shapes that feed them."""

from __future__ import annotations

import math
from collections.abc import Sequence

import moderngl
import numpy as np
import numpy.typing as npt

from mhfu_studio.shell.camera import Bounds, Mat, gl_bytes
from mhfu_studio.shell.shaders import line_program, uniform

F32 = npt.NDArray[np.float32]
Geometry = tuple[F32, F32]
"""`(n, 3)` positions and `(n, 4)` RGBA colours."""

#: engine axis -> colour: X, Y up, Z
AXIS_COLORS = ((0.85, 0.28, 0.32), (0.42, 0.78, 0.36), (0.32, 0.52, 0.90))
BOX_COLOR = (0.55, 0.57, 0.62, 0.55)


class Lines:
    """A `GL_LINES` (or `GL_POINTS`) batch; `alpha` and `point_size` apply to the whole batch."""

    def __init__(self, ctx: moderngl.Context, mode: int | None = None) -> None:
        self.ctx = ctx
        self.prog = line_program(ctx)
        self.mode = ctx.LINES if mode is None else mode
        self.count = 0
        self.alpha = 1.0
        self.point_size = 1.0
        self._vbo: moderngl.Buffer | None = None
        self._vao: moderngl.VertexArray | None = None

    def set(self, positions: npt.ArrayLike, colors: npt.ArrayLike) -> None:
        """Uploads; `colors` is `(n, 4)` or one RGBA for all."""
        pos = np.ascontiguousarray(positions, dtype="f4").reshape(-1, 3)
        col = np.asarray(colors, dtype="f4")
        if col.ndim == 1:
            col = np.tile(col, (len(pos), 1))
        col = col.reshape(-1, 4)
        if len(col) != len(pos):
            raise ValueError(f"{len(pos)} positions but {len(col)} colours")
        data = np.concatenate([pos, col], axis=1).astype("f4")
        if self._vbo is None or self._vbo.size < data.nbytes:
            self.release()
            self._vbo = self.ctx.buffer(reserve=max(data.nbytes, 1), dynamic=True)
            self._vao = self.ctx.vertex_array(
                self.prog, [(self._vbo, "3f 4f", "in_pos", "in_color")]
            )
        if data.nbytes:
            self._vbo.write(data.tobytes())
        self.count = len(pos)

    def clear(self) -> None:
        self.count = 0

    def render(self, mvp: Mat) -> None:
        if not self.count or self._vao is None:
            return
        uniform(self.prog, "u_mvp").write(gl_bytes(mvp))
        uniform(self.prog, "u_alpha").value = float(self.alpha)
        uniform(self.prog, "u_point_size").value = float(self.point_size)
        self._vao.render(mode=self.mode, vertices=self.count)

    def release(self) -> None:
        for gl_object in (self._vao, self._vbo):
            if gl_object is not None:
                gl_object.release()
        self._vao = self._vbo = None


def tinted(pos: npt.ArrayLike, rgba: Sequence[float]) -> Geometry:
    """Positions with one colour for all."""
    positions = np.asarray(pos, dtype="f4").reshape(-1, 3)
    return positions, np.tile(np.asarray(rgba, dtype="f4"), (len(positions), 1))


def axes_geometry(length: float, origin: Sequence[float] = (0.0, 0.0, 0.0)) -> Geometry:
    """The three world axes from `origin`."""
    origin_array = np.asarray(origin, dtype=np.float64)
    pos, col = [], []
    for axis in range(3):
        unit = np.zeros(3)
        unit[axis] = length
        pos += [origin_array, origin_array + unit]
        col += [(*AXIS_COLORS[axis], 1.0)] * 2
    return np.array(pos, dtype="f4"), np.array(col, dtype="f4")


def bounds_geometry(bounds: Bounds, rgba: Sequence[float] = BOX_COLOR) -> Geometry:
    """The twelve edges of a box."""
    (min_x, min_y, min_z), (max_x, max_y, max_z) = bounds.low, bounds.high
    corners = np.array(
        [[x, y, z] for x in (min_x, max_x) for y in (min_y, max_y) for z in (min_z, max_z)]
    )
    # corner index = 4*ix + 2*iy + iz
    edges = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7)]
    edges += [(0, 4), (1, 5), (2, 6), (3, 7)]
    return tinted([corners[corner_index] for edge in edges for corner_index in edge], rgba)


def circle_geometry(
    center: Sequence[float], radius: float, segments: int = 32, axis: str = "y"
) -> F32:
    """A closed ring of `segments` segments around `axis`, as `(2n, 3)` line endpoints."""
    center_array = np.asarray(center, dtype=np.float64)
    angles = np.linspace(0, 2 * math.pi, segments, endpoint=False)
    cos_values, sin_values, flat = (
        radius * np.cos(angles),
        radius * np.sin(angles),
        np.zeros(segments),
    )
    x, y, z = {
        "y": (cos_values, flat, sin_values),
        "x": (flat, cos_values, sin_values),
        "z": (cos_values, sin_values, flat),
    }[axis]
    ring = np.stack([center_array[0] + x, center_array[1] + y, center_array[2] + z], 1)
    return np.stack([ring, np.roll(ring, -1, axis=0)], 1).reshape(-1, 3).astype("f4")


def concat(*parts: Geometry | None) -> Geometry:
    """Several geometries as one batch."""
    real = [part for part in parts if part is not None and len(part[0])]
    if not real:
        return np.zeros((0, 3), "f4"), np.zeros((0, 4), "f4")
    return (
        np.concatenate([part[0] for part in real]).astype("f4"),
        np.concatenate([part[1] for part in real]).astype("f4"),
    )
