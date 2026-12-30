# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Building a port from its manifest: the donor's model, rig and moveset on the host's PAC.

`build` runs the steps below in order; each is a function of the ones before, so a tool or a
test can stop at any of them.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from mhp_formats import fu, p3rd, pmo
from mhp_formats.anim import Clip
from mhp_formats.pac import Pac
from mhp_formats.pmo import Influence
from mhp_formats.skeleton import Skeleton
from mhp_formats.tmh import Tmh

from . import (
    constraints,
    effects,
    mesh,
    motion,
    p3effects,
    projectiles,
    records,
    thinning,
    travel,
)
from . import layout as layouts
from . import rig as rigs
from .data import Data
from .layout import Layout
from .manifest import Build, Manifest
from .mesh import PALETTE, Part, Skinned
from .model import ANIMATION, MODEL, SKELETON, TEXTURES
from .rig import Rig

__all__ = [
    "Built",
    "Donor",
    "Host",
    "animated",
    "animation",
    "authored",
    "build",
    "donor",
    "host",
    "layout",
    "pac",
    "parts",
    "record_map",
    "rigged",
    "skin",
]


@dataclass(frozen=True)
class Donor:
    """The MHP3rd monster."""

    model: p3rd.Pmo
    skeleton: Skeleton
    textures: bytes | None
    """Its TMH as stored; None keeps the host's."""
    clips: dict[int, Clip]
    """Its moveset by MHP3rd id (`motion.clip_id`)."""
    effects: effects.Effects | None = None
    """What its projectiles are drawn from."""
    effect_package: bytes = b""
    """What `p3effects` reads."""


@dataclass(frozen=True)
class Host:
    """The MHFU model PAC the port rides."""

    pac: Pac
    skeleton: Skeleton
    anim: fu.Anim


@dataclass(frozen=True)
class Summary:
    lead_pad: int
    streams: tuple[int, ...]
    groups: int
    vertices: int
    clips: int
    """The donor's distinct clips."""
    placed: int
    """The clips in an executor entry."""
    entries: int
    """The host's executor entries."""
    size: int
    host_size: int

    def text(self) -> str:
        return "\n".join(
            (
                f"streams {'+'.join(map(str, self.streams))}, lead pad {self.lead_pad}",
                f"{self.groups} groups, {self.vertices} vertices, {self.clips} clips, "
                f"{self.placed} in the host's {self.entries} executor entries",
                f"{self.size} bytes, host {self.host_size} ({self.size - self.host_size:+d})",
            )
        )


@dataclass(frozen=True)
class Built:
    pac: bytes
    summary: Summary
    layout: Layout
    rig: Rig
    effect_slots: Mapping[str, int] = field(default_factory=dict)
    """`effects.Placed.slots`."""


# 1. the inputs


def donor(port_manifest: Manifest, data: Data) -> Donor:
    """The donor's model PAC, geometry and moveset."""
    raw = data.p3rd.read(port_manifest.source.file)
    pac = Pac.from_bytes(raw)
    entries = pac.entries
    skeleton = next(
        (Skeleton.from_bytes(entry) for entry in entries if Skeleton.sniff(entry)), None
    )
    if skeleton is None:
        raise ValueError(f"MHP3rd file {port_manifest.source.model} carries no skeleton")
    model = mesh.donor(raw, data.p3rd.read(port_manifest.source.geo))
    if not any(any(part.influences) for part in mesh.parts(model)):
        raise ValueError(f"MHP3rd file {port_manifest.source.geo} carries no skin weights")
    return Donor(
        model=model,
        skeleton=skeleton,
        textures=next((entry for entry in entries if Tmh.sniff(entry)), None),
        clips=motion.moveset(data.p3rd.read(port_manifest.source.anim)),
        effects=effects.from_p3rd(pac) if port_manifest.effect_meshes else None,
        effect_package=entries[p3effects.PACKAGE] if len(entries) > p3effects.PACKAGE else b"",
    )


def host(port_manifest: Manifest, data: Data) -> Host:
    """The host species' model PAC."""
    pac = Pac.from_bytes(data.mhfu.read(port_manifest.port.host_frame))
    entry = pac.entries
    return Host(
        pac=pac,
        skeleton=Skeleton.from_bytes(entry[SKELETON]),
        anim=fu.Anim.from_bytes(entry[ANIMATION]),
    )


# 2. the record map


def record_map(donor_source: Donor, build_spec: Build) -> dict[int, int]:
    """`{donor bone: record}`; the manifest's `bone_offset` and `skip_bones` override the rig's."""
    return records.for_moveset(
        donor_source.clips.values(),
        donor_source.skeleton,
        build_spec.bone_offset,
        build_spec.skip_bones,
    )


def animated(build_spec: Build, record_of: Mapping[int, int], bones: int) -> int:
    """The donor bones the port animates: the manifest's count, else up to the last driven
    bone, else (or out of range) the whole rig."""
    animated_count = (
        build_spec.animated
        if build_spec.animated is not None
        else max(record_of, default=bones - 1) + 1
    )
    return animated_count if 0 < animated_count <= bones else bones


# 3. the rig


def rigged(
    build_spec: Build, donor_source: Donor, host_source: Host, record_of: Mapping[int, int]
) -> Rig:
    """The donor's own rig with the bones the port animates."""
    count = animated(build_spec, record_of, len(donor_source.skeleton.bones))
    return rigs.from_donor(donor_source.skeleton, host_source.skeleton, count)


# 4. the geometry


def parts(donor_source: Donor, build_spec: Build) -> list[Part]:
    """The donor's draw groups, less those riding a `drop_joints` bone."""
    out = mesh.parts(donor_source.model)
    return mesh.drop(out, build_spec.drop_joints) if build_spec.drop_joints else out


def skin(parts: Sequence[Part], joint_of: Mapping[int, int]) -> list[Skinned]:
    """The donor's own weights: each donor bone through `joint_of` (a bone missing there drops
    and its weight goes to the vertex's others, or to joint 0 without any), each group capped at
    the palette's most weighted joints."""
    out = []
    for part in parts:
        rows = []
        for row in part.influences:
            acc: dict[int, float] = {}
            for bone, weight in row:
                joint = joint_of.get(bone, -1) if bone >= 0 and weight else -1
                if joint >= 0:
                    acc[joint] = acc.get(joint, 0.0) + weight
            rows.append(list((acc or {0: 1.0}).items()))
        out.append(Skinned(part, _cap(rows)))
    return out


def _cap(rows: list[list[Influence]]) -> list[list[Influence]]:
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


# 5. the motion


def layout(port_manifest: Manifest, donor_source: Donor, host_source: Host) -> Layout:
    """Each donor clip's executor entry: the manifest's, else the packer's."""
    placed = layouts.for_manifest(port_manifest, donor_source.clips, host_source.anim)
    clips = layouts.clips(placed, donor_source.clips)
    return dataclasses.replace(
        placed, frames={entry: motion.frames(clip) for entry, clip in clips.items()}
    )


def animation(
    donor_source: Donor,
    host_source: Host,
    rig: Rig,
    record_of: Mapping[int, int],
    placed: Layout,
    lift: float = 0.0,
) -> fu.Anim:
    """The donor's moveset on the rig's joints in the entries `placed` gives it, cut where it
    cuts, its pelvis raised by `lift` world units, the entries `placed` lifts raised frame by frame
    (`travel.raised`), and its travel and turns where the engine takes them (`travel.carry`).
    Entries it leaves stay empty. Its clips come with fewer keys (`thinning.thin`)."""
    clips: Mapping[int, Clip] = donor_source.clips
    if lift:
        bone_of_record = {record: bone for bone, record in record_of.items()}
        parents = [bone.parent for bone in donor_source.skeleton.bones]
        pelvis = motion.pelvis(clips.values(), bone_of_record, parents)
        if pelvis is not None:
            clips = motion.lift(clips, lift, pelvis)
    # records are not positional: joint -> donor bone -> record
    track_of = {joint: record_of.get(bone) for bone, joint in rig.joint_of.items()}
    pad_track, root_track = track_of.get(0), track_of.get(travel.root(rig.skeleton))
    if pad_track is not None and root_track is not None:
        clips = travel.hipped(clips, pad_track, root_track)
    played = layouts.clips(placed, clips)
    out = motion.build(
        played,
        {entry: entry for entry in played},
        host_source.anim,
        rig.streams,
        track_of,
    )
    if placed.lifts:
        out = travel.raised(out, rig.skeleton, placed.lifts)
    return thinning.thin(travel.carry(out, rig.skeleton))


def authored(port_manifest: Manifest, placed: Layout) -> dict[int, float]:
    """Entry -> the manifest's `turn` of the clip it holds."""
    out = {}
    for clip in port_manifest.clips.values():
        entry = placed.entry(clip)
        if clip.turn is not None and entry is not None:
            out[entry] = clip.turn
    return out


# 6. the PAC


def pac(
    host_source: Host, rig: Rig, model: pmo.Pmo, textures: bytes | None, anim: fu.Anim
) -> bytes:
    """The host's PAC with the port's skeleton, PMO, textures and animation in their entries.

    Raises `constraints.ConstraintError` where they break an engine rule."""
    constraints.check(model, rig.skeleton, anim)
    entries = list(host_source.pac.entries)
    entries[SKELETON] = rig.skeleton.to_bytes()
    entries[MODEL] = model.to_bytes()
    if textures is not None:
        entries[TEXTURES] = textures
    entries[ANIMATION] = anim.to_bytes()
    return Pac(entries, host_source.pac.align, host_source.pac.tail).to_bytes()


def build(port_manifest: Manifest, data: Data) -> Built:
    """The port's model PAC."""
    donor_source, host_source = donor(port_manifest, data), host(port_manifest, data)
    record_of = record_map(donor_source, port_manifest.build)
    rig = rigged(port_manifest.build, donor_source, host_source, record_of)
    kept = parts(donor_source, port_manifest.build)
    skinned = skin(kept, rig.joint_of)
    model = mesh.build(skinned, donor_source.model.scale, tip=rig.tip)
    placed = layout(port_manifest, donor_source, host_source)
    anim = animation(
        donor_source, host_source, rig, record_of, placed, port_manifest.build.ground_lift
    )
    turned = travel.turns(anim, rig.skeleton, authored(port_manifest, placed))
    placed = dataclasses.replace(placed, turns=turned)
    framed = effects.put(
        host_source.pac,
        port_manifest.effect_meshes,
        donor_source.effects,
        projectiles.drawn(port_manifest),
        projectiles.flying(port_manifest),
    )
    frame = dataclasses.replace(host_source, pac=framed.pac)
    out = pac(frame, rig, model, donor_source.textures, anim)
    summary = Summary(
        lead_pad=rig.lead_pad,
        streams=tuple(rig.streams),
        groups=len(kept),
        vertices=sum(len(part.positions) for part in kept),
        clips=len({id(clip) for clip in donor_source.clips.values()}),
        placed=len(placed.entries),
        entries=placed.capacity,
        size=len(out),
        host_size=len(host_source.pac.to_bytes()),
    )
    return Built(out, summary, placed, rig, framed.slots)
