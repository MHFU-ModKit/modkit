# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where the studio finds a host species' intel: a directory given, else a cache built on demand
from the extracted game (`places.MHFU`) through `mhfu.em.intel.build`.

The cache is `$XDG_CACHE_HOME/mhfu-studio/species/emNN.json` (`~/.cache` without the variable);
a cached document is rebuilt when its overlay's sha1 is not the extracted overlay's, or its schema
is an older one. Intel with a census attached comes from `mhfu intel --log` into a
directory you name.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from mhfu import files
from mhfu.em import intel
from mhfu.em.intel import HostSummary, SpeciesIntel
from mhfu.files import Extracted, em_label
from mhfu.structs import SPECIES_IDS

from mhfu_studio.shell import places

#: names checked against the game; any other species shows its id alone
NAMES = SPECIES_IDS
_MODEL = re.compile(r"file_(\d+)")


def label(species: int | None) -> str:
    """`Tigrex (em75)`; `em07` without a checked name."""
    if species is None:
        return "no base monster"
    name = NAMES.get(species)
    return f"{name} ({em_label(species)})" if name else em_label(species)


def short(species: int) -> str:
    """`Tigrex`; `em07` without a checked name."""
    return NAMES.get(species, em_label(species))


def of_model_file(path: Path) -> int | None:
    """The species whose model PAC the extracted file `file_0NNNN` is; None for any other name."""
    match = _MODEL.fullmatch(Path(path).stem)
    return files.pac_species(int(match[1])) if match else None


def cache_root() -> Path:
    """The studio's per-user cache."""
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "mhfu-studio"


def cache_dir() -> Path:
    return cache_root() / "species"


def _name(species: int) -> str:
    return f"{em_label(species)}.json"


def available(root: Path) -> list[int]:
    """Species with an `emNN.json` in `root`."""
    stems = (path.stem[2:] for path in root.glob("em*.json"))
    return sorted(int(stem) for stem in stems if stem.isdigit())


def cached(species: int, game: Extracted, root: Path | None = None) -> SpeciesIntel:
    """The species' intel from the cache, built first when missing or stale."""
    path = (root or cache_dir()) / _name(species)
    sha1 = hashlib.sha1(game.read(files.em_overlay(species))).hexdigest()
    if path.is_file():
        species_intel = SpeciesIntel.load(path)
        if (
            species_intel.overlay.get("sha1") == sha1
            and species_intel.doc.get("schema") == intel.SCHEMA
        ):
            return species_intel
    doc = intel.build(intel.Game(game), species)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)
    return SpeciesIntel(doc, str(path))


def load(species: int, root: Path | None = None, data: str | Path | None = None) -> SpeciesIntel:
    """From `root` when given, else the cache over `data` or `places.MHFU`; `LookupError` says
    why there is none and what to do."""
    if root is not None:
        path = root / _name(species)
        if not path.is_file():
            raise LookupError(f"{root} has no {path.name}: write it with `mhfu intel`")
        return SpeciesIntel.load(path)
    if species not in files.EM_SPECIES:
        raise LookupError(
            f"{em_label(species)} has no overlay in the game: check host_species in the manifest"
        )
    try:
        game = places.extracted(given=data)
    except FileNotFoundError as error:
        raise LookupError(
            f"it is built from the extracted game, and there is none ({error})"
        ) from error
    return cached(species, game)


def find(
    species: int, root: Path | None = None, data: str | Path | None = None
) -> SpeciesIntel | None:
    """`load`, None where it would say why."""
    try:
        return load(species, root, data)
    except LookupError:
        return None


def survey(root: Path | None = None, data: str | Path | None = None) -> list[HostSummary]:
    """Every host overlay summarised; builds the whole cache on first use."""
    ids = available(root) if root is not None else list(files.EM_SPECIES)
    found = (find(species_id, root, data) for species_id in ids)
    return [
        HostSummary.from_species_intel(species_intel)
        for species_intel in found
        if species_intel is not None
    ]
