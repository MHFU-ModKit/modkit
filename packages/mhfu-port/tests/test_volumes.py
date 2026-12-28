# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import numpy as np
import pytest
from mhfu_port.volumes import ALONG, AROUND, Bound, distance, place, reach, rows

ATTACK = np.array([[1.0, 2.0, 3.0], [7.0, 8.0, 9.0]])


def ball(x, y, z, radius):
    return rows([((x, y, z), (x, y, z), radius)])


def test_volumes_ride_joints_or_the_attack():
    turned = np.array([[0, 0, -1, 0], [0, 1, 0, 0], [1, 0, 0, 0], [100, 0, 0, 1]], float)
    joints = np.stack([np.eye(4), turned])
    placed = place(
        [
            Bound(1, (0, 0, 10), 0, (5, 0, 0), 30),
            Bound(AROUND, (10, 0, 0), AROUND, (10, 0, 0), 30),
            Bound(ALONG, (0, 0, 0), ALONG, (0, 0, 0), 30),
        ],
        joints,
        2.0,
        ATTACK,
    )
    assert placed.tolist() == [
        [110, 0, 0, 5, 0, 0, 60],
        [11, 2, 3, 11, 2, 3, 30],
        [1, 2, 3, 7, 8, 9, 30],
    ]


def test_distance_is_to_the_nearest_surface():
    volumes = np.concatenate([ball(0, 0, 0, 10), rows([((100, 0, 0), (200, 0, 0), 5)])])
    points = np.array([[0, 0, 0], [20, 0, 0], [150, 25, 0], [230, 0, 0]], float)
    assert distance(points, volumes).tolist() == [-10, 10, 20, 25]


def test_reach_is_what_one_hit_misses():
    small, large = [ball(0, 100, 0, 100)], [ball(0, 100, 0, 200)]
    assert reach(small, small) == 0
    assert reach(small, large) == reach(large, small) == pytest.approx(100, abs=25)
    assert reach([ball(0, 100, 0, 100)], [ball(300, 100, 0, 100)]) == pytest.approx(300, abs=25)


def test_reach_leaves_out_what_no_hunter_stands_in():
    ground = ball(0, 100, 0, 100)
    assert reach([ground], [np.concatenate([ground, ball(0, 2000, 0, 300)])]) == 0


def test_a_swing_is_all_its_frames():
    swing = [ball(x, 100, 0, 100) for x in (0, 100, 200)]
    assert reach(swing, swing[::-1]) == 0
    assert reach(swing, swing[:2]) == pytest.approx(100, abs=25)
