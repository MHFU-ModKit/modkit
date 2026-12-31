# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a big monster can be hit, and for how much: the part system.

Two tables joined by one number. The species overlay (`emNN.ovl`) holds sets of HIT_VOLUME
spheres and capsules on bones, each with a damage `part` and a `hitzone_row`; game_task.ovl's
species row points at the set the species walks and at its hitzone grids, seven rows of ten
damage-type percentages, one grid per ENTITY.HITZONE_STATE. A hit resolves sphere -> row ->
column for the damage type; separately sphere -> part -> ENTITY.PENDING_DAMAGE[part].

Read through a `Space` of game_task.ovl and the em overlay (`space`), or the live game.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import addresses, files
from .files import Extracted
from .memory import Image, Memory, Space, Unmapped
from .overlay import Overlay
from .structs import Species
from .views import View, f32, u8s, u16, u32, vec3

__all__ = [
    "CAPSULE",
    "COLUMNS",
    "COLUMN_PROVENANCE",
    "ELEMENT_BITS",
    "GRID_COLS",
    "GRID_ROWS",
    "HURTBOX",
    "HitVolume",
    "HitzoneGrid",
    "Hitzones",
    "MARKER_BONES",
    "MAX_ROW",
    "MAX_WALK",
    "PART_MASK",
    "SENTINEL",
    "SENTINEL_BONE",
    "SPHERE",
    "STRIDE",
    "UNKNOWN",
    "VOLUME",
    "VolumeSet",
    "all_hitzones",
    "find_sets",
    "own_set",
    "owner",
    "pack",
    "space",
    "species_hitzones",
    "species_sets",
    "walk_set",
    "within_bounds",
]

SPECIES_IDS = range(0x100)

SENTINEL_BONE = 0xFFFF
"""Ends a set: the engine walks records until this bone."""
MARKER_BONES = (0x7D, 0x7E, 0x7F)
"""Bones that are coordinate spaces, not joints: a joiner, the node's own capsule, the node's
own sphere (see `hitbox`)."""
SPHERE, CAPSULE = 0, 1
MAX_BONE = 0x7F
MAX_ROW = 6
MAX_PART = 7
PART_MASK = 7
"""The damage deposit uses `part & PART_MASK`."""
MAX_RADIUS = 1000.0
MAX_OFFSET = 4000.0
MIN_SET = 3
"""Shorter runs are more likely float arrays that happen to validate."""
MAX_WALK = 512
"""A walk longer than this ran off the set."""

HURTBOX, VOLUME, UNKNOWN = "hurtbox", "volume", "unknown"
"""What a structurally found set is: parts and rows (a hurtbox), neither (an attack volume,
see `hitbox`), or nothing a hit could use."""

GRID_ROWS, GRID_COLS = 7, 10
MAX_STATES = 8
"""A walk bound for the grid pointer table; the game uses at most three."""

COLUMNS = ("raw", "cut", "impact", "shot", "fire", "water", "dragon", "thunder", "ice", "ko")
COLUMN_PROVENANCE = {
    "raw": "unnamed: the damage path reads no column 0",
    "cut": "read by the damage path, scaled by the weapon's cut share",
    "impact": "read by the damage path, scaled by the blunt share; the larger product wins",
    "shot": "read by the damage path",
    "fire": "inferred from the element bit; the native Tigrex's lowest element",
    "water": "inferred from the element bit alone",
    "dragon": "inferred from the element bit alone",
    "thunder": "inferred from the element bit; the native Tigrex's highest element",
    "ice": "inferred from the element bit alone",
    "ko": "inferred: nonzero on about one row per grid, scaled by the node's stun value",
}
ELEMENT_BITS = {"fire": 0x10, "water": 0x20, "dragon": 0x80, "thunder": 0x40, "ice": 0x100}
"""Element column -> the attack node's element-mask bit that gates it; not in bit order."""


class HitVolume(View):
    """One sphere at `offset`, or capsule from `offset` to `far`, bone-relative."""

    struct = addresses.HIT_VOLUME
    bone = u16(addresses.HIT_VOLUME.BONE)
    shape = u16(addresses.HIT_VOLUME.SHAPE)
    row = u16(addresses.HIT_VOLUME.HITZONE_ROW)
    part = u16(addresses.HIT_VOLUME.PART)
    flags = u32(addresses.HIT_VOLUME.FLAGS)
    radius = f32(addresses.HIT_VOLUME.RADIUS)
    offset = vec3(addresses.HIT_VOLUME.OFFSET_A)
    far = vec3(addresses.HIT_VOLUME.OFFSET_B)

    @property
    def capsule(self) -> bool:
        return self.shape == CAPSULE

    @property
    def raw(self) -> bytes:
        return self.mem.read(self.base, addresses.HIT_VOLUME.step)


STRIDE: int = addresses.HIT_VOLUME.step
SENTINEL = bytes([0xFF] * 8) + bytes(STRIDE - 8)
"""The record that ends a set as the writers put it: every u16 0xFFFF, the rest zero."""


def pack(
    bone: int,
    shape: int,
    row: int,
    part: int,
    flags: int,
    radius: float,
    offset: tuple[float, float, float],
    far: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> bytes:
    """One record's bytes."""
    volume = HitVolume(Image(bytes(STRIDE), 0))
    volume.bone, volume.shape, volume.row, volume.part, volume.flags = bone, shape, row, part, flags
    volume.radius, volume.offset, volume.far = radius, offset, far
    return volume.raw


@dataclass
class VolumeSet:
    """HIT_VOLUME records from `address` up to (not including) the sentinel."""

    address: int
    volumes: list[HitVolume] = field(default_factory=list)
    kind: str = HURTBOX

    @property
    def parts(self) -> list[int]:
        return sorted({volume.part & PART_MASK for volume in self.volumes})

    @property
    def rows(self) -> list[int]:
        return sorted({volume.row for volume in self.volumes})

    @property
    def bones(self) -> list[int]:
        return sorted({volume.bone for volume in self.volumes})

    @property
    def rigged(self) -> bool:
        """Some record sits on a real joint rather than a marker bone."""
        return any(volume.bone not in MARKER_BONES for volume in self.volumes)


def sentinel(mem: Memory, address: int) -> bool:
    return mem.u16(address + addresses.HIT_VOLUME.BONE) == SENTINEL_BONE


def within_bounds(volume: HitVolume, max_shape: int, max_radius: float) -> bool:
    """A record's values fit a hit volume: shape up to `max_shape`, radius under `max_radius`."""
    if (
        volume.bone > MAX_BONE
        or volume.shape > max_shape
        or volume.row > MAX_ROW
        or volume.part > MAX_PART
    ):
        return False
    return 0.0 <= volume.radius < max_radius and all(
        abs(coordinate) <= MAX_OFFSET for coordinate in (*volume.offset, *volume.far)
    )


def _plausible(volume: HitVolume) -> bool:
    """A record, or a sentinel, as far as its values go."""
    if (volume.bone, volume.shape, volume.row, volume.part) == (SENTINEL_BONE,) * 4:
        return True
    return within_bounds(volume, CAPSULE, MAX_RADIUS)


def _member(ovl: Overlay, address: int) -> bool:
    if address < ovl.base or address + STRIDE > ovl.end:
        return False
    return _plausible(HitVolume(ovl, address)) and any(ovl.read(address, STRIDE))


def find_sets(ovl: Overlay) -> list[VolumeSet]:
    """Every set in the overlay's data section, found by shape.

    Nothing in the overlay points at its sets, so: take every maximal run of plausible records
    at every 4-byte phase, keep the longest where runs overlap, cut them at the sentinels.
    `own_set` follows the species row instead and is the authority.
    """
    data = range(ovl.initialised.start, min(ovl.initialised.stop, ovl.end))
    runs = []
    for address in range(data.start, data.stop - STRIDE, 4):
        if not _member(ovl, address) or _member(ovl, address - STRIDE):
            continue
        run_length = 0
        while _member(ovl, address + run_length * STRIDE):
            run_length += 1
        if run_length >= MIN_SET:
            runs.append((address, run_length))
    taken: list[tuple[int, int]] = []
    for start, run_length in sorted(runs, key=lambda run: (-run[1], run[0])):
        end = start + run_length * STRIDE
        if not any(start < taken_end and taken_start < end for taken_start, taken_end in taken):
            taken.append((start, end))
    sets: list[VolumeSet] = []
    for start, end in sorted(taken):
        base, cur = start, list[HitVolume]()
        for address in range(start, end, STRIDE):
            if sentinel(ovl, address):
                _emit(sets, base, cur)
                base, cur = address + STRIDE, []
            else:
                cur.append(HitVolume(ovl, address))
        _emit(sets, base, cur)
    return sets


def _emit(sets: list[VolumeSet], address: int, volumes: list[HitVolume]) -> None:
    if len(volumes) >= MIN_SET and any(volume.radius > 0.0 for volume in volumes):
        sets.append(VolumeSet(address, volumes, _classify(volumes)))


def _classify(volumes: list[HitVolume]) -> str:
    if len({volume.bone for volume in volumes}) < 2:
        return UNKNOWN
    if (
        len({volume.part & PART_MASK for volume in volumes}) > 1
        or len({volume.row for volume in volumes}) > 1
    ):
        return HURTBOX
    if all(
        volume.part == 0 and volume.row == 0 and volume.offset == (0.0, 0.0, 0.0)
        for volume in volumes
    ):
        return VOLUME
    return UNKNOWN


def walk_set(mem: Memory, address: int, limit: int = MAX_WALK) -> VolumeSet | None:
    """The set at `address`, read as the engine does: records up to the sentinel, no checks.
    None if it leaves `mem` or finds no sentinel within `limit` records."""
    volumes: list[HitVolume] = []
    try:
        for volume_index in range(limit):
            volume_address = address + volume_index * STRIDE
            mem.read(volume_address, STRIDE)
            if sentinel(mem, volume_address):
                return VolumeSet(address, volumes)
            volumes.append(HitVolume(mem, volume_address))
    except Unmapped:
        pass
    return None


# --- through the species row ---


def space(game: Extracted, species: int) -> Space:
    """game_task.ovl and the overlay of species `species`, as the game has them in one quest."""
    return Space([game.overlay(files.GAME_TASK), game.species_overlay(species)])


def _data(ovl: Overlay) -> range:
    return range(ovl.initialised.start, min(ovl.initialised.stop, ovl.end))


def own_set(mem: Memory, ovl: Overlay, species: int) -> VolumeSet | None:
    """The set species `species` walks, from its row's pointer; None unless it points into `ovl`'s
    data. Its record count is the capacity for an in-place replacement."""
    try:
        address = Species.for_species(mem, species).hurtbox_set
    except Unmapped:
        return None
    return walk_set(mem, address) if address in _data(ovl) else None


def species_sets(mem: Memory, ovl: Overlay) -> dict[int, int]:
    """`{set_va: species}` for every species whose row points into `ovl`; one overlay can serve
    several species ids (em75: 75, 76, 81 and 88)."""
    out: dict[int, int] = {}
    for species in SPECIES_IDS:
        try:
            address = Species.for_species(mem, species).hurtbox_set
        except Unmapped:
            continue
        if address in _data(ovl):
            out.setdefault(address, species)
    return out


class HitzoneGrid(View):
    struct = addresses.HITZONE_GRID
    percent = u8s(addresses.HITZONE_GRID.PERCENT)
    pad = u8s(addresses.HITZONE_GRID.PAD)

    @property
    def rows(self) -> list[tuple[int, ...]]:
        percents = self.percent
        return [percents[row * GRID_COLS : (row + 1) * GRID_COLS] for row in range(GRID_ROWS)]


@dataclass
class Hitzones:
    """A species' grids, one per hitzone state."""

    species: int
    row: int
    states_va: int
    states: list[HitzoneGrid]


def species_hitzones(mem: Memory, species: int) -> Hitzones | None:
    """Species `species`'s grids, or None without them. The state count is not stored: the game's
    pointer table follows the last grid, so its grids are the contiguous run before it; a port
    block's table lies before them."""
    row = Species.for_species(mem, species)
    grid = addresses.HITZONE_GRID.step
    try:
        mem.read(row.base, addresses.SPECIES.stride)
        table = row.hitzone_states
        mem.read(table, 4)
    except Unmapped:
        return None
    grids: list[int] = []
    states, follows = MAX_STATES, False
    try:
        behind = (mem.u32(table) - table) // 4
    except Unmapped:
        return None
    if 0 < behind <= MAX_STATES:
        states, follows = behind, True
    for state in range(states):
        try:
            address = mem.u32(table + 4 * state)
            mem.read(address, grid)
        except Unmapped:
            break
        if address % 4 or (address >= table and not follows):
            break
        grids.append(address)
    if not grids or grids != [grids[0] + index * grid for index in range(len(grids))]:
        return None
    return Hitzones(species, row.base, table, [HitzoneGrid(mem, address) for address in grids])


def all_hitzones(mem: Memory) -> dict[int, Hitzones]:
    out = {}
    for species in SPECIES_IDS:
        hitzones = species_hitzones(mem, species)
        if hitzones is not None:
            out[species] = hitzones
    return out


def owner(game: Extracted, species: int) -> int:
    """The em overlay species whose data holds species `species`'s set (Tigrex 76 -> 75)."""
    task = game.overlay(files.GAME_TASK)
    for overlay_species in files.EM_SPECIES:
        ovl = game.species_overlay(overlay_species)
        if own_set(Space([task, ovl]), ovl, species) is not None:
            return overlay_species
    raise ValueError(f"no big-monster overlay holds species {species}'s hit volumes")
