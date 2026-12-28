# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The engine's forward kinematics: where each joint of a skeleton sits, and where it takes the
vertices it carries.

A joint's local transform is its channels' rotation, Euler XYZ composed as Rz·Ry·Rx, absolute
(bind rotations are zero on both games' monsters), and its channels' location, each axis the
clip does not drive falling back to the bind offset. `world = parent_world @ local`, but for the
size channels: a joint's size multiplies its parents', and scales the joint along its own axes and
its children's offsets, so an uneven size does not shear what hangs below it. `scl` channels are
ignored (MHFU crashes on them). Channels interpolate as the engine's cubic `spline`
between keys, the left key's `ease_out` and the right key's `ease_in` the slopes in raw units per
frame, and hold outside their own first and last key. The bind pose is pure translation, so its
inverse is too. Arrays take any leading batch shape: `(..., joints, 3)` in, `(..., joints, 4, 4)`
out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

import numpy as np
from mhfu.entries import ENTRY_BANK, PART_STREAMS, entry_clip
from mhp_formats import Vec3
from mhp_formats.anim import AnimPack, Clip, Track, channel_kind, dequantize
from mhp_formats.skeleton import Skeleton
from numpy.typing import ArrayLike, NDArray

__all__ = [
    "Curves",
    "Floats",
    "Rig",
    "Skin",
    "WEIGHT_EPS",
    "attach",
    "bind_world",
    "deform_matrices",
    "effective_parents",
    "entry_of",
    "entry_slot",
    "euler_xyz",
    "part_clip",
    "part_joints",
    "rig_clip",
    "spline",
    "world_matrices",
]

Floats = NDArray[np.float64]

WEIGHT_EPS = 1e-4
"""Influences at or below this weight are dropped before normalising: a palette pads unused
slots with weight 0, and a 0-weight slot still names a bone."""


_KINDS = ("rot", "loc", "size")


def bind_world(parents: Sequence[int], local: Sequence[Vec3]) -> list[Vec3]:
    """Each joint's bind position in model space. Bind rotations are zero on both games'
    monsters, so this is the sum of the offsets up the chain; a joint in a parent cycle counts
    as a root."""
    out: list[Vec3] = [(0.0, 0.0, 0.0)] * len(parents)
    effective = effective_parents(parents)
    for level in _levels(effective):
        for index in level:
            x, y, z = local[index]
            parent = effective[index]
            if parent >= 0:
                parent_x, parent_y, parent_z = out[parent]
                x, y, z = parent_x + x, parent_y + y, parent_z + z
            out[index] = (x, y, z)
    return out


def effective_parents(parents: Sequence[int]) -> NDArray[np.intp]:
    """The parents the FK walks: -1 for a root, for a parent outside the skeleton, and for the
    joint that closes a cycle when the joints are resolved in order."""
    bone_count = len(parents)
    out: list[int | None] = [None] * bone_count
    for index in range(bone_count):
        chain: list[int] = []
        ancestor = index
        while out[ancestor] is None:
            chain.append(ancestor)
            parent = parents[ancestor]
            if not 0 <= parent < bone_count or parent in chain:
                out[ancestor] = -1
                chain.pop()
                break
            ancestor = parent
        for member in chain:
            out[member] = parents[member]
    return np.array(out, dtype=np.intp)


def _levels(parents: NDArray[np.intp]) -> list[NDArray[np.intp]]:
    """Joints by depth, roots first; `parents` must be a forest."""
    depth = np.where(parents < 0, 0, -1)
    while (todo := depth < 0).any():
        ready = todo & (depth[parents] >= 0)
        if not ready.any():
            raise ValueError("the parents have a cycle")
        depth[ready] = depth[parents[ready]] + 1
    return [
        np.flatnonzero(depth == level_depth)
        for level_depth in range(int(depth.max(initial=-1)) + 1)
    ]


def euler_xyz(rot: ArrayLike) -> Floats:
    """`(..., 3)` radians to `(..., 3, 3)` rotations, Rz·Ry·Rx."""
    angles = np.asarray(rot, dtype=np.float64)
    cos_x, cos_y, cos_z = np.cos(angles[..., 0]), np.cos(angles[..., 1]), np.cos(angles[..., 2])
    sin_x, sin_y, sin_z = np.sin(angles[..., 0]), np.sin(angles[..., 1]), np.sin(angles[..., 2])
    matrix = np.empty((*angles.shape[:-1], 3, 3))
    matrix[..., 0, 0] = cos_y * cos_z
    matrix[..., 0, 1] = cos_z * sin_x * sin_y - cos_x * sin_z
    matrix[..., 0, 2] = cos_x * cos_z * sin_y + sin_x * sin_z
    matrix[..., 1, 0] = cos_y * sin_z
    matrix[..., 1, 1] = cos_x * cos_z + sin_x * sin_y * sin_z
    matrix[..., 1, 2] = -cos_z * sin_x + cos_x * sin_y * sin_z
    matrix[..., 2, 0] = -sin_y
    matrix[..., 2, 1] = cos_y * sin_x
    matrix[..., 2, 2] = cos_y * cos_x
    return matrix


class Rig:
    """A skeleton arranged for the FK."""

    def __init__(self, parents: Sequence[int], bind_local: ArrayLike) -> None:
        self.parents = effective_parents(parents)
        self.bind_local: Floats = np.array(bind_local, dtype=np.float64).reshape(-1, 3)
        if len(self.bind_local) != len(self.parents):
            raise ValueError(f"{len(self.parents)} parents, {len(self.bind_local)} offsets")
        self.levels = _levels(self.parents)
        self.bind_world = self.world()
        self.bind_inverse = np.tile(np.eye(4), (self.joint_count, 1, 1))
        self.bind_inverse[:, :3, 3] = -self.bind_world[:, :3, 3]

    @classmethod
    def from_skeleton(cls, skeleton: Skeleton) -> Rig:
        return cls(
            [bone.parent for bone in skeleton.bones], [bone.position for bone in skeleton.bones]
        )

    @property
    def joint_count(self) -> int:
        return len(self.parents)

    @property
    def bind_joints(self) -> Floats:
        """`(joints, 3)` bind positions in model space."""
        return self.bind_world[:, :3, 3]

    def world(
        self,
        rot: ArrayLike | None = None,
        loc: ArrayLike | None = None,
        size: ArrayLike | None = None,
    ) -> Floats:
        """World matrices; a missing rotation is zero, a missing location the bind offset, a
        missing size 1."""
        rotation = (
            np.zeros((self.joint_count, 3)) if rot is None else np.asarray(rot, dtype=np.float64)
        )
        location = self.bind_local if loc is None else np.asarray(loc, dtype=np.float64)
        rotation, location = np.broadcast_arrays(rotation, location)
        if size is not None:
            grown = self.grown(np.broadcast_to(size, rotation.shape))
            location = location.copy()
            for level in self.levels[1:]:
                location[..., level, :] *= grown[..., self.parents[level], :]
        local = np.zeros((*rotation.shape[:-1], 4, 4))
        local[..., :3, :3] = euler_xyz(rotation)
        local[..., :3, 3] = location
        local[..., 3, 3] = 1.0
        world = np.empty_like(local)
        world[..., self.levels[0], :, :] = local[..., self.levels[0], :, :]
        for level in self.levels[1:]:
            world[..., level, :, :] = (
                world[..., self.parents[level], :, :] @ local[..., level, :, :]
            )
        if size is not None:
            world[..., :3, :3] *= grown[..., None, :]
        return world

    def grown(self, size: ArrayLike) -> Floats:
        """Each joint's size times all its parents', `(..., joints, 3)`."""
        out = np.array(size, dtype=np.float64)
        for level in self.levels[1:]:
            out[..., level, :] *= out[..., self.parents[level], :]
        return out

    def deform(self, world: ArrayLike) -> Floats:
        """`world @ bind⁻¹`: what a vertex's influences blend."""
        return np.asarray(world, dtype=np.float64) @ self.bind_inverse


def spline(
    time: ArrayLike,
    start_time: ArrayLike,
    start_value: ArrayLike,
    start_slope: ArrayLike,
    end_time: ArrayLike,
    end_value: ArrayLike,
    end_slope: ArrayLike,
) -> Floats:
    """The cubic through `(t0, x0)` and `(t1, x1)` with slopes `start_slope` and `end_slope` there;
    `start_value` where `end_time <= t0`."""
    time, start_time, start_value, start_slope, end_time, end_value, end_slope = (
        np.asarray(array, dtype=np.float64)
        for array in (time, start_time, start_value, start_slope, end_time, end_value, end_slope)
    )
    span = end_time - start_time
    fraction = np.where(span > 0, (time - start_time) / np.where(span > 0, span, 1.0), 0.0)
    elapsed = fraction * span
    out: Floats = (
        start_value * (1 - 3 * fraction**2 + 2 * fraction**3)
        + end_value * (3 * fraction**2 - 2 * fraction**3)
        + start_slope * elapsed * (1 - fraction) ** 2
        + end_slope * elapsed * (fraction**2 - fraction)
    )
    return out


class Curves:
    """A clip's rotation, location and size channels, per joint, ready to sample at any frame.

    `tracks` maps joint to track; without it track i drives joint i (MHFU's clips; an MHP3rd
    moveset needs the map). A channel whose track maps to no joint of the rig is dropped.
    """

    def __init__(self, clip: Clip, rig: Rig, tracks: Mapping[int, int] | None = None) -> None:
        self.bind_local = rig.bind_local
        track_of = (
            {joint: joint for joint in range(min(rig.joint_count, len(clip.tracks)))}
            if tracks is None
            else tracks
        )
        rows: dict[tuple[int, int, int], list[tuple[float, ...]]] = {}
        for joint, track_index in sorted(track_of.items()):
            if not (0 <= joint < rig.joint_count and 0 <= track_index < len(clip.tracks)):
                continue
            for channel in clip.tracks[track_index].channels:
                named = channel_kind(channel.bit)
                if named is None or named[0] not in _KINDS or not channel.keyframes:
                    continue
                kind, axis = named
                rows[_KINDS.index(kind), joint, axis] = sorted(
                    (
                        (
                            keyframe.frame,
                            *(
                                dequantize(kind, x)
                                for x in (keyframe.value, keyframe.ease_in, keyframe.ease_out)
                            ),
                        )
                        for keyframe in channel.keyframes
                    ),
                    key=lambda key: key[0],
                )
        self._rows = np.array(list(rows), dtype=np.intp).reshape(-1, 3)
        width = max(map(len, rows.values()), default=1)
        self._frames = np.full((len(rows), width), np.inf)
        self._values = np.zeros((len(rows), width))
        self._ease_in = np.zeros((len(rows), width))
        self._ease_out = np.zeros((len(rows), width))
        self._lens = np.array([len(row) for row in rows.values()], dtype=np.intp)
        for row_index, keys in enumerate(rows.values()):
            frame, value, ease_in, ease_out = zip(*keys, strict=True)
            self._frames[row_index, : len(keys)] = frame
            self._values[row_index, : len(keys)] = value
            self._ease_in[row_index, : len(keys)] = ease_in
            self._ease_out[row_index, : len(keys)] = ease_out
        self.driven: tuple[int, ...] = tuple(
            sorted({joint for kind, joint, _ in rows if _KINDS[kind] != "size"})
        )
        """Joints with at least one rotation or location channel."""
        finite = self._frames[np.isfinite(self._frames)]
        self.last_frame = int(finite.max()) if finite.size else 0

    def keys(self) -> Floats:
        """Every frame some channel keys, and 0, sorted."""
        return np.union1d(self._frames[np.isfinite(self._frames)], [0.0])

    def pose(self, frame: ArrayLike) -> tuple[Floats, Floats]:
        """`(rot, loc)`, each `(*frame.shape, joints, 3)`; frames may be fractional."""
        return (
            self._sample("rot", frame, np.zeros(3)),
            self._sample("loc", frame, self.bind_local),
        )

    def size(self, frame: ArrayLike) -> Floats:
        """Each joint's own size along its axes, shaped as `pose`'s."""
        return self._sample("size", frame, np.ones(3))

    def _sample(self, kind: str, frame: ArrayLike, rest: Floats) -> Floats:
        """The channels of one kind at `frame`, over `rest`."""
        frames = np.asarray(frame, dtype=np.float64)
        flat = frames.reshape(-1, 1, 1)
        shape = (len(flat), len(self.bind_local), 3)
        out: Floats = np.broadcast_to(rest, shape).copy()
        rows = np.flatnonzero(self._rows[:, 0] == _KINDS.index(kind))
        if len(rows):
            keys = self._frames[rows]
            upper = (keys < flat).sum(axis=-1)
            lower = np.maximum(upper - 1, 0)
            upper = np.minimum(upper, self._lens[rows] - 1)
            row = np.arange(len(rows))
            _, joint, axis = self._rows[rows].T
            out[:, joint, axis] = spline(
                flat[..., 0],
                keys[row, lower],
                self._values[rows, lower],
                self._ease_out[rows, lower],
                keys[row, upper],
                self._values[rows, upper],
                self._ease_in[rows, upper],
            )
        return out.reshape(*frames.shape, *shape[1:])


def attach(world: ArrayLike, pairs: Iterable[tuple[int, int]]) -> Floats:
    """`world` with each `(joint, carrier)`'s joint posed as its carrier, as the game copies
    `JOINT+0x90` onto a tail tip's chain while the tail is whole (`rig.Tip`)."""
    out: Floats = np.array(world, dtype=np.float64)
    joint_pairs = list(pairs)
    if joint_pairs:
        joint, carrier = (list(x) for x in zip(*joint_pairs, strict=True))
        out[..., joint, :, :] = out[..., carrier, :, :]
    return out


def world_matrices(
    rig: Rig,
    clip: Clip | None = None,
    frame: ArrayLike = 0,
    tracks: Mapping[int, int] | None = None,
) -> Floats:
    """World matrices at `frame`; the bind pose without a clip."""
    if clip is None:
        return rig.bind_world.copy()
    curves = Curves(clip, rig, tracks)
    return rig.world(*curves.pose(frame), curves.size(frame))


def deform_matrices(
    rig: Rig,
    clip: Clip | None = None,
    frame: ArrayLike = 0,
    tracks: Mapping[int, int] | None = None,
) -> Floats:
    """`world @ bind⁻¹` at `frame`."""
    return rig.deform(world_matrices(rig, clip, frame, tracks))


class Skin:
    """Vertices and the joints that carry them, weights normalised; a vertex with no influence
    left stays where it is."""

    def __init__(
        self,
        positions: ArrayLike,
        influences: Sequence[Sequence[tuple[int, float]]],
        joints: int,
    ) -> None:
        self.positions: Floats = np.array(positions, dtype=np.float64).reshape(-1, 3)
        if len(influences) != len(self.positions):
            raise ValueError(f"{len(self.positions)} vertices, {len(influences)} influence lists")
        kept = [
            [
                (joint, weight)
                for joint, weight in vertex_influences
                if weight > WEIGHT_EPS and 0 <= joint < joints
            ]
            for vertex_influences in influences
        ]
        width = max(map(len, kept), default=1) or 1
        self.joints = np.zeros((len(kept), width), dtype=np.intp)
        self.weights: Floats = np.zeros((len(kept), width))
        for vertex, vertex_influences in enumerate(kept):
            total = sum(weight for _, weight in vertex_influences)
            for rank, (joint, weight) in enumerate(vertex_influences):
                self.joints[vertex, rank] = joint
                self.weights[vertex, rank] = weight / total
        self.rest: Floats = 1.0 - self.weights.sum(axis=1)
        """1 for a vertex that stays put, else 0 (up to rounding)."""

    def dominant(self) -> NDArray[np.intp]:
        """The heaviest joint of each vertex, -1 where none carries it."""
        heaviest = self.joints[np.arange(len(self.joints)), self.weights.argmax(axis=1)]
        return np.where(self.rest > 0.5, -1, heaviest)

    def apply(self, deform: ArrayLike) -> Floats:
        """Positions under `(..., joints, 4, 4)` deform matrices: `(..., vertices, 3)`."""
        matrices = np.asarray(deform, dtype=np.float64)
        blended: Floats = np.einsum(
            "vk,...vkij->...vij", self.weights, matrices[..., self.joints, :3, :]
        )
        out: Floats = np.einsum("...vij,vj->...vi", blended[..., :3], self.positions)
        return out + blended[..., 3] + self.positions * self.rest[:, None]

    def apply_normals(self, deform: ArrayLike, normals: ArrayLike) -> Floats:
        """Directions under the same blend, rotation only, renormalised."""
        matrices = np.asarray(deform, dtype=np.float64)
        vectors = np.asarray(normals, dtype=np.float64).reshape(-1, 3)
        if len(vectors) != len(self.positions):
            raise ValueError(f"{len(self.positions)} vertices, {len(vectors)} normals")
        blended: Floats = np.einsum(
            "vk,...vkij->...vij", self.weights, matrices[..., self.joints, :3, :3]
        )
        out: Floats = np.einsum("...vij,vj->...vi", blended, vectors) + vectors * self.rest[:, None]
        length = np.linalg.norm(out, axis=-1, keepdims=True)
        unit: Floats = np.divide(out, length, out=np.zeros_like(out), where=length > 1e-12)
        return unit


def part_joints(streams: Sequence[int]) -> dict[int, list[int]]:
    """Each skeleton part's joints, `streams[j]` being joint j's part (`Bone.stream`): part k's
    clips hold one track per joint of `part_joints(...)[k]`, in that order."""
    out: dict[int, list[int]] = {}
    for joint, part in enumerate(streams):
        out.setdefault(part, []).append(joint)
    return out


def entry_slot(part: int, entry: int) -> tuple[int, int]:
    """`(stream, slot)` that skeleton part `part` plays for executor entry `entry`."""
    if not 0 <= entry < PART_STREAMS * ENTRY_BANK:
        raise ValueError(f"entry {entry} is past the part's {PART_STREAMS} streams")
    return entry_clip(entry, part)


def entry_of(stream: int, slot: int) -> int:
    """The executor entry that plays `slot` of `stream`."""
    return stream % PART_STREAMS * ENTRY_BANK + slot


def part_clip(anim: AnimPack, part: int, entry: int) -> Clip | None:
    """The clip skeleton part `part` plays for executor entry `entry`; None where it has none."""
    if not 0 <= entry < PART_STREAMS * ENTRY_BANK:
        return None
    stream_index, slot = entry_slot(part, entry)
    stream = anim.streams[stream_index] if 0 <= stream_index < len(anim.streams) else []
    return stream[slot] if slot < len(stream) else None


def rig_clip(anim: AnimPack, slot: int, skeleton: Skeleton) -> Clip | None:
    """An MHFU executor entry as one clip over the whole rig, track i driving joint i, with the
    loop of the part of the lowest joint; `motion.put` is the inverse. None when no part plays
    `slot`."""
    tracks = [Track() for _ in skeleton.bones]
    first: Clip | None = None
    for part, joints in part_joints([bone.stream for bone in skeleton.bones]).items():
        clip = part_clip(anim, part, slot)
        if clip is None:
            continue
        if first is None:
            first = clip
        for joint, track in zip(joints, clip.tracks, strict=False):
            tracks[joint] = track
    if first is None:
        return None
    return Clip(tracks, first.loop, first.loop_start)
