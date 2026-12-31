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


def _told(given: Mapping[str, Path], known: Mapping[str, Path]) -> Callable[[Folder], Path]:
    """A folder by its variable from `known`, which is taken as it is, else from `given`, else from
    the environment."""

    def find(folder: Folder) -> Path:
        if folder.env in known:
            return known[folder.env]
        path = given.get(folder.env) or os.environ.get(folder.env)
        if not path:
            raise FileNotFoundError(
                f"no {folder.name}: pass its folder with {folder.option} or set {folder.env}"
            )
        return folder.usable(Path(path).expanduser())

    return find


class Data:
    """MHFU, and the folders of the donors' games by `folder`, found when they are asked for: a port
    needs its own donor's only."""

    def __init__(
        self,
        mhfu: Extracted,
        p3rd: Extracted | None = None,
        folder: Callable[[Folder], Path] | None = None,
    ) -> None:
        self.mhfu = mhfu
        self.folder = folder or _told({}, {} if p3rd is None else {MHP3RD.env: p3rd.root})
        """The path to read; FileNotFoundError says what to set."""
        if p3rd is not None:
            self.p3rd = p3rd

    @cached_property
    def p3rd(self) -> Extracted:
        return Extracted(self.folder(MHP3RD))

    @classmethod
    def find(cls, given: Mapping[str, Path] | None = None) -> Data:
        """From the folders `given` by variable, else from the environment."""
        given = given or {}
        return cls(Extracted.find(given.get(MHFU.env)), folder=_told(given, {}))

    def ready(self, game: str) -> None:
        """Raises for a folder a donor from `game` needs and that is not there."""
        for folder in donors.game(game).folders:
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
