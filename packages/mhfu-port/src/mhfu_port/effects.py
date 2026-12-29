# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The model a monster's projectiles are drawn from, entries 5 and 6 of its PAC: the host's, with
the donor's meshes the manifest names in place of its own or behind them."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np
from mhp_formats import Vec3, p3rd, pmo
from mhp_formats.pac import Pac
from mhp_formats.psp.vtype import quantize
from mhp_formats.tmh import Tmh, TmhImage

from . import mesh
from .manifest import EffectMesh, ManifestError
from .mesh import Part
from .model import EFFECT_MODEL, EFFECT_TEXTURES, effect_meshes

__all__ = ["Effects", "Placed", "from_p3rd", "put", "slots"]

_LIGHTING, _BLEND, _SHADOW = 0x80000007, 0xDF000032, 0xFFFFFF
"""A solid mesh's values, those of the chunk Blangonga throws; a glowing one's are `mesh`'s."""
_UV_LIMIT = 1.99
"""The most a 16-bit texture coordinate holds before the mesh's `uv_scale`."""


@dataclass(frozen=True)
class Effects:
    """What a donor's effect model offers."""

    meshes: Mapping[int, Sequence[Part]]
    images: Sequence[TmhImage]
    """What `Part.texture` indexes."""


class Placed(NamedTuple):
    pac: Pac
    slots: dict[str, int]
    """The manifest's effect meshes by name -> their mesh of the PAC's effect model."""


@dataclass
class _Mesh:
    """A donor mesh ready to quantise: scaled, with normals and no negative texture coordinate."""

    parts: list[Part] = field(default_factory=list)
    uv_scale: tuple[float, float] = (1.0, 1.0)


def from_p3rd(pac: Pac) -> Effects | None:
    """The effect model of an MHP3rd model PAC, None where it has none."""
    if len(pac.entries) <= EFFECT_TEXTURES or not p3rd.Pmo.sniff(pac.entries[EFFECT_MODEL]):
        return None
    model = p3rd.Pmo.from_bytes(pac.entries[EFFECT_MODEL])
    every = iter(mesh.parts(model))
    meshes = {
        index: [next(every) for _ in source.groups] for index, source in enumerate(model.meshes)
    }
    return Effects(meshes, Tmh.from_bytes(pac.entries[EFFECT_TEXTURES]).images)


def slots(wanted: Mapping[str, EffectMesh], host_meshes: int) -> dict[str, int]:
    """Where each effect mesh goes: its own `slot`, else behind the host's and every such slot, in
    the manifest's order."""
    taken = [effect.slot for effect in wanted.values() if effect.slot is not None]
    free = max([host_meshes, *(slot + 1 for slot in taken)])
    out = {}
    for name, effect in wanted.items():
        if effect.slot is None:
            out[name], free = free, free + 1
        else:
            out[name] = effect.slot
    return out


def put(host: Pac, wanted: Mapping[str, EffectMesh], donated: Effects | None) -> Placed:
    """`host` with the donor's meshes in its effect model, and an empty mesh in every place left
    open: the game hangs on a missing one. Raises where the host or the donor lacks the model or
    the donor the mesh."""
    if not wanted:
        return Placed(host, {})
    if not (count := effect_meshes(host)):
        raise ManifestError("effect_meshes: the host's PAC has no effect model to take them")
    if donated is None:
        raise ManifestError("effect_meshes: the donor has no effect model")
    for name, effect in wanted.items():
        if effect.source not in donated.meshes:
            raise ManifestError(
                f"effect_meshes.{name}: the donor's effect model has no mesh {effect.source}"
            )
    places = slots(wanted, count)
    model = pmo.Pmo.from_bytes(host.entries[EFFECT_MODEL])
    bank = Tmh.from_bytes(host.entries[EFFECT_TEXTURES])
    ready = {name: _ready(donated.meshes[effect.source], effect) for name, effect in wanted.items()}
    _widen(model, [part for made in ready.values() for part in made.parts])
    image_at: dict[int, int] = {}
    for name, made in ready.items():
        for image in sorted({part.texture for part in made.parts} - image_at.keys()):
            image_at[image] = len(bank.images)
            bank.images.append(donated.images[image])
        while len(model.meshes) <= places[name]:
            model.meshes.append(pmo.Mesh([], [0], lighting=_LIGHTING, blend=_BLEND))
        model.meshes[places[name]] = _mesh(model, made, image_at, wanted[name].glow)
    entries = list(host.entries)
    entries[EFFECT_MODEL], entries[EFFECT_TEXTURES] = model.to_bytes(), bank.to_bytes()
    return Placed(Pac(entries, host.align, host.tail), places)


def _ready(parts: Sequence[Part], effect: EffectMesh) -> _Mesh:
    """The texture repeats, so a coordinate moves by whole numbers and stays what it shows."""
    out = _Mesh()
    farthest = [1.0, 1.0]
    for part in parts:
        shift = [math.floor(min(axis)) for axis in zip(*part.uvs, strict=True)]
        uvs = [(across - shift[0], down - shift[1]) for across, down in part.uvs]
        farthest = [
            max(so_far, *axis)
            for so_far, axis in zip(farthest, zip(*uvs, strict=True), strict=True)
        ]
        size = effect.size
        out.parts.append(
            replace(
                part,
                positions=[(x * size, y * size, z * size) for x, y, z in part.positions],
                normals=part.normals or _normals(part),
                uvs=uvs,
            )
        )
    across, down = (max(1.0, most / _UV_LIMIT) for most in farthest)
    out.uv_scale = (across, down)
    for part in out.parts:
        part.uvs = [(tex_u / across, tex_v / down) for tex_u, tex_v in part.uvs]
    return out


def _normals(part: Part) -> list[Vec3]:
    """Per vertex, the mean of its faces' normals by their area: vertices at one place share it, so
    a seam in the texture shows no edge."""
    positions = np.array(part.positions)
    corners = np.array(part.triangles, dtype=np.intp).reshape(-1, 3)
    first, second, third = (positions[corners[:, corner]] for corner in range(3))
    faces = np.cross(second - first, third - first)
    _, place = np.unique(positions.round(3), axis=0, return_inverse=True)
    place = place.reshape(-1)
    total = np.zeros((place.max() + 1, 3))
    for corner in range(3):
        np.add.at(total, place[corners[:, corner]], faces)
    length = np.linalg.norm(total, axis=1, keepdims=True)
    unit = total / np.where(length > 0, length, 1.0)
    return [(float(x), float(y), float(z)) for x, y, z in unit[place]]


def _widen(model: pmo.Pmo, parts: Sequence[Part]) -> None:
    """Raise the model's scale to hold `parts`; its own meshes keep their size."""
    farthest = np.abs(np.concatenate([part.positions for part in parts])).max(axis=0)
    reach = [float(axis) * mesh.HEADROOM for axis in farthest]
    across, height, along = (max(pair) for pair in zip(model.scale, reach, strict=True))
    if (across, height, along) == model.scale:
        return
    held = [model.positions(index) for index in range(len(model.groups()))]
    model.scale, model.clip = (across, height, along), max(model.clip, across, height, along)
    for group, positions in zip(model.groups(), held, strict=True):
        vertices = group.block.vertices
        vertices.position = quantize(positions, model.scale, vertices.vtype.layout.position)


def _mesh(model: pmo.Pmo, made: _Mesh, image_at: Mapping[int, int], glow: bool) -> pmo.Mesh:
    worn = sorted({image_at[part.texture] for part in made.parts})
    first = len(model.materials)
    shadow = mesh.GLOW_SHADOW if glow else _SHADOW
    model.materials += [pmo.Material(mesh.COLOR, shadow, texture) for texture in worn]
    return pmo.Mesh(
        [
            mesh.rigid_group(part, model.scale, worn.index(image_at[part.texture]))
            for part in made.parts
        ],
        list(range(first, len(model.materials))),
        made.uv_scale,
        mesh.GLOW_LIGHTING if glow else _LIGHTING,
        mesh.GLOW_BLEND if glow else _BLEND,
    )
