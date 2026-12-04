# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic ratings: no game data, no real port."""

import pytest
from mhfu_port.rating.model import (
    BuildIdentity,
    ClipScore,
    Judgement,
    JudgeRef,
    Metric,
    MetricVerdict,
    OwnerRating,
    PortRating,
    Regression,
    Scorecard,
    SheetJudgement,
)
from mhfu_port.rating.rubric import Rubric, default_rubric
from mhfu_port.rating.score import overall, render_part, score_part

SHA = "0123456789abcdef" * 4
CRITERIA = ("deformation", "ground", "tail", "silhouette", "surface")


class Synthetic:
    """Builders of rating documents around one rubric."""

    def __init__(self, rubric: Rubric) -> None:
        self.rubric = rubric

    def passing(self, part: str, **verdicts: MetricVerdict) -> list[Metric]:
        """One metric per rule of `part`, passing unless `verdicts` says otherwise (`n/a` for a
        report-only rule)."""
        return [
            Metric(
                rule.id,
                verdicts.get(rule.id, "n/a" if rule.better == "report" else "pass"),
                unit=rule.unit,
            )
            for rule in self.rubric.metrics(part)
        ]

    @staticmethod
    def uniform(score: int) -> dict[str, int | None]:
        """Every criterion at `score`."""
        return dict.fromkeys(CRITERIA, score)

    def clip(
        self, name: str, scores: dict[str, int | None] | None = None, iou: float | None = None
    ) -> ClipScore:
        """A judged clip (all 5 by default) whose sheet is `sheets/<name>.png`."""
        return ClipScore(name, f"sheets/{name}.png", scores or self.uniform(5), iou=iou)

    def judgement(self, sheets: dict[str, int]) -> Judgement:
        """A valid judgement: each clip of `sheets` at a score on every criterion, with a reason
        below 5."""
        return Judgement(
            JudgeRef(SHA, "model-x"),
            self.rubric.ref(),
            "2026-01-01T00:00:00Z",
            [
                SheetJudgement(
                    name,
                    SHA,
                    self.uniform(score),
                    {} if score == 5 else dict.fromkeys(CRITERIA, "a reason"),
                )
                for name, score in sheets.items()
            ],
        )

    def card(self, clips: list[ClipScore] | None = None, **static: MetricVerdict) -> Scorecard:
        """A scorecard of passing static and live parts and a render part of `clips`."""
        parts = [
            score_part(self.rubric, "static", self.passing("static", **static)),
            render_part(self.rubric, clips if clips is not None else [self.clip("idle", iou=1.0)]),
            score_part(self.rubric, "live", self.passing("live")),
        ]
        build = BuildIdentity(
            "synthetic@01234567", SHA, SHA, {"clips": SHA}, SHA, {"file_00001": SHA}, "0123456789ab"
        )
        return Scorecard(
            "synthetic",
            build,
            self.rubric.ref(),
            JudgeRef(SHA, "model-x"),
            "2026-01-01T00:00:00Z",
            parts,
            overall(self.rubric, parts),
        )

    @staticmethod
    def regression() -> Regression:
        """A live regression."""
        return Regression(
            "moves_rate", 16, 8, "mann-whitney p=0.012", "p < 0.05 and median down 25 %"
        )

    def owner_rating(self) -> OwnerRating:
        """A small owner rating of one port."""
        ratings = PortRating(
            "synthetic",
            "synthetic@01234567",
            4,
            {"static": 4, "render": 3, "live": 4},
            {"idle": 5, "roar": 3},
        )
        return OwnerRating("owner", "1999-01-01", self.rubric.version, [ratings])


@pytest.fixture(scope="session")
def rubric() -> Rubric:
    return default_rubric()


@pytest.fixture(scope="session")
def synthetic(rubric: Rubric) -> Synthetic:
    return Synthetic(rubric)
