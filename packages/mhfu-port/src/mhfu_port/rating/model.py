# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The documents of a port rating: scorecard and judgement (JSON), owner rating (TOML).

    card = scorecard_from_text(path.read_text())     # raises RatingError listing every problem
    path.write_text(dumps_scorecard(card))

Each document carries a `version` that rises with any change to a field; a file of another
version is refused rather than read wrongly. Plain data through `mhfu.codec`, every field written.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, TypeVar

import tomli_w
from mhfu import codec

__all__ = [
    "BuildIdentity",
    "ClipScore",
    "JUDGEMENT_VERSION",
    "Judgement",
    "JudgeRef",
    "Metric",
    "MetricVerdict",
    "OWNER_RATING_VERSION",
    "Overall",
    "OwnerRating",
    "Part",
    "PartName",
    "PortRating",
    "RatingError",
    "Regression",
    "RubricRef",
    "SCORECARD_VERSION",
    "Scalar",
    "Scorecard",
    "SheetJudgement",
    "Verdict",
    "dumps_judgement",
    "dumps_owner_rating",
    "dumps_scorecard",
    "judgement_from_text",
    "load_judgement",
    "load_owner_rating",
    "load_scorecard",
    "owner_rating_from_text",
    "scorecard_from_text",
]

SCORECARD_VERSION = 2
JUDGEMENT_VERSION = 1
OWNER_RATING_VERSION = 1

Scalar = bool | int | float | str
MetricVerdict = Literal["pass", "warn", "fail", "undecided", "n/a", "absent"]
Verdict = Literal["pass", "warn", "fail", "incomplete"]
PartName = Literal["static", "render", "live"]


class Versioned(Protocol):
    """A document that names its format version."""

    version: int


Document = TypeVar("Document", bound=Versioned)


class RatingError(ValueError):
    """A rating document that is no valid JSON or TOML, does not fit, or has another version."""


@dataclass
class RubricRef:
    """The rubric a document was scored or judged with."""

    version: int
    sha256: str


@dataclass
class JudgeRef:
    """The render judge: its definition file's sha256 and the model that ran it."""

    definition_sha256: str = ""
    model: str = ""


@dataclass
class BuildIdentity:
    """What was rated; `id` is `<pac name>@<pac sha256[:8]>` and keys the card.

    `prx_sha256`, `emulator` and `save_sha256` come from the live results, which must agree.
    """

    id: str
    manifest_sha256: str
    pac_sha256: str
    lua_sha256: dict[str, str]
    builder_sha256: str
    data: dict[str, str]
    """sha256 of every donor and host game file the build read, by name."""
    modkit: str
    """The commit, with `+dirty` when the tree differs."""
    prx_sha256: str = ""
    emulator: str = ""
    save_sha256: str = ""
    scenario_sha256: dict[str, str] = field(default_factory=dict)
    """sha256 of each scenario file the live runs ran, by file name: runs compare only when the
    files match."""


@dataclass
class Metric:
    """One measured quantity with its verdict; live metrics keep every run's value in `runs`."""

    id: str
    verdict: MetricVerdict
    value: Scalar | None = None
    unit: str = ""
    rule: str = ""
    source: str = ""
    runs: list[Scalar] = field(default_factory=list)
    interval: tuple[float, float] | None = None
    """The distribution-free 90 % interval of the median over `runs`."""
    samples: int = 0
    """How many runs or judged sheets the value is over."""
    detail: str = ""
    findings: list[str] = field(default_factory=list)


@dataclass
class ClipScore:
    """One judged sheet: the judges' median per criterion (None where the sheet cannot show it)."""

    clip: str
    sheet: str
    """Path of the sheet relative to the card's directory."""
    scores: dict[str, int | None]
    score: float | None = None
    """The weighted mean of `scores` under the rubric; None when no criterion was judged."""
    slot: int | None = None
    iou: float | None = None
    """Silhouette IoU of donor against port, the clip's lowest cell."""


@dataclass
class Part:
    """static, render or live: its verdict, its 0-100 score and its metrics."""

    name: PartName
    verdict: Verdict
    score: float | None
    weight: float
    metrics: list[Metric] = field(default_factory=list)
    clips: list[ClipScore] = field(default_factory=list)
    """The render part's judged sheets."""


@dataclass
class Overall:
    """The card's verdict and score; `gates` names the failed gate metrics."""

    verdict: Verdict
    score: float | None
    gates: list[str] = field(default_factory=list)


@dataclass
class Regression:
    """A metric that got worse against the previous card, with the test that says so."""

    metric: str
    before: Scalar | None
    now: Scalar | None
    test: str
    rule: str


@dataclass
class Scorecard:
    """A port build's rating; the JSON is the source and `markdown.markdown` the only view."""

    port: str
    build: BuildIdentity
    rubric: RubricRef
    judge: JudgeRef
    created: str
    """UTC, ISO 8601."""
    parts: list[Part]
    overall: Overall
    regressions: list[Regression] = field(default_factory=list)
    against: str | None = None
    """The id of the build this card was compared with."""
    artifacts: list[str] = field(default_factory=list)
    """Paths relative to the card's directory."""
    version: int = SCORECARD_VERSION


@dataclass
class SheetJudgement:
    """One judge's scores for one sheet; a reason for every score below 5."""

    clip: str
    sheet_sha256: str
    scores: dict[str, int | None]
    reasons: dict[str, str] = field(default_factory=dict)


@dataclass
class Judgement:
    """One judge's file (`port-judgement`): what judged, with which rubric, and every score."""

    judge: JudgeRef
    rubric: RubricRef
    created: str
    sheets: list[SheetJudgement]
    version: int = JUDGEMENT_VERSION


@dataclass
class PortRating:
    """The owner's numbers (1-5) for one port build."""

    name: str
    build: str
    overall: int
    parts: dict[str, int] = field(default_factory=dict)
    clips: dict[str, int] = field(default_factory=dict)


@dataclass
class OwnerRating:
    """The owner's calibration ratings (`owner-rating`), TOML."""

    rater: str
    date: str
    rubric_version: int
    ports: list[PortRating] = field(metadata=codec.keyed("port"))
    version: int = OWNER_RATING_VERSION


def _verified(document: Document | None, found: list[str], version: int) -> Document:
    """`document` if it decoded cleanly and has `version`, else RatingError with every problem."""
    if document is not None and document.version != version:
        found.append(f"version {document.version}: this reader knows {version}")
    if found or document is None:
        raise RatingError("\n".join(found))
    return document


def _from_file(parse: Callable[[str], Document], path: str | Path) -> Document:
    try:
        return parse(Path(path).read_text(encoding="utf-8"))
    except RatingError as error:
        raise RatingError(f"{path}:\n{error}") from error


def scorecard_from_text(text: str) -> Scorecard:
    """A scorecard from JSON text; raises RatingError listing every problem."""
    found: list[str] = []
    card = codec.from_json(Scorecard, text, "scorecard", found)
    return _verified(card, found, SCORECARD_VERSION)


def load_scorecard(path: str | Path) -> Scorecard:
    """`scorecard_from_text` of a file; the error names the file."""
    return _from_file(scorecard_from_text, path)


def dumps_scorecard(card: Scorecard) -> str:
    """The JSON text: every field, in declaration order, two-space indent, a final newline."""
    return codec.to_json(card)


def judgement_from_text(text: str) -> Judgement:
    """A judgement from JSON text; raises RatingError listing every problem."""
    found: list[str] = []
    judgement = codec.from_json(Judgement, text, "judgement", found)
    return _verified(judgement, found, JUDGEMENT_VERSION)


def load_judgement(path: str | Path) -> Judgement:
    """`judgement_from_text` of a file; the error names the file."""
    return _from_file(judgement_from_text, path)


def dumps_judgement(judgement: Judgement) -> str:
    """The JSON text, as `dumps_scorecard`."""
    return codec.to_json(judgement)


def owner_rating_from_text(text: str) -> OwnerRating:
    """An owner rating from TOML text; raises RatingError listing every problem."""
    found: list[str] = []
    try:
        rating = codec.decode(OwnerRating, tomllib.loads(text), "owner rating", found)
    except tomllib.TOMLDecodeError as error:
        raise RatingError(f"not TOML: {error}") from error
    return _verified(rating, found, OWNER_RATING_VERSION)


def load_owner_rating(path: str | Path) -> OwnerRating:
    """`owner_rating_from_text` of a file; the error names the file."""
    return _from_file(owner_rating_from_text, path)


def dumps_owner_rating(rating: OwnerRating) -> str:
    """The TOML text: every field, in declaration order."""
    return tomli_w.dumps(codec.encode(rating, defaults=True))
