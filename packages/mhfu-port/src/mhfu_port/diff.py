# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A structural diff of two MHFU monster PACs: what differs in the model, and what differs only
in how the bytes are laid out.

PMO groups are matched by index. Inside a group a vertex is identified by its position: two
vertices within `STEPS` quantisation steps are the same point, so a re-ordered or re-indexed
vertex buffer is not a difference. Old and new vertices of one point pair up by their other
attributes; triangles compare as multisets of points, so re-packed strips are not a difference
either.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from itertools import zip_longest
from typing import Any

import numpy as np
from mhp_formats import FormatError, fu, pmo
from mhp_formats.anim import Clip, Keyframe, Stream, Track
from mhp_formats.pac import Pac
from mhp_formats.psp.ge import Opcode
from mhp_formats.psp.vtype import Vertices
from mhp_formats.skeleton import Skeleton
from numpy.typing import NDArray

from .model import ANIMATION, MODEL, SKELETON, TEXTURES

__all__ = ["diff"]

KINDS = (
    "pac.entries",
    "pac.align",
    "pac.tail",
    "pac.entry",
    "skeleton.bones",
    "skeleton.parent",
    "skeleton.position",
    "skeleton.stream",
    "skeleton.kind",
    "skeleton.links",
    "skeleton.bind",
    "skeleton.params",
    "skeleton.tail",
    "pmo.groups",
    "pmo.mesh",
    "pmo.vertices",
    "pmo.positions",
    "pmo.normals",
    "pmo.uvs",
    "pmo.colors",
    "pmo.weights",
    "pmo.triangles.missing",
    "pmo.triangles.added",
    "pmo.triangles.mirrored",
    "pmo.triangles.duplicated",
    "pmo.material",
    "pmo.texture",
    "pmo.layout",
    "tmh",
    "anim.streams",
    "anim.clip.missing",
    "anim.clip.added",
    "anim.tracks",
    "anim.channels",
    "anim.keyframes",
    "anim.loop",
    "anim.loop_start",
    "anim.layout",
)
"""Every finding kind. `missing` is in OLD only, `added` in NEW only."""

STEPS = 2.5
"""Positions this many quantisation steps apart (per axis) are the same point."""

Floats = NDArray[np.float64]


@dataclass(frozen=True)
class Finding:
    kind: str
    """One of `KINDS`."""
    where: tuple[int, ...] = ()
    """Bone; group; `(stream, slot)`; entry; empty for a whole part."""
    count: int = 1
    """How many items differ: vertices, triangles, keyframes, bones."""
    detail: str = ""
    layout: bool = False
    """Only the bytes differ, not the model they decode to."""

    def place(self) -> str:
        part = self.kind.split(".")[0]
        if not self.where:
            return part
        mark = {"skeleton": "b", "pmo": "g", "anim": "s", "pac": "e"}.get(part, "")
        return mark + "/".join(map(str, self.where))


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.findings)

    def counts(self) -> dict[str, int]:
        """Findings per kind."""
        return dict(Counter(finding.kind for finding in self.findings))

    def groups(self) -> dict[int, list[Finding]]:
        """PMO findings per group."""
        out: dict[int, list[Finding]] = {}
        for finding in self.findings:
            if finding.kind.startswith("pmo.") and finding.where:
                out.setdefault(finding.where[0], []).append(finding)
        return out

    def clips(self) -> dict[tuple[int, int], list[Finding]]:
        """Animation findings per `(stream, slot)`."""
        out: dict[tuple[int, int], list[Finding]] = {}
        for finding in self.findings:
            if finding.kind.startswith("anim.") and len(finding.where) >= 2:
                out.setdefault((finding.where[0], finding.where[1]), []).append(finding)
        return out

    def text(self, limit: int = 12) -> str:
        """Per kind: findings, items, and up to `limit` places with their detail, a whole part's
        first."""
        model = [finding for finding in self.findings if not finding.layout]
        if not self.findings:
            return "no differences"
        lines = [f"{len(model)} model findings, {len(self.findings) - len(model)} layout-only"]
        for layout in (False, True):
            by_kind: dict[str, list[Finding]] = {}
            for finding in self.findings:
                if finding.layout == layout:
                    by_kind.setdefault(finding.kind, []).append(finding)
            if by_kind:
                lines.append("layout only:" if layout else "model:")
            for kind, found in by_kind.items():
                items = sum(finding.count for finding in found)
                lines.append(f"  {kind}: {len(found)} findings, {items} items")
                for finding in sorted(found, key=lambda finding: bool(finding.where))[:limit]:
                    lines.append(
                        f"    {finding.place()}: {finding.detail}"
                        if finding.detail
                        else f"    {finding.place()}"
                    )
                if len(found) > limit:
                    lines.append(f"    ... {len(found) - limit} more")
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {"counts": self.counts(), "findings": [asdict(finding) for finding in self.findings]}


def diff(old: bytes, new: bytes) -> Report:
    """Two monster PACs, entry by entry: skeleton, PMO, TMH, animation, the rest as bytes."""
    old_pac, new_pac = Pac.from_bytes(old), Pac.from_bytes(new)
    out: list[Finding] = []
    if len(old_pac.entries) != len(new_pac.entries):
        out.append(
            Finding("pac.entries", detail=f"{len(old_pac.entries)} -> {len(new_pac.entries)}")
        )
    if old_pac.align != new_pac.align:
        out.append(Finding("pac.align", detail=f"{old_pac.align} -> {new_pac.align}"))
    if old_pac.tail != new_pac.tail:
        out.append(Finding("pac.tail", detail=f"{len(old_pac.tail)} -> {len(new_pac.tail)} bytes"))
    parts: dict[int, Callable[[bytes, bytes], list[Finding]]] = {
        SKELETON: _skeleton,
        MODEL: _model,
        TEXTURES: _textures,
        ANIMATION: _animation,
    }
    for entry_index, (old_entry, new_entry) in enumerate(
        zip(old_pac.entries, new_pac.entries, strict=False)
    ):
        if old_entry == new_entry:
            continue
        compare = parts.get(entry_index)
        if compare is None:
            out.append(
                Finding(
                    "pac.entry",
                    (entry_index,),
                    detail=f"{len(old_entry)} -> {len(new_entry)} bytes",
                )
            )
            continue
        try:
            found = compare(old_entry, new_entry)
        except FormatError as error:
            found = [Finding("pac.entry", (entry_index,), detail=f"does not decode: {error}")]
        out += found or [Finding("pac.entry", (entry_index,), detail="bytes differ", layout=True)]
    return Report(out)


def _textures(old: bytes, new: bytes) -> list[Finding]:
    return [Finding("tmh", detail=f"{len(old)} -> {len(new)} bytes")]


# skeleton ------------------------------------------------------------------------------------


def _skeleton(old: bytes, new: bytes) -> list[Finding]:
    old_skeleton, new_skeleton = Skeleton.from_bytes(old), Skeleton.from_bytes(new)
    out = []
    if len(old_skeleton.bones) != len(new_skeleton.bones):
        out.append(
            Finding(
                "skeleton.bones", detail=f"{len(old_skeleton.bones)} -> {len(new_skeleton.bones)}"
            )
        )
    for bone_index, (old_bone, new_bone) in enumerate(
        zip(old_skeleton.bones, new_skeleton.bones, strict=False)
    ):
        fields = {
            "skeleton.parent": (old_bone.parent, new_bone.parent),
            "skeleton.position": (old_bone.position, new_bone.position),
            "skeleton.stream": (old_bone.stream, new_bone.stream),
            "skeleton.kind": (old_bone.kind, new_bone.kind),
            "skeleton.links": (
                (old_bone.child, old_bone.sibling, old_bone.link),
                (new_bone.child, new_bone.sibling, new_bone.link),
            ),
            "skeleton.bind": (
                (old_bone.rotation, old_bone.scale, old_bone.name),
                (new_bone.rotation, new_bone.scale, new_bone.name),
            ),
        }
        for kind, (old_value, new_value) in fields.items():
            if old_value != new_value:
                out.append(Finding(kind, (bone_index,), detail=f"{old_value} -> {new_value}"))
    head = (
        (old_skeleton.params, old_skeleton.params_count, old_skeleton.magic),
        (new_skeleton.params, new_skeleton.params_count, new_skeleton.magic),
    )
    if head[0] != head[1]:
        out.append(Finding("skeleton.params", detail=f"{head[0]} -> {head[1]}"))
    if old_skeleton.tail != new_skeleton.tail:
        out.append(
            Finding(
                "skeleton.tail",
                detail=f"{len(old_skeleton.tail)} -> {len(new_skeleton.tail)} bytes",
            )
        )
    return out


# model ---------------------------------------------------------------------------------------


@dataclass
class _Group:
    """One group's vertices as arrays, and its triangles."""

    positions: Floats
    step: Floats
    normals: Floats
    uvs: Floats
    colors: Floats
    weights: list[dict[int, float]]
    triangles: list[tuple[int, int, int]]
    layout: dict[str, object]

    @classmethod
    def read(cls, model: pmo.Pmo, group_index: int) -> _Group:
        group, mesh = model.groups()[group_index], model.mesh_of(group_index)
        vertices = group.block.vertices
        vertex_type = vertices.vtype
        vertex_count = len(vertices)
        positions = _rows(model.positions(group_index), vertex_count)
        if vertex_type.layout.position.codes[0] == "f":
            step = np.full(3, 1e-6) * np.maximum(np.abs(positions).max(initial=1.0), 1.0)
        else:
            unit = Vertices(vertex_type, position=[(1, 1, 1)]).positions(
                model.scale_of(group_index)
            )[0]
            step = np.abs(np.array(unit, dtype=np.float64))
        weights: list[dict[int, float]] = []
        for vertex_influences in model.influences(group_index):
            vertex_weights: dict[int, float] = {}
            for joint, weight in vertex_influences:
                if weight and joint >= 0:
                    vertex_weights[joint] = vertex_weights.get(joint, 0.0) + weight
            weights.append(vertex_weights)
        prims = [command for command in group.block.commands if command.opcode == Opcode.PRIM]
        return cls(
            positions=positions,
            step=step,
            normals=_rows(vertices.normals(), vertex_count),
            uvs=_rows(vertices.uvs(), vertex_count) * (mesh.uv_scale if vertices.texture else 1.0),
            colors=_rows(vertices.colors(), vertex_count),
            weights=weights,
            triangles=model.triangles(group_index),
            layout={
                "vtype": f"{vertex_type.to_word():#08x}",
                "prims": len(prims),
                "prim types": sorted({command.arg >> 16 & 7 for command in prims}),
                "indices": len(group.block.indices),
                "vertex bytes": vertex_count * vertex_type.stride,
                "commands": len(group.block.commands),
                "uv scale": mesh.uv_scale,
                "palette": len(group.bones),
            },
        )


def _rows(rows: Sequence[Sequence[float]], width: int) -> Floats:
    """`width` rows as an array, `(n, 0)` for an attribute the vertices lack."""
    array = np.array(rows, dtype=np.float64)
    return array.reshape(width, -1) if array.size else np.zeros((width, 0))


def _model(old: bytes, new: bytes) -> list[Finding]:
    old_model, new_model = pmo.Pmo.from_bytes(old), pmo.Pmo.from_bytes(new)
    out = []
    old_groups, new_groups = old_model.groups(), new_model.groups()
    if len(old_groups) != len(new_groups):
        out.append(
            Finding(
                "pmo.groups",
                count=abs(len(old_groups) - len(new_groups)),
                detail=f"{len(old_groups)} -> {len(new_groups)}",
            )
        )
    for group_index in range(min(len(old_groups), len(new_groups))):
        out += _group(old_model, new_model, group_index)
    layout = []
    for name, old_value, new_value in (
        ("bytes", len(old), len(new)),
        ("scale", old_model.scale, new_model.scale),
        ("clip", old_model.clip, new_model.clip),
        ("meshes", len(old_model.meshes), len(new_model.meshes)),
        ("materials", len(old_model.materials), len(new_model.materials)),
        ("canonical", _canonical(old_model, old), _canonical(new_model, new)),
    ):
        if old_value != new_value:
            layout.append(f"{name} {old_value} -> {new_value}")
    if layout:
        out.append(Finding("pmo.layout", detail=", ".join(layout), layout=True))
    return out


def _canonical(model: pmo.Pmo, data: bytes) -> bool:
    """Laid out as mhp-formats writes it: lists and buffers 16-aligned."""
    return model.to_bytes() == data


def _group(old_model: pmo.Pmo, new_model: pmo.Pmo, group_index: int) -> list[Finding]:
    old_group, new_group = _Group.read(old_model, group_index), _Group.read(new_model, group_index)
    out = []
    where = (group_index,)
    old_material, new_material = old_model.material(group_index), new_model.material(group_index)
    if _material(old_material) != _material(new_material):
        out.append(
            Finding(
                "pmo.material",
                where,
                detail=f"{_material(old_material)} -> {_material(new_material)}",
            )
        )
    old_texture, new_texture = (
        None if material is None else material.texture for material in (old_material, new_material)
    )
    if old_texture != new_texture:
        out.append(Finding("pmo.texture", where, detail=f"{old_texture} -> {new_texture}"))
    old_mesh, new_mesh = old_model.mesh_of(group_index), new_model.mesh_of(group_index)
    if (old_mesh.lighting, old_mesh.blend) != (new_mesh.lighting, new_mesh.blend):
        detail = f"lighting/blend {old_mesh.lighting:#x}/{old_mesh.blend:#x} -> "
        out.append(
            Finding(
                "pmo.mesh", where, detail=detail + f"{new_mesh.lighting:#x}/{new_mesh.blend:#x}"
            )
        )

    tol = STEPS * np.maximum(old_group.step, new_group.step)
    point, pairs = _match(old_group, new_group, tol)
    old_count, new_count = len(old_group.positions), len(new_group.positions)
    paired = len(pairs)
    if old_count != new_count or paired != old_count:
        detail = (
            f"{old_count} -> {new_count}, {old_count - paired} old and {new_count - paired} "
            "new without a match"
        )
        out.append(Finding("pmo.vertices", where, max(old_count, new_count) - paired, detail))
    if pairs:
        x_indices = np.array([x_vertex for x_vertex, _ in pairs])
        y_indices = np.array([y_vertex for _, y_vertex in pairs])
        out += _positions(old_group, new_group, x_indices, y_indices, where)
        out += _vectors(
            "pmo.normals", old_group.normals, new_group.normals, x_indices, y_indices, where
        )
        out += _vectors("pmo.uvs", old_group.uvs, new_group.uvs, x_indices, y_indices, where)
        out += _vectors(
            "pmo.colors", old_group.colors, new_group.colors, x_indices, y_indices, where
        )
        out += _weights(old_group, new_group, pairs, where)
    out += _triangles(old_group, new_group, point, where)
    if old_group.layout != new_group.layout:
        changed = [
            f"{key} {old_group.layout[key]} -> {new_group.layout[key]}"
            for key in old_group.layout
            if old_group.layout[key] != new_group.layout[key]
        ]
        out.append(Finding("pmo.layout", where, detail=", ".join(changed), layout=True))
    return out


def _material(material: pmo.Material | None) -> str:
    return "none" if material is None else f"{material.color:08x}/{material.shadow:08x}"


def _match(
    old_group: _Group, new_group: _Group, tol: Floats
) -> tuple[NDArray[np.intp], list[tuple[int, int]]]:
    """The point of every vertex (old ones first, then new ones), and old-new vertex pairs."""
    old_count = len(old_group.positions)
    point = _points(np.concatenate([old_group.positions, new_group.positions]), tol)
    candidates = []
    for old_vertex in range(old_count):
        for new_vertex in np.flatnonzero(point[old_count:] == point[old_vertex]):
            candidates.append(
                (
                    _distance(old_group, new_group, old_vertex, int(new_vertex)),
                    abs(old_vertex - int(new_vertex)),
                    old_vertex,
                    int(new_vertex),
                )
            )
    pairs = _greedy(candidates)
    # a vertex that moved further keeps its partner when everything else about it agrees
    left_old = set(range(old_count)) - {old_vertex for old_vertex, _ in pairs}
    left_new = set(range(len(new_group.positions))) - {new_vertex for _, new_vertex in pairs}
    for old_vertex in sorted(left_old & left_new):
        if _distance(old_group, new_group, old_vertex, old_vertex) == 0.0:
            pairs.append((old_vertex, old_vertex))
            point[point == point[old_count + old_vertex]] = point[old_vertex]
    return point, sorted(pairs)


def _points(positions: Floats, tol: Floats) -> NDArray[np.intp]:
    """Each position's point: positions within `tol` per axis, chained, share one, labelled by
    its lowest member. A sweep along x, so a large group does not need a square matrix."""
    parent = list(range(len(positions)))

    def root(vertex: int) -> int:
        while parent[vertex] != vertex:
            parent[vertex] = parent[parent[vertex]]
            vertex = parent[vertex]
        return vertex

    order = np.argsort(positions[:, 0], kind="stable")
    x_values = positions[order, 0]
    ends = np.searchsorted(x_values, x_values + tol[0], side="right")
    for rank, vertex in enumerate(order):
        rest = order[rank + 1 : ends[rank]]
        close = rest[(np.abs(positions[rest, 1:] - positions[vertex, 1:]) <= tol[1:]).all(axis=1)]
        for neighbour in close:
            first_root, second_root = root(int(vertex)), root(int(neighbour))
            parent[max(first_root, second_root)] = min(first_root, second_root)
    return np.array([root(vertex) for vertex in range(len(positions))], dtype=np.intp)


def _distance(old_group: _Group, new_group: _Group, old_vertex: int, new_vertex: int) -> float:
    distance = (
        float(np.abs(old_group.uvs[old_vertex] - new_group.uvs[new_vertex]).sum())
        if old_group.uvs.size and new_group.uvs.size
        else 0.0
    )
    if old_group.normals.size and new_group.normals.size:
        distance += float(
            np.abs(old_group.normals[old_vertex] - new_group.normals[new_vertex]).sum()
        )
    old_weights, new_weights = old_group.weights[old_vertex], new_group.weights[new_vertex]
    distance += sum(
        abs(old_weights.get(joint, 0.0) - new_weights.get(joint, 0.0))
        for joint in old_weights.keys() | new_weights.keys()
    )
    if old_group.colors.size and new_group.colors.size:
        distance += (
            float(np.abs(old_group.colors[old_vertex] - new_group.colors[new_vertex]).sum()) / 255
        )
    return distance


def _greedy(candidates: list[tuple[float, int, int, int]]) -> list[tuple[int, int]]:
    used_a: set[int] = set()
    used_new: set[int] = set()
    pairs = []
    for _, _, old_vertex, new_vertex in sorted(candidates):
        if old_vertex not in used_a and new_vertex not in used_new:
            used_a.add(old_vertex)
            used_new.add(new_vertex)
            pairs.append((old_vertex, new_vertex))
    return pairs


def _positions(
    old_group: _Group,
    new_group: _Group,
    x_indices: NDArray[np.intp],
    y_indices: NDArray[np.intp],
    where: tuple[int, ...],
) -> list[Finding]:
    delta = np.abs(old_group.positions[x_indices] - new_group.positions[y_indices])
    moved = int((delta > 0).any(axis=1).sum())
    if not moved:
        return []
    norm = np.linalg.norm(old_group.positions[x_indices], axis=1)
    rel = np.linalg.norm(delta, axis=1) / np.where(norm > 0, norm, 1.0)
    steps = float((delta / np.maximum(old_group.step, new_group.step)).max())
    detail = (
        f"{moved} of {len(x_indices)} vertices, max {delta.max():.4g} ({steps:.2f} steps), "
        f"relative {rel.max():.3g}"
    )
    return [Finding("pmo.positions", where, moved, detail)]


def _vectors(
    kind: str,
    old_values: Floats,
    new_values: Floats,
    x_indices: NDArray[np.intp],
    y_indices: NDArray[np.intp],
    where: tuple[int, ...],
) -> list[Finding]:
    if old_values.shape[1] != new_values.shape[1]:
        return [
            Finding(
                kind,
                where,
                len(x_indices),
                f"{old_values.shape[1]} -> {new_values.shape[1]} components",
            )
        ]
    if not old_values.shape[1]:
        return []
    delta = np.abs(old_values[x_indices] - new_values[y_indices])
    changed = int((delta > 0).any(axis=1).sum())
    if not changed:
        return []
    return [
        Finding(
            kind, where, changed, f"{changed} of {len(x_indices)} vertices, max {delta.max():.4g}"
        )
    ]


def _weights(
    old_group: _Group, new_group: _Group, pairs: list[tuple[int, int]], where: tuple[int, ...]
) -> list[Finding]:
    joints = value = 0
    worst = 0.0
    for old_vertex, new_vertex in pairs:
        old_weights, new_weights = old_group.weights[old_vertex], new_group.weights[new_vertex]
        if old_weights.keys() != new_weights.keys():
            joints += 1
        elif old_weights != new_weights:
            value += 1
            worst = max(
                worst, max(abs(old_weights[joint] - new_weights[joint]) for joint in old_weights)
            )
    if not joints + value:
        return []
    detail = f"{joints} vertices ride other joints, {value} other weights (max {worst:.4g})"
    return [Finding("pmo.weights", where, joints + value, detail)]


def _triangles(
    old_group: _Group, new_group: _Group, point: NDArray[np.intp], where: tuple[int, ...]
) -> list[Finding]:
    old_count = len(old_group.positions)
    old = _oriented(point[list(triangle)] for triangle in old_group.triangles)
    new = _oriented(
        point[[old_count + vertex for vertex in triangle]] for triangle in new_group.triangles
    )
    keys = {key for key, _ in old} | {key for key, _ in new}
    missing = added = mirrored = duplicated = 0
    for key in keys:
        old_counts = (old[key, True], old[key, False])
        new_counts = (new[key, True], new[key, False])
        if old_counts == new_counts:
            continue
        if not sum(new_counts):
            missing += sum(old_counts)
        elif not sum(old_counts):
            added += sum(new_counts)
        else:
            if sum(old_counts) != sum(new_counts):
                duplicated += abs(sum(old_counts) - sum(new_counts))
            if (old_counts[0] > 0, old_counts[1] > 0) != (new_counts[0] > 0, new_counts[1] > 0):
                mirrored += min(sum(old_counts), sum(new_counts))
    out = []
    for kind, count in (
        ("pmo.triangles.missing", missing),
        ("pmo.triangles.added", added),
        ("pmo.triangles.mirrored", mirrored),
        ("pmo.triangles.duplicated", duplicated),
    ):
        if count:
            total = f"{sum(old.values())} -> {sum(new.values())} triangles"
            out.append(Finding(kind, where, count, f"{count}; {total}"))
    return out


def _oriented(triangles: Iterable[NDArray[np.intp]]) -> Counter[tuple[tuple[int, int, int], bool]]:
    """(corner points sorted, winding) of each non-degenerate triangle."""
    out: Counter[tuple[tuple[int, int, int], bool]] = Counter()
    for triangle in triangles:
        first, second, third = (int(vertex) for vertex in triangle)
        if first == second or second == third or first == third:
            continue
        key = tuple(sorted((first, second, third)))
        out[(key[0], key[1], key[2]), (first, second, third) in _rotations(key)] += 1
    return out


def _rotations(triangle: Sequence[int]) -> tuple[tuple[int, int, int], ...]:
    first, second, third = triangle
    return (first, second, third), (second, third, first), (third, first, second)


# animation -----------------------------------------------------------------------------------


def _animation(old: bytes, new: bytes) -> list[Finding]:
    old_anim, new_anim = fu.Anim.from_bytes(old), fu.Anim.from_bytes(new)
    out = []
    if len(old_anim.streams) != len(new_anim.streams):
        out.append(
            Finding(
                "anim.streams", detail=f"{len(old_anim.streams)} -> {len(new_anim.streams)} streams"
            )
        )
    for stream_index, (old_stream, new_stream) in enumerate(
        zip(old_anim.streams, new_anim.streams, strict=False)
    ):
        if len(old_stream) != len(new_stream):
            out.append(
                Finding(
                    "anim.streams",
                    (stream_index,),
                    detail=f"{len(old_stream)} -> {len(new_stream)} slots",
                )
            )
        both = {
            slot
            for slot, (old_clip, new_clip) in enumerate(zip(old_stream, new_stream, strict=False))
            if old_clip and new_clip
        }
        if _sharing(old_stream, both) != _sharing(new_stream, both):
            out.append(
                Finding(
                    "anim.layout", (stream_index,), detail="slots share other clips", layout=True
                )
            )
        for slot, (old_clip, new_clip) in enumerate(zip_longest(old_stream, new_stream)):
            if old_clip is None and new_clip is None:
                continue
            if new_clip is None:
                out.append(Finding("anim.clip.missing", (stream_index, slot)))
            elif old_clip is None:
                out.append(Finding("anim.clip.added", (stream_index, slot)))
            else:
                out += _clip(old_clip, new_clip, (stream_index, slot))
    if old_anim.tail != new_anim.tail:
        out.append(
            Finding(
                "anim.layout",
                detail=f"tail {len(old_anim.tail)} -> {len(new_anim.tail)} bytes",
                layout=True,
            )
        )
    return out


def _sharing(stream: Stream, slots: set[int]) -> dict[int, int]:
    """For each of `slots`, the first of them holding the same clip object."""
    first: dict[int, int] = {}
    return {slot: first.setdefault(id(stream[slot]), slot) for slot in sorted(slots)}


def _clip(old_clip: Clip, new_clip: Clip, where: tuple[int, int]) -> list[Finding]:
    out = []
    if len(old_clip.tracks) != len(new_clip.tracks):
        out.append(
            Finding(
                "anim.tracks",
                where,
                abs(len(old_clip.tracks) - len(new_clip.tracks)),
                f"{len(old_clip.tracks)} -> {len(new_clip.tracks)}",
            )
        )
    if old_clip.loop != new_clip.loop:
        out.append(Finding("anim.loop", where, detail=f"{old_clip.loop} -> {new_clip.loop}"))
    if old_clip.loop_start != new_clip.loop_start:
        out.append(
            Finding(
                "anim.loop_start", where, detail=f"{old_clip.loop_start} -> {new_clip.loop_start}"
            )
        )
    channels: list[int] = []
    keys: list[int] = []
    count = 0
    worst = 0
    order = False
    for track_index, (old_track, new_track) in enumerate(
        zip(old_clip.tracks, new_clip.tracks, strict=False)
    ):
        old_channels, new_channels = _channels(old_track), _channels(new_track)
        if old_channels.keys() != new_channels.keys():
            channels.append(track_index)
        differ = False
        for bit in old_channels.keys() & new_channels.keys():
            count_difference, delta = _keyframes(old_channels[bit], new_channels[bit])
            if count_difference:
                count += count_difference
                worst = max(worst, delta)
                differ = True
        if differ:
            keys.append(track_index)
        order |= old_channels == new_channels and [
            channel.bit for channel in old_track.channels
        ] != [channel.bit for channel in new_track.channels]
    if channels:
        out.append(Finding("anim.channels", where, len(channels), f"tracks {_ranges(channels)}"))
    if keys:
        detail = f"tracks {_ranges(keys)}, max value change {worst}"
        out.append(Finding("anim.keyframes", where, count, detail))
    if order:
        out.append(Finding("anim.layout", where, detail="channel order", layout=True))
    return out


def _channels(track: Track) -> dict[int, list[Keyframe]]:
    return {channel.bit: channel.keyframes for channel in track.channels}


def _keyframes(old_keys: list[Keyframe], new_keys: list[Keyframe]) -> tuple[int, int]:
    """Keyframes that differ, and the largest raw value change between matching ones."""
    difference = abs(len(old_keys) - len(new_keys))
    worst = 0
    for old_key, new_key in zip(old_keys, new_keys, strict=False):
        if old_key != new_key:
            difference += 1
            worst = max(worst, abs(old_key.value - new_key.value))
    return difference, worst


def _ranges(values: list[int]) -> str:
    """`[1, 2, 3, 7]` as `1-3,7`."""
    runs: list[list[int]] = []
    for value in values:
        if runs and value == runs[-1][-1] + 1:
            runs[-1].append(value)
        else:
            runs.append([value])
    return ",".join(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs)
