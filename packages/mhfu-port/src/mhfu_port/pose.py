# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a built port's joints go under its clips: against the donor's own pose, and where its
rest pose puts its feet."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
from mhp_formats.anim import Clip
from mhp_formats.skeleton import Skeleton

from . import fk
from .verify import Port, correspondence

__all__ = ["TOLERANCE", "compare", "rest_floor"]

TOLERANCE = 2.0
"""Units a joint may sit from the donor's and still play the donor's motion; thinning moves it by up
to 1.6 in the ports here."""
LINED_UP = 0.8
"""The share of donor bones the correspondence must place before a comparison means anything."""
IDLE = 1
"""The slot a big monster idles in."""


@dataclass(frozen=True)
class SlotPose:
    """One donor clip against the port's, at the donor's middle key."""

    slot: int
    """The port's executor entry."""
    frame: float
    joints: int
    median: float
    p90: float
    worst: float
    lift: float
    """How much higher the port stands, taken out before comparing (the manifest's lift)."""


@dataclass(frozen=True)
class Poses:
    matched: int
    bones: int
    pad: int
    unmatched: list[int]
    slots: list[SlotPose] = field(default_factory=list)
    absent: list[int] = field(default_factory=list)
    """Entries the port leaves empty though a donor clip goes there."""
    partial: list[tuple[int, int, int]] = field(default_factory=list)
    """`(entry, port joints, donor joints)` where the port fills the entry in only some
    parts."""
    compared: int = 0
    """Donor bones compared: those of its root tree."""

    @property
    def worst(self) -> float:
        return max((slot.worst for slot in self.slots), default=0.0)

    @property
    def ok(self) -> bool:
        return bool(self.slots) and self.worst <= TOLERANCE


def compare(
    port: Port, donor: Skeleton, clips: Mapping[int, Clip], record_of: Mapping[int, int]
) -> Poses:
    """Each donor clip, by the port's executor entry it goes to, posed on the donor's rig (bone
    -> record `record_of`) against the port's clip in that entry on the port's rig, joint by
    joint under the correspondence: the joints below the port's root, about its body joint (the
    root's first child), the port's turned by the turn `travel.carry` put on its root; joint 0
    and the root hold travel and height either way.

    Raises ValueError when the correspondence places too few donor bones to judge."""
    correspondence_result = correspondence(donor, port.skeleton)
    bone_count = len(donor.bones)
    if len(correspondence_result.joint_of) < LINED_UP * bone_count:
        raise ValueError(
            f"only {len(correspondence_result.joint_of)} of {bone_count} donor bones line up with "
            "the port's rig: "
            "is this the donor the port was built from?"
        )
    out = Poses(
        len(correspondence_result.joint_of),
        bone_count,
        correspondence_result.pad,
        sorted(set(range(bone_count)) - set(correspondence_result.joint_of)),
        compared=len(correspondence_result.tree),
    )
    rig = fk.Rig.from_skeleton(donor)
    parents = list(port.rig.parents)
    proot = parents.index(0) if 0 in parents else 0
    body = parents.index(proot) if proot in parents[1:] else proot
    tree = {
        bone: joint for bone, joint in correspondence_result.tree.items() if joint not in (0, proot)
    }
    bones = np.array(list(tree), dtype=np.intp)
    joints = np.array(list(tree.values()), dtype=np.intp)
    anchor = next(
        (bone for bone, joint in correspondence_result.joint_of.items() if joint == body), 0
    )
    for slot, clip in sorted(clips.items()):
        built = port.clip(slot)
        if built is None:
            out.absent.append(slot)
            continue
        want = fk.Curves(clip, rig, record_of)
        have = fk.Curves(built, port.rig)
        if 2 * len(have.driven) < len(want.driven):
            out.partial.append((slot, len(have.driven), len(want.driven)))
            continue
        keys = want.keys()
        if len(keys) < 2:
            continue
        frame = float(keys[len(keys) // 2])
        want_world = rig.world(*want.pose(frame))[:, :3, 3]
        rot, loc = have.pose(frame)
        port_world = port.rig.world(rot, loc)[:, :3, 3]
        lift = float(port_world[body, 1] - want_world[anchor, 1])
        turn = -rot[proot, 1]
        rel = port_world[joints] - port_world[body]
        turned = np.stack(
            [
                rel[:, 0] * np.cos(turn) + rel[:, 2] * np.sin(turn),
                rel[:, 1],
                -rel[:, 0] * np.sin(turn) + rel[:, 2] * np.cos(turn),
            ],
            axis=1,
        )
        distances = np.sort(np.linalg.norm(want_world[bones] - want_world[anchor] - turned, axis=1))
        out.slots.append(
            SlotPose(
                slot,
                frame,
                len(distances),
                float(distances[len(distances) // 2]),
                float(distances[int(len(distances) * 0.9)]),
                float(distances[-1]),
                lift,
            )
        )
    return out


@dataclass(frozen=True)
class Floor:
    """Where the idle's first frame puts the mesh's lowest point, by the animation alone; a native
    reads near 0. The game places a port otherwise: the Zinogre reads +105 at his manifest's lift
    and stands slightly below the ground, so this is not a ground lift."""

    height: float
    vertex: int
    joint: int
    """The vertex's heaviest joint."""


def rest_floor(port: Port, slot: int = IDLE) -> Floor:
    """The lowest vertex the animation moves (none riding a joint it does not reach), posed at
    the first frame of `slot`."""
    clip = port.clip(slot)
    if clip is None:
        raise ValueError(f"slot {slot}, the idle, is empty in this port")
    surface = port.surface
    moving = ~surface.riding(port.animated)
    if not moving.any():
        raise ValueError("no vertex rides an animated joint")
    posed = surface.skin.apply(fk.deform_matrices(port.rig, clip, 0))
    index = np.flatnonzero(moving)
    vertex = int(index[posed[index, 1].argmin()])
    return Floor(float(posed[vertex, 1]), vertex, int(surface.dominant[vertex]))
