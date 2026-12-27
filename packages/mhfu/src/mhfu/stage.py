# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Stages at runtime: the stage overlay's parameter object (exits, spheres, surface table), the
map table in game_sub.ovl, the live tables a quest builds on the heap, and the floor height
under a point.

A stage number is the runtime area_index. The stage FILE (`st<NNN>.pac`, its collision and
meshes) is `mhp_formats.fu.stage`'s; only `Floor` reads part of it, as the loader left it in RAM.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, TypeVar

from . import addresses, files
from .files import Extracted
from .memory import Image, Memory, Unmapped
from .mips import Code, Gpr
from .overlay import Overlay
from .views import View, f32, ptr, ptrs, u8, u16, u16s, u32, u32s, vec3

__all__ = [
    "COLLISION_ENTRY",
    "Exit",
    "FLOOR_CHUNK",
    "FREE_FILE",
    "Floor",
    "HITS_BASE",
    "HITS_GRID_AT",
    "HITS_TAG",
    "LIST_END",
    "LOADED",
    "MAP_ROWS",
    "NO_ENTITY",
    "NO_HP",
    "NO_SLOT",
    "NotLoaded",
    "Registry",
    "SPOT_END_X",
    "STAGE_NAMES",
    "SURFACE_IDS",
    "StageOverlay",
    "StageParams",
    "Triangle",
    "WALL_CHUNK",
    "climb_ids",
    "exit_fault",
    "find_spawns",
    "find_spots",
    "fix_up",
    "flat_walls",
    "map_manager",
    "map_table",
    "maps_of",
    "read_map_table",
    "resident_files",
    "row_name",
    "snapshot",
    "stage_id",
    "stage_name",
    "stage_title",
    "variant_name",
]

R = TypeVar("R", bound=View)

MAP_ROWS = 32
"""Rows in MAP_TABLE; unused rows have no stages."""
SURFACE_IDS = 8
"""A triangle's surface id is 3 bits, so a surface table has at most this many entries."""
CLIMB_CLASS = 0x01
"""The STAGE_PARAMS.WALL_CLASSES bit of a wall the hunter climbs."""
CLIMB_MAX_UP = 0.34
"""A triangle whose normal has |y| under this is near-vertical: a wall that can be climbed."""
NO_SLOT = 0xFFFF
SLOT_LIMIT = 0x40
"""STAGE_PARAMS.SLOTS entries are NO_SLOT or below this; the parameter object's signature."""
RESOURCE_SLOTS = 43
"""Rows of the resident-file table."""
FREE_FILE = 0xFFFF
"""RESOURCE_SLOT.FILE_ID of a free slot."""
LOADED = 0x0002
"""RESOURCE_SLOT.FLAGS bit of a slot whose file is in."""
BUCKET = 500.0
"""Cell size of the spatial buckets that join wall triangles into flat walls."""
CHUNK = 1 << 20
"""Bytes per read when scanning live memory."""


def variant_name(variant: int) -> str:
    """`st046_1a` .. `st046_4d`."""
    files.stage_variant_pac(variant)
    return f"st{files.STAGE_VARIANT:03d}_{variant % 4 + 1}{'abcd'[variant // 4]}"


def _mapped(mem: Memory, address: int, size: int) -> bool:
    try:
        mem.read(address, size)
    except Unmapped:
        return False
    return True


# --- the stage overlay ---


class StageParams(View):
    struct = addresses.STAGE_PARAMS
    surfaces = ptr(addresses.STAGE_PARAMS.SURFACES)
    spheres = ptr(addresses.STAGE_PARAMS.SPHERES)
    slots = u16s(addresses.STAGE_PARAMS.SLOTS)
    exits = ptr(addresses.STAGE_PARAMS.EXITS)
    first_objects = ptr(addresses.STAGE_PARAMS.OBJECTS_A)
    second_objects = ptr(addresses.STAGE_PARAMS.OBJECTS_B)
    env = u8(addresses.STAGE_PARAMS.ENV)
    exit_count = u8(addresses.STAGE_PARAMS.EXIT_COUNT)
    sphere_count = u8(addresses.STAGE_PARAMS.SPHERE_COUNT)
    wall_classes = u32s(addresses.STAGE_PARAMS.WALL_CLASSES)

    def wall_class(self, surface: int) -> int:
        """The class the wall resolver reads for a triangle's surface id: byte 0 of the word at
        4 * surface, past WALL_CLASSES for an id over 2 as the engine reads it."""
        return self.mem.u8(self.base + addresses.STAGE_PARAMS.WALL_CLASSES + 4 * surface)

    def climb_ids(self) -> tuple[int, ...]:
        """The surface ids that climb on this stage (`climb_ids`)."""
        return climb_ids(self.wall_classes)


def climb_ids(wall_classes: Iterable[int]) -> tuple[int, ...]:
    """The surface ids that make a near-vertical triangle (CLIMB_MAX_UP) climbable, whatever its
    material: those whose wall class has CLIMB_CLASS."""
    return tuple(surface for surface, word in enumerate(wall_classes) if word & CLIMB_CLASS)


class Exit(View):
    struct = addresses.STAGE_EXIT
    target = u16(addresses.STAGE_EXIT.TARGET)
    flag = u16(addresses.STAGE_EXIT.FLAG)
    trigger = vec3(addresses.STAGE_EXIT.TRIGGER)
    radius = f32(addresses.STAGE_EXIT.RADIUS)
    height = f32(addresses.STAGE_EXIT.HEIGHT)
    dest = vec3(addresses.STAGE_EXIT.DEST)
    yaw = u16(addresses.STAGE_EXIT.YAW)
    end = vec3(addresses.STAGE_EXIT.END)


class Sphere(View):
    struct = addresses.STAGE_SPHERE
    id = u16(addresses.STAGE_SPHERE.ID)
    position = vec3(addresses.STAGE_SPHERE.POSITION)
    radius = f32(addresses.STAGE_SPHERE.RADIUS)
    tail = u32(addresses.STAGE_SPHERE.TAIL)


def _params_score(mem: Image, address: int) -> int | None:
    """How many NO_SLOT pads the object at `address` has, or None if it is no parameter object."""
    params = StageParams(mem, address)
    try:
        table, slots = params.surfaces, params.slots
    except Unmapped:
        return None
    if table not in mem or any(slot != NO_SLOT and slot >= SLOT_LIMIT for slot in slots):
        return None
    pads = slots.count(NO_SLOT)
    return pads if pads >= 2 else None


@dataclass
class StageOverlay:
    """`stage<NNN>.ovl` as loaded, and its parameter object if it has one."""

    mem: Image
    params: StageParams | None

    @classmethod
    def parse(cls, ovl: Overlay) -> StageOverlay:
        """The parameter object is what a constant getter returns: of those, the object that
        pads the most slot ids with NO_SLOT."""
        mem, code = ovl, Code(ovl, ovl.text)
        returned = (
            code.constant(instruction.vram, Gpr.v0)
            for instruction in code
            if instruction.isReturn()
        )
        best: tuple[int, int] | None = None
        for address in dict.fromkeys(value for value in returned if value is not None):
            score = _params_score(mem, address)
            if score is not None and (best is None or score > best[0]):
                best = (score, address)
        return cls(mem, StageParams(mem, best[1]) if best else None)

    @classmethod
    def read(cls, game: Extracted, stage: int) -> StageOverlay:
        return cls.parse(game.overlay(files.stage_overlay(stage)))

    @property
    def name(self) -> str:
        return self.mem.name

    def exits(self) -> list[Exit]:
        params = self.params
        return _records(Exit, self.mem, params.exits, params.exit_count) if params else []

    def spheres(self) -> list[Sphere]:
        params = self.params
        return _records(Sphere, self.mem, params.spheres, params.sphere_count) if params else []

    def climb_ids(self) -> tuple[int, ...]:
        """The surface ids that climb; none without a parameter object."""
        return self.params.climb_ids() if self.params else ()

    def surface_table(self, count: int | None = None) -> list[int] | None:
        """The raw surface-property masks, or None without a parameter object.

        The length is not stored: by default the table runs to the next thing the parameter
        object points at, at most SURFACE_IDS entries. Mask bits are named in
        `mhp_formats.fu.stage.SURFACE_BITS`.
        """
        params = self.params
        if not params:
            return None
        base = params.surfaces
        if count is None:
            ends = (
                params.base,
                params.spheres,
                params.exits,
                params.first_objects,
                params.second_objects,
                self.mem.end,
            )
            count = min(SURFACE_IDS, (min(end for end in ends if end > base) - base) // 4)
        return [
            self.mem.u32(base + 4 * index)
            for index in range(count)
            if base + 4 * index + 4 <= self.mem.end
        ]


def _records(kind: type[R], mem: Image, base: int, count: int) -> list[R]:
    """`count` records from `base`, cut short where the overlay ends."""
    assert kind.struct
    stride = kind.struct.step
    out = []
    for index in range(count if base else 0):
        if not _mapped(mem, base + index * stride, stride):
            break
        out.append(kind(mem, base + index * stride))
    return out


# --- the map table ---

# Names come only from the game: three maps and the snowy areas are named, everything else is
# `Map N` / `Area stNNN`. On screen a row is a "map" and a stage an "area".
ROW_NAMES: dict[int, str] = {
    0: "Pokke village & town",
    11: "Snowy Mountains (day)",
    21: "Snowy Mountains (night)",
}

STAGE_NAMES: dict[int, str] = {
    139: "Pokke village",
    66: "Pokke village twin",
    98: "Snowy base camp",
    99: "Snowy area 1",
    95: "Snowy area 2",
    94: "Snowy area 3",
    92: "Snowy area 4",
    93: "Snowy area 5",
    100: "Snowy area 6",
    96: "Snowy area 7",
    97: "Snowy area 8",
    6: "Snowy secret area",
    107: "Snowy base camp at night",
    108: "Snowy area 1 at night",
    104: "Snowy area 2 at night",
    103: "Snowy area 3 at night",
    101: "Snowy area 4 at night",
    102: "Snowy area 5 at night",
    109: "Snowy area 6 at night",
    105: "Snowy area 7 at night",
    106: "Snowy area 8 at night",
    15: "Snowy secret area at night",
}


def stage_id(stage: int) -> str:
    return f"st{stage:03d}"


def stage_name(stage: int) -> str:
    """`Pokke village`, or `Area st140` for a stage the game gives no name."""
    return STAGE_NAMES.get(stage, f"Area {stage_id(stage)}")


def stage_title(stage: int) -> str:
    """`Pokke village (st139)`; `Area st140`, its id once, for a stage with no name."""
    name = STAGE_NAMES.get(stage)
    return f"{name} ({stage_id(stage)})" if name else stage_name(stage)


def row_name(row: int) -> str:
    """A row as the map it is: `Snowy Mountains (day)`, or `Map 7`."""
    return ROW_NAMES.get(row, f"Map {row}")


class MapRow(View):
    struct = addresses.MAP_ROW
    count = u32(addresses.MAP_ROW.COUNT)
    stages = ptr(addresses.MAP_ROW.STAGES)


def map_table(mem: Memory) -> list[tuple[int, ...]]:
    """The stages of each map row, entry area first; `mem` covers game_sub.ovl."""
    out = []
    for row_index in range(MAP_ROWS):
        row = MapRow(mem, addresses.MAP_TABLE + row_index * addresses.MAP_ROW.step)
        stage_count = row.count
        try:
            out.append(
                mem.unpack(struct.Struct(f"<{stage_count}H"), row.stages) if stage_count else ()
            )
        except Unmapped:
            out.append(())
    return out


def read_map_table(game: Extracted) -> list[tuple[int, ...]]:
    return map_table(game.overlay(files.GAME_SUB))


def maps_of(table: list[tuple[int, ...]]) -> dict[int, tuple[int, ...]]:
    """The map rows each stage is in; a few stages serve several maps."""
    out: dict[int, list[int]] = {}
    for row, stages in enumerate(table):
        for stage in stages:
            if row not in out.setdefault(stage, []):
                out[stage].append(row)
    return {stage: tuple(rows) for stage, rows in out.items()}


def exit_fault(stage: int, target: int, table: list[tuple[int, ...]]) -> str:
    """Why an exit from `stage` to `target` leads nowhere sensible, or "" for a sound one."""
    if target not in files.STAGES or not target:
        return "no such stage"
    if not any(stage in row and target in row for row in table):
        return "the target shares no map with this stage"
    return ""


# --- live tables: resident files, the map manager, gathering spots, small-monster spawns ---


class ResourceSlot(View):
    struct = addresses.RESOURCE_SLOT
    flags = u16(addresses.RESOURCE_SLOT.FLAGS)
    file_id = u16(addresses.RESOURCE_SLOT.FILE_ID)
    """Engine file id; `files` ids are ENGINE_SKEW lower."""
    data = ptr(addresses.RESOURCE_SLOT.DATA)


def resident_files(mem: Memory) -> dict[int, ResourceSlot]:
    """The loaded files by extracted file id: slots flagged LOADED, with a buffer. A copy, read
    in one go: on a running game every read stops the CPU for some 10 ms."""
    base = mem.u32(addresses.RESOURCE_TABLE)
    if not base:
        return {}
    step = addresses.RESOURCE_SLOT.step
    table = Image(mem.read(base, RESOURCE_SLOTS * step), base)
    out = {}
    for slot_index in range(RESOURCE_SLOTS):
        slot = ResourceSlot(table, base + slot_index * step)
        if slot.file_id != FREE_FILE and slot.data and slot.flags & LOADED:
            out[slot.file_id - files.ENGINE_SKEW] = slot
    return out


class MapManager(View):
    struct = addresses.MAP_MANAGER
    row = u32(addresses.MAP_MANAGER.ROW)
    stage = u16(addresses.MAP_MANAGER.STAGE)


def map_manager(mem: Memory) -> MapManager:
    return MapManager(mem, mem.u32(addresses.MAP_MANAGER_PTR))


class Registry(View):
    slots = ptrs(addresses.ENTITY_REGISTRY)
    """Entity pointers; a spawn's SMALL_SPAWN.ENTITY is its slot minus one."""


USER_RAM = range(addresses.USER_RAM, addresses.USER_RAM_END)
WORLD = (-3000.0, 30000.0)
"""x and z of any map lie inside this."""
SPOT_GROUP = 5
"""Four spots, then a terminator record."""
SPOT_PROBE = 2 * SPOT_GROUP
"""Records that must fit the pattern before a run counts as the spot table."""
SPOT_END_X = -1.0
MAX_SPOT_RADIUS = 3000.0


class GatherSpot(View):
    struct = addresses.GATHER_SPOT
    position = vec3(addresses.GATHER_SPOT.POSITION)
    radius = f32(addresses.GATHER_SPOT.RADIUS)
    id = u16(addresses.GATHER_SPOT.ID)
    uses = u16(addresses.GATHER_SPOT.USES)
    tool = u16(addresses.GATHER_SPOT.TOOL)
    second_uses = u16(addresses.GATHER_SPOT.USES_M)

    @property
    def kind(self) -> str | None:
        """'end', 'unused', 'spot', or None for no spot record."""
        (x, y, z), radius = self.position, self.radius
        if not all(_finite(value) for value in (x, y, z, radius)):
            return None
        if x == SPOT_END_X and radius == 0.0:
            return "end"
        if (x, y, z, radius) == (0.0, 0.0, 0.0, 0.0):
            return "unused"
        if 0.0 < radius <= MAX_SPOT_RADIUS and _in_world(x) and _in_world(z):
            return "spot"
        return None


def _finite(value: float) -> bool:
    return math.isfinite(value) and abs(value) <= 1e30


def _in_world(value: float) -> bool:
    return WORLD[0] < value < WORLD[1]


def snapshot(mem: Memory, region: range = USER_RAM) -> Image:
    """`region` of `mem`, read once in CHUNK-sized pieces."""
    data = bytearray()
    for address in range(region.start, region.stop, CHUNK):
        data += mem.read(address, min(CHUNK, region.stop - address))
    return Image(bytes(data), region.start)


def _spot_fits(spot: GatherSpot, index: int) -> bool:
    kind = spot.kind
    if index % SPOT_GROUP == SPOT_GROUP - 1:
        return kind == "end"
    return kind in ("spot", "unused") and spot.id == index // SPOT_GROUP * 4 + index % SPOT_GROUP


def find_spots(image: Image) -> list[GatherSpot]:
    """The gathering-spot table in `image` (a `snapshot`), terminators left out.

    Anchored on the id sequence 0, 1, 2, 3, end, 4, ...: the table has no static pointer.
    """
    stride = addresses.GATHER_SPOT.step
    end_x = struct.pack("<f", SPOT_END_X)
    position = image.data.find(end_x)
    while position >= 0:
        start = position - (SPOT_GROUP - 1) * stride
        if start >= 0 and start % 4 == 0 and start + SPOT_PROBE * stride < len(image.data):
            base = image.base + start
            if all(
                _spot_fits(GatherSpot(image, base + index * stride), index)
                for index in range(SPOT_PROBE)
            ):
                out, index = [], 0
                while _mapped(image, base + index * stride, stride):
                    spot = GatherSpot(image, base + index * stride)
                    if not _spot_fits(spot, index):
                        break
                    if spot.kind != "end":
                        out.append(spot)
                    index += 1
                return out
        position = image.data.find(end_x, position + 1)
    return []


SPAWN_KIND = 2
SPAWN_MARK = 100
MAX_SPAWN_INDEX = 0x200
MAX_SPAWN_HP = 3000
NO_HP = 0xFFFF
NO_ENTITY = 0xFF
SPAWN_HEIGHT = (-3000.0, 10000.0)


class SmallSpawn(View):
    struct = addresses.SMALL_SPAWN
    seed = u32(addresses.SMALL_SPAWN.SEED)
    position = vec3(addresses.SMALL_SPAWN.POSITION)
    index = u16(addresses.SMALL_SPAWN.INDEX)
    kind = u16(addresses.SMALL_SPAWN.KIND)
    mark = u16(addresses.SMALL_SPAWN.MARK)
    health = u16(addresses.SMALL_SPAWN.HP)
    entity = u16(addresses.SMALL_SPAWN.ENTITY)

    @property
    def here(self) -> bool:
        """The record belongs to the area the hunter is in."""
        return not (self.health == NO_HP and self.entity == NO_ENTITY)

    def valid(self) -> bool:
        x, y, z = self.position
        return (
            self.kind == SPAWN_KIND
            and self.mark == SPAWN_MARK
            and self.index <= MAX_SPAWN_INDEX
            and self.seed != 0
            and all(_finite(value) for value in (x, y, z))
            and abs(x) > 1.0
            and abs(z) > 1.0
            and (self.health == NO_HP or self.health < MAX_SPAWN_HP)
            and _in_world(x)
            and _in_world(z)
            and SPAWN_HEIGHT[0] < y < SPAWN_HEIGHT[1]
        )


def find_spawns(image: Image) -> list[SmallSpawn]:
    """Every small-monster spawn record in `image` (a `snapshot`), by address.

    The table is rebuilt per area, and records of areas left behind linger with `here` false.
    """
    stride, at_kind = addresses.SMALL_SPAWN.step, addresses.SMALL_SPAWN.KIND
    marker = struct.pack("<HH", SPAWN_KIND, SPAWN_MARK)
    out = []
    position = image.data.find(marker)
    while position >= 0:
        start = position - at_kind
        if start >= 0 and start % 4 == 0 and start + stride < len(image.data):
            spawn = SmallSpawn(image, image.base + start)
            if spawn.valid():
                out.append(spawn)
        position = image.data.find(marker, position + 1)
    return out


# --- the walkable floor, read live ---

COLLISION_ENTRY = 5
"""The stage PAC entry holding the collision, a PAC of HITS chunks."""
FLOOR_CHUNK = 1
"""The collision chunk of the walkable floor; chunk 0 holds walls and ceilings."""
WALL_CHUNK = 0
HITS_TAG = b"HITS"
HITS_GRID_AT = 0x28
HITS_BASE = 8
"""In a stage file, a HITS chunk's offsets count from its start + this."""
"""Where a chunk's grid starts; the loader's fixup points the header's grid word here."""
_PAC_ROW = struct.Struct("<II")
_HITS_HEAD = struct.Struct("<4sIIIIIiiII")
"""tag, size, cell x/z, nx/nz, origin x/z, grid, triangles: `docs/formats/stage.md`."""
_TRI = struct.Struct("<I13f")
_U32 = struct.Struct("<I")
LIST_END = 0xFFFFFFFF
LEVEL = 1e-6
"""A triangle whose normal has |y| under this is a wall, with no height to give."""
EDGE = 1e-3
"""Slack, in world units squared, on a triangle's edge in the inside test."""


class NotLoaded(LookupError):
    """The stage's PAC is not resident, or the loader has not fixed up its collision yet."""


class Triangle(NamedTuple):
    """One collision triangle: `dot(normal, v) + plane_offset == 0`; the flags word split as
    `mhp_formats.fu.stage.TriFlags` names it."""

    surface: int
    """Index into the stage overlay's surface table."""
    material: int
    """Footstep/effect class; the shipped climbable walls wear 9 (rock) or 10 (vines)."""
    exclude: int
    """Query mask: a query sharing a bit skips the triangle."""
    first_vertex: tuple[float, float, float]
    second_vertex: tuple[float, float, float]
    third_vertex: tuple[float, float, float]
    normal: tuple[float, float, float]
    plane_offset: float
    address: int

    @property
    def corners(self) -> tuple[tuple[float, float, float], ...]:
        return self.first_vertex, self.second_vertex, self.third_vertex


def flat_walls(triangles: Sequence[Triangle]) -> list[list[int]]:
    """The flat walls `triangles` make, coplanar and touching, each as indices into them."""
    parent = list(range(len(triangles)))

    def root(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    buckets: dict[tuple[int, int], list[int]] = {}
    for index, triangle in enumerate(triangles):
        x_values, _, z_values = zip(*triangle.corners, strict=True)
        for bucket_x in range(int(min(x_values) // BUCKET), int(max(x_values) // BUCKET) + 1):
            for bucket_z in range(int(min(z_values) // BUCKET), int(max(z_values) // BUCKET) + 1):
                buckets.setdefault((bucket_x, bucket_z), []).append(index)
    for members in buckets.values():
        for position, index in enumerate(members):
            for other_index in members[position + 1 :]:
                if root(index) != root(other_index) and _same_wall(
                    triangles[index], triangles[other_index]
                ):
                    parent[root(index)] = root(other_index)
    walls: dict[int, list[int]] = {}
    for index in range(len(triangles)):
        walls.setdefault(root(index), []).append(index)
    return list(walls.values())


def _same_wall(triangle: Triangle, other: Triangle) -> bool:
    """Coplanar (normals within ~10 degrees, the planes within 30 units) and touching."""
    normal, (corner_x, corner_y, corner_z) = triangle.normal, other.first_vertex
    if normal[0] * other.normal[0] + normal[2] * other.normal[2] < 0.985:
        return False
    distance = normal[0] * corner_x + normal[1] * corner_y + normal[2] * corner_z
    if abs(distance + triangle.plane_offset) > 30:
        return False
    return any(
        math.dist(corner, other_corner) < 60
        for corner in triangle.corners
        for other_corner in other.corners
    )


def fix_up(chunk: bytes, address: int) -> bytes:
    """A HITS chunk as the loader leaves it at address `address`: its two header offsets and every
    grid word made addresses (offsets count from the chunk + HITS_BASE), and every list word
    (a triangle index * 56) the triangle's address."""
    out = bytearray(chunk)
    head = list(_HITS_HEAD.unpack_from(out, 0))
    cells_x, cells_z, grid, tris = head[4], head[5], head[8], head[9]
    tris_at = address + HITS_BASE + tris
    head[8], head[9] = address + HITS_BASE + grid, tris_at
    _HITS_HEAD.pack_into(out, 0, *head)
    lists = set()
    for cell in range(cells_x * cells_z):
        pos = HITS_GRID_AT + 4 * cell
        list_offset = _U32.unpack_from(out, pos)[0]
        _U32.pack_into(out, pos, address + HITS_BASE + list_offset)
        lists.add(HITS_BASE + list_offset)
    for cursor in lists:  # once each: cells may share a list
        while (word := _U32.unpack_from(out, cursor)[0]) != LIST_END:
            _U32.pack_into(out, cursor, tris_at + word)
            cursor += 4
    return bytes(out)


class Floor:
    """A stage's walkable floor as the loader left it: the chunk read once, its grid, lists
    and list entries absolute addresses. An address outside the chunk (a collision push's
    added triangles) is read live. `read(..., chunk=WALL_CHUNK)` gives the walls instead."""

    def __init__(self, mem: Memory, chunk: Image, stage: int) -> None:
        _, _, cell_width, cell_depth, cells_x, cells_z, _, _, grid, tris = chunk.unpack(
            _HITS_HEAD, chunk.base
        )
        self.mem, self.chunk, self.stage = mem, chunk, stage
        self.cell, self.grid, self.grid_at = (cell_width, cell_depth), (cells_x, cells_z), grid
        self.tris_at = tris

    @classmethod
    def read(cls, mem: Memory, stage: int, chunk: int = FLOOR_CHUNK) -> Floor:
        slot = resident_files(mem).get(files.stage_pac(stage))
        if slot is None:
            raise NotLoaded(f"st{stage:03d}.pac is not resident")
        coll = slot.data + mem.unpack(_PAC_ROW, slot.data + 4 + 8 * COLLISION_ENTRY)[0]
        what = "floor" if chunk == FLOOR_CHUNK else f"chunk {chunk}"
        if mem.u32(coll) <= chunk:
            raise NotLoaded(f"st{stage:03d} has no {what}")
        chunk_address = coll + mem.unpack(_PAC_ROW, coll + 4 + 8 * chunk)[0]
        tag, size, *_, grid, _ = mem.unpack(_HITS_HEAD, chunk_address)
        if tag != HITS_TAG or grid != chunk_address + HITS_GRID_AT:
            raise NotLoaded(f"st{stage:03d}'s {what} at 0x{chunk_address:08X} is not fixed up")
        return cls(mem, Image(mem.read(chunk_address, size), chunk_address), stage)

    @classmethod
    def from_file(cls, game: Extracted, stage: int, chunk: int = FLOOR_CHUNK) -> Floor:
        """The chunk out of the extracted `st<NNN>.pac`, fixed up as the loader does, at the
        address it has in the file (the stage PAC's own offsets)."""
        pac = game.read(files.stage_pac(stage))
        coll = _PAC_ROW.unpack_from(pac, 4 + 8 * COLLISION_ENTRY)[0]
        if not coll or _U32.unpack_from(pac, coll)[0] <= chunk:
            raise NotLoaded(f"st{stage:03d} has no collision chunk {chunk}")
        chunk_address = coll + _PAC_ROW.unpack_from(pac, coll + 4 + 8 * chunk)[0]
        size = _HITS_HEAD.unpack_from(pac, chunk_address)[1]
        image = Image(
            fix_up(pac[chunk_address : chunk_address + size], chunk_address), chunk_address
        )
        return cls(image, image, stage)

    def triangles(self) -> Iterator[Triangle]:
        """The chunk's own triangle array, in file order; a push's added triangles are not
        in it."""
        for address in range(self.tris_at, self.chunk.end - _TRI.size + 1, _TRI.size):
            (
                flags,
                first_x,
                first_y,
                first_z,
                second_x,
                second_y,
                second_z,
                third_x,
                third_y,
                third_z,
                normal_x,
                normal_y,
                normal_z,
                plane_distance,
            ) = self.chunk.unpack(_TRI, address)
            first_vertex, second_vertex, third_vertex, normal = (
                (first_x, first_y, first_z),
                (second_x, second_y, second_z),
                (third_x, third_y, third_z),
                (normal_x, normal_y, normal_z),
            )
            yield Triangle(
                flags & 0xFF,
                flags >> 8 & 0xFF,
                flags >> 16,
                first_vertex,
                second_vertex,
                third_vertex,
                normal,
                plane_distance,
                address,
            )

    def _unpack(self, fmt: struct.Struct, address: int) -> tuple[Any, ...]:
        source = self.chunk if address in self.chunk else self.mem
        return source.unpack(fmt, address)

    def heights(self, x: float, z: float) -> list[float]:
        """Every floor height under (x, z): the triangles its grid cell lists that hold it."""
        column, row = int(x // self.cell[0]), int(z // self.cell[1])
        cells_x, cells_z = self.grid
        if not (0 <= column < cells_x and 0 <= row < cells_z):
            return []
        address = self._unpack(_U32, self.grid_at + 4 * (column * cells_z + row))[0]
        out = []
        while (tri := self._unpack(_U32, address)[0]) != LIST_END:
            (
                _,
                first_x,
                _,
                first_z,
                second_x,
                _,
                second_z,
                third_x,
                _,
                third_z,
                normal_x,
                normal_y,
                normal_z,
                plane_distance,
            ) = self._unpack(_TRI, tri)
            if abs(normal_y) >= LEVEL and _inside(
                (x, z), (first_x, first_z), (second_x, second_z), (third_x, third_z)
            ):
                out.append(-(normal_x * x + normal_z * z + plane_distance) / normal_y)
            address += 4
        return out

    def height(self, x: float, z: float, near: float | None = None) -> float | None:
        """The floor under (x, z): the highest, or the one nearest height `near`; None for
        none, which is off this stage."""
        heights = self.heights(x, z)
        if not heights:
            return None
        return max(heights) if near is None else min(heights, key=lambda y: abs(y - near))


def _inside(point: tuple[float, float], *corners: tuple[float, float]) -> bool:
    """`point` in the triangle's xz projection, edges included, either winding."""
    (first_x, first_z), (second_x, second_z), (third_x, third_z) = corners
    point_x, point_z = point
    edges = (
        (second_x - first_x) * (point_z - first_z) - (second_z - first_z) * (point_x - first_x),
        (third_x - second_x) * (point_z - second_z) - (third_z - second_z) * (point_x - second_x),
        (first_x - third_x) * (point_z - third_z) - (first_z - third_z) * (point_x - third_x),
    )
    return all(edge >= -EDGE for edge in edges) or all(edge <= EDGE for edge in edges)
