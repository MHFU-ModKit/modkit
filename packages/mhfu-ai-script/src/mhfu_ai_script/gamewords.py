# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The words of one species row's script read from the game and a brain file, for the command
and the studio alike."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache

from mhfu import files, stage
from mhfu.files import Extracted
from mhfu.memory import Space
from mhfu.structs import Species

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script.brainfile import BrainFile

__all__ = ["limits", "maps", "read"]


@cache
def maps(game: Extracted) -> dict[int, tuple[int, ...]]:
    """The maps each area is in, from the game's map table."""
    return stage.maps_of(stage.read_map_table(game))


@cache
def _task(game: Extracted) -> Space:
    return Space([game.overlay(files.GAME_TASK)])


def limits(game: Extracted, row: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """The distance limits of the row's two range sets (`SPECIES.RANGE_SETS`)."""
    return Species.for_species(_task(game), row).limits


def read(
    game: Extracted | None,
    row: int,
    pairs: cat.Pairs | None = None,
    names: Mapping[str, str] | None = None,
    brain_file: BrainFile | None = None,
) -> cat.Words:
    """What the numbers of `row`'s script are called: the file's names of moves, routines,
    variables and ranges, the game's areas and maps and the row's distance limits (none from a
    game that lacks them)."""
    near: tuple[tuple[float, ...], ...] = ()
    where: dict[int, tuple[int, ...]] = {}
    if game is not None:
        try:
            near, where = limits(game, row), maps(game)
        except (OSError, LookupError, ValueError):
            pass
    return cat.Words(
        dict(pairs or {}),
        dict(names or {}),
        {} if brain_file is None else dict(brain_file.vars),
        {} if brain_file is None else dict(brain_file.ranges),
        near,
        where,
    )
