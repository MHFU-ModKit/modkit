# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import numpy as np
import pytest
from mhfu_port import mesh, skin
from mhfu_port.data import Data
from mhfu_port.mesh import Part, Skinned
from mhp_formats import pmo
from mhp_formats.pac import Pac

# a spine along x (joints 0-3) and a limb up y (joints 4-5), forking at the root
BIND = [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (200.0, 0.0, 0.0), (300.0, 0.0, 0.0)]
BIND += [(0.0, 100.0, 0.0), (0.0, 200.0, 0.0)]
PARENTS = [-1, 0, 1, 2, 0, 4]
SCALE = (128.0, 128.0, 128.0)


def _part(positions, influences=None) -> Part:
    vertex_count = len(positions)
    influences = influences or [[(0, 1.0)]] * vertex_count
    return Part(list(positions), [], [(0.0, 0.0)] * vertex_count, [], [], influences, 0)


def _joints(row):
    return {joint for joint, _ in row}


def test_source():
    part = _part([(0.0, 0.0, 0.0)] * 3, [[(4, 0.5), (7, 0.5)], [(7, 1.0)], [(4, 0.0), (5, 1.0)]])
    (out,) = skin.source([part], {4: 1, 5: 3})
    assert out.part is part
    assert out.influences == [[(1, 1.0)], [(0, 1.0)], [(3, 1.0)]]


def test_source_cap():
    rows = [[(joint, 1.0)] for joint in range(10)] + [[(0, 1.0), (1, 1.0)]]
    (out,) = skin.source(
        [_part([(0.0, 0.0, 0.0)] * 11, rows)], {joint: joint for joint in range(10)}
    )
    assert len(mesh.palette(out)) == mesh.PALETTE
    assert out.influences[9] == [(0, 1.0)] and out.influences[10] == [(0, 0.5), (1, 0.5)]


def test_auto():
    (out,) = skin.auto([_part([(150.0, 5.0, 0.0)])], BIND, PARENTS)
    assert [joint for joint, _ in out.influences[0]] == [2, 1, 3]
    assert out.influences[0][0][1] > out.influences[0][1][1] == out.influences[0][2][1]
    assert sum(weight for _, weight in out.influences[0]) == pytest.approx(1.0)
    (out,) = skin.auto([_part([(150.0, 5.0, 0.0)])], BIND, PARENTS, exclude={2}, blend_count=1)
    assert out.influences == [[(1, 1.0)]]


def test_auto_inverse_weights():
    near_spine, near_limb_root = (150.0, 5.0, 0.0), (40.0, 5.0, 0.0)
    (out,) = skin.auto([_part([near_spine, near_limb_root])], BIND, PARENTS)
    gaps = [5.0, 2525.0**0.5, 2525.0**0.5]  # joints 2, then 1 and 3, by their segments
    inverse = [1.0 / (gap + 1e-3) for gap in gaps]
    first = dict(out.influences[0])
    assert first == pytest.approx(
        {joint: weight / sum(inverse) for joint, weight in zip((2, 1, 3), inverse, strict=True)}
    )
    assert out.influences[1][0][0] == 1  # a joint's segment runs to its parent


def test_auto_empty_part():
    outs = skin.auto([_part([]), _part([(150.0, 5.0, 0.0)])], BIND, PARENTS)
    assert outs[0].influences == [] and len(outs[1].influences) == 1


def test_auto_parent_out_of_range():
    (out,) = skin.auto([_part([(150.0, 0.0, 0.0)])], BIND[:2], [-1, 2], blend_count=1)
    assert out.influences == [[(1, 1.0)]]


def test_auto_region():
    limb = (0.0, 150.0, 0.0)
    (alone,) = skin.auto([_part([limb])], BIND, PARENTS, blend_count=1)
    assert alone.influences == [[(5, 1.0)]]
    spine = [(250.0, 1.0, 0.0), (260.0, 1.0, 0.0), (270.0, 1.0, 0.0)]
    (locked,) = skin.auto([_part([*spine, limb])], BIND, PARENTS)
    assert _joints(locked.influences[3]) <= {0, 1, 2, 3}


def test_weld():
    point = (50.0, 50.0, 0.0)
    far = [Skinned(_part([point]), [[(1, 1.0)]]), Skinned(_part([point]), [[(5, 1.0)]])]
    assert skin.weld(far, BIND) == 1
    assert [part.influences for part in far] == [[[(1, 1.0)]], [[(1, 1.0)]]]
    near = [Skinned(_part([point]), [[(1, 1.0)]]), Skinned(_part([point]), [[(2, 1.0)]])]
    assert skin.weld(near, BIND) == 0 and near[1].influences == [[(2, 1.0)]]
    one = [Skinned(_part([point, point]), [[(1, 1.0)], [(5, 1.0)]])]
    assert skin.weld(one, BIND) == 0


WELD_BIND = [(200.0 * joint, 0.0, 0.0) for joint in range(12)]
"""Joints 200 apart on a line: neighbours weld, two apart are past the spread."""
HERE = (50.0, 50.0, 0.0)


def _welded(groups, bind=WELD_BIND):
    """Weld `groups` (lists of `(position, row)`): the count and each group's rows after."""
    skinned = [
        Skinned(_part([at for at, _ in group]), [row for _, row in group]) for group in groups
    ]
    return skin.weld(skinned, bind), [part.influences for part in skinned]


def _pair(row_first, row_second, at=HERE):
    return [[(at, row_first)], [(at, row_second)]]


def _apart(spread):
    return _pair([(0, 1.0)], [(1, 1.0)]), [(0.0, 0.0, 0.0), (spread, 0.0, 0.0)]


def _cells(axis, flipped):
    """Two vertices 0.2 apart in grid cells 0 and 1 along `axis`."""
    low, high = [0.0] * 3, [0.0] * 3
    low[axis], high[axis] = 0.9, 1.1
    first, second = (high, low) if flipped else (low, high)
    return [[(tuple(first), [(0, 1.0)])], [(tuple(second), [(1, 1.0)])]]


def _gap(gap):
    return [[((0.0, 0.0, 0.0), [(0, 1.0)])], [((gap, 0.0, 0.0), [(1, 1.0)])]]


WELD_COUNTS = {
    "spread 150": (*_apart(150.0), 1),
    "spread 149": (*_apart(149.0), 0),
    "spread 300": (*_apart(300.0), 1),
    "spread 301": (*_apart(301.0), 0),
    "gap at epsilon": (_gap(skin.WELD_EPS), WELD_BIND, 1),
    "gap past epsilon": (_gap(skin.WELD_EPS + 0.01), WELD_BIND, 0),
    "faint share": (_pair([(1, 1.0)], [(2, 0.005)]), WELD_BIND, 0),
    "share at the faint limit": (_pair([(1, 1.0)], [(2, 0.01)]), WELD_BIND, 0),
    "share past it": (_pair([(1, 1.0)], [(2, 0.02)]), WELD_BIND, 1),
    "one dominant joint": (_pair([(1, 1.0)], [(1, 0.6), (2, 0.4)]), WELD_BIND, 0),
    "no such joint": (_pair([(1, 0.5), (2, 0.5)], [(12, 1.0)]), WELD_BIND, 0),
    "joint 0 counts": (_pair([(0, 1.0)], [(1, 1.0)]), WELD_BIND, 1),
}
for _axis in range(3):
    for _flipped in (False, True):
        WELD_COUNTS[f"cells axis {_axis} flipped {_flipped}"] = (
            _cells(_axis, _flipped),
            WELD_BIND,
            1,
        )


@pytest.mark.parametrize("case", WELD_COUNTS)
def test_weld_count(case):
    groups, bind, count = WELD_COUNTS[case]
    assert _welded(groups, bind)[0] == count


def test_weld_heaviest_joint():
    count, rows = _welded(_pair([(1, 0.6), (2, 0.4)], [(2, 1.0)]))
    assert count == 1 and rows == [[[(2, 1.0)]], [[(2, 1.0)]]]


def test_weld_skips_clusters():
    def at(index):
        return (10.0 * index, 0.0, 0.0)

    def rest(joints, y):
        return [((5000.0 + 10.0 * joint, y, 0.0), [(joint, 1.0)]) for joint in joints]

    first = [
        (at(0), [(0, 1.0)]),  # alone in its cell
        (at(1), [(2, 1.0)]),  # one joint
        (at(2), [(2, 1.0)]),  # joints 400 apart
        (at(3), [(0, 1.0)]),  # both groups' palettes are full
        (at(4), [(2, 1.0)]),  # welds
        (at(5), [(2, 1.0)]),  # welds
        *rest(range(3, 9), 0.0),
    ]
    second = [
        (at(1), [(2, 1.0)]),
        (at(2), [(4, 1.0)]),
        (at(3), [(1, 1.0)]),
        (at(4), [(3, 1.0)]),
        (at(5), [(3, 1.0)]),
        *rest(range(5, 9), 300.0),
    ]
    count, rows = _welded([first, second])
    assert count == 2
    assert rows[0] == [row for _, row in first]
    assert rows[1] == [row for _, row in second[:3]] + [[(2, 1.0)]] * 2 + [
        row for _, row in second[5:]
    ]


def _host() -> pmo.Pmo:
    quad = [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (0.0, 0.0, 100.0), (100.0, 0.0, 100.0)]
    part = Part(quad, [], [(0.0, 0.0)] * 4, [], [(0, 1, 2), (2, 1, 3)], [], 0)
    return mesh.build(
        [Skinned(part, [[(1, 1.0)], [(2, 1.0)], [(1, 1.0)], [(2, 1.0)]])], SCALE, tip=None
    )


def test_transfer():
    part = _part([(50.0, 10.0, 50.0), (25.0, -5.0, 0.0), (-20.0, 0.0, -20.0)])
    (out,) = skin.transfer([part], _host(), PARENTS)
    assert [dict(row) for row in out.influences] == [
        pytest.approx({1: 0.5, 2: 0.5}),
        pytest.approx({1: 0.75, 2: 0.25}),
        {1: 1.0},
    ]
    (dead,) = skin.transfer([part], _host(), PARENTS, dead={2})
    assert [dict(row) for row in dead.influences] == [pytest.approx({1: 1.0})] * 3


def test_transfer_tilted():
    corners = [(0.0, 0.0, 0.0), (100.0, 0.0, 30.0), (0.0, 80.0, 40.0)]
    far = [(1000.0, 1000.0, 1000.0), (1100.0, 1000.0, 1000.0), (1000.0, 1100.0, 1000.0)]
    part = Part(corners + far, [], [(0.0, 0.0)] * 6, [], [(0, 1, 2), (3, 4, 5)], [], 0)
    host_rows = [[(0, 1.0)], [(2, 1.0)], [(3, 1.0)]] + [[(5, 1.0)]] * 3
    host = mesh.build([Skinned(part, host_rows)], (2048.0,) * 3, tip=None)
    normal = np.cross(np.subtract(corners[1], corners[0]), np.subtract(corners[2], corners[0]))
    onto = np.dot((0.2, 0.5, 0.3), corners) + 5.0 * normal / np.linalg.norm(normal)
    (out,) = skin.transfer([_part([tuple(onto)])], host, PARENTS)
    assert dict(out.influences[0]) == pytest.approx({0: 0.2, 2: 0.5, 3: 0.3}, abs=0.02)


def test_transfer_flat():
    line = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)]
    part = Part(line, [], [(0.0, 0.0)] * 3, [], [(0, 1, 2)], [], 0)
    host = mesh.build([Skinned(part, [[(0, 1.0)]] * 3)], SCALE, tip=None)
    with pytest.raises(ValueError, match="area"):
        skin.transfer([_part([(0.0, 0.0, 0.0)])], host, PARENTS)


@pytest.mark.parametrize("model", [5248, 5339])
def test_game(data: Data, model: int):
    donor = mesh.donor(data.p3rd.read(model), data.p3rd.read(model + 1))
    parts = mesh.parts(donor)
    host = pmo.Pmo.from_bytes(Pac.from_bytes(data.mhfu.read(6185)).entries[1])
    moved = skin.transfer(parts, host, [])
    assert all(len(mesh.palette(part)) <= mesh.PALETTE for part in moved)
    assert all(
        sum(weight for _, weight in row) == pytest.approx(1.0)
        for part in moved
        for row in part.influences
    )


CORNER = [np.array([[0.0, 0.0, 0.0]]), np.array([[4.0, 0.0, 0.0]]), np.array([[0.0, 4.0, 0.0]])]


@pytest.mark.parametrize(
    ("point", "want"),
    [
        ((1.0, 1.0, 5.0), (0.5, 0.25, 0.25)),  # above the inside
        ((-1.0, -1.0, 0.0), (1, 0, 0)),
        ((5.0, -1.0, 0.0), (0, 1, 0)),
        ((-1.0, 5.0, 0.0), (0, 0, 1)),
        ((2.0, -3.0, 0.0), (0.5, 0.5, 0)),  # beside the first edge
        ((3.0, 3.0, 0.0), (0, 0.5, 0.5)),  # beside the far edge
        ((-2.0, 2.0, 0.0), (0.5, 0, 0.5)),  # beside the third edge
        ((4.0, 0.0, 0.0), (0, 1, 0)),
    ],
)
def test_closest_bary(point, want):
    got = skin._closest_bary(np.array([point]), *CORNER)
    assert got.shape == (1, 1, 3)
    assert np.allclose(got[0, 0], want)


@pytest.mark.parametrize("scale", [1.0, 0.05])
def test_closest_bary_is_minimal(scale):
    rng = np.random.default_rng(7)
    triangles = rng.uniform(-5, 5, (6, 3, 3)) * scale
    points = rng.uniform(-8, 8, (40, 3)) * scale
    got = skin._closest_bary(points, triangles[:, 0], triangles[:, 1], triangles[:, 2])
    assert got.shape == (40, 6, 3)
    assert np.allclose(got.sum(-1), 1.0) and (got >= -1e-9).all()
    steps = np.linspace(0, 1, 21)
    grid = np.array(
        [(left, mid, 1 - left - mid) for left in steps for mid in steps if left + mid <= 1 + 1e-9]
    )
    for triangle_index, corners in enumerate(triangles):
        nearest = np.linalg.norm(points[:, None] - grid @ corners, axis=-1).min(1)
        found = np.linalg.norm(points - got[:, triangle_index] @ corners, axis=-1)
        assert (found <= nearest + 1e-9 * scale).all()


def test_closest_bary_collapsed():
    corner = np.array([[1.0, 2.0, 3.0]])
    got = skin._closest_bary(np.array([[5.0, 2.0, 3.0]]), corner, corner, corner)
    assert np.allclose(got[0, 0], (1, 0, 0))


def test_live_ancestor():
    parents = [-1, 0, 1, 2]
    assert skin._live_ancestor(3, parents, {3, 2}) == 1
    assert skin._live_ancestor(3, parents, {3, 2, 1}) == 0
    assert skin._live_ancestor(3, parents, {3, 2, 1, 0}) == 3  # none lives: the joint itself
    assert skin._live_ancestor(3, parents, set()) == 3
    assert skin._live_ancestor(2, [1, 2, 1, 2], {2, 1}) == 2  # a loop is cut


def test_cap():
    rows = [[(joint, 1.0)] for joint in range(skin.PALETTE + 1)]
    rows += [[(joint, 1.0)] for joint in range(skin.PALETTE)] + [[(0, 0.5), (skin.PALETTE, 0.5)]]
    kept = skin._cap(rows)
    assert kept[-1] == [(0, 1.0)]  # its second joint fell out
    assert kept[skin.PALETTE] == [(0, 1.0)]  # a vertex left with none goes to the heaviest
    assert kept[:3] == [[(0, 1.0)], [(1, 1.0)], [(2, 1.0)]]
    assert skin._cap([[(5, 2.0)], [(5, 1.0), (6, 3.0)]]) == [[(5, 1.0)], [(5, 0.25), (6, 0.75)]]


def test_seg_dist2():
    start = np.array([[0.0, 0.0, 0.0], [5.0, 5.0, 5.0]])
    end = np.array([[10.0, 0.0, 0.0], [5.0, 5.0, 5.0]])  # the second has no length
    points = np.array([[4.0, 3.0, 0.0], [-3.0, 4.0, 0.0], [14.0, 0.0, 3.0], [5.0, 5.0, 8.0]])
    want = [[9.0, 30.0], [25.0, 90.0], [25.0, 110.0], [89.0, 9.0]]
    assert skin._seg_dist2(points, start, end) == pytest.approx(np.array(want))
