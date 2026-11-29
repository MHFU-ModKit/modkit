# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Monster names and icon slugs: by vtable through mhfu, else by species id (ENTITY.SPECIES).

QUEST_PREP stages edits by species id before any monster has spawned, so its picker lists the
ids mhfu has checked (SPECIES_IDS) first.
"""

from __future__ import annotations

from mhfu.files import em_label
from mhfu.structs import SPECIES_IDS, SPECIES_NAMES


def _checked() -> list[tuple[str, int | None]]:
    """One row per checked name, at its lowest id."""
    rows: dict[str, int | None] = {}
    for sid, name in sorted(SPECIES_IDS.items()):
        rows.setdefault(name, sid)
    return list(rows.items())


UNCHECKED = (
    "Velociprey",
    "Genprey",
    "Ioprey",
    "Hornetaur",
    "Bulldrome",
    "Felyne",
    "Melynx",
    "Conga",
    "Remobra",
    "Cephalos",
    "Lao-Shan Lung",
    "Shen Gaoren",
    "Ukanlos",
    "Espinas",
    "Berukyurosu",
)
"""Species whose id is not checked yet; the picker binds one by hand."""

PICKER_SPECIES: list[tuple[str, int | None]] = [
    *_checked(),
    *((name, None) for name in UNCHECKED if name not in SPECIES_IDS.values()),
]
"""QUEST_PREP's species list: name and the species id an edit keys on."""


def slugify(name: str) -> str:
    kept = (char for char in name.lower() if char.isalnum() or char in " -_'")
    out = "".join(char if char.isalnum() else "_" for char in kept)
    return "_".join(filter(None, out.split("_")))


def species_name(species: int) -> str:
    return SPECIES_IDS.get(species, em_label(species))


def identify(vtable: int, species: int) -> tuple[str, str | None]:
    """(name, icon slug); no slug for a monster known by neither key."""
    name = SPECIES_NAMES.get(vtable) or SPECIES_IDS.get(species)
    if name is None:
        return em_label(species), None
    return name, slugify(name)
