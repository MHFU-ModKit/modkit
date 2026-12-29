# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The bench's situations and limits, as bench.toml has them."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from enum import IntEnum
from functools import cache
from importlib.resources import files
from typing import get_args

from mhfu import codec

from ..manifest import Measure

__all__ = ["MEASURES", "Level", "Limit", "Rules", "Situation", "default_rules", "loads"]

MEASURES: tuple[Measure, ...] = get_args(Measure)


class Level(IntEnum):
    """How much a difference matters."""

    SAME = 0
    VISIBLE = 1
    WRONG = 2


@dataclass(frozen=True)
class Limit:
    """Where a measure's difference starts to show and to be a fault."""

    unit: str
    same: float
    wrong: float | None = None

    def level(self, value: float) -> Level:
        """What a difference of `value` is."""
        if value <= self.same:
            return Level.SAME
        return Level.VISIBLE if self.wrong is None or value < self.wrong else Level.WRONG


@dataclass(frozen=True)
class Situation:
    """Where the target stands when a move starts, and how the monster does."""

    bearing: float
    """Degrees from the monster's facing, toward its left."""
    distance: float
    """World units."""
    stance: int = 0
    """The place in `Posture.answers`."""


@dataclass(frozen=True)
class Rules:
    """What the bench plays and by what it judges."""

    mains: tuple[int, ...]
    frames: int
    bearings: tuple[float, ...]
    distances: tuple[float, ...]
    beside: float
    limits: dict[str, Limit]
    """Per `Measure`."""

    def level(self, measure: Measure, value: float) -> Level:
        """What a difference of `value` is by the measure's limit."""
        return self.limits[measure].level(value)

    @property
    def situations(self) -> list[Situation]:
        """Every bearing at every distance."""
        return [
            Situation(bearing, distance) for distance in self.distances for bearing in self.bearings
        ]

    def around(self, situation: Situation) -> list[Situation]:
        """`situation` and the two `beside` it."""
        return [
            replace(situation, bearing=situation.bearing + off)
            for off in (0.0, -self.beside, self.beside)
        ]


def loads(text: str) -> Rules:
    """The rules in `text`; ValueError says what is wrong with them."""
    problems: list[str] = []
    rules = codec.decode(Rules, tomllib.loads(text), "", problems)
    if rules is not None and set(rules.limits) != set(MEASURES):
        problems.append(f"limits: needs exactly {', '.join(MEASURES)}")
    if rules is None or problems:
        raise ValueError("; ".join(problems))
    return rules


@cache
def default_rules() -> Rules:
    """bench.toml."""
    return loads(files(__package__).joinpath("bench.toml").read_text(encoding="utf-8"))
