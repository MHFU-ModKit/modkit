# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The donor's look at its target as the framework turns it (`mhfu.em_look`): the neck joints its
overlay lets turn, on the port's rig, and the clips its handlers turn them in.

    look, findings = table(manifest, data, built)    # None for a donor that never looks
    look.module()                                    # the moves module's `look` table

Read from MHP3rd's files at each build for every port with a `[brain]` on its donor's own skeleton;
a manifest says nothing about it. The engine shares the bearing of the target out by the joints'
reach; a handler asks for it an AI frame at a time (`p3hits.Step.look`), in the donors read the same
way wherever a clip plays, so the port looks by the clip.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from mhfu import addresses
from mhfu.entries import ACTION_INPUT_BASE
from mhfu.findings import Finding, Level
from mhfu.overlay import Overlay
from mhfu_ai_script.check import finding_at

from ..build import Built
from ..data import Data
from ..layout import Layout
from ..manifest import Manifest, own_pair
from ..p3hits import Walk
from ..p3moveset import RESTS, Pairs
from ..p3species import Species
from ..rig import Rig
from . import own
from ._report import hand_over
from .own import Report

__all__ = ["Look", "Neck", "clips", "expanded", "joints", "necks", "table"]

DESCRIPTOR_LOOK = 0x94
"""A species descriptor's pointer to its joint records, 0 for none."""
RECORD = struct.Struct("<iB3xiI8x")
"""A joint record: bone, kind, slot, the YAW units it turns at most. Bone -1 ends them."""
TURNS = 1
"""The kind of a joint that turns."""
MOST_RECORDS = 16


class Neck(NamedTuple):
    """A donor bone that turns toward the target."""

    bone: int
    reach: int
    """The YAW units it turns at most."""


@dataclass(frozen=True)
class Look:
    """What turns on the port, and in which of its entries."""

    joints: tuple[tuple[int, int, int], ...]
    """`(joint, end, reach)`, the lowest first: it turns the joints from `joint` up to `end`."""
    clips: tuple[tuple[int, float], ...]
    """`(entry, rate)`: the share of its reach a joint turns by in an AI frame at most."""

    def module(self) -> dict[str, Any]:
        """The moves module's `look` table: `mhfu.em_look`'s."""
        return {
            "joints": self.joints,
            "clips": [(entry + ACTION_INPUT_BASE, rate) for entry, rate in self.clips],
        }


def necks(ovl: Overlay, descriptor: int) -> tuple[Neck, ...]:
    """The joints the species with that descriptor turns, as the engine goes through them."""
    records = ovl.u32(descriptor + DESCRIPTOR_LOOK)
    out: list[Neck] = []
    for index in range(MOST_RECORDS if records else 0):
        bone, kind, _, reach = RECORD.unpack(ovl.read(records + RECORD.size * index, RECORD.size))
        if bone < 0:
            break
        if kind == TURNS:
            out.append(Neck(bone, reach))
    return tuple(out)


def joints(rig: Rig, donor: Iterable[Neck]) -> tuple[tuple[int, int, int], ...]:
    """`Look.joints` on the port's rig; ValueError where what hangs on one is no run of joints."""
    out = []
    for bone, reach in donor:
        joint = rig.joint_of[bone]
        hangs = {joint}
        for child in range(joint + 1, rig.animated):
            if rig.parents[child] in hangs:
                hangs.add(child)
        end = max(hangs) + 1
        if len(hangs) != end - joint:
            raise ValueError(f"the joints on joint {joint} (donor bone {bone}) are not in a row")
        out.append((joint, end, reach))
    return tuple(sorted(out))


def clips(walk: Walk, pairs: Iterable[Pairs]) -> dict[int, set[float]]:
    """The rates each clip that `pairs` play looks at, 0 where a pair does not look in it."""
    out: dict[int, set[float]] = {}
    for key in pairs:
        pair = walk.moveset.pairs.get(key)
        if pair is None or pair.handler is None:
            continue
        for arm in walk.arms(pair):
            for step in arm.plan.steps:
                out.setdefault(step.clip, set()).add(round(step.look, 4))
    return out


def derive(
    donor: Sequence[Neck], looked: Mapping[int, set[float]], rig: Rig, placed: Layout
) -> tuple[Look | None, list[Finding]]:
    """The table from the donor's joints and the rates of the clips the port plays."""
    found: list[Finding] = []

    def say(level: Level, code: str, text: str) -> None:
        found.append(finding_at(level, code, text, None, "look"))

    rates: dict[int, float] = {}
    for clip, asked in sorted(looked.items()):
        if not any(asked):
            continue
        rates[clip] = max(asked)
        if len(asked) > 1:
            say(
                "warning",
                "P3_LOOK_CLIP",
                f"clip {clip} is played at the rates {sorted(asked)}: it looks at {rates[clip]}",
            )
    if not donor or not rates:
        return None, found
    if not rig.joint_of:
        say("info", "P3_LOOK_RIG", "the port rides its host's skeleton: it does not look")
        return None, found
    entries = tuple(
        (entry, rates[clip]) for entry, clip in sorted(placed.entries.items()) if clip in rates
    )
    most_joints, most_clips = int(addresses.EM_LOOK_JOINTS), int(addresses.EM_LOOK_CLIPS)
    if len(donor) > most_joints or len(entries) > most_clips:
        text = f"{len(donor)} joints and {len(entries)} clips, the framework holds {most_joints} "
        say("error", "P3_LOOK_SIZE", f"{text}and {most_clips}")
        return None, found
    try:
        return Look(joints(rig, donor), entries), found
    except (KeyError, ValueError) as error:
        say("error", "P3_LOOK_RIG", f"its neck is not on the port's rig: {error}")
        return None, found


def table(port_manifest: Manifest, data: Data, built: Built) -> tuple[Look | None, list[Finding]]:
    """The look of a port with a `[brain]`, as `own.expanded` leaves it and `built` of it, and the
    findings; None without."""
    brain_spec = port_manifest.brain
    if brain_spec is None:
        return None, []
    slot = Species.read(data.p3rd).slots[brain_spec.donor][brain_spec.slot]
    donor = necks(data.p3rd.overlay(slot.file), slot.addr)
    if not donor:
        return None, []
    # the pairs a derived move hands over to are played too
    derived = {pair for name in port_manifest.moves if (pair := own_pair(name)) is not None}
    looked = clips(own.donor_walk(port_manifest, data), sorted(derived.union(RESTS)))
    return derive(donor, looked, built.rig, built.layout)


def expanded(
    port_manifest: Manifest, data: Data, built: Built, report: Report | None = None
) -> Look | None:
    """`table`, each finding handed to `report`; `ManifestError` for the first error."""
    look, found = table(port_manifest, data, built)
    hand_over(found, report)
    return look
