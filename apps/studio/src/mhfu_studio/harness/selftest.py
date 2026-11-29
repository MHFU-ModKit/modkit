# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A synthetic scene drawn with shell pieces only: the harness's own golden, no game data.

Opaque solids at two depths, a translucent ground, lines and points, so a render exercises
depth, blending, MSAA, point size, the camera and the read-back.
"""

from __future__ import annotations

import moderngl
import numpy as np

from mhfu_studio.harness.render import Shots, offscreen, views
from mhfu_studio.shell.camera import Bounds, Mat
from mhfu_studio.shell.lines import (
    Geometry,
    Lines,
    axes_geometry,
    bounds_geometry,
    circle_geometry,
    concat,
    tinted,
)
from mhfu_studio.shell.viewport import Viewport, depth_write_off

VIEWS = ("three", "front", "side", "top")
BOUNDS = Bounds(np.array([-1.5, 0.0, -1.5]), np.array([1.5, 1.6, 1.5]))
#: face order: -x +x -y +y -z +z
FACE_COLORS = (
    (0.85, 0.30, 0.28),
    (0.95, 0.62, 0.25),
    (0.40, 0.40, 0.45),
    (0.92, 0.88, 0.40),
    (0.30, 0.55, 0.90),
    (0.35, 0.80, 0.50),
)


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> Geometry:
    """A solid box: 12 triangles, one colour per face."""
    min_x, min_y, min_z = low
    max_x, max_y, max_z = high
    quads = [
        (
            (min_x, min_y, min_z),
            (min_x, min_y, max_z),
            (min_x, max_y, max_z),
            (min_x, max_y, min_z),
        ),
        (
            (max_x, min_y, min_z),
            (max_x, max_y, min_z),
            (max_x, max_y, max_z),
            (max_x, min_y, max_z),
        ),
        (
            (min_x, min_y, min_z),
            (max_x, min_y, min_z),
            (max_x, min_y, max_z),
            (min_x, min_y, max_z),
        ),
        (
            (min_x, max_y, min_z),
            (min_x, max_y, max_z),
            (max_x, max_y, max_z),
            (max_x, max_y, min_z),
        ),
        (
            (min_x, min_y, min_z),
            (min_x, max_y, min_z),
            (max_x, max_y, min_z),
            (max_x, min_y, min_z),
        ),
        (
            (min_x, min_y, max_z),
            (max_x, min_y, max_z),
            (max_x, max_y, max_z),
            (min_x, max_y, max_z),
        ),
    ]
    pos = [quad[corner] for quad in quads for corner in (0, 1, 2, 0, 2, 3)]
    col = [(*FACE_COLORS[face], 1.0) for face in range(6) for _ in range(6)]
    return np.array(pos, dtype="f4"), np.array(col, dtype="f4")


def geometry() -> dict[str, Geometry]:
    """The scene's batches: `solid` and `glass` are triangles, `wire` lines, `dots` points."""
    solid = concat(box((-0.5, 0.0, -0.5), (0.5, 1.0, 0.5)), box((0.7, 0.0, -1.1), (1.1, 1.4, -0.7)))
    extent = float(BOUNDS.high[0])
    quad = [
        (-extent, 0, -extent),
        (extent, 0, -extent),
        (extent, 0, extent),
        (-extent, 0, -extent),
        (extent, 0, extent),
        (-extent, 0, extent),
    ]
    ticks = np.linspace(-extent, extent, 13)
    grid = [((tick, 0.002, -extent), (tick, 0.002, extent)) for tick in ticks]
    grid += [((-extent, 0.002, tick), (extent, 0.002, tick)) for tick in ticks]
    wire = concat(
        tinted(grid, (0.7, 0.72, 0.8, 0.6)),
        axes_geometry(1.2, (0.0, 0.003, 0.0)),
        bounds_geometry(BOUNDS),
        tinted(circle_geometry((0.0, 0.5, 0.0), 1.25, 48), (0.95, 0.45, 0.85, 1.0)),
    )
    grid_values = np.linspace(-1.0, 1.0, 5)
    return {
        "solid": solid,
        "glass": tinted(quad, (0.55, 0.65, 0.85, 0.35)),
        "wire": wire,
        "dots": tinted(
            [(x, 1.5, z) for x in grid_values for z in grid_values], (1.0, 1.0, 1.0, 1.0)
        ),
    }


class Selftest(Viewport):
    """The synthetic scene, framed on `BOUNDS`."""

    def __init__(self, ctx: moderngl.Context, size: tuple[int, int] = (480, 320), samples: int = 4):
        super().__init__(ctx, size, samples)
        geo = geometry()
        self.solid = Lines(ctx, ctx.TRIANGLES)
        self.glass = Lines(ctx, ctx.TRIANGLES)
        self.wire = Lines(ctx)
        self.dots = Lines(ctx, ctx.POINTS)
        self.dots.point_size = 5.0
        for name in ("solid", "glass", "wire", "dots"):
            getattr(self, name).set(*geo[name])
        self.frame_all()

    def bounds(self) -> Bounds:
        return BOUNDS

    def draw_scene(self, mvp: Mat) -> None:
        self.solid.render(mvp)
        self.wire.render(mvp)
        self.dots.render(mvp)
        with depth_write_off(self.ctx):  # translucent last
            self.glass.render(mvp)

    def release(self) -> None:
        for resource in (self.solid, self.glass, self.wire, self.dots):
            resource.release()
        super().release()


def render(
    ctx: moderngl.Context | None = None, size: tuple[int, int] = (480, 320), samples: int = 4
) -> Shots:
    """Every view in `VIEWS`."""
    with offscreen(lambda context: Selftest(context, size, samples), ctx) as viewport:
        return views(viewport, VIEWS)
