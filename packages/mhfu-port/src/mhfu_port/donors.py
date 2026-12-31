# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The seam between a port and the game its donor comes from, so that nothing else asks which it is.

Each game is a package in `games`. Its `GAME` says what a port file may hold and which folders are
read, without reading them or importing numpy; its module `donor` has the `DONOR` that reads the
monster. A game more is a package more, its folders' variables in `mhfu.data_folders`; nothing here
names one but the default.
"""

from __future__ import annotations

import pkgutil
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Any, NamedTuple

from .behaviour import need
from .folders import Folder

if TYPE_CHECKING:
    from mhfu.findings import Finding
    from mhfu_ai_script import ir
    from mhp_formats.anim import Clip
    from mhp_formats.skeleton import Skeleton

    from .brain.charge import Charge
    from .brain.fatigue import Fatigue
    from .brain.own import Report
    from .brain.splice import Spliced
    from .build import Built, Fitted, Host
    from .data import Data
    from .hit_tables import Brought
    from .layout import Layout
    from .manifest import Build, Manifest, Source

__all__ = [
    "DEFAULT",
    "Donor",
    "GAMES",
    "Game",
    "Grafted",
    "Monster",
    "Moveset",
    "Prepared",
    "Tables",
    "folders",
    "game",
    "named",
    "of_port",
]

DEFAULT = "mhp3rd"
"""The game of a port file that names none."""
_PACKAGE = f"{__package__}.games"
"""Never imported by name: its packages build on this module's callers."""
GAMES = tuple(
    sorted(
        (module.name for module in pkgutil.iter_modules(import_module(_PACKAGE).__path__)),
        key=lambda name: (name != DEFAULT, name),
    )
)
"""What `[source] game` can say, the default first."""


@dataclass(frozen=True)
class Game:
    """What is known of a donor without its files."""

    name: str
    folders: tuple[Folder, ...]
    files: Callable[[Source], str]
    """The donor's, as a generated module names them."""
    check: Callable[[Manifest], None]
    """Raises `ManifestError` for what a port from this game cannot say."""
    place: Callable[[int], tuple[int, int] | None] = lambda number: None
    """The stream and slot of a clip by the number a port file gives it; None: it is its entry."""
    walks: bool = False
    """A `[brain]` has its own moves worked out from the donor's script: minutes the first time."""
    brings_records: bool = False
    """The port file's moves name the donor's own attacks, so only its build knows their ids."""


class Moveset(NamedTuple):
    """A donor's clips by the number a port file gives them, and what they move."""

    clips: Mapping[int, Clip]
    skeleton: Skeleton
    record_of: Mapping[int, int]
    """Bone -> the clips' track that drives it."""


@dataclass(frozen=True)
class Prepared:
    """A port with all its donor gives it but the model: what the build and the modules take."""

    manifest: Manifest
    brought: Brought | None = None


@dataclass(frozen=True)
class Grafted:
    """A donor's script in its host's."""

    spliced: Spliced
    findings: Sequence[Finding] = ()
    """The tables'; the splice has its own."""
    stamina: Fatigue | None = None
    charging: Charge | None = None


@dataclass(frozen=True)
class Tables:
    """What the moves module holds beside the moves, as `moves.lua` takes it."""

    fatigue: Mapping[str, Any] | None = None
    charge: Mapping[str, Any] | None = None
    look: Mapping[str, Any] | None = None


class Monster(ABC):
    """A donor as its game's files hold it."""

    @abstractmethod
    def moveset(self, build_spec: Build) -> Moveset:
        """Its clips as its own game plays them."""

    @abstractmethod
    def meshes(self) -> Sequence[tuple[int, Sequence[int]]]:
        """Each mesh's triangle count and textures, by the number `[build] glow` gives it."""

    @abstractmethod
    def layout(self, port_manifest: Manifest, host: Host) -> Layout:
        """Each clip's executor entry in the build, without its turns."""

    @abstractmethod
    def fitted(self, port_manifest: Manifest, host: Host) -> Fitted:
        """What `build.build` writes: the monster on the port's rig, its clips laid out."""

    @abstractmethod
    def clip(self, port_manifest: Manifest, host: Host, number: int) -> Clip:
        """The clip as the build has it, over the port's whole rig; KeyError without it."""


class Donor(ABC):
    """How a game's monsters are read. `prepared`, `build.build`, `lua_modules.texts` and, with a
    `[brain]`, `brain.report.splice_report` make the port."""

    @abstractmethod
    def read(self, source: Source, data: Data) -> Monster:
        """The monster `[source]` numbers, from the game's folders in `data`."""

    @abstractmethod
    def derives(self, port_manifest: Manifest) -> bool:
        """Whether `prepared` can add to the port's hit tables: what, only the games' files say."""

    @abstractmethod
    def derived(self, port_manifest: Manifest, data: Data) -> tuple[Prepared, list[Finding]]:
        """`port_manifest` with the own moves its `[brain]` derives and the attack records they
        bring: what the script needs."""

    @abstractmethod
    def prepared(
        self, port_manifest: Manifest, data: Data, report: Report | None = None
    ) -> Prepared:
        """`derived` with what the donor hits with and is hit on. Each finding goes to `report`;
        `ManifestError` for the first error."""

    @abstractmethod
    def graft(self, port_manifest: Manifest, data: Data, host: ir.Program) -> Grafted:
        """The `[brain]` of a `derived` port in the script `host`."""

    @abstractmethod
    def tables(
        self, port_manifest: Manifest, data: Data, built: Built, report: Report | None = None
    ) -> Tables:
        """Of a `prepared` port and its build."""


def game(name: str) -> Game:
    """One of `GAMES`; `ManifestError` for any other."""
    need(name in GAMES, "source.game", f"{name!r} is not one of {', '.join(GAMES)}")
    found: Game = import_module(f"{_PACKAGE}.{name}").GAME
    return found


def of_port(port_manifest: Manifest) -> Donor:
    """The `DONOR` of the port's game."""
    return named(port_manifest.source.game)


def named(name: str) -> Donor:
    """The `DONOR` of one of `GAMES`."""
    found: Donor = import_module(f"{_PACKAGE}.{name}.donor").DONOR
    return found


def folders() -> tuple[Folder, ...]:
    """Every game's."""
    return tuple(folder for name in GAMES for folder in game(name).folders)
