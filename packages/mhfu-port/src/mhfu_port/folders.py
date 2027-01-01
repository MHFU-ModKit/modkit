# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The folders of game files a port reads, as the command line and the studio ask for them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mhfu.data_folders import VARIABLES
from mhfu.files import Extracted
from mhp_formats.databin import Game

__all__ = ["Folder", "MHFU", "extraction"]


@dataclass(frozen=True)
class Folder:
    """Files of a game that the user has to name once."""

    key: str
    """Its variable's in `mhfu.data_folders`, and its setting's name in the studio."""
    name: str
    option: str
    """The command line's, which goes before the variable `env`."""
    needs: str
    """Who needs it, for a checklist line without it."""
    what: str
    """What to choose."""
    usable: Callable[[Path], Path]
    """The path to read for a chosen one; FileNotFoundError or ValueError says why there is none."""
    guess: str = ""
    """Where a checkout with a `workspace/` keeps it."""

    @property
    def env(self) -> str:
        """The variable that names it."""
        return VARIABLES[self.key]


def extraction(game: Game) -> Callable[[Path], Path]:
    """The extraction at a path, refused when its UMD_DATA.BIN names another game."""

    def check(path: Path) -> Path:
        root = Extracted.find(path).root
        umd = root / "UMD_DATA.BIN"
        code = (
            umd.read_bytes().partition(b"|")[0].decode("ascii", "replace") if umd.exists() else ""
        )
        if code and code != game.value:
            raise ValueError(f"{root} is {code}, not {game.name} ({game.value})")
        return root

    return check


MHFU = Folder(
    key="mhfu",
    name="MHFU extraction",
    option="--data",
    needs="Maps and monsters need the MHFU extraction",
    what="The folder `mhp-formats extract` wrote for MHFU (EU): it holds data_files",
    usable=extraction(Game.MHFU),
    guess="workspace/extracted",
)
