# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The mesh half of an edit list: a stage PMO with the list's mesh ops applied, resident-safe.

The engine compiles the visible mesh when an area loads but reads the group table while it
draws, so bytes for a resident PAC keep their length and move no block: ops only rewrite
vertices, indices and materials, and never add a GE command (a new PRIM does not draw).
Growing a group is a file edit (`rebuild.grow`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from mhfu.findings import Finding, Level
from mhp_formats.pmo import Block, Pmo
from mhp_formats.psp.vtype import quantize

from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.file import MESHES, StageFile
from mhfu_map_edit.obj import ObjMesh, read_obj

__all__ = [
    "MeshEdit",
    "budget",
    "diff_runs",
    "edit",
    "edits",
    "remesh",
    "select",
    "transform_matrix",
]

Vec3 = tuple[float, float, float]


@dataclass
class MeshEdit:
    """`data` is entry `sub` of the stage with the ops applied, laid out over the shipped one."""

    stage: int
    sub: int
    original: bytes
    data: bytes
    applied: int = 0
    """Ops that acted on this PMO."""
    moved: list[int] = field(default_factory=list)
    """Groups whose block had to move: writing these bytes into a resident PAC corrupts it."""
    log: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def safe(self) -> bool:
        """Same length and no block moved, so the group table is the shipped one."""
        return len(self.data) == len(self.original) and not self.moved

    def runs(self, gap: int = 0) -> list[tuple[int, int]]:
        return diff_runs(self.data, self.original, gap)


def diff_runs(new: bytes, old: bytes, gap: int = 0) -> list[tuple[int, int]]:
    """(offset, length) where `new` differs from `old`, joining runs at most `gap` apart: a
    debugger write costs a round trip, so a few long writes beat many short ones."""
    if len(new) != len(old):
        raise ValueError(f"{len(new)} bytes against {len(old)}")
    differs = np.frombuffer(new, np.uint8) != np.frombuffer(old, np.uint8)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], differs.view(np.int8), [0]))))
    out: list[tuple[int, int]] = []
    for start, end in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
        if out and start - (out[-1][0] + out[-1][1]) <= gap:
            out[-1] = (out[-1][0], end - out[-1][0])
        else:
            out.append((start, end - start))
    return out


def transform_matrix(operation: stage_ops.EditOperation) -> np.ndarray:
    """The 4x4 of a `transform` op: its `matrix` (row-major), else
    T(by) T(pivot) R S T(-pivot) with R the rotations about x, then y, then z, in degrees."""
    if "matrix" in operation:
        return np.array(operation["matrix"], np.float64).reshape(4, 4)
    pivot = np.asarray(operation.get("pivot", (0, 0, 0)), np.float64)
    angle_x, angle_y, angle_z = (
        math.radians(degrees) for degrees in operation.get("rotate", (0, 0, 0))
    )
    cos_x, sin_x, cos_y, sin_y, cos_z, sin_z = (
        trig(angle) for angle in (angle_x, angle_y, angle_z) for trig in (math.cos, math.sin)
    )
    rotation_x = np.array([[1, 0, 0], [0, cos_x, -sin_x], [0, sin_x, cos_x]])
    rotation_y = np.array([[cos_y, 0, sin_y], [0, 1, 0], [-sin_y, 0, cos_y]])
    rotation_z = np.array([[cos_z, -sin_z, 0], [sin_z, cos_z, 0], [0, 0, 1]])
    linear = (
        rotation_z
        @ rotation_y
        @ rotation_x
        @ np.diag(np.asarray(operation.get("scale", (1, 1, 1)), np.float64))
    )
    matrix = np.eye(4)
    matrix[:3, :3] = linear
    matrix[:3, 3] = np.asarray(operation.get("by", (0, 0, 0)), np.float64) + pivot - linear @ pivot
    return matrix


def select(operation: stage_ops.EditOperation, positions: Sequence[Vec3]) -> list[int]:
    """The vertices an op's selector names: explicit ids, or those inside its sphere or box."""
    if "vertices" in operation:
        return [index for index in operation["vertices"] if 0 <= index < len(positions)]
    if "sphere" in operation:
        center_x, center_y, center_z, radius = operation["sphere"]
        return [
            index
            for index, (x, y, z) in enumerate(positions)
            if (x - center_x) ** 2 + (y - center_y) ** 2 + (z - center_z) ** 2 <= radius * radius
        ]
    if "box" in operation:
        min_x, min_y, min_z, max_x, max_y, max_z = operation["box"]
        return [
            index
            for index, (x, y, z) in enumerate(positions)
            if min_x <= x <= max_x and min_y <= y <= max_y and min_z <= z <= max_z
        ]
    return []


def edits(
    stage: StageFile, ops: Sequence[stage_ops.EditOperation], base_dir: Path
) -> dict[int, MeshEdit]:
    """An edit of each PMO the list touches."""
    return {
        sub: edit(stage, sub, ops, base_dir)
        for sub in MESHES
        if any(stage_ops.sub_of(operation) == sub for operation in ops)
    }


def edit(
    stage: StageFile, sub: int, ops: Sequence[stage_ops.EditOperation], base_dir: Path
) -> MeshEdit:
    """Apply the list's ops on PMO `sub`, in order. An op a writer refuses is skipped with an
    error finding; the rest still apply."""
    original = stage.entry(sub)
    pmo = stage.pmo(sub)
    out = MeshEdit(stage.number, sub, original, original)
    if pmo is None:
        out.findings.append(
            Finding("error", "no-pmo", f"sub {sub} holds no PMO", f"{stage.label} sub {sub}")
        )
        return out
    run = _Run(stage, pmo, out, base_dir)
    for index, operation in enumerate(ops):
        if stage_ops.sub_of(operation) == sub:
            run.apply(index, operation)
    out.data, out.moved = pmo.to_bytes_inplace(original)
    if run.shapes != run.shape():
        out.moved = sorted(set(out.moved) | run.reshaped())
    if out.moved:
        out.findings.append(
            Finding(
                "error",
                "not-resident-safe",
                f"groups {out.moved} would move: the bytes cannot go into a running game",
                f"{stage.label} sub {sub}",
            )
        )
    return out


class _Run:
    """One pass of a list over one PMO; positions compose from op to op as floats."""

    def __init__(self, stage: StageFile, pmo: Pmo, out: MeshEdit, base_dir: Path) -> None:
        self.stage, self.pmo, self.out, self.base_dir = stage, pmo, out, base_dir
        self.groups = pmo.groups()
        self.current: dict[int, list[Vec3]] = {}
        self.shapes = self.shape()
        self.operation_index = 0

    def shape(self) -> dict[int, tuple[int, int]]:
        """Per block, what places its buffers: the command and vertex counts."""
        return {
            id(group.block): (len(group.block.commands), len(group.block.vertices))
            for group in self.groups
        }

    def reshaped(self) -> set[int]:
        now = self.shape()
        return {
            index
            for index, group in enumerate(self.groups)
            if now[id(group.block)] != self.shapes[id(group.block)]
        }

    def apply(self, index: int, operation: stage_ops.EditOperation) -> None:
        kind, group_index = operation["op"], operation["group"]
        self.operation_index = index
        if why := stage_ops.malformed(operation):
            self._say("error", "refused", f"{kind}: {why}")
            return
        if not 0 <= group_index < len(self.groups):
            self._say(
                "error",
                "refused",
                f"sub {self.out.sub} has no group {group_index} ({len(self.groups)})",
            )
            return
        block = self.groups[group_index].block
        if block.vertices.vtype.through or block.vertices.vtype.morph_count != 1:
            self._say(
                "error", "refused", f"group {group_index} draws screen-space or morphing vertices"
            )
            return
        try:
            line = getattr(self, f"_{kind}")(operation, group_index, block)
        except (ValueError, OSError) as error:
            self._say("error", "refused", f"{kind} g{group_index}: {error}")
            return
        self.out.applied += 1
        self.out.log.append(f"{stage_ops.place(self.stage.label, index)}: {line}")

    def _say(self, level: Level, code: str, message: str) -> None:
        where, target = (
            stage_ops.place(self.stage.label, self.operation_index),
            (self.stage.number, self.operation_index),
        )
        self.out.findings.append(Finding(level, code, message, where, target))

    @property
    def scale(self) -> Vec3:
        return self.pmo.scale

    def positions(self, block: Block) -> list[Vec3]:
        if id(block) not in self.current:
            self.current[id(block)] = [
                (x, y, z) for x, y, z in block.vertices.positions(self.scale)
            ]
        return self.current[id(block)]

    def place(self, block: Block, moves: dict[int, Vec3]) -> None:
        """Write positions, keeping the floats for the next op."""
        rows = quantize(list(moves.values()), self.scale, block.vertices.vtype.layout.position)
        current = self.positions(block)
        for (vertex_index, xyz), row in zip(moves.items(), rows, strict=True):
            block.vertices.position[vertex_index] = row
            current[vertex_index] = xyz

    def _counts(self, block: Block, chosen: set[int]) -> str:
        """How many faces the selection holds whole, and how many it cuts (those stretch)."""
        faces = [triangle for triangle in block.triangles() if len(set(triangle)) == 3]
        inside = [sum(vertex in chosen for vertex in triangle) for triangle in faces]
        whole, cut = inside.count(3), sum(0 < inside_count < 3 for inside_count in inside)
        return f"{whole} faces whole, {cut} straddling" + ("  (these stretch)" if cut else "")

    def _select(
        self, operation: stage_ops.EditOperation, group_index: int, positions: Sequence[Vec3]
    ) -> list[int]:
        chosen = select(operation, positions)
        past = len(operation["vertices"]) - len(chosen) if "vertices" in operation else 0
        if past:
            vertex_count = len(positions)
            self._say(
                "error",
                "vertex-range",
                f"{past} vertex ids past g{group_index}'s {vertex_count} vertices",
            )
        return chosen

    def _transform(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        positions = self.positions(block)
        chosen = self._select(operation, group_index, positions)
        matrix = transform_matrix(operation)
        pts = np.asarray([positions[index] for index in chosen], np.float64).reshape(-1, 3)
        moved = pts @ matrix[:3, :3].T + matrix[:3, 3]
        self.place(
            block,
            {index: (x, y, z) for index, (x, y, z) in zip(chosen, moved.tolist(), strict=True)},
        )
        return (
            f"transform g{group_index} {len(chosen)} vertices, {self._counts(block, set(chosen))}"
        )

    def _move(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        positions = self.positions(block)
        chosen = self._select(operation, group_index, positions)
        delta_x, delta_y, delta_z = operation["by"]
        self.place(
            block,
            {
                index: (
                    positions[index][0] + delta_x,
                    positions[index][1] + delta_y,
                    positions[index][2] + delta_z,
                )
                for index in chosen
            },
        )
        return (
            f"move g{group_index} {len(chosen)} vertices by {operation['by']}, "
            f"{self._counts(block, set(chosen))}"
        )

    def _obj(self, operation: stage_ops.EditOperation) -> ObjMesh:
        mesh = read_obj(self.base_dir / operation["obj"])
        if not mesh.triangles:
            raise ValueError(f"{operation['obj']} has no faces")
        return mesh

    def _pack_into(
        self,
        operation: stage_ops.EditOperation,
        group_index: int,
        block: Block,
        prims: Iterable[int] | None,
        *,
        uv: str | None,
        reindex: bool,
        collapse: bool,
    ) -> str:
        """`uv` None takes the OBJ's UVs when it has them, else keeps the slots'."""
        mesh = self._obj(operation)
        uvs = self._uvs(operation, uv or ("obj" if mesh.uvs is not None else "keep"), mesh, block)
        colour = operation.get("colour")
        color = (*colour, 255)[:4] if colour is not None else None
        chosen = sorted(set(prims)) if prims is not None else None
        result = block.pack(
            mesh.positions,
            mesh.triangles,
            self.scale,
            chosen,
            reindex=reindex,
            collapse=collapse,
            uvs=uvs,
            color=color,
        )
        self.current.pop(id(block), None)
        if result.left:
            triangle_count = len(mesh.triangles)
            self._say(
                "error",
                "did-not-fit",
                f"{result.left} of {triangle_count} triangles did not fit g{group_index}",
            )
        skipped = (
            f", {result.skipped} primitives skipped (shared vertices)" if result.skipped else ""
        )
        return (
            f"{operation['op']} g{group_index} {result.triangles} triangles into {result.used} of "
            f"{result.prims} primitives, "
            f"{result.left} left over{skipped}"
        )

    def _uvs(
        self, operation: stage_ops.EditOperation, uv_mode: str, mesh: ObjMesh, block: Block
    ) -> list[tuple[float, float]] | None:
        if block.vertices.vtype.layout.texture is None or uv_mode == "keep":
            return None
        if uv_mode == "obj":
            if mesh.uvs is None:
                self._say(
                    "warning", "no-uv", f"{operation['obj']} has no UVs; the slots keep theirs"
                )
            return mesh.uvs
        # planar: the shape's two widest axes onto the box of texels the group already uses
        low = [min(point[axis] for point in mesh.positions) for axis in range(3)]
        high = [max(point[axis] for point in mesh.positions) for axis in range(3)]
        extent = [high[axis] - low[axis] for axis in range(3)]
        first_axis, second_axis = sorted(range(3), key=lambda axis: -extent[axis])[:2]
        have = block.vertices.uvs()
        if not have:
            return [
                (
                    (point[first_axis] - low[first_axis]) / (extent[first_axis] or 1.0),
                    (point[second_axis] - low[second_axis]) / (extent[second_axis] or 1.0),
                )
                for point in mesh.positions
            ]
        min_tex_u, max_tex_u = min(tex_u for tex_u, _ in have), max(tex_u for tex_u, _ in have)
        min_tex_v, max_tex_v = min(tex_v for _, tex_v in have), max(tex_v for _, tex_v in have)
        return [
            (
                min_tex_u
                + (point[first_axis] - low[first_axis])
                / (extent[first_axis] or 1.0)
                * (max_tex_u - min_tex_u),
                min_tex_v
                + (point[second_axis] - low[second_axis])
                / (extent[second_axis] or 1.0)
                * (max_tex_v - min_tex_v),
            )
            for point in mesh.positions
        ]

    def _pack(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        prims: Iterable[int] | None = operation.get("prims")
        if prims is None and ("first" in operation or "count" in operation):
            span_count = len(block.spans())
            first = operation.get("first", 0)
            count = operation.get("count")
            prims = range(
                min(first, span_count),
                span_count if count is None else min(span_count, first + count),
            )
        return self._pack_into(
            operation,
            group_index,
            block,
            prims,
            uv=operation.get("uv", "keep"),
            reindex=operation.get("reindex", True),
            collapse=operation.get("collapse", True),
        )

    def _sculpt(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        """Positions only, from primitive `first` on: no index or command word changes."""
        span_count = len(block.spans())
        return self._pack_into(
            operation,
            group_index,
            block,
            range(min(operation.get("first", 0), span_count), span_count),
            uv="keep",
            reindex=False,
            collapse=operation.get("collapse", True),
        )

    def _replace(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        """The whole group becomes the OBJ, packed into its own primitives."""
        return self._pack_into(
            operation, group_index, block, None, uv=operation.get("uv"), reindex=True, collapse=True
        )

    def _clear(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        if operation.get("prims") is not None:
            cleared_count = block.clear_prims(operation["prims"])
            return (
                f"clear g{group_index} {cleared_count} of {len(block.spans())} primitives collapsed"
            )
        block.clear(keep_layout=True)
        return f"clear g{group_index} draws nothing"

    def _material(self, operation: stage_ops.EditOperation, group_index: int, block: Block) -> str:
        if "mat" in operation:
            if not operation["mat"] < len(self.pmo.materials):
                raise ValueError(
                    f"material {operation['mat']} is outside the {len(self.pmo.materials)}"
                )
            mat = self.pmo.materials[operation["mat"]]
        else:
            found = self.pmo.material(group_index)
            if found is None:
                raise ValueError("its material cannot be resolved; pass `mat`")
            mat = found
        if "rgba" in operation:
            mat.color = int.from_bytes(bytes(operation["rgba"]), "little")
        if "ambient" in operation:
            mat.shadow = int.from_bytes(bytes(operation["ambient"]), "little")
        if "texture" in operation:
            mat.texture = operation["texture"]
        index = next(index for index, material in enumerate(self.pmo.materials) if material is mat)
        return (
            f"material g{group_index} -> record {index}: color {mat.color:08X} texture "
            f"{mat.texture}"
        )


def budget(stage: StageFile, sub: int) -> list[tuple[int, int, int, int, int]]:
    """Per group: (group, primitives, index slots, triangles `pack` can draw, free vertices)."""
    pmo = stage.pmo(sub)
    if pmo is None:
        return []
    return [(group_index, *grp.block.budget()) for group_index, grp in enumerate(pmo.groups())]


def remesh(stage: StageFile, sub: int, positions: dict[int, Sequence[Vec3]]) -> MeshEdit:
    """Every vertex of the named groups moved to a new position, in buffer order."""
    pmo = stage.pmo(sub)
    original = stage.entry(sub)
    if pmo is None:
        raise ValueError(f"{stage.label} sub {sub} holds no PMO")
    out = MeshEdit(stage.number, sub, original, original)
    for group_index, rows in positions.items():
        vertices = pmo.groups()[group_index].block.vertices
        if len(rows) != len(vertices):
            raise ValueError(f"group {group_index} has {len(vertices)} vertices, not {len(rows)}")
        vertices.position = quantize(rows, pmo.scale, vertices.vtype.layout.position)
        out.applied += 1
    out.data, out.moved = pmo.to_bytes_inplace(original)
    return out
