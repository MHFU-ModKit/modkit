# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where the studio finds the games' files, PPSSPP's memory stick and the brain files.

Every lookup goes through `find`: the lane's own (`MHFU_LANE`, for the memory stick), else the
place's environment variable, else its saved setting (`shell.settings`), else a guess. A job the
window runs gets the answers as environment variables (`environ`), so its command line finds
what the window found. The brains and documents folders are no checklist item (`BRAINS` and
`DOCUMENTS` are not in `PLACES`): a guess always answers, and the first save makes it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import platformdirs
from mhfu import checkout, inject
from mhfu.files import Extracted
from mhfu_ai_script import brainfile
from mhfu_port import donors, folders, p3files
from mhfu_port.data import Data
from ppsspp_debug import Lane

from mhfu_studio.shell import settings

#: where a guess starts looking (its parents too); None is the working directory
GUESS_FROM: Path | None = None
#: how many folders up a guess looks
GUESS_UP = 4
#: the modkit checkout this studio runs from; with no `apps/studio` and `brains` in it, an install
CHECKOUT: Path | None = checkout.root()


def _guess(rel: str) -> Callable[[], Path | None]:
    """The first `<folder>/rel` holding `data_files`, from `GUESS_FROM` up; none without `rel`."""

    def guess() -> Path | None:
        if not rel:
            return None
        start = (GUESS_FROM or Path.cwd()).resolve()
        for base in [start, *start.parents][: GUESS_UP + 1]:
            if (base / rel / "data_files").is_dir():
                return base / rel
        return None

    return guess


def _folder(path: Path) -> Path:
    """The folder at `path`, which need not exist yet."""
    if path.exists() and not path.is_dir():
        raise NotADirectoryError(f"{path} is not a folder")
    return path


def _brains() -> Path:
    """The checkout's `brains/` when the studio runs from source, else the per-user
    `$XDG_DATA_HOME/mhfu-studio/brains` (`~/.local/share` without the variable)."""
    if CHECKOUT and (CHECKOUT / "apps" / "studio").is_dir() and (CHECKOUT / "brains").is_dir():
        return CHECKOUT / "brains"
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "mhfu-studio" / "brains"


@dataclass(frozen=True)
class Place:
    """One location the studio needs."""

    #: its setting's name, under "places/"
    key: str
    name: str
    env: str
    #: who needs it, for a checklist line without it
    needs: str
    #: what to choose, for the folder dialog and the tooltip
    what: str
    #: the usable path for a chosen one; FileNotFoundError or ValueError says why not
    check: Callable[[Path], Path]
    guess: Callable[[], Path | None]
    #: where a lane keeps its own; with `MHFU_LANE` set it wins, as its PPSSPP reads only that
    in_lane: Callable[[Lane], Path] | None = None


def _place(folder: folders.Folder) -> Place:
    return Place(
        folder.key,
        folder.name,
        folder.env,
        folder.needs,
        folder.what,
        folder.usable,
        _guess(folder.guess),
    )


MHFU = _place(folders.MHFU)
DONORS = {folder.env: _place(folder) for folder in donors.folders()}
"""What the ports' donors are read from, by variable."""
MHP3RD = DONORS[p3files.MHP3RD.env]
MEMSTICK = Place(
    "memstick",
    "PPSSPP memory stick",
    inject.MEMSTICK_ENV,
    "Sending a monster to the game needs PPSSPP's memory stick",
    "PPSSPP's memory stick: its PSP folder, or the folder holding it",
    inject.memstick,
    inject.detect,
    lambda lane: lane.stick,
)


def _documents() -> Path:
    """The user's documents folder, `MHFU Studio` in it."""
    return Path(platformdirs.user_documents_dir()) / "MHFU Studio"


BRAINS = Place(
    "brains",
    "brains folder",
    "MHFU_BRAINS",
    "Editing a monster's brain keeps its file in the brains folder",
    "The folder of brain files, `emNN.toml`; the first save makes it",
    _folder,
    _brains,
)
DOCUMENTS = Place(
    "documents",
    "documents folder",
    "MHFU_DOCUMENTS",
    "A first Save starts in the documents folder",
    "The folder a new document's Save dialog starts in; the first save makes it",
    _folder,
    _documents,
)
PLACES = (MHFU, *DONORS.values(), MEMSTICK)
SAVES = (BRAINS, DOCUMENTS)
"""Where a save lands by default: an agent session and the tests point them into their folder."""

Source = Literal["lane", "env", "saved", "found", ""]


@dataclass(frozen=True)
class Found:
    """Where `place` is, and how that was decided."""

    place: Place
    #: usable; None when nothing was found or `given` is not usable
    path: Path | None
    #: lane (`MHFU_LANE`), env (its variable), saved (the setting), found (a guess), or ""
    source: Source
    #: what the variable or the setting says
    given: str = ""
    #: why `given` is not usable
    problem: str = ""

    def why(self) -> str:
        """Why there is no path, in words; "" when there is one."""
        from mhfu_studio.shell.text import plain  # it brings numpy, which a command line skips

        if self.path is not None:
            return ""
        if self.problem:
            return f"the {self.place.name} is not usable: {plain(self.problem)}"
        return f"no {self.place.name} found"

    def says(self) -> str:
        """The checklist's line: the path and where it came from, or what is wrong."""
        from mhfu_studio.shell.text import plain

        if self.path is None:
            why = self.why()
            return why[:1].upper() + why[1:]
        how = {
            "lane": f"from {inject.LANE_ENV}",
            "env": f"from {self.place.env}",
            "saved": "chosen",
            "found": "found",
        }
        return f"{plain(str(self.path))} ({how.get(self.source, self.source)})"


class Missing(FileNotFoundError):
    """No usable place; `str` advises a command line, `words` the window."""

    def __init__(self, found: Found) -> None:
        self.found = found
        super().__init__(f"{found.why()}: pass its directory or set {found.place.env}")

    @property
    def words(self) -> str:
        return f"{self.found.why()} (choose it under Setup on the start page)"


def setting(place: Place) -> str:
    return f"places/{place.key}"


def find(place: Place) -> Found:
    """The lane's, else the variable, else the setting, else a guess; a bad one is reported,
    not passed over."""
    lane = inject.lane() if place.in_lane is not None else None
    told: tuple[tuple[Source, str | None], ...] = (
        ("lane", str(place.in_lane(lane)) if place.in_lane and lane else None),
        ("env", os.environ.get(place.env)),
        ("saved", settings.store.get(setting(place))),
    )
    for source, given in told:
        if given:
            try:
                return Found(place, place.check(Path(given).expanduser()), source, given)
            except (OSError, ValueError) as error:
                return Found(place, None, source, given, str(error))
    got = place.guess()
    return Found(place, got, "found" if got is not None else "")


def remember(place: Place, path: Path | str | None) -> Found:
    """Saves `path` as the setting (None forgets it) once `check` takes it; the new answer.
    Raises what `check` raises, and saves nothing then."""
    value = None if path is None else str(place.check(Path(path).expanduser()))
    settings.store.put(setting(place), value)
    return find(place)


def path(place: Place) -> Path:
    """`find`'s path; `Missing` when there is none."""
    found = find(place)
    if found.path is None:
        raise Missing(found)
    return found.path


def extracted(place: Place = MHFU, given: str | Path | None = None) -> Extracted:
    """`given` (a command's --data), else `place`'s extraction."""
    return Extracted.find(given) if given is not None else Extracted(path(place))


def games(given: Mapping[str, Path] | None = None) -> Data:
    """What a port reads, the folders `given` by variable over the places; a donor's is looked for
    when it is asked for."""
    told = given or {}

    def usable(folder: folders.Folder) -> Path:
        chosen = told.get(folder.env)
        return path(DONORS[folder.env]) if chosen is None else folder.usable(chosen)

    return Data(extracted(MHFU, told.get(MHFU.env)), folder=usable)


def of_port(game: str) -> tuple[Place, ...]:
    """What a port with a donor from `game` is built from."""
    return (MHFU, *(DONORS[folder.env] for folder in donors.game(game).folders))


def brains_dir(given: str | Path | None = None) -> Path:
    """`given` (a command's --brains), else the brains folder."""
    return Path(given).expanduser() if given is not None else path(BRAINS)


def brain_file(overlay: int, given: str | Path | None = None) -> Path:
    """Where an em overlay's brain file is, or will be made: `emNN.toml` in the brains folder."""
    return brains_dir(given) / brainfile.filename(overlay)


def mods_dir() -> Path:
    """The framework's mods folder on the memory stick."""
    return inject.default_mods_dir(path(MEMSTICK))


def environ() -> dict[str, str]:
    """Each found place as its variable, for a command the window runs."""
    found = (find(place) for place in PLACES)
    return {found.place.env: str(found.path) for found in found if found.path is not None}
