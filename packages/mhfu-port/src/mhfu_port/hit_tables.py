# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's hit tables as one block of its own memory: `plan` lays it out from the manifest and the
host species' data, and two routes fill it: the module the port's build writes (`lua`, for the
framework's `mhfu_port.lua`) and the studio's push through the debugger (`push_plan`). No data of
the game's is written over.

The block is the only layout, and a rebuilt one is written over the last in a running game. So its
front never moves: a header the push finds the block by, the word with the attack records' address
and the set table, all of which the game keeps reading where it saw them at the code's load. The
set table has a word for every set a port may author, an unused one leading to an end. Then
the action rows the host has none for, the damage grids and the attack records, and last every
record of a volume (the hurtboxes, then the sets) on one raster of its size: an attack alive over a
rewrite has its old set's address, lands on a record and walks to an end. A part the port neither
authors nor brings is left out, but a port with a number always has the records, the sets and the
damage grids.

What leads to it goes by the host. On `OWN_SPECIES_FAMILY` the port has a number of its own: the
framework points that number's rows at the tables, and writes the game's `SETS` volume sets'
pointers in front of the port's, whose numbers follow them; a set the port authors gets a number,
and every record that named it names that one. On any other host the port stands in for the species:
the block's `links` are the host's pointer words that lead there, each with what it holds as loaded,
and a set keeps the number the host gives it.

What the donor adds comes as a `Brought`: its attack records and volume sets lie behind the host's
and the port's, and its moves play them by the ids that follow the host's last.
"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from mhfu import addresses, hitzone, inject
from mhfu.em import intel
from mhfu.em.intel import SpeciesIntel
from mhfu.files import GAME_TASK, Extracted, em_label
from mhfu.hitbox import AWAY, DEADLY, ELEMENTS, MAX_SET, NO_ELEMENT, PIERCES, STATUSES
from mhfu.hitbox import Attack as AttackRecord
from mhfu.memory import Image
from mhfu.structs import Species
from mhfu.writes import Plan, Write
from mhfu_ai_script.container import Head

from . import hosts
from .layout import source_of
from .manifest import Attack, Blow, Hitbox, Hurtbox, Manifest, ManifestError
from .problem import Problem

__all__ = [
    "AttackTables",
    "Block",
    "Brought",
    "Host",
    "Link",
    "attack_volume",
    "brought_ids",
    "check",
    "content_id",
    "has_tables",
    "host",
    "host_in",
    "levered",
    "lua",
    "module_name",
    "plan",
    "problems",
    "push_plan",
    "sets_of",
    "struck",
    "volume",
]

SHAPE_ID = {"sphere": 0, "capsule": 1}
LEVERS = {
    "power": addresses.ATTACK_RECORD.POWER,
    "element": addresses.ATTACK_RECORD.ELEMENT,
    "volume": addresses.ATTACK_RECORD.VOLUME_SET,
    "kind": addresses.ATTACK_RECORD.KIND,
    "active": addresses.ATTACK_RECORD.ACTIVE,
}
"""The attack record bytes a manifest may set."""
WORD = 4
SETS = addresses.EM75_VOLUME_SETS.count
"""The sets of the host's table, which the framework copies in front of a port's own."""
MAGIC = int(addresses.BLOCK_CANARY).to_bytes(WORD, "little")
HEADER = addresses.HIT_BLOCK.size
"""A block opens with a HIT_BLOCK."""


def _pack(volume: Hurtbox | Hitbox, row: int, part: int) -> bytes:
    """A sphere ships zeros for its far end."""
    off = volume.offset or [0.0, 0.0, 0.0]
    far = (volume.far or [0.0, 0.0, 0.0]) if volume.is_capsule else [0.0, 0.0, 0.0]
    shape = SHAPE_ID[volume.shape]
    return hitzone.pack(
        volume.bone, shape, row, part, volume.flags, volume.radius, _vector3(off), _vector3(far)
    )


def _vector3(values: list[float]) -> tuple[float, float, float]:
    return float(values[0]), float(values[1]), float(values[2])


def volume(hurtbox: Hurtbox) -> bytes:
    """A hurtbox's record."""
    return _pack(hurtbox, hurtbox.hitzone_row or 0, hurtbox.part or 0)


def attack_volume(hitbox: Hitbox) -> bytes:
    """An attack volume's record: row and part zero."""
    return _pack(hitbox, 0, 0)


def _f32(value: float) -> bytes:
    return struct.pack("<f", value)


def _u32(value: int) -> bytes:
    return struct.pack("<I", value)


@dataclass(frozen=True)
class AttackTables:
    """Where the host overlay keeps its attack data."""

    records: tuple[bytes, ...]
    """The host's own bytes, by record id."""
    sets: frozenset[int]
    """The numbers of its volume sets."""
    handle: int = 0
    """The word that leads to the records, and what it holds."""
    records_va: int = 0
    volumes_va: int = 0
    """The table of its sets' pointers."""
    set_vas: Mapping[int, int] = field(default_factory=dict)

    @property
    def record_count(self) -> int:
        return len(self.records)

    @property
    def set_count(self) -> int:
        return len(self.sets)


@dataclass(frozen=True)
class Host:
    """The host species' hit data."""

    species: int
    hurtboxes: bytes = b""
    """The set it walks, sentinel included."""
    grids: tuple[bytes, ...] = ()
    """A damage grid per hitzone state."""
    attacks: AttackTables | None = None
    actions: tuple[bytes, ...] = ()
    """Its action rows (ACTION_ROW)."""
    hurtboxes_va: int = 0
    """Where the game keeps `hurtboxes`, the grid table and the action rows: what the species row
    and ACTION_LISTS hold."""
    grids_va: int = 0
    actions_va: int = 0
    wall: tuple[float, ...] = ()
    """Its SPECIES.WALL."""

    @property
    def label(self) -> str:
        return f"host {em_label(self.species)}"


class Movement(NamedTuple):
    """A MOVEMENT block with all it leads to."""

    data: bytes
    words: tuple[int, ...]
    """The offsets in it of the words that hold offsets into it."""
    holds: int
    """What the host's species row holds."""

    def at(self, offset: int) -> bytes:
        """`data` for that offset in a block, where its words hold offsets into the block."""
        out = bytearray(self.data)
        for word in self.words:
            struct.pack_into("<I", out, word, offset + struct.unpack_from("<I", out, word)[0])
        return bytes(out)


@dataclass(frozen=True)
class Brought:
    """Hit data of the donor's in the game's own records, behind or in place of the host's."""

    records: tuple[bytes, ...] = ()
    """Attack records, the first with the id after the host's last."""
    sets: tuple[tuple[bytes, ...], ...] = ()
    """The volumes of each set, the first numbered `SETS`."""
    grids: tuple[bytes, ...] = ()
    """A damage grid per hitzone state, in place of the host's."""
    actions: tuple[bytes, ...] = ()
    """Action rows, the first for the entry after the host's last."""
    labels: tuple[str, ...] = field(default=(), repr=False)
    """What to call each record, where that is known; no part of `content_id`."""
    movement: Movement | None = None
    """A MOVEMENT block in place of the host's."""
    wall: tuple[float, ...] = ()
    """A SPECIES.WALL in place of the host's."""


Pieces = tuple[tuple[bytes, str], ...]


@dataclass(frozen=True)
class Link:
    """A pointer word of the host's that leads to `offset` of a block."""

    what: str
    address: int
    offset: int
    holds: bytes
    """What the word reads as loaded."""


class Value(NamedTuple):
    """A plain word of the port's species row."""

    what: str
    address: int
    holds: bytes
    """What it reads as loaded, the host's."""
    wants: bytes


@dataclass(frozen=True)
class Block:
    """A port's block: `segments` of pieces at offsets into it; the words at `base` are offsets
    into it until it has an address. What lies between the segments is the framework's."""

    size: int
    tables: Mapping[str, int]
    """mhfu.own_species_tables' name -> offset; `attacks` that of the word with the records'."""
    segments: tuple[tuple[int, Pieces], ...]
    base: tuple[int, ...]
    key: bytes = b""
    """Over the port and the offsets: two blocks with one size and key lie alike."""
    notes: tuple[str, ...] = ()
    names: Mapping[int, str] = field(default_factory=dict)
    """What starts at an offset, where no table does."""
    number: int = addresses.OWN_SPECIES
    """The species whose row leads to the block: the port's number, or the host it stands in for."""
    links: tuple[Link, ...] = ()
    """The host's words to point here; none for a port with a number."""
    actions_from: int = 0
    """With longer action rows: the list a monster made before them has."""
    values: tuple[Value, ...] = ()

    def filled(self, address: int) -> list[tuple[int, str, Pieces]]:
        """(where, what, pieces) of every segment for a block at `address`."""
        out = []
        relocated = set(self.base)
        names = {offset: name for name, offset in self.tables.items()} | dict(self.names)
        for start, pieces in self.segments:
            placed, offset = [], start
            for data, label in pieces:
                words = bytearray(data)
                for at in range(offset, offset + len(data), WORD):
                    if at in relocated:
                        place = at - offset
                        value = struct.unpack_from("<I", words, place)[0] + address
                        struct.pack_into("<I", words, place, value)
                placed.append((bytes(words), label))
                offset += len(data)
            out.append((address + start, names.get(start, f"block +0x{start:X}"), tuple(placed)))
        return out


def push_plan(block: Block, address: int) -> Plan:
    """The writes that put `block` at `address`, refused unless a block of its size and key lies
    there."""
    held = (address, MAGIC + _u32(block.size) + block.key)
    writes = (Write(what, at, pieces, (held,)) for at, what, pieces in block.filled(address))
    return Plan(tuple(writes), block.notes)


def host(species_intel: SpeciesIntel | None) -> Host | None:
    """What `plan` needs from a species' intel; None without one."""
    if species_intel is None:
        return None
    parts, tables = species_intel.parts, None
    table = species_intel.attacks.primary if species_intel.attacks.present else None
    if table is not None and table.volume_table_va is not None:
        tables = AttackTables(
            tuple(record.raw for record in table.attacks),
            frozenset(found.index for found in table.sets),
            table.handle_va,
            table.records_va,
            table.volume_table_va,
            {found.index: found.address for found in table.sets},
        )
    walked = next((found for found in parts.sets if found.address == parts.active_set_va), None)
    return Host(
        species_intel.host_species,
        b"" if walked is None else _walked(walked.spheres),
        tuple(_pad(bytes(x & 0xFF for row in state.rows for x in row)) for state in parts.states),
        tables,
        hurtboxes_va=parts.active_set_va or 0,
        grids_va=(parts.state_table or 0) if parts.has_grid else 0,
    )


def _walked(spheres: Sequence[intel.HitSphere]) -> bytes:
    volumes = (
        hitzone.pack(
            sphere.bone,
            SHAPE_ID[sphere.shape],
            sphere.hitzone_row,
            sphere.part,
            sphere.flags,
            sphere.radius,
            _vector3(list(sphere.offset)),
            _vector3(list(sphere.far or (0.0, 0.0, 0.0))),
        )
        for sphere in spheres
    )
    return b"".join((*volumes, hitzone.SENTINEL))


def host_in(game: Extracted, species: int) -> Host | None:
    """`host` of `species` in the extracted game, with its hurtboxes as the game has them and its
    action rows where their number is known (`hosts`)."""
    found_intel = SpeciesIntel(intel.hits(intel.Game(game), species))
    found = host(found_intel)
    if found is None:
        return None
    step = addresses.HIT_VOLUME.step
    set_at = found_intel.parts.active_set_va
    if set_at is not None:
        overlay = game.species_overlay(species)
        count = len(found.hurtboxes) // step
        found = replace(found, hurtboxes=overlay.read(set_at, count * step))
    task = game.overlay(GAME_TASK)
    found = replace(found, wall=Species.for_species(task, species).wall)
    known = hosts.HOSTS.get(species)
    if known is None:
        return found
    address = task.u32(addresses.ACTION_LISTS + WORD * species)
    row, overlay = addresses.ACTION_ROW.step, game.species_overlay(species)
    rows = tuple(overlay.read(address + row * index, row) for index in range(known.entries))
    return replace(found, actions=rows, actions_va=address)


def _pad(data: bytes) -> bytes:
    return data.ljust(-(-len(data) // WORD) * WORD, b"\0")


def sets_of(port_manifest: Manifest) -> dict[int, list[Hitbox]]:
    """The hitboxes by set, in file order within a set."""
    out: dict[int, list[Hitbox]] = {}
    for hitbox in port_manifest.hitboxes:
        out.setdefault(hitbox.set, []).append(hitbox)
    return dict(sorted(out.items()))


def content_id(port_manifest: Manifest, brought: Brought | None = None) -> str:
    """Eight hex digits over the tables."""
    digest = hashlib.sha1(b"" if brought is None else repr(brought).encode())
    for hurtbox in port_manifest.hurtboxes:
        digest.update(volume(hurtbox))
    for zone in port_manifest.hitzones:
        for row in zone.rows:
            digest.update(bytes(x & 0xFF for x in row))
    for set_index, vols in sets_of(port_manifest).items():
        digest.update(b"set%d:" % set_index)
        for hitbox in vols:
            digest.update(attack_volume(hitbox))
    for attack in port_manifest.attacks:
        more = (
            ""
            if attack.kind is None and attack.active is None
            else f",{attack.kind},{attack.active}"
        )
        digest.update(
            f"atk{attack.id}:{attack.power},{attack.element},{attack.volume}{more};".encode()
        )
    return digest.hexdigest()[:8]


def has_tables(port_manifest: Manifest) -> bool:
    """`port_manifest` authors something the plan writes."""
    return bool(
        port_manifest.hurtboxes
        or port_manifest.hitzones
        or port_manifest.hitboxes
        or port_manifest.attacks
    )


def module_name(port_manifest: Manifest) -> str:
    """The Lua module `mhfu_port`'s `P.define` requires for the port's hit tables."""
    return inject.port_module(port_manifest.port.name, "hit")


def shipped(folder: Path, port: str) -> bytes | None:
    """The brain container of the port `port` beside `folder`, the stick's `mods/`, if any."""
    path = inject.port_brain_beside(folder, port)
    return path.read_bytes() if path.is_file() else None


def check(port_manifest: Manifest, host: Host | None, source: str = "") -> None:
    """Raises `ManifestError` with why `port_manifest` cannot be written over `host`."""
    source = source or source_of(port_manifest)
    if not has_tables(port_manifest):
        raise ManifestError(f"{source} authors no hurtbox, hitzone, hitbox or attack to ship")
    _fits(port_manifest, host, source)


def _fits(port_manifest: Manifest, host: Host | None, source: str) -> None:
    if found := problems(port_manifest, host):
        raise ManifestError(f"{source}: {found[0]}")


def problems(port_manifest: Manifest, host: Host | None) -> list[Problem]:
    """Every hit table the game cannot carry over `host`; None for a species nothing is known of."""
    name = f"host {em_label(port_manifest.port.host_species)}"
    attacks = host.attacks if host is not None else None
    out: list[Problem] = []

    def refuse(code: str, path: tuple[str | int, ...], text: str) -> None:
        out.append(Problem(code, path, text))

    if (port_manifest.hitboxes or port_manifest.attacks) and attacks is None:
        text = f"the port authors hitboxes or attacks, {name}'s attack table is unknown: "
        refuse("ATTACK_TABLE_UNKNOWN", (), text + f"build the {name} intel")
    if host is None or not host.hurtboxes:
        refuse("HURTBOX_SET_UNKNOWN", (), f"the set {name} walks is unknown: build its intel")
    elif port_manifest.hitzones and not host.grids:
        text = f"the port authors a hitzone grid but {name} has none known"
        refuse("HITZONE_GRID_UNKNOWN", (), text)
    if (count := len(port_manifest.hurtboxes)) > MAX_SET:
        text = f"hurtboxes: {count} volumes, at most {MAX_SET}"
        refuse("HURTBOX_OVER_CAPACITY", ("hurtbox", MAX_SET), text)
    for index, volumes in sets_of(port_manifest).items():
        if (count := len(volumes)) > MAX_SET:
            text = f"set {index}: {count} volumes, at most {MAX_SET}"
            refuse("HITBOX_OVER_CAPACITY", ("set", index), text)
    if attacks is None:
        return out
    held = f"{name} has {attacks.set_count} volume set(s)"
    for index in dict.fromkeys(hitbox.set for hitbox in port_manifest.hitboxes):
        if index not in attacks.sets:
            text = f"hitbox set {index}, {held} (0..{attacks.set_count - 1})"
            refuse("HITBOX_SET_UNKNOWN", ("set", index), text)
    for number, attack in enumerate(port_manifest.attacks):
        if not 0 <= attack.id < attacks.record_count:
            text = f"attack id {attack.id}, {name} has {attacks.record_count} record(s)"
            refuse("ATTACK_RECORD_UNKNOWN", ("attack", number), text)
        if attack.volume is not None and attack.volume not in attacks.sets:
            text = f"attack id {attack.id} volume {attack.volume}, {name} has "
            refuse(
                "ATTACK_VOLUME_UNKNOWN", ("attack", number), text + f"{attacks.set_count} set(s)"
            )
    return out


def brought_ids(host: Host | None, brought: Brought | None) -> range:
    """The attack ids of the `brought` records, behind the host's own."""
    first = 0 if host is None or host.attacks is None else host.attacks.record_count
    return range(first, first + (0 if brought is None else len(brought.records)))


def levered(record: bytes, attack: Attack) -> bytes:
    """The attack record with what `attack` sets."""
    out = bytearray(record)
    for lever, offset in LEVERS.items():
        if (value := getattr(attack, lever)) is not None:
            out[offset] = value
    return bytes(out)


def struck(record: bytes, blow: Blow) -> bytes:
    """The attack record with what `blow` does to a hunter."""
    out = AttackRecord(Image(record, 0), 0, 0)
    out.family = (AWAY if blow.angle is None else 0) | (PIERCES if blow.pierces else 0)
    out.angle, out.tag, out.stun = blow.angle or 0, blow.guard, blow.stun
    out.element = NO_ELEMENT | (0 if blow.element is None else ELEMENTS[blow.element])
    out.status = 0 if blow.status is None else STATUSES[blow.status]
    out.amount = blow.amount
    out.deadly = DEADLY | blow.amount if blow.status == "deadly_poison" else 0
    return out.raw


def _hit_label(hitbox: Hitbox) -> str:
    return hitbox.label or (
        "node-space" if hitbox.is_node_space else "marker" if hitbox.is_marker else ""
    )


def _linked(port_manifest: Manifest) -> bool:
    """Whether the port stands in for its host: only one family's port has a number of its own."""
    return int(port_manifest.port.host_species) != int(addresses.OWN_SPECIES_FAMILY)


def _records(
    port_manifest: Manifest, host: Host, brought: Brought, renumbered: Mapping[int, int]
) -> list[bytes]:
    """The host's attack records with the port's levers, then the brought ones; each set the port
    authors under its own number."""
    assert host.attacks is not None
    own = list(host.attacks.records)
    for attack in port_manifest.attacks:
        own[attack.id] = levered(own[attack.id], attack)
    records = [bytearray(record) for record in (*own, *brought.records)]
    if len(records) > 1 << 8:
        raise ManifestError(f"{len(records)} attack records, an attack id is a byte")
    at = addresses.ATTACK_RECORD.VOLUME_SET
    for record in records:
        record[at] = renumbered.get(record[at], record[at])
    return [bytes(record) for record in records]


class _Layout:
    """A block being laid out."""

    def __init__(self) -> None:
        self.size = 0
        self.segments: list[tuple[int, list[tuple[bytes, str]]]] = []
        self.base: list[int] = []
        self.tables: dict[str, int] = {}
        self.names: dict[int, str] = {}
        self.links: list[Link] = []

    def link(self, what: str, address: int, offset: int, holds: int | bytes) -> None:
        held = holds if isinstance(holds, bytes) else _u32(holds)
        self.links.append(Link(what, address, offset, held))

    def put(
        self,
        data: bytes,
        label: str = "",
        table: str = "",
        words: Sequence[int] = (),
        name: str = "",
    ) -> int:
        """`data` next, a new segment for a `table` or a `name`; `words` are the offsets in it of
        words that hold offsets into the block."""
        offset = self.size
        gap = not self.segments or self.segments[-1][0] + self._length() != offset
        if table or name or gap:
            self.segments.append((offset, []))
        if table:
            self.tables[table] = offset
        if name:
            self.names[offset] = name
        self.segments[-1][1].append((_pad(data), label))
        self.base += [offset + word for word in words]
        self.size += len(_pad(data))
        return offset

    def fill(self, offset: int, data: bytes) -> None:
        """Puts `data` in place of the piece of its length at `offset`."""
        for start, pieces in self.segments:
            at = start
            for index, (held, label) in enumerate(pieces):
                if at == offset and len(held) == len(data):
                    pieces[index] = (data, label)
                    return
                at += len(held)
        raise AssertionError(f"no piece of {len(data)} bytes at {offset}")

    def raster(self) -> None:
        """Skips to the next place a volume record may lie."""
        self.size += -self.size % addresses.HIT_VOLUME.step

    def _length(self) -> int:
        return sum(len(data) for data, _ in self.segments[-1][1])


def plan(
    port_manifest: Manifest, host: Host | None, source: str = "", brought: Brought | None = None
) -> Block:
    """`port_manifest`'s block over `host`; `ManifestError` when it cannot be made."""
    source = source or source_of(port_manifest)
    if brought is None:
        check(port_manifest, host, source)
    elif brought.grids and port_manifest.hitzones:
        raise ManifestError(f"{source}: the donor's damage grids replace its own")
    else:
        _fits(port_manifest, host, source)
    assert host is not None  # both refuse a port without its host
    brought = brought or Brought()
    out = _Layout()
    notes: list[str] = []
    linked = _linked(port_manifest)
    species = host.species if linked else addresses.OWN_SPECIES
    row = addresses.SPECIES_TABLE + species * addresses.SPECIES.stride
    own_sets = sets_of(port_manifest)
    # a port with a number always has them: the game's code keeps the word's address over a
    # rewrite that drops the port's last own attack
    authored = bool(port_manifest.attacks or own_sets or brought.records or brought.sets)
    attacked = authored or (not linked and host.attacks is not None)
    records: list[bytes] = []
    added: dict[int, list[tuple[bytes, str]]] = {}
    if attacked:
        records, added = _attacks(port_manifest, host, brought, own_sets, notes)

    # what never moves: the game keeps these addresses over a rewrite
    out.put(bytes(HEADER), "header", name="header")
    word = out.put(bytes(WORD), "the records' address", "attacks", [0]) if attacked else 0
    pointers = 0
    if attacked and not linked:
        out.tables["sets"] = out.size = HEADER + addresses.HIT_FRONT.SET_TABLE
        out.size += WORD * SETS  # the framework's
        # a word for every set a port may author, the unused on an end: a set more moves nothing
        room = max(SETS, len(added))
        words = range(0, WORD * room, WORD)
        pointers = out.put(bytes(WORD * room), "the port's sets", "", words, "attack sets")
    actions = 0
    if brought.actions:
        if not host.actions:
            raise ManifestError(f"{host.label}: its action rows are unknown")
        actions = out.put(b"".join((*host.actions, *brought.actions)), table="actions")

    # a port with a number always has them too: a first grid of its own moves no records
    grids = list(brought.grids or (() if linked else host.grids))
    if port_manifest.hitzones:
        count = min(len(port_manifest.hitzones), len(host.grids))
        if len(port_manifest.hitzones) != len(host.grids):
            notes.append(
                f"grid: {len(port_manifest.hitzones)} state(s), {host.label} has "
                f"{len(host.grids)}: {count} written"
            )
        grids = list(host.grids)
        for state, zone in enumerate(port_manifest.hitzones[:count]):
            own = b"".join(bytes(row) for row in zone.rows)
            grids[state] = own + host.grids[state][len(own) :]
    table = out.size
    if grids:
        first = table + WORD * len(grids)
        offsets = [first + sum(len(_pad(grid)) for grid in grids[:at]) for at in range(len(grids))]
        out.put(
            b"".join(map(_u32, offsets)),
            "a grid per hitzone state",
            "hitzones",
            range(0, WORD * len(grids), WORD),
        )
        for state, grid in enumerate(grids):
            out.put(grid, f"state {state}")
    at_records = out.size
    if attacked:
        labels = {attack.id: attack.label for attack in port_manifest.attacks}
        labels |= dict(zip(brought_ids(host, brought), brought.labels, strict=False))
        for index, record in enumerate(records):
            label = labels.get(index) or f"attack {index}"
            out.put(record, label, name="" if index else "attack records")
        out.fill(word, _u32(at_records))

    movement = out.size
    if ways := brought.movement:
        out.put(ways.at(movement), "the ways out on foot", "movement", ways.words)

    # volume records last, all on one raster: past a shorter block's end the longer one's stay
    out.raster()
    if port_manifest.hurtboxes:
        rows = [
            (volume(hurtbox), hurtbox.label or ("marker" if hurtbox.is_marker else ""))
            for hurtbox in port_manifest.hurtboxes
        ]
        rows.append((hitzone.SENTINEL, "end of set"))
    else:
        rows = [(host.hurtboxes, "the host's")]
    for index, (data, label) in enumerate(rows):
        out.put(data, label, "" if index else "hurtboxes")
    starts: dict[int, int] = {}
    for number, volumes in added.items():
        starts[number] = out.size
        for index, (data, label) in enumerate(volumes):
            out.put(data, label, name="" if index or len(starts) > 1 else "attack volumes")
        out.put(hitzone.SENTINEL, f"end of set {number}")
    if pointers:
        end = out.size - addresses.HIT_VOLUME.step
        unused = [end] * (room - len(starts))
        out.fill(pointers, b"".join(map(_u32, [*starts.values(), *unused])))

    if linked:  # the host's own words, each with what it holds as loaded
        if brought.actions:
            pointer = addresses.ACTION_LISTS + WORD * host.species
            out.link("action rows", pointer, actions, host.actions_va)
        pointer = row + addresses.SPECIES.HURTBOX_SET
        out.link("hurtboxes", pointer, out.tables["hurtboxes"], host.hurtboxes_va)
        if grids:
            pointer = row + addresses.SPECIES.HITZONE_STATES
            out.link("grid states", pointer, table, host.grids_va)
        if ways:
            out.link("ways out", row + addresses.SPECIES.MOVEMENT, movement, ways.holds)
        if attacked:
            _link_sets(out, host, at_records, starts, len(brought.sets))
    shape = ",".join(f"{name}={offset}" for name, offset in out.tables.items())
    key = hashlib.sha1(f"{port_manifest.port.name}:{shape}".encode()).digest()[:WORD]
    header = _header(out.size, key, port_manifest.port.name, len(records), len(added))
    out.fill(0, header)
    block = Block(
        out.size,
        out.tables,
        tuple((start, tuple(pieces)) for start, pieces in out.segments),
        tuple(out.base),
        key,
        tuple(notes),
        out.names,
        species,
        tuple(out.links),
        host.actions_va if brought.actions else 0,
        _walls(row, host.wall, brought.wall),
    )
    if block.size > addresses.RESERVED_BYTES:
        raise ManifestError(
            f"{source}: a block of {block.size} bytes, mhfu.reserve holds "
            f"{int(addresses.RESERVED_BYTES)}"
        )
    return block


def _walls(row: int, holds: tuple[float, ...], wants: tuple[float, ...]) -> tuple[Value, ...]:
    """The words of the species row at `row` whose wall ball is another than the host's."""
    return tuple(
        Value("wall", row + addresses.SPECIES.WALL + WORD * index, *pair)
        for index, pair in enumerate(zip(map(_f32, holds), map(_f32, wants), strict=False))
        if pair[0] != pair[1]
    )


def _header(size: int, key: bytes, name: str, records: int, sets: int) -> bytes:
    header, data = addresses.HIT_BLOCK, bytearray(HEADER)
    for offset, held in (
        (header.CANARY, MAGIC),
        (header.BYTES, _u32(size)),
        (header.KEY, key),
        (header.NAME, name.encode()),
        (header.ATTACKS, struct.pack("<H", records)),
        (header.SETS, struct.pack("<H", sets)),
    ):
        data[offset : offset + len(held)] = held
    return bytes(data)


def _numbers(authored: Sequence[int], first_free: int | None) -> dict[int, int]:
    """The number each set the port authors takes: the free ones from `first_free` on, else its
    own."""
    if first_free is None:
        return {index: index for index in authored}
    if first_free + len(authored) > 1 << 8:
        raise ManifestError(f"{first_free + len(authored)} volume sets, a set's number is a byte")
    return {index: first_free + nth for nth, index in enumerate(authored)}


def _attacks(
    port_manifest: Manifest,
    host: Host,
    brought: Brought,
    own_sets: Mapping[int, list[Hitbox]],
    notes: list[str],
) -> tuple[list[bytes], dict[int, list[tuple[bytes, str]]]]:
    """The block's attack records, and the volumes of each set it holds by the set's number."""
    attacks = host.attacks
    if attacks is None:
        raise ManifestError(f"{host.label}: its attack tables are unknown")
    linked = _linked(port_manifest)
    if brought.sets and not linked and attacks.set_count != SETS:
        raise ManifestError(
            f"{host.label} has {attacks.set_count} volume sets, the framework copies {SETS}"
        )
    first_free = None if linked else SETS + len(brought.sets)
    numbers = _numbers(list(own_sets), first_free)
    for index in own_sets:
        if not linked and index in hosts.row(host.species).code_sets:
            notes.append(f"set {index}: the host's code names it too and walks the game's")
    records = _records(port_manifest, host, brought, numbers)
    at, labels = addresses.ATTACK_RECORD.VOLUME_SET, dict[int, str]()
    for record, label in zip(brought.records, brought.labels, strict=False):
        labels.setdefault(record[at], label)
    added: dict[int, list[tuple[bytes, str]]] = {
        number: [(data, labels.get(number, "")) for data in volumes]
        for number, volumes in enumerate(brought.sets, attacks.set_count if linked else SETS)
    }
    for index, hitboxes in own_sets.items():
        added[numbers[index]] = [(attack_volume(box), _hit_label(box)) for box in hitboxes]
    return records, added


def _link_sets(
    out: _Layout, host: Host, records: int, starts: Mapping[int, int], brought: int
) -> None:
    """The host's words to the records and to each set the block holds. A number past its last set
    takes the word behind its table, where its records lay."""
    attacks = host.attacks
    assert attacks is not None  # _attacks refused a host without them
    held = b"".join(attacks.records)
    end = attacks.volumes_va + WORD * attacks.set_count
    if brought and (end != attacks.records_va or WORD * brought > len(held)):
        raise ManifestError(f"{host.label}: no room behind its table of volume sets")
    out.link("attack records", attacks.handle, records, attacks.records_va)
    for number, offset in starts.items():
        word = attacks.volumes_va + WORD * number
        if number in attacks.set_vas:
            old: int | bytes = attacks.set_vas[number]
        else:
            start = word - attacks.records_va
            old = held[start : start + WORD]
        out.link(f"attack set {number}", word, offset, old)


# --- the module ---


def _hex(data: bytes) -> str:
    return " ".join(
        data[offset : offset + WORD].hex().upper() for offset in range(0, len(data), WORD)
    )


def _lua_str(state: str) -> str:
    return '"' + state.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _note(label: str) -> str:
    return f"  -- {' '.join(label.split())}" if label.strip() else ""


def _block_lines(block: Block) -> list[str]:
    tables = ", ".join(f"{name} = {offset}" for name, offset in block.tables.items())
    out = [
        "  block = {",
        f"    size = {block.size},",
        f"    tables = {{ {tables} }},",
        f"    base = {{ {', '.join(map(str, block.base))} }},",
        "    data = {",
    ]
    for start, pieces in block.segments:
        out.append(f"      {{ at = {start},")
        out += [f'        "{_hex(data)}",{_note(label)}' for data, label in pieces]
        out.append("      },")
    return [*out, "    } },"]


def _link_lines(block: Block | None) -> list[str]:
    """`links`, empty for a port without tables: that it is there says the port has no number."""
    out = ["  links = {"]
    for link in block.links if block is not None else ():
        out.append(
            f"    {{ what = {_lua_str(link.what)}, at = 0x{link.address:08X}, to = {link.offset},"
            f' holds = "{_hex(link.holds)}" }},'
        )
    out.append("  },")
    return out


def lua(
    port_manifest: Manifest,
    host: Host | None,
    source: str = "",
    brought: Brought | None = None,
    container: bytes | None = None,
) -> str:
    """The module's text, what `mhfu_port.lua` reads: the brain container of a port with a
    `[brain]`, the `links` of one that stands in for its host and, for one that authors or is
    brought a table, the `block`. With the brain's `container`, its id too: a rebuilt brain
    changes the text, so the running game takes it."""
    source = source or source_of(port_manifest)
    block = None
    if brought is not None or has_tables(port_manifest):
        block = plan(port_manifest, host, source, brought)
    out = [
        f"-- {module_name(port_manifest)}, GENERATED by mhfu-port from {source}",
        f"-- ({len(port_manifest.hurtboxes)} volume(s), {len(port_manifest.hitzones)} grid "
        f"state(s), {len(sets_of(port_manifest))} attack set(s), {len(port_manifest.attacks)} "
        "attack record(s)). Do not edit: rebuild.",
    ]
    if block is not None:
        out += [f"-- {note}" for note in block.notes]
    out += ["return {", f'  id = "{content_id(port_manifest, brought)}",']
    if port_manifest.brain is not None:
        path = inject.port_brain_path(port_manifest.port.name)
        out.append(f"  brain = {_lua_str(path)},")
        if container is not None:
            out.append(f"  brain_id = 0x{Head.parse(container).id:08X},")
    if _linked(port_manifest):
        out += _link_lines(block)
    if block is not None and block.actions_from:
        rows = block.tables["actions"]
        out.append(f"  actions = {{ from = 0x{block.actions_from:08X}, to = {rows} }},")
    if block is not None and block.values:
        out.append("  values = {")
        out += [
            f"    {{ what = {_lua_str(value.what)}, at = 0x{value.address:08X}, "
            f'holds = "{_hex(value.holds)}", wants = "{_hex(value.wants)}" }},'
            for value in block.values
        ]
        out.append("  },")
    if block is not None:
        if block.notes:
            out.append(f"  notes = {{ {', '.join(_lua_str(note) for note in block.notes)} }},")
        out += _block_lines(block)
    return "\n".join([*out, "}", ""])
