# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import random
from collections import Counter

import pytest
from mhp_formats.psp.ge import Prim, triangles
from mhp_formats.psp.strip import Stripper


def _grid(width, height):
    """A w x h grid of quads, two triangles each, all wound alike."""
    tris = []
    for y in range(height):
        for x in range(width):
            top_left, top_right = y * (width + 1) + x, y * (width + 1) + x + 1
            bottom_left, bottom_right = top_left + width + 1, top_right + width + 1
            tris += [(top_left, bottom_left, top_right), (top_right, bottom_left, bottom_right)]
    return tris


def _canon(tri):
    lowest = tri.index(min(tri))
    return tri[lowest:] + tri[:lowest]


@pytest.mark.parametrize("face_order", [0, 1])
@pytest.mark.parametrize("cap", [3, 4, 5, 8, 1000])
def test_strips(cap, face_order):
    source = _grid(7, 5)
    rnd = random.Random(cap)
    rnd.shuffle(source)
    stripper = Stripper(source)
    drawn = []
    while len(stripper):
        strip = stripper.strip(cap, face_order)
        assert 3 <= len(strip) <= cap
        drawn += triangles(Prim.TRIANGLE_STRIP, strip, face_order)
    assert Counter(map(_canon, drawn)) == Counter(map(_canon, source))
    assert stripper.strip(cap) == []


def _fans(quads):
    """Quads as an OBJ writes them: (a, b, c), (a, c, d), each fanned from its first corner."""
    return [
        triangle
        for top_left, top_right, bottom_left, bottom_right in quads
        for triangle in ((top_left, top_right, bottom_left), (top_left, bottom_left, bottom_right))
    ]


BOX = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]


@pytest.mark.parametrize("face_order", [0, 1])
def test_fanned_quads_join(face_order):
    source = _fans(BOX)
    stripper = Stripper(source)
    strips = []
    while len(stripper):
        strips.append(stripper.strip(4, face_order))
    assert len(strips) == 6 and all(len(strip) == 4 for strip in strips)
    drawn = [
        triangle
        for strip in strips
        for triangle in triangles(Prim.TRIANGLE_STRIP, strip, face_order)
    ]
    assert Counter(map(_canon, drawn)) == Counter(map(_canon, source))


def test_rotation_only_when_it_helps():
    assert Stripper([(0, 1, 2)]).strip(10) == [0, 1, 2]
    assert Stripper([(0, 1, 2), (0, 2, 3)]).strip(10) in ([1, 2, 0, 3], [2, 0, 1, 3])


def test_strips_chain():
    stripper = Stripper(_grid(10, 1))
    assert len(stripper.strip(22)) == 22


@pytest.mark.parametrize("face_order", [0, 1])
def test_loose(face_order):
    source = _grid(3, 3)
    stripper = Stripper(source)
    drawn = []
    while len(stripper):
        got = stripper.loose(4, face_order)
        assert 1 <= len(got) <= 4
        drawn += triangles(
            Prim.TRIANGLES, [vertex for triangle in got for vertex in triangle], face_order
        )
    assert Counter(map(_canon, drawn)) == Counter(map(_canon, source))
    assert stripper.loose(4) == []


def test_mixed():
    source = _grid(6, 6) + [(0, 0, 1), (5, 6, 5)]  # degenerate ones too
    rnd = random.Random(3)
    stripper = Stripper(source)
    drawn = []
    while len(stripper):
        if rnd.random() < 0.4:
            drawn += stripper.loose(rnd.randint(1, 3))
        else:
            drawn += triangles(Prim.TRIANGLE_STRIP, stripper.strip(rnd.randint(3, 9)))
    assert sorted(map(sorted, drawn)) == sorted(map(sorted, source))


def test_degenerate():
    stripper = Stripper([(0, 1, 2), (2, 2, 1)])
    assert stripper.strip(10) == [0, 1, 2]
    assert stripper.strip(10) == [2, 2, 1]


def test_short_cap():
    stripper = Stripper(_grid(1, 1))
    assert stripper.strip(2) == []
    assert len(stripper) == 2
