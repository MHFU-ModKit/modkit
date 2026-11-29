# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Stages drawn offscreen with fixed cameras: one stage from several views, or a whole map row
one tile per section. A row's tiles draw over the studio's background instead of each
section's fog, so one clear colour measures them all."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import moderngl
from mhfu import stage
from mhfu_map_edit.scene import MapScene

from mhfu_studio.harness.render import Image8, Shots, offscreen
from mhfu_studio.shell.context import describe

from .viewport import MapViewport

Arrivals = Sequence[tuple[int, stage.Exit]]


@dataclass(frozen=True)
class Layers:
    """What a render draws."""

    collision: bool = False
    lattice: bool = False
    backdrop: bool = True
    mode: int = 0
    """The draw mode: 0 textured, 1 vertex colour, 2 texture only, 3 by group, 4 flat."""
    fog: bool = True
    mesh: bool = True
    markers: bool = True
    """Exits, arrivals and overlay spheres."""

    def apply(self, viewport: MapViewport) -> None:
        viewport.show_mesh = self.mesh
        viewport.show_exits = viewport.show_arrivals = viewport.show_spheres = self.markers
        viewport.show_collision = self.collision
        viewport.show_lattice = self.lattice
        viewport.use_fog_background = self.fog
        if viewport.mesh is not None:
            viewport.mesh.show_backdrop = self.backdrop
            viewport.mesh.mode = self.mode


def views(
    scene: MapScene,
    names: Sequence[str],
    *,
    arrivals: Arrivals = (),
    layers: Layers | None = None,
    size: tuple[int, int] = (1280, 800),
    samples: int = 4,
    ctx: moderngl.Context | None = None,
    label: Callable[[str], str] = lambda view: view,
) -> Shots:
    """One frame per view (a lens preset, or `hunter`), each framed on the section first."""
    with offscreen(lambda context: MapViewport(context, size, samples), ctx) as viewport:
        viewport.set_scene(scene, arrivals)
        (layers or Layers()).apply(viewport)
        out: dict[str, Image8] = {}
        for name in names:
            viewport.frame_all()
            viewport.look(name)
            viewport.draw()
            out[label(name)] = viewport.target.read()
        return Shots(out, describe(viewport.ctx), viewport.clear_color())


def tiles(
    scenes: Sequence[tuple[MapScene, Arrivals]],
    view: str,
    *,
    layers: Layers | None = None,
    size: tuple[int, int] = (480, 300),
    samples: int = 4,
    ctx: moderngl.Context | None = None,
) -> Shots:
    """One tile per scene from the same view, named stNNN, over the plain background."""
    lay = layers or Layers()
    flat = replace(lay, fog=False)
    with offscreen(lambda context: MapViewport(context, size, samples), ctx) as viewport:
        out: dict[str, Image8] = {}
        for scene, arrivals in scenes:
            viewport.set_scene(scene, arrivals)
            flat.apply(viewport)
            viewport.look(view)
            viewport.draw()
            out[f"st{scene.stage:03d}"] = viewport.target.read()
        return Shots(out, describe(viewport.ctx), viewport.clear_color())
