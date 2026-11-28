# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What `studio render monster` draws: one picture per frame and view of one clip."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import moderngl
from mhfu_port.model import Clip

from mhfu_studio.harness.render import Image8, Shots, offscreen
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.shell.context import describe

from .mesh import ISOLATE_HIDE, ISOLATE_OFF, ISOLATE_ONLY, MODES
from .viewport import MonsterViewport

ONLY = {None: ISOLATE_OFF, "tagged": ISOLATE_ONLY, "rest": ISOLATE_HIDE}


@dataclass(frozen=True)
class Options:
    """`clip` is a slot or a manifest name, None the default pose's; `frames` None is
    mid-clip; `bind` draws the bind pose and ignores both."""

    views: Sequence[str] = ("three",)
    clip: int | str | None = None
    frames: Sequence[float] | None = None
    bind: bool = False
    shading: str = "textured"
    wireframe: bool = False
    in_place: bool = False
    bones: bool = True
    grid: bool = True
    hilite: Sequence[int] = ()
    only: str | None = None
    severed: bool = False
    """The stump: the tail tip hidden (`Scene.severed`)."""


def configure(viewport: MonsterViewport, options: Options) -> None:
    """The flags onto a viewport whose scene is set; the window's startup shares it."""
    if viewport.mesh is None:
        raise ValueError("no scene in the viewport")
    viewport.show_ground = options.grid
    viewport.show_skeleton = options.bones
    viewport.wireframe = options.wireframe
    viewport.strip_root = options.in_place
    if options.shading not in MODES:
        raise ValueError(f"shading is one of {', '.join(MODES)}, not {options.shading!r}")
    viewport.mesh.mode = MODES.index(options.shading)
    viewport.tag_joints(options.hilite)
    if options.only not in ONLY:
        raise ValueError(f"only is 'tagged' or 'rest', not {options.only!r}")
    viewport.mesh.isolate = ONLY[options.only]


def clip_of(scene: Scene, viewport: MonsterViewport, options: Options) -> Clip | None:
    if options.bind:
        return None
    if options.clip is None:
        return viewport.clip
    try:
        return scene.clip(options.clip)
    except KeyError:
        have = ", ".join(
            f"{clip.slot}" + (f" {clip.name}" if clip.names else "") for clip in scene.clips
        )
        raise ValueError(f"no clip {options.clip!r} in {scene.name} (have: {have})") from None


def render(
    scene: Scene,
    options: Options,
    size: tuple[int, int] = (1280, 800),
    samples: int = 4,
    ctx: moderngl.Context | None = None,
) -> Shots:
    """`<clip>_f<frame>_<view>` per frame and view (`bind_<view>` for the bind pose), each framed
    on its own pose."""
    images: dict[str, Image8] = {}
    scene.severed = options.severed
    with offscreen(lambda context: MonsterViewport(context, size, samples), ctx) as viewport:
        viewport.set_scene(scene)
        configure(viewport, options)
        clip = clip_of(scene, viewport, options)
        if clip is None:
            frames: Sequence[float | None] = [None]
        elif options.frames is None:
            frames = [viewport.frame if options.clip is None else clip.frames * 0.5]
        else:
            frames = list(options.frames)
        for frame in frames:
            viewport.set_pose(clip, 0.0 if frame is None else frame)
            name = "bind" if clip is None else f"{clip.name}_f{frame:g}"
            for view in options.views:
                viewport.camera.frame(viewport.bounds()).look(view)
                viewport.draw()
                images[f"{name}_{view}"] = viewport.target.read()
        return Shots(images, describe(viewport.ctx), viewport.clear_color())
