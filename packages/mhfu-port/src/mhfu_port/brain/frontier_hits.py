# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a Frontier monster hits with and where it is hit, in MHFU's records.

    out, brought = carry(manifest, client, enemies, host)

The attack records, their volumes and the hurt volumes are data in the PC client's library, the
damage grids and what each species is made of in its `mhfemd.bin`, read here as ReFrontier unpacks
it. A port's own moves name the donor's attack ids; `carry` gives the ones they play the ids behind
the host's (`hit_tables.Brought`). Nothing read is saved."""

from __future__ import annotations

import struct
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import NamedTuple

from mhfu import addresses, hitzone
from mhfu.memory import Image, Memory

from ..hit_tables import Brought, Host
from ..manifest import Hurtbox, Manifest, ManifestError
from .frontier import Client
from .hurt import HOST_HEAD

__all__ = [
    "ENEMIES",
    "Tables",
    "action_rows",
    "attack_record",
    "carry",
    "grids",
    "hurtboxes",
    "volumes",
]

ENEMIES = "mhfemd.bin"
"""The client's file of what each species is made of."""


class Tables(NamedTuple):
    """Where a client keeps the hit data."""

    species: int
    """A record a species, whose first word leads to its hurt volumes."""
    attacks: Mapping[int, tuple[int, int, int, int]]
    """By species: its attack records and how many, its table of volume sets and how many."""


TABLES: Mapping[int, Tables] = {
    0x5D6D7357: Tables(0x118C_3BB8, {80: (0x116C_01E0, 212, 0x11A0_05F0, 69)})
}
"""By the client's link time."""
SPECIES_STEP = 0x28
ROWS_AT, ROW_STEP = 0x14, 12
"""A species' record leads to its action rows: MHFU's, with a word of Frontier's behind each."""

RECORD = struct.Struct("<4HBxBx4B4HI12s")
"""An attack record: lead, active, power, kind, +8, family, angle, +0xD, tag, element, volume set,
+0x12, status flags, +0x16, status amount, the tail."""
FAMILIES = {0x52: 0x00, 0x54: 0x10}
KINDS = {1: 1, 2: 2, 3: 3, 4: 5, 5: 0x1A, 0xE: 0x16, 0xF: 6}
"""A hit's reaction in both games, by the records they share. Frontier's 5, a roar, is one of four
in MHFU: this one is Rathian's."""

SPECIES_AT, ENEMY_STEP, GRIDS_AT = 0x7A0, 0xC0, 0xC
"""A species' record in `ENEMIES`, and in it the pointer to the damage grids of the first quest
rank: MHFU's rows, one state behind the other."""
GRID_BYTES = hitzone.GRID_ROWS * hitzone.GRID_COLS
MARKERS = bytes(range(100, 30, -10))
"""The first column of a grid, which no damage goes by."""
MOST_STATES, MOST_VOLUMES = 8, 64

LEGS = 0x800
"""A bit of the hurt volumes' flags that only Frontier sets, on the legs."""
BODY = 0x1800
"""The flags of a sphere about the body only Frontier asks for."""


def attack_record(raw: bytes) -> bytes:
    """MHFU's record for the client's `raw`; `ManifestError` for a kind MHFU has no match for."""
    lead, active, power, kind, *more = RECORD.unpack(raw)
    rest, family, angle, more_0d, tag, element, volume, more_12, status, _, amount, tail = more
    if kind not in KINDS or family not in FAMILIES:
        raise ManifestError(f"an attack of kind {kind}, family 0x{family:X}: not known in MHFU")
    small = (min(value, 0xFF) for value in (lead, active, power))
    head = (*small, KINDS[kind], rest, FAMILIES[family], angle, more_0d, tag, element)
    return struct.pack(
        "<12BHB9s", *head, volume & 0xFF, more_12 & 0xFF, status, amount & 0xFF, tail[:9]
    )


def volumes(space: Memory, address: int) -> tuple[bytes, ...]:
    """The volume records at `address`, which both games have alike."""
    out: list[bytes] = []
    while space.u16(address) != hitzone.SENTINEL_BONE:
        if len(out) == MOST_VOLUMES:
            raise ManifestError(f"no volume set at 0x{address:08X}")
        out.append(space.read(address, hitzone.STRIDE))
        address += hitzone.STRIDE
    return tuple(out)


def hurtboxes(client: Client, species: int, heads: Collection[int]) -> list[Hurtbox]:
    """Where `species` is hit, the parts `heads` with MHFU's flag for the head."""
    address = client.space.u32(_tables(client).species + SPECIES_STEP * species)
    out: list[Hurtbox] = []
    for raw in volumes(client.space, address):
        volume = hitzone.HitVolume(Image(raw, 0))
        if volume.flags == BODY:
            continue
        marker = volume.bone in hitzone.MARKER_BONES
        head = HOST_HEAD if volume.part in heads and not volume.flags and not marker else 0
        out.append(
            Hurtbox(
                volume.bone,
                volume.radius,
                volume.part,
                volume.row,
                "capsule" if volume.capsule else "sphere",
                list(volume.offset),
                list(volume.far) if volume.capsule else None,
                volume.flags & ~LEGS | head,
            )
        )
    return out


def grids(enemies: bytes, species: int) -> tuple[bytes, ...]:
    """The damage grids of `species`, calm and then enraged for one that hardens."""
    try:
        (start,) = struct.unpack_from("<I", enemies, SPECIES_AT + ENEMY_STEP * species + GRIDS_AT)
    except struct.error as error:
        raise ValueError(f"no {ENEMIES}: it ends before species {species}") from error
    out: list[bytes] = []
    while len(out) < MOST_STATES:
        grid = enemies[start : start + GRID_BYTES]
        if grid[:: hitzone.GRID_COLS] != MARKERS:
            break
        out.append(grid)
        start += GRID_BYTES
    if not out:
        raise ValueError(f"no {ENEMIES} as ReFrontier unpacks it: species {species} has no grid")
    return tuple(out)


def action_rows(client: Client, species: int, entries: range) -> tuple[bytes, ...]:
    """The donor's action rows for `entries`; `ManifestError` for one the host cannot take over."""
    at = client.space.u32(_tables(client).species + SPECIES_STEP * species + ROWS_AT)
    kind = addresses.ACTION_ROW
    rows = tuple(client.space.read(at + ROW_STEP * entry, kind.step) for entry in entries)
    for entry, row in zip(entries, rows, strict=True):
        if row[kind.ENTRY] != entry or row[kind.CHAIN] or row[kind.ALTERNATE]:
            raise ManifestError(f"em{species:03d}: action {entry} plays by other rows as well")
    return rows


def carry(
    port_manifest: Manifest,
    client: Client,
    enemies: bytes,
    host: Host,
    heads: Collection[int] = (),
) -> tuple[Manifest, Brought]:
    """`port_manifest` with the donor's hurt volumes and its moves' attack ids as the host will
    hold them, and what comes with them; `heads` as in `hurtboxes`."""
    tables, species = _tables(client), port_manifest.source.model
    if species not in tables.attacks:
        raise ManifestError(f"em{species:03d}: where its attacks are is not known")
    if host.attacks is None:
        raise ManifestError(f"{host.label}: its attack tables are unknown")
    records_at, record_count, sets_at, set_count = tables.attacks[species]
    played = sorted({attack.id for move in port_manifest.moves.values() for attack in move.attacks})
    if played and not played[0] >= 0 <= played[-1] < record_count:
        raise ManifestError(f"attack id {played[-1]}: em{species:03d} has {record_count}")
    records, sets = [], dict[int, int]()
    for attack_id in played:
        raw = client.space.read(records_at + RECORD.size * attack_id, RECORD.size)
        record = bytearray(attack_record(raw))
        wanted = record[addresses.ATTACK_RECORD.VOLUME_SET]
        if wanted >= set_count:
            raise ManifestError(f"attack {attack_id}: no volume set {wanted}")
        number = sets.setdefault(wanted, host.attacks.set_count + len(sets))
        record[addresses.ATTACK_RECORD.VOLUME_SET] = number
        records.append(bytes(record))
    brought = Brought(
        tuple(records),
        tuple(volumes(client.space, client.space.u32(sets_at + 4 * number)) for number in sets),
        grids(enemies, species),
    )
    number_of = {old: host.attacks.record_count + new for new, old in enumerate(played)}
    moves = {
        name: replace(
            move,
            attacks=[
                replace(attack, id=number_of[attack.id], label=attack.label or f"{attack.id}")
                for attack in move.attacks
            ],
        )
        for name, move in port_manifest.moves.items()
    }
    hurt = port_manifest.hurtboxes or hurtboxes(client, species, heads)
    return replace(port_manifest, moves=moves, hurtboxes=hurt), brought


def _tables(client: Client) -> Tables:
    if client.stamp not in TABLES:
        raise ValueError(f"a client whose hit data is not known (0x{client.stamp:08X})")
    return TABLES[client.stamp]
