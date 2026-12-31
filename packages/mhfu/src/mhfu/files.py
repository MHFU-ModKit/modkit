# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where the game keeps things in DATA.BIN, and a game extracted by `mhp-formats extract`.

File ids here are the extracted ones, `file_NNNNN.bin`; the engine asks for NNNNN + 1.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import addresses
from .data_folders import VARIABLES
from .eboot import Eboot
from .overlay import Overlay

__all__ = [
    "EM_SPECIES",
    "ENGINE_SKEW",
    "EU_RELEASE",
    "Extracted",
    "GAME_SUB",
    "GAME_TASK",
    "JP_RELEASE",
    "LOBBY_TASK",
    "MONSTER_PAC",
    "SPECIES_ROWS",
    "STAGES",
    "STAGE_PACS",
    "STAGE_VARIANT",
    "STAGE_VARIANTS",
    "em_label",
    "em_overlay",
    "engine_id",
    "monster_pac",
    "pac_species",
    "stage_overlay",
    "stage_pac",
    "stage_variant_pac",
]

ENGINE_SKEW = int(addresses.ENGINE_SKEW)
"""Engine file id minus extracted file id."""

GAME_TASK = 70
"""game_task.ovl: the in-quest engine, species table and hit volumes included."""
GAME_SUB = 75
"""game_sub.ovl: the map table, among others."""
LOBBY_TASK = 69
"""lobby_task.ovl: the hub, which picks a st046 variant."""

EM_SPECIES = (1, 2, 7, 14, 15, 17, 20, 21, 33, 40, 54, 55, 58, 59, 75, 82, 83)
"""Species with a big-monster overlay, in file order from EM_FIRST."""
EM_FIRST = 6094
MONSTER_PAC = int(addresses.MONSTER_PAC)
"""A species' model PAC is MONSTER_PAC + species (Tigrex 75: 6185)."""
SPECIES_ROWS: int = addresses.SPECIES_TABLE.count or 0
"""Species rows 0 to 0x59 have a script header; the ids above are no monsters."""

STAGES = range(0, 267)
"""Stage numbers, which are area_index values; each has an overlay, all but stage 0 a PAC."""
STAGE_OVERLAY = 5541
"""stage<NNN>.ovl is STAGE_OVERLAY + NNN."""
STAGE_PAC = int(addresses.STAGE_PAC)
"""st<NNN>.pac is STAGE_PAC + NNN; there is no st000.pac."""
STAGE_VARIANT = 46
STAGE_VARIANT_PAC = 6074
STAGE_VARIANTS = range(16)
"""The st046_<n><x>.pac the lobby loads in place of st046.pac (addresses.STAGE_VARIANT_FILE),
variant (n - 1) + 4 * (x - 'a'), file STAGE_VARIANT_PAC + variant."""
STAGE_PACS = range(STAGE_PAC + 1, STAGE_VARIANT_PAC + len(STAGE_VARIANTS))
"""Every stage PAC, the variants included."""


def engine_id(file_id: int) -> int:
    return file_id + ENGINE_SKEW


def em_label(species: int) -> str:
    """`em07`: a species by overlay number, where it has no name or names a file."""
    return f"em{species:02d}"


def em_overlay(species: int) -> int:
    return EM_FIRST + EM_SPECIES.index(species)


def monster_pac(species: int) -> int:
    return MONSTER_PAC + species


def pac_species(file_id: int) -> int | None:
    """The species whose model PAC is `file_id`; None for any other file."""
    species = file_id - MONSTER_PAC
    return species if 0 < species < SPECIES_ROWS else None


def stage_pac(stage: int) -> int:
    if stage not in STAGES or not stage:
        raise ValueError(f"no st{stage:03d}.pac")
    return STAGE_PAC + stage


def stage_variant_pac(variant: int) -> int:
    if variant not in STAGE_VARIANTS:
        raise ValueError(f"no st{STAGE_VARIANT:03d} variant {variant}")
    return STAGE_VARIANT_PAC + variant


def stage_overlay(stage: int) -> int:
    if stage not in STAGES:
        raise ValueError(f"no stage{stage:03d}.ovl")
    return STAGE_OVERLAY + stage


@dataclass(frozen=True)
class Release:
    """Where a release keeps its code, by extracted file id."""

    game_task: int
    game_sub: int
    em_first: int

    def species_file(self, species: int) -> int:
        """The extracted file id of the overlay of `species`."""
        return self.em_first + EM_SPECIES.index(species)


EU_RELEASE = Release(GAME_TASK, GAME_SUB, EM_FIRST)
JP_RELEASE = Release(50, 55, 6042)
"""MHP2G (ULJM-05500), the release the MHP2G decomp is built from. Its disc carries a blank
BOOT.BIN: the code is in the encrypted EBOOT.BIN alone."""


@dataclass(frozen=True)
class Extracted:
    """The output directory of `mhp-formats extract` for MHFU EU."""

    root: Path

    @classmethod
    def find(cls, path: str | Path | None = None, env: str = VARIABLES["mhfu"]) -> Extracted:
        """From that directory or its `data_files`; by default from the variable `env`, which
        can name another game's extraction for `path` and `read`."""
        if path is None:
            path = os.environ.get(env)
            if not path:
                raise FileNotFoundError(f"no extracted game: pass its directory or set {env}")
        root = Path(path).expanduser()
        if root.name == "data_files":
            root = root.parent
        if not (root / "data_files").is_dir():
            raise FileNotFoundError(f"{root} has no data_files: run `mhp-formats extract` first")
        return cls(root)

    def path(self, file_id: int) -> Path:
        return self.root / "data_files" / f"file_{file_id:05d}.bin"

    def read(self, file_id: int) -> bytes:
        return self.path(file_id).read_bytes()

    def overlay(self, file_id: int) -> Overlay:
        return Overlay(self.read(file_id), self.path(file_id).name)

    def species_overlay(self, species: int) -> Overlay:
        """The overlay of `species`."""
        return self.overlay(em_overlay(species))

    def eboot(self) -> Eboot:
        return Eboot.from_path(self.root / "PSP_GAME" / "SYSDIR" / "BOOT.BIN")

    @property
    def boot(self) -> Path:
        return self.root / "PSP_GAME" / "SYSDIR" / "BOOT.BIN"

    def code(self, release: Release = EU_RELEASE) -> dict[str, Eboot | Overlay]:
        """BOOT.BIN, game_task, game_sub and the em overlays, by module name (`em75`)."""
        with self.boot.open("rb") as handle:
            if handle.read(4) != b"\x7fELF":
                raise FileNotFoundError(
                    f"{self.boot} is not an ELF: write the decrypted EBOOT.BIN over it "
                    "(pspdecrypt, or PPSSPP's dump of the decrypted EBOOT)"
                )
        out: dict[str, Eboot | Overlay] = {"eboot": self.eboot()}
        out["game_task"] = self.overlay(release.game_task)
        out["game_sub"] = self.overlay(release.game_sub)
        out |= {
            em_label(species): self.overlay(release.species_file(species)) for species in EM_SPECIES
        }
        return out
