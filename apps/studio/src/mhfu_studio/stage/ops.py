# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The edit list: every op a stage edit may hold, its keys, and the checks on them.

An op is a JSON object with an `op` kind. Mesh ops edit one vertex group of PMO `sub` (0
terrain, 2 props); a mesh op whose `group` is null edits only the collision. `collision` ops
name collision triangles by chunk and index (past the shipped count: one the list added, in
order), `texture` ops replace an image of the bank. The mesh, collision and texture writers
each act on their half of one list.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mhfu_studio.shell.findings import Finding, Level

if TYPE_CHECKING:
    from .file import StageFile

EditOperation = Mapping[str, Any]

MESH = ("transform", "move", "pack", "sculpt", "replace", "clear", "material")
COLLISION = ("collision",)
TEXTURE = ("texture",)
KINDS = MESH + COLLISION + TEXTURE
RETIRED = {
    "add": "the editor's Add panel writes `pack`: an OBJ packed into a group's primitives",
    "climb": "a climbable wall is a `collision` op with flags.material 9 or 10",
}
"""Kinds older lists name that no writer acts on, and what to write instead."""
SUBS = (0, 2)
UV_MODES = ("keep", "obj", "planar")
FLAG_LIMITS = {"surface": 0xFF, "material": 0xFF, "exclude": 0xFFFF}
SELECTORS = ("vertices", "sphere", "box")
#: the control a finding on an op lands on: the edit in the Selection panel's list
EDIT = "edit"
COLLISION_ONLY = ("move", "clear")
"""Mesh kinds whose `group` may be null: they then move or unlink collision only."""

Check = Callable[[Any], str | None]
_Said = tuple[Level, str, str]


def _num(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _int(value: Any, low: int = 0, high: int | None = None) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and low <= value
        and (high is None or value <= high)
    )


def _vec(length: int, what: str) -> Check:
    def check(value: Any) -> str | None:
        ok = isinstance(value, list | tuple) and len(value) == length and all(map(_num, value))
        return None if ok else f"is {what}: {length} numbers"

    return check


def _bytes(*counts: int) -> Check:
    def check(value: Any) -> str | None:
        ok = (
            isinstance(value, list | tuple)
            and len(value) in counts
            and all(_int(byte, 0, 255) for byte in value)
        )
        return None if ok else f"is {' or '.join(map(str, counts))} values 0..255"

    return check


def _ints(value: Any) -> str | None:
    ok = isinstance(value, list | tuple) and all(_int(item) for item in value)
    return None if ok else "is a list of indices"


def _bool(value: Any) -> str | None:
    return None if isinstance(value, bool) else "is true or false"


def _text(value: Any) -> str | None:
    return None if isinstance(value, str) and value else "is a file name"


def _count(value: Any) -> str | None:
    return None if _int(value) else "is an index"


def _chunk(value: Any) -> str | None:
    return None if value is None or _int(value) else "is a chunk number, or null to sort by normal"


def _sphere(value: Any) -> str | None:
    if _vec(4, "")(value) is None and value[3] >= 0:
        return None
    return "is [x, y, z, radius]"


def _matrix(value: Any) -> str | None:
    rows = value if isinstance(value, list | tuple) else []
    flat = [x for row in rows for x in row] if rows and isinstance(rows[0], list | tuple) else rows
    return None if len(flat) == 16 and all(map(_num, flat)) else "is 16 numbers"


def _flags(value: Any) -> str | None:
    if _int(value, 0, 0xFFFFFFFF):
        return None
    if not isinstance(value, Mapping) or set(value) - set(FLAG_LIMITS):
        return "is {surface, material, exclude} or the whole word"
    bad = [
        name
        for name, high in FLAG_LIMITS.items()
        if name in value and not _int(value[name], 0, high)
    ]
    return f"has {', '.join(bad)} out of range" if bad else None


def _solid(value: Any) -> str | None:
    return None if isinstance(value, bool) or value == "box" else 'is true, false or "box"'


def _tex_coords(value: Any) -> str | None:
    return None if value in UV_MODES else f"is one of {', '.join(UV_MODES)}"


def _triangles(value: Any) -> str | None:
    ok = isinstance(value, list | tuple) and all(
        isinstance(triangle, list | tuple)
        and len(triangle) == 3
        and all(_vec(3, "")(point) is None for point in triangle)
        for triangle in value
    )
    return None if ok else "is triangles of three [x, y, z]"


def _source(value: Any) -> str | None:
    ok = isinstance(value, Mapping) and _int(value.get("stage")) and _int(value.get("slot"))
    return None if ok else "is {stage, slot}"


def _volume(value: Any) -> str | None:
    if not isinstance(value, Mapping) or set(value) - {"sphere", "box", "chunks"}:
        return "is {sphere, box, chunks}"
    for key, check in (("sphere", _sphere), ("box", _vec(6, "[x0, y0, z0, x1, y1, z1]"))):
        if key in value and (problem := check(value[key])):
            return f"{key} {problem}"
    return _ints(value["chunks"]) if "chunks" in value else None


def _any(value: Any) -> str | None:
    return None


def _nonneg(value: Any) -> str | None:
    return None if _num(value) and value >= 0 else "is a number >= 0"


def _one_triangle(value: Any) -> str | None:
    return None if _triangles([value]) is None else "is three [x, y, z]"


_BOX = _vec(6, "[x0, y0, z0, x1, y1, z1]")
_SOLID_KEYS: dict[str, Check] = {
    "solid": _solid,
    "flags": _flags,
    "chunk": _chunk,
    "inflate": _nonneg,
    "collision": _volume,
    "chunks": _ints,
    "collision_obj": _text,
}
_SELECT: dict[str, Check] = {"vertices": _ints, "sphere": _sphere, "box": _BOX}
KEYS: dict[str, dict[str, Check]] = {
    "transform": {
        **_SELECT,
        **_SOLID_KEYS,
        "pivot": _vec(3, "[x, y, z]"),
        "by": _vec(3, "[x, y, z]"),
        "rotate": _vec(3, "degrees about x, y, z"),
        "scale": _vec(3, "[x, y, z]"),
        "matrix": _matrix,
        "margin": _nonneg,
        "selection": _any,
    },
    "move": {**_SELECT, **_SOLID_KEYS, "by": _vec(3, "[x, y, z]")},
    "pack": {
        **_SOLID_KEYS,
        "obj": _text,
        "prims": _ints,
        "first": _count,
        "count": _count,
        "uv": _tex_coords,
        "colour": _bytes(3, 4),
        "collapse": _bool,
        "reindex": _bool,
    },
    "sculpt": {**_SOLID_KEYS, "obj": _text, "first": _count, "collapse": _bool},
    "replace": {**_SOLID_KEYS, "obj": _text, "uv": _tex_coords},
    "clear": {
        "prims": _ints,
        "solid": _solid,
        "sphere": _sphere,
        "box": _BOX,
        "collision": _volume,
        "chunks": _ints,
    },
    "material": {
        "mat": _count,
        "rgba": _bytes(4),
        "ambient": _bytes(4),
        "texture": lambda value: None if _int(value, 0, 255) else "is a bank slot 0..255",
    },
    "collision": {
        "chunk": _chunk,
        "tri": _count,
        "tris": _ints,
        "verts": _one_triangle,
        "flags": _flags,
        "delete": _bool,
        "add": _triangles,
        "solid_box": _BOX,
        "inflate": _nonneg,
    },
    "texture": {
        "slot": _count,
        "png": _text,
        "from": _source,
        "rgb": _bytes(3),
        "keep_palette": _bool,
    },
}
"""Per kind, every key an op may carry besides `op`, `sub` and `group`."""
ASSETS = ("obj", "collision_obj", "png")
"""Keys naming a file, relative to the edit list's folder."""


def parse(raw: object) -> list[dict[str, Any]]:
    """An edit list from decoded JSON: a list of op objects, or `{"ops": [...]}`."""
    if isinstance(raw, Mapping):
        raw = raw.get("ops", [raw])
    if not isinstance(raw, list) or not all(isinstance(entry, dict) for entry in raw):
        raise ValueError("an edit list is a JSON array of objects")
    return raw


def load(path: Path) -> list[dict[str, Any]]:
    try:
        return parse(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: {error}") from None


def sub_of(operation: EditOperation) -> int | None:
    """The PMO a mesh op edits; None for the other halves' ops and for collision-only ones."""
    if operation.get("op") not in MESH or operation.get("group") is None:
        return None
    sub = operation.get("sub", 0)
    return sub if sub in SUBS else None


def touches_collision(operation: EditOperation) -> bool:
    """`collision` ops; `move` and `transform`, whose volume carries the collision inside it
    along; and the mesh ops that give an object a collider (`solid`)."""
    kind = operation.get("op")
    return kind in (*COLLISION, "move", "transform") or (
        kind in MESH and bool(operation.get("solid"))
    )


def touches_textures(operation: EditOperation) -> bool:
    return operation.get("op") in TEXTURE


def edit_number(index: int) -> int:
    """EditOperation `index` as an edit list numbers it: from 1."""
    return index + 1


def place(area: str, index: int) -> str:
    """Where op `index` is: `Pokke village (st139), edit 2`, or `Edit 2` with no `area`."""
    number = edit_number(index)
    return f"{area}, edit {number}" if area else f"Edit {number}"


def check(
    ops: Sequence[EditOperation],
    *,
    base_dir: Path | None = None,
    stage: StageFile | None = None,
    where: str = "",
) -> list[Finding]:
    """Grade an edit list. With `base_dir` the files it names must exist; with `stage` the
    writers run over it and report what they would refuse or could not fit. `where` names
    the area in every finding's place, the writers' too."""
    area = where or (stage.label if stage else "")
    out: list[Finding] = []
    for index, operation in enumerate(ops):
        position_text, target = place(area, index), (stage.number if stage else None, index)
        out += [
            Finding(level, code, message, position_text, target, EDIT)
            for level, code, message in _check_op(operation, base_dir)
        ]
    if stage is not None and not any(finding.level == "error" for finding in out):
        out += [_placed(finding, area) for finding in evidence(stage, ops, base_dir or Path("."))]
    return out


def _placed(finding: Finding, area: str) -> Finding:
    """A writer's finding on an op, its place named for `area`, landing on the edit."""
    found_target = finding.target
    if (
        isinstance(found_target, tuple)
        and len(found_target) == 2
        and isinstance(found_target[1], int)
    ):
        return replace(finding, where=place(area, found_target[1]), focus=EDIT)
    return finding


def evidence(stage: StageFile, ops: Sequence[EditOperation], base_dir: Path) -> list[Finding]:
    """What the writers say about the list on this stage."""
    from .collision import plan
    from .mesh import edits
    from .textures import build

    out: list[Finding] = []
    for edit in edits(stage, ops, base_dir).values():
        out += edit.findings
    if any(touches_collision(operation) for operation in ops):
        out += plan(stage, ops, base_dir).findings
    if any(touches_textures(operation) for operation in ops):
        out += build(stage, ops, base_dir).findings
    return out


def malformed(operation: EditOperation) -> str:
    """Why a writer skips `operation`: the checks' errors on it, "" when it is well formed."""
    return "; ".join(
        message for level, _, message in _check_op(operation, None) if level == "error"
    )


def _check_op(operation: EditOperation, base_dir: Path | None) -> list[_Said]:
    kind = operation.get("op")
    if kind in RETIRED:
        return [("error", "retired-op", f"no writer acts on `{kind}`: {RETIRED[kind]}")]
    if kind not in KEYS:
        return [("error", "unknown-op", f"`{kind}` is not an op ({', '.join(KINDS)})")]
    out: list[_Said] = []
    keys = KEYS[kind]
    for key, value in operation.items():
        if key == "op":
            continue
        if key in keys:
            problem = keys[key](value)
            if problem:
                out.append(("error", "bad-value", f"{key} {problem}"))
        elif kind == "texture" or key not in ("sub", "group"):
            out.append(("warning", "unknown-key", f"`{key}` means nothing to `{kind}`"))
    if kind in MESH:
        out += _mesh(kind, operation)
    elif kind == "collision":
        out += _collision(operation)
    else:
        out += _texture(operation)
    for key in ASSETS:
        name = operation.get(key)
        if base_dir is not None and isinstance(name, str) and name:
            if not (base_dir / name).is_file():
                out.append(("error", "missing-asset", f"{key} names {name}, which is not there"))
    return out


def _mesh(kind: str, operation: EditOperation) -> list[_Said]:
    out: list[_Said] = []
    if operation.get("sub", 0) not in SUBS:
        out.append(
            ("error", "bad-sub", f"sub is 0 (terrain) or 2 (props), not {operation['sub']!r}")
        )
    if "group" not in operation:
        out.append(("error", "no-group", f"{kind} needs a group (null for collision only)"))
    elif operation["group"] is None:
        if kind not in COLLISION_ONLY:
            out.append(
                ("error", "no-group", f"{kind} edits a group; only move and clear take null")
            )
    elif not _int(operation["group"]):
        out.append(("error", "bad-value", "group is a vertex group index"))
    if kind in ("transform", "move"):
        volume = operation.get("collision") or {}
        if not any(key in operation or key in volume for key in SELECTORS):
            out.append(("error", "no-selector", f"{kind} needs vertices, sphere or box"))
    if kind == "move" and "by" not in operation:
        out.append(("error", "no-offset", "move needs `by`"))
    if kind in ("pack", "sculpt", "replace") and "obj" not in operation:
        out.append(("error", "no-obj", f"{kind} needs an `obj`"))
    if kind == "pack" and "prims" in operation and ("first" in operation or "count" in operation):
        out.append(("warning", "prims-and-range", "`prims` overrides `first` and `count`"))
    if kind == "material" and not any(key in operation for key in ("rgba", "ambient", "texture")):
        out.append(
            ("warning", "no-change", "material changes nothing without rgba, ambient or texture")
        )
    return out


def _collision(operation: EditOperation) -> list[_Said]:
    out: list[_Said] = []
    if operation.get("group") is not None:
        out.append(("error", "not-collision-only", "a collision op carries `group: null` or none"))
    if "sub" in operation:
        out.append(("warning", "unknown-key", "`sub` means nothing to `collision`"))
    names = ("tri" in operation) + bool(operation.get("tris"))
    if not names and not operation.get("add") and "solid_box" not in operation:
        out.append(("error", "no-selector", "collision needs tri, tris, add or solid_box"))
    if "verts" in operation and (names != 1 or operation.get("tris")):
        out.append(("error", "bad-value", "verts moves one triangle: give `tri`, not `tris`"))
    if operation.get("delete") and not names:
        out.append(("error", "no-selector", "delete needs tri or tris"))
    if names and operation.get("chunk", 1) is None:
        out.append(("error", "bad-value", "a triangle is named within a chunk, not null"))
    return out


def _texture(operation: EditOperation) -> list[_Said]:
    out: list[_Said] = []
    if "slot" not in operation:
        out.append(("error", "no-slot", "texture needs a `slot`"))
    sources = [key for key in ("png", "from", "rgb") if key in operation]
    if len(sources) != 1:
        out.append(("error", "no-source", "texture takes exactly one of png, from, rgb"))
    return out
