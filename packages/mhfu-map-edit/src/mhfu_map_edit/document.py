# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A map mod on disk: `map.toml` and one edit list per stage, plus the assets its ops name.

    [map]
    name = "snowy_camp"
    row = 11                      # the map row, so the editor knows the sections

    [[stage]]
    number = 98
    ops = "st098.json"            # the schema of `stage.ops`

    [[point]]                     # the schema of `mhfu.points`, which `mhfu rig goto` reads
    name = "tigrex_wall"
    stage = 97
    at = [10900.0, 325.0, 9200.0]

Stages naming the same list (a night twin) share it: editing one edits both. The loaded
stage's list is its edit session's own, so undo, redo and dirty go through the session. A stage
whose list is empty (every edit undone) is neither saved nor a change. Points are the
document's own: a change to them is a change, outside undo.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import tomli_w
from mhfu import points
from mhfu.files import Extracted
from mhfu.findings import Finding
from mhfu.points import Point
from mhfu.stage import stage_title

from mhfu_map_edit import collision, evidence, mesh, textures
from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.file import StageFile

if TYPE_CHECKING:
    from mhfu_map_edit.edit import EditSession

__all__ = [
    "DocumentError",
    "MANIFEST",
    "MapDocument",
    "check_file",
]

MANIFEST = "map.toml"
SCHEMA = 1
"""The version of `export.json`."""
EditOperation = dict[str, Any]


class DocumentError(ValueError):
    """The document cannot be loaded at all."""


@dataclass
class StageEntry:
    number: int
    ops_file: str
    ops: list[EditOperation] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"st{self.number:03d}"


def default_file(number: int) -> str:
    return f"st{number:03d}.json"


def check_file(path: Path) -> MapDocument:
    """Load `path` and raise DocumentError on any error-level op finding (the schema check)."""
    doc = MapDocument.load(path)
    errors = [
        str(finding)
        for stage in doc.stages
        for finding in stage_ops.check(stage.ops, base_dir=doc.directory, where=stage.label)
        if finding.level == "error"
    ]
    if errors:
        raise DocumentError(f"{doc.path}: " + "; ".join(errors))
    return doc


class MapDocument:
    """The shell's `Document`; `game` is the evidence the checks and the export need."""

    def __init__(
        self,
        name: str,
        row: int | None = None,
        directory: Path | None = None,
        description: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.row = row
        self.directory = directory
        self.description = description
        #: the [map] table's other keys, kept for the round trip
        self.extra: dict[str, Any] = dict(extra or {})
        self.stages: list[StageEntry] = []
        self.points: list[Point] = []
        self.session: EditSession | None = None
        self.game: Extracted | None = None
        self._files: dict[int, StageFile] = {}
        self._changes = 0
        self._saved = self._state()
        self._dirty_at: tuple[int, int, int] = (-1, 0, 0)
        self._dirty = False

    @classmethod
    def untitled(cls, row: int | None = None) -> MapDocument:
        return cls("untitled", row)

    @property
    def path(self) -> Path | None:
        return None if self.directory is None else self.directory / MANIFEST

    def suggested(self) -> Path:
        """`<name, else the first area>/map.toml`."""
        first = self.stages[0].label if self.stages else "map"
        return Path(first if self.name == "untitled" else self.name) / MANIFEST

    # the stages

    def stage(self, number: int) -> StageEntry | None:
        return next((entry for entry in self.stages if entry.number == number), None)

    def ensure_stage(
        self,
        number: int,
        ops_file: str | None = None,
        ops: list[EditOperation] | None = None,
        row: int | None = None,
    ) -> StageEntry:
        """The stage's entry, added when missing: over `ops` (a session's own list), else the
        list another stage keeps in that file, else a new one. A document without a row takes
        `row`, the map the stage was loaded from."""
        entry = self.stage(number)
        if entry is None:
            file = ops_file or default_file(number)
            shared = next((entry.ops for entry in self.stages if entry.ops_file == file), None)
            if ops is None:
                ops = shared if shared is not None else []
            entry = StageEntry(number, file, ops)
            self.stages.append(entry)
            if self.row is None:
                self.row = row
            self.touch()
        return entry

    def kept(self) -> list[StageEntry]:
        """The stages a save writes: those with edits."""
        return [entry for entry in self.stages if entry.ops]

    def shared_lists(self) -> dict[str, list[int]]:
        """Per ops file, the stages using it."""
        out: dict[str, list[int]] = {}
        for entry in self.stages:
            out.setdefault(entry.ops_file, []).append(entry.number)
        return out

    def touch(self) -> None:
        """Something besides the session changed."""
        self._changes += 1

    # the points

    def point(self, name: str) -> Point | None:
        return next((point for point in self.points if point.name == name), None)

    def put_point(self, point: Point, replacing: str | None = None) -> None:
        """Add `point`, or put it in the place of the point named `replacing`; raises
        PointError for a bad point or a name another point has."""
        point.check()
        others = [
            existing_point for existing_point in self.points if existing_point.name != replacing
        ]
        if any(existing_point.name == point.name for existing_point in others):
            raise points.PointError(f"a point is already named {point.name}")
        found_index = next(
            (
                index
                for index, existing_point in enumerate(self.points)
                if existing_point.name == replacing
            ),
            None,
        )
        if found_index is None:
            self.points.append(point)
        else:
            self.points[found_index] = point
        self.touch()

    def remove_point(self, name: str) -> None:
        self.points = [point for point in self.points if point.name != name]
        self.touch()

    def new_point_name(self, base: str = "point") -> str:
        names = {point.name for point in self.points}
        return next(
            f"{base}_{suffix}"
            for suffix in range(1, len(names) + 2)
            if f"{base}_{suffix}" not in names
        )

    # loading and saving

    @classmethod
    def load(cls, path: Path) -> MapDocument:
        """`map.toml`, or the folder holding it, and every list it names."""
        manifest_path = path / MANIFEST if path.is_dir() else path
        if not manifest_path.is_file():
            raise DocumentError(f"no {MANIFEST} at {manifest_path}")
        try:
            data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise DocumentError(f"{manifest_path}: {error}") from None
        section = data.get("map")
        if not isinstance(section, dict) or "name" not in section:
            raise DocumentError(f"{manifest_path}: a [map] table with a name is required")
        row = section.get("row")
        if row is not None and (not isinstance(row, int) or isinstance(row, bool)):
            raise DocumentError(f"{manifest_path}: map.row must be an integer")
        extra = {
            key: value
            for key, value in section.items()
            if key not in ("name", "row", "description")
        }
        doc = cls(
            str(section["name"]),
            row,
            manifest_path.parent,
            str(section.get("description", "")),
            extra,
        )
        lists: dict[str, list[EditOperation]] = {}
        for index, stage_data in enumerate(data.get("stage", [])):
            number = stage_data.get("number") if isinstance(stage_data, dict) else None
            if not isinstance(number, int) or isinstance(number, bool):
                raise DocumentError(f"{manifest_path}: [[stage]] {index} needs an integer `number`")
            if doc.stage(number) is not None:
                raise DocumentError(f"{manifest_path}: st{number:03d} is listed twice")
            file = str(stage_data.get("ops", default_file(number)))
            if file not in lists:
                ops_path = manifest_path.parent / file
                if not ops_path.is_file():
                    raise DocumentError(
                        f"{manifest_path}: st{number:03d} names {ops_path}, which does not exist"
                    )
                try:
                    lists[file] = stage_ops.load(ops_path)
                except ValueError as error:
                    raise DocumentError(str(error)) from None
            doc.stages.append(StageEntry(number, file, lists[file]))
        try:
            doc.points = points.parse(data.get("point", []))
        except points.PointError as error:
            raise DocumentError(f"{manifest_path}: {error}") from None
        doc._saved = doc._state()
        return doc

    def save(self, path: Path | None = None) -> Path:
        """Writes the lists and `map.toml` into `path` (the folder, or its map.toml), or where
        the document came from. Returns the manifest's path."""
        if path is not None:
            directory = path.parent if path.name == MANIFEST or path.suffix == ".toml" else path
            if self.name == "untitled":
                self.name = directory.name
            self.directory = directory
        if self.directory is None:
            raise ValueError("the document has no folder yet: pick one (Save As, or Document)")
        folder = self.directory
        folder.mkdir(parents=True, exist_ok=True)
        for file, ops in self._lists().items():
            (folder / file).parent.mkdir(parents=True, exist_ok=True)
            (folder / file).write_text(json.dumps(ops, indent=1) + "\n", encoding="utf-8")
        manifest_path = folder / MANIFEST
        manifest_path.write_bytes(tomli_w.dumps(self.manifest()).encode())
        if self.session is not None:
            self.session.base_dir = folder
        self._saved = self._state()
        self._dirty_at = (-1, 0, 0)
        return manifest_path

    def manifest(self) -> dict[str, Any]:
        """`map.toml` as a dict."""
        table: dict[str, Any] = {"name": self.name}
        if self.row is not None:
            table["row"] = self.row
        if self.description:
            table["description"] = self.description
        table.update(self.extra)
        out: dict[str, Any] = {"map": table}
        if stages := [{"number": entry.number, "ops": entry.ops_file} for entry in self.kept()]:
            out["stage"] = stages
        if self.points:
            out["point"] = points.dump(self.points)
        return out

    def _lists(self) -> dict[str, list[EditOperation]]:
        return {entry.ops_file: entry.ops for entry in self.kept()}

    def _state(self) -> str:
        """What a save writes; the row only with a stage it places (the first edit sets it)."""
        manifest = self.manifest()
        if "stage" not in manifest:
            manifest["map"].pop("row", None)
        return json.dumps([manifest, self._lists()], sort_keys=True)

    @property
    def dirty(self) -> bool:
        session = self.session
        state_key = (self._changes, id(session), session.revision if session else 0)
        if state_key != self._dirty_at:
            self._dirty_at = state_key
            self._dirty = self._state() != self._saved
        return self._dirty

    # undo and redo: the loaded stage's session

    def can_undo(self) -> bool:
        return self.session is not None and self.session.can_undo()

    def can_redo(self) -> bool:
        return self.session is not None and self.session.can_redo()

    def undo(self) -> None:
        if self.session is not None:
            self.session.undo()

    def redo(self) -> None:
        if self.session is not None:
            self.session.redo()

    # checks and export

    def file(self, number: int) -> StageFile:
        """The shipped stage, read once."""
        if self.game is None:
            raise ValueError("no extracted game: set MHFU_DATA")
        if number not in self._files:
            self._files[number] = StageFile.read(self.game, number)
        return self._files[number]

    def findings(self) -> list[Finding]:
        """The op checks of `stage.ops` per stage (with the writers when the game is there),
        and the document's own."""
        out: list[Finding] = []
        if not self.stages and not self.points and self.directory is not None:
            fix = "Open an area in Areas and edit it: the document names it then."
            out.append(Finding("warning", "no-stages", "the document names no stage", fix=fix))
        for file, users in self.shared_lists().items():
            if len(users) > 1:
                names = ", ".join(f"st{number:03d}" for number in users)
                msg, fix = f"{file} is used by {names}", "Nothing to change if you meant it."
                out.append(Finding("info", "shared-list", msg, file, fix=fix))
        if self.stages and self.game is None:
            out.append(
                Finding(
                    "warning",
                    "no-evidence",
                    "no extracted game: the checks that need a stage were skipped",
                    fix="Set MHFU_DATA to the extracted game and start the studio again.",
                )
            )
        for entry in self.stages:
            stage_file, area = None, stage_title(entry.number)
            if self.game is not None:
                try:
                    stage_file = self.file(entry.number)
                except (OSError, ValueError) as error:
                    fix = "Check the area's number in map.toml, or extract the game again."
                    out.append(
                        Finding(
                            "error", "no-stage", str(error), area, (entry.number, None), fix=fix
                        )
                    )
            out += evidence.check(entry.ops, base_dir=self.directory, stage=stage_file, where=area)
        return out

    def export(self, out_dir: Path) -> dict[str, Any]:
        """Per stage, the resident-safe bytes each half needs, and `export.json`:
        `stNNN_sub{0,2}.bin` (a mesh that would move a block is left out), the collision plan
        as `stNNN_collision.json`, the bank as `stNNN_sub1.bin`."""
        out_dir.mkdir(parents=True, exist_ok=True)
        base = self.directory or Path(".")
        manifest: dict[str, Any] = {"schema": SCHEMA, "name": self.name, "row": self.row}
        stages = []
        for entry in self.kept():
            stage_file = self.file(entry.number)
            rec: dict[str, Any] = {"stage": entry.number, "ops": len(entry.ops), "mesh": {}}
            rec["collision"] = rec["texture"] = None
            for sub, stage_edit in mesh.edits(stage_file, entry.ops, base).items():
                name = f"{entry.label}_sub{sub}.bin"
                if stage_edit.safe:
                    (out_dir / name).write_bytes(stage_edit.data)
                runs = stage_edit.runs() if len(stage_edit.data) == len(stage_edit.original) else []
                rec["mesh"][str(sub)] = {
                    "file": name if stage_edit.safe else None,
                    "safe": stage_edit.safe,
                    "bytes": sum(length for _, length in runs),
                    "runs": len(runs),
                    "applied": stage_edit.applied,
                    "size": len(stage_edit.data),
                }
            if any(stage_ops.touches_collision(operation) for operation in entry.ops):
                plan = collision.serialise(collision.plan(stage_file, entry.ops, base))
                name = f"{entry.label}_collision.json"
                (out_dir / name).write_text(json.dumps(plan, indent=1), encoding="utf-8")
                cells = sum(len(cell_list) for cell_list in plan["cells"].values())
                rec["collision"] = {
                    "file": name,
                    "moved": len(plan["moved"]),
                    "added": len(plan["added"]),
                    "cells": cells,
                }
            if any(stage_ops.touches_textures(operation) for operation in entry.ops):
                bank = textures.build(stage_file, entry.ops, base)
                name = f"{entry.label}_sub1.bin"
                (out_dir / name).write_bytes(bank.data)
                rec["texture"] = {"file": name, "size": len(bank.data)}
            stages.append(rec)
        manifest["stages"] = stages
        (out_dir / "export.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        return manifest
