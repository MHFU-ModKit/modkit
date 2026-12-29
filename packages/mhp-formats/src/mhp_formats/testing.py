# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic Frontier models shared by the tests.

body = fmod_mesh(positions, [(0, [0, 1, 2, 3])], rows, materials=[1])
data = fmod([body], materials=[0, None], textures=[2])
"""

import struct
from collections.abc import Sequence

from ._base import Vec3
from .frontier.fmod import Section

__all__ = ["fmod", "fmod_mesh"]


def fmod_mesh(
    positions: Sequence[Vec3],
    strips: Sequence[tuple[int, Sequence[int]]],
    weights: Sequence[Sequence[tuple[int, float]]],
    materials: Sequence[int] = (0,),
    strip_materials: Sequence[int] | None = None,
    palette: Sequence[int] | None = None,
) -> Section:
    """A mesh section: `strips` as (winding bit, vertices), `weights` as (slot, percent), left out
    where empty, as in an effect model."""
    packed = b"".join(
        struct.pack(f"<I{len(strip)}I", flipped << 31 | len(strip), *strip)
        for flipped, strip in strips
    )
    rows = b"".join(
        struct.pack("<I", len(row)) + b"".join(struct.pack("<If", *pair) for pair in row)
        for row in weights
    )
    worn = strip_materials or [0] * len(strips)
    count = len(positions)
    children = [
        Section(0x5, 1, children=[Section(0x30000, len(strips), packed)]),
        _words(0x50000, materials),
        _words(0x60000, worn),
        Section(0x70000, count, b"".join(struct.pack("<3f", *row) for row in positions)),
        Section(0x80000, count, struct.pack("<3f", 0.0, 1.0, 0.0) * count),
        Section(0xA0000, count, struct.pack("<2f", 0.25, 0.5) * count),
    ]
    if weights:
        children.append(Section(0xC0000, len(weights), rows))
    if palette is not None:
        children.append(_words(0x100000, palette))
    return Section(0x4, len(children), children=children)


def fmod(
    meshes: Sequence[Section], materials: Sequence[int | None], textures: Sequence[int]
) -> bytes:
    """An FMOD: each material's texture (None: untextured) and each texture's image."""
    wrapped = b"".join(
        Section(
            1,
            1,
            struct.pack("<52xI200x", texture is not None)
            + (b"" if texture is None else struct.pack("<I", texture)),
        ).to_bytes()
        for texture in materials
    )
    images = b"".join(
        Section(0, 1, struct.pack("<3I", image, 256, 256)).to_bytes() for image in textures
    )
    children = [
        Section(0x20000, 1, bytes(4)),
        Section(0x2, len(meshes), children=list(meshes)),
        Section(0x9, len(materials), wrapped),
        Section(0xA, len(textures), images),
    ]
    return Section(0x1, len(children), children=children).to_bytes()


def _words(tag: int, words: Sequence[int]) -> Section:
    return Section(tag, len(words), struct.pack(f"<{len(words)}I", *words))
