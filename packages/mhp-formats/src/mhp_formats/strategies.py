# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hypothesis strategies that build valid models of every format in the package, kept small.

Needs the `strategies` extra. Every model a strategy draws writes with `to_bytes`, and the one
`from_bytes` reads back is equal to it, except where a docstring says the model has a twin."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from hypothesis import strategies as st

from .anim import AnimPack, Channel, Clip, Keyframe, Stream, Track
from .databin import BLOCK, DataBin
from .fu.anim import Anim as FuAnim
from .fu.stage import Collision, Environment, Hits, Stage, Tri, TriFlags
from .p3rd.anim import Anim as P3rdAnim
from .p3rd.pmo import Mesh as P3rdMesh
from .p3rd.pmo import Pmo as P3rdPmo
from .pac import Pac
from .pmo import Block, BoneSlot, Group, Material, Mesh, Pmo, block_commands
from .psp.color import Rgba
from .psp.ge import Command, DisplayList, Opcode, Prim
from .psp.vtype import Field, VertexType, Vertices
from .skeleton import FU_MAGIC, P3RD_MAGIC, Bone, Skeleton
from .tmh import Clut, Tmh, TmhImage

__all__ = [
    "anims",
    "blocks",
    "byte_mutations",
    "collisions",
    "colors",
    "databins",
    "environments",
    "ge_lists",
    "hits",
    "p3rd_pmos",
    "pacs",
    "pmos",
    "skeletons",
    "stages",
    "tmhs",
    "vertex_buffers",
    "vtypes",
]

_UINT8 = st.integers(0, 0xFF)
_UINT16 = st.integers(0, 0xFFFF)
_UINT32 = st.integers(0, 0xFFFFFFFF)
_SINT16 = st.integers(-0x8000, 0x7FFF)
_SINT32 = st.integers(-0x80000000, 0x7FFFFFFF)
_FLOAT32 = st.floats(width=32, allow_nan=False)
_VEC3 = st.tuples(_FLOAT32, _FLOAT32, _FLOAT32)
_PAIR = st.tuples(_FLOAT32, _FLOAT32)
_SOME_BYTES = st.binary(max_size=24)
_COMPONENTS: dict[str, st.SearchStrategy[Any]] = {
    "b": st.integers(-0x80, 0x7F),
    "B": _UINT8,
    "h": _SINT16,
    "H": _UINT16,
    "I": _UINT32,
    "f": _FLOAT32,
}
_MIN_WORD_SIZE = 4


def colors() -> st.SearchStrategy[Rgba]:
    """RGBA8 colours."""
    return st.tuples(_UINT8, _UINT8, _UINT8, _UINT8)


def vtypes() -> st.SearchStrategy[VertexType]:
    """Any vertex type, reserved colour formats, morphing and screen-space ones included."""
    return st.builds(
        VertexType,
        texture=st.integers(0, 3),
        color=st.integers(0, 7),
        normal=st.integers(0, 3),
        position=st.integers(0, 3),
        weight=st.integers(0, 3),
        index=st.integers(0, 3),
        weight_count=st.integers(1, 8),
        morph_count=st.integers(1, 3),
        through=st.booleans(),
        spare=st.sampled_from([0, 1 << 13, 1 << 17, 1 << 21 | 1 << 22]),
    )


@st.composite
def ge_lists(draw: st.DrawFn) -> DisplayList:
    """A display list: any commands, then the RET or END that ends it."""
    opcode = st.integers(0, 0xFF).filter(lambda value: value not in (Opcode.RET, Opcode.END))
    commands = draw(st.lists(st.builds(Command, opcode, st.integers(0, 0xFFFFFF)), max_size=12))
    end = draw(st.sampled_from([Opcode.RET, Opcode.END]))
    return DisplayList([*commands, Command(end, draw(st.integers(0, 0xFFFFFF)))])


def _row(fld: Field) -> st.SearchStrategy[tuple[Any, ...]]:
    return st.tuples(*(_COMPONENTS[code] for code in fld.codes))


@st.composite
def vertex_buffers(draw: st.DrawFn, vtype: VertexType, count: int) -> Vertices:
    """`count` vertices of `vtype`, with alignment bytes that are not all zero now and then."""
    layout = vtype.layout
    rows = count * vtype.morph_count

    def column(fld: Field) -> list[tuple[Any, ...]]:
        return draw(st.lists(_row(fld), min_size=rows, max_size=rows))

    fields = [layout.weight, layout.texture, layout.color, layout.normal, layout.position]
    buffer = Vertices(vtype)
    if layout.weight:
        buffer.weight = column(layout.weight)
    if layout.texture:
        buffer.texture = column(layout.texture)
    if layout.color:
        buffer.color = draw(st.lists(_COMPONENTS[layout.color.codes], min_size=rows, max_size=rows))
    if layout.normal:
        buffer.normal = column(layout.normal)
    buffer.position = column(layout.position)
    gap = layout.size - sum(fld.size for fld in fields if fld is not None)
    if gap and rows and draw(st.booleans()):
        size = gap * rows
        buffer.padding = draw(st.binary(min_size=size, max_size=size).filter(any))
    return buffer


@st.composite
def blocks(draw: st.DrawFn, vtype: st.SearchStrategy[VertexType] | None = None) -> Block:
    """A display list with its vertices and indices; the vertices all get drawn."""
    vertex_type = draw(vtypes() if vtype is None else vtype)
    prims = draw(st.lists(st.tuples(st.sampled_from(list(Prim)), st.integers(0, 6)), max_size=3))
    total = sum(count for _, count in prims)
    indices: list[int] = []
    vertex_count = total
    if vertex_type.index and total:
        vertex_count = draw(st.integers(1, min(total, 8)))
        indices = draw(st.lists(st.integers(0, vertex_count - 1), min_size=total, max_size=total))
        indices[draw(st.integers(0, total - 1))] = vertex_count - 1
    elif vertex_type.index:
        vertex_count = 0
    draws: list[Command] = []
    for prim, count in prims:
        if draw(st.booleans()):
            draws.append(Command(Opcode.FFACE, draw(st.integers(0, 1))))
        draws.append(Command.prim(prim, count))
    return Block(
        block_commands(vertex_type, draws),
        draw(vertex_buffers(vertex_type, vertex_count)),
        indices,
    )


_MATERIALS = st.builds(Material, color=_UINT32, shadow=_UINT32, texture=_UINT8, reserved=_UINT32)
_BONE_SLOTS = st.lists(st.builds(BoneSlot, _UINT8, _UINT8), max_size=3)


@st.composite
def _pmo_meshes(
    draw: st.DrawFn,
    make_mesh: Callable[[list[Group], list[int], st.DrawFn], Mesh],
    ordered_remap: bool,
) -> tuple[list[Mesh], list[Material]]:
    """Meshes over a pool of blocks some groups share, and the material table."""
    pool = draw(st.lists(blocks(), min_size=1, max_size=2))
    materials = draw(st.lists(_MATERIALS, max_size=3))
    meshes: list[Mesh] = []
    next_material = 0
    for _ in range(draw(st.integers(0, 3))):
        groups = draw(
            st.lists(
                st.builds(Group, st.sampled_from(pool), _UINT8, _BONE_SLOTS),
                max_size=3,
            )
        )
        count = draw(st.integers(0, 3))
        if ordered_remap:
            remap = list(range(next_material, next_material + count))
            next_material += count
        else:
            remap = draw(st.lists(_UINT8, min_size=count, max_size=count))
        meshes.append(make_mesh(groups, remap, draw))
    return meshes, materials


def _mesh(groups: list[Group], remap: list[int], draw: st.DrawFn) -> Mesh:
    return Mesh(groups, remap, draw(_PAIR), draw(_UINT32), draw(_UINT32))


def _p3rd_mesh(groups: list[Group], remap: list[int], draw: st.DrawFn) -> Mesh:
    return P3rdMesh(
        groups,
        remap,
        draw(_PAIR),
        draw(_UINT32),
        draw(_UINT32),
        scale=draw(_VEC3),
        scale_fourth=draw(_FLOAT32),
        uv_offset=draw(_PAIR),
    )


@st.composite
def pmos(draw: st.DrawFn) -> Pmo:
    """MHFU models (version 1.0)."""
    meshes, materials = draw(_pmo_meshes(_mesh, ordered_remap=False))
    return Pmo(meshes, materials, draw(_VEC3), draw(_FLOAT32), draw(_SOME_BYTES))


@st.composite
def p3rd_pmos(draw: st.DrawFn) -> P3rdPmo:
    """MHP3rd models (version 102), with and without a remap table and companion file.

    A model with a companion file has a group: with none, the file would be empty and the model
    reads back inline."""
    remap_table = draw(st.booleans())
    meshes, materials = draw(_pmo_meshes(_p3rd_mesh, ordered_remap=not remap_table))
    external = draw(st.booleans()) and any(mesh.groups for mesh in meshes)
    return P3rdPmo(
        meshes,
        materials,
        draw(_VEC3),
        draw(_FLOAT32),
        b"" if external else draw(_SOME_BYTES),
        remap_table=remap_table,
        external=external,
        geometry_tail=draw(_SOME_BYTES) if external else b"",
    )


@st.composite
def skeletons(draw: st.DrawFn) -> Skeleton:
    """Skeletons of both games: MHFU's bone sections, MHP3rd's, and the two magics."""
    bones = draw(
        st.lists(
            st.builds(
                Bone,
                parent=_SINT32,
                child=_SINT32,
                sibling=_SINT32,
                scale=_VEC3,
                rotation=_VEC3,
                position=_VEC3,
                kind=_UINT16,
                link=_SINT32,
                stream=_UINT32,
                name=st.none() | st.binary(min_size=8, max_size=8),
            ),
            max_size=4,
        )
    )
    params = draw(st.lists(_UINT32, max_size=3))
    odd_count = draw(_UINT32.filter(lambda count: count != len(params)) | st.none())
    return Skeleton(
        bones,
        params,
        odd_count,
        draw(st.sampled_from([FU_MAGIC, P3RD_MAGIC])),
        draw(_SOME_BYTES),
    )


_KEYFRAMES = st.lists(st.builds(Keyframe, _SINT16, _SINT16, _SINT16, _SINT16), max_size=3)


@st.composite
def anims(
    draw: st.DrawFn,
    anim_type: type[AnimPack] | None = None,
    stream_count: int | None = None,
) -> AnimPack:
    """Animation packs of MHFU or MHP3rd (`anim_type`), 2, 4, 6 or 10 streams, clips shared."""
    kind = draw(st.sampled_from([FuAnim, P3rdAnim])) if anim_type is None else anim_type
    bit = st.integers(0, 0xFFF if kind is FuAnim else 0xFFFF)
    channels = st.lists(st.builds(Channel, bit, _KEYFRAMES), max_size=2)
    clips = st.builds(
        Clip,
        st.lists(st.builds(Track, channels), max_size=2),
        loop=_UINT32,
        loop_start=_FLOAT32,
    )
    pool = draw(st.lists(clips, max_size=3))
    slots = st.sampled_from([None, *pool]) if pool else st.just(None)
    count = draw(st.sampled_from([2, 4, 6, 10])) if stream_count is None else stream_count
    streams: list[Stream] = [draw(st.lists(slots, max_size=3)) for _ in range(count)]
    return kind(streams, draw(_SOME_BYTES))


@st.composite
def tmhs(draw: st.DrawFn) -> Tmh:
    """Texture banks of CLUT-indexed images, and now and then a direct-colour or DXT one."""
    images = []
    for _ in range(draw(st.integers(0, 3))):
        mode = draw(st.integers(0, 10))
        clut = None
        if 4 <= mode <= 7:
            clut_mode = draw(st.integers(0, 3))
            size = draw(st.integers(0, 8)) * (4 if clut_mode == 3 else 2)
            clut = draw(
                st.none() | st.just(Clut(clut_mode, draw(st.binary(min_size=size, max_size=size))))
            )
        images.append(
            TmhImage(
                mode,
                draw(st.integers(0, 64)),
                draw(st.integers(0, 64)),
                draw(st.binary(max_size=32)),
                clut,
                draw(_UINT32),
            )
        )
    return Tmh(images, draw(_UINT32), draw(_SOME_BYTES))


def _pick_align(draw: st.DrawFn, with_align: Callable[[int], Pac | Collision | Stage]) -> int:
    """An alignment a reader gives back: no coarser one lays the same entries out into the same
    bytes, and a container of empty entries only reads back at 4."""
    if not any(size for _, size in with_align(4).table()):
        return 4
    options = [
        align
        for align in (16, 8, 4)
        if all(
            with_align(coarser).to_bytes() != with_align(align).to_bytes()
            for coarser in (16, 8)
            if coarser > align
        )
    ]
    return draw(st.sampled_from(options))


@st.composite
def pacs(draw: st.DrawFn) -> Pac:
    """Containers of at least one entry, empty ones among them. Two alignments that lay the
    entries out alike are one model: the strategy keeps the one a reader picks."""
    pac = Pac(draw(st.lists(st.binary(max_size=40), min_size=1, max_size=4)), 4, draw(_SOME_BYTES))
    return replace(pac, align=_pick_align(draw, lambda align: replace(pac, align=align)))


@st.composite
def hits(draw: st.DrawFn) -> Hits:
    """A `HITS` collision chunk: a small grid, its cell lists and triangles."""
    grid = (draw(st.integers(0, 3)), draw(st.integers(0, 3)))
    flags = st.builds(TriFlags, _UINT8, _UINT8, _UINT16)
    tris = draw(st.lists(st.builds(Tri, flags, _VEC3, _VEC3, _VEC3, _VEC3, _FLOAT32), max_size=3))
    run = st.lists(st.integers(0, len(tris) - 1), max_size=3) if tris else st.just([])
    cells = draw(st.lists(run, min_size=grid[0] * grid[1], max_size=grid[0] * grid[1]))
    return Hits(grid, (draw(_UINT32), draw(_UINT32)), (draw(_SINT32), draw(_SINT32)), cells, tris)


@st.composite
def collisions(draw: st.DrawFn) -> Collision:
    """A PAC of `HITS` chunks; at least one, as a PAC of none does not read back."""
    collision = Collision(draw(st.lists(hits(), min_size=1, max_size=2)), 4, draw(_SOME_BYTES))
    return replace(
        collision, align=_pick_align(draw, lambda align: replace(collision, align=align))
    )


def environments() -> st.SearchStrategy[Environment]:
    """Stage entry 3."""
    return st.builds(
        Environment,
        _UINT16,
        st.lists(_UINT8, min_size=4, max_size=4),
        st.lists(_FLOAT32, min_size=2, max_size=2),
        st.binary(max_size=12),
    )


@st.composite
def stages(draw: st.DrawFn) -> Stage:
    """MHFU stages: terrain, textures, props, environment, parameters, collision and extras,
    placeholders (every entry empty) among them."""
    stage = Stage(
        terrain=draw(_SOME_BYTES),
        textures=draw(_SOME_BYTES),
        props=draw(_SOME_BYTES),
        environment=draw(st.none() | environments()),
        params=draw(_SOME_BYTES),
        collision=draw(st.none() | collisions()),
        extra=draw(st.lists(_SOME_BYTES, max_size=2)),
        tail=draw(_SOME_BYTES),
    )
    return replace(stage, align=_pick_align(draw, lambda align: replace(stage, align=align)))


@st.composite
def databins(draw: st.DrawFn) -> DataBin:
    """Decrypted DATA.BIN archives: files of whole blocks, exact sizes for some, junk in the
    table's last block (never one that reads as a size record)."""
    block_counts = draw(st.lists(st.integers(0, 2), max_size=4))
    if block_counts and not block_counts[-1]:
        block_counts[-1] = 1
    files = [
        draw(_SOME_BYTES)[: count * BLOCK].ljust(count * BLOCK, b"\0") for count in block_counts
    ]
    sizes = {}
    for file_id, count in enumerate(block_counts):
        if count and draw(st.booleans()):
            sizes[file_id] = draw(st.integers((count - 1) * BLOCK + 1, count * BLOCK))
    used = 4 * (len(files) + 1 + 2 * len(sizes))
    fill_size = -used % BLOCK
    junk = draw(st.binary(max_size=fill_size)) if fill_size >= _MIN_WORD_SIZE else b""
    if len(junk) >= _MIN_WORD_SIZE:
        junk = draw(st.integers(len(files), 0xFFFFFFFF)).to_bytes(4, "little") + junk[4:]
    return DataBin(files, sizes, junk.ljust(fill_size, b"\0"))


_SPECIAL_WORDS = (0, 1, 2, 0x7F, 0xFF, 0x100, 0x7FFF, 0xFFFF, 0x10000, 0x7FFFFFFF, 0xFFFFFFFF)


@st.composite
def byte_mutations(draw: st.DrawFn, data: bytes) -> bytes:
    """`data` after one to three edits: a bit flipped, a cut, an extension, or a 2 or 4 byte
    word overwritten (with a boundary value, a size near the length, or anything)."""
    out = bytearray(data)
    for _ in range(draw(st.integers(1, 3))):
        kind = draw(st.sampled_from(["flip", "cut", "grow", "word", "half"]))
        size = len(out)
        if kind == "grow" or not size:
            out += draw(st.binary(min_size=1, max_size=16))
        elif kind == "cut":
            del out[draw(st.integers(0, size - 1)) :]
        elif kind == "flip":
            out[draw(st.integers(0, size - 1))] ^= 1 << draw(st.integers(0, 7))
        else:
            width = 4 if kind == "word" else 2
            if size < width:
                continue
            at = draw(st.integers(0, (size - width) // width)) * width
            if draw(st.booleans()):
                at = draw(st.integers(0, size - width))
            value = draw(st.sampled_from([*_SPECIAL_WORDS, size, size + 1, size - 1]) | _UINT32)
            out[at : at + width] = (value % (1 << 8 * width)).to_bytes(width, "little")
    return bytes(out)
