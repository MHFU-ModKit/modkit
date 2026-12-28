# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a big monster hits you: the attack tables, the mirror image of `hitzone`.

An action handler spawns an attack by id; the species overlay then calls
ATTACK_TABLE_SETTER(node, entity, id, handle), which copies ATTACK_RECORD[id] from the table
`handle` points at into the ATTACK_NODE, and right after the call stores
volume_table[record.VOLUME_SET] at ATTACK_NODE.VOLUME_SET. Each frame the engine walks that
HIT_VOLUME set against the hunter. Both tables are found from that call, per overlay.

The volume records are hitzone's HIT_VOLUME; the bone doubles as a coordinate space: 0x7D is a
joiner, 0x7E a capsule between the node's own two points, 0x7F a sphere at the node's own
position, which is how a projectile carries a hitbox.
"""

from __future__ import annotations

from collections.abc import Container, Mapping, Sequence
from dataclasses import dataclass, field

from rabbitizer import InstrId

from . import addresses
from .hitzone import SENTINEL_BONE, STRIDE, HitVolume, VolumeSet, within_bounds
from .memory import Memory, Unmapped
from .mips import Code, Gpr
from .overlay import Overlay
from .views import View, u8, u16, u32

__all__ = [
    "Attack",
    "AttackTable",
    "ID_OFFSETS",
    "RECORD",
    "covered",
    "id_offset",
    "own_ids",
    "primary_table",
    "room",
    "setter_calls",
    "spare_sets",
    "tables",
]

RECORD: int = addresses.ATTACK_RECORD.step
MAX_SET = 64
"""A longer walk ran off its set."""
MAX_RADIUS = 4000.0
MAX_SHAPE = 1
MIN_TABLE = 4
"""The structural volume-table search wants at least this many set pointers."""
STORE_AFTER = 16
"""Instructions after the setter call within which the volume set is stored."""

ID_OFFSETS: dict[int, dict[int, int]] = {75: {75: 0, 76: 33, 88: 70}}
"""{overlay species: {entity species: offset}}: em75's initialiser adds the offset to the
handler's attack id, one table serving three species. Other overlays are unread."""


def id_offset(overlay_species: int, entity_species: int) -> int | None:
    """Record index = handler id + this; 0 for the overlay's own species, None if unknown."""
    if entity_species == overlay_species:
        return 0
    return ID_OFFSETS.get(overlay_species, {}).get(entity_species)


def own_ids(species: int, count: int) -> range:
    """The ids of `species` in a table of `count` records: up to where another species' start."""
    starts = [offset for offset in ID_OFFSETS.get(species, {}).values() if offset > 0]
    return range(min([*starts, count]))


def spare_sets(species: int, asked: Sequence[int], sets: int) -> frozenset[int]:
    """The volume sets of a table of `sets` that no record of `species` walks; `asked` is each
    record's set."""
    own = {asked[index] for index in own_ids(species, len(asked))}
    return frozenset(range(sets)) - own


def covered(
    places: Mapping[int, tuple[int, int]], free: Container[int], first: int, count: int
) -> tuple[int, ...]:
    """The sets `count` records written at set `first` lie over: `first`, then the `free` ones that
    follow it in memory, each behind the sentinel of the one before; empty where they do not reach.
    `places` has a set's address and its own record count."""
    by_address = {address: index for index, (address, _) in places.items()}
    out = [first]
    while room(places, out) < count:
        address, size = places[out[-1]]
        after = by_address.get(address + (size + 1) * STRIDE)
        if after is None or after not in free:
            return ()
        out.append(after)
    return tuple(out)


def room(places: Mapping[int, tuple[int, int]], sets: Sequence[int]) -> int:
    """How many records fit over adjacent `sets`, one place left for the sentinel."""
    return sum(places[index][1] + 1 for index in sets) - 1


class Attack(View):
    """One ATTACK_RECORD, the `index`th of its table."""

    struct = addresses.ATTACK_RECORD
    lead = u8(addresses.ATTACK_RECORD.LEAD)
    unknown_01 = u8(addresses.ATTACK_RECORD.UNKNOWN_01)
    power = u8(addresses.ATTACK_RECORD.POWER)
    kind = u8(addresses.ATTACK_RECORD.KIND)
    family = u8(addresses.ATTACK_RECORD.FAMILY)
    angle = u8(addresses.ATTACK_RECORD.ANGLE)
    tag = u8(addresses.ATTACK_RECORD.TAG)
    element = u8(addresses.ATTACK_RECORD.ELEMENT)
    volume_set = u8(addresses.ATTACK_RECORD.VOLUME_SET)
    half_0c = u16(addresses.ATTACK_RECORD.HALF_0C)
    value_14 = u32(addresses.ATTACK_RECORD.VALUE_14)

    def __init__(self, mem: Memory, base: int, index: int) -> None:
        super().__init__(mem, base)
        self.index = index

    @property
    def raw(self) -> bytes:
        return self.mem.read(self.base, RECORD)


@dataclass
class AttackTable:
    """The attack records one setter call passes, and the volume sets they index."""

    handle: int
    records: int
    volume_table: int | None
    attacks: list[Attack] = field(default_factory=list)
    volumes: list[VolumeSet] = field(default_factory=list)

    def volume_for(self, attack_id: int) -> VolumeSet | None:
        """The set that attack's node points at."""
        if not 0 <= attack_id < len(self.attacks):
            return None
        set_index = self.attacks[attack_id].volume_set
        return self.volumes[set_index] if set_index < len(self.volumes) else None

    @property
    def rigged(self) -> bool:
        return any(volume.rigged for volume in self.volumes)


def primary_table(tables: list[AttackTable]) -> AttackTable | None:
    """The overlay's moveset: the table with the most records (em75's first holds 107 against
    1, 5, 1 and 4; em54's extras are movesets too, so "the first" would be wrong)."""
    return max(tables, key=lambda table: (len(table.attacks), -table.records), default=None)


# --- the tables ---


def _mapped(volume: HitVolume) -> bool:
    try:
        return len(volume.raw) == STRIDE
    except Unmapped:
        return False


def _attack_volume(volume: HitVolume) -> bool:
    """A record an attack volume could be made of. Marker records carry shape 1 and row 1, so
    row and part are not required to be 0."""
    if not any(volume.raw):
        return False
    return within_bounds(volume, MAX_SHAPE, MAX_RADIUS)


def walk_set(ovl: Overlay, address: int) -> VolumeSet | None:
    """The set at `address`, read as the engine walks it; None where that is not a set, which makes
    this a test of a candidate pointer."""
    if address not in ovl.initialised:
        return None
    volumes: list[HitVolume] = []
    for volume_index in range(MAX_SET + 1):
        volume = HitVolume(ovl, address + volume_index * STRIDE)
        if not _mapped(volume):
            return None
        if volume.bone == SENTINEL_BONE:
            return VolumeSet(address, volumes) if volumes else None
        if not _attack_volume(volume):
            return None
        volumes.append(volume)
    return None


def volume_table(ovl: Overlay, address: int) -> list[VolumeSet]:
    """The set pointers from `address` on, up to the first that is not one."""
    out = []
    data = ovl.initialised
    while address in data and address + 3 in data:
        volume_set = walk_set(ovl, ovl.u32(address))
        if volume_set is None:
            break
        out.append(volume_set)
        address += 4
    return out


def find_volume_table(ovl: Overlay) -> int | None:
    """The longest run of set pointers in the data section: the fallback where the code
    does not give the table."""
    data = ovl.initialised
    best: tuple[int, int] | None = None
    start, run_length = None, 0
    for address in range(data.start, data.stop - 4, 4):
        if address + 3 in data and walk_set(ovl, ovl.u32(address)) is not None:
            if start is None:
                start, run_length = address, 0
            run_length += 1
            continue
        if start is not None and (best is None or run_length > best[1]):
            best = (start, run_length)
        start, run_length = None, 0
    if start is not None and (best is None or run_length > best[1]):
        best = (start, run_length)
    return best[0] if best and best[1] >= MIN_TABLE else None


def setter_calls(ovl: Overlay, code: Code | None = None) -> list[int]:
    """The overlay's calls to ATTACK_TABLE_SETTER."""
    code = code or Code(ovl, ovl.text)
    return [
        call.site
        for call in code.calls
        if call.target == addresses.ATTACK_TABLE_SETTER and call.link
    ]


def _volume_table_va(ovl: Overlay, code: Code, call: int) -> int | None:
    """The table whose entry the overlay stores at ATTACK_NODE.VOLUME_SET after `call`."""
    for ins in code.span(range(call + 4, call + 4 * STORE_AFTER)):
        if (
            ins.uniqueId == InstrId.cpu_sw
            and ins.getProcessedImmediate() == addresses.ATTACK_NODE.VOLUME_SET
        ):
            load = code.source(ins.vram, ins.rt)
            table = code.table(load.vram) if load is not None and load.doesLoad() else None
            return table if table in ovl.initialised else None
    return None


def _plausible_attack(ovl: Overlay, address: int, volume_count: int) -> bool:
    try:
        rec = Attack(ovl, address, 0)
        raw = rec.raw
    except Unmapped:
        return False
    return not any(raw) or (rec.volume_set < max(volume_count, 1) and rec.lead == 0)


def read_attacks(
    ovl: Overlay, records: int, volume_count: int, stop: int | None = None
) -> list[Attack]:
    """The records from `records`, up to the first that is not one, or `stop`."""
    out = []
    data = ovl.initialised
    for record_index in range(len(data)):
        address = records + record_index * RECORD
        if (stop is not None and address >= stop) or address not in data:
            break
        if not _plausible_attack(ovl, address, volume_count):
            break
        out.append(Attack(ovl, address, record_index))
    return out


def tables(ovl: Overlay) -> list[AttackTable]:
    """Every attack table the overlay passes to ATTACK_TABLE_SETTER, in call order; em1 and
    em33 never call it."""
    data = ovl.initialised
    code = Code(ovl, ovl.text)
    handles: dict[int, int | None] = {}
    for call in setter_calls(ovl, code):
        handle = code.constant(call, Gpr.a3)
        if handle is not None and handle in data and handle not in handles:
            handles[handle] = _volume_table_va(ovl, code, call)
    starts = sorted({ovl.u32(handle) for handle in handles if ovl.u32(handle) in data})
    fallback: list[int | None] = []
    out = []
    for handle, table_address in handles.items():
        records = ovl.u32(handle)
        if records not in data:
            continue
        if table_address is None:
            if not fallback:
                fallback.append(find_volume_table(ovl))
            table_address = fallback[0]
        volumes = volume_table(ovl, table_address) if table_address else []
        stop = next((start for start in starts if start > records), None)
        attacks = read_attacks(ovl, records, len(volumes), stop)
        out.append(AttackTable(handle, records, table_address, attacks, volumes))
    return out
