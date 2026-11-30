# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map table as rows of sections, entry area first; the village is row 0.

On screen a row is a "map" and a section an "area" (`mhfu.stage.row_name`, `stage_title`).
Day/night twins share their collision bytes, paired by hash, not by an offset that holds for one
map only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field

from mhfu import files
from mhfu import stage as mhfu_stage
from mhfu.files import Extracted
from mhfu.stage import row_name, stage_name, stage_title

from mhfu_map_edit.file import COLLISION, StageFile

__all__ = [
    "Atlas",
    "MapRow",
    "ORPHAN_STAGES",
    "Section",
]

PLACEHOLDER = 2048
"""A stub stage is this many bytes or fewer."""

ORPHAN_STAGES = (126, 198, 199, 200)
"""Complete maps no row references: a cut section and three unconnected arenas."""


@dataclass
class Section:
    """A stage in a row; `slot` is its index there (0 the entry area)."""

    stage: int
    slot: int
    row: int
    name: str
    is_entry: bool
    present: bool = True
    """The file is a real map, not a placeholder."""
    size: int = 0


@dataclass
class MapRow:
    index: int
    name: str
    sections: list[Section] = field(default_factory=list)

    @property
    def entry(self) -> Section | None:
        return self.sections[0] if self.sections else None

    @property
    def stages(self) -> list[int]:
        return [section.stage for section in self.sections]

    def slot_of(self, stage: int) -> int | None:
        return next((section.slot for section in self.sections if section.stage == stage), None)


class Atlas:
    """The rows of `game_sub.ovl` (or `table`), read once; overlays are read on demand."""

    def __init__(self, game: Extracted, table: Sequence[Sequence[int]] | None = None) -> None:
        self.game = game
        self.rows: list[MapRow] = []
        self._by_stage: dict[int, list[tuple[int, int]]] = {}
        self._overlays: dict[int, mhfu_stage.StageOverlay | None] = {}
        for row_index, stages in enumerate(
            mhfu_stage.read_map_table(game) if table is None else table
        ):
            row = MapRow(row_index, row_name(row_index))
            for slot, stage in enumerate(stages):
                size = self.size(stage)
                row.sections.append(
                    Section(
                        stage,
                        slot,
                        row_index,
                        stage_name(stage),
                        slot == 0,
                        size > PLACEHOLDER,
                        size,
                    )
                )
                self._by_stage.setdefault(stage, []).append((row_index, slot))
            self.rows.append(row)

    def size(self, stage: int) -> int:
        try:
            return self.game.path(files.stage_pac(stage)).stat().st_size
        except (OSError, ValueError):
            return 0

    def row(self, index: int) -> MapRow:
        return self.rows[index]

    @property
    def village(self) -> MapRow:
        return self.rows[0]

    def live_rows(self) -> list[MapRow]:
        """Rows with at least one section."""
        return [row for row in self.rows if row.sections]

    def rows_of(self, stage: int) -> list[tuple[int, int]]:
        """(row, slot) of every row naming the stage."""
        return list(self._by_stage.get(stage, ()))

    def section(self, stage: int, row: int | None = None) -> Section | None:
        hits = [hit for hit in self.rows_of(stage) if row is None or hit[0] == row]
        if not hits:
            return None
        row_index, slot = hits[0]
        return self.rows[row_index].sections[slot]

    def overlay(self, stage: int) -> mhfu_stage.StageOverlay | None:
        if stage not in self._overlays:
            try:
                self._overlays[stage] = mhfu_stage.StageOverlay.read(self.game, stage)
            except (OSError, ValueError):
                self._overlays[stage] = None
        return self._overlays[stage]

    def arrivals(self, stage: int) -> list[tuple[int, mhfu_stage.Exit]]:
        """(from stage, exit) of every exit in the stage's rows that lands in it: an exit's
        `dest` is in the target's frame, so only these can be drawn here."""
        out = []
        seen: set[int] = set()
        for row_index, _ in self.rows_of(stage):
            for section in self.rows[row_index].sections:
                if section.stage == stage or section.stage in seen or not section.present:
                    continue
                seen.add(section.stage)
                overlay = self.overlay(section.stage)
                out += [
                    (section.stage, stage_exit)
                    for stage_exit in (overlay.exits() if overlay else [])
                    if stage_exit.target == stage
                ]
        return out

    def unreferenced(self) -> list[int]:
        """Stage files that exist and no row names."""
        return [
            stage
            for stage in files.STAGES[1:]
            if stage not in self._by_stage and self.size(stage) > 0
        ]

    def twins(self) -> dict[int, list[int]]:
        """Per stage, the others sharing its collision bytes."""
        groups: dict[str, list[int]] = {}
        for row in self.rows:
            for section in row.sections:
                if not section.present:
                    continue
                try:
                    data = StageFile.read(self.game, section.stage).entry(COLLISION)
                except (OSError, ValueError):
                    continue
                members = groups.setdefault(hashlib.sha1(data).hexdigest(), [])
                if section.stage not in members:
                    members.append(section.stage)
        return {
            stage: [twin for twin in twin_group if twin != stage]
            for twin_group in groups.values()
            for stage in twin_group
        }

    def describe(self, row: int | None = None) -> str:
        lines = []
        for map_row in [self.rows[row]] if row is not None else self.live_rows():
            lines.append(
                f"row {map_row.index:2d}  {map_row.name:<28} {len(map_row.sections)} sections"
            )
            for section in map_row.sections:
                entry = "entry " if section.is_entry else "      "
                stub = "" if section.present else "(placeholder)"
                lines.append(
                    f"   [{section.slot:2d}] {stage_title(section.stage):<33} {entry}{stub}"
                )
        return "\n".join(lines)
