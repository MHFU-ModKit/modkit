# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The port's geometry: the donor's draw groups, and the MHFU PMO built from them once skinned."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from mhp_formats import Vec3, p3rd, pmo
from mhp_formats.pac import Pac
from mhp_formats.pmo import Influence, Triangle
from mhp_formats.psp.color import Rgba
from mhp_formats.psp.vtype import BITS8, BITS16, COLOR_8888, NONE, VertexType, quantize_vertices
from numpy.typing import NDArray

from .rig import OFFSET_TOL, Tip

__all__ = [
    "COLOR",
    "GLOW_BLEND",
    "GLOW_LIGHTING",
    "GLOW_SHADOW",
    "HEADROOM",
    "LIGHTING",
    "NO_NORMAL",
    "PALETTE",
    "Part",
    "SHADOW",
    "Skinned",
    "build",
    "cut_parts",
    "donor",
    "drop",
    "group",
    "overflow",
    "palette",
    "parts",
    "rigid_group",
    "split",
    "tip_parts",
]

TextureUv = tuple[float, float]

PALETTE = 8
"""Bone matrices the GE blends: the most joints one group can use."""

# The port's mesh and material values. Retail monsters use lighting 0x80000003 and shadow
# 0x7F7F7F, which are untried on a port.
LIGHTING = 0
BLEND = 0
GLOW_LIGHTING = 0x80000006
GLOW_BLEND = 0xDF0000A2
GLOW_SHADOW = 0xFFFFFF
"""A glowing mesh's values, as a few retail monsters have them: the texture, by its alpha, is
added to what is behind it. Unlit, the GE multiplies the texture by the material's shadow colour,
so `SHADOW` would add black."""
SHADOW = 0
COLOR = 0xFFFFFFFF
NO_NORMAL = (0.0, 0.0, 0.0)
"""Written for a donor vertex that carries no normal."""

HEADROOM = 1.0001
"""Over the farthest vertex, a scale that keeps it inside a 16-bit position's range."""

CUT_WELD = 0.5
"""The share of a cut-face part's vertices that weld to the body."""
CUT_FACING = 0.7
"""How squarely, area-weighted |cos|, a cut-face part's faces face along the tail."""

_FAINT = 1e-4
"""A weight `Part.dominant` does not count."""
_POSITION = 32768
"""A 16-bit position's unit: the GE divides by this, and the range is -32768..32767 of it."""


@dataclass
class Part:
    """One donor draw group."""

    positions: list[Vec3]
    """Model units."""
    normals: list[Vec3]
    """Empty when the donor's vertices carry none."""
    uvs: list[TextureUv]
    """What the GE samples: the donor mesh's texture scale and offset applied."""
    colors: list[Rgba]
    """Empty when the donor's vertices carry none."""
    triangles: list[Triangle]
    """Wound as drawn; degenerate ones left out."""
    influences: list[list[Influence]]
    """Per vertex, (donor bone, weight)."""
    texture: int
    """The donor's TMH image."""
    glow: bool = False
    """Drawn additively: black adds nothing."""

    def dominant(self) -> int:
        """The donor bone carrying the most weight over the part, the first seen on a tie; -1
        for none."""
        total: dict[int, float] = {}
        for row in self.influences:
            for bone, weight in row:
                if weight > _FAINT and bone >= 0:
                    total[bone] = total.get(bone, 0.0) + weight
        return max(total, key=total.__getitem__, default=-1)


@dataclass
class Skinned:
    """A part bound to the output skeleton."""

    part: Part
    influences: list[list[Influence]]
    """Per vertex, (output joint, weight)."""


class Overflow(NamedTuple):
    """A position the output scale cannot hold, which quantising clamps."""

    group: int
    vertex: int
    axis: int
    value: float
    lost: float
    """Model units the clamp moves it by."""


def donor(model: bytes, geometry: bytes | None = None) -> p3rd.Pmo:
    """The donor's model from a PMO or a model PAC: of a PAC's PMOs the one with its geometry in
    `geometry`, the companion file (the next file), else the one with the most meshes. The other
    is the low-detail one, in some PACs of more meshes."""
    if p3rd.Pmo.sniff(model):
        return p3rd.Pmo.from_bytes(model, geometry)
    pmos = [entry for entry in Pac.from_bytes(model).entries if p3rd.Pmo.sniff(entry)]
    if not pmos:
        raise ValueError("the donor's model PAC holds no MHP3rd PMO")
    read = [
        p3rd.Pmo.from_bytes(entry, geometry if p3rd.Pmo.needs_geometry(entry) else None)
        for entry in pmos
    ]
    return max(read, key=lambda model_pmo: (model_pmo.external, len(model_pmo.meshes)))


def parts(model: p3rd.Pmo) -> list[Part]:
    """Every group, in table order."""
    out = []
    for group_index, group in enumerate(model.groups()):
        vertices = group.block.vertices
        mesh = model.mesh_of(group_index)
        (scale_u, scale_v), (offset_u, offset_v) = mesh.uv_scale, _uv_offset(mesh)
        material = model.material(group_index)
        if material is None:
            raise ValueError(f"group {group_index} points past the material table")
        out.append(
            Part(
                positions=model.positions(group_index),
                normals=[(x, y, z) for x, y, z in vertices.normals()],
                uvs=[
                    (tex_u * scale_u + offset_u, tex_v * scale_v + offset_v)
                    for tex_u, tex_v in vertices.uvs()
                ],
                colors=vertices.colors() if vertices.color else [],
                triangles=[
                    triangle for triangle in model.triangles(group_index) if len(set(triangle)) == 3
                ],
                influences=model.influences(group_index),
                texture=material.texture,
            )
        )
    return out


def _uv_offset(mesh: pmo.Mesh) -> TextureUv:
    return mesh.uv_offset if isinstance(mesh, p3rd.Mesh) else (0.0, 0.0)


def drop(parts: Sequence[Part], joints: Collection[int]) -> list[Part]:
    """The parts whose dominant donor bone is not one of `joints`."""
    return [part for part in parts if part.dominant() not in joints]


def palette(skinned: Skinned) -> list[int]:
    """The group's joints in slot order, first seen first; `[0]` when it has none."""
    seen: dict[int, None] = {}
    for row in skinned.influences:
        for joint, weight in row:
            if weight and joint >= 0:
                seen.setdefault(joint)
    return list(seen) or [0]


def overflow(parts: Sequence[Part], scale: Vec3) -> list[Overflow]:
    """Positions outside what a 16-bit position holds at `scale`."""
    out = []
    for part_index, part in enumerate(parts):
        for vertex_index, position in enumerate(part.positions):
            for axis, (value, axis_scale) in enumerate(zip(position, scale, strict=True)):
                quantised = round(value / axis_scale * _POSITION)
                kept = min(max(quantised, -_POSITION), _POSITION - 1)
                if kept != quantised:
                    out.append(
                        Overflow(
                            part_index,
                            vertex_index,
                            axis,
                            value,
                            value - kept * axis_scale / _POSITION,
                        )
                    )
    return out


def tip_parts(
    influences: Sequence[Sequence[Sequence[Influence]]], joints: Collection[int]
) -> list[int]:
    """The parts, given as their vertices' influences, that ride only `joints` (a tail tip's
    chain); raises for a part that blends them with other joints, which neither the monster nor
    the dropped tail could draw."""
    out = []
    for part_index, rows in enumerate(influences):
        inside = {
            joint in joints
            for row in rows
            for joint, weight in row
            if weight > _FAINT and joint >= 0
        }
        if inside == {True, False}:
            raise ValueError(
                f"part {part_index} blends the tip's joints {sorted(joints)} with the body's"
            )
        if inside == {True}:
            out.append(part_index)
    return out


def cut_parts(skinned: Sequence[Skinned], tip: Collection[int], offset: Vec3) -> list[int]:
    """Of the `tip` parts, the cut face: at least `CUT_WELD` of its vertices weld to the body's
    once moved by `offset` (the tip on the stump), and its faces face along the tail
    (`CUT_FACING`), the seam toward the tip. Native caps weld all; a donor's keeps its centre
    apart, and a fin welded at the seam faces sideways."""
    body = np.array(
        [
            position
            for part_index, skinned_part in enumerate(skinned)
            if part_index not in tip
            for position in skinned_part.part.positions
        ]
    )
    if not tip or not len(body):
        return []
    moved = {
        part_index: np.array(skinned[part_index].part.positions) + np.array(offset)
        for part_index in sorted(tip)
    }
    welded = {part_index: _gap(shifted, body) < OFFSET_TOL for part_index, shifted in moved.items()}
    every = np.concatenate(list(moved.values()))
    seam = np.concatenate([shifted[welded[part_index]] for part_index, shifted in moved.items()])
    if not len(seam):
        return []
    axis = every.mean(axis=0) - seam.mean(axis=0)
    axis /= np.linalg.norm(axis) or 1.0
    return [
        part_index
        for part_index in sorted(tip)
        if welded[part_index].mean() >= CUT_WELD
        and _facing(moved[part_index], skinned[part_index].part.triangles, axis) >= CUT_FACING
    ]


def _gap(points: NDArray[np.float64], target: NDArray[np.float64]) -> NDArray[np.float64]:
    """Each point's distance to the nearest of `target`."""
    out: NDArray[np.float64] = np.sqrt(((points[:, None] - target[None]) ** 2).sum(axis=-1)).min(
        axis=1
    )
    return out


def _facing(
    positions: NDArray[np.float64], triangles: Sequence[Triangle], axis: NDArray[np.float64]
) -> float:
    """The area-weighted mean |cos| between the triangles' normals and `axis`."""
    triangle_array = np.array(triangles, dtype=np.intp).reshape(-1, 3)
    normals = np.cross(
        positions[triangle_array[:, 1]] - positions[triangle_array[:, 0]],
        positions[triangle_array[:, 2]] - positions[triangle_array[:, 0]],
    )
    area = np.linalg.norm(normals, axis=1).sum()
    return float(np.abs(normals @ axis).sum() / area) if area else 0.0


def split(
    influences: Sequence[Sequence[Sequence[Influence]]], tip: Tip | None
) -> tuple[list[int], list[int]]:
    """The parts, given as their vertices' influences, `build` puts in mesh 0 and in mesh 1:
    the body's and the `tip`'s (`tip_parts`), each in part order."""
    ends = [] if tip is None else tip_parts(influences, tip.joints)
    return [part_index for part_index in range(len(influences)) if part_index not in ends], ends


def build(skinned: Sequence[Skinned], scale: Vec3, *, tip: Tip | None) -> pmo.Pmo:
    """The MHFU PMO: mesh 0 holds the body; mesh 1, where the host's dropped tail draws from,
    the parts riding the `tip`'s chain (`split`; None for a rig without one): its material 0
    the tip's, 1 the cut face's (`cut_parts`; em75 hides it until the cut; a copy of 0 without
    one), then the tip's other textures. A group per part, one material per texture of a mesh
    in texture order, and positions quantised against `scale` (the donor's `Pmo.scale`). The
    parts that `glow` make a last mesh, drawn over the others.
    Vertex colours are not written."""
    kept, ends = split([skinned_part.influences for skinned_part in skinned], tip)
    cut = [] if tip is None else cut_parts(skinned, ends, tip.offset)
    if any(skinned[part_index].part.glow for part_index in ends):
        raise ValueError("a glowing part rides the tail tip, whose mesh is drawn opaque")
    body = [skinned[part_index] for part_index in kept if not skinned[part_index].part.glow]
    glowing = [skinned[part_index] for part_index in kept if skinned[part_index].part.glow]
    textures = sorted({skinned_part.part.texture for skinned_part in body})
    meshes = [[(skinned_part, textures.index(skinned_part.part.texture)) for skinned_part in body]]
    slots = [textures]
    if ends:
        plain = sorted(
            {skinned[part_index].part.texture for part_index in ends if part_index not in cut}
        )
        face = sorted({skinned[part_index].part.texture for part_index in cut})
        if len(face) > 1:
            raise ValueError(f"the cut face spans textures {face}; it takes one material")
        first = (plain or face)[0]
        slots.append([first, (face or plain)[0], *plain[1:]])
        rest = [first, -1, *plain[1:]]
        meshes.append(
            [
                (
                    skinned[part_index],
                    1 if part_index in cut else rest.index(skinned[part_index].part.texture),
                )
                for part_index in ends
            ]
        )
    states = [(LIGHTING, BLEND, SHADOW)] * len(meshes)
    if glowing:
        textures = sorted({skinned_part.part.texture for skinned_part in glowing})
        slots.append(textures)
        meshes.append(
            [(skinned_part, textures.index(skinned_part.part.texture)) for skinned_part in glowing]
        )
        states.append((GLOW_LIGHTING, GLOW_BLEND, GLOW_SHADOW))
    out: list[pmo.Mesh] = []
    materials: list[pmo.Material] = []
    for laid, textures, (lighting, blend, shadow) in zip(meshes, slots, states, strict=True):
        first = len(materials)
        materials += [
            pmo.Material(color=COLOR, shadow=shadow, texture=texture) for texture in textures
        ]
        groups = [
            group(skinned_part, scale, material_index) for skinned_part, material_index in laid
        ]
        out.append(
            pmo.Mesh(groups, list(range(first, len(materials))), lighting=lighting, blend=blend)
        )
    # the engine's cull sphere (Pmo.clip): 0 culls the model as a point near its feet
    return pmo.Pmo(out, materials, scale, max(scale))


def group(skinned: Skinned, scale: Vec3, material: int = 0) -> pmo.Group:
    """One group of `build`: the part quantised against `scale`, its palette patched from slot 0."""
    return pmo.Group(_block(skinned.part, scale, _weights(skinned)), material, _bones(skinned))


def rigid_group(part: Part, scale: Vec3, material: int = 0) -> pmo.Group:
    """`part` as a group no bone moves, as in an effect model: with the normals and the colours it
    has."""
    vtype = VertexType(
        texture=BITS16,
        color=COLOR_8888 if part.colors else NONE,
        normal=BITS8 if part.normals else NONE,
        position=BITS16,
    )
    vertices = quantize_vertices(
        vtype,
        part.positions,
        scale,
        normals=part.normals or None,
        uvs=part.uvs,
        colors=part.colors or None,
    )
    return pmo.Group(pmo.Block.build(vertices, part.triangles), material)


def _bones(skinned: Skinned) -> list[pmo.BoneSlot]:
    return [pmo.BoneSlot(slot, joint) for slot, joint in enumerate(palette(skinned))]


def _weights(skinned: Skinned) -> list[list[float]]:
    """Per vertex, a weight per joint of the palette."""
    joints = palette(skinned)
    if len(joints) > PALETTE:
        raise ValueError(f"a group blends {len(joints)} joints, more than the GE's {PALETTE}")
    slot_of = {joint: slot for slot, joint in enumerate(joints)}
    weights = []
    for row in skinned.influences:
        row_weights = [0.0] * len(joints)
        for joint, weight in row:
            if weight and joint in slot_of:
                row_weights[slot_of[joint]] += weight
        weights.append(row_weights)
    return weights


def _block(part: Part, scale: Vec3, weights: list[list[float]]) -> pmo.Block:
    vtype = VertexType(
        texture=BITS16, normal=BITS8, position=BITS16, weight=BITS8, weight_count=len(weights[0])
    )
    vertices = quantize_vertices(
        vtype,
        part.positions,
        scale,
        normals=part.normals or [NO_NORMAL] * len(part.positions),
        uvs=part.uvs,
        weights=weights,
    )
    return pmo.Block.build(vertices, part.triangles)
