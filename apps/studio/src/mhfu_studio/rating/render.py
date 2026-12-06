# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The render part: the contact sheets of a build, the request for judges, their judgements read
back and cached, and the part they score.

    index = draw_sheets(manifest, games, out, pac=cached_pac)       # sheets/ and sheets.json
    sheets = sheet_files(out, index)
    found = assess(rubric, sheets, [out / JUDGEMENTS], previous_clips)
    write_request(out, rubric, port, sheets, found)                 # judge_request.json
    part = scored_part(rubric, sheets, found)

The sheets are drawn by `monster.render.sheets` and never here. A judge is a person or an agent
that scores a sheet on every criterion into a `port-judgement` file; the rater only requests,
validates and scores. A judgement counts while its rubric, judge (definition and model) and the
sheet's sha256 match, so an unchanged clip is never judged twice.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mhfu_port.rating.model import (
    ClipScore,
    Judgement,
    JudgeRef,
    Part,
    RatingError,
    SheetJudgement,
    load_judgement,
)
from mhfu_port.rating.rubric import Rubric
from mhfu_port.rating.score import check_judgement, incomplete_part, render_part

from mhfu_studio.monster.commands import draw_sheets
from mhfu_studio.monster.render import sheets as sheet_module

__all__ = [
    "Assessment",
    "JUDGEMENTS",
    "REQUEST",
    "SheetFile",
    "assess",
    "cached_index",
    "draw_sheets",
    "scored_part",
    "sheet_files",
    "write_request",
]

REQUEST = "judge_request.json"
JUDGEMENTS = "judgements"
REQUEST_VERSION = 1
FIRST = 1
ESCALATED = 3
"""Judges a sheet needs once a criterion is a defect or moved against the last build: a second
and a third, the median counts."""
SEVERED_CRITERIA = ("tail",)
"""The severed sheet is judged on the tail alone."""


def cached_index(out: Path) -> sheet_module.Index | None:
    """The index under `out` when it is whole: it loads and every sheet it names is there."""
    try:
        index = sheet_module.read_index(out)
    except (OSError, ValueError):
        return None
    folder = out / sheet_module.FOLDER
    return index if all((folder / sheet.file).is_file() for sheet in index.sheets) else None


@dataclass(frozen=True)
class SheetFile:
    """One sheet on disk: the key a judge names it by, its path under the card and its hash."""

    key: str
    path: str
    sha256: str
    severed: bool
    slot: int | None
    iou: float | None

    def criteria(self, rubric: Rubric) -> tuple[str, ...]:
        """What a judge scores the sheet on: the request, the check and the score all use it."""
        if self.severed:
            return SEVERED_CRITERIA
        return tuple(item.id for item in rubric.render.criteria)


def sheet_files(out: Path, index: sheet_module.Index) -> list[SheetFile]:
    """The sheets of `index` with their hashes; a severed sheet has no slot."""
    folder = out / sheet_module.FOLDER
    return [
        SheetFile(
            Path(sheet.file).stem,
            f"{sheet_module.FOLDER}/{sheet.file}",
            hashlib.sha256((folder / sheet.file).read_bytes()).hexdigest(),
            sheet.severed,
            None if sheet.severed else sheet.slot,
            sheet.silhouette_iou,
        )
        for sheet in index.sheets
    ]


@dataclass
class Assessment:
    """What the judgements on disk say of the current sheets."""

    judge: JudgeRef | None = None
    """The newest valid judgement's judge: the one that counts."""
    entries: dict[str, list[SheetJudgement]] = field(default_factory=dict)
    needed: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def open(self) -> list[str]:
        """The sheet keys that still lack judgements."""
        return [key for key, need in self.needed.items() if len(self.entries.get(key, ())) < need]


def _median(entries: Sequence[SheetJudgement], criterion: str) -> int | None:
    values = [entry.scores[criterion] for entry in entries if entry.scores.get(criterion)]
    return statistics.median_low(values) if values else None  # type: ignore[type-var]


def _scores(rubric: Rubric, entries: Sequence[SheetJudgement]) -> dict[str, int | None]:
    return {criterion.id: _median(entries, criterion.id) for criterion in rubric.render.criteria}


def _files(directories: Sequence[Path]) -> list[Path]:
    """Each judgement file once, though a folder is named twice (the card's own is in the cache)."""
    return sorted(
        {path.resolve() for directory in directories for path in directory.glob("*.json")}
    )


def assess(
    rubric: Rubric,
    sheets: Sequence[SheetFile],
    directories: Sequence[Path],
    previous: Mapping[str, ClipScore] | None = None,
) -> Assessment:
    """Read every judgement file of `directories` against `sheets`: those of the rubric and of the
    newest judge count, a sheet entry only while its hash matches and it passes
    `check_judgement`; each sheet needs one judge, three where an entry is a defect or moved by
    one or more against `previous` (the last build's clips by key)."""
    known = {sheet.key: sheet for sheet in sheets}
    found = Assessment()
    loaded: list[tuple[Path, Judgement]] = []
    for path in _files(directories):
        try:
            loaded.append((path, load_judgement(path)))
        except (RatingError, OSError) as error:
            found.problems.append(f"{path.name}: {str(error).splitlines()[0]}")
    usable = sorted(
        (item for item in loaded if item[1].rubric == rubric.ref()),
        key=lambda item: item[1].created,
    )
    if usable:
        found.judge = usable[-1][1].judge
    for path, judgement in usable:
        if judgement.judge != found.judge:
            continue
        for sheet in judgement.sheets:
            if sheet.clip not in known:
                continue
            single = Judgement(
                judgement.judge, judgement.rubric, judgement.created, [sheet], judgement.version
            )
            own = known[sheet.clip]
            requested, asked = {sheet.clip: own.sha256}, {sheet.clip: own.criteria(rubric)}
            if problem := check_judgement(single, rubric, requested, asked):
                found.problems += [f"{path.name}: {text}" for text in problem]
            else:
                found.entries.setdefault(sheet.clip, []).append(sheet)
    for item in sheets:
        entries = found.entries.get(item.key, [])
        found.needed[item.key] = ESCALATED if _escalate(rubric, entries, previous, item) else FIRST
    return found


def _escalate(
    rubric: Rubric,
    entries: Sequence[SheetJudgement],
    previous: Mapping[str, ClipScore] | None,
    sheet: SheetFile,
) -> bool:
    if not entries:
        return False
    scores = _scores(rubric, entries[:FIRST])
    if any(score is not None and score <= rubric.render.defect_at for score in scores.values()):
        return True
    before = (previous or {}).get(sheet.key)
    return before is not None and any(
        score is not None and (old := before.scores.get(name)) is not None and abs(score - old) >= 1
        for name, score in scores.items()
    )


def write_request(
    out: Path, rubric: Rubric, port: str, build: str, sheets: Sequence[SheetFile], found: Assessment
) -> Path:
    """`judge_request.json`: the rubric and exactly the sheets that lack valid judgements."""
    wanted = set(found.open())
    request = {
        "version": REQUEST_VERSION,
        "port": port,
        "build": build,
        "rubric": {
            "version": rubric.version,
            "sha256": rubric.sha256,
            "anchors": rubric.render.anchors,
            "criteria": [
                {"id": criterion.id, "judged": criterion.judged}
                for criterion in rubric.render.criteria
            ],
        },
        "judgements": JUDGEMENTS,
        "sheets": [
            {
                "clip": sheet.key,
                "file": sheet.path,
                "sha256": sheet.sha256,
                "criteria": list(sheet.criteria(rubric)),
                "have": len(found.entries.get(sheet.key, ())),
                "need": found.needed[sheet.key],
            }
            for sheet in sheets
            if sheet.key in wanted
        ],
    }
    path = out / REQUEST
    path.write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
    return path


def clip_scores(rubric: Rubric, sheets: Sequence[SheetFile], found: Assessment) -> list[ClipScore]:
    """The judged clips: the median of each criterion over the judges of the sheet; a severed
    sheet keeps its tail only."""
    out = []
    for sheet in sheets:
        entries = found.entries.get(sheet.key)
        if not entries:
            continue
        asked = sheet.criteria(rubric)
        scores = {
            name: score if name in asked else None
            for name, score in _scores(rubric, entries).items()
        }
        out.append(ClipScore(sheet.key, sheet.path, scores, slot=sheet.slot, iou=sheet.iou))
    return out


def scored_part(rubric: Rubric, sheets: Sequence[SheetFile], found: Assessment) -> Part:
    """The render part, or an incomplete one while any sheet lacks the judges it needs."""
    if not sheets or found.open():
        return incomplete_part(rubric, "render")
    return render_part(rubric, clip_scores(rubric, sheets, found))
