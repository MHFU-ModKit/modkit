# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Binding the donor's vertices to the output joints, three ways: the donor's own weights, a guess
from the bind pose, or the weights of the host's own model where the two overlap."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Collection, Mapping, Sequence

import numpy as np
import numpy.typing as npt
from mhp_formats import Vec3, pmo
from mhp_formats.pmo import Influence

from .mesh import PALETTE, Part, Skinned

__all__ = ["auto", "source", "transfer", "weld"]

Array = npt.NDArray[np.float64]
Rows = list[list[Influence]]
Corners = tuple[list[Influence], list[Influence], list[Influence]]

REGION_HOPS = 3
"""How far along the tree `auto` lets a part reach from its dominant joint: a whole limb or tail,
never across the spine's fork into another."""
WELD_EPS = 1.5
"""Model units within which `weld` counts vertices as one."""
_CELL = 2.0
"""`weld`'s grid; at least `WELD_EPS`, so a vertex's neighbours are in the 27 cells around it."""
_FAINT = 0.01
"""A weight `weld` does not count towards the shared joint."""
_SOFT = 1e-3
"""Model units added to `auto`'s distances, so a vertex on a joint gets a finite weight."""
_CHUNK = 32
"""Vertices `transfer` measures against the host's surface at once."""


def source(parts: Sequence[Part], joint_of: Mapping[int, int]) -> list[Skinned]:
    """The donor's own weights: each donor bone through `joint_of` (a bone missing there drops
    and its weight goes to the vertex's others), each group capped at the palette's most
    weighted joints."""
    out = []
    for part in parts:
        rows = []
        for row in part.influences:
            acc: dict[int, float] = {}
            for bone, weight in row:
                joint = joint_of.get(bone, -1) if bone >= 0 and weight else -1
                if joint >= 0:
                    acc[joint] = acc.get(joint, 0.0) + weight
            rows.append(_normalised(acc))
        out.append(Skinned(part, _cap(rows)))
    return out


def auto(
    parts: Sequence[Part],
    bind: Sequence[Vec3],
    parents: Sequence[int],
    *,
    exclude: Collection[int] = (),
    blend_count: int = 3,
) -> list[Skinned]:
    """A guess from the bind pose: each vertex blends its `blend_count` nearest joint segments by
    inverse distance, among the joints near its part's dominant one, never an `exclude` one.
    `bind` and `parents` are per output joint, `bind` in model units."""
    joints = np.asarray(bind, dtype=np.float64)
    joint_count = len(joints)
    live = np.array([joint for joint in range(joint_count) if joint not in exclude], dtype=np.int64)
    ends = np.array(
        [
            joints[parent] if 0 <= parent < joint_count else joints[joint]
            for joint, parent in enumerate(parents)
        ]
    )
    region_of = _neighborhoods(parents, REGION_HOPS)
    out = []
    for part in parts:
        if not part.positions:
            out.append(Skinned(part, []))
            continue
        squared_distances = _seg_dist2(
            np.asarray(part.positions, dtype=np.float64), joints[live], ends[live]
        )
        order = np.argsort(squared_distances, axis=1, kind="stable")
        nearest = [int(joint) for joint in live[order[:, 0]]]
        region = region_of[Counter(nearest).most_common(1)[0][0]]
        rows = []
        for dist, rank in zip(squared_distances, order, strict=True):
            ranked = [(float(dist[candidate]), int(live[candidate])) for candidate in rank]
            # the dominant joint is in its region, so `near` is never empty
            near = [
                (squared_distance, joint) for squared_distance, joint in ranked if joint in region
            ][:blend_count] or ranked[:1]  # pragma: no mutate
            inverse_weights = [
                (joint, 1.0 / (math.sqrt(squared_distance) + _SOFT))
                for squared_distance, joint in near
            ]
            # weights are positive, so the sum is never 0
            total = sum(weight for _, weight in inverse_weights) or 1.0  # pragma: no mutate
            rows.append([(joint, weight / total) for joint, weight in inverse_weights])
        out.append(Skinned(part, _cap(rows)))
    return out


def weld(
    skinned: Sequence[Skinned],
    bind: Sequence[Vec3],
    *,
    min_bonedist: float = 150.0,
    max_bonedist: float = 300.0,
) -> int:
    """Close the tears `auto` leaves: vertices that coincide across groups but ride joints
    `min_bonedist`..`max_bonedist` apart all go to one shared joint. In place; returns how many
    clusters it welded.

    The spread is between the vertices' dominant joints; past `max_bonedist` it is a membrane
    that stretches without tearing (a wing root), and welding it would stiffen it.
    """
    items = [
        (group_index, vertex_index, position)
        for group_index, skinned_part in enumerate(skinned)
        for vertex_index, position in enumerate(skinned_part.part.positions)
    ]
    used = [
        {joint for row in skinned_part.influences for joint, share in row if share and joint >= 0}
        for skinned_part in skinned
    ]
    grid: dict[tuple[int, int, int], list[int]] = {}
    for item_index, (_, _, position) in enumerate(items):
        grid.setdefault(_cell(position), []).append(item_index)
    visited: set[int] = set()
    welded = 0
    for item_index, (_, _, position) in enumerate(items):
        if item_index in visited:
            continue
        cell_x, cell_y, cell_z = _cell(position)
        # the 27 cells are symmetric: a mirrored or wider offset finds the same pairs
        cluster = [item_index] + [
            joint
            for delta_x in (-1, 0, 1)  # pragma: no mutate
            for delta_y in (-1, 0, 1)  # pragma: no mutate
            for delta_z in (-1, 0, 1)  # pragma: no mutate
            for joint in grid.get((cell_x + delta_x, cell_y + delta_y, cell_z + delta_z), [])
            if joint != item_index
            and joint not in visited
            and _dist(items[joint][2], position) <= WELD_EPS
        ]
        groups = {items[member][0] for member in cluster}
        if len(groups) < 2:
            continue
        weight: dict[int, float] = {}
        dominant = []
        for member in cluster:
            row = skinned[items[member][0]].influences[items[member][1]]
            for joint, share in row:
                if share > _FAINT and 0 <= joint < len(bind):
                    weight[joint] = weight.get(joint, 0.0) + share
            if row:
                top = max(row, key=lambda joint_weight: joint_weight[1])[0]
                if 0 <= top < len(bind):
                    dominant.append(top)
        if len(weight) < 2 or len(set(dominant)) < 2:
            continue
        spread = max(_dist(bind[first], bind[second]) for first in dominant for second in dominant)
        if not min_bonedist <= spread <= max_bonedist:
            continue
        shared = next(
            (
                joint
                for joint, _ in sorted(weight.items(), key=lambda joint_weight: -joint_weight[1])
                if all(
                    joint in used[group_index] or len(used[group_index]) < PALETTE
                    for group_index in groups
                )
            ),
            None,
        )
        if shared is None:
            continue
        for member in cluster:
            group_index, vertex_index, _ = items[member]
            skinned[group_index].influences[vertex_index] = [(shared, 1.0)]
            used[group_index].add(shared)
            visited.add(member)
        welded += 1
    return welded


def transfer(
    parts: Sequence[Part],
    host: pmo.Pmo,
    parents: Sequence[int],
    *,
    dead: Collection[int] = (),
) -> list[Skinned]:
    """The host model's own weights, sampled at the closest point of its surface. A `dead`
    joint (one the animation leaves at rest) hands its weight to its nearest live ancestor."""
    first_corners, second_corners, third_corners, corners = _surface(host)
    dead = set(dead)
    out = []
    for part in parts:
        rows = []
        points = np.asarray(part.positions, dtype=np.float64).reshape(-1, 3)
        for chunk_start in range(0, len(points), _CHUNK):
            chunk = points[chunk_start : chunk_start + _CHUNK]
            bary = _closest_bary(chunk, first_corners, second_corners, third_corners)
            closest = (
                bary[..., 0:1] * first_corners
                + bary[..., 1:2] * second_corners
                + bary[..., 2:3] * third_corners
            )
            nearest = np.argmin(((chunk[:, None, :] - closest) ** 2).sum(-1), axis=1)
            for point_index, triangle in enumerate(nearest):
                acc: dict[int, float] = {}
                for row, share in zip(corners[triangle], bary[point_index, triangle], strict=True):
                    if share <= 0:
                        continue
                    for joint, weight in row:
                        if weight and joint >= 0:
                            ancestor = _live_ancestor(joint, parents, dead) if dead else joint
                            acc[ancestor] = acc.get(ancestor, 0.0) + float(share) * weight
                rows.append(_normalised(acc))
        out.append(Skinned(part, _cap(rows)))
    return out


def _normalised(acc: dict[int, float]) -> list[Influence]:
    """The weights summing to one; weight 1 on joint 0 when there are none."""
    acc = acc or {0: 1.0}
    total = sum(acc.values()) or 1.0
    return [(joint, weight / total) for joint, weight in acc.items()]


def _cap(rows: Rows) -> Rows:
    """Keep the group's `PALETTE` most weighted joints and renormalise each vertex over them; a
    vertex left with none goes whole to the heaviest."""
    total: dict[int, float] = {}
    for row in rows:
        for joint, weight in row:
            total[joint] = total.get(joint, 0.0) + weight
    kept = [
        joint
        for joint, _ in sorted(total.items(), key=lambda joint_weight: -joint_weight[1])[:PALETTE]
    ]
    out = []
    for row in rows:
        inside = [(joint, weight) for joint, weight in row if joint in kept] or [(kept[0], 1.0)]
        weight_sum = sum(weight for _, weight in inside) or 1.0
        out.append([(joint, weight / weight_sum) for joint, weight in inside])
    return out


def _neighborhoods(parents: Sequence[int], hops: int) -> list[set[int]]:
    """Per joint, the joints within `hops` edges of the tree, itself included."""
    joint_count = len(parents)
    adjacent: list[set[int]] = [set() for _ in range(joint_count)]
    for index, parent in enumerate(parents):
        if 0 <= parent < joint_count:
            adjacent[index].add(parent)
            adjacent[parent].add(index)
    out = []
    for index in range(joint_count):
        seen, frontier = {index}, {index}
        for _ in range(hops):
            frontier = {
                neighbour for frontier_joint in frontier for neighbour in adjacent[frontier_joint]
            } - seen
            seen |= frontier
        out.append(seen)
    return out


def _seg_dist2(points: Array, segment_start: Array, segment_end: Array) -> Array:
    """Squared distance of each point (n, 3) to each segment a-b (m, 3): (n, m). A segment of no
    length is its point a."""
    direction = segment_end - segment_start
    length2 = (
        direction[:, 0] * direction[:, 0]
        + direction[:, 1] * direction[:, 1]
        + direction[:, 2] * direction[:, 2]
    )
    start_to_point = points[:, None, :] - segment_start[None, :, :]
    along = (
        start_to_point[..., 0] * direction[:, 0]
        + start_to_point[..., 1] * direction[:, 1]
        + start_to_point[..., 2] * direction[:, 2]
    )
    point = length2 < 1e-9
    fraction = np.clip(along / np.where(point, 1.0, length2), 0.0, 1.0)
    fraction = np.where(point, 0.0, fraction)
    closest = segment_start[None, :, :] + fraction[..., None] * direction[None, :, :]
    off = points[:, None, :] - closest
    squared: Array = off[..., 0] ** 2 + off[..., 1] ** 2 + off[..., 2] ** 2
    return squared


def _cell(point: Vec3) -> tuple[int, int, int]:
    return round(point[0] / _CELL), round(point[1] / _CELL), round(point[2] / _CELL)


def _dist(first: Vec3, second: Vec3) -> float:
    return float(
        ((first[0] - second[0]) ** 2 + (first[1] - second[1]) ** 2 + (first[2] - second[2]) ** 2)
        ** 0.5
    )


def _surface(host: pmo.Pmo) -> tuple[Array, Array, Array, list[Corners]]:
    """The host's triangles as corner arrays (t, 3) and each corner's influences; triangles of
    no area are left out."""
    corners_at: list[tuple[Vec3, Vec3, Vec3]] = []
    corners: list[Corners] = []
    for group_index in range(len(host.groups())):
        positions, influences = host.positions(group_index), host.influences(group_index)
        for tri in host.triangles(group_index):
            corners_at.append((positions[tri[0]], positions[tri[1]], positions[tri[2]]))
            corners.append((influences[tri[0]], influences[tri[1]], influences[tri[2]]))
    abc = np.asarray(corners_at, dtype=np.float64).reshape(-1, 3, 3)
    first_edge, second_edge = abc[:, 1] - abc[:, 0], abc[:, 2] - abc[:, 0]
    cross = np.stack(
        [
            first_edge[:, 1] * second_edge[:, 2] - first_edge[:, 2] * second_edge[:, 1],
            first_edge[:, 2] * second_edge[:, 0] - first_edge[:, 0] * second_edge[:, 2],
            first_edge[:, 0] * second_edge[:, 1] - first_edge[:, 1] * second_edge[:, 0],
        ],
        axis=1,
    )
    area = (cross[:, 0] ** 2 + cross[:, 1] ** 2 + cross[:, 2] ** 2) >= 1e-6
    if not area.any():
        raise ValueError("the host model has no triangle with an area")
    keep = np.flatnonzero(area)
    return abc[keep, 0], abc[keep, 1], abc[keep, 2], [corners[triangle] for triangle in keep]


def _closest_bary(point: Array, first: Array, second: Array, third: Array) -> Array:
    """Barycentric coordinates (n, t, 3) of the point of each triangle closest to each point:
    Ericson's ClosestPtPointTriangle (Real-Time Collision Detection 5.1.5), vectorised."""
    first_edge, second_edge = second - first, third - first
    to_first, to_second, to_third = (
        point[:, None] - first,
        point[:, None] - second,
        point[:, None] - third,
    )
    first_edge_at_first, second_edge_at_first = (
        (first_edge * to_first).sum(-1),
        (second_edge * to_first).sum(-1),
    )
    first_edge_at_second, second_edge_at_second = (
        (first_edge * to_second).sum(-1),
        (second_edge * to_second).sum(-1),
    )
    first_edge_at_third, second_edge_at_third = (
        (first_edge * to_third).sum(-1),
        (second_edge * to_third).sum(-1),
    )
    area_first, area_second, area_third = (
        first_edge_at_second * second_edge_at_third - first_edge_at_third * second_edge_at_second,
        first_edge_at_third * second_edge_at_first - first_edge_at_first * second_edge_at_third,
        first_edge_at_first * second_edge_at_second - first_edge_at_second * second_edge_at_first,
    )
    denom = area_first + area_second + area_third
    denom = np.where(np.abs(denom) > 1e-20, denom, 1.0)
    weight_second, weight_third = area_second / denom, area_third / denom
    bary = np.stack([1.0 - weight_second - weight_third, weight_second, weight_third], axis=-1)

    def region(bary: Array, mask: npt.NDArray[np.bool_], *uvw: Array | float) -> Array:
        corner = np.stack(np.broadcast_arrays(*uvw, area_first)[:3], axis=-1)
        out: Array = np.where(mask[..., None], corner, bary)
        return out

    # lowest priority first, so the highest wins
    near_second, near_third = (
        second_edge_at_second - first_edge_at_second,
        first_edge_at_third - second_edge_at_third,
    )
    edge_fraction = near_second / np.where(
        near_second + near_third != 0, near_second + near_third, 1.0
    )
    bary = region(
        bary,
        (area_first <= 0) & (near_second >= 0) & (near_third >= 0),
        0.0,
        1.0 - edge_fraction,
        edge_fraction,
    )
    edge_fraction = second_edge_at_first / np.where(
        second_edge_at_first - second_edge_at_third != 0,
        second_edge_at_first - second_edge_at_third,
        1.0,
    )
    bary = region(
        bary,
        (area_second <= 0) & (second_edge_at_first >= 0) & (second_edge_at_third <= 0),
        1.0 - edge_fraction,
        0.0,
        edge_fraction,
    )
    bary = region(
        bary,
        (second_edge_at_third >= 0) & (first_edge_at_third <= second_edge_at_third),
        0.0,
        0.0,
        1.0,
    )
    vertex_fraction = first_edge_at_first / np.where(
        first_edge_at_first - first_edge_at_second != 0,
        first_edge_at_first - first_edge_at_second,
        1.0,
    )
    bary = region(
        bary,
        (area_third <= 0) & (first_edge_at_first >= 0) & (first_edge_at_second <= 0),
        1.0 - vertex_fraction,
        vertex_fraction,
        0.0,
    )
    bary = region(
        bary,
        (first_edge_at_second >= 0) & (second_edge_at_second <= first_edge_at_second),
        0.0,
        1.0,
        0.0,
    )
    return region(bary, (first_edge_at_first <= 0) & (second_edge_at_first <= 0), 1.0, 0.0, 0.0)


def _live_ancestor(joint: int, parents: Sequence[int], dead: Collection[int]) -> int:
    """The first joint up the chain that is not dead; `joint` itself when there is none."""
    seen = set()
    current = joint
    while 0 <= current < len(parents) and current in dead and current not in seen:
        seen.add(current)
        current = parents[current]
    return current if 0 <= current < len(parents) and current not in dead else joint
