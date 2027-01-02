# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import numpy as np
import pytest
from mhfu_port.ground import Ground


def ground(*places, height=1000.0, flip=False):
    """A wall across x = 0 from z = 0 to 1000, its two triangles wound either way."""
    low, high = (0.0, -height, 0.0), (0.0, height, 1000.0)
    corners = [
        [low, (0.0, height, 0.0), high],
        [low, high, (0.0, -height, 1000.0)],
    ]
    if flip:
        corners = [each[::-1] for each in corners]
    return Ground(places, np.array(corners), np.array([[1.0, 0, 0]] * 2), np.zeros(2))


@pytest.mark.parametrize("flip", [False, True])
def test_a_wall_hides(flip):
    starts = [(-500.0, 0.0, 500.0), (-500.0, 0.0, 2500.0)]
    ends = [(500.0, 0.0, 500.0), (-900.0, 0.0, 500.0), (500.0, 0.0, 1600.0)]
    assert ground(flip=flip).sees(starts, ends).tolist() == [[False, True, True], [True] * 3]


def test_the_line_lies_over_a_low_wall():
    over = ([(-500.0, 0.0, 500.0)], [(500.0, 0.0, 500.0)])
    assert ground(height=99.0).sees(*over).all() and not ground(height=101.0).sees(*over).any()


def test_a_walk_climbs_little_and_drops_far():
    low, high = (-2000.0, 0.0, 0.0), (-1000.0, 400.0, 0.0)
    assert ground().walks([low, high], [low, high]).tolist() == [[True, False], [True, True]]


def test_a_route_goes_round_the_wall():
    """From place to place, the nearest to its end first; a place with no way has none."""
    behind, beside, ledge = (-500.0, 0.0, 500.0), (0.0, 0.0, 1100.0), (-500.0, 900.0, 1100.0)
    pit = (-500.0, -900.0, 1100.0)
    places = (behind, beside, ledge, pit)
    assert ground(*places).route((500.0, 0.0, 500.0), places) == {1: [1], 0: [1, 0], 2: [1, 2]}


def test_only_places_on_the_floor_count(data):
    floor, air = (9159.0, 0.0, 12784.0), (9159.0, 3000.0, 12784.0)
    assert Ground.for_area(data.mhfu, 96, [floor, air, floor, (0.0, 0.0, 0.0)]).places == (floor,)
