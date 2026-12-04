# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The rubric: metrics, marks, criteria, weights and the finding-code prefix map, as data.

    rubric = default_rubric()                  # rubric.toml, version 1
    rubric.metric_for("HITBOX_RADIUS")         # "hitbox_sync"
    ref = rubric.ref()                         # what a card records as its rubric

The file is the single source: the scorer, the Markdown rule text and a human rater all read it.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal

from mhfu import codec

from .model import RatingError, RubricRef

__all__ = [
    "Criterion",
    "FindingMap",
    "MetricRule",
    "PARTS",
    "Points",
    "RenderRules",
    "Rubric",
    "Thresholds",
    "default_rubric",
    "load_rubric",
    "loads_rubric",
    "rubric_problems",
]

PARTS = ("static", "render", "live")
"""The parts of a card, in order."""

Better = Literal["lower", "higher", "bool", "findings", "report", "band"]
Scale = Literal["absolute", "ratio", "offset"]
SCORES = ("1", "2", "3", "4", "5")


@dataclass(frozen=True)
class Points:
    """What a metric verdict earns; `n/a` earns nothing and is left out."""

    pass_: float = field(metadata=codec.keyed("pass"))
    warn: float
    undecided: float
    fail: float


@dataclass(frozen=True)
class Thresholds:
    """Score at or above `pass_at` passes, at or above `warn_at` warns, below fails."""

    pass_at: float
    warn_at: float


@dataclass(frozen=True)
class FindingMap:
    """Which metric a finding code lands in: its longest matching prefix, else the default."""

    default_metric: str
    prefixes: dict[str, str]


@dataclass(frozen=True)
class MetricRule:
    """One static or live metric: what it measures and the marks its verdict comes from."""

    id: str
    definition: str
    better: Better
    unit: str = ""
    pass_mark: float | None = field(default=None, metadata=codec.keyed("pass"))
    warn_mark: float | None = field(default=None, metadata=codec.keyed("warn"))
    scale: Scale = "absolute"
    """How the marks read: as they are, a multiple of the native baseline, or added to it."""
    gate: bool = False
    """A failed gate fails the card whatever the score."""
    weight: float = 1.0
    warn_share: float | None = None
    """For counts of runs: a warn up to this share of the runs, a fail above."""
    source: str = ""
    applies: str = ""
    """Where the metric is `n/a`: absent this condition."""


@dataclass(frozen=True)
class Criterion:
    """A render criterion the judge scores 1-5; weight 0 reports it without scoring it."""

    id: str
    judged: str
    weight: float


@dataclass(frozen=True)
class RenderRules:
    """How judged sheets make the render part: the scale, the criteria and the defect rules."""

    anchors: dict[str, str]
    criteria: list[Criterion]
    iou_warn: float
    """A clip whose silhouette IoU is below this warns."""
    fail_at: int
    """A criterion at this score or below on any clip fails the part."""
    defect_at: int
    """A criterion at this score or below is a defect: a warn, and a fail past `fail_share`."""
    fail_share: float
    """The share of clips with a defect past which the part fails."""


@dataclass(frozen=True)
class Rubric:
    """Rubric version 1 as loaded from `rubric.toml`; `sha256` is of the file's text."""

    version: int
    points: Points
    verdicts: Thresholds
    parts: dict[str, float]
    findings: FindingMap
    static: list[MetricRule]
    render: RenderRules
    live: list[MetricRule]
    sha256: str = field(default="", metadata={"stored": False})

    def ref(self) -> RubricRef:
        """The reference a scorecard or judgement records."""
        return RubricRef(self.version, self.sha256)

    def metrics(self, part: str) -> list[MetricRule]:
        """The metric rules of `part`; none for render, which has criteria instead."""
        return {"static": self.static, "live": self.live}.get(part, [])

    def rule(self, part: str, metric: str) -> MetricRule | None:
        """The rule of metric `metric` in `part`, or None when the rubric has none."""
        return next((rule for rule in self.metrics(part) if rule.id == metric), None)

    def metric_for(self, code: str) -> str:
        """The static metric a finding `code` is scored in."""
        prefixes = self.findings.prefixes
        matches = [prefix for prefix in prefixes if code.startswith(prefix)]
        return prefixes[max(matches, key=len)] if matches else self.findings.default_metric


def rubric_problems(rubric: Rubric) -> list[str]:
    """Everything wrong with the shape of a rubric: ids, marks, weights, prefix targets."""
    found: list[str] = []
    if set(rubric.parts) != set(PARTS):
        found.append(f"parts: weights for {', '.join(PARTS)} expected, got {sorted(rubric.parts)}")
    if min(rubric.parts.values(), default=0.0) < 0 or sum(rubric.parts.values()) <= 0:
        found.append("parts: weights must not be negative and must not all be 0")
    if rubric.verdicts.warn_at > rubric.verdicts.pass_at:
        found.append("verdicts: warn_at is above pass_at")
    if sorted(rubric.render.anchors) != sorted(SCORES):
        found.append(f"render.anchors: one text for each of {', '.join(SCORES)} expected")
    if not rubric.render.criteria:
        found.append("render.criteria: none")
    ids = [rule.id for rule in rubric.static + rubric.live]
    ids += [criterion.id for criterion in rubric.render.criteria]
    found += [f"{name}: listed twice" for name in sorted(set(ids)) if ids.count(name) > 1]
    for rule in rubric.static + rubric.live:
        found += _rule_problems(rule)
    for criterion in rubric.render.criteria:
        if criterion.weight < 0:
            found.append(f"{criterion.id}: negative weight")
    static_ids = {rule.id for rule in rubric.static}
    targets = [*rubric.findings.prefixes.values(), rubric.findings.default_metric]
    found += [
        f"findings: {name!r} is no static metric" for name in sorted(set(targets) - static_ids)
    ]
    return found


def _rule_problems(rule: MetricRule) -> list[str]:
    found: list[str] = []
    if rule.better in ("lower", "higher", "band") and rule.pass_mark is None:
        found.append(f"{rule.id}: {rule.better} needs a pass mark")
    if rule.warn_mark is not None and rule.pass_mark is None:
        found.append(f"{rule.id}: a warn mark without a pass mark")
    if rule.weight < 0:
        found.append(f"{rule.id}: negative weight")
    if rule.gate and rule.better in ("report", "findings"):
        found.append(f"{rule.id}: a {rule.better} metric cannot be a gate")
    return found


def loads_rubric(text: str) -> Rubric:
    """A checked rubric from TOML text; raises RatingError listing every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RatingError(f"not TOML: {error}") from error
    found: list[str] = []
    rubric = codec.decode(Rubric, data, "rubric", found)
    if rubric is not None:
        found += rubric_problems(rubric)
    if found or rubric is None:
        raise RatingError("\n".join(found))
    return replace(rubric, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def load_rubric(path: str | Path) -> Rubric:
    """`loads_rubric` of a file; the error names the file."""
    try:
        return loads_rubric(Path(path).read_text(encoding="utf-8"))
    except RatingError as error:
        raise RatingError(f"{path}:\n{error}") from error


@cache
def default_rubric() -> Rubric:
    """The packaged `rubric.toml`."""
    return loads_rubric(files(__package__).joinpath("rubric.toml").read_text(encoding="utf-8"))
