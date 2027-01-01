# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Monster Hunter Portable 3rd."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...behaviour import need
from ...donors import Game
from ...p3files import MHP3RD, files
from ...records import SOURCE_BANK

if TYPE_CHECKING:
    from ...manifest import Manifest

__all__ = ["GAME"]


def _check(port_manifest: Manifest) -> None:
    need(port_manifest.build.glow is None, "build.glow", "is for a Frontier model")


GAME = Game(
    name="MHP3rd",
    folders=(MHP3RD,),
    files=lambda source: f"MHP3rd file {files(source).anim}",
    check=_check,
    place=lambda number: divmod(number, SOURCE_BANK),
    walks=True,
)
