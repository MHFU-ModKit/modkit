# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's hit tables as the game takes them: `plan` turns the manifest and the host species'
data into byte writes, which two routes apply as given: the module the port's build writes
(`lua`, for the framework's `mhfu_port.lua`) and the studio's push through the debugger.

The plan owns where every record goes and what is refused: the hurtboxes over the set the host
species walks, then a sentinel, at most that set's record count; the grid over the species'
state blocks; each hitbox set over the host's set of that index, at most its count, or on over the
sets behind it that nobody uses (`hitbox.covered`); each attack record whole, the host's own bytes
but for the levers the manifest names. Every write carries guards, bytes the game must already
hold (the pointer that leads to the table, the host set's own sentinel) that no write changes:
another or a relocated overlay fails them, and then nothing is written.

A port with a `[brain]` is planned as `brain.own.expanded` leaves it, with the spare attack records
its own moves play.

What the host's tables have no room for (`Brought`) goes in a `Block` of the port's own memory,
which the host's pointers then lead to; only the module can carry one.
"""

from __future__ import annotations

import hashlib
import struct
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from mhfu import addresses, hitzone, inject
from mhfu.em import intel
from mhfu.em.intel import SpeciesIntel
from mhfu.files import GAME_TASK, Extracted, em_label
from mhfu.hitbox import covered, room, spare_sets
from mhfu.writes import Plan, Write

from .layout import ENTRIES, source_of
from .manifest import Hitbox, Hurtbox, Manifest, ManifestError

__all__ = [
    "AttackTables",
    "Block",
    "Brought",
    "Host",
    "attack_volume",
    "check",
    "content_id",
    "has_tables",
    "host",
    "host_in",
    "lua",
    "module_name",
    "plan",
    "sets_of",
    "volume",
]

SHAPE_ID = {"sphere": 0, "capsule": 1}
LEVERS = {
    "power": addresses.ATTACK_RECORD.POWER,
    "element": addresses.ATTACK_RECORD.ELEMENT,
    "volume": addresses.ATTACK_RECORD.VOLUME_SET,
    "kind": addresses.ATTACK_RECORD.KIND,
    "active": addresses.ATTACK_RECORD.UNKNOWN_01,
}
"""The attack record bytes a manifest may set; `active` is the byte the struct leaves unnamed at
+0x01, which counts the frames the node is active (measured)."""
WORD = 4
"""Bytes per group in the module's hex."""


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


def _u32(value: int) -> bytes:
    return struct.pack("<I", value)


@dataclass(frozen=True)
class AttackTables:
    """Where the host overlay keeps its attack data."""

    handle_va: int
    """The overlay's word that holds `records_va`."""
    records_va: int
    records: tuple[bytes, ...]
    """The host's own bytes, by record id."""
    volumes_va: int
    """The set-pointer table, one u32 per set."""
    sets: Mapping[int, tuple[int, int]] = field(default_factory=dict)
    """Set -> (its address, its record count: what fits in place)."""
    spare: frozenset[int] = frozenset()
    """The sets the host's own records leave alone."""

    @property
    def record_count(self) -> int:
        return len(self.records)

    @property
    def set_count(self) -> int:
        return len(self.sets)

    def rooms(self, port_manifest: Manifest) -> dict[int, int]:
        """Set -> how many volumes of `port_manifest` fit there: where its own place is too small,
        over the sets behind it that neither the host nor the port uses."""
        wanted = Counter(hitbox.set for hitbox in port_manifest.hitboxes)
        free = self.spare - {*wanted, *(attack.volume for attack in port_manifest.attacks)}
        runs = {index: covered(self.sets, free, index, wanted[index]) for index in self.sets}
        return {index: room(self.sets, run or (index,)) for index, run in runs.items()}


@dataclass(frozen=True)
class Host:
    """Where the host species keeps its hit data: static addresses from its intel."""

    species: int
    hurtboxes: int | None = None
    """The set the species walks."""
    capacity: int | None = None
    grid_table: int | None = None
    grids: tuple[int, ...] = ()
    attacks: AttackTables | None = None
    actions: tuple[int, tuple[bytes, ...]] | None = None
    """Its action rows (ACTION_ROW) and where they lie."""

    @property
    def row(self) -> int:
        return int(addresses.SPECIES_TABLE + self.species * addresses.SPECIES.stride)

    @property
    def label(self) -> str:
        return f"host {em_label(self.species)}"


@dataclass(frozen=True)
class Brought:
    """Hit data of the donor's in the game's own records, behind or in place of the host's."""

    records: tuple[bytes, ...] = ()
    """Attack records, the first with the id after the host's last."""
    sets: tuple[tuple[bytes, ...], ...] = ()
    """The volumes of each set, the first the one after the host's last."""
    grids: tuple[bytes, ...] = ()
    """A damage grid per hitzone state, in place of the host's."""
    actions: tuple[bytes, ...] = ()
    """Action rows, the first for the entry after the host's last."""


@dataclass(frozen=True)
class Link:
    """A word of the game's that leads to `offset` of a block."""

    what: str
    address: int
    offset: int


@dataclass(frozen=True)
class Block:
    """`data`, whose words at `base` are offsets into it until the block has an address; the `links`
    are made in order, and only while the game holds `guards`."""

    data: bytes
    base: tuple[int, ...]
    links: tuple[Link, ...]
    guards: tuple[tuple[int, bytes], ...]
    actions: tuple[int, int] | None = None
    """The list a monster made before the links has at ENTITY.ACTION_LIST, and the offset of the
    one that replaces it."""


def block(brought: Brought, host: Host) -> Block:
    """`brought` as a block. The host's attack records are copied in front of the new ones, which
    leaves their old place for the pointers of the new sets: the table of sets ends where the
    records begin and is found by address, not by pointer. `ManifestError` where that is not so."""
    data = bytearray()
    base: list[int] = []
    links: list[Link] = []
    guards: list[tuple[int, bytes]] = []

    def put(chunk: bytes) -> int:
        data.extend(chunk)
        return len(data) - len(chunk)

    if brought.records or brought.sets:
        attacks = host.attacks
        if attacks is None:
            raise ManifestError(f"{host.label}: its attack tables are unknown")
        records = [*attacks.records, *brought.records]
        if len(records) > 1 << 8:
            raise ManifestError(f"{len(records)} attack records, an attack id is a byte")
        links.append(Link("attack records", attacks.handle_va, put(b"".join(records))))
        first = attacks.volumes_va + WORD * attacks.set_count
        kept = attacks.records_va + addresses.ATTACK_RECORD.step * (attacks.record_count - 1)
        if first != attacks.records_va or first + WORD * len(brought.sets) > kept:
            raise ManifestError(f"{host.label}: no room behind its table of volume sets")
        for index, volumes in enumerate(brought.sets):
            offset = put(b"".join((*volumes, hitzone.SENTINEL)))
            number = attacks.set_count + index
            links.append(Link(f"attack set {number}", first + WORD * index, offset))
        guards.append((kept, attacks.records[-1]))
        guards.append((attacks.volumes_va, _u32(attacks.sets[0][0])))
    if brought.grids:
        if host.grid_table is None or not host.grids:
            raise ManifestError(f"{host.label}: its damage grids are unknown")
        grids = [put(grid.ljust(-(-len(grid) // WORD) * WORD, b"\0")) for grid in brought.grids]
        table = put(b"".join(map(_u32, grids)))
        base += range(table, table + WORD * len(grids), WORD)
        pointer = host.row + addresses.SPECIES.HITZONE_STATES
        links.append(Link("grid states", pointer, table))
        guards.append((host.grid_table, _u32(host.grids[0])))
    actions = None
    if brought.actions:
        if host.actions is None:
            raise ManifestError(f"{host.label}: its action rows are unknown")
        address, rows = host.actions
        actions = address, put(b"".join((*rows, *brought.actions)))
        pointer = addresses.ACTION_LISTS + WORD * host.species
        links.append(Link("action rows", pointer, actions[1]))
        guards.append((address + addresses.ACTION_ROW.step * (len(rows) - 1), rows[-1]))
    return Block(bytes(data), tuple(base), tuple(links), tuple(guards), actions)


def host(species_intel: SpeciesIntel | None) -> Host | None:
    """What `plan` needs from a species' intel; None without one."""
    if species_intel is None:
        return None
    parts, tables = species_intel.parts, None
    table = species_intel.attacks.primary if species_intel.attacks.present else None
    if table is not None and table.volume_table_va is not None:
        tables = AttackTables(
            table.handle_va,
            table.records_va,
            tuple(record.raw for record in table.attacks),
            table.volume_table_va,
            {found.index: (found.address, found.capacity) for found in table.sets},
            spare_sets(
                species_intel.host_species,
                [record.volume for record in table.attacks],
                len(table.sets),
            ),
        )
    return Host(
        species_intel.host_species,
        parts.active_set_va if parts.present else None,
        parts.capacity if parts.present else None,
        parts.state_table if parts.has_grid else None,
        tuple(state.address for state in parts.states),
        tables,
    )


def host_in(game: Extracted, species: int) -> Host | None:
    """`host` of `species` in the extracted game, with its action rows where their number is known
    (`layout.ENTRIES`)."""
    found = host(SpeciesIntel(intel.hits(intel.Game(game), species)))
    if found is None or species not in ENTRIES:
        return found
    address = game.overlay(GAME_TASK).u32(addresses.ACTION_LISTS + WORD * species)
    step, overlay = addresses.ACTION_ROW.step, game.species_overlay(species)
    rows = tuple(overlay.read(address + step * row, step) for row in range(ENTRIES[species]))
    return replace(found, actions=(address, rows))


def sets_of(port_manifest: Manifest) -> dict[int, list[Hitbox]]:
    """The hitboxes by set, in file order within a set."""
    out: dict[int, list[Hitbox]] = {}
    for hitbox in port_manifest.hitboxes:
        out.setdefault(hitbox.set, []).append(hitbox)
    return dict(sorted(out.items()))


def content_id(port_manifest: Manifest, own: Block | None = None) -> str:
    """Eight hex digits over the tables."""
    digest = hashlib.sha1(b"" if own is None else own.data)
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


def check(port_manifest: Manifest, host: Host | None, source: str = "") -> None:
    """Raises `ManifestError` with why `port_manifest` cannot be written over `host`."""
    source = source or source_of(port_manifest)
    name = f"host {em_label(port_manifest.port.host_species)}"
    if not has_tables(port_manifest):
        raise ManifestError(f"{source} authors no hurtbox, hitzone, hitbox or attack to ship")
    attacks = host.attacks if host is not None else None
    if (port_manifest.hitboxes or port_manifest.attacks) and attacks is None:
        raise ManifestError(
            f"{source} authors hitboxes or attacks but the host's attack table addresses are "
            f"unknown: build the {name} intel so the runtime knows where to write"
        )
    if port_manifest.hurtboxes and (
        host is None or host.hurtboxes is None or host.capacity is None
    ):
        raise ManifestError(
            f"{source} authors hurtboxes but the set {name} walks is unknown: build its intel"
        )
    if port_manifest.hitzones and (host is None or host.grid_table is None or not host.grids):
        raise ManifestError(f"{source} authors a hitzone grid but {name} has none known")
    if attacks is None:
        return
    for hitbox in port_manifest.hitboxes:
        if hitbox.set not in attacks.sets:
            raise ManifestError(
                f"{source}: hitbox set {hitbox.set}, {name} has {attacks.set_count} volume set(s) "
                f"(0..{attacks.set_count - 1})"
            )
    for attack in port_manifest.attacks:
        if not 0 <= attack.id < attacks.record_count:
            raise ManifestError(
                f"{source}: attack id {attack.id}, {name} has {attacks.record_count} record(s)"
            )
        if attack.volume is not None and attack.volume not in attacks.sets:
            raise ManifestError(
                f"{source}: attack id {attack.id} volume {attack.volume}, {name} has "
                f"{attacks.set_count} set(s)"
            )


def _set(
    what: str, address: int, rows: list[tuple[bytes, str]], cap: int, pointer: int, notes: list[str]
) -> Write:
    """A volume set written in place: at most `cap` records, then a sentinel; guarded by the
    pointer that leads to it and the host set's own sentinel, which stays where it is."""
    if len(rows) > cap:
        notes.append(
            f"{what}: {len(rows)} volume(s), the host's set holds {cap}: the rest left out"
        )
    pieces = (*rows[:cap], (hitzone.SENTINEL, "end of set"))
    guards = ((pointer, _u32(address)), (address + cap * hitzone.STRIDE, hitzone.SENTINEL[:2]))
    return Write(what, address, pieces, guards)


def _hit_label(hitbox: Hitbox) -> str:
    return hitbox.label or (
        "node-space" if hitbox.is_node_space else "marker" if hitbox.is_marker else ""
    )


def plan(port_manifest: Manifest, host: Host | None, source: str = "") -> Plan:
    """Every write `port_manifest` makes over `host`, in game order; `ManifestError` when it
    cannot."""
    check(port_manifest, host, source)
    assert host is not None  # check refuses a table without its host
    writes: list[Write] = []
    notes: list[str] = []
    if port_manifest.hurtboxes:
        assert host.hurtboxes is not None and host.capacity is not None
        rows = [
            (volume(hurtbox), hurtbox.label or ("marker" if hurtbox.is_marker else ""))
            for hurtbox in port_manifest.hurtboxes
        ]
        pointer = host.row + addresses.SPECIES.HURTBOX_SET
        writes.append(_set("hurtboxes", host.hurtboxes, rows, host.capacity, pointer, notes))
    if port_manifest.hitzones:
        assert host.grid_table is not None
        count = min(len(port_manifest.hitzones), len(host.grids))
        if len(port_manifest.hitzones) != len(host.grids):
            notes.append(
                f"grid: {len(port_manifest.hitzones)} state(s), {host.label} has "
                f"{len(host.grids)}: {count} written"
            )
        table = ((host.row + addresses.SPECIES.HITZONE_STATES, _u32(host.grid_table)),)
        for state_index, zone in enumerate(port_manifest.hitzones[:count]):
            pieces = tuple(
                (bytes(row), zone.name if row_index == 0 else "")
                for row_index, row in enumerate(zone.rows)
            )
            entry = (host.grid_table + 4 * state_index, _u32(host.grids[state_index]))
            writes.append(
                Write(f"grid state {state_index}", host.grids[state_index], pieces, (*table, entry))
            )
    attacks = host.attacks
    if attacks is not None:
        rooms = attacks.rooms(port_manifest)
        for set_index, vols in sets_of(port_manifest).items():
            address = attacks.sets[set_index][0]
            rows = [(attack_volume(hitbox), _hit_label(hitbox)) for hitbox in vols]
            writes.append(
                _set(
                    f"attack set {set_index}",
                    address,
                    rows,
                    rooms[set_index],
                    attacks.volumes_va + 4 * set_index,
                    notes,
                )
            )
        handle = ((attacks.handle_va, _u32(attacks.records_va)),)
        for attack in port_manifest.attacks:
            record = bytearray(attacks.records[attack.id])
            for lever, off in LEVERS.items():
                if (value := getattr(attack, lever)) is not None:
                    record[off] = value
            address = attacks.records_va + attack.id * addresses.ATTACK_RECORD.step
            piece = ((bytes(record), attack.label),)
            writes.append(Write(f"attack {attack.id}", address, piece, handle))
    return Plan(tuple(writes), tuple(notes))


# --- the module ---


def _hex(data: bytes) -> str:
    return " ".join(
        data[offset : offset + WORD].hex().upper() for offset in range(0, len(data), WORD)
    )


def _lua_str(state: str) -> str:
    return '"' + state.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _note(label: str) -> str:
    return f"  -- {' '.join(label.split())}" if label.strip() else ""


def _block_lines(own: Block) -> list[str]:
    """`own` in the module's table."""
    links = [
        f"      {{ what = {_lua_str(link.what)}, at = 0x{link.address:08X}, to = {link.offset} }},"
        for link in own.links
    ]
    guards = ", ".join(f'{{ 0x{address:08X}, "{_hex(data)}" }}' for address, data in own.guards)
    width = addresses.HIT_VOLUME.step
    actions = own.actions
    rows = [own.data[start : start + width] for start in range(0, len(own.data), width)]
    return [
        "  block = {",
        f"    size = {len(own.data)}, base = {{ {', '.join(map(str, own.base))} }},",
        f"    guard = {{ {guards} }},",
        *([] if actions is None else [f"    actions = {{ 0x{actions[0]:08X}, {actions[1]} }},"]),
        "    links = {",
        *links,
        "    },",
        "    data = {",
        *(f'      "{_hex(row)}",' for row in rows),
        "    } },",
    ]


def lua(
    port_manifest: Manifest, host: Host | None, source: str = "", brought: Brought | None = None
) -> str:
    """The module's text: `plan` as the table `mhfu_port.lua` applies, with no write for a port
    that authors no table, and the `block` of what the donor `brought`. A guard is named once, on
    the first write behind it: the game writes all or nothing, and its Lua memory is small."""
    source = source or source_of(port_manifest)
    planned = plan(port_manifest, host, source) if has_tables(port_manifest) else Plan(())
    own = None
    if brought is not None:
        own_tables = port_manifest.hitzones or port_manifest.hitboxes or port_manifest.attacks
        if host is None or own_tables:
            raise ManifestError(f"{source}: the donor's attacks and damage grids replace its own")
        own = block(brought, host)
    out = [
        f"-- {module_name(port_manifest)}, GENERATED by mhfu-port from {source}",
        f"-- ({len(port_manifest.hurtboxes)} volume(s), {len(port_manifest.hitzones)} grid "
        f"state(s), {len(sets_of(port_manifest))} attack set(s), {len(port_manifest.attacks)} "
        "attack record(s)). Do not edit: rebuild.",
        f"-- Every write is computed from the tables of {em_label(port_manifest.port.host_species)}"
        ": mhfu_port.lua puts each",
        "-- `data` at `at` once every `guard` reads back as given, and writes nothing while one",
        "-- does not (another overlay, or a relocated one).",
        *(f"-- {note}" for note in planned.notes),
        "return {",
        f"  species = {port_manifest.port.host_species},",
        f'  id = "{content_id(port_manifest, own)}",',
    ]
    if planned.notes:
        out.append(f"  notes = {{ {', '.join(_lua_str(note) for note in planned.notes)} }},")
    if own is not None:
        out += _block_lines(own)
    out.append("  writes = {")
    named: set[tuple[int, bytes]] = set()
    for write in planned.writes:
        guards = [guard for guard in write.guards if guard not in named]
        named.update(guards)
        guard = ", ".join(f'{{ 0x{address:08X}, "{_hex(data)}" }}' for address, data in guards)
        out.append(
            f"    {{ what = {_lua_str(write.what)}, at = 0x{write.address:08X},"
            + (f" guard = {{ {guard} }}," if guards else "")
        )
        out.append("      data = {")
        out += [f'        "{_hex(data)}",{_note(label)}' for data, label in write.pieces]
        out.append("      } },")
    return "\n".join([*out, "  },", "}", ""])
