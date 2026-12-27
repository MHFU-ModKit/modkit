# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""One stage as a render-agnostic scene: decode only, the writers live in `stage/`.

Vertex colour is the whole of the lighting (stages carry no normals). Objects below the
vertex group are connected components welded by position: surface patches, not authored
objects. Mesh and collision share one world frame; the hunter stands 140 above his floor.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import numpy.typing as npt
from mhfu import stage as mhfu_stage
from mhfu.files import Extracted
from mhfu.stage import CLIMB_MAX_UP, climb_ids, stage_name, stage_title
from mhp_formats import Vec3
from mhp_formats.fu.stage import Hits, Tri
from mhp_formats.pmo import Block, Budget, Material, Pmo
from mhp_formats.psp.ge import Opcode, triangles
from mhp_formats.tmh import TextureImage, Tmh

from mhfu_map_edit.collision import Plan
from mhfu_map_edit.file import MESHES, TEXTURES, StageFile
from mhfu_map_edit.textures import UNTEXTURED

__all__ = [
    "Array",
    "CLASSES",
    "CLASS_NAMES",
    "CLIMB",
    "CLIMB_SLOPE",
    "CollisionChunk",
    "ExitRecord",
    "FLOOR",
    "Key",
    "MapScene",
    "MeshGroup",
    "Point",
    "SINK",
    "SceneError",
    "Sphere",
    "TURN",
    "WADE",
    "WALL",
    "build",
    "faces",
    "group_name",
    "open_stage",
    "weld_components",
]

Array = npt.NDArray[Any]
Point = Sequence[float] | Array
"""A position: three numbers, or an array of them."""
Key = tuple[int, int]
"""(sub, group)."""

STANDING_HEIGHT = 140.0
"""The hunter's position sits this far above the floor he stands on."""
CLIMB_SLOPE = math.degrees(math.acos(CLIMB_MAX_UP))
"""How steep a wall has to be to be climbed, in degrees."""
BACKDROP_MARGIN = 5000.0
"""A group reaching this far past the floor's box is backdrop: dimmed, never framed."""
SURF_SINK = 0x20
SURF_WADE = 0x80
TURN = 0x10000
"""An exit's yaw: a full turn."""

FLOOR, WALL, CLIMB, SINK, WADE = "floor", "wall", "climb", "sink", "wade"
CLASSES = (FLOOR, WALL, CLIMB, SINK, WADE)
#: a class as the panels name it
CLASS_NAMES = {FLOOR: "floor", WALL: "wall", CLIMB: "climbable", SINK: "sinking", WADE: "wading"}


class SceneError(RuntimeError):
    """The stage cannot be made into a scene at all."""


def group_name(key: Key) -> str:
    """`group 8`; one of the props model (sub 2) is `group 8 (second model)`."""
    sub, group = key
    return f"group {group}" + (" (second model)" if sub else "")


@dataclass
class MeshGroup:
    """One vertex group of the terrain (sub 0) or the props (sub 2): the unit that carries a
    material and the unit a `pack` budget is counted in."""

    sub: int
    vg_rec: int
    """The group index every op names."""
    block: Block
    material: int | None
    """Index into the PMO's materials; None when the remap points past the table."""
    texture: int | None
    """Bank slot; None for untextured (`untextured`) or unresolved."""
    untextured: bool
    positions: Array
    """(v, 3) float32, world space."""
    triangles: Array
    """(f, 3) int32, degenerate ones left out."""
    uvs: Array | None
    colours: Array | None
    """(v, 4) uint8: the lighting."""
    backdrop: bool
    components: Array = field(default_factory=lambda: np.zeros(0, np.int32))
    """Welded component per vertex."""
    component_count: int = 0
    prims: list[tuple[int, int]] = field(default_factory=list)
    """(type, index count) per primitive."""
    prim_of_face: Array = field(default_factory=lambda: np.zeros(0, np.int32))

    @property
    def vertex_count(self) -> int:
        return len(self.positions)

    @property
    def face_count(self) -> int:
        return len(self.triangles)

    @property
    def key(self) -> Key:
        return (self.sub, self.vg_rec)

    @property
    def label(self) -> str:
        return group_name(self.key)

    @property
    def budget(self) -> Budget:
        """What `pack` can fit into every primitive of the group."""
        return self.block.budget() if self.prims else Budget(0, 0, 0, 0)

    def bounds(self) -> tuple[Array, Array]:
        if not len(self.positions):
            z = np.zeros(3, np.float32)
            return z, z
        return self.positions.min(0), self.positions.max(0)

    def component_vertices(self, cid: int) -> Array:
        return np.nonzero(self.components == cid)[0]

    def component_faces(self, cid: int) -> Array:
        if not len(self.triangles):
            return np.zeros(0, np.int64)
        return np.nonzero((self.components[self.triangles] == cid).all(1))[0]

    def prims_of_vertices(self, ids: Array) -> Array:
        """Primitives whose every drawn face lies inside `ids`."""
        if not len(self.triangles) or not len(ids):
            return np.zeros(0, np.int64)
        inside = np.asarray(np.isin(self.triangles, ids).all(1))
        prim_of_face = self.prim_of_face
        out = [
            int(prim)
            for prim in np.unique(prim_of_face[inside])
            if inside[prim_of_face == prim].all()
        ]
        return np.array(out, np.int64)

    def prim_faces(self, prims: Iterable[int]) -> Array:
        """The faces those primitives draw now."""
        if not len(self.prim_of_face):
            return np.zeros(0, np.int64)
        return np.nonzero(np.isin(self.prim_of_face, np.asarray(list(prims), np.int64)))[0]

    def free_prims(self) -> Array:
        """Primitives that draw nothing (cleared, or degenerate as shipped)."""
        drawn = np.unique(self.prim_of_face)
        big = np.array(
            [prim for prim, (_, tri_count) in enumerate(self.prims) if tri_count >= 3], np.int64
        )
        return np.setdiff1d(big, drawn)

    def prim_capacity(self, prims: Iterable[int]) -> int:
        """Triangles a `pack` can put into those primitives."""
        chosen = [int(prim) for prim in prims if 0 <= int(prim) < len(self.prims)]
        return self.block.budget(chosen).triangles if chosen else 0


@dataclass
class CollisionChunk:
    """One `HITS` chunk as arrays; chunk 1 is the walkable floor, 0 the walls."""

    index: int
    verts: Array
    """(t, 3, 3) float32."""
    normals: Array
    plane_offsets: Array
    flags: Array
    """(t,) uint32: the whole word."""
    surface_id: Array
    material: Array
    exclude: Array
    klass: Array
    """(t,) str: one of `CLASSES`."""
    grid: tuple[int, int]
    cell: tuple[int, int]
    origin: tuple[int, int]
    cells: list[list[int]]
    alive: Array
    """False for a triangle an edit deleted."""
    shipped_count: int
    """Triangles in the file; later ones are those the edit list added, in order."""

    @property
    def triangle_count(self) -> int:
        return len(self.verts)

    @property
    def alive_count(self) -> int:
        return int(self.alive.sum())

    def climbable(self) -> Array:
        return np.nonzero((self.klass == CLIMB) & self.alive)[0]

    def cells_of(self, tri: int) -> list[int]:
        return [cell for cell, members in enumerate(self.cells) if tri in members]

    def slope(self, tri: int) -> float:
        """Degrees from flat: 0 a floor, 90 an upright wall."""
        return math.degrees(math.acos(min(1.0, abs(float(self.normals[tri][1])))))

    def triangle(self, tri: int) -> mhfu_stage.Triangle:
        """The triangle as `mhfu.stage` has one, its index for an address."""
        first, second, third = (tuple(corner) for corner in self.verts[tri].tolist())
        flags = int(self.surface_id[tri]), int(self.material[tri]), int(self.exclude[tri])
        normal = tuple(self.normals[tri].tolist())
        offset = float(self.plane_offsets[tri])
        return mhfu_stage.Triangle(*flags, first, second, third, normal, offset, int(tri))

    def vertical(self, tri: int) -> bool:
        return bool(abs(float(self.normals[tri][1])) < CLIMB_MAX_UP)


@dataclass
class ExitRecord:
    """Walk into the cylinder, land at `exit.dest` in `exit.target` facing `exit.yaw`
    (0x4000 = 90 deg)."""

    index: int
    target_name: str
    exit: mhfu_stage.Exit

    @property
    def yaw_degrees(self) -> float:
        return self.exit.yaw * 360.0 / TURN


@dataclass
class Sphere:
    """A positioned sphere of the overlay (the supply box's prompt is one); read at load."""

    id: int
    pos: Vec3
    radius: float


@dataclass
class MapScene:
    stage: int
    name: str
    file: StageFile
    fog_rgba: tuple[int, int, int, int]
    groups: list[MeshGroup]
    materials: dict[int, list[Material]]
    pmo_scale: dict[int, Vec3]
    """A vertex lies within +-scale: the range an edit must stay inside."""
    textures: list[TextureImage]
    collision: list[CollisionChunk]
    exits: list[ExitRecord]
    spheres: list[Sphere]
    surface_table: list[int] | None
    sub_sizes: list[int]
    notes: list[str] = field(default_factory=list)

    @property
    def terrain(self) -> list[MeshGroup]:
        return [group for group in self.groups if group.sub == 0]

    @property
    def props(self) -> list[MeshGroup]:
        return [group for group in self.groups if group.sub == 2]

    @property
    def floor(self) -> CollisionChunk | None:
        return next((chunk for chunk in self.collision if chunk.index == 1), None)

    @property
    def walls(self) -> CollisionChunk | None:
        return next((chunk for chunk in self.collision if chunk.index == 0), None)

    def group(self, sub: int, vg_rec: int) -> MeshGroup:
        for group in self.groups:
            if group.sub == sub and group.vg_rec == vg_rec:
                return group
        raise KeyError((sub, vg_rec))

    def chunk(self, index: int) -> CollisionChunk:
        for chunk in self.collision:
            if chunk.index == index:
                return chunk
        raise KeyError(index)

    def texture(self, slot: int | None) -> TextureImage | None:
        return next((texture for texture in self.textures if texture.index == slot), None)

    def playable_bounds(self) -> tuple[Array, Array]:
        """The floor's box, else the near-field groups'; backdrop never counts."""
        floor = self.floor
        if floor is not None and floor.triangle_count:
            verts = floor.verts.reshape(-1, 3)
            return verts.min(0), verts.max(0)
        near = [group for group in self.groups if not group.backdrop and group.vertex_count]
        if not near:
            return np.zeros(3, np.float32), np.zeros(3, np.float32)
        low = np.min([group.positions.min(0) for group in near], 0)
        high = np.max([group.positions.max(0) for group in near], 0)
        return low, high

    def climbable(self) -> list[tuple[int, int]]:
        """(chunk, tri) of every climbable triangle."""
        return [
            (chunk.index, int(tri_index))
            for chunk in self.collision
            for tri_index in chunk.climbable()
        ]

    def floor_height(self, x: float, z: float) -> float | None:
        """The highest walkable floor under (x, z), or None."""
        floor = self.floor
        if floor is None or not floor.triangle_count:
            return None
        verts = floor.verts
        point = np.array([x, z], np.float64)
        first, second, third = verts[:, 0, [0, 2]], verts[:, 1, [0, 2]], verts[:, 2, [0, 2]]
        edge_first, edge_second, edge_third = (
            _edge(first, second, point),
            _edge(second, third, point),
            _edge(third, first, point),
        )
        inside = ((edge_first >= 0) & (edge_second >= 0) & (edge_third >= 0)) | (
            (edge_first <= 0) & (edge_second <= 0) & (edge_third <= 0)
        )
        inside_indices = np.nonzero(inside & floor.alive)[0]
        normals, plane_offsets = (
            floor.normals[inside_indices].astype(np.float64),
            floor.plane_offsets[inside_indices].astype(np.float64),
        )
        ok = np.abs(normals[:, 1]) > 1e-6
        if not ok.any():
            return None
        y = -(normals[ok, 0] * x + normals[ok, 2] * z + plane_offsets[ok]) / normals[ok, 1]
        return float(y.max())

    # re-derived from rebuilt bytes by the edit session

    def replace_sub(self, sub: int, blob: bytes) -> list[MeshGroup]:
        """Re-decode one PMO and swap its groups in place (same order, same keys)."""
        groups, mats, scale = _decode_pmo(sub, blob, self._playable(), self.notes)
        self.materials[sub], self.pmo_scale[sub] = mats, scale
        by_key = {group.key: group for group in groups}
        self.groups = [
            by_key.get(group.key, group) if group.sub == sub else group for group in self.groups
        ]
        self._resolve_textures(groups)
        return groups

    def replace_textures(self, blob: bytes) -> None:
        self.textures = _decode_textures(blob, self.notes)

    def replace_collision(self, plan: Plan | None) -> None:
        """The file's collision, or the file's with a plan applied."""
        if plan is None:
            self.collision = _decode_collision(
                self.file.chunks, self.surface_table, climb_ids(self.file.wall_classes)
            )
            return
        shipped = [len(chunk.tris) for chunk in self.file.chunks]
        self.collision = _decode_collision(
            plan.collision().chunks,
            self.surface_table,
            plan.climb_ids,
            shipped,
            set(plan.deleted),
        )

    def _playable(self) -> tuple[Array, Array] | None:
        floor = self.floor
        if floor is None or not floor.shipped_count:
            return None
        verts = floor.verts[: floor.shipped_count].reshape(-1, 3)
        return verts.min(0), verts.max(0)

    def _resolve_textures(self, groups: Iterable[MeshGroup]) -> None:
        slots = {texture.index for texture in self.textures}
        for group in groups:
            if group.texture is not None and group.texture not in slots:
                self.notes.append(
                    f"{group.label} names texture slot {group.texture}, not in the bank"
                )
                group.texture = None

    def summary(self) -> str:
        lines = [
            stage_title(self.stage),
            f"  fog {self.fog_rgba}   subs {self.sub_sizes}",
        ]
        for sub, label in ((0, "terrain"), (2, "props")):
            sub_groups = [group for group in self.groups if group.sub == sub]
            lines.append(
                f"  {label}: {len(sub_groups)} groups, "
                f"{sum(group.vertex_count for group in sub_groups)} verts,"
                f" {sum(group.face_count for group in sub_groups)} faces,"
                f" pack budget {sum(group.budget.triangles for group in sub_groups)} triangles"
            )
        for chunk in self.collision:
            kinds = " ".join(
                f"{class_name}={int((chunk.klass == class_name).sum())}"
                for class_name in CLASSES
                if (chunk.klass == class_name).any()
            )
            lines.append(
                f"  collision chunk {chunk.index}: {chunk.triangle_count} triangles  {kinds}"
            )
        lines.append(f"  textures: {len(self.textures)}")
        for stage_exit in self.exits:
            lines.append(f"  exit {stage_exit.index} -> {stage_title(stage_exit.exit.target)}")
        lines += [f"  note: {note}" for note in self.notes]
        return "\n".join(lines)


def _edge(start: Array, end: Array, point: Array) -> Array:
    out: Array = (end[:, 0] - start[:, 0]) * (point[1] - start[:, 1]) - (
        end[:, 1] - start[:, 1]
    ) * (point[0] - start[:, 0])
    return out


def faces(block: Block) -> tuple[Array, Array, list[tuple[int, int]]]:
    """The triangles a block draws (degenerate ones left out), the primitive each comes from,
    and (type, index count) per primitive."""
    vertex_type = block.vertices.vtype
    face_order = first = cursor = 0
    tris: list[tuple[int, int, int]] = []
    owner: list[int] = []
    prims: list[tuple[int, int]] = []
    for command in block.commands:
        if command.opcode == Opcode.FFACE:
            face_order = command.arg & 1
        elif command.opcode == Opcode.VADDR:
            first = command.arg
        elif command.opcode == Opcode.PRIM:
            prim, count = command.arg >> 16 & 7, command.arg & 0xFFFF
            prim_count = len(prims)
            prims.append((prim, count))
            if vertex_type.index:
                indices: Sequence[int] = block.indices[cursor : cursor + count]
                cursor += count
            else:
                indices = range(count)
            for corner_first, corner_second, corner_third in triangles(prim, indices, face_order):
                if (
                    corner_first != corner_second
                    and corner_second != corner_third
                    and corner_first != corner_third
                ):
                    tris.append((corner_first + first, corner_second + first, corner_third + first))
                    owner.append(prim_count)
            if not vertex_type.index:
                first += count
    if not tris:
        return np.zeros((0, 3), np.int32), np.zeros(0, np.int32), prims
    return np.array(tris, np.int32), np.array(owner, np.int32), prims


def weld_components(positions: Array, tris: Array) -> tuple[Array, int]:
    """Connected components after welding vertices that share a position; a vertex no face
    draws is its own. Returns (component per vertex, count)."""
    count = len(positions)
    if count == 0:
        return np.zeros(0, np.int32), 0
    _, weld = np.unique(np.round(positions, 3), axis=0, return_inverse=True)
    weld = weld.reshape(-1).astype(np.int64)
    parent = np.arange(int(weld.max()) + 1, dtype=np.int64)

    def find(nodes: Array) -> Array:
        while True:  # path halving, vectorised until stable
            roots = parent[nodes]
            grandparent = parent[roots]
            if np.array_equal(roots, grandparent):
                return roots
            parent[nodes] = grandparent
            nodes = grandparent

    if len(tris):
        edges = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]], 0)
        edges = weld[edges]
        edges = edges[edges[:, 0] != edges[:, 1]]
        while len(edges):
            root_first, root_second = find(edges[:, 0]), find(edges[:, 1])
            low, high = np.minimum(root_first, root_second), np.maximum(root_first, root_second)
            changed = low != high
            if not changed.any():
                break
            np.minimum.at(parent, high[changed], low[changed])
    _, comp = np.unique(find(weld), return_inverse=True)
    comp = comp.reshape(-1).astype(np.int32)
    return comp, int(comp.max()) + 1


def _decode_pmo(
    sub: int, blob: bytes, playable: tuple[Array, Array] | None, notes: list[str]
) -> tuple[list[MeshGroup], list[Material], Vec3]:
    if not Pmo.sniff(blob):
        return [], [], (1.0, 1.0, 1.0)
    pmo = Pmo.from_bytes(blob)
    out, seen = [], set()
    for group_index, group in enumerate(pmo.groups()):
        if id(group.block) in seen:
            notes.append(f"sub{sub} g{group_index} shares its GE block with an earlier group")
            continue
        seen.add(id(group.block))
        out.append(_decode_group(sub, group_index, pmo, playable, notes))
    return out, pmo.materials, pmo.scale


def _decode_group(
    sub: int, group_index: int, pmo: Pmo, playable: tuple[Array, Array] | None, notes: list[str]
) -> MeshGroup:
    block = pmo.groups()[group_index].block
    vertices = block.vertices
    vertex_type = vertices.vtype
    count = len(vertices)
    step = vertex_type.morph_count
    if count and not vertex_type.through:
        pos = np.asarray(vertices.positions(pmo.scale), np.float32).reshape(-1, 3)[::step]
    else:
        pos = np.zeros((count, 3), np.float32)
        if count:
            notes.append(f"sub{sub} g{group_index}: screen-space positions, not decoded")
    uvs = (
        np.asarray(vertices.uvs(), np.float32).reshape(-1, 2)[::step]
        if count and vertex_type.texture
        else None
    )
    cols = (
        np.asarray(vertices.colors(), np.uint8).reshape(-1, 4)[::step]
        if count and vertices.color
        else None
    )
    tris, owner, prims = faces(block)
    mat = pmo.material(group_index)
    material = next(
        (index for index, material in enumerate(pmo.materials) if material is mat), None
    )
    if material is None:
        notes.append(f"sub{sub} g{group_index}: its material remap points past the table")
    texture = mat.texture if mat is not None else None
    untextured = texture == UNTEXTURED
    backdrop = False
    if count and playable is not None:
        low, high = playable
        bounds_low, bounds_high = pos.min(0), pos.max(0)
        margin = BACKDROP_MARGIN
        backdrop = bool(
            bounds_low[0] < low[0] - margin
            or bounds_high[0] > high[0] + margin
            or bounds_low[2] < low[2] - margin
            or bounds_high[2] > high[2] + margin
        )
    comp, ncomp = weld_components(pos, tris)
    return MeshGroup(
        sub,
        group_index,
        block,
        material,
        None if untextured else texture,
        untextured,
        pos,
        tris,
        uvs,
        cols,
        backdrop,
        comp,
        ncomp,
        prims,
        owner,
    )


def _decode_textures(blob: bytes, notes: list[str]) -> list[TextureImage]:
    return Tmh.from_bytes(blob).textures(notes) if Tmh.sniff(blob) else []


def classify(
    chunk: int,
    normals: Array,
    flags: Array,
    surface_table: Sequence[int] | None,
    climbing: Sequence[int] = (),
) -> Array:
    """Per-triangle class; `climbing` are the surface ids that climb. Sink and wade describe
    what the hunter stands in (flat surfaces), so they never outrank a wall; CLIMB is last."""
    tri_count = len(flags)
    sid = (flags & 0xFF).astype(np.uint8)
    klass = np.full(tri_count, WALL, dtype="<U5")
    vertical = np.abs(normals[:, 1]) < CLIMB_MAX_UP if tri_count else np.zeros(0, bool)
    if chunk == 1:
        klass[~vertical] = FLOOR
    if surface_table and tri_count:
        table = list(surface_table)
        bits = np.array(
            [table[surface_id] if surface_id < len(table) else 0 for surface_id in sid], np.uint32
        )
        klass[~vertical & ((bits & SURF_WADE) != 0)] = WADE
        klass[~vertical & ((bits & SURF_SINK) != 0) & ((bits & SURF_WADE) == 0)] = SINK
    klass[vertical & np.isin(sid, climbing)] = CLIMB
    return klass


def _decode_collision(
    chunks: Sequence[Hits],
    surface_table: Sequence[int] | None,
    climbing: Sequence[int] = (),
    shipped: Sequence[int] | None = None,
    deleted: set[tuple[int, int]] | None = None,
) -> list[CollisionChunk]:
    out = []
    for chunk_index, hits in enumerate(chunks):
        tris: list[Tri] = hits.tris
        tri_count = len(tris)
        verts = np.array(
            [(x.first_vertex, x.second_vertex, x.third_vertex) for x in tris], np.float32
        ).reshape(-1, 3, 3)
        normals = np.array([x.normal for x in tris], np.float32).reshape(-1, 3)
        plane_offsets = np.array([x.plane_offset for x in tris], np.float32)
        flags = np.array([x.flags.word for x in tris], np.uint32)
        alive = np.ones(tri_count, bool)
        for deleted_chunk, tri_index in deleted or ():
            if deleted_chunk == chunk_index and tri_index < tri_count:
                alive[tri_index] = False
        out.append(
            CollisionChunk(
                chunk_index,
                verts,
                normals,
                plane_offsets,
                flags,
                (flags & 0xFF).astype(np.uint8),
                ((flags >> 8) & 0xFF).astype(np.uint8),
                (flags >> 16).astype(np.uint16),
                classify(chunk_index, normals, flags, surface_table, climbing),
                hits.grid,
                hits.cell,
                hits.origin,
                [list(run) for run in hits.cells],
                alive,
                tri_count if shipped is None else shipped[chunk_index],
            )
        )
    return out


def build(
    file: StageFile,
    *,
    name: str | None = None,
    exits: Sequence[ExitRecord] = (),
    spheres: Sequence[Sphere] = (),
    surface_table: Sequence[int] | None = None,
    notes: Sequence[str] = (),
) -> MapScene:
    """A scene of a stage file and what its overlay says about it."""
    stage_data = file.stage
    if stage_data.collision is None and not stage_data.terrain:
        raise SceneError(f"{file.label} is a placeholder ({len(file.data)} bytes)")
    env = stage_data.environment
    fog = env.fog_rgba if env is not None else [0, 0, 0, 255]
    table = list(surface_table) if surface_table is not None else None
    collision = _decode_collision(file.chunks, table, climb_ids(file.wall_classes))
    floor = next((chunk for chunk in collision if chunk.index == 1 and chunk.triangle_count), None)
    playable = (
        None
        if floor is None
        else (floor.verts.reshape(-1, 3).min(0), floor.verts.reshape(-1, 3).max(0))
    )
    out: list[str] = list(notes)
    groups: list[MeshGroup] = []
    materials: dict[int, list[Material]] = {}
    scale: dict[int, Vec3] = {}
    for sub in MESHES:
        sub_groups, mats, sub_scale = _decode_pmo(sub, file.entry(sub), playable, out)
        groups += sub_groups
        materials[sub], scale[sub] = mats, sub_scale
    scene = MapScene(
        file.number,
        name or stage_name(file.number),
        file,
        (fog[0], fog[1], fog[2], fog[3]),
        groups,
        materials,
        scale,
        _decode_textures(file.entry(TEXTURES), out),
        collision,
        list(exits),
        list(spheres),
        table,
        [size for _, size in file.table],
        out,
    )
    scene._resolve_textures(groups)
    return scene


def open_stage(game: Extracted, stage: int) -> MapScene:
    """`st<NNN>.pac` and its overlay."""
    try:
        file = StageFile.read(game, stage)
        file.stage  # noqa: B018  # parse now, so a bad file fails here
    except (OSError, ValueError) as error:
        raise SceneError(f"st{stage:03d}: {error}") from None
    notes: list[str] = []
    exits: list[ExitRecord] = []
    spheres: list[Sphere] = []
    table = None
    try:
        overlay = file.overlay
        ids = [tri.flags.surface_id for hits in file.chunks for tri in hits.tris]
        table = overlay.surface_table(count=max(ids) + 1 if ids else 1)
        exits = [
            ExitRecord(index, stage_name(stage_exit.target), stage_exit)
            for index, stage_exit in enumerate(overlay.exits())
        ]
        spheres = [
            Sphere(sphere.id, sphere.position, sphere.radius) for sphere in overlay.spheres()
        ]
    except (OSError, ValueError) as error:
        notes.append(f"overlay: {error}")
    return build(file, exits=exits, spheres=spheres, surface_table=table, notes=notes)
