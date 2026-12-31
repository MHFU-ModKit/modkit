# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's Lua modules on disk: its clips, turns, moves and hit tables, as `mhfu-port build` and
the studio write them."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from mhp_formats.pac import Pac

from . import data, hit_tables, layout, manifest, model, moves, projectiles
from .brain import charge, fatigue, look, own
from .build import Built

__all__ = ["place", "texts", "write"]


def texts(
    port_manifest: manifest.Manifest,
    built: Built,
    games: data.Data,
    report: own.Report | None = None,
    container: Path | None = None,
) -> dict[str, str]:
    """The port's clips, turns, moves and hit table modules by file name. `built` is of
    `port_manifest` as `own.expanded` leaves it: a build of the manifest before it lacks the lifted
    copies of jumps the moves play. The moves module carries the own moves `[brain.pairs]` derive (a
    no-op on an expanded `port_manifest`), the look (`look.table`) and, with `[brain] fatigue` and
    `charge`, the stamina and charge tables (`fatigue.table`, `charge.table`), each finding of which
    goes to `report`; `container` is the brain's, written before (`hit_tables.lua`). Raises
    `ManifestError` for a move or a hit table the game cannot carry."""
    port_manifest = own.expanded(port_manifest, games, report)
    stamina = fatigue.expanded(port_manifest, games, report)
    charging = charge.expanded(port_manifest, games, report)
    looking = look.expanded(port_manifest, games, built, report)
    species = port_manifest.port.host_species
    known = moves.records(games.mhfu, species)
    return {
        layout.module_name(port_manifest): layout.lua(port_manifest, built.layout),
        layout.turns_module_name(port_manifest): layout.turns_lua(port_manifest, built.layout),
        moves.module_name(port_manifest): moves.lua(
            port_manifest,
            built.layout,
            known,
            built.rig.tip,
            None if stamina is None else stamina.module(),
            None if charging is None else charging.module(),
            None if looking is None else looking.module(),
            moves.spawner(games.mhfu, species),
            effect_meshes=model.effect_meshes(Pac.from_bytes(built.pac)),
            effect_slots=built.effect_slots,
            own_projectiles=projectiles.module(port_manifest, built.effect_slots, games.mhfu),
        ),
        hit_tables.module_name(port_manifest): hit_tables.lua(
            port_manifest, hit_tables.host_in(games.mhfu, species), container=container
        ),
    }


def write(
    port_manifest: manifest.Manifest,
    built: Built,
    where: Path,
    games: data.Data,
    report: own.Report | None = None,
    container: Path | None = None,
) -> list[Path]:
    """Write `texts` into `where`, each whole and only when it changed, since the game re-runs a
    module that changed on disk; those written. None is where one cannot be made."""
    return place(texts(port_manifest, built, games, report, container), where)


def place(made: Mapping[str, str], where: Path) -> list[Path]:
    """`write` for modules already made."""
    where.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in made.items():
        path = where / name
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        out.append(path)
    return out
