# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map viewport: the section's mesh, its collision by class, the reference layers, every
one a plain toggle, over the stage's own fog colour.

The camera frames where the near-field detail is (`StageMesh.focus`) widened to the exits and
spheres, never the floor box, which on a small area is the whole lattice.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import moderngl
import numpy as np
from mhfu import stage
from mhfu.stage import stage_title
from mhfu_map_edit.scene import TURN, Array, MapScene

from mhfu_studio.shell.camera import Bounds, Lens, Limit, Mat, OrbitCamera
from mhfu_studio.shell.lines import Lines, axes_geometry, bounds_geometry, concat
from mhfu_studio.shell.target import CLEAR, RGBA, SAMPLES
from mhfu_studio.shell.viewport import Viewport, depth_write_off

from .overlays import (
    ARRIVAL_COLOR,
    EXIT_COLOR,
    SPHERE_COLOR,
    CollisionOverlay,
    arrival_geometry,
    exit_geometry,
    lattice_geometry,
    sphere_geometry,
)
from .stage_mesh import StageMesh

LENS = Lens(
    views={
        "iso": (45.0, 35.0),
        "top": (0.0, 89.0),
        "front": (0.0, 15.0),
        "back": (180.0, 15.0),
        "side": (90.0, 15.0),
        "low": (30.0, 8.0),
    },
    view="iso",
    fov=45.0,
    distance=10_000.0,
    margin=1.1,
    max_pitch=89.5,
    dolly_rate=1.15,
    near=Limit(distance=0.002, floor=1.0),
    far=Limit(scale=20.0, distance=60.0, floor=1000.0),
    closest=Limit(floor=1.0),
)
EYE_HEIGHT = 140.0
"""The eye above the floor, standing where the hunter stands."""
AHEAD = 1500.0
HUNTER = "hunter"
"""A view that is no lens preset: the eye at the first landing point."""


def hunter(cam: OrbitCamera, floor_point: Sequence[float], yaw_deg: float) -> None:
    """Eye 140 above `floor_point`, level, facing `yaw_deg` (the exit table's, 0 = +Z)."""
    eye = np.asarray(floor_point, np.float64) + (0.0, EYE_HEIGHT, 0.0)
    yaw_radians = math.radians(yaw_deg)
    direction = np.array([math.sin(yaw_radians), 0.0, math.cos(yaw_radians)])
    cam.target = eye + direction * AHEAD
    cam.distance = AHEAD
    cam.yaw = math.degrees(math.atan2(-direction[0], -direction[2])) % 360.0
    cam.pitch = 0.0


@dataclass
class Label:
    """A world-anchored text the window draws over the picture."""

    pos: Array
    text: str
    color: RGBA
    kind: str


class MapViewport(Viewport):
    def __init__(
        self, ctx: moderngl.Context, size: tuple[int, int] = (1280, 800), samples: int = SAMPLES
    ) -> None:
        super().__init__(ctx, size, samples, LENS)
        self.scene: MapScene | None = None
        self.mesh: StageMesh | None = None
        self.collision: CollisionOverlay | None = None
        self.arrivals: list[tuple[int, stage.Exit]] = []
        self.background = CLEAR
        self.use_fog_background = True
        self.show_mesh = True
        self.wireframe = False
        self.show_collision = False
        self.collision_fill = True
        self.collision_edges = True
        self.collision_xray = False
        self.show_lattice = False
        self.show_exits = True
        self.show_arrivals = True
        self.show_spheres = True
        self.show_bounds = False
        self.show_axes = False
        self.show_labels = True
        self._lattice = Lines(ctx)
        self._exits = Lines(ctx)
        self._arrivals = Lines(ctx)
        self._spheres = Lines(ctx)
        self._box = Lines(ctx)
        self._axes = Lines(ctx)
        self._labels: list[Label] = []
        self.framed = Bounds.from_points(np.zeros((1, 3)))

    def set_scene(
        self,
        scene: MapScene,
        arrivals: Sequence[tuple[int, stage.Exit]] = (),
        frame_camera: bool = True,
    ) -> None:
        self._release_scene()
        self.scene = scene
        self.arrivals = list(arrivals)
        self.mesh = StageMesh(self.ctx, scene)
        self.collision = CollisionOverlay(self.ctx, scene)
        self.framed = self._framing()
        floor = scene.floor
        if floor is not None and floor.triangle_count:
            self._lattice.set(*lattice_geometry(floor, y=float(self.framed.low[1]) - 1.0))
        else:
            self._lattice.clear()
        self._exits.set(*concat(*[exit_geometry(stage_exit) for stage_exit in scene.exits]))
        self._arrivals.set(
            *concat(
                *[
                    arrival_geometry(arrival.dest, arrival.yaw * 360.0 / TURN)
                    for _, arrival in self.arrivals
                ]
            )
        )
        self._spheres.set(*concat(*[sphere_geometry(sphere) for sphere in scene.spheres]))
        self._box.set(*bounds_geometry(self.framed))
        self._axes.set(*axes_geometry(max(self.framed.radius * 0.25, 500.0)))
        self._labels = self._build_labels()
        if frame_camera:
            self.frame_all()

    def _framing(self) -> Bounds:
        if self.scene is None or self.mesh is None:
            return Bounds.from_points(np.zeros((1, 3)))
        pts = [stage_exit.exit.trigger for stage_exit in self.scene.exits] + [
            sphere.pos for sphere in self.scene.spheres
        ]
        pts += [arrival.dest for _, arrival in self.arrivals]
        parts = [self.mesh.focus] + ([Bounds.from_points(np.array(pts, np.float64))] if pts else [])
        bounds = Bounds.union(*parts)
        return bounds if bounds.radius >= 1.0 else self.mesh.bounds

    def _build_labels(self) -> list[Label]:
        scene = self.scene
        if scene is None:
            return []
        out = []
        for stage_exit in scene.exits:
            center_x, center_y, center_z = stage_exit.exit.trigger
            text = f"\u2192 {stage_title(stage_exit.exit.target)}"
            out.append(
                Label(
                    np.array((center_x, center_y + stage_exit.exit.height, center_z)),
                    text,
                    EXIT_COLOR,
                    "exit",
                )
            )
        for frm, x in self.arrivals:
            pos = np.array((x.dest[0], x.dest[1] + 220.0, x.dest[2]))
            out.append(Label(pos, f"from {stage_title(frm)}", ARRIVAL_COLOR, "arrival"))
        for sphere in scene.spheres:
            pos = np.array((sphere.pos[0], sphere.pos[1] + sphere.radius, sphere.pos[2]))
            out.append(Label(pos, f"sphere {sphere.id}", SPHERE_COLOR, "sphere"))
        return out

    def labels(self) -> list[Label]:
        """The labels of the layers that are on."""
        if not self.show_labels:
            return []
        keep = {"exit": self.show_exits, "arrival": self.show_arrivals, "sphere": self.show_spheres}
        return [label for label in self._labels if keep.get(label.kind, True)]

    def bounds(self) -> Bounds:
        return self.framed

    def clear_color(self) -> RGBA:
        if self.use_fog_background and self.scene is not None:
            red, green, blue, _ = self.scene.fog_rgba
            return (red / 255.0, green / 255.0, blue / 255.0, 1.0)
        return self.background

    def stand_at_entry(self) -> bool:
        """The eye where the hunter arrives: the first landing point, else the floor's middle.
        Returns whether a landing point was used."""
        scene = self.scene
        if scene is None:
            return False
        if self.arrivals:
            _, arrival = self.arrivals[0]
            y = scene.floor_height(arrival.dest[0], arrival.dest[2])
            hunter(
                self.camera,
                (arrival.dest[0], arrival.dest[1] if y is None else y, arrival.dest[2]),
                arrival.yaw * 360.0 / TURN,
            )
            return True
        centre = self.framed.center
        y = scene.floor_height(float(centre[0]), float(centre[2]))
        hunter(self.camera, (centre[0], centre[1] if y is None else y, centre[2]), 0.0)
        return False

    def look(self, view: str) -> None:
        """A lens preset, or the hunter's eye."""
        if view == HUNTER:
            self.stand_at_entry()
        else:
            self.camera.look(view)

    def draw_scene(self, mvp: Mat) -> None:
        ctx = self.ctx
        if self.show_mesh and self.mesh is not None:
            self.mesh.render(mvp, wireframe=self.wireframe)
        if self.show_collision and self.collision is not None:
            if self.collision_xray:
                ctx.disable(ctx.DEPTH_TEST)
            with depth_write_off(ctx):
                self.collision.render(mvp, fill=self.collision_fill, edges=self.collision_edges)
            ctx.disable(ctx.DEPTH_TEST)
            self.collision.render_outline(mvp)
            ctx.enable(ctx.DEPTH_TEST)
        layers = (
            (self.show_lattice, self._lattice),
            (self.show_exits, self._exits),
            (self.show_arrivals, self._arrivals),
            (self.show_spheres, self._spheres),
            (self.show_bounds, self._box),
            (self.show_axes, self._axes),
        )
        with depth_write_off(ctx):
            for shown, lines in layers:
                if shown:
                    lines.render(mvp)

    def _release_scene(self) -> None:
        for part in (self.mesh, self.collision):
            if part is not None:
                part.release()
        self.mesh = self.collision = None
        self.scene = None

    def release(self) -> None:
        self._release_scene()
        for resource in (
            self._lattice,
            self._exits,
            self._arrivals,
            self._spheres,
            self._box,
            self._axes,
        ):
            resource.release()
        super().release()

    def __repr__(self) -> str:
        name = f"st{self.scene.stage:03d}" if self.scene is not None else "no scene"
        return f"<MapViewport {name} {self.target.size[0]}x{self.target.size[1]} {self.camera!r}>"
