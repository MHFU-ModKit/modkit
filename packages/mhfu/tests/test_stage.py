# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import addresses, files, mips
from mhfu import stage as mhfu_stage
from mhfu.memory import Image, Space
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import overlay_image, words_text, write_game
from modkit_testing import mips as asm

LOAD = 0x0010_0000


def overlay(text: bytes, data: bytes, bss: int = 0, tail: bytes = b"") -> Overlay:
    return overlay_image("stage001.ovl", text, data, bss=bss, tail=tail)


def stage_overlay(data_offset: int = 0x40) -> tuple[Overlay, int]:
    """Text: one constant getter returning the parameter object at data + p_off."""
    text_size = 0x20
    data_start = LOAD + TEXT + text_size
    data_address = data_start + data_offset
    text = words_text(
        [
            asm.lui("v0", asm.hi(data_address)),
            asm.RET,
            asm.addiu("v0", "v0", asm.lo(data_address)),
            *[0] * 5,
        ]
    )
    data = bytearray(0x200)
    exits, spheres, table = 0x100, 0x180, 0x1E0
    fields = addresses.STAGE_PARAMS
    struct.pack_into("<I", data, data_offset + fields.SURFACES, data_start + table)
    struct.pack_into("<I", data, data_offset + fields.SPHERES, data_start + spheres)
    struct.pack_into("<10H", data, data_offset + fields.SLOTS, 1, 2, 3, *[mhfu_stage.NO_SLOT] * 7)
    struct.pack_into("<I", data, data_offset + fields.EXITS, data_start + exits)
    struct.pack_into("<BBB", data, data_offset + fields.ENV, 0, 2, 1)
    exit_rec = struct.pack("<HH3f2f12x3fH2x", 99, 0, 1, 2, 3, 500, 1000, 4, 5, 6, 0x4000)
    data[exits : exits + 2 * len(exit_rec)] = exit_rec * 2
    data[spheres : spheres + 0x18] = struct.pack("<HH3ffI", 0, 7, 1, 2, 3, 50, 9)
    data[table : table + 8] = words_text([0x1, 0x80])
    return overlay(text, bytes(data), bss=0x40, tail=b"\xff" * 0x40), data_address


def test_stage_files():
    assert files.stage_pac(1) == files.STAGE_PACS.start
    assert files.stage_variant_pac(15) == files.STAGE_PACS.stop - 1
    assert len(files.STAGE_PACS) == 282 and len(files.STAGES) == 267
    with pytest.raises(ValueError):
        files.stage_pac(0)
    with pytest.raises(ValueError):
        files.stage_variant_pac(16)
    assert [mhfu_stage.variant_name(variant) for variant in (0, 5, 15)] == [
        "st046_1a",
        "st046_2b",
        "st046_4d",
    ]


def test_loaded_zeroes_bss_not_slack():
    ovl, _ = stage_overlay()
    mem = ovl
    assert mem.end == ovl.bss.stop
    assert mem.read(ovl.bss.start, len(ovl.bss)) == bytes(len(ovl.bss))


def test_returned_constants_sign_extend():
    text = words_text(
        [
            asm.NOP,
            asm.lui("v0", 0x11),
            asm.RET,
            asm.addiu("v0", "v0", 0x8010),
            asm.lui("v0", 0x11),
            asm.RET,
            asm.addiu("v1", "v0", 1),
        ]
    )
    ovl = overlay(text, b"")
    code = mips.Code(ovl, ovl.text)
    returned = [code.constant(insn.vram, mips.Gpr.v0) for insn in code if insn.isReturn()]
    assert returned == [0x10_8010, 0x11_0000]


def test_stage_overlay():
    ovl, data_address = stage_overlay()
    parsed_stage = mhfu_stage.StageOverlay.parse(ovl)
    assert parsed_stage.params is not None and parsed_stage.params.base == data_address
    (first_exit, second_exit) = parsed_stage.exits()
    assert (
        first_exit.target,
        first_exit.trigger,
        first_exit.radius,
        first_exit.height,
        first_exit.dest,
        first_exit.yaw,
    ) == (
        99,
        (1.0, 2.0, 3.0),
        500.0,
        1000.0,
        (4.0, 5.0, 6.0),
        0x4000,
    )
    (found_spot,) = parsed_stage.spheres()
    assert (found_spot.id, found_spot.position, found_spot.radius, found_spot.tail) == (
        7,
        (1.0, 2.0, 3.0),
        50.0,
        9,
    )
    # the table runs into bss up to the overlay's end, not into the file's slack
    assert parsed_stage.surface_table() == [0x1, 0x80, 0, 0, 0, 0, 0, 0]
    assert parsed_stage.surface_table(2) == [0x1, 0x80]


def test_no_parameter_object():
    parsed_stage = mhfu_stage.StageOverlay.parse(overlay(words_text([asm.RET, asm.NOP]), bytes(16)))
    assert (
        parsed_stage.params is None
        and parsed_stage.exits() == []
        and parsed_stage.surface_table() is None
    )


def test_map_table():
    rows = bytearray(mhfu_stage.MAP_ROWS * 8)
    stages = addresses.MAP_TABLE + len(rows)
    struct.pack_into("<II", rows, 0, 3, stages)
    struct.pack_into("<II", rows, 8, 0, 0)
    struct.pack_into("<II", rows, 16, 2, 0x10)
    mem = Image(bytes(rows) + struct.pack("<3H", 98, 92, 93), addresses.MAP_TABLE)
    table = mhfu_stage.map_table(mem)
    assert table[:3] == [(98, 92, 93), (), ()] and len(table) == mhfu_stage.MAP_ROWS


def test_exit_fault():
    table = [(98, 99), (139, 140)]
    assert mhfu_stage.exit_fault(98, 99, table) == ""
    assert mhfu_stage.exit_fault(98, 140, table) == "the target shares no map with this stage"
    assert (
        mhfu_stage.exit_fault(98, 0, table)
        == mhfu_stage.exit_fault(98, 999, table)
        == "no such stage"
    )


def ram(size: int = 0x2000) -> Image:
    return Image(bytes(size), addresses.USER_RAM)


def test_resident_files_and_map_manager():
    mem = Image(bytes(0x1000), addresses.RESOURCE_TABLE)
    base = addresses.RESOURCE_TABLE + 0x100
    mem.write_u32(addresses.RESOURCE_TABLE, base)
    mem.write(base, struct.pack("<HHII", 2, files.engine_id(5905), 0x1234, 0))
    mem.write(base + 12, struct.pack("<HHII", 0, mhfu_stage.FREE_FILE, 0, 0))
    mem.write(base + 24, struct.pack("<HHII", 0, files.engine_id(5906), 0x5678, 0))
    (slot,) = mhfu_stage.resident_files(mem).items()
    assert slot[0] == 5905 and slot[1].data == 0x1234
    mgr_mem = Image(bytes(0x400), addresses.MAP_MANAGER_PTR)
    mgr_mem.write_u32(addresses.MAP_MANAGER_PTR, addresses.MAP_MANAGER_PTR + 0x10)
    mgr_mem.write_u16(addresses.MAP_MANAGER_PTR + 0x10 + addresses.MAP_MANAGER.STAGE, 107)
    assert mhfu_stage.map_manager(mgr_mem).stage == 107


def spot(x: float, radius: float, id: int) -> bytes:
    return struct.pack("<4f4H", x, 100.0, 2000.0, radius, id, 6, 3, 2)


def spot_table(groups: int) -> bytes:
    out = b""
    for group in range(groups):
        for index in range(4):
            unused = group == 1 and index == 3
            out += (
                struct.pack("<4f4H", 0, 0, 0, 0, 4 * group + index, 0, 0, 0)
                if unused
                else spot(1000.0 + index, 200.0, 4 * group + index)
            )
        out += spot(mhfu_stage.SPOT_END_X, 0.0, 0)
    return out


def test_find_spots():
    mem = ram()
    mem.write(addresses.USER_RAM + 0x100, spot(mhfu_stage.SPOT_END_X, 0.0, 0))  # a stray terminator
    mem.write(addresses.USER_RAM + 0x400, spot_table(3))
    found = mhfu_stage.find_spots(mhfu_stage.snapshot(mem, range(mem.base, mem.end)))
    assert [found_spot.id for found_spot in found] == list(range(12))
    assert found[0].base == addresses.USER_RAM + 0x400
    assert [found_spot.kind for found_spot in found].count("unused") == 1
    assert (found[5].tool, found[5].uses, found[5].second_uses) == (3, 6, 2)
    assert (
        mhfu_stage.find_spots(
            mhfu_stage.snapshot(ram(), range(addresses.USER_RAM, addresses.USER_RAM + 0x2000))
        )
        == []
    )


def spawn(
    health: int,
    entity: int,
    x: float = 5000.0,
    y: float = 50.0,
    z: float = 7000.0,
    index: int = 3,
    seed: int = 0xABCD,
) -> bytes:
    body = struct.pack("<I3f6H", seed, x, y, z, index, 2, 100, health, entity, 0)
    return body.ljust(addresses.SMALL_SPAWN.size or 0, b"\0")


def spawn_valid(**fields) -> bool:
    record = spawn(fields.pop("health", 54), fields.pop("entity", 2), **fields)
    base = addresses.USER_RAM
    return mhfu_stage.SmallSpawn(Image(record, base), base).valid()


@pytest.mark.parametrize(
    ("fields", "valid"),
    [
        ({}, True),
        ({"index": mhfu_stage.MAX_SPAWN_INDEX}, True),
        ({"index": mhfu_stage.MAX_SPAWN_INDEX + 1}, False),
        ({"seed": 0}, False),
        ({"seed": 1}, True),
        ({"x": 1.0}, False),
        ({"x": 1.5}, True),
        ({"x": -1.5}, True),
        ({"z": 1.0}, False),
        ({"z": -1.0}, False),
        ({"z": 1.5}, True),
        ({"health": mhfu_stage.MAX_SPAWN_HP}, False),
        ({"health": mhfu_stage.MAX_SPAWN_HP - 1}, True),
        ({"health": mhfu_stage.NO_HP}, True),
        ({"x": mhfu_stage.WORLD[1]}, False),
        ({"x": mhfu_stage.WORLD[1] - 1}, True),
        ({"x": mhfu_stage.WORLD[0]}, False),
        ({"x": mhfu_stage.WORLD[0] + 1}, True),
        ({"z": mhfu_stage.WORLD[1]}, False),
        ({"z": mhfu_stage.WORLD[0]}, False),
        ({"y": mhfu_stage.SPAWN_HEIGHT[0]}, False),
        ({"y": mhfu_stage.SPAWN_HEIGHT[0] + 1}, True),
        ({"y": mhfu_stage.SPAWN_HEIGHT[1]}, False),
        ({"y": mhfu_stage.SPAWN_HEIGHT[1] - 1}, True),
        ({"x": float("inf")}, False),
        ({"y": float("nan")}, False),
        ({"z": 1e31}, False),
    ],
)
def test_spawn_bounds(fields, valid):
    assert spawn_valid(**fields) is valid


def test_find_spawns():
    mem = ram()
    mem.write(addresses.USER_RAM + 0x100, spawn(54, 2))
    mem.write(addresses.USER_RAM + 0x200, spawn(mhfu_stage.NO_HP, mhfu_stage.NO_ENTITY))
    mem.write(addresses.USER_RAM + 0x300, spawn(54, 2, x=float("nan")))
    mem.write(addresses.USER_RAM + 0x402, spawn(54, 2))  # misaligned
    found = mhfu_stage.find_spawns(mhfu_stage.snapshot(mem, range(mem.base, mem.end)))
    assert [found_spot.base - addresses.USER_RAM for found_spot in found] == [0x100, 0x200]
    assert [found_spot.here for found_spot in found] == [True, False]
    assert found[0].health == 54 and found[0].entity == 2


def test_every_stage_overlay(game):
    exits = 0
    for stage in files.STAGES:
        parsed_stage = mhfu_stage.StageOverlay.read(game, stage)
        assert parsed_stage.name == f"stage{stage:03d}.ovl" and parsed_stage.params is not None
        table = parsed_stage.surface_table()
        assert table is not None and 0 < len(table) <= mhfu_stage.SURFACE_IDS
        exits += len(parsed_stage.exits())
        assert all(stage_exit.target in files.STAGES for stage_exit in parsed_stage.exits())
    assert exits == 555


def test_map_table_game(game):
    table = mhfu_stage.read_map_table(game)
    assert len(table) == mhfu_stage.MAP_ROWS
    assert 139 in table[0] and table[11][0] == 98
    assert [row for row, stages in enumerate(table) if not stages] == [24, 25]


def test_lobby_loads_the_variants(game):
    """The last 16 stage PACs are st046's: the lobby asks the variant picker for the file."""
    lobby = game.overlay(files.LOBBY_TASK)
    assert mips.Code(lobby, lobby.text).callers(addresses.STAGE_VARIANT_FILE)
    eboot = game.eboot()
    picker = mips.instructions(
        eboot, addresses.STAGE_VARIANT_FILE, addresses.STAGE_VARIANT_FILE + 0x100
    )
    first = files.engine_id(files.stage_variant_pac(0))
    assert any(insn.isIType() and insn.getProcessedImmediate() == first for insn in picker)


PAC_AT = addresses.USER_RAM + 0xE0_0000  # a heap address for the stage PAC


def tri(*verts: tuple[float, float, float]) -> bytes:
    """A floor triangle with its unit normal and plane, normal y up."""
    (first_x, first_y, first_z), (second_x, second_y, second_z), (third_x, third_y, third_z) = verts
    edge_ab, edge_ac = (
        (second_x - first_x, second_y - first_y, second_z - first_z),
        (third_x - first_x, third_y - first_y, third_z - first_z),
    )
    normal = (
        edge_ab[1] * edge_ac[2] - edge_ab[2] * edge_ac[1],
        edge_ab[2] * edge_ac[0] - edge_ab[0] * edge_ac[2],
        edge_ab[0] * edge_ac[1] - edge_ab[1] * edge_ac[0],
    )
    length = sum(component * component for component in normal) ** 0.5
    normal = tuple(component / length * (-1 if normal[1] < 0 else 1) for component in normal)
    plane_offset = -(normal[0] * first_x + normal[1] * first_y + normal[2] * first_z)
    return struct.pack("<I13f", 0, *verts[0], *verts[1], *verts[2], *normal, plane_offset)


def resident_stage(
    stage: int,
    fixed: bool = True,
    cell: tuple[int, int] = (500, 500),
    listed: int = 0,
    level: tuple[tuple[float, float, float], ...] = ((0, 100, 0), (0, 100, 400), (400, 100, 0)),
) -> Space:
    """A resident stage PAC whose floor chunk is a 2x2 grid of `cell`-sized cells: the cell with
    index `listed` (column * 2 + row) lists a level floor `level` (default 100), a ramp
    y = x / 5 and a wall, every other cell nothing."""
    tris = [
        tri(*level),
        tri((0, 0, 0), (0, 0, 500), (500, 100, 0)),
        tri((0, 0, 0), (0, 500, 0), (0, 0, 500)),
    ]
    coll, chunk = 0x40, 0x60
    grid = chunk + mhfu_stage.HITS_GRID_AT
    lists = grid + 4 * 4
    tri_at = lists + 4 * (len(tris) + 1) + 4 * 3
    size = tri_at - chunk + 56 * len(tris)
    pac = bytearray(chunk + size)
    struct.pack_into("<I", pac, 0, 6)
    struct.pack_into("<II", pac, 4 + 8 * mhfu_stage.COLLISION_ENTRY, coll, chunk - coll + size)
    struct.pack_into("<I4I", pac, coll, 2, 0, 0, chunk - coll, size)
    grid_word = PAC_AT + grid if fixed else mhfu_stage.HITS_GRID_AT - 8
    head = (mhfu_stage.HITS_TAG, size, *cell, 2, 2, 0, 0, grid_word, PAC_AT + tri_at)
    pac[chunk:grid] = struct.pack("<4sIIIIIiiII", *head)
    first = [PAC_AT + tri_at + 56 * index for index in range(len(tris))] + [mhfu_stage.LIST_END]
    rest = lists + 4 * len(first)
    cells = [PAC_AT + (lists if index == listed else rest) for index in range(4)]
    struct.pack_into("<4I", pac, grid, *cells)
    struct.pack_into(f"<{len(first)}I", pac, lists, *first)
    struct.pack_into("<I", pac, rest, mhfu_stage.LIST_END)
    pac[tri_at:] = b"".join(tris)
    table = Image(bytes(0x400), addresses.RESOURCE_TABLE)
    table.write_u32(addresses.RESOURCE_TABLE, addresses.RESOURCE_TABLE + 0x10)
    row = struct.pack(
        "<HHII", mhfu_stage.LOADED, files.engine_id(files.stage_pac(stage)), PAC_AT, 0
    )
    table.write(addresses.RESOURCE_TABLE + 0x10, row)
    return Space([table, Image(bytes(pac), PAC_AT)])


def test_floor():
    floor = mhfu_stage.Floor.read(resident_stage(98), 98)
    assert floor.heights(100, 100) == pytest.approx([100, 20])
    assert floor.height(100, 100) == pytest.approx(100)
    assert floor.height(450, 20, near=0) == pytest.approx(90)
    assert floor.height(100, 100, near=30) == pytest.approx(20)
    assert floor.heights(600, 100) == [] and floor.height(-1, 100) is None
    assert floor.heights(0, 0) == pytest.approx([100, 0])


def test_floor_cells():
    level = ((410, 70, 10), (410, 70, 290), (790, 70, 10))
    floor = mhfu_stage.Floor.read(resident_stage(98, cell=(400, 300), listed=2, level=level), 98)
    assert floor.cell == (400, 300) and floor.grid == (2, 2)
    assert floor.heights(500, 50) == pytest.approx([70])
    assert floor.heights(700, 50) == pytest.approx([70])  # the second term of the cell width
    assert floor.heights(50, 500) == [] and floor.heights(500, 350) == []
    assert floor.heights(900, 50) == [] and floor.heights(500, -1) == []
    assert floor.heights(500, 600) == []  # a row past the grid


def test_floor_before_origin():
    level = ((-300, 70, 0), (-300, 70, 300), (300, 70, 0))
    floor = mhfu_stage.Floor.read(resident_stage(98, level=level), 98)
    assert floor.heights(-100, 100) == []
    assert floor.heights(100, 100) == pytest.approx([70, 20])
    assert floor.heights(100, -100) == []


def test_floor_walls():
    floor = mhfu_stage.Floor.read(resident_stage(98), 98)
    assert floor.heights(0, 450) == pytest.approx([0.0]) and floor.heights(450, 450) == []
    assert floor.heights(300, 100) == pytest.approx([100, 60])


@pytest.mark.parametrize(
    ("point", "inside"),
    [
        ((1.0, 1.0), True),
        ((0.0, 0.0), True),
        ((4.0, 0.0), True),
        ((2.0, 2.0), True),
        ((0.0, 4.0), True),
        ((3.0, 3.0), False),
        ((-0.01, 1.0), False),
        ((1.0, -0.01), False),
        ((5.0, 0.0), False),
        ((0.0, 5.0), False),
        ((2.001, 2.001), False),
    ],
)
def test_inside_winding(point, inside):
    corners = ((0.0, 0.0), (4.0, 0.0), (0.0, 4.0))
    assert mhfu_stage._inside(point, *corners) is inside
    assert mhfu_stage._inside(point, *reversed(corners)) is inside
    assert mhfu_stage._inside(point, corners[1], corners[2], corners[0]) is inside


def test_inside_slack():
    corners = ((0.0, 0.0), (4.0, 0.0), (0.0, 4.0))
    assert mhfu_stage._inside((2.0, 2.0 + 1e-4), *corners)
    assert mhfu_stage._inside((2.0, 2.0 + 1e-4), *reversed(corners))
    assert not mhfu_stage._inside((2.0, 2.0 + 1e-2), *corners)


def test_floor_not_loaded():
    with pytest.raises(mhfu_stage.NotLoaded, match="not resident"):
        mhfu_stage.Floor.read(resident_stage(98), 99)
    with pytest.raises(mhfu_stage.NotLoaded, match="not fixed up"):
        mhfu_stage.Floor.read(resident_stage(98, fixed=False), 98)


def test_floor_triangles():
    mem = resident_stage(98)
    floor = mhfu_stage.Floor.read(mem, 98, chunk=mhfu_stage.FLOOR_CHUNK)
    tris = list(floor.triangles())
    assert len(tris) == 3
    assert tris[0].second_vertex == (0, 100, 400) and tris[0].normal[1] == pytest.approx(1)
    assert tris[2].normal[1] == pytest.approx(0) and tris[2].material == 0
    assert tris[1].address == tris[0].address + 56
    with pytest.raises(mhfu_stage.NotLoaded, match="chunk 0"):
        mhfu_stage.Floor.read(mem, 98, chunk=mhfu_stage.WALL_CHUNK)


def test_triangle_flags():
    mem = resident_stage(98)
    floor = mhfu_stage.Floor.read(mem, 98)
    address = next(floor.triangles()).address
    mem.write_u32(address, 0x0101_0A02)
    tri = next(mhfu_stage.Floor.read(mem, 98).triangles())
    assert (tri.surface, tri.material, tri.exclude) == (2, 10, 0x101)


def test_wall_class():
    base = addresses.USER_RAM + 0x100
    mem = Image(struct.pack("<3I", 0, 1, 0x0102), base)
    params = mhfu_stage.StageParams(mem, base)
    assert params.wall_classes == (0, 1, 0x0102)
    assert [params.wall_class(index) for index in range(3)] == [0, 1, 2]


def on_disk(mem: Space) -> bytes:
    """`resident_stage`'s PAC as the file holds it: the chunk's words offsets again."""
    pac = bytearray(mem.read(PAC_AT, 0x60 + mem.u32(PAC_AT + 0x60 + 4)))
    chunk = 0x60
    base = PAC_AT + chunk + mhfu_stage.HITS_BASE
    head = list(struct.unpack_from("<4sIIIIIiiII", pac, chunk))
    tris = head[9]
    head[8], head[9] = head[8] - base, head[9] - base
    struct.pack_into("<4sIIIIIiiII", pac, chunk, *head)
    for index in range(4):
        offset = chunk + mhfu_stage.HITS_GRID_AT + 4 * index
        (list_address,) = struct.unpack_from("<I", pac, offset)
        struct.pack_into("<I", pac, offset, list_address - base)
    address = chunk + mhfu_stage.HITS_GRID_AT + 16
    while (word := struct.unpack_from("<I", pac, address)[0]) != mhfu_stage.LIST_END:
        struct.pack_into("<I", pac, address, word - tris)
        address += 4
    return bytes(pac)


def test_floor_from_file(tmp_path):
    mem = resident_stage(98)
    write_game(tmp_path, {files.stage_pac(98): on_disk(mem)})
    game = files.Extracted.find(tmp_path)
    live, offline = mhfu_stage.Floor.read(mem, 98), mhfu_stage.Floor.from_file(game, 98)
    assert offline.chunk.data == mhfu_stage.fix_up(on_disk(mem)[0x60:], 0x60)
    assert offline.heights(100, 100) == pytest.approx(live.heights(100, 100))
    assert [triangle.second_vertex for triangle in offline.triangles()] == [
        triangle.second_vertex for triangle in live.triangles()
    ]
    with pytest.raises(mhfu_stage.NotLoaded, match="chunk 3"):
        mhfu_stage.Floor.from_file(game, 98, chunk=3)


def test_fix_up_matches_the_loader():
    mem = resident_stage(98)
    size = mem.u32(PAC_AT + 0x60 + 4)
    loaded = mem.read(PAC_AT + 0x60, size)
    assert mhfu_stage.fix_up(on_disk(mem)[0x60 : 0x60 + size], PAC_AT + 0x60) == loaded


def test_names_are_not_guessed():
    assert mhfu_stage.row_name(0) == "Pokke village & town" and mhfu_stage.row_name(7) == "Map 7"
    assert (
        mhfu_stage.stage_name(98) == "Snowy base camp"
        and mhfu_stage.stage_name(200) == "Area st200"
    )


def test_an_unnamed_stage_says_its_id_once():
    assert (
        mhfu_stage.stage_title(139) == "Pokke village (st139)"
        and mhfu_stage.stage_title(140) == "Area st140"
    )


def test_maps_of():
    assert mhfu_stage.maps_of([(1, 2), (), (2, 3, 2)]) == {1: (0,), 2: (0, 2), 3: (2,)}


def upright(x: float, z: float, facing: float = 1.0) -> list[mhfu_stage.Triangle]:
    """Two triangles of a 200 wide, 300 tall wall in the plane `z`, from `x` on."""
    foot, far, top, far_top = (x, 0.0, z), (x + 200, 0.0, z), (x, 300.0, z), (x + 200, 300.0, z)
    normal, offset = (0.0, 0.0, facing), -facing * z
    return [
        mhfu_stage.Triangle(0, 0, 0, *corners, normal, offset, 0)
        for corners in ((foot, far, top), (far, far_top, top))
    ]


def test_flat_walls_join_what_is_coplanar_and_touches():
    beside, away, behind, facing_back = (
        upright(200, 0),
        upright(900, 0),
        upright(0, 100),
        upright(0, 0, facing=-1.0),
    )
    triangles = upright(0, 0) + beside + away + behind + facing_back
    assert sorted(sorted(wall) for wall in mhfu_stage.flat_walls(triangles)) == [
        [0, 1, 2, 3],
        [4, 5],
        [6, 7],
        [8, 9],
    ]
    assert mhfu_stage.flat_walls([]) == []
