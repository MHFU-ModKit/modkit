# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where an MHP3rd monster is in that game's extraction."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from mhp_formats.databin import Game as Disc

from .behaviour import need
from .folders import Folder, extraction
from .records import ANIM, GEO

if TYPE_CHECKING:
    from .manifest import Source

__all__ = ["Files", "GAME", "MHP3RD", "files"]

GAME = "mhp3rd"
"""What `[source] game` says of it."""
MHP3RD = Folder(
    key="mhp3rd",
    name="MHP3rd extraction",
    env="MHP3RD_DATA",
    option="--p3rd-data",
    needs="Monsters need the MHP3rd extraction: a port is built from it",
    what="The folder `mhp-formats extract` wrote for MHP3rd: it holds data_files",
    usable=extraction(Disc.MHP3RD),
    guess="workspace/extracted_mhp3",
)


class Files(NamedTuple):
    """A monster's, by number."""

    model: int
    """Skeleton and textures too."""
    geo: int
    anim: int


def files(source: Source) -> Files:
    """`model + GEO` and `model + ANIM` unless overridden; `ManifestError` for a donor of another
    game."""
    need(source.game == GAME, "source.game", "this needs an MHP3rd donor")
    model, geo, anim = source.model, source.geo_override, source.anim_override
    return Files(model, model + GEO if geo is None else geo, model + ANIM if anim is None else anim)
