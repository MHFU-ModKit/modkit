# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""GPU upload and geometry helpers the map and monster renderers share."""

from __future__ import annotations

from typing import Protocol

import moderngl


class Image(Protocol):
    """A decoded RGBA texture."""

    @property
    def width(self) -> int: ...

    @property
    def height(self) -> int: ...

    @property
    def rgba(self) -> bytes: ...


def upload_texture(ctx: moderngl.Context, image: Image) -> moderngl.Texture:
    """A mipmapped, repeating, anisotropic RGBA texture of `image`."""
    tex = ctx.texture((image.width, image.height), 4, image.rgba)
    tex.build_mipmaps()
    tex.repeat_x = tex.repeat_y = True
    tex.anisotropy = 4.0
    return tex


def ground_quad(extent: float) -> list[tuple[float, float, float]]:
    """Two triangles covering `[-extent, extent]` squared at y = 0."""
    return [
        (-extent, 0, -extent),
        (extent, 0, -extent),
        (extent, 0, extent),
        (-extent, 0, -extent),
        (extent, 0, extent),
        (-extent, 0, extent),
    ]
