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
import numpy.typing as npt
from mhp_formats import p3rd, pmo
from mhp_formats.pac import Pac
from mhp_formats.psp.color import Color, from_rgba, to_rgba
from mhp_formats.psp.ge import Command, Opcode
from mhp_formats.psp.vtype import quantize
from mhp_formats.tmh import Tmh, TmhImage

from . import mesh
from .manifest import WHITE, EffectMesh, ManifestError
from .mesh import Part
from .model import EFFECT_MODEL, EFFECT_TEXTURES, effect_meshes

__all__ = ["Effects", "Placed", "from_p3rd", "put", "slots", "widest"]

_BLEND = 0xDF000032
"""By the texture's and the vertices' alpha; a glowing mesh's is `mesh.GLOW_BLEND`."""
_UV_LIMIT = 1.99
"""The most a 16-bit texture coordinate holds before the mesh's `uv_scale`."""


@dataclass(frozen=True)
class Effects:
    """What a donor's effect model offers."""

    meshes: Mapping[int, Sequence[Part]]
    images: Sequence[TmhImage]
    """What `Part.texture` indexes."""


class Placed(NamedTuple):
    """A host's PAC with the donor's meshes in its effect model."""

    pac: Pac
    slots: dict[str, int]
    """The manifest's effect meshes by name -> their mesh of the PAC's effect model."""


@dataclass
class _Mesh:
    """A donor mesh ready to quantise: scaled, with no negative texture coordinate."""

    parts: list[Part] = field(default_factory=list)
    uv_scale: tuple[float, float] = (1.0, 1.0)
    shadow: str = WHITE
    """The material's tint."""
    dyed: str = WHITE
    """The texture's."""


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


def widest(parts: Sequence[Part]) -> float:
    """The longest side of the box around a mesh."""
    return float(np.ptp(np.concatenate([part.positions for part in parts]), axis=0).max())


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


Size = tuple[float, float, float]


def put(
    host: Pac,
    wanted: Mapping[str, EffectMesh],
    donated: Effects | None,
    drawn: Mapping[str, Size] | None = None,
    flying: Mapping[str, bool] | None = None,
) -> Placed:
    """`host` with the donor's meshes in its effect model, and an empty mesh in every place left
    open: the game hangs on a missing one. `drawn` is what the game multiplies a mesh by, `flying`
    as `projectiles.flying`. Raises where the host or the donor lacks the model or the donor the
    mesh."""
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
    ready = {}
    for name, effect in wanted.items():
        made = _ready(donated.meshes[effect.source], effect, (drawn or {}).get(name, (1, 1, 1)))
        _tint(made, (effect.tint or WHITE).upper(), (flying or {}).get(name))
        ready[name] = made
    _widen(model, [part for each in ready.values() for part in each.parts])
    image_at: dict[tuple[int, str], int] = {}
    for name, made in ready.items():
        images = {part.texture for part in made.parts}
        for image in sorted(images):
            if (image, made.dyed) not in image_at:
                image_at[image, made.dyed] = len(bank.images)
                bank.images.append(_dyed(donated.images[image], made.dyed))
        worn = {image: image_at[image, made.dyed] for image in images}
        while len(model.meshes) <= places[name]:
            model.meshes.append(pmo.Mesh([], [0], lighting=mesh.GLOW_LIGHTING, blend=_BLEND))
        model.meshes[places[name]] = _mesh(model, made, worn, wanted[name].glow)
    entries = list(host.entries)
    entries[EFFECT_MODEL], entries[EFFECT_TEXTURES] = model.to_bytes(), bank.to_bytes()
    return Placed(Pac(entries, host.align, host.tail), places)


def _ready(parts: Sequence[Part], effect: EffectMesh, drawn: Size) -> _Mesh:
    """The texture repeats, so a coordinate moves by whole numbers and stays what it shows."""
    out = _Mesh()
    farthest = [1.0, 1.0]
    for part in parts:
        moved = [(across + effect.shift[0], down + effect.shift[1]) for across, down in part.uvs]
        whole = [math.floor(min(axis)) for axis in zip(*moved, strict=True)]
        uvs = [(across - whole[0], down - whole[1]) for across, down in moved]
        farthest = [
            max(so_far, *axis)
            for so_far, axis in zip(farthest, zip(*uvs, strict=True), strict=True)
        ]
        wide, high, deep = (effect.size / axis for axis in drawn)
        out.parts.append(
            replace(
                part,
                positions=[(x * wide, y * high, z * deep) for x, y, z in part.positions],
                uvs=uvs,
            )
        )
    across, down = (max(1.0, most / _UV_LIMIT) for most in farthest)
    out.uv_scale = (across, down)
    for part in out.parts:
        part.uvs = [(tex_u / across, tex_v / down) for tex_u, tex_v in part.uvs]
    return out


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


def _tint(made: _Mesh, tint: str, shaded: bool | None) -> None:
    """Where the game puts a colour in the material's place, the mesh takes the tint: its vertices
    for nothing, but theirs hides the game's; so where that matters its texture, maybe a copy."""
    if shaded is None or tint == WHITE:
        made.shadow = tint
    elif shaded and not all(part.colors for part in made.parts):
        made.dyed = tint
    else:
        for part in made.parts:
            colors = np.array(part.colors or [(0xFF,) * 4] * len(part.positions))
            part.colors = [tuple(color) for color in _times(colors, tint).tolist()]


def _times(rgba: npt.NDArray[np.integer], tint: str) -> npt.NDArray[np.uint8]:
    factors = [*(part / 0xFF for part in bytes.fromhex(tint)), 1.0]
    out: npt.NDArray[np.uint8] = np.rint(rgba * factors).astype(np.uint8)
    return out


def _dyed(image: TmhImage, tint: str) -> TmhImage:
    if tint == WHITE:
        return image
    held = image.pixels if image.clut is None else image.clut.data
    color = Color(image.mode if image.clut is None else image.clut.mode)
    rgba = np.frombuffer(to_rgba(held, color), np.uint8).reshape(-1, 4)
    data = from_rgba(_times(rgba, tint).tobytes(), color)
    if image.clut is None:
        return replace(image, pixels=data)
    return replace(image, clut=replace(image.clut, data=data))


def _unmasked(group: pmo.Group) -> pmo.Group:
    """`group` without writing depth, else the pieces of a glowing mesh cut holes in each other."""
    commands = group.block.commands
    drawn = [at for at, command in enumerate(commands) if command.opcode == Opcode.PRIM]
    commands.insert(drawn[-1] + 1, Command(Opcode.ZWRITEDISABLE, 0))
    commands.insert(drawn[0], Command(Opcode.ZWRITEDISABLE, 1))
    return group


def _mesh(model: pmo.Pmo, made: _Mesh, image_at: Mapping[int, int], glow: bool) -> pmo.Mesh:
    worn = sorted({image_at[part.texture] for part in made.parts})
    first = len(model.materials)
    shadow = int.from_bytes(bytes.fromhex(made.shadow), "little")
    model.materials += [pmo.Material(mesh.COLOR, shadow, texture) for texture in worn]
    groups = [
        mesh.rigid_group(part, model.scale, worn.index(image_at[part.texture]))
        for part in made.parts
    ]
    return pmo.Mesh(
        [_unmasked(group) for group in groups] if glow else groups,
        list(range(first, len(model.materials))),
        made.uv_scale,
        mesh.GLOW_LIGHTING,
        mesh.GLOW_BLEND if glow else _BLEND,
    )
