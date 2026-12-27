# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Selecting and editing a section: no GL, no UI.

The op list is the truth and the scene is derived from it: every commit appends an op and
rebuilds the half it touches from the file's bytes through the stage writers, then re-decodes
it into the scene. Undo pops and rebuilds. The gizmo's preview is the one positions-only fast
path, and its commit replaces the preview with the rebuilt truth (s16-quantised, as the game
loads it). Every op names its vertices, primitives or triangles explicitly, so a replay does
not depend on the welding that produced the selection.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from mhfu.findings import Finding
from mhfu.stage import flat_walls

from mhfu_map_edit import collision, mesh, textures
from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.scene import (
    CLASS_NAMES,
    CLIMB_SLOPE,
    Array,
    Key,
    MapScene,
    Point,
    group_name,
)

__all__ = [
    "COLLISION",
    "CollisionSelection",
    "EditError",
    "EditOperation",
    "EditSession",
    "FACE",
    "GROUP",
    "KINDS",
    "OBJECT",
    "Selection",
    "apply",
    "compose",
    "count",
    "decompose",
    "describe_op",
    "transform_op",
    "triangle_name",
]

GROUP, OBJECT, FACE, COLLISION = "group", "object", "face", "collision"
KINDS = (GROUP, OBJECT, FACE, COLLISION)
EditOperation = dict[str, Any]
Pair = tuple[int, int]
"""(chunk, triangle)."""
SHORT_WALL = 100.0
"""A climbable triangle shorter than this is worth a warning."""
KEEPS = ("did-not-fit",)
#: a collision chunk in words: 1 holds the floor, 0 the walls and ceilings
CHUNK_WORDS = {0: "wall", 1: "floor"}
"""Error codes a commit keeps (a partial pack still draws), shown as warnings."""


def compose(
    *,
    pivot: Point = (0.0, 0.0, 0.0),
    by: Point = (0.0, 0.0, 0.0),
    rotate: Point = (0.0, 0.0, 0.0),
    scale: Point = (1.0, 1.0, 1.0),
) -> Array:
    """T(by) T(pivot) R S T(-pivot): the one composition the editor and the writers share."""
    return mesh.transform_matrix(
        {
            "pivot": _floats(pivot),
            "by": _floats(by),
            "rotate": _floats(rotate),
            "scale": _floats(scale),
        }
    )


def decompose(matrix: Array, pivot: Point) -> dict[str, tuple[float, float, float]]:
    """`shift`, `rotate` (degrees) and `scale` of a `compose` matrix about `pivot`; approximate
    under shear, exact for anything the gizmo makes."""
    pivot_point = np.asarray(pivot, np.float64)
    linear = np.asarray(matrix, np.float64)[:3, :3]
    scale_x, scale_y, scale_z = (float(np.linalg.norm(linear[:, axis])) for axis in range(3))
    rotation = linear.copy()
    for axis, scale in enumerate((scale_x, scale_y, scale_z)):
        if scale > 1e-12:
            rotation[:, axis] /= scale
    if np.linalg.det(rotation) < 0:
        scale_x, rotation[:, 0] = -scale_x, -rotation[:, 0]
    angle_y = math.asin(max(-1.0, min(1.0, -rotation[2, 0])))
    if abs(math.cos(angle_y)) > 1e-9:
        angle_x, angle_z = (
            math.atan2(rotation[2, 1], rotation[2, 2]),
            math.atan2(rotation[1, 0], rotation[0, 0]),
        )
    else:
        angle_x, angle_z = math.atan2(-rotation[1, 2], rotation[1, 1]), 0.0
    shift = np.asarray(matrix, np.float64)[:3, 3] - (pivot_point - linear @ pivot_point)
    return {
        "by": (float(shift[0]), float(shift[1]), float(shift[2])),
        "rotate": (math.degrees(angle_x), math.degrees(angle_y), math.degrees(angle_z)),
        "scale": (scale_x, scale_y, scale_z),
    }


def _floats(point: Point) -> list[float]:
    return [float(x) for x in point]


def apply(matrix: Array, points: Array) -> Array:
    flat_points = np.asarray(points, np.float64).reshape(-1, 3)
    out: Array = (flat_points @ matrix[:3, :3].T + matrix[:3, 3]).astype(np.float32)
    return out


@dataclass
class Selection:
    """Vertex ids per group, and the parts (components or faces) that chose them; `kind`
    says what a click adds, `vertices` what a transform moves."""

    kind: str = OBJECT
    vertices: dict[Key, Array] = field(default_factory=dict)
    parts: dict[Key, list[int]] = field(default_factory=dict)

    @classmethod
    def group(cls, scene: MapScene, key: Key) -> Selection:
        group = scene.group(*key)
        return cls(GROUP, {key: np.arange(group.vertex_count, dtype=np.int64)}, {key: [0]})

    @classmethod
    def object(cls, scene: MapScene, key: Key, component: int) -> Selection:
        group = scene.group(*key)
        ids = group.component_vertices(component).astype(np.int64)
        return cls(OBJECT, {key: ids}, {key: [int(component)]})

    @classmethod
    def face(cls, scene: MapScene, key: Key, face: int) -> Selection:
        group = scene.group(*key)
        return cls(
            FACE, {key: np.unique(group.triangles[face]).astype(np.int64)}, {key: [int(face)]}
        )

    @classmethod
    def from_pick(cls, scene: MapScene, kind: str, key: Key, face: int) -> Selection:
        if kind == GROUP:
            return cls.group(scene, key)
        if kind == FACE:
            return cls.face(scene, key, face)
        group = scene.group(*key)
        return cls.object(scene, key, int(group.components[group.triangles[face][0]]))

    def _copy(self) -> Selection:
        return Selection(
            self.kind, dict(self.vertices), {key: list(parts) for key, parts in self.parts.items()}
        )

    def add(self, other: Selection) -> Selection:
        out = self._copy()
        for key, ids in other.vertices.items():
            out.vertices[key] = np.union1d(out.vertices.get(key, np.zeros(0, np.int64)), ids)
            have = out.parts.setdefault(key, [])
            have += [part for part in other.parts.get(key, []) if part not in have]
        return out

    def toggle(self, scene: MapScene, other: Selection) -> Selection:
        """Shift-click: removes the part if it is in, else adds it."""
        key = next(iter(other.vertices))
        part = other.parts.get(key, [None])[0]
        if part is not None and part in self.parts.get(key, []):
            return self.remove(scene, key, part)
        return self.add(other)

    def remove(self, scene: MapScene, key: Key, part: int) -> Selection:
        out = self._copy()
        if part not in out.parts.get(key, []):
            return out
        out.parts[key].remove(part)
        if self.kind == GROUP:
            del out.vertices[key], out.parts[key]
            return out
        group = scene.group(*key)

        def ids_of(part_id: int) -> Array:
            if self.kind == OBJECT:
                return group.component_vertices(part_id)
            return np.unique(group.triangles[part_id])

        keep = np.zeros(group.vertex_count, bool)
        for part_id in out.parts[key]:
            keep[ids_of(part_id)] = True  # a vertex a kept part shares stays
        ids = out.vertices[key]
        ids = ids[~np.isin(ids, ids_of(part)) | keep[ids]]
        if len(ids):
            out.vertices[key] = ids
        else:
            del out.vertices[key], out.parts[key]
        return out

    @property
    def empty(self) -> bool:
        return not any(len(ids) for ids in self.vertices.values())

    def same(self, other: Selection) -> bool:
        """The same vertices, whatever parts chose them."""
        own, theirs = self.vertices, other.vertices
        return own.keys() == theirs.keys() and all(
            np.array_equal(own[key], theirs[key]) for key in own
        )

    @property
    def vertex_count(self) -> int:
        return int(sum(len(ids) for ids in self.vertices.values()))

    def faces(self, scene: MapScene) -> dict[Key, Array]:
        """Per group, the faces whose corners are all selected."""
        out = {}
        for key, ids in self.vertices.items():
            group = scene.group(*key)
            out[key] = np.nonzero(np.isin(group.triangles, ids).all(1))[0]
        return out

    def face_count(self, scene: MapScene) -> int:
        return int(sum(len(faces) for faces in self.faces(scene).values()))

    def straddling(self, scene: MapScene) -> int:
        """Faces with some corners selected: moving those stretches them."""
        count = 0
        for key, ids in self.vertices.items():
            inside = np.isin(scene.group(*key).triangles, ids)
            count += int((inside.any(1) & ~inside.all(1)).sum())
        return count

    def positions(self, scene: MapScene) -> Array:
        parts = [scene.group(*key).positions[ids] for key, ids in self.vertices.items() if len(ids)]
        return np.concatenate(parts) if parts else np.zeros((0, 3), np.float32)

    def bounds(self, scene: MapScene) -> tuple[Array, Array]:
        positions = self.positions(scene)
        if not len(positions):
            z = np.zeros(3, np.float32)
            return z, z
        return positions.min(0), positions.max(0)

    def centroid(self, scene: MapScene) -> Array:
        low, high = self.bounds(scene)
        out: Array = ((low + high) * 0.5).astype(np.float64)
        return out

    def refresh(self, scene: MapScene) -> Selection:
        """After a rebuild the groups are new and component ids may be renumbered: keep the
        vertex ids, re-derive the parts, drop vertices no face draws any more."""
        out = Selection(self.kind)
        for key, ids in self.vertices.items():
            try:
                group = scene.group(*key)
            except KeyError:
                continue
            if self.kind == GROUP:
                out.vertices[key], out.parts[key] = (
                    np.arange(group.vertex_count, dtype=np.int64),
                    [0],
                )
                continue
            ids = ids[(ids < group.vertex_count) & np.isin(ids, np.unique(group.triangles))]
            if not len(ids):
                continue
            out.vertices[key] = ids
            if self.kind == OBJECT:
                out.parts[key] = sorted(
                    int(component) for component in np.unique(group.components[ids])
                )
            else:
                out.parts[key] = [
                    int(face) for face in np.nonzero(np.isin(group.triangles, ids).all(1))[0]
                ]
        return out

    def describe(self) -> str:
        """In words: "2 objects in group 8", "group 8", "3 triangles in 2 groups"."""
        if self.empty:
            return "nothing selected"
        group_keys = list(self.vertices)
        where = (
            group_name(group_keys[0]) if len(group_keys) == 1 else count(len(group_keys), "group")
        )
        if self.kind == GROUP:
            return where
        part_count = sum(len(self.parts.get(key, [])) for key in group_keys)
        return f"{count(part_count, 'object' if self.kind == OBJECT else 'triangle')} in {where}"


@dataclass
class CollisionSelection:
    """Collision triangles as (chunk, tri) pairs."""

    tris: list[Pair] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.tris

    def __len__(self) -> int:
        return len(self.tris)

    def toggle(self, pair: Pair) -> CollisionSelection:
        out = list(self.tris)
        if pair in out:
            out.remove(pair)
        else:
            out.append(pair)
        return CollisionSelection(out)

    def by_chunk(self) -> dict[int, list[int]]:
        return by_chunk(self.tris)

    def positions(self, scene: MapScene) -> Array:
        rows = [scene.chunk(chunk_index).verts[tri_index] for chunk_index, tri_index in self.tris]
        return np.concatenate(rows).reshape(-1, 3) if rows else np.zeros((0, 3), np.float32)

    def bounds(self, scene: MapScene) -> tuple[Array, Array]:
        positions = self.positions(scene)
        if not len(positions):
            z = np.zeros(3, np.float32)
            return z, z
        return positions.min(0), positions.max(0)

    def centroid(self, scene: MapScene) -> Array:
        low, high = self.bounds(scene)
        out: Array = ((low + high) * 0.5).astype(np.float64)
        return out

    def describe(self, scene: MapScene) -> str:
        """In words, with the kinds: "3 collision triangles: 2 wall, 1 climbable"."""
        if self.empty:
            return "no collision triangle selected"
        kinds: dict[str, int] = {}
        for chunk_index, tri_index in self.tris:
            class_name = CLASS_NAMES[str(scene.chunk(chunk_index).klass[tri_index])]
            kinds[class_name] = kinds.get(class_name, 0) + 1
        what = ", ".join(f"{part_count} {class_name}" for class_name, part_count in kinds.items())
        if len(kinds) == 1:
            what = next(iter(kinds))
        return f"{count(len(self), 'collision triangle')}: {what}"


def count(amount: int, noun: str) -> str:
    return f"{amount} {noun}{'' if amount == 1 else 's'}"


def triangle_name(chunk: int, tri: int) -> str:
    """`wall triangle 12`: a collision triangle as a person points at it."""
    return f"{CHUNK_WORDS.get(chunk, f'chunk {chunk}')} triangle {tri}"


def by_chunk(tris: Iterable[Pair]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for chunk_index, tri_index in tris:
        out.setdefault(int(chunk_index), []).append(int(tri_index))
    return out


class EditError(RuntimeError):
    """An op the writers refused; the session is back where it was."""


def transform_op(
    key: Key,
    vertices: Iterable[int],
    matrix: Array,
    pivot: Point,
    kind: str = OBJECT,
    parts: Sequence[int] = (),
) -> EditOperation:
    """One group's vertices through one matrix: stored whole, and decomposed for a reader."""
    decomposed = decompose(np.asarray(matrix, np.float64), pivot)
    return {
        "op": "transform",
        "sub": int(key[0]),
        "group": int(key[1]),
        "vertices": [int(index) for index in vertices],
        "pivot": [round(float(value), 3) for value in pivot],
        "by": [round(value, 3) for value in decomposed["by"]],
        "rotate": [round(value, 4) for value in decomposed["rotate"]],
        "scale": [round(value, 5) for value in decomposed["scale"]],
        "matrix": [[round(float(value), 8) for value in row] for row in np.asarray(matrix)],
        "selection": {"kind": kind, "parts": [int(part) for part in parts]},
    }


def op_key(operation: Mapping[str, Any]) -> Key | None:
    group = operation.get("group", 0)
    return None if group is None else (int(operation.get("sub", 0)), int(group))


def describe_op(operation: Mapping[str, Any]) -> str:
    """One line per op, in plain words: "group 8: moved by 0, 100, 0"."""
    op_name = str(operation.get("op"))
    key = op_key(operation)
    where = group_name(key) if key else "collision"
    if op_name in ("transform", "move"):
        shift, rot = operation.get("by", (0, 0, 0)), operation.get("rotate", (0, 0, 0))
        scale = operation.get("scale", (1, 1, 1))
        bits = [f"moved by {_xyz(shift)}"] if any(round(value) for value in shift) else []
        if any(round(value) for value in rot):
            bits.append(f"turned {_xyz(rot)}\N{DEGREE SIGN}")
        if any(round(value, 2) != 1 for value in scale):
            bits.append(f"scaled \N{MULTIPLICATION SIGN}{_xyz(scale, 2)}")
        return f"{where}: {'; '.join(bits) or 'no change'}"
    if op_name == "pack":
        name = Path(str(operation.get("obj", "?"))).name
        return f"added {name} into {where}" + (", solid" if operation.get("solid") else "")
    if op_name == "clear":
        item_count = len(operation.get("prims") or [])
        return (
            f"removed from {where} ({count(item_count, 'drawing slot')})"
            if item_count
            else f"removed {where}"
        )
    if op_name == "material":
        bits = [f"texture slot {operation['texture']}"] if "texture" in operation else []
        if "rgba" in operation:
            bits.append(f"colour {_xyz(operation['rgba'])}")
        return f"{where}: {', '.join(bits) or 'material'}"
    if op_name == "texture":
        if "png" in operation:
            src = Path(str(operation["png"])).name
        elif "from" in operation:
            src = f"slot {operation['from']['slot']} of st{operation['from']['stage']:03d}"
        else:
            src = f"flat colour {_xyz(operation.get('rgb', ()))}"
        return f"texture slot {operation.get('slot')}: {src}"
    if op_name == "collision":
        if "solid_box" in operation:
            return "added a box collider"
        if operation.get("add"):
            return (
                "added "
                f"{count(len(operation['add']), 'collision triangle')}{_flags_text(operation)}"
            )
        item_count = ("tri" in operation) + len(operation.get("tris", []))
        tris = count(
            item_count, f"{CHUNK_WORDS.get(operation.get('chunk', 1), 'collision')} triangle"
        )
        if operation.get("delete"):
            return f"deleted {tris}"
        if "verts" in operation:
            return f"moved {tris}"
        return f"changed {tris}{_flags_text(operation)}"
    return f"{op_name} {where}"


def _xyz(vec: Sequence[float], digits: int = 0) -> str:
    return ", ".join(f"{round(float(x), digits):g}" for x in vec)


def _flag_values(flags: Mapping[str, int]) -> dict[str, int]:
    """Flags as an op holds them: plain numbers, `climb` true or false."""
    return {name: bool(value) if name == "climb" else int(value) for name, value in flags.items()}


def _flags_text(operation: Mapping[str, Any]) -> str:
    """The flags an op sets, climbing named."""
    flag_values = operation.get("flags") or {}
    if not isinstance(flag_values, Mapping) or not flag_values:
        return ""
    if "climb" in flag_values:
        return ": climbable" if flag_values["climb"] else ": not climbable"
    return ": " + ", ".join(f"{name} {value}" for name, value in flag_values.items())


class EditSession:
    """A section's ops with undo and redo, a live preview, and the writers.

    `ops` is the document's own list for the stage (edited in place); the ops it holds when the
    session starts are replayed once and are the baseline undo stops at.
    """

    def __init__(
        self, scene: MapScene, ops: list[EditOperation] | None = None, base_dir: Path | None = None
    ) -> None:
        self.scene = scene
        #: where an op's OBJ or PNG resolves (the document's folder); None before a save
        self.base_dir = base_dir
        self.ops: list[EditOperation] = ops if ops is not None else []
        self._steps: list[int] = []
        self._undone: list[list[EditOperation]] = []
        self._base: dict[Key, tuple[Array, Array]] = {}
        self._sel: Selection | None = None
        self._cbase: dict[Pair, Array] = {}
        #: groups whose positions changed since the renderer looked
        self.dirty: set[Key] = set()
        #: subs re-decoded since the renderer looked
        self.rebuilt: set[int] = set()
        self.textures_changed = False
        self.collision_changed = False
        self.collision_preview = False
        #: what the writers said in the last rebuild
        self.findings: list[Finding] = []
        self.log: list[str] = []
        #: bumped by every change of `ops`
        self.revision = 0
        self._ever_subs: set[int] = set()
        self._ever_collision = False
        self._ever_textures = False
        if self.ops:
            self._rebuild(self.ops)

    # the preview: positions only

    def begin(self, sel: Selection) -> None:
        """Snapshots the selection's positions; `preview` is relative to them."""
        self._sel = sel
        self._base = {}
        for key, ids in sel.vertices.items():
            self._base[key] = (ids.copy(), self.scene.group(*key).positions[ids].copy())

    def begin_collision(self, sel: CollisionSelection) -> None:
        self._cbase = {pair: self.scene.chunk(pair[0]).verts[pair[1]].copy() for pair in sel.tris}

    @property
    def previewing(self) -> bool:
        return bool(self._base) or bool(self._cbase)

    def preview(self, matrix: Array) -> None:
        for key, (ids, before) in self._base.items():
            self.scene.group(*key).positions[ids] = apply(matrix, before)
            self.dirty.add(key)
        for (chunk_index, tri_index), before in self._cbase.items():
            self.scene.chunk(chunk_index).verts[tri_index] = apply(matrix, before).reshape(3, 3)
            self.collision_preview = True

    def _restore(self) -> None:
        for key, (ids, before) in self._base.items():
            self.scene.group(*key).positions[ids] = before
            self.dirty.add(key)
        for (chunk_index, tri_index), before in self._cbase.items():
            self.scene.chunk(chunk_index).verts[tri_index] = before
            self.collision_preview = True
        self._base, self._sel, self._cbase = {}, None, {}

    def cancel(self) -> None:
        self._restore()

    def commit(self, matrix: Array, pivot: Point | None = None) -> list[EditOperation]:
        """Ends the preview as ops (one per group); an identity commits nothing."""
        if self._cbase:
            return self.commit_collision(matrix)
        if not self._base or self._sel is None:
            return []
        sel = self._sel
        pivot_point = sel.centroid(self.scene) if pivot is None else np.asarray(pivot, np.float64)
        ops = []
        if not np.allclose(matrix, np.eye(4), atol=1e-9):
            for key, (ids, _) in self._base.items():
                ops.append(
                    transform_op(key, ids, matrix, pivot_point, sel.kind, sel.parts.get(key, []))
                )
        self._restore()  # the rebuild puts the truth where the preview was
        return self.push(ops)

    def apply_now(
        self, sel: Selection, matrix: Array, pivot: Point | None = None
    ) -> list[EditOperation]:
        """Numeric entry: begin and commit in one call."""
        self.begin(sel)
        return self.commit(matrix, pivot)

    def commit_collision(self, matrix: Array) -> list[EditOperation]:
        ops = []
        if not np.allclose(matrix, np.eye(4), atol=1e-9):
            for (chunk_index, tri_index), before in self._cbase.items():
                corners = apply(matrix, before).reshape(3, 3)
                ops.append(
                    {
                        "op": "collision",
                        "group": None,
                        "chunk": int(chunk_index),
                        "tri": int(tri_index),
                        "verts": [[round(float(x), 2) for x in corner] for corner in corners],
                    }
                )
        self._restore()
        self.collision_changed = True
        return self.push(ops)

    # the op list

    def push(self, ops: Sequence[Mapping[str, Any]]) -> list[EditOperation]:
        """Appends one undo step and rebuilds what it touches; a step a writer refuses is
        dropped, the scene rebuilt without it, and `EditError` raised."""
        new = [dict(operation) for operation in ops]
        if not new:
            return []
        bad = [
            finding
            for finding in stage_ops.check(new, base_dir=self.base_dir)
            if finding.level == "error"
        ]
        if bad:
            raise EditError(bad[0].message)
        before = {finding for finding in self.findings if _refuses(finding)}
        self.ops.extend(new)
        self._rebuild(new)
        refused = [
            finding for finding in self.findings if _refuses(finding) and finding not in before
        ]
        if refused:
            del self.ops[-len(new) :]
            self._rebuild(new)
            raise EditError(refused[0].message)
        self._steps.append(len(new))
        self._undone.clear()
        return new

    def undo(self) -> list[EditOperation] | None:
        if not self._steps:
            return None
        step_count = self._steps.pop()
        ops = self.ops[-step_count:]
        del self.ops[-step_count:]
        self._undone.append(ops)
        self._rebuild(ops)
        return ops

    def redo(self) -> list[EditOperation] | None:
        if not self._undone:
            return None
        ops = self._undone.pop()
        self.ops.extend(ops)
        self._steps.append(len(ops))
        self._rebuild(ops)
        return ops

    def can_undo(self) -> bool:
        return bool(self._steps)

    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def step_count(self) -> int:
        return len(self._steps)

    def _rebuild(self, changed: Sequence[EditOperation]) -> None:
        """Re-derives every half any op ever touched: an undo must put the file's bytes back
        even when no op left in the list names that half."""
        self.revision += 1
        self._ever_subs |= {
            sub_number
            for operation in changed
            if (sub_number := stage_ops.sub_of(operation)) is not None
        }
        self._ever_collision |= any(stage_ops.touches_collision(operation) for operation in changed)
        self._ever_textures |= any(stage_ops.touches_textures(operation) for operation in changed)
        scene, base = self.scene, self.base_dir or Path(".")
        found: list[Finding] = []
        self.log = []
        for sub in sorted(self._ever_subs):
            edit_result = mesh.edit(scene.file, sub, self.ops, base)
            found += edit_result.findings
            self.log += edit_result.log
            scene.replace_sub(sub, edit_result.data)
            self.rebuilt.add(sub)
            self.dirty |= {group.key for group in scene.groups if group.sub == sub}
        if self._ever_collision:
            plan = None
            if any(stage_ops.touches_collision(operation) for operation in self.ops):
                plan = collision.plan(scene.file, self.ops, base)
                found += plan.findings
                self.log += plan.log
            scene.replace_collision(plan)
            self.collision_changed = True
        if self._ever_textures:
            bank = textures.build(scene.file, self.ops, base)
            found += bank.findings
            self.log += bank.log
            scene.replace_textures(bank.data)
            self.textures_changed = True
        self.findings = found

    # geometry: add, remove

    def candidate_prims(self, key: Key, sacrifice: Selection | None = None) -> Array:
        """Where a shape can go: the group's free primitives and the sacrificed objects'."""
        group = self.scene.group(*key)
        prims = {int(prim) for prim in group.free_prims()}
        if sacrifice is not None and key in sacrifice.vertices:
            prims |= {int(prim) for prim in group.prims_of_vertices(sacrifice.vertices[key])}
        return np.array(sorted(prims), np.int64)

    def capacity(self, key: Key, sacrifice: Selection | None = None) -> int:
        return self.scene.group(*key).prim_capacity(self.candidate_prims(key, sacrifice))

    def add_mesh(
        self,
        key: Key,
        obj: str,
        triangle_count: int,
        *,
        sacrifice: Selection | None = None,
        uv: str = "planar",
        colour: Sequence[int] | None = None,
        solid: bool | str | None = None,
    ) -> Selection:
        """`pack` an OBJ (relative to `base_dir`) into the group's free primitives and the
        sacrificed objects'; refuses over budget. Returns the new object as a selection."""
        if self.base_dir is None:
            raise EditError("no document folder to hold the asset: save the document first")
        group = self.scene.group(*key)
        prims = self.candidate_prims(key, sacrifice)
        cap = group.prim_capacity(prims)
        if not len(prims):
            raise EditError(
                f"{group.label} has no free primitive: select an object in it to replace"
            )
        if triangle_count > cap:
            raise EditError(
                f"{Path(obj).name} needs {triangle_count} triangles; {group.label} can draw {cap} "
                "in"
                " those primitives: select more objects to replace, or a simpler shape"
            )
        operation: EditOperation = {
            "op": "pack",
            "sub": int(key[0]),
            "group": int(key[1]),
            "obj": str(obj),
            "prims": [int(prim) for prim in prims],
            "uv": uv,
            "collapse": True,
            "reindex": True,
        }
        if colour is not None:
            operation["colour"] = [int(channel) for channel in colour]
        if solid:
            operation["solid"] = solid
        self.push([operation])
        group = self.scene.group(*key)
        found = group.prim_faces(prims)
        ids = np.unique(group.triangles[found]) if len(found) else np.zeros(0, np.int64)
        parts = (
            sorted(int(channel) for channel in np.unique(group.components[ids])) if len(ids) else []
        )
        return Selection(OBJECT, {key: ids.astype(np.int64)}, {key: parts})

    def remove(self, sel: Selection, *, solid: bool = False) -> list[EditOperation]:
        """`clear` the selected objects' whole primitives; with `solid`, the collision inside
        their box goes too."""
        ops = []
        for key, ids in sel.vertices.items():
            group = self.scene.group(*key)
            prims = group.prims_of_vertices(ids)
            if not len(prims):
                continue
            operation: EditOperation = {"op": "clear", "sub": int(key[0]), "group": int(key[1])}
            operation["prims"] = [int(prim) for prim in prims]
            if solid:
                low, high = group.positions[ids].min(0), group.positions[ids].max(0)
                operation["solid"] = True
                operation["box"] = [
                    round(float(bound), 1) for bound in (*(low - 1.0), *(high + 1.0))
                ]
            ops.append(operation)
        if not ops:
            raise EditError(
                "the selection holds no whole primitive to clear (select objects, not faces)"
            )
        return self.push(ops)

    # materials and textures

    def set_material(
        self,
        key: Key,
        *,
        texture: int | None = None,
        rgba: Sequence[int] | None = None,
        ambient: Sequence[int] | None = None,
    ) -> list[EditOperation]:
        group = self.scene.group(*key)
        if group.material is None:
            raise EditError(f"{group.label}'s material record cannot be resolved")
        operation: EditOperation = {
            "op": "material",
            "sub": int(key[0]),
            "group": int(key[1]),
            "mat": group.material,
        }
        if texture is not None:
            operation["texture"] = int(texture)
        if rgba is not None:
            operation["rgba"] = [int(channel) for channel in rgba]
        if ambient is not None:
            operation["ambient"] = [int(channel) for channel in ambient] + [0] * (4 - len(ambient))
        if len(operation) == 4:
            raise EditError("nothing to change")
        return self.push([operation])

    def material_sharers(self, key: Key) -> list[Key]:
        """Other groups drawing with the same record: a `material` op changes them too."""
        group = self.scene.group(*key)
        return [
            x.key
            for x in self.scene.groups
            if x.sub == group.sub and x.key != key and x.material == group.material
        ]

    def import_texture(
        self,
        slot: int,
        *,
        png: str | None = None,
        from_: tuple[int, int] | None = None,
        rgb: Sequence[int] | None = None,
        keep_palette: bool = False,
    ) -> list[EditOperation]:
        operation: EditOperation = {"op": "texture", "slot": int(slot)}
        if png is not None:
            if self.base_dir is None:
                raise EditError("no document folder to hold the image: save the document first")
            operation["png"] = str(png)
        elif from_ is not None:
            operation["from"] = {"stage": int(from_[0]), "slot": int(from_[1])}
        elif rgb is not None:
            operation["rgb"] = [int(channel) for channel in rgb]
        else:
            raise EditError("a texture op needs a png, a source slot or a colour")
        if keep_palette:
            operation["keep_palette"] = True
        return self.push([operation])

    # collision

    def collision_set(
        self,
        chunk: int,
        tris: Sequence[int],
        *,
        flags: Mapping[str, int] | None = None,
        verts: Sequence[Sequence[float]] | None = None,
    ) -> list[EditOperation]:
        tri_indices = [int(tri_index) for tri_index in tris]
        if not tri_indices:
            raise EditError("no collision triangle selected")
        if verts is not None and len(tri_indices) != 1:
            raise EditError("vertices can be set on one triangle at a time")
        operation: EditOperation = {"op": "collision", "group": None, "chunk": int(chunk)}
        if len(tri_indices) == 1:
            operation["tri"] = tri_indices[0]
        else:
            operation["tris"] = tri_indices
        if flags:
            operation["flags"] = _flag_values(flags)
        if verts is not None:
            operation["verts"] = [[round(float(x), 2) for x in value] for value in verts]
        if "flags" not in operation and "verts" not in operation:
            raise EditError("nothing to change")
        return self.push([operation])

    def collision_delete(self, tris: Iterable[Pair]) -> list[EditOperation]:
        ops: list[EditOperation] = [
            {
                "op": "collision",
                "group": None,
                "chunk": chunk_index,
                "tris": tri_indices,
                "delete": True,
            }
            for chunk_index, tri_indices in sorted(by_chunk(tris).items())
        ]
        if not ops:
            raise EditError("no collision triangle selected")
        return self.push(ops)

    def collision_add(
        self,
        triangles: Sequence[Sequence[Sequence[float]]],
        *,
        flags: Mapping[str, int] | None = None,
        chunk: int | None = None,
    ) -> list[EditOperation]:
        """Triangles of three xyz each; `chunk` None sorts each by its normal."""
        triangle_verts = [
            [[round(float(x), 2) for x in corner] for corner in triangle] for triangle in triangles
        ]
        if not triangle_verts:
            raise EditError("no triangles to add")
        operation: EditOperation = {
            "op": "collision",
            "group": None,
            "chunk": chunk,
            "add": triangle_verts,
        }
        if flags:
            operation["flags"] = _flag_values(flags)
        return self.push([operation])

    def collision_box(
        self,
        low: Sequence[float],
        high: Sequence[float],
        *,
        flags: Mapping[str, int] | None = None,
        chunk: int | None = None,
        inflate: float = 0.0,
    ) -> list[EditOperation]:
        box = [round(float(bound), 1) for bound in (*low, *high)]
        operation: EditOperation = {
            "op": "collision",
            "group": None,
            "chunk": chunk,
            "solid_box": box,
        }
        if flags:
            operation["flags"] = _flag_values(flags)
        if inflate:
            operation["inflate"] = float(inflate)
        return self.push([operation])

    def set_climbable(
        self, tris: Iterable[Pair], enabled: bool = True, material: int = 10
    ) -> list[EditOperation]:
        """Lets the hunter climb the triangles, or no longer; `material` is what climbing them
        sounds like (`collision.CLIMB_MATERIALS`)."""
        ops: list[EditOperation] = []
        for chunk_index, tri_indices in sorted(by_chunk(tris).items()):
            operation: EditOperation = {"op": "collision", "group": None, "chunk": chunk_index}
            if len(tri_indices) > 1:
                operation["tris"] = tri_indices
            else:
                operation["tri"] = tri_indices[0]
            operation["flags"] = {"climb": enabled, "material": int(material) if enabled else 0}
            ops.append(operation)
        if not ops:
            raise EditError("no collision triangle selected")
        return self.push(ops)

    def whole_walls(self, tris: Iterable[Pair]) -> list[Pair]:
        """`tris` and the rest of each flat wall they are part of: the hunter takes hold at a
        wall's foot, so an upper half alone is not climbed."""
        out = list(dict.fromkeys(tris))
        for chunk_index, picked in by_chunk(out).items():
            chunk = self.scene.chunk(chunk_index)
            alive = np.nonzero(chunk.alive)[0].tolist()
            upright = [index for index in alive if chunk.vertical(index)]
            for wall in flat_walls([chunk.triangle(index) for index in upright]):
                members = [upright[position] for position in wall]
                if set(members) & set(picked):
                    out += [(chunk_index, member) for member in members if member not in picked]
        return out

    def climb_warnings(self, tris: Iterable[Pair]) -> list[str]:
        """Why a climbable patch would fail: flat, short, mixed materials."""
        out, mats = [], set()
        for chunk_index, tri_index in tris:
            chunk = self.scene.chunk(chunk_index)
            if not chunk.vertical(tri_index):
                out.append(
                    f"{triangle_name(chunk_index, tri_index)} is too flat to climb:"
                    f" {chunk.slope(tri_index):.0f} degrees, a wall needs {CLIMB_SLOPE:.0f}"
                )
            height = float(chunk.verts[tri_index][:, 1].max() - chunk.verts[tri_index][:, 1].min())
            if height < SHORT_WALL:
                out.append(
                    f"{triangle_name(chunk_index, tri_index)} is only {height:.0f} units tall: too "
                    "short to climb"
                )
            mats.add(int(chunk.material[tri_index]))
        if len(mats) > 1:
            out.append(f"the selected triangles mix materials {sorted(mats)}")
        return out

    # checks

    def range_check(self, key: Key | None = None) -> dict[Key, int]:
        """Per group, vertices past +-scale: positions the PMO cannot store."""
        out = {}
        for group in self.scene.groups:
            if (key is not None and group.key != key) or not group.vertex_count:
                continue
            # a shipped vertex at -32768 lands a hair past -scale
            limit = np.asarray(self.scene.pmo_scale.get(group.sub, (1, 1, 1)), np.float32) * 1.0001
            outside_count = int((np.abs(group.positions) > limit).any(1).sum())
            if outside_count:
                out[group.key] = outside_count
        return out

    def budget(self) -> dict[str, Any]:
        """Per group: `strip` what its primitives can draw, `drawn` the faces now, `free` what
        fits the primitives that draw nothing. A transform spends none of it."""
        per = {
            group.key: {
                "strip": group.budget.triangles,
                "drawn": group.face_count,
                "free": group.prim_capacity(group.free_prims()),
                "slots": group.budget.slots,
            }
            for group in self.scene.groups
        }
        total = {
            stat: sum(group_budget[stat] for group_budget in per.values())
            for stat in ("strip", "drawn", "free", "slots")
        }
        spent = sum(operation.get("op") == "pack" for operation in self.ops)
        return {"per_group": per, "total": total["strip"], **total, "spent": spent}

    def warnings(self) -> list[str]:
        """The writers' complaints from the last rebuild."""
        return [
            f"{finding.where}: {finding.message}"
            for finding in self.findings
            if finding.level != "info"
        ]


def _refuses(finding: Finding) -> bool:
    return finding.level == "error" and finding.code not in KEEPS
