# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which donor bone drives each host joint when a moveset is retargeted onto the host's rig."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from mhp_formats.skeleton import Skeleton

from .fk import bind_world
from .rig import lead_origin

__all__ = ["depth_of", "match"]

DEPTH_PENALTY = 50.0
"""Bind distance a pair pays per level of tree depth the two joints differ by."""

REACH = 0.25
"""The farthest a pair may sit apart, as a share of the donor's bounding-box diagonal: past it a
host joint has no counterpart and stays at rest."""


def match(donor: Skeleton, host: Skeleton) -> dict[int, int | None]:
    """`{host joint: donor bone}`, None where no donor bone corresponds (the joint stays at
    rest). Greedy on bind distance plus `DEPTH_PENALTY`, each donor bone used once."""
    donor_parents = [bone.parent for bone in donor.bones]
    host_parents = [bone.parent for bone in host.bones]
    donor_bind = bind_world(donor_parents, [bone.position for bone in donor.bones])
    host_bind = bind_world(host_parents, [bone.position for bone in host.bones])
    donor_points = np.array(donor_bind, dtype=np.float64)
    host_points = np.array(host_bind, dtype=np.float64)
    out: dict[int, int | None] = dict.fromkeys(range(len(host_points)))
    if not len(donor_points) or not len(host_points):
        return out
    reach = REACH * float(np.sqrt(np.sum(np.ptp(donor_points, axis=0) ** 2)))
    dist = np.sqrt(np.sum((host_points[:, None, :] - donor_points[None, :, :]) ** 2, axis=2))
    gap = np.abs(np.subtract.outer(depth_of(host_parents), depth_of(donor_parents)))
    cost = dist + DEPTH_PENALTY * gap
    host_indices, donor_indices = np.nonzero(dist <= reach)
    used: set[int] = set()
    for rank in np.lexsort((donor_indices, host_indices, cost[host_indices, donor_indices])):
        host_index, donor_index = int(host_indices[rank]), int(donor_indices[rank])
        if out[host_index] is None and donor_index not in used:
            out[host_index] = donor_index
            used.add(donor_index)
    _align_origin_chains(out, lead_origin(donor_bind), lead_origin(host_bind))
    return out


def depth_of(parents: Sequence[int]) -> list[int]:
    """Tree depth per joint, a root 0; a joint in a parent cycle counts as a root."""
    out = [-1] * len(parents)

    def depth(bone: int, chain: set[int]) -> int:
        if out[bone] < 0:
            chain.add(bone)
            parent = parents[bone]
            ok = 0 <= parent < len(parents) and parent not in chain
            out[bone] = depth(parent, chain) + 1 if ok else 0
        return out[bone]

    return [depth(bone, set()) for bone in range(len(parents))]


def _align_origin_chains(out: dict[int, int | None], donor_lead: int, host_lead: int) -> None:
    """Pair the two leading origin chains from their ends, where the hip is.

    Every origin joint sits at one point, so distance pairs them from the front, and a host
    chain longer than the donor's then starves its last joint, the hip, which carries the
    height: the port never lifts. Surplus leading host joints stay at rest.
    """
    if donor_lead <= 0 or host_lead <= 0:
        return
    for host_index in range(host_lead):
        out[host_index] = None
    for lead_index in range(min(host_lead, donor_lead)):
        donor_index = donor_lead - 1 - lead_index
        for host_index, bone in out.items():
            if bone == donor_index:
                out[host_index] = None
        out[host_lead - 1 - lead_index] = donor_index
