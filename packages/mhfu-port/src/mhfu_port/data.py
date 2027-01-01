# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The extracted games a port reads: MHFU EU, the host, and what its donor's game needs."""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable, Mapping
from functools import cached_property
from pathlib import Path

from mhfu.files import Extracted

from . import donors
from .folders import MHFU, Folder
from .p3files import MHP3RD

__all__ = ["Data", "add_arguments", "from_arguments", "given"]


def _environment(folder: Folder) -> Path:
    path = os.environ.get(folder.env)
    if not path:
        raise FileNotFoundError(
            f"no {folder.name}: pass its folder with {folder.option} or set {folder.env}"
        )
    return folder.usable(Path(path).expanduser())


class Data:
    """The games' folders, each found when it is asked for: a port needs MHFU's and its own donor's
    only, a donor alone not even MHFU's."""

    def __init__(
        self,
        mhfu: Extracted | None = None,
        p3rd: Extracted | None = None,
        find: Callable[[Folder], Path] = _environment,
    ) -> None:
        self._known = {MHFU.env: mhfu, MHP3RD.env: p3rd}
        self._find = find

    def folder(self, folder: Folder) -> Path:
        """The path to read; FileNotFoundError says what to set."""
        known = self._known.get(folder.env)
        return self._find(folder) if known is None else known.root

    @cached_property
    def mhfu(self) -> Extracted:
        return Extracted(self.folder(MHFU))

    @cached_property
    def p3rd(self) -> Extracted:
        return Extracted(self.folder(MHP3RD))

    @classmethod
    def find(
        cls,
        given: Mapping[str, Path] | None = None,
        otherwise: Callable[[Folder], Path] = _environment,
    ) -> Data:
        """From the folders `given` by variable, any other from `otherwise`."""
        chosen = given or {}

        def find(folder: Folder) -> Path:
            path = chosen.get(folder.env)
            return otherwise(folder) if path is None else folder.usable(path.expanduser())

        return cls(find=find)

    def ready(self, game: str) -> None:
        """Raises for a folder a port with a donor from `game` needs and that is not there."""
        for folder in (MHFU, *donors.game(game).folders):
            self.folder(folder)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    for folder in (MHFU, *donors.folders()):
        text = f"{folder.name} (default: ${folder.env})"
        parser.add_argument(folder.option, type=Path, help=text)


def given(args: argparse.Namespace) -> dict[str, Path]:
    """The folders `args` name, by variable."""
    named = {
        folder.env: getattr(args, folder.option.lstrip("-").replace("-", "_"))
        for folder in (MHFU, *donors.folders())
    }
    return {env: path for env, path in named.items() if path is not None}


def from_arguments(args: argparse.Namespace) -> Data:
    return Data.find(given(args))
