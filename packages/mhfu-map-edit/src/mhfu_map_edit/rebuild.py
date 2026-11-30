# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""File edits: a stage PAC that changes size, for a repacked game rather than a running one."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

import numpy as np
from mhp_formats.fu.stage import Stage, Tri, build_hits
from mhp_formats.psp.ge import Command, Opcode, Prim
from mhp_formats.psp.strip import Stripper
from mhp_formats.psp.vtype import BITS8, BITS16, quantize

from mhfu_map_edit.file import TERRAIN, StageFile
from mhfu_map_edit.obj import ObjMesh

__all__ = [
    "grow",
    "rebuild",
]

Vec3 = tuple[float, float, float]


def rebuild(
    stage: Stage,
    extra: Sequence[Tri] = (),
    chunks: Iterable[int] | None = None,
    *,
    pad: float = 0.0,
    refit: bool = False,
) -> Stage:
    """The stage with the broadphase of `chunks` (all when None) rebuilt from the exact
    overlap, `extra` added to each; `refit` sizes the lattice to the triangles."""
    coll = stage.collision
    if coll is None:
        raise ValueError("the stage has no collision")
    which = set(range(len(coll.chunks)) if chunks is None else chunks)
    if not which <= set(range(len(coll.chunks))):
        raise ValueError(f"no collision chunk {sorted(which)}")
    out = []
    for chunk_index, chunk in enumerate(coll.chunks):
        if chunk_index in which:
            tris = [*chunk.tris, *extra]
            chunk = build_hits(tris, None if refit else chunk.grid, chunk.cell, chunk.origin, pad)
        out.append(chunk)
    return replace(stage, collision=replace(coll, chunks=out))


def grow(
    stage: StageFile, sub: int, mesh: ObjMesh, group: int | None = None, *, solid: int | None = None
) -> tuple[Stage, str]:
    """The stage with `mesh` added to a group (the nearest when None): new vertices, each lit
    like its nearest neighbour, drawn by one triangle list after the group's last PRIM (before
    the list's closing OFFSETADDR, past which a draw finds no vertices). `solid` adds the same
    triangles to that collision chunk."""
    pmo = stage.pmo(sub)
    if pmo is None:
        raise ValueError(f"{stage.label} sub {sub} holds no PMO")
    if not mesh.triangles:
        raise ValueError("the mesh has no faces")
    groups = pmo.groups()
    if group is None:
        centre = np.mean(np.asarray(mesh.positions), axis=0)
        drawn = [group_index for group_index, grp in enumerate(groups) if len(grp.block.vertices)]
        group = min(drawn, key=lambda group: _nearest(pmo.positions(group), centre)[1])
    block = groups[group].block
    if sum(grp.block is block for grp in groups) > 1:
        raise ValueError(f"group {group} shares its block with another group")
    vertices = block.vertices
    if not len(vertices) or vertices.vtype.index not in (BITS8, BITS16):
        raise ValueError(f"group {group} draws no indexed vertices to grow")
    have = pmo.positions(group)
    base = len(vertices)
    rows = quantize(mesh.positions, pmo.scale, vertices.vtype.layout.position)
    uvs = None
    if mesh.uvs is not None and vertices.vtype.layout.texture is not None:
        uvs = quantize(mesh.uvs, (1.0, 1.0), vertices.vtype.layout.texture)
    per = len(vertices.padding) // base
    for index, point in enumerate(mesh.positions):
        src = _nearest(have, point)[0]
        for name in ("weight", "texture", "normal"):
            column = getattr(vertices, name)
            if column:
                column.append(column[src])
        if vertices.color:
            vertices.color.append(vertices.color[src])
        vertices.position.append(rows[index])
        if uvs is not None:
            vertices.texture[-1] = uvs[index]
        if per:
            vertices.padding += vertices.padding[src * per : (src + 1) * per]
    if len(vertices) > 0x100 and vertices.vtype.index == BITS8:
        vertices.vtype = replace(vertices.vtype, index=BITS16)
    if len(vertices) > 0x10000:
        raise ValueError(f"group {group} would hold {len(vertices)} vertices, past 16-bit indices")
    prims = [index for index, command in enumerate(block.commands) if command.opcode == Opcode.PRIM]
    command_index = prims[-1] + 1 if prims else len(block.commands) - 1
    face = next(
        (
            command.arg & 1
            for command in reversed(block.commands[:command_index])
            if command.opcode == Opcode.FFACE
        ),
        0,
    )
    shifted = [
        (first + base, second + base, third + base) for first, second, third in mesh.triangles
    ]
    tris = Stripper(shifted).loose(len(shifted), face)
    block.commands.insert(command_index, Command.prim(Prim.TRIANGLES, 3 * len(tris)))
    block.indices += [vertex_index for triangle in tris for vertex_index in triangle]
    data = pmo.to_bytes()
    stage_data = stage.stage
    edited = (
        replace(stage_data, terrain=data) if sub == TERRAIN else replace(stage_data, props=data)
    )
    line = (
        f"{stage.label} sub {sub} g{group}: {base} -> {len(vertices)} vertices, +{len(tris)} faces"
    )
    if solid is not None:
        extra = [Tri.from_verts(*corners) for corners in mesh.corners()]
        edited = rebuild(edited, extra, [solid])
        line += f", +{len(extra)} collision triangles in chunk {solid}"
    return edited, line


def _nearest(points: Sequence[Vec3], point: Sequence[float]) -> tuple[int, float]:
    distances = ((np.asarray(points, np.float64) - np.asarray(point, np.float64)) ** 2).sum(axis=1)
    nearest = int(np.argmin(distances))
    return nearest, float(distances[nearest])
