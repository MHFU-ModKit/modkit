# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's Lua modules on disk: its clips, turns, moves and hit tables, as `mhfu-port build` and
the studio write them."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mhfu import inject
from mhp_formats.pac import Pac

from . import data, donors, hit_tables, layout, model, moves, projectiles
from .build import Built
from .donors import Prepared

if TYPE_CHECKING:
    from .brain.own import Report

__all__ = ["place", "placing", "texts", "write"]


def texts(
    prepared: Prepared,
    built: Built,
    games: data.Data,
    report: Report | None = None,
    container: bytes | None = None,
) -> dict[str, str]:
    """The port's clips, turns, moves and hit table modules by file name, of the port `built` is a
    build of. Each finding of its donor's tables goes to `report`; `container` is the brain's
    (`hit_tables.lua`). Raises `ManifestError` for a move or a hit table the game cannot carry."""
    port_manifest, brought = prepared.manifest, prepared.brought
    species = port_manifest.port.host_species
    host = hit_tables.host_in(games.mhfu, species)
    tables = donors.of_port(port_manifest).tables(port_manifest, games, built, report)
    known = set(moves.records(games.mhfu, species))
    enraged: dict[str, Any] = {}
    known |= set(hit_tables.brought_ids(host, brought))
    if brought is not None and len(brought.grids) > 1:
        enraged["hitzones"] = True
    if port_manifest.build.glow_enraged and built.glow_mesh is not None:
        enraged["meshes"] = [built.glow_mesh]
    made = {layout.module_name(port_manifest): layout.lua(port_manifest, built.layout)}
    if built.layout.turns:
        turns = layout.turns_lua(port_manifest, built.layout)
        made[layout.turns_module_name(port_manifest)] = turns
    made[moves.module_name(port_manifest)] = moves.lua(
        port_manifest,
        built.layout,
        known,
        built.rig.tip,
        tables.fatigue,
        tables.charge,
        tables.look,
        moves.spawner(games.mhfu, species),
        enraged=enraged or None,
        effect_meshes=model.effect_meshes(Pac.from_bytes(built.pac)),
        effect_slots=built.effect_slots,
        own_projectiles=projectiles.module(port_manifest, built.effect_slots, games.mhfu),
    )
    made[hit_tables.module_name(port_manifest)] = hit_tables.lua(
        port_manifest, host, brought=brought, container=container
    )
    return made


def write(
    prepared: Prepared,
    built: Built,
    where: Path,
    games: data.Data,
    report: Report | None = None,
    container: bytes | None = None,
) -> list[Path]:
    """Write `texts` into `where`, each whole and only when it changed, since the game re-runs a
    module that changed on disk; those written. None is where one cannot be made."""
    return place(texts(prepared, built, games, report, container), where)


def place(made: Mapping[str, str], where: Path) -> list[Path]:
    """`write` for modules already made."""
    with placing(made, where) as changed:
        return changed


@contextmanager
def placing(made: Mapping[str, str], where: Path) -> Iterator[list[Path]]:
    """`place` once the block is through, and nothing when it fails (`inject.staged`)."""
    where.mkdir(parents=True, exist_ok=True)
    files = {where / name: text.encode() for name, text in made.items()}
    changed = {
        path: data
        for path, data in files.items()
        if not path.is_file() or path.read_bytes() != data
    }
    with inject.staged(changed):
        yield list(changed)
