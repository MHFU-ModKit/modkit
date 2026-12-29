# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a port is hit and for how much, from its donor: MHP3rd's hurt volumes and damage grids as
the hurtboxes and hitzone states the host's tables take.

    hurts, grids = read(overlay, slot.addr)
    out, findings = expand(manifest, data)      # with the donor's, where the manifest has none

Without them a port is hit where its host is, on the host's joint numbers. A manifest says one
thing: which donor parts feed which of the host's, `[parts.<name>] source`, for the host's handlers
flinch, break and cut by part. The rest is read at each build and nothing of it is saved.
"""

from __future__ import annotations

import math
import struct
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import reduce
from operator import or_
from typing import NamedTuple

from mhfu import hitzone
from mhfu.files import em_label
from mhfu.findings import Finding, Level
from mhfu.memory import Memory
from mhfu.overlay import Overlay
from mhfu_ai_script.check import finding_at

from .. import build, fk
from ..data import Data
from ..manifest import JOINER, ROWS, HitzoneState, Hurtbox, Manifest
from ..p3hits import DESCRIPTOR_HITS, END_OF_SET, SHAPES
from ..p3species import Species
from ..volumes import Floats, Point, Ridden, ride

__all__ = ["HOST_HEAD", "Grid", "Hurt", "expand", "heads_of", "read"]

Grid = tuple[tuple[int, ...], ...]

DESCRIPTOR_HURT = 0x1C
"""A species descriptor's pointer to its hurt volumes."""
HURT = struct.Struct("<6HI4f3f")
"""One: bone, second bone, shape, grid row, part, kind, flags, radius, offset, far end."""
MOST_HURTS = 64
GRIDS = (0x14, 0x18)
"""The hit block's pointers to its damage grids, 0 for none: calm, then worked up."""
GRID_ROWS, GRID_COLS = 8, 10
"""Percentages in the order of the host's columns 1 to 9, then one no damage goes by."""
SEVERED = 0x1
"""The flag of a volume that goes with the cut tail; the host marks one by the record before it."""
LEGS, REACH = 0x9, 0x12
"""Bits of the kind: the lower legs', and those of the sphere about the body no weapon meets."""
UNMET = 0x152
"""Bits of the kind a weapon passes by: `REACH`'s and those of a volume for something else."""
HOST_LEGS, HOST_REACH = 0x101, (0x5, 0x300)
"""The host's flags for the two, by the species both games have."""
HOST_HEAD = 1 << 27
"""The host's flag for the volume of the head."""


class Hurt(NamedTuple):
    """One volume the donor is hit in."""

    bone: int
    bone2: int
    shape: str
    row: int
    part: int
    kind: int
    flags: int
    radius: float
    offset: Point
    far: Point

    @property
    def reach(self) -> bool:
        """Whether it is the sphere about the body, which no weapon meets."""
        return self.kind & REACH == REACH

    @property
    def carried(self) -> bool:
        """Whether the host has a use for it: what a weapon meets, and the sphere about the body."""
        return self.reach or not self.kind & UNMET

    @property
    def records(self) -> int:
        """How many the host's table takes for each volume of it."""
        return 2 if self.flags & SEVERED or self.reach else 1


def read(ovl: Overlay, descriptor: int) -> tuple[tuple[Hurt, ...], tuple[Grid, ...]]:
    """The hurt volumes and the grids of the species whose descriptor is at `descriptor`."""
    address = ovl.u32(descriptor + DESCRIPTOR_HURT)
    hurts: list[Hurt] = []
    while len(hurts) < MOST_HURTS and address in ovl.initialised and ovl.u16(address) != END_OF_SET:
        bone, bone2, shape, row, part, kind, flags, radius, *ends = HURT.unpack(
            ovl.read(address, HURT.size)
        )
        name = SHAPES[shape] if shape < len(SHAPES) else str(shape)
        near, far = (ends[0], ends[1], ends[2]), (ends[3], ends[4], ends[5])
        hurts.append(Hurt(bone, bone2, name, row, part, kind, flags, radius, near, far))
        address += HURT.size
    block = ovl.u32(descriptor + DESCRIPTOR_HITS)
    tables = [ovl.u32(block + field) for field in GRIDS] if block in ovl.initialised else []
    grids = tuple(
        tuple(tuple(ovl.read(at + GRID_COLS * row, GRID_COLS)) for row in range(GRID_ROWS))
        for at in tables
        if at in ovl.initialised
    )
    return tuple(hurts), grids


def expand(port_manifest: Manifest, data: Data) -> tuple[Manifest, list[Finding]]:
    """`port_manifest` with the donor's hurt volumes and grids, each where it has none of its own;
    itself without a `[brain]`, and with a warning where no part names its `source`."""
    brain = port_manifest.brain
    if brain is None or port_manifest.hurtboxes:
        return port_manifest, []
    found: list[Finding] = []

    def say(level: Level, code: str, text: str) -> None:
        found.append(finding_at(level, code, text, None, "parts"))

    species = port_manifest.port.host_species
    space, overlay = hitzone.space(data.mhfu, species), data.mhfu.species_overlay(species)
    host = hitzone.own_set(space, overlay, species)
    if host is None:
        say("warning", "P3_HURT_HOST", f"{em_label(species)}'s hurt volumes are unknown: kept")
        return port_manifest, found
    donor_source, host_source = build.donor(port_manifest, data), build.host(port_manifest, data)
    record_of = build.record_map(donor_source, port_manifest.build)
    binding = build.bound(port_manifest.build, donor_source, host_source, record_of)
    bind = fk.Rig.from_skeleton(binding.rig.skeleton).bind_joints
    part_of = {part: named.index for named in port_manifest.parts.values() for part in named.source}
    if not part_of:
        if binding.mode == "source_skeleton":
            off = sum(
                volume.bone >= len(bind) and volume.bone not in hitzone.MARKER_BONES
                for volume in host.volumes
            )
            say(
                "warning",
                "P3_HURT_HOST",
                f"hit where {em_label(species)} is, {off} of {len(host.volumes)} volumes off this "
                "rig: no [parts] names its source",
            )
        return port_manifest, found
    slot = Species.read(data.p3rd).slots[brain.donor][brain.slot]
    volumes, grids = read(data.p3rd.overlay(slot.file), slot.addr)
    hurts, other = one_shape([volume for volume in volumes if volume.carried])
    if other:
        text = f"{len(other)} volumes of its other shape are left out: the host's never change"
        say("info", "P3_HURT_SHAPE", text)
    if lost := sorted({hurt.part for hurt in hurts} - part_of.keys()):
        say("error", "P3_HURT_PART", f"donor part {', '.join(map(str, lost))}: no part's source")
        return port_manifest, found
    heads = heads_of(host)
    laid = lay(hurts, binding.joint_of, bind, len(host.volumes))
    if off_rig := [str(hurt.bone) for hurt, rows in zip(hurts, laid, strict=True) if not rows]:
        said = ", ".join(off_rig)
        say("warning", "P3_HURT_RIG", f"volumes on bones the rig has not, left out: {said}")
    row_of = folded(grids)
    hurtboxes = [
        box
        for hurt, rows in zip(hurts, laid, strict=True)
        for row in rows
        for box in boxes(hurt, row, part_of[hurt.part], row_of[hurt.row], heads)
    ]
    if len(hurtboxes) > len(host.volumes):
        say(
            "warning",
            "P3_HURT_ROOM",
            f"{len(hurtboxes)} volumes, {em_label(species)}'s table holds {len(host.volumes)}",
        )
    if lacking := [row for row in row_of if row != row_of[row] and row_used(hurts, row)]:
        said = ", ".join(f"{row} as {row_of[row]}" for row in lacking)
        say("info", "P3_HURT_ROW", f"donor grid row {said}: the host has {len(ROWS)}")
    zones = port_manifest.hitzones or states(space, species, grids)
    return replace(port_manifest, hurtboxes=hurtboxes, hitzones=zones), found


def one_shape(hurts: Sequence[Hurt]) -> tuple[list[Hurt], list[Hurt]]:
    """The volumes a donor of two shapes is hit in most of the time, then the rest: one that rolls
    up flags each volume with the shape it is for. Any other donor's are all of the first."""
    shapes = Counter(hurt.flags & ~SEVERED for hurt in hurts if not hurt.reach)
    if len(shapes) < 2 or sum(shapes) != reduce(or_, shapes) or 0 in shapes:
        return list(hurts), []
    main = max(shapes, key=shapes.__getitem__)
    rest = [hurt for hurt in hurts if not hurt.reach and hurt.flags & ~SEVERED != main]
    return [hurt for hurt in hurts if hurt not in rest], rest


def heads_of(host: hitzone.VolumeSet) -> set[int]:
    """The parts whose volumes the host's hurt volumes mark as the head's."""
    return {volume.part for volume in host.volumes if volume.flags & HOST_HEAD}


def row_used(hurts: Sequence[Hurt], row: int) -> bool:
    return any(hurt.row == row for hurt in hurts)


def lay(
    hurts: Sequence[Hurt], joint_of: Mapping[int, int], bind: Floats, room: int
) -> list[list[Ridden]]:
    """Each volume on the port's joints; one across two bones in halves, which bend with the joint,
    the longest first while `room` records hold them."""
    laid = [ride(hurt, joint_of, bind, halved=False) for hurt in hurts]
    free = room - sum(len(rows) * hurt.records for hurt, rows in zip(hurts, laid, strict=True))

    def length(index: int) -> float:
        return max((math.dist(row.offset, row.far or row.offset) for row in laid[index]), default=0)

    for index in sorted(range(len(hurts)), key=length, reverse=True):
        halves = ride(hurts[index], joint_of, bind)
        more = (len(halves) - len(laid[index])) * hurts[index].records
        if 0 < more <= free:
            laid[index], free = halves, free - more
    return laid


def boxes(hurt: Hurt, row: Ridden, part: int, zone: int, heads: set[int]) -> list[Hurtbox]:
    """The host's records for one volume, with the mark before one that goes with the tail."""
    flags = HOST_REACH if hurt.reach else (HOST_LEGS if hurt.kind & LEGS == LEGS else 0,)
    label = f"donor part {hurt.part}"
    out = [
        Hurtbox(
            row.joint,
            row.radius,
            part,
            zone,
            row.shape,
            row.offset,
            row.far,
            flag | (HOST_HEAD if part in heads and not hurt.reach else 0),
            label,
        )
        for flag in flags
    ]
    mark = [Hurtbox(JOINER, 0.0, 0, 1, label="cut with the tail")]
    return [*mark, *out] if hurt.flags & SEVERED else out


def folded(grids: Sequence[Grid]) -> dict[int, int]:
    """Donor grid row -> the host's: its own, or where the host has no such row the one most like
    it."""

    def apart(row: int, other: int) -> int:
        return sum(
            abs(left - right)
            for grid in grids
            for left, right in zip(grid[row], grid[other], strict=True)
        )

    return {
        row: row if row in ROWS else min(ROWS, key=lambda other: apart(row, other))
        for row in range(GRID_ROWS)
    }


def states(space: Memory, species: int, grids: Sequence[Grid]) -> list[HitzoneState]:
    """The donor's grids for the host's states, its last one for a state it has not; the host's
    own column 0, which no damage goes by."""
    host = hitzone.species_hitzones(space, species)
    if host is None or not grids:
        return []
    return [
        HitzoneState(
            f"donor {min(state, len(grids) - 1)}",
            [
                [own[0], *theirs[: hitzone.GRID_COLS - 1]]
                for own, theirs in zip(
                    zone.rows, grids[min(state, len(grids) - 1)][: len(ROWS)], strict=True
                )
            ],
        )
        for state, zone in enumerate(host.states)
    ]
