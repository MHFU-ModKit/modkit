# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from pathlib import Path

import pytest
from mhp_formats import FormatError
from mhp_formats.fu.stage import Stage
from mhp_formats.pac import Pac, walk
from mhp_formats.pmo import Block, BoneSlot, Group, Material, Mesh, Pmo, block_commands
from mhp_formats.psp.ge import Command, Opcode, Prim
from mhp_formats.psp.vtype import (
    BITS8,
    BITS16,
    COLOR_5650,
    FLOAT,
    VertexType,
    Vertices,
    quantize_vertices,
)

SKINNED = VertexType(texture=BITS16, normal=BITS8, position=BITS16, weight=BITS8, weight_count=2)
STAGE = VertexType(texture=BITS16, color=COLOR_5650, position=BITS16)
QUAD = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 1.0)]
QUAD_TRIS = [(0, 1, 2), (2, 1, 3)]


def _quad(offset_x: float = 0.0) -> Block:
    vertices = quantize_vertices(
        SKINNED,
        [(x + offset_x, y, z) for x, y, z in QUAD],
        (2.0, 2.0, 2.0),
        normals=[(0.0, 1.0, 0.0)] * 4,
        uvs=[(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)],
        weights=[(1.0, 0.0), (0.5, 0.5), (0.0, 1.0), (1.0, 0.0)],
    )
    return Block.build(vertices, QUAD_TRIS)


def _model() -> Pmo:
    return Pmo(
        meshes=[
            Mesh(
                [
                    Group(_quad(), 0, [BoneSlot(0, 3), BoneSlot(1, 4)]),
                    Group(_quad(0.5), 1, [BoneSlot(1, 5)]),
                ],
                materials=[1, 0],
            ),
            Mesh([Group(_quad(-1.0))], [1], uv_scale=(1.5, 1.0), lighting=6, blend=0xDF000032),
        ],
        materials=[Material(texture=0), Material(texture=1, reserved=0x1234)],
        scale=(2.0, 2.0, 2.0),
        clip=2.0,
        tail=b"\x7f" * 3,
    )


def _grid(size: int = 4) -> Block:
    """A stage-like block: an n x n vertex grid drawn one strip per row, then a loose triangle."""
    positions = [(float(x), 0.0, float(z)) for z in range(size) for x in range(size)]
    vertices = quantize_vertices(
        STAGE,
        positions,
        (8.0, 8.0, 8.0),
        uvs=[(0.25, 0.25)] * len(positions),
        colors=[(255, 255, 255, 255)] * len(positions),
    )
    vtype = VertexType(texture=BITS16, color=COLOR_5650, position=BITS16, index=BITS8)
    vertices.vtype = vtype
    draws: list[Command] = []
    indices: list[int] = []
    for z in range(size - 1):
        row = [
            vertex_index for x in range(size) for vertex_index in (z * size + x, (z + 1) * size + x)
        ]
        draws.append(Command.prim(Prim.TRIANGLE_STRIP, len(row)))
        indices += row
    draws += [Command(Opcode.FFACE, 1), Command.prim(Prim.TRIANGLES, 3)]
    indices += [0, 1, size]
    return Block(block_commands(vtype, draws), vertices, indices)


def test_block_commands_indexed_head():
    indexed = [
        command.opcode for command in block_commands(VertexType(position=BITS16, index=BITS8), [])
    ]
    plain = [command.opcode for command in block_commands(VertexType(position=BITS16), [])]
    assert Opcode.IADDR in indexed
    assert Opcode.IADDR not in plain
    assert plain[-2:] == [Opcode.OFFSETADDR, Opcode.RET]


def test_round_trip():
    pmo = _model()
    data = pmo.to_bytes()
    assert Pmo.sniff(data)
    assert Pmo.from_bytes(data) == pmo
    size, meshes, groups, remaps = (
        struct.unpack_from("<I", data, offset)[0] for offset in (8, 32, 36, 40)
    )
    assert size == len(data) - 3
    assert (meshes, groups) == (0x40, 0x70)
    assert data[remaps : remaps + 3] == bytes([1, 0, 1])


def test_one_mesh():
    """One 0x18 mesh record padded to 16 is what read as a 0x20 record."""
    pmo = Pmo([Mesh([Group(_quad())], [0])], [Material()])
    data = pmo.to_bytes()
    assert struct.unpack_from("<2I", data, 32) == (0x40, 0x60)
    assert Pmo.from_bytes(data) == pmo


def test_views():
    pmo = _model()
    assert len(pmo.groups()) == 3
    assert pmo.positions(1)[3] == (1.5, 0.0, 1.0)
    assert pmo.scale_of(2) == (2.0, 2.0, 2.0)
    assert pmo.triangles(0) == QUAD_TRIS
    assert [pmo.material(group_index) for group_index in range(3)] == [
        pmo.materials[material_index] for material_index in (1, 0, 1)
    ]
    assert [pmo.palette(group_index) for group_index in range(3)] == [[3, 4], [3, 5], [3, 5]]
    assert pmo.influences(0)[1] == [(3, 0.5), (4, 0.5)]
    pmo.meshes[0].groups[0].material = 7
    pmo.meshes[1].materials = [9]
    assert pmo.material(0) is None and pmo.material(2) is None
    pmo.meshes[1].materials = [2]  # one past the material table, as 2 is past the remap [1, 0]
    pmo.meshes[0].groups[1].material = 2
    assert pmo.material(2) is None and pmo.material(1) is None
    with pytest.raises(IndexError, match="^no group 3$"):
        pmo.mesh_of(3)


def test_palette_gaps():
    # slot 1 is never set: it stays -1, and a vertex weighted onto it or past the palette too
    pmo = Pmo(
        [
            Mesh([Group(_quad(), 0, [BoneSlot(0, 3), BoneSlot(2, 5)])], [0]),
            Mesh([Group(_quad())], [0]),
        ],
        [Material()],
    )
    assert pmo.palette(0) == [3, -1, 5] and pmo.palette(1) == [3, -1, 5]
    bare = Pmo([Mesh([Group(_quad())], [0])], [Material()])
    assert bare.palette(0) == []
    assert bare.influences(0)[1] == [(-1, 0.5), (-1, 0.5)]  # the weights name slots 0 and 1
    assert pmo.influences(0)[1] == [(3, 0.5), (-1, 0.5)]


def test_build_keeps_padding():
    vertices = _quad().vertices
    vertices.padding = b"\x07" * 4  # the 1-byte gap before each position
    assert Block.build(vertices, QUAD_TRIS).vertices.padding == b"\x07" * 4


def test_vertex_limit():
    wide = Vertices(VertexType(position=BITS16), position=[(0, 0, 0)] * 0x10000)
    assert len(Block.build(wide, [(0, 1, 0xFFFF)]).vertices) == 0x10000
    wide.position.append((0, 0, 0))
    with pytest.raises(ValueError, match="^65537 vertices do not fit 16-bit indices$"):
        Block.build(wide, [])
    with pytest.raises(ValueError, match="^a triangle indexes past the 4 vertices$"):
        Block.build(_quad().vertices, [(0, 1, 4)])


def test_rigid_influences():
    block = _grid()
    pmo = Pmo([Mesh([Group(block)], [0])], [Material()])
    assert pmo.influences(0) == [[]] * 16
    pmo.meshes[0].groups[0].bones = [BoneSlot(0, 7)]
    assert pmo.influences(0)[5] == [(7, 1.0)]


def test_shared_block():
    block = _quad()
    pmo = Pmo([Mesh([Group(block), Group(block, 1)], [0, 0])], [Material()])
    data = pmo.to_bytes()
    assert len(data) == len(Pmo([Mesh([Group(block)], [0])], [Material()]).to_bytes()) + 0x10
    back = Pmo.from_bytes(data)
    assert back == pmo
    assert back.groups()[0].block is back.groups()[1].block


def test_build_index_width():
    vtype = VertexType(position=FLOAT)
    rows = [(float(index), 0.0, 0.0) for index in range(257)]
    assert (
        Block.build(quantize_vertices(vtype, rows[:256]), [(0, 1, 255)]).vertices.vtype.index == 1
    )
    wide = Block.build(quantize_vertices(vtype, rows), [(0, 1, 256)])
    assert wide.vertices.vtype.index == 2
    assert Pmo([Mesh([Group(wide)], [0])], [Material()]).to_bytes()
    with pytest.raises(ValueError):
        Block.build(quantize_vertices(vtype, rows[:3]), [(0, 1, 3)])
    with pytest.raises(ValueError):
        Block.build(Vertices(vtype, position=[(0.0, 0.0, 0.0)] * 0x10001), [])


def test_quantize_vertices():
    vertices = quantize_vertices(STAGE, [(1.0, -9.0, 0.5)], (2.0, 2.0, 2.0), uvs=[(0.5, 2.0)],
                          colors=[(8, 4, 8, 255)])  # fmt: skip
    assert vertices.position == [(16384, -32768, 8192)]
    assert vertices.texture == [(16384, 65535)]
    assert vertices.color == [1 | 1 << 5 | 1 << 11]
    float_vertices = quantize_vertices(
        VertexType(position=FLOAT), [(1.0, 2.0, 3.0)], (2.0, 4.0, 1.0)
    )
    assert float_vertices.positions((2.0, 4.0, 1.0)) == [(1.0, 2.0, 3.0)]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "the vertex type needs textures"),
        ({"uvs": [(0, 0)]}, "the vertex type needs colors"),
        (
            {"uvs": [(0, 0)], "colors": [(0, 0, 0, 0)], "normals": [(0, 0, 1)]},
            "the vertex type lacks normals",
        ),
        (
            {"uvs": [(0, 0)], "colors": [(0, 0, 0, 0)], "weights": [(1,)]},
            "the vertex type lacks weights",
        ),
        ({"uvs": [], "colors": [(0, 0, 0, 0)]}, "0 textures for 1 vertices"),
        ({"uvs": [(0, 0)], "colors": [(0, 0, 0, 0)] * 2}, "2 colors for 1 vertices"),
    ],
)
def test_quantize_refuses(kwargs, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        quantize_vertices(STAGE, [(0.0, 0.0, 0.0)], **kwargs)  # type: ignore[arg-type]


def test_quantize_refuses_weights():
    with pytest.raises(ValueError, match="every vertex takes 2 weights"):
        quantize_vertices(SKINNED, QUAD[:1], normals=[(0, 0, 1)], uvs=[(0, 0)], weights=[(1,)])
    with pytest.raises(ValueError, match="only transformed vertices without morphing"):
        quantize_vertices(VertexType(position=BITS16, morph_count=2), QUAD)
    with pytest.raises(ValueError, match="only transformed vertices without morphing"):
        quantize_vertices(VertexType(position=BITS16, through=True), QUAD)


def test_quantize_attributes():
    vertices = quantize_vertices(
        SKINNED,
        [(1.0, -1.0, 0.5)],
        (2.0, 2.0, 2.0),
        normals=[(0, 0, 1.0)],
        uvs=[(0.25, 1.0)],
        weights=[(0.3, 0.7)],
    )
    assert vertices.position == [(16384, -16384, 8192)]  # over the scale
    assert vertices.normal == [(0, 0, 127)]  # the unit, clamped to the signed byte
    assert vertices.texture == [(8192, 32768)]  # not over the scale
    assert vertices.weight == [(38, 90)]  # 38.4 and 89.6 keep the total of 128
    other = quantize_vertices(
        SKINNED, [(0, 0, 0)], normals=[(-1.0, 0.5, 2.0)], uvs=[(-1, 0.5)], weights=[(1 / 3, 2 / 3)]
    )
    assert other.normal == [(-128, 64, 127)] and other.texture == [(0, 16384)]
    assert other.weight == [(43, 85)]
    floats = quantize_vertices(
        VertexType(position=BITS16, color=COLOR_5650, weight=FLOAT, weight_count=1),
        [(0, 0, 0)],
        colors=[(255, 255, 255, 255)],
        weights=[(0.25,)],
    )
    assert floats.weight == [(0.25,)] and floats.color == [65535]


def test_clear():
    pmo = _model()
    pmo.meshes[0].groups[0].block.clear(keep_layout=True)
    block = pmo.meshes[0].groups[1].block
    block.clear()
    assert pmo.triangles(0) == [] and pmo.triangles(1) == []
    assert len(pmo.groups()[0].block.vertices) == 4 and len(block.vertices) == 0
    assert Opcode.NOP in [command.opcode for command in pmo.groups()[0].block.commands]
    back = Pmo.from_bytes(pmo.to_bytes())
    assert back.triangles(0) == [] and len(back.groups()[0].block.vertices) == 0  # undrawn
    assert back.groups()[1] == pmo.groups()[1]


def test_clear_prims():
    block = _grid()
    before = block.triangles()
    assert block.clear_prims([0, 3]) == 2
    after = block.triangles()
    assert after[6:18] == before[6:18]
    assert all(len(set(triangle)) == 1 for triangle in after[:6] + after[18:])
    with pytest.raises(ValueError):
        block.clear_prims([4])
    quads = _quads()
    assert quads.clear_prims([0, 4]) == 1


def test_spans():
    assert _quads().spans() == [(0, 0), (0, 4), (4, 4), (8, 6), (14, 2)]
    with pytest.raises(ValueError):
        Block([], Vertices(VertexType(position=BITS16))).spans()


def test_budget():
    block = _grid()
    assert block.budget() == (4, 27, 19, 16)
    assert block.budget([1]) == (1, 8, 6, 0)
    assert block.budget([0, 3]).vertices == 4
    assert _quads().budget() == (5, 16, 6, 14)
    with pytest.raises(ValueError, match="^the block draws without indices$"):
        Block([], Vertices(VertexType(position=BITS16))).budget()
    # a list of 7 slots holds 2 triangles
    odd = _quads()
    odd.commands[10] = Command.prim(Prim.TRIANGLES, 7)
    assert odd.budget([3]).triangles == 2


def test_pack():
    block = _grid()
    tris = QUAD_TRIS + [(4, 5, 6)]
    positions = [*QUAD, (4.0, 4.0, 4.0), (5.0, 4.0, 4.0), (4.0, 4.0, 5.0)]
    packed = block.pack(
        positions, tris, (8.0, 8.0, 8.0), uvs=[(0.5, 0.5)] * 7, color=(0, 0, 0, 255)
    )
    assert packed == (4, 4, 3, 0, 0, 7, 9, False)
    drawn = {triangle for triangle in block.triangles() if len(set(triangle)) == 3}
    got = {
        tuple(
            tuple(block.vertices.positions((8.0, 8.0, 8.0))[vertex_index])
            for vertex_index in triangle
        )
        for triangle in drawn
    }
    assert got == {tuple(positions[vertex_index] for vertex_index in triangle) for triangle in tris}
    assert block.vertices.texture[block.indices[0]] == (16384, 16384)
    assert block.vertices.color[block.indices[0]] == 0


def _quads() -> Block:
    """Quads sharing no vertex: an empty strip, two strips, a list, a 2-index strip."""
    block = Block.build(_grid().vertices, [])
    block.vertices.position = block.vertices.position[:14]
    block.vertices.texture = block.vertices.texture[:14]
    block.vertices.color = block.vertices.color[:14]
    strip = Command.prim(Prim.TRIANGLE_STRIP, 4)
    block.commands[6:6] = [Command.prim(Prim.TRIANGLE_STRIP, 0), strip, strip]
    block.commands[9:9] = [Command(Opcode.FFACE, 1), Command.prim(Prim.TRIANGLES, 6)]
    block.commands[11:11] = [Command.prim(Prim.TRIANGLE_STRIP, 2)]
    block.indices = [*range(8), 8, 9, 10, 10, 9, 11, 12, 13]
    return block


def test_pack_positions_only():
    block = _quads()
    packed = block.pack(QUAD, QUAD_TRIS, (8.0, 8.0, 8.0), [0, 1, 2, 4], reindex=False)
    assert packed == (4, 2, 2, 0, 0, 0, 8, False)
    assert block.indices == _quads().indices
    positions = block.vertices.positions((8.0, 8.0, 8.0))
    assert positions[:4] == QUAD and positions[4:8] == [QUAD[0]] * 4
    assert positions[8:] == _quads().vertices.positions((8.0, 8.0, 8.0))[8:]


def test_pack_short_list():
    # one triangle in a list of 6 slots: it takes the first free slots, the rest repeat its last
    block = _quads()
    packed = block.pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), [3])
    assert packed.triangles == 1 and len(block.indices) == len(_quads().indices)
    assert block.indices[8:14] == [8, 9, 10, 10, 10, 10]
    assert block.vertices.color == _quads().vertices.color  # no colour given: none written


def test_pack_collapses_to_vertex_0():
    block = _grid()
    packed = block.pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), [2, 3])
    assert (packed.used, packed.triangles) == (2, 1)
    spans = block.spans()
    first, count = spans[3]
    assert len(block.indices) == len(_grid().indices)
    assert block.indices[first : first + count] == [block.indices[spans[2][0]]] * count


def test_pack_after_a_short_prim():
    # a primitive too short to rewrite (prim 0 holds no index) does not end the pass
    for reindex in (True, False):
        block, alone = _quads(), _quads()
        packed = block.pack(QUAD, QUAD_TRIS, (8.0, 8.0, 8.0), [0, 3], reindex=reindex)
        assert packed._replace(prims=1) == alone.pack(
            QUAD, QUAD_TRIS, (8.0, 8.0, 8.0), [3], reindex=reindex
        )
        assert packed.used == 1, reindex


def test_pack_collapses_what_is_left():
    # the first strip takes the triangle; the three after it share vertices only among themselves
    packed = _chain().pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), reindex=False)
    assert (packed.used, packed.triangles) == (4, 1)


def test_pack_widens_its_keep():
    # the 2-slot strip keeps vertices 12 and 13, so six source vertices do not fit the list
    block = _quads()
    corners = [*QUAD, (0.0, 1.0, 0.0), (1.0, 1.0, 0.0)]
    packed = block.pack(corners, [(0, 1, 2), (3, 4, 5)], (8.0, 8.0, 8.0), [3, 4])
    assert packed.ran_out
    assert (
        block.vertices.positions((8.0, 8.0, 8.0))[12:]
        == _quads().vertices.positions((8.0, 8.0, 8.0))[12:]
    )


def test_pack_leaves_shared_prims_whole():
    # prim 0 is private, prim 2 shares vertices with prims 1 and 3 that were not chosen
    block = _chain()
    packed = block.pack(QUAD, [], (8.0, 8.0, 8.0), [0, 2], reindex=False)
    assert packed.used == 1
    assert block.vertices.position[7] == _chain().vertices.position[7]


def test_pack_list():
    block = _quads()
    packed = block.pack(QUAD, QUAD_TRIS, (8.0, 8.0, 8.0), [3])
    assert (packed.used, packed.triangles, packed.vertices_used) == (1, 2, 4)
    positions = block.vertices.positions((8.0, 8.0, 8.0))
    drawn = [
        tuple(positions[vertex_index] for vertex_index in triangle)
        for triangle in block.triangles()[4:6]
    ]
    assert drawn == [
        tuple(QUAD[vertex_index] for vertex_index in triangle) for triangle in QUAD_TRIS
    ]


def test_pack_runs_out():
    block = _grid()
    positions = [(float(index), 0.0, 0.0) for index in range(30)]
    tris = [(index, index + 1, index + 2) for index in range(0, 27, 3)]
    packed = block.pack(positions, tris, (8.0, 8.0, 8.0), [0])
    assert packed.ran_out and packed.used == 0
    packed = block.pack([(0.0, 0.0, 0.0)], [], (8.0, 8.0, 8.0), [1])
    assert packed.ran_out and packed.used == 0


def _bent(block: Block, before: list) -> int:
    """Drawn triangles with some corners moved and some not: a primitive the pack left as it
    was still drawing a vertex the pack wrote."""
    after = block.vertices.position
    moved = {
        index
        for index, (old_row, new_row) in enumerate(zip(before, after, strict=True))
        if old_row != new_row
    }
    return sum(
        0 < len(moved.intersection(triangle)) < 3
        for triangle in block.triangles()
        if len(set(triangle)) == 3
    )


def test_pack_skips_shared():
    block = _grid()
    before = list(block.vertices.position)
    packed = block.pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), reindex=False, collapse=False)
    # every strip shares a row with the next: none can take a triangle without bending one
    assert (packed.used, packed.skipped, packed.triangles, packed.left) == (0, 4, 0, 1)
    assert block.vertices.position == before
    packed = block.pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), reindex=False)
    assert (packed.used, packed.skipped) == (4, 0)  # chosen whole, so they collapse together
    assert all(
        len({block.vertices.position[vertex_index] for vertex_index in triangle}) == 1
        for triangle in block.triangles()
    )
    with pytest.raises(ValueError, match="^a primitive number is outside 0..3$"):
        block.pack(QUAD, QUAD_TRIS, (1.0, 1.0, 1.0), [9])


def _chain() -> Block:
    """A private strip; two strips sharing vertex 7; a triangle list sharing 10 with the last."""
    block = Block.build(_grid().vertices, [])
    for name in ("position", "texture", "color"):
        setattr(block.vertices, name, getattr(block.vertices, name)[:13])
    strip = Command.prim(Prim.TRIANGLE_STRIP, 4)
    block.commands[6:6] = [strip, strip, strip, Command.prim(Prim.TRIANGLES, 3)]
    block.indices = [0, 1, 2, 3, 4, 5, 6, 7, 7, 8, 9, 10, 10, 11, 12]
    return block


@pytest.mark.parametrize("collapse", [True, False])
def test_pack_never_bends(collapse: bool):
    loose = [(0.0, 0.5, 0.0), (1.0, 0.5, 0.0), (0.0, 0.5, 1.0)]
    positions = [
        *loose,
        *((x + 2, y, z) for x, y, z in loose),
        *((x + 4, y, z) for x, y, z in loose),
    ]
    tris = [(0, 1, 2), (3, 4, 5), (6, 7, 8)]
    for prims in ([0, 1, 2], [1, 2], [0, 1, 2, 3], None):
        block = _chain()
        before = list(block.vertices.position)
        packed = block.pack(
            positions, tris, (8.0, 8.0, 8.0), prims, reindex=False, collapse=collapse
        )
        assert _bent(block, before) == 0, prims
        assert block.indices == _chain().indices
    block = _chain()
    packed = block.pack(
        positions, tris, (8.0, 8.0, 8.0), [0, 1, 2], reindex=False, collapse=collapse
    )
    assert (packed.triangles, packed.skipped, packed.left) == (1, 2, 2)
    assert block.vertices.position[4:] == _chain().vertices.position[4:]


def test_pack_no_collapse():
    block = _grid()
    packed = block.pack(QUAD, [(0, 1, 2)], (8.0, 8.0, 8.0), [2, 3], collapse=False)
    assert (packed.used, packed.triangles, packed.left, packed.vertices_used) == (1, 1, 0, 3)
    assert block.indices[:16] + block.indices[24:] == _grid().indices[:16] + [0, 1, 4]


def test_pack_rejects():
    block = _grid()
    with pytest.raises(ValueError, match="^the vertex type has no colour$"):
        _quad().pack(QUAD, QUAD_TRIS, (1.0, 1.0, 1.0), color=(0, 0, 0, 0))
    unindexed = Block([Command(Opcode.PRIM, 3)], Vertices(VertexType(texture=BITS16)))
    with pytest.raises(ValueError):
        unindexed.pack(QUAD, QUAD_TRIS, (1.0, 1.0, 1.0))
    block.vertices.vtype = VertexType(color=COLOR_5650, position=BITS16, index=BITS8)
    with pytest.raises(ValueError, match="^the vertex type has no texture coordinates$"):
        block.pack(QUAD, QUAD_TRIS, (1.0, 1.0, 1.0), uvs=[(0, 0)] * 4)
    block.vertices.vtype = VertexType(position=BITS16, index=BITS8, through=True)
    with pytest.raises(ValueError, match="^pack needs transformed vertices$"):
        block.pack(QUAD, QUAD_TRIS, (1.0, 1.0, 1.0))


def _resident() -> Pmo:
    return Pmo(
        [Mesh([Group(_grid(8)), Group(_quad()), Group(_quad(0.5))], [0, 0, 0])], [Material()]
    )


def test_inplace():
    pmo = _resident()
    original = pmo.to_bytes()
    assert pmo.to_bytes_inplace(original) == (original, [])
    big, quad, grown = pmo.groups()
    big.block.clear()
    quad.block.clear(keep_layout=True)
    data, moved = pmo.to_bytes_inplace(original)
    assert len(data) == len(original) and moved == []
    assert data[: len(data) // 2] != original[: len(data) // 2]
    grown.block = Block.build(
        _grid(5).vertices, [(index, index + 1, index + 5) for index in range(20)]
    )
    data, moved = pmo.to_bytes_inplace(original)
    back = Pmo.from_bytes(data)
    assert moved == [2] and back.groups()[2].block == grown.block
    assert back.triangles(0) == back.triangles(1) == []


def test_inplace_leaves_old_bytes():
    pmo = _resident()
    original = pmo.to_bytes()
    pmo.groups()[0].block.indices[-3:] = [0, 0, 0]
    data, _ = pmo.to_bytes_inplace(original)
    changed = [
        index
        for index, (data_byte, original_byte) in enumerate(zip(data, original, strict=True))
        if data_byte != original_byte
    ]
    assert len(changed) == 2


def _shared_split() -> tuple[Pmo, bytes]:
    block = _quad()
    shared = Pmo([Mesh([Group(block), Group(block)], [0])], [Material()])
    original = shared.to_bytes()
    shared.groups()[1].block = _quad()
    return shared, original


def _bigger_block() -> Pmo:
    pmo = _model()
    pmo.groups()[2].block = Block.build(_grid(8).vertices, [(0, 1, 2)] * 60)
    return pmo


def _more_materials() -> Pmo:
    pmo = _model()
    pmo.materials.append(Material())
    return pmo


@pytest.mark.parametrize(
    ("pmo", "original", "match"),
    [
        (
            _bigger_block(),
            _model().to_bytes(),
            "^a grown block fits no hole; clear another group to make one$",
        ),
        (
            _more_materials(),
            _model().to_bytes(),
            "^an in-place layout needs tables of the original's size$",
        ),
        (
            Pmo([Mesh([Group(_quad())], [0])], [Material()]),
            _model().to_bytes(),
            "^an in-place layout needs the original's groups and blocks$",
        ),
        (_model(), b"not a pmo", "^the original is not this kind of PMO$"),
        (*_shared_split(), "^an in-place layout needs the original's groups and blocks$"),
        (
            _resident(),
            _resident().to_bytes()[:176],
            "^the original keeps its geometry in a companion file$",
        ),
    ],
)
def test_inplace_rejects(pmo, original, match):
    with pytest.raises(ValueError, match=match):
        pmo.to_bytes_inplace(original)


def test_inplace_two_grown():
    # both grown blocks go into the one hole the cleared group leaves, one after the other
    pmo = _resident()
    original = pmo.to_bytes()
    big, quad, other = pmo.groups()
    big.block.clear()
    steps = [(index, index + 1, index + 4) for index in range(10)]
    quad.block = Block.build(_grid(4).vertices, steps)
    other.block = Block.build(_grid(4).vertices, steps[::-1])
    data, moved = pmo.to_bytes_inplace(original)
    back = Pmo.from_bytes(data).groups()
    assert moved == [1, 2] and len(data) == len(original)
    # only the vertices a draw reaches come back
    assert back[1].block.triangles() == quad.block.triangles()
    assert back[2].block.triangles() == other.block.triangles()


def _one_group(block: Block, material: int = 0) -> Pmo:
    return Pmo([Mesh([Group(block, material)], [0])], [Material()])


def _skinned_block() -> Block:
    block = _quad()
    block.vertices.vtype = SKINNED
    return block


def _wide_index() -> Block:
    block = _quad()
    block.indices[0] = 300
    return block


def _no_origin() -> Block:
    block = _quad()
    del block.commands[0]
    return block


@pytest.mark.parametrize(
    ("pmo", "match"),
    [
        (
            Pmo([Mesh([Group(_quad())], list(range(256)))], [Material()]),
            "^a PMO table value does not fit: .*material_count",
        ),
        (_one_group(_quad(), 300), "does not fit: .* material"),
        (_one_group(_wide_index()), "^an index does not fit B: "),
        (_one_group(_skinned_block()), "^indices on a vertex type without an index format$"),
        (_one_group(_no_origin()), "^VADDR and IADDR need an ORIGIN before them$"),
    ],
)
def test_unwritable(pmo, match):
    with pytest.raises(ValueError, match=match):
        pmo.to_bytes()


def _patched(data: bytes, offset: int, fmt: str, *values: int) -> bytes:
    out = bytearray(data)
    struct.pack_into(fmt, out, offset, *values)
    return bytes(out)


def test_rejects():
    data = _model().to_bytes()
    groups = struct.unpack_from("<I", data, 36)[0]
    geometry = struct.unpack_from("<I", data, 52)[0]
    lists = [
        geometry + struct.unpack_from("<I", data, groups + 16 * group_index + 4)[0]
        for group_index in range(3)
    ]
    iaddr, vaddr = (word & 0xFFFFFF for word in struct.unpack_from("<2I", data, lists[0] + 8))
    base, index_op, vertex_op = Opcode.BASE << 24, Opcode.IADDR << 24, Opcode.VADDR << 24
    absolute = _patched(
        data, lists[0], "<4I", 0, base, index_op | lists[0] + iaddr, vertex_op | lists[0] + vaddr
    )
    bad = [
        (b"", r"^not a PMO b'1\.0\\x00'$"),
        (data[:4] + b"102\0" + data[8:], r"^not a PMO b'1\.0\\x00'$"),
        (data[:0x50], "runs past the 0x50 bytes"),
        (_patched(data, 8, "<I", len(data) + 16), "runs past the"),
        (
            _patched(data, 40, "<I", 0),
            "^a 1.0 PMO without a remap table or with external geometry$",
        ),
        (
            _patched(data, 40, "<I", len(data)),
            "^the remap table or the bone palette runs past the data$",
        ),
        (_patched(data, 44, "<I", len(data) - 1), "^the remap table or the bone palette runs past"),
        (_patched(data, 0x40 + 0x18 + 0x12, "<H", 1), "mesh 1 does not start where"),
        (_patched(data, groups + 16 + 2, "<H", 0), "bones start at 0, not 2"),
        (_patched(data, lists[0], "<I", 0), "misses its vertices"),
        (_patched(data, lists[0], "<I", Opcode.VTYPE << 24), "sets 2 vertex types"),
        (_patched(data, lists[0] + 8, "<I", Opcode.IADDR << 24 | 1), "outside its buffers"),
        (_patched(data, lists[0] + 12, "<I", Opcode.VADDR << 24 | 0x401), "misses its vertices"),
        (_patched(data, groups + 8, "<I", 0x1000), "misses its vertices"),
        (_patched(data, 0x1C, "<H", 0xFFFF), "PMO tables: "),
        (absolute, "^the list at 0x0 addresses without ORIGIN$"),
    ]
    assert not Pmo.sniff(bad[0][0]) and not Pmo.sniff(bad[1][0])
    for blob, match in bad:
        with pytest.raises(FormatError, match=match):
            Pmo.from_bytes(blob)


def test_origin_not_first():
    # VADDR and IADDR count from the last ORIGIN, here the second command
    vtype = VertexType(position=BITS16, index=BITS8)
    vertices = quantize_vertices(VertexType(position=BITS16), QUAD, (2.0, 2.0, 2.0))
    vertices.vtype = vtype
    commands = block_commands(vtype, [Command.prim(Prim.TRIANGLES, 3)])
    commands.insert(0, Command(Opcode.NOP))
    for command_index, command in enumerate(commands):
        if command.opcode in (Opcode.VADDR, Opcode.IADDR):
            commands[command_index] = Command(command.opcode, 1)
    block = Block(commands, vertices, [9, 0, 1, 2])  # the draw starts at index 1 of vertex 1
    back = Pmo.from_bytes(_one_group(block).to_bytes()).groups()[0].block
    assert back.commands == commands and back.vertices == vertices and back.indices == [0, 1, 2]


def test_unindexed_iaddr():
    vtype = VertexType(position=BITS16)
    block = Block(
        [
            Command(Opcode.ORIGIN),
            Command(Opcode.VADDR),
            Command(Opcode.VTYPE, vtype.to_word()),
            Command.prim(3, 3),
        ],
        Vertices(vtype, position=[(0, 0, 0)] * 3),
    )
    block.commands.append(Command(Opcode.RET))
    data = Pmo([Mesh([Group(block)], [0])], [Material()]).to_bytes()
    assert Pmo.from_bytes(data).groups()[0].block == block
    block.commands.insert(1, Command(Opcode.IADDR))
    with pytest.raises(ValueError, match="^IADDR on a vertex type without an index format$"):
        Pmo([Mesh([Group(block)], [0])], [Material()]).to_bytes()
    geometry = struct.unpack_from("<I", data, 52)[0]
    with pytest.raises(FormatError, match="^the list at 0x0 sets IADDR, draws unindexed$"):
        Pmo.from_bytes(_patched(data, geometry + 12, "<I", Opcode.IADDR << 24))
    block.indices = [0]
    with pytest.raises(ValueError, match="^indices on a vertex type without an index format$"):
        Pmo([Mesh([Group(block)], [0])], [Material()]).to_bytes()


def _pmos(data_dir: Path):
    for path in sorted(data_dir.glob("file_*.bin")):
        data = path.read_bytes()
        if Stage.sniff(data):
            stage = Stage.from_bytes(data)
            yield from (
                (f"{path.name} stage", entry) for entry in (stage.terrain, stage.props) if entry
            )
            continue
        yield from ((name, blob) for name, blob in walk(data, path.name) if Pmo.sniff(blob))


def test_round_trip_mhfu(mhfu_data):
    counts = {"stage": 0, "other": 0}
    for name, data in _pmos(mhfu_data):
        assert Pmo.from_bytes(data).to_bytes() == data, name
        counts["stage" if name.endswith("stage") else "other"] += 1
    assert counts == {"stage": 519, "other": 4033}


def test_tigrex(mhfu_data):
    """The native-quest Tigrex: 7 meshes whose group counts cover the whole body."""
    pac = Pac.from_bytes((mhfu_data / "file_06185.bin").read_bytes())
    pmo = Pmo.from_bytes(pac.entries[1])
    assert len(pmo.meshes) == 7 and len(pmo.groups()) == 214
    assert sum(len(group.block.vertices) for group in pmo.groups()) > 4000
    bones = {
        bone
        for group_index in range(214)
        for row in pmo.influences(group_index)
        for bone, weight in row
        if weight
    }
    assert min(bones) >= 0 and max(bones) < 64
