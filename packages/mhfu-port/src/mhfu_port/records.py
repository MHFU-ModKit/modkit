# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which donor bone each MHP3rd animation record drives.

Records are in the order of the body's bones and carry no index; the bones the moveset never drives
are named so (`LOOSE`). Where the two counts disagree the manifest says which bones it steps over,
by the fork rule: every record with location channels lands at or above the body fork, else it lifts
one half of the animal off the other (`loc_below_fork`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from mhp_formats.anim import Clip
from mhp_formats.skeleton import Skeleton

__all__ = [
    "ANIM",
    "GEO",
    "LOOSE",
    "SOURCE_BANK",
    "Unmapped",
    "body_fork",
    "bone_to_record",
    "driven",
    "for_moveset",
    "loc_below_fork",
    "record_to_bone",
]

LOOSE = b"OP-"
"""How the name of a bone that no record drives starts."""

GEO, ANIM = 1, 2
"""A donor's geometry and moveset (`emNNN`) files follow its model PAC file by these."""
SOURCE_BANK = 100
"""MHP3rd motion ids per stream: a clip's id is `stream * SOURCE_BANK + slot`."""


class Unmapped(ValueError):
    """The rig's bone names do not say which bones its moveset drives."""


def record_to_bone(
    record_count: int, bone_count: int, offset: int, skip: Iterable[int]
) -> dict[int, int]:
    """`{record: bone}`, walking the bones from `offset` and stepping over `skip`."""
    skipped = set(skip)
    out: dict[int, int] = {}
    bone = offset
    for record in range(record_count):
        while bone in skipped:
            bone += 1
        if bone >= bone_count:
            break
        out[record] = bone
        bone += 1
    return out


def bone_to_record(
    record_count: int, bone_count: int, offset: int, skip: Iterable[int]
) -> dict[int, int]:
    """`{bone: record}`; a bone missing from it is undriven and stays at rest."""
    return {
        bone: record
        for record, bone in record_to_bone(record_count, bone_count, offset, skip).items()
    }


def driven(skeleton: Skeleton) -> list[int]:
    """The bones a moveset drives, in the order of its records: the body's, up to the chain a second
    root starts, less the loose ones."""
    roots = skeleton.roots()
    body = skeleton.bones[: roots[1] if len(roots) > 1 else None]
    return [index for index, bone in enumerate(body) if not (bone.name or b"").startswith(LOOSE)]


def for_moveset(
    clips: Iterable[Clip | None],
    skeleton: Skeleton,
    offset: int | None = None,
    skip: Sequence[int] | None = None,
) -> dict[int, int]:
    """`{bone: record}` for a moveset's record count, which every clip must share; `offset` and
    `skip` say it for a rig whose names do not."""
    counts = {len(clip.tracks) for clip in clips if clip is not None}
    if len(counts) != 1:
        raise ValueError(f"the moveset's clips disagree on their record count: {sorted(counts)}")
    count = counts.pop()
    if offset is not None or skip is not None:
        return bone_to_record(count, len(skeleton.bones), offset or 0, skip or ())
    bones = driven(skeleton)
    if len(bones) != count:
        raise Unmapped(
            f"the moveset has {count} records, the rig {len(bones)} bones to drive: pin "
            "bone_offset and skip_bones in [build] by the fork rule"
        )
    return {bone: record for record, bone in enumerate(bones)}


def body_fork(parents: Sequence[int]) -> int:
    """The lowest joint with more than one child, where the rig splits front from rear."""
    kids: dict[int, int] = {}
    for parent in parents:
        if parent >= 0:
            kids[parent] = kids.get(parent, 0) + 1
    return min((bone for bone, child_count in kids.items() if child_count > 1), default=0)


def loc_below_fork(parents: Sequence[int], loc_bones: Iterable[int]) -> list[int]:
    """The bones of `loc_bones` below the body fork, which translate only one half of the
    animal; empty when the mapping passes the fork rule."""
    fork = body_fork(parents)
    above = _ancestors(parents, fork)
    return sorted(bone for bone in loc_bones if bone >= 0 and bone not in above)


def _ancestors(parents: Sequence[int], bone: int) -> set[int]:
    """`bone` and every joint above it."""
    out: set[int] = set()
    while bone >= 0 and bone not in out:
        out.add(bone)
        bone = parents[bone] if bone < len(parents) else -1
    return out
