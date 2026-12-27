# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic stages and a fake running game for tests: no game data, no pytest."""

import struct
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from mhfu import addresses, files
from mhfu.files import Extracted
from mhfu.memory import Live, Memory
from mhfu.testing import stage_exit, stage_overlay, write_game
from mhp_formats import Vec3
from mhp_formats.fu.stage import (
    BASE,
    GRID_POINTER,
    TERM,
    TRI_SIZE,
    TRIS_POINTER,
    Collision,
    Environment,
    Stage,
    Tri,
    TriFlags,
    build_hits,
)
from mhp_formats.pmo import Block, Group, Material, Mesh, Pmo, block_commands
from mhp_formats.psp.ge import Command, Opcode, Prim
from mhp_formats.psp.vtype import (
    BITS8,
    BITS16,
    COLOR_5650,
    COLOR_8888,
    VertexType,
    quantize_vertices,
)
from mhp_formats.tmh import Clut, Tmh, TmhImage
from ppsspp_debug import Client
from ppsspp_debug.testing import ThreadedFake

from mhfu_map_edit import collision
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.scene import ExitRecord, MapScene, Sphere, build

__all__ = [
    "OPS",
    "PAC",
    "SECTION_EXITS_RAW",
    "SECTION_OTHER_STAGE",
    "SECTION_STAGE",
    "load",
    "offline",
    "running_game",
    "section_namespace",
    "section_scene",
    "section_stage_bytes",
    "small_stage_bytes",
    "small_stage_file",
    "with_terrain",
    "walk",
    "write_extraction",
    "write_obj_assets",
]

Segment = tuple[Prim, list[int], int | None]
"""A primitive run: its kind, its vertex indices, and the face flag set before it or None."""

SMALL_SCALE = (4000.0, 4000.0, 4000.0)
SMALL_STEP = 100.0
"""Grid spacing of the small stage's meshes, in world units."""
SECTION_SCALE = (30000.0, 30000.0, 30000.0)
SECTION_STEP = 250.0
SECTION_STAGE = 139
"""The village's number, so a workspace opens on the section."""
SECTION_OTHER_STAGE = 98
SECTION_SURFACES = [0, 0x20, 0]
"""Surface id 1 is a sink surface."""
SECTION_WALL_CLASSES = (0, 0, 1)
"""Surface id 2 is what a climbable wall wears."""
PAC = addresses.USER_RAM + 0x10_0000
OVERLAY = addresses.USER_RAM + 0x8_0000
"""Where the fake running game has the stage PAC and the stage overlay."""
SECTION_FOG = [0x40, 0x60, 0x80, 0xFF]
SECTION_EXITS_RAW = [
    stage_exit(SECTION_OTHER_STAGE, (1800.0, 0.0, 1800.0), 200.0, 300.0, (10.0, 0.0, 10.0), 0x4000)
]
SECTION_EXITS = [ExitRecord(0, "st098", SECTION_EXITS_RAW[0])]
SECTION_SPHERES = [Sphere(24, (600.0, 100.0, 600.0), 150.0)]

# --- the shared pieces of a synthetic stage ---


def build_block(
    positions: Sequence[Vec3],
    uvs: Sequence[tuple[float, float]],
    colors: Sequence[tuple[int, int, int, int]],
    segments: Sequence[Segment],
    *,
    scale: Vec3,
    color_format: int,
    index_format: int,
) -> Block:
    """One vertex block: the GE command stream for `segments` over quantised vertices."""
    plain = VertexType(texture=BITS16, color=color_format, position=BITS16)
    vertices = quantize_vertices(plain, positions, scale, uvs=uvs, colors=colors)
    vertex_type = VertexType(
        texture=BITS16, color=color_format, position=BITS16, index=index_format
    )
    vertices.vtype = vertex_type
    draws: list[Command] = []
    indices: list[int] = []
    for prim, run, face_flag in segments:
        if face_flag is not None:
            draws.append(Command(Opcode.FFACE, face_flag))
        draws.append(Command.prim(prim, len(run)))
        indices += run
    return Block(block_commands(vertex_type, draws), vertices, indices)


def grid_positions(size: int, origin: Vec3, step: float) -> list[Vec3]:
    """An n x n vertex grid in the xz plane, row by row."""
    origin_x, origin_y, origin_z = origin
    return [
        (origin_x + step * x, origin_y, origin_z + step * z)
        for z in range(size)
        for x in range(size)
    ]


def grid_strips(size: int, base: int = 0) -> list[Segment]:
    """One triangle strip per row of an n x n grid whose first vertex is `base`."""
    return [
        (
            Prim.TRIANGLE_STRIP,
            [base + index for x in range(size) for index in (z * size + x, (z + 1) * size + x)],
            None,
        )
        for z in range(size - 1)
    ]


def quad_tris(
    first_corner: Vec3,
    second_corner: Vec3,
    third_corner: Vec3,
    fourth_corner: Vec3,
    first_flags: TriFlags | None = None,
    second_flags: TriFlags | None = None,
) -> list[Tri]:
    """Two collision triangles over a quad's corners, in order."""
    return [
        Tri.from_verts(first_corner, second_corner, third_corner, first_flags),
        Tri.from_verts(first_corner, third_corner, fourth_corner, second_flags),
    ]


def floor_tris(
    width: float, depth: float, flags_by_column: Sequence[tuple[TriFlags, TriFlags]]
) -> list[Tri]:
    """Floor quads at y 0, one `width` column each along x, with each column's flags."""
    out: list[Tri] = []
    for column, (first_flags, second_flags) in enumerate(flags_by_column):
        x_start = column * width
        near_left, near_right = (x_start, 0.0, 0.0), (x_start + width, 0.0, 0.0)
        far_right, far_left = (x_start + width, 0.0, depth), (x_start, 0.0, depth)
        out += quad_tris(near_left, far_left, far_right, near_right, first_flags, second_flags)
    return out


def assemble_stage(
    *,
    terrain: Pmo,
    textures: Tmh,
    props: Pmo,
    fog: list[int],
    walls: list[Tri],
    floors: list[Tri],
    grid_cells: tuple[int, int],
    tail: bytes = b"",
) -> bytes:
    """A stage file from its parts, with the fixed environment and params the tests share."""
    return Stage(
        terrain=terrain.to_bytes(),
        textures=textures.to_bytes(),
        props=props.to_bytes(),
        environment=Environment(2, fog, [-1000.0, 60000.0], bytes(156)),
        params=b"\x02\x01" + bytes(30),
        collision=Collision([build_hits(walls, grid_cells), build_hits(floors, grid_cells)]),
        tail=tail,
    ).to_bytes()


def write_extraction(
    root: Path,
    stages: Mapping[int, bytes],
    surfaces: Sequence[int] = (0, 0),
    wall_classes: Sequence[int] = (0, 0, 0),
) -> Extracted:
    """An extraction under `root` holding a stage PAC and an overlay per number."""
    game = root / "game"
    for number, stage_data in stages.items():
        overlay = stage_overlay(
            f"stage{number:03d}.ovl", surfaces=surfaces, wall_classes=wall_classes, load=OVERLAY
        )
        write_game(
            game, {files.stage_pac(number): stage_data, files.stage_overlay(number): overlay}
        )
    return Extracted(game)


def write_obj_assets(folder: Path) -> Path:
    """An edit list's folder: a quad, a closed tetrahedron, two loose triangles, a slab."""
    folder.mkdir(exist_ok=True)
    (folder / "quad.obj").write_text(
        "v 100 500 100\nv 300 500 100\nv 300 500 300\nv 100 500 300\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 4/4\n"
    )
    (folder / "tetra.obj").write_text(
        "v 300 700 300\nv 100 500 100\nv 500 500 100\nv 300 500 500\n"
        "f 1 2 3\nf 1 3 4\nf 1 4 2\nf 2 4 3\n"
    )
    (folder / "pair.obj").write_text(
        "v 0 900 0\nv 0 900 100\nv 100 900 0\nv 500 900 500\nv 500 900 600\nv 600 900 500\n"
        "f 1 2 3\nf 4 5 6\n"
    )
    (folder / "slab.obj").write_text(
        "v 100 50 100\nv 600 50 100\nv 600 50 600\nv 100 50 600\nf 1 3 2\nf 1 4 3\n"
    )
    return folder


# --- the small stage: grid, cards, a bank of two shaded images, a wall and a floor ---


def small_grid_block(size: int, origin: Vec3 = (0.0, 0.0, 0.0)) -> Block:
    """An n x n vertex grid, one strip per row, then one loose triangle under FFACE 1."""
    positions = grid_positions(size, origin, SMALL_STEP)
    return build_block(
        positions,
        [(x / size, z / size) for z in range(size) for x in range(size)],
        [(200, 180, 160, 255)] * len(positions),
        [*grid_strips(size), (Prim.TRIANGLES, [0, 1, size], 1)],
        scale=SMALL_SCALE,
        color_format=COLOR_5650,
        index_format=BITS8,
    )


def small_cards_block() -> Block:
    """Three strips of four vertices each, sharing none: what positions-only packing fills."""
    corners = [(0.0, 0.0), (100.0, 0.0), (0.0, 100.0), (100.0, 100.0)]
    positions = [(1000.0 + 200 * copy + x, 20.0, z) for copy in range(3) for x, z in corners]
    return build_block(
        positions,
        [(0.5, 0.5)] * len(positions),
        [(90, 90, 90, 255)] * len(positions),
        [(Prim.TRIANGLE_STRIP, list(range(4 * copy, 4 * copy + 4)), None) for copy in range(3)],
        scale=SMALL_SCALE,
        color_format=COLOR_5650,
        index_format=BITS8,
    )


def small_terrain() -> Pmo:
    """Two grids and a card strip over two materials."""
    groups = [
        Group(small_grid_block(6), 0),
        Group(small_grid_block(4, (2000.0, 50.0, 2000.0)), 1),
        Group(small_cards_block(), 0),
    ]
    materials = [Material(texture=0), Material(color=0xFF8080FF, texture=1)]
    return Pmo([Mesh(groups, [0, 1])], materials, SMALL_SCALE, clip=SMALL_SCALE[0])


def small_props() -> Pmo:
    """One grid of props."""
    group = Group(small_grid_block(3, (500.0, 300.0, 500.0)))
    return Pmo([Mesh([group], [0])], [Material()], SMALL_SCALE)


def small_bank(shade: int = 0) -> Tmh:
    """Two indexed images: 8 bpp 16 x 8 over 256 colours, 4 bpp 32 x 8 over 16."""
    pal256 = b"".join(
        bytes(((level + shade) % 256, level, 255 - level, 255 if level % 4 else 0))
        for level in range(256)
    )
    pal16 = b"".join(bytes((16 * level, (16 * level + shade) % 256, 0, 255)) for level in range(16))
    return Tmh(
        [
            TmhImage(5, 16, 8, bytes(level % 64 for level in range(128)), Clut(3, pal256)),
            TmhImage(4, 32, 8, bytes((level * 7) % 256 for level in range(128)), Clut(3, pal16)),
        ]
    )


def small_stage_bytes(shade: int = 0) -> bytes:
    """The small stage as a file; `shade` tints its bank."""
    floor_flags = (TriFlags(1, 3, 1), TriFlags(1, 3, 1))
    wall = quad_tris(
        (1200.0, 0.0, 300.0), (1200.0, 800.0, 300.0), (1200.0, 800.0, 700.0), (1200.0, 0.0, 700.0)
    )
    return assemble_stage(
        terrain=small_terrain(),
        textures=small_bank(shade),
        props=small_props(),
        fog=[0xAA, 0xCC, 0xFF, 0xFF],
        walls=wall,
        floors=floor_tris(750.0, 1000.0, [floor_flags, floor_flags]),
        grid_cells=(3, 2),
        tail=b"\x7f" * 5,
    )


# --- the section: a floor grid, two crates, a backdrop, a plane, a floor, two walls ---


def small_stage_file(walls: Sequence[Tri] = (), floors: Sequence[Tri] = ()) -> StageFile:
    """The small stage's meshes over chosen collision: `walls` in chunk 0, `floors` in chunk 1."""
    return StageFile(
        1,
        assemble_stage(
            terrain=small_terrain(),
            textures=small_bank(),
            props=small_props(),
            fog=[0xAA, 0xCC, 0xFF, 0xFF],
            walls=list(walls),
            floors=list(floors),
            grid_cells=(3, 2),
        ),
    )


def with_terrain(
    stage_file: StageFile, change: Callable[[Pmo], None], number: int | None = None
) -> StageFile:
    """The stage with `change(terrain PMO)` applied and written back, as a file."""
    stage = Stage.from_bytes(stage_file.data)
    pmo = Pmo.from_bytes(stage.terrain)
    change(pmo)
    stage.terrain = pmo.to_bytes()
    return StageFile(number or stage_file.number, stage.to_bytes())


def section_block(
    grids: Sequence[tuple[int, Vec3]], shade: int = 200, step: float = SECTION_STEP
) -> Block:
    """Grids of n x n vertices in one block, each row of quads one strip."""
    positions: list[Vec3] = []
    uvs: list[tuple[float, float]] = []
    segments: list[Segment] = []
    for size, origin in grids:
        segments += grid_strips(size, len(positions))
        positions += grid_positions(size, origin, step)
        uvs += [(x / (size - 1), z / (size - 1)) for z in range(size) for x in range(size)]
    colors = [
        (shade, (shade + 7 * index) % 256, 255 - shade, 255) for index in range(len(positions))
    ]
    return build_block(
        positions,
        uvs,
        colors,
        segments,
        scale=SECTION_SCALE,
        color_format=COLOR_8888,
        index_format=BITS16,
    )


def section_terrain() -> Pmo:
    """A floor grid, two crates, a far backdrop and an untextured plane."""
    groups = [
        Group(section_block([(9, (0.0, 0.0, 0.0))]), 0),
        Group(
            section_block([(7, (300.0, 100.0, 300.0)), (7, (1300.0, 100.0, 1300.0))], step=50.0),
            1,
        ),
        # untextured: each renderer samples a texture this wide at the horizon its own way
        # (Mesa 22 against 25 moves a golden cell by 2 %)
        Group(section_block([(2, (-9000.0, -500.0, -9000.0))], shade=120, step=20000.0), 2),
        Group(section_block([(3, (500.0, 400.0, 1500.0))], shade=90, step=100.0), 2),
    ]
    materials = [Material(texture=0), Material(texture=1), Material(texture=0xFF)]
    return Pmo([Mesh(groups, [0, 1, 2])], materials, SECTION_SCALE, clip=SECTION_SCALE[0])


def section_props() -> Pmo:
    """One more grid, textured with the second slot."""
    group = Group(section_block([(3, (1000.0, 200.0, 400.0))], shade=150, step=100.0), 0)
    return Pmo([Mesh([group], [0])], [Material(texture=1)], SECTION_SCALE)


def section_bank() -> Tmh:
    """An opaque 8 bpp 16 x 16 and a 4 bpp 32 x 8 whose colour 0 is clear."""
    pal256 = b"".join(bytes((level, 255 - level, (3 * level) % 256, 255)) for level in range(256))
    pal16 = b"".join(
        bytes((16 * level, 128, 255 - 16 * level, 0 if level == 0 else 255)) for level in range(16)
    )
    return Tmh(
        [
            TmhImage(5, 16, 16, bytes((7 * level) % 256 for level in range(256)), Clut(3, pal256)),
            TmhImage(4, 32, 8, bytes((level * 13) % 256 for level in range(128)), Clut(3, pal16)),
        ]
    )


def section_stage_bytes() -> bytes:
    """The section as a file: a sink floor tile and a climbable wall."""
    plain, sink = TriFlags(0, 3, 0), TriFlags(1, 3, 0)
    wall = quad_tris(
        (1500.0, 0.0, 300.0),
        (1500.0, 800.0, 300.0),
        (1500.0, 800.0, 900.0),
        (1500.0, 0.0, 900.0),
        TriFlags(2, 10, 0),
    )
    return assemble_stage(
        terrain=section_terrain(),
        textures=section_bank(),
        props=section_props(),
        fog=SECTION_FOG,
        walls=wall,
        floors=floor_tris(1000.0, 2000.0, [(plain, plain), (sink, plain)]),
        grid_cells=(5, 5),
    )


def section_scene(game: Extracted, number: int = SECTION_STAGE) -> MapScene:
    """The synthetic section as a scene, with its exits, spheres and surface table."""
    return build(
        StageFile.read(game, number),
        exits=SECTION_EXITS,
        spheres=SECTION_SPHERES,
        surface_table=SECTION_SURFACES,
    )


def section_namespace() -> SimpleNamespace:
    """The section's constants (STAGE, OTHER, FOG, EXITS, SPHERES) and builders (block, build)."""
    return SimpleNamespace(
        STAGE=SECTION_STAGE,
        OTHER=SECTION_OTHER_STAGE,
        FOG=SECTION_FOG,
        EXITS=SECTION_EXITS,
        SPHERES=SECTION_SPHERES,
        block=section_block,
        build=section_scene,
    )


# --- a fake running game: the PAC put down as the loader does, and a fake PPSSPP ---

TABLE = addresses.MAP_MANAGER_PTR + 0x1000
MANAGER = addresses.MAP_MANAGER_PTR + 0x400

OPS = [
    {"op": "move", "group": 0, "vertices": [0, 1, 2], "by": [0, 40, 0]},
    {"op": "move", "group": None, "box": [-1, -1, -1, 751, 1, 1001], "by": [600, 0, 0]},
    {"op": "collision", "group": None, "solid_box": [100, 0, 100, 300, 200, 300]},
    {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"climb": True}},
    {"op": "texture", "slot": 1, "rgb": [9, 9, 9]},
]
"""An edit list over the small stage: moves, a solid box, a climbable wall, a bank colour."""


def load(mem: Memory, stage_file: StageFile, pac: int = PAC, loaded: bool = True) -> None:
    """Put the stage's overlay and PAC down as the loader does: bytes, then every collision
    offset a pointer."""
    overlay = stage_file.overlay.mem
    mem.write(overlay.base, bytes(overlay.data))
    mem.write(pac, stage_file.data)
    for chunk_index, hits in enumerate(stage_file.chunks):
        chunk_address = pac + stage_file.chunk_offset(chunk_index)
        base = chunk_address + BASE
        tris = base + mem.u32(chunk_address + TRIS_POINTER)
        mem.write_u32(chunk_address + GRID_POINTER, base + mem.u32(chunk_address + GRID_POINTER))
        mem.write_u32(chunk_address + TRIS_POINTER, tris)
        grid = mem.u32(chunk_address + GRID_POINTER)
        for cell, head in enumerate(hits.heads()):
            mem.write_u32(grid + 4 * cell, base + head)
            run = base + head
            while (word := mem.u32(run)) != TERM:
                mem.write_u32(run, tris + word)
                run += 4
    mem.write_u32(addresses.RESOURCE_TABLE, TABLE)
    slot = struct.pack(
        "<HHII", 2 if loaded else 0, files.engine_id(files.stage_pac(stage_file.number)), pac, 0
    )
    mem.write(TABLE, slot)
    mem.write_u32(addresses.MAP_MANAGER_PTR, MANAGER)
    mem.write_u16(MANAGER + addresses.MAP_MANAGER.STAGE, stage_file.number)


def walk(mem: Memory, stage_file: StageFile, pac: int = PAC) -> list[list[set[bytes]]]:
    """The live broadphase: per chunk, per cell, the records its list points at."""
    out = []
    for chunk_index, hits in enumerate(stage_file.chunks):
        chunk_address = pac + stage_file.chunk_offset(chunk_index)
        grid = mem.u32(chunk_address + GRID_POINTER)
        cells = []
        for cell in range(len(hits.cells)):
            run, found = mem.u32(grid + 4 * cell), set()
            while (word := mem.u32(run)) != TERM:
                found.add(mem.read(word, TRI_SIZE))
                run += 4
            cells.append(found)
        out.append(cells)
    return out


def offline(plan: collision.Plan) -> list[list[set[bytes]]]:
    """The broadphase a plan builds offline, in `walk`'s shape."""
    coll = plan.collision()
    return [
        [{hits.tris[triangle].to_bytes() for triangle in run} for run in hits.cells]
        for hits in coll.chunks
    ]


@contextmanager
def running_game(stage_file: StageFile) -> Iterator[tuple[ThreadedFake, Client, Live]]:
    """A fake game with the stage loaded, and a client and live memory connected to it."""
    game = ThreadedFake(
        base=addresses.USER_RAM, size=addresses.USER_RAM_END - addresses.USER_RAM, timeout=10
    )
    client = Client.connect(port=game.fake.port, timeout=10)
    try:
        mem = Live(client)
        load(mem, stage_file)
        yield game, client, mem
    finally:
        client.close()
        game.close()
