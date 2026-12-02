# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Round trips and malformed input for every binary format, over the models the strategies build."""

from collections.abc import Callable
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mhp_formats import FormatError, Pac, Skeleton, Tmh
from mhp_formats.databin import DataBin, Game, decrypt, encrypt
from mhp_formats.fu.anim import Anim as FuAnim
from mhp_formats.fu.stage import Collision, Hits, Stage
from mhp_formats.p3rd.anim import Anim as P3rdAnim
from mhp_formats.p3rd.pmo import Pmo as P3rdPmo
from mhp_formats.pac import walk
from mhp_formats.pmo import Pmo
from mhp_formats.psp.color import Color, from_rgba, pack, to_rgba, unpack
from mhp_formats.psp.ge import DisplayList
from mhp_formats.psp.swizzle import BLOCK_ROWS, swizzle, unswizzle
from mhp_formats.psp.vtype import VertexType, Vertices
from mhp_formats.strategies import (
    anims,
    blocks,
    collisions,
    colors,
    databins,
    ge_lists,
    hits,
    p3rd_pmos,
    pacs,
    pmos,
    skeletons,
    stages,
    tmhs,
    vertex_buffers,
    vtypes,
)
from modkit_testing.mutations import byte_mutations


def _inline(model: P3rdPmo) -> P3rdPmo:
    """The same model with its geometry in the file, which one reader call takes whole."""
    return replace(model, external=False, geometry_tail=b"")


CASES = {
    "pac": (Pac, pacs()),
    "pmo": (Pmo, pmos()),
    "p3rd_pmo": (P3rdPmo, p3rd_pmos().map(_inline)),
    "skeleton": (Skeleton, skeletons()),
    "fu_anim": (FuAnim, anims(FuAnim)),
    "p3rd_anim": (P3rdAnim, anims(P3rdAnim)),
    "tmh": (Tmh, tmhs()),
    "stage": (Stage, stages()),
    "collision": (Collision, collisions()),
    "hits": (Hits, hits()),
    "databin": (DataBin, databins()),
}
FORMATS = pytest.mark.parametrize(("fmt", "strategy"), CASES.values(), ids=list(CASES))


def _read_or_format_error(read: Callable[..., Any], *args: Any) -> None:
    """Any bytes either read or raise FormatError; no other exception, no hang."""
    try:
        read(*args)
    except FormatError:
        pass


@FORMATS
@given(data=st.data())
def test_round_trip(fmt: Any, strategy: Any, data: st.DataObject) -> None:
    model = data.draw(strategy)
    assert fmt.from_bytes(model.to_bytes()) == model


@FORMATS
@given(data=st.data())
def test_bytes_are_canonical(fmt: Any, strategy: Any, data: st.DataObject) -> None:
    raw = data.draw(strategy).to_bytes()
    assert fmt.from_bytes(raw).to_bytes() == raw


@FORMATS
@given(data=st.data())
def test_malformed_reads_or_raises(fmt: Any, strategy: Any, data: st.DataObject) -> None:
    raw = data.draw(strategy).to_bytes()
    _read_or_format_error(fmt.from_bytes, data.draw(byte_mutations(raw)))


@given(model=p3rd_pmos().filter(lambda pmo: pmo.external))
def test_p3rd_pmo_companion_round_trip(model: P3rdPmo) -> None:
    tables, geometry = model.to_bytes(), model.geometry_bytes()
    assert P3rdPmo.needs_geometry(tables)
    read = P3rdPmo.from_bytes(tables, geometry)
    assert read == model
    assert (read.to_bytes(), read.geometry_bytes()) == (tables, geometry)


@given(data=st.data())
def test_p3rd_pmo_companion_malformed(data: st.DataObject) -> None:
    model = data.draw(p3rd_pmos().filter(lambda pmo: pmo.external))
    tables = data.draw(byte_mutations(model.to_bytes()))
    geometry = data.draw(byte_mutations(model.geometry_bytes()))
    _read_or_format_error(P3rdPmo.from_bytes, tables, geometry)


@given(model=ge_lists())
def test_display_list_round_trip(model: DisplayList) -> None:
    raw = model.to_bytes()
    assert DisplayList.from_bytes(raw) == model


@given(data=st.data())
def test_display_list_malformed(data: st.DataObject) -> None:
    raw = data.draw(ge_lists()).to_bytes()
    mutated = data.draw(byte_mutations(raw))
    _read_or_format_error(lambda: list(DisplayList.from_bytes(mutated).draws(mutated, 0)))


@given(vtype=vtypes())
def test_vertex_type_word_round_trip(vtype: VertexType) -> None:
    assert VertexType.from_word(vtype.to_word()) == vtype


@given(data=st.data())
def test_vertices_round_trip(data: st.DataObject) -> None:
    vtype = data.draw(vtypes())
    count = data.draw(st.integers(0, 4))
    buffer = data.draw(vertex_buffers(vtype, count))
    raw = buffer.to_bytes()
    assert len(raw) == count * vtype.stride
    assert Vertices.from_bytes(raw, vtype, count) == buffer


@given(data=st.data())
def test_block_triangles_follow_the_draws(data: st.DataObject) -> None:
    block = data.draw(blocks(vtypes().filter(lambda vtype: vtype.index != 0)))
    assert all(
        0 <= vertex < len(block.vertices) for triangle in block.triangles() for vertex in triangle
    )


@given(colors(), st.sampled_from(Color))
def test_color_quantization_is_stable(rgba: tuple[int, int, int, int], fmt: Color) -> None:
    once = unpack(pack(rgba, fmt), fmt)
    assert unpack(pack(once, fmt), fmt) == once
    assert to_rgba(from_rgba(bytes(rgba), fmt), fmt) == bytes(once)


@given(st.integers(0, 0xFFFFFFFF), st.sampled_from(Color))
def test_packed_color_is_canonical(word: int, fmt: Color) -> None:
    bits = {Color.BGR5650: 16, Color.ABGR5551: 16, Color.ABGR4444: 16, Color.ABGR8888: 32}[fmt]
    word &= (1 << bits) - 1
    assert pack(unpack(word, fmt), fmt) == word


@given(st.integers(1, 4), st.integers(1, 3), st.data())
def test_swizzle_round_trip(pitch_blocks: int, bands: int, data: st.DataObject) -> None:
    pitch = 16 * pitch_blocks
    raw = data.draw(
        st.binary(min_size=pitch * BLOCK_ROWS * bands, max_size=pitch * BLOCK_ROWS * bands)
    )
    assert unswizzle(swizzle(raw, pitch), pitch) == raw


@settings(max_examples=10)
@given(model=databins(), game=st.sampled_from(Game))
def test_cipher_round_trip(model: DataBin, game: Game) -> None:
    pytest.importorskip("mhef")
    plain = model.to_bytes()
    assert decrypt(encrypt(plain, game), game) == plain


# real files: the same mutations of what the games ship, from the first blobs of each format

REAL_CASES = [
    ("mhfu_data", "pac", Pac),
    ("mhfu_data", "pmo", Pmo),
    ("mhfu_data", "skeleton", Skeleton),
    ("mhfu_data", "tmh", Tmh),
    ("mhfu_data", "fu_anim", FuAnim),
    ("mhfu_data", "stage", Stage),
    ("mhp3rd_data", "pac", Pac),
    ("mhp3rd_data", "p3rd_pmo", P3rdPmo),
    ("mhp3rd_data", "skeleton", Skeleton),
    ("mhp3rd_data", "tmh", Tmh),
    ("mhp3rd_data", "p3rd_anim", P3rdAnim),
]
_SAMPLE_STRIDE = 25
_SAMPLE_SIZE = 8
_MAX_BLOB = 1_000_000


@cache
def _real_blobs(data_dir: Path, fmt: Any) -> list[bytes]:
    """Up to `_SAMPLE_SIZE` blobs of `fmt` spread over the extracted files."""
    found: list[bytes] = []
    for path in sorted(data_dir.glob("file_*"))[::_SAMPLE_STRIDE]:
        for _, blob in walk(path.read_bytes()):
            if fmt.sniff(blob) and len(blob) <= _MAX_BLOB:
                found.append(blob)
        if len(found) >= _SAMPLE_SIZE:
            break
    return found[:_SAMPLE_SIZE]


@pytest.mark.parametrize(("fixture", "name", "fmt"), REAL_CASES)
def test_real_files_malformed(
    request: pytest.FixtureRequest, fixture: str, name: str, fmt: Any
) -> None:
    blobs = _real_blobs(request.getfixturevalue(fixture), fmt)
    assert blobs, name

    @settings(deadline=None)
    @given(st.sampled_from(blobs).flatmap(byte_mutations))
    def run(mutated: bytes) -> None:
        _read_or_format_error(fmt.from_bytes, mutated)

    run()
