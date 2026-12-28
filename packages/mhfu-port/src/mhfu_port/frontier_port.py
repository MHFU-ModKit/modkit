# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The modules of a port with a Frontier donor: `lua_modules.texts` for a model `frontier` made."""

from __future__ import annotations

from pathlib import Path

from mhfu import hitzone
from mhfu.files import Extracted
from mhp_formats import fu

from . import hit_tables, layout, motion, moves
from .brain import frontier_hits, hurt
from .brain.frontier import Client
from .fk import part_clip
from .frontier import Converted
from .manifest import Manifest, ManifestError

__all__ = ["layout_of", "texts"]


def layout_of(converted: Converted, species: int) -> layout.Layout:
    """Each clip in the entry of its own number, as `frontier.convert` leaves them."""
    anim = fu.Anim.from_bytes(converted.pac.entries[3])
    capacity = layout.capacity(anim, species)
    clips = {entry: part_clip(anim, 0, entry) for entry in range(capacity)}
    frames = {entry: motion.frames(clip) for entry, clip in clips.items() if clip is not None}
    return layout.Layout({entry: entry for entry in frames}, capacity=capacity, frames=frames)


def texts(
    port_manifest: Manifest, converted: Converted, game: Extracted, client: Path, enemies: Path
) -> dict[str, str]:
    """The port's clips, moves and hit table modules by file name, the hits as `frontier_hits.carry`
    reads them from the library `client` and the file `enemies`."""
    species = port_manifest.port.host_species
    host = hit_tables.host_in(game, species)
    if host is None:
        raise ManifestError(f"host species {species} has no hit tables of its own")
    own = hitzone.own_set(hitzone.space(game, species), game.species_overlay(species), species)
    heads = set[int]() if own is None else hurt.heads_of(own)
    port_manifest, brought = frontier_hits.carry(
        port_manifest,
        Client.from_bytes(client.read_bytes()),
        enemies.read_bytes(),
        host,
        heads,
    )
    first = 0 if host.attacks is None else host.attacks.record_count
    known = moves.records(game, species) | set(range(first, first + len(brought.records)))
    places = layout_of(converted, species)
    glowing = port_manifest.build.glow_enraged and converted.glow_mesh is not None
    enraged = {
        "hitzones": len(brought.grids) > 1,
        "meshes": [converted.glow_mesh] if glowing else [],
    }
    return {
        layout.module_name(port_manifest): layout.lua(port_manifest, places),
        moves.module_name(port_manifest): moves.lua(
            port_manifest,
            places,
            known,
            converted.tip,
            spawns=moves.spawner(game, species),
            enraged=enraged,
        ),
        hit_tables.module_name(port_manifest): hit_tables.lua(
            port_manifest, host, layout.source_of(port_manifest), brought
        ),
    }
