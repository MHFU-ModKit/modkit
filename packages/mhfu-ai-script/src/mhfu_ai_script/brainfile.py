# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A species overlay's brain file: the edits to its rows' native scripts, as TOML.

    bf = brainfile.load("brains/em75.toml")     # brainfile.new(75, "Tigrex") for an empty one
    es = bf.edits(76)                           # the EditSet that covers row 76, or None
    bf.put(es)                                  # a row's edits, kept by `es.row`
    brainfile.save(bf, "brains/em75.toml")

One file per em overlay, `brains/emNN.toml`: `schema`, `overlay`, `label`, display names in
`[pairs]` (keyed `"main,sub"`), `[vars]` (variables 1 to 9) and `[ranges]` (distance ranges 1 to
4, 5 past them), and a `[row.N]` section per species row, each one `EditSet`
(`editset.to_data`). Code a section inserts is source text (`source.render_nodes`, read back by
`parse.nodes`); it carries no ids, because `apply` names new code `u<k>.<i>` in source order, so
they are the same after every load. A file never holds the game's code, only what differs.

`save` writes the normal form: tables and keys sorted, nothing that changes nothing (a section
with no edits, names or notes is left out), `also` sorted. Reading and saving a file in normal
form gives its bytes back; comments in a file are not kept.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomli_w
from mhfu import inject as sticks
from mhfu.files import EM_SPECIES, SPECIES_ROWS, em_label

from mhfu_ai_script import combat_edit, ir, parse, situations, source
from mhfu_ai_script.catalogue import BEYOND, VARS
from mhfu_ai_script.editset import DocError, EditSet

__all__ = [
    "SCHEMA",
    "BrainFile",
    "BrainFileError",
    "code",
    "dumps",
    "filename",
    "load",
    "loads",
    "new",
    "save",
    "twins",
]

SCHEMA = 1
Pair = tuple[int, int]
Plain = dict[str, Any]
_PAIR = re.compile(r"(\d+),(\d+)")
_TOP = ("schema", "overlay", "label", "pairs", "vars", "ranges", "row")
_NUMBERED = {"vars": range(1, VARS + 1), "ranges": range(1, BEYOND + 1)}
"""The numbered name tables and the numbers each names."""


class BrainFileError(ValueError):
    """A file that is no brain file."""


def code(nodes: Sequence[ir.Node]) -> str:
    """New code as the text a file keeps it in: one line a row, each ended."""
    return "".join(f"{line.text}\n" for line in source.render_nodes(nodes))


@dataclass
class BrainFile:
    overlay: int
    label: str = ""
    pairs: dict[Pair, str] = field(default_factory=dict)
    """Display names of move pairs, for the graph and its findings; no bytes depend on them."""
    vars: dict[int, str] = field(default_factory=dict)
    """Display names of script variables 1 to 9."""
    ranges: dict[int, str] = field(default_factory=dict)
    """Display names of distance ranges: 1 to 4 within that limit, 5 past them."""
    rows: dict[int, EditSet] = field(default_factory=dict)
    """The edits by species row, each under its own `es.row`."""

    def edits(self, row: int) -> EditSet | None:
        """The edit set that applies to `row`: its own section, or the one listing it in `also`;
        None when the file has no edits for it."""
        if row in self.rows:
            return self.rows[row]
        return next((edit_set for edit_set in self.rows.values() if row in edit_set.also), None)

    def put(self, edit_set: EditSet) -> None:
        """Keep `edit_set` as its row's edits, replacing any."""
        self.rows[edit_set.row] = edit_set

    def copy(self) -> BrainFile:
        return BrainFile(
            self.overlay,
            self.label,
            dict(self.pairs),
            dict(self.vars),
            dict(self.ranges),
            {row: edit_set.copy() for row, edit_set in self.rows.items()},
        )

    def to_data(self) -> Plain:
        """The file as plain tables, in normal form."""
        self.check()
        out: Plain = {"schema": SCHEMA, "overlay": self.overlay}
        if self.label:
            out["label"] = self.label
        if names := {
            f"{main_action},{sub_action}": name
            for (main_action, sub_action), name in sorted(self.pairs.items())
            if name
        }:
            out["pairs"] = names
        for key, table in (("vars", self.vars), ("ranges", self.ranges)):
            if names := {str(key): name for key, name in sorted(table.items()) if name}:
                out[key] = names
        rows: Plain = {}
        for row, edit_set in sorted(self.rows.items()):
            kept = edit_set.copy().prune()
            kept.also = sorted(set(kept.also))
            kept.build = kept.build.lower()
            data = kept.to_data(code)
            if data.keys() - {"build", "also"}:
                rows[str(row)] = data
        if rows:
            out["row"] = rows
        return out

    def check(self) -> None:
        """Refuse what no file can say: an unknown overlay, a row out of range or in two sections,
        a combo, a share or a situation that is none."""
        if self.overlay not in EM_SPECIES:
            raise BrainFileError(f"{self.overlay} is not one of the em overlays {EM_SPECIES}")
        for key, table in (("vars", self.vars), ("ranges", self.ranges)):
            ok = _NUMBERED[key]
            if bad := sorted(key for key in table if key not in ok):
                raise BrainFileError(f"{key}: {bad[0]} is not {ok.start} to {ok.stop - 1}")
        seen: dict[int, int] = {}
        for row, edit_set in sorted(self.rows.items()):
            if edit_set.row != row:
                raise BrainFileError(f"the edits under row {row} are row {edit_set.row}'s")
            if row in edit_set.also:
                raise BrainFileError(f"row {row} lists itself in also")
            try:
                combat_edit.combos(combat_edit.combo_data(edit_set.combos))
                combat_edit.columns(combat_edit.column_data(edit_set.cells))
                situations.read(situations.data(edit_set.tables))
            except DocError as error:
                raise BrainFileError(f"row {row}: {error}") from None
            for member in (row, *sorted(set(edit_set.also))):
                if not 0 < member < SPECIES_ROWS:
                    raise BrainFileError(
                        f"row {member} is not a species row (1..{SPECIES_ROWS - 1})"
                    )
                if member in seen:
                    raise BrainFileError(
                        f"row {member} is in the sections of row {seen[member]} and {row}"
                    )
                seen[member] = row


def filename(overlay: int) -> str:
    """The file of an em overlay in `brains/`: `em75.toml`, `em01.toml`."""
    return f"{em_label(overlay)}.toml"


def new(overlay: int, label: str = "") -> BrainFile:
    """A file with no edits for an em overlay."""
    brain_file = BrainFile(overlay, label)
    brain_file.check()
    return brain_file


def _has_crlf(value: Any) -> bool:
    """Whether a string in the plain tables holds a CRLF, which a TOML multiline string reads
    back as LF."""
    if isinstance(value, str):
        return "\r\n" in value
    values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return any(_has_crlf(item) for item in values)


def dumps(brain_file: BrainFile) -> str:
    """The file as TOML in normal form; code is multiline text unless a CRLF would be lost."""
    data = brain_file.to_data()
    return tomli_w.dumps(data, multiline_strings=not _has_crlf(data))


def save(brain_file: BrainFile, path: str | Path) -> Path:
    """`brain_file` in normal form at `path`, through a temp file: a reader never sees half of
    it."""
    dst = Path(path)
    data = dumps(brain_file).encode()
    dst.parent.mkdir(parents=True, exist_ok=True)
    return sticks.write_file(dst.parent, dst.name, data)


# ---- reading


def _table(what: str, value: Any) -> Plain:
    if not isinstance(value, dict):
        raise BrainFileError(f"{what} is no table")
    return value


def _pairs(value: Any) -> dict[Pair, str]:
    out: dict[Pair, str] = {}
    for key, name in _table("pairs", value).items():
        match = _PAIR.fullmatch(key)
        if match is None:
            raise BrainFileError(f'pairs: {key!r} is no pair: "main,sub"')
        if not isinstance(name, str):
            raise BrainFileError(f"pairs: the name of {key} is no text")
        out[int(match[1]), int(match[2])] = name
    return out


def _numbered(key: str, value: Any) -> dict[int, str]:
    out: dict[int, str] = {}
    for number, name in _table(key, value).items():
        if not number.isdecimal():
            raise BrainFileError(f"{key}: {number!r} is no number")
        if not isinstance(name, str):
            raise BrainFileError(f"{key}: the name of {number} is no text")
        out[int(number)] = name
    return out


def _codes(data: Mapping[str, Any]) -> Iterator[tuple[str, Any]]:
    """The code texts of a row's data, each with where it is: `insert u2`, `routine spin`."""
    inserts, routines = data.get("insert"), data.get("routine")
    if isinstance(inserts, Mapping):
        for key, value in inserts.items():
            if isinstance(value, Mapping):
                yield f"insert {key}", value.get("code")
    if isinstance(routines, Mapping):
        for key, value in routines.items():
            yield f"routine {key}", value


def _culprit(data: Any) -> str:
    """Which code of a row's data does not parse, as `insert u2: line 3: ...`."""
    for where, text in _codes(data) if isinstance(data, Mapping) else ():
        if isinstance(text, str):
            try:
                parse.nodes(text)
            except parse.ParseError as error:
                return f"{where}: {error}"
    return ""


def _row(key: str, data: Any) -> EditSet:
    if not key.isdecimal():
        raise BrainFileError(f"row {key!r} is no species row number")
    try:
        return EditSet.from_data(int(key), data, parse=parse.nodes)
    except parse.ParseError as error:
        where = _culprit(data)
        raise BrainFileError(f"row {key} {where}" if where else f"row {key}: {error}") from None
    except DocError as error:
        raise BrainFileError(f"row {key}: {error}") from None


def loads(text: str) -> BrainFile:
    """The file `text` is; a BrainFileError says what is wrong."""
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise BrainFileError(f"not TOML: {error}") from None
    if extra := sorted(set(doc) - set(_TOP)):
        raise BrainFileError(f"a brain file has no {extra[0]}")
    if doc.get("schema") != SCHEMA:
        raise BrainFileError(f"schema is {doc.get('schema')!r}, this reads {SCHEMA}")
    overlay, label = doc.get("overlay"), doc.get("label", "")
    if isinstance(overlay, bool) or not isinstance(overlay, int):
        raise BrainFileError("overlay is no number")
    if not isinstance(label, str):
        raise BrainFileError("label is no text")
    brain_file = BrainFile(
        overlay,
        label,
        _pairs(doc.get("pairs", {})),
        _numbered("vars", doc.get("vars", {})),
        _numbered("ranges", doc.get("ranges", {})),
    )
    for key, data in _table("row", doc.get("row", {})).items():
        edit_set = _row(key, data)
        brain_file.rows[edit_set.row] = edit_set
    brain_file.check()
    return brain_file


def load(path: str | Path) -> BrainFile:
    """The brain file at `path`."""
    file_path = Path(path)
    try:
        return loads(file_path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise BrainFileError(f"{file_path}: not UTF-8 text") from None
    except BrainFileError as error:
        raise BrainFileError(f"{file_path}: {error}") from None


# ---- twins


def twins(lifts: Mapping[int, ir.Program]) -> list[list[int]]:
    """The rows whose lifts are the same code at the same places, sorted: the groups whose edits
    can name each other in `also`. The same bytes are not enough: em01's rows 1, 37 and 42 and
    its rows 11, 41 and 49 read as one region and lift as two."""
    groups: dict[tuple[str, int, tuple[tuple[str, int | None], ...]], list[int]] = {}
    for row, program in sorted(lifts.items()):
        text = tuple((line.text, line.pc) for line in source.render(program)[1:])
        groups.setdefault((program.sha1, program.base, text), []).append(row)
    return [rows for rows in groups.values() if len(rows) > 1]
