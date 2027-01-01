# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which clip fits after which: how well clip B's first pose continues clip A's last.

A pose is each animated joint's local rotation as the engine's FK sees it (`fk`), with the
body's heading about y taken out (YAW owns it, `travel`); the root's travel is location, which
no rotation carries. Two poses are the mean angle between their joints, in degrees: smaller fits
better. It ranks poses, not intent: a clip that hands to the next through a blend, or through a
third clip, scores high.

A channel holds past its last key, so a clip's first and last poses are its first and last keys'
values: ranking a moveset takes two poses per clip, once (`Ends`). A clip left or taken up in
the middle is posed there (`Poses`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

import numpy as np
from mhp_formats.anim import Clip
from mhp_formats.skeleton import Skeleton

from . import donors, fk, travel
from .data import Data
from .manifest import Manifest
from .motion import SOURCE_BANK

__all__ = [
    "Ends",
    "GOOD",
    "Poses",
    "donor_ends",
    "donor_poses",
    "ends",
    "fits_after",
    "neighbours",
    "word",
]

GOOD, FAIR = 10.0, 20.0
"""Degrees. An eighth to a fifth of a donor's clip pairs lie within GOOD (clips that start and
end on the same stance); the Zinogre's backflip parts meet at 14 to 15; past FAIR the poses do
not meet."""

Scores = list[tuple[int, float]]


def word(score: float) -> str:
    """`good`, `fair` or `poor`."""
    return "good" if score <= GOOD else "fair" if score <= FAIR else "poor"


class Ends:
    """The first and last pose of each clip: `(clips, joints, 3, 3)` rotations, the joints being
    those some pose turns."""

    def __init__(self, ids: tuple[int, ...], first: fk.Floats, last: fk.Floats) -> None:
        self.ids, self.first, self.last = ids, first, last

    def scores(self, clip_id: int) -> fk.Floats:
        """Degrees from the end of clip `clip_id` to the start of each clip, in `ids` order."""
        if clip_id not in self.ids:
            raise KeyError(f"no clip {clip_id}")
        if not self.first.shape[1]:
            return np.zeros(len(self.ids))
        return _apart(self.last[self.ids.index(clip_id)], self.first)


def _apart(pose: fk.Floats, others: fk.Floats) -> fk.Floats:
    """Mean degrees between the joints of `pose` `(joints, 3, 3)` and of each of `others`."""
    trace = np.einsum("jik,njik->nj", pose, others)
    angle: fk.Floats = np.degrees(np.arccos(np.clip((trace - 1) / 2, -1, 1)))
    mean: fk.Floats = angle.mean(axis=1)
    return mean


class Poses:
    """The poses of a moveset's clips (by id) on `skeleton`, at any clip frame. `record_of` as in
    `ends`."""

    def __init__(
        self,
        clips: Mapping[int, Clip | fk.Curves],
        skeleton: Skeleton,
        record_of: Mapping[int, int] | None = None,
    ) -> None:
        self._rig = fk.Rig.from_skeleton(skeleton)
        self._body = np.flatnonzero(self._rig.parents == travel.root(skeleton))
        self.curves = {
            clip_id: clip if isinstance(clip, fk.Curves) else fk.Curves(clip, self._rig, record_of)
            for clip_id, clip in sorted(clips.items())
        }
        self.moving = sorted({joint for curves in self.curves.values() for joint in curves.driven})
        """The joints some clip drives."""

    def at(self, clip_id: int, frames: Sequence[float]) -> fk.Floats:
        """`(frames, joints, 3, 3)`: every joint's rotation, the body's without its heading."""
        rotation, location = self.curves[clip_id].pose(np.asarray(frames, dtype=np.float64))
        pose = fk.euler_xyz(rotation)
        pose[..., self._body, :, :] = _unturned(self._turning(rotation, location))
        return pose

    def heading(self, clip_id: int, frame: float) -> float:
        """Radians about y the body faces off YAW at `frame`: the turn the clip itself holds."""
        rotation, location = self.curves[clip_id].pose(np.array([frame], dtype=np.float64))
        return float(_heading(self._turning(rotation, location))[0])

    def _turning(self, rotation: fk.Floats, location: fk.Floats) -> fk.Floats:
        out: fk.Floats = self._rig.world(rotation, location)[..., self._body, :3, :3]
        return out

    def apart(self, left: tuple[int, float], right: tuple[int, float]) -> float:
        """Mean degrees between the driven joints of two clips, each `(clip id, clip frame)`."""
        (one,), (other,) = (self.at(clip_id, [frame]) for clip_id, frame in (left, right))
        return float(_apart(one[self.moving], other[None, self.moving])[0]) if self.moving else 0.0


def ends(
    clips: Mapping[int, Clip | fk.Curves],
    skeleton: Skeleton,
    record_of: Mapping[int, int] | None = None,
) -> Ends:
    """The end poses of `clips` (by id) on `skeleton`. `record_of` maps a donor's bones to its
    clips' tracks (`donors.Moveset.record_of`); without it, track i drives joint i."""
    return _ends(Poses(clips, skeleton, record_of))


def _ends(poses: Poses) -> Ends:
    ids = tuple(poses.curves)
    if not ids:
        return Ends(ids, np.zeros((0, 0, 3, 3)), np.zeros((0, 0, 3, 3)))
    pose = np.stack(
        [poses.at(clip_id, [0.0, curves.last_frame]) for clip_id, curves in poses.curves.items()]
    )
    moving = np.flatnonzero(np.abs(pose - np.eye(3)).max(axis=(0, 1, 3, 4)) > 1e-9)
    return Ends(ids, pose[:, 0, moving], pose[:, 1, moving])


def _heading(body: fk.Floats) -> fk.Floats:
    """The heading about y, radians, that `(..., body, 3, 3)` rotations share."""
    out: fk.Floats = np.arctan2(
        (body[..., 0, 2] - body[..., 2, 0]).sum(axis=-1),
        (body[..., 0, 0] + body[..., 2, 2]).sum(axis=-1),
    )
    return out


def _unturned(body: fk.Floats) -> fk.Floats:
    """`(..., body, 3, 3)` rotations with the heading they share taken out."""
    heading = _heading(body)
    cosine, sine = np.cos(heading), np.sin(heading)
    back = np.zeros((*heading.shape, 3, 3))  # a turn of -heading about y
    back[..., 0, 0] = back[..., 2, 2] = cosine
    back[..., 0, 2], back[..., 2, 0], back[..., 1, 1] = -sine, sine, 1.0
    out: fk.Floats = back[..., None, :, :] @ body
    return out


def donor_poses(port_manifest: Manifest, data: Data) -> Poses:
    """The poses of the manifest's donor moveset, on the donor's own skeleton."""
    monster = donors.of_port(port_manifest).read(port_manifest.source, data)
    return Poses(*monster.moveset(port_manifest.build))


def donor_ends(port_manifest: Manifest, data: Data) -> Ends:
    """The end poses of `donor_poses`."""
    return _ends(donor_poses(port_manifest, data))


def fits_after(ends: Ends, clip_id: int, *, top: int | None = None, itself: bool = False) -> Scores:
    """Every clip but `clip_id` (unless `itself`) as `(id, degrees)`, best first: how far its first
    pose is from the last of `clip_id`. Equal scores go nearest the id of `clip_id` first. `top`
    keeps that many."""
    rows = [
        (candidate, float(score))
        for candidate, score in zip(ends.ids, ends.scores(clip_id), strict=True)
        if itself or candidate != clip_id
    ]
    rows.sort(key=lambda row: (round(row[1], 3), abs(row[0] - clip_id), row[0]))
    return rows if top is None else rows[:top]


def neighbours(clip_id: int, ids: Collection[int]) -> list[int]:
    """`ids` but `clip_id`, nearest first: its own stream by slot number, then the other streams by
    how far off they are."""
    stream, slot = divmod(clip_id, SOURCE_BANK)

    def apart(candidate: int) -> tuple[int, int, int]:
        return (
            abs(candidate // SOURCE_BANK - stream),
            abs(candidate % SOURCE_BANK - slot),
            candidate,
        )

    return sorted((candidate for candidate in ids if candidate != clip_id), key=apart)
