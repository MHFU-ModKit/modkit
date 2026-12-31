# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Monster Hunter Frontier, the PC client."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from typing import TYPE_CHECKING

from ...behaviour import need
from ...donors import Game
from ...folders import Folder

if TYPE_CHECKING:
    from ...manifest import Manifest

__all__ = ["CLIENT", "ENEMIES", "GAME", "LIBRARY", "UNPACKED", "library", "unpacked"]

LIBRARY = "mhfo-hd.dll"
ENEMIES = "mhfemd.bin"


def library(path: Path) -> Path:
    """The client library at `path`, or in that folder."""
    file = path / LIBRARY if path.is_dir() else path
    if not file.is_file():
        raise FileNotFoundError(f"{path} has no {LIBRARY}")
    return file


def _folder(path: Path) -> Path:
    if not path.is_dir():
        raise FileNotFoundError(f"{path} is not a folder")
    return path


CLIENT = Folder(
    key="mhfz",
    name="Frontier client",
    env="MHFZ_DATA",
    option="--frontier-data",
    needs="Only a port from Frontier needs its PC client",
    what=f"The folder of Frontier's PC client: it holds {LIBRARY}",
    usable=library,
)
UNPACKED = Folder(
    key="mhfz_unpacked",
    name="unpacked Frontier files",
    env="MHFZ_UNPACKED",
    option="--frontier-unpacked",
    needs="Only a port from Frontier needs its unpacked monsters",
    what=f"The folder with what ReFrontier unpacked: emNNN.pac and {ENEMIES}",
    usable=_folder,
)


def unpacked(folder: Path, name: str, suffix: str) -> Path:
    """ReFrontier's output for the client's file `name` in `folder`, whatever steps are between
    that and `suffix`."""
    found = sorted(folder.glob(f"{name}*{suffix}"))
    if not found:
        raise FileNotFoundError(
            f"no {name} in {folder}: unpack it there with ReFrontier, or set {UNPACKED.env}"
        )
    return found[-1]


_BUILD = ("glow", "glow_enraged")
"""The `[build]` keys its build reads: any other is refused."""


def _check(port_manifest: Manifest) -> None:
    """What is derived from MHP3rd's files, and so is not to be had from Frontier's."""
    source, brain, spec = port_manifest.source, port_manifest.brain, port_manifest.build
    for key, given in (("geo", source.geo_override), ("anim", source.anim_override)):
        need(given is None, f"source.{key}", "is for an MHP3rd donor")
    for option in fields(spec):
        used = option.name in _BUILD or getattr(spec, option.name) == option.default
        need(used, f"build.{option.name}", "is for an MHP3rd donor")
    for name, clip in port_manifest.clips.items():
        whole = clip.slot in (None, clip.id) and clip.start is None and clip.turn is None
        need(whole, f"clips.{name}", "a Frontier clip plays whole, in the entry of its own number")
    if brain is None:
        return
    for name in ("slot", "history", "when", "attacks", "fatigue", "charge", "flinch", "queries"):
        need(not getattr(brain, name), f"brain.{name}", "is for an MHP3rd donor")
    need(not brain.derived(), "brain.pairs", "'own' is for an MHP3rd donor")
    for name in ("splice", "entry"):
        need(bool(getattr(brain, name)), f"brain.{name}", "is read from an MHP3rd donor only")


GAME = Game(
    name="Frontier",
    folders=(CLIENT, UNPACKED),
    files=lambda source: f"em{source.model:03d}",
    check=_check,
    brings_records=True,
)
