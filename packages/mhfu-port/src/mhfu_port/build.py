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
from typing import Literal

from mhp_formats import fu, p3rd, pmo
from mhp_formats.anim import Clip
from mhp_formats.pac import Pac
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
    retarget,
    thinning,
    travel,
)
from . import layout as layouts
from . import rig as rigs
from . import skin as skins
from .data import Data
from .layout import Layout
from .manifest import Build, Manifest, Skin
from .mesh import Part, Skinned
from .model import ANIMATION, MODEL, SKELETON, TEXTURES
from .rig import Rig

__all__ = [
    "Binding",
    "Built",
    "Donor",
    "Host",
    "Mode",
    "animated",
    "animation",
    "authored",
    "binding",
    "bound",
    "build",
    "donor",
    "host",
    "layout",
    "pac",
    "parts",
    "record_map",
    "skin",
]

Mode = Literal["source_skeleton", "retarget"]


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
    model: pmo.Pmo | None
    """None where the PAC carries no PMO, which rules out a transferred skin."""
    anim: fu.Anim


@dataclass(frozen=True)
class Binding:
    """The rig the port ships and how the donor's bones land on it."""

    mode: Mode
    rig: Rig
    bone_of: dict[int, int | None]
    """Output joint -> the donor bone whose motion it plays; None or missing rests."""
    joint_of: dict[int, int]
    """Donor bone -> the output joint its skin rides; a bone missing here loses its weight."""
    dead: frozenset[int]
    """Animated joints nothing drives, which no guessed skin may ride."""


@dataclass(frozen=True)
class Summary:
    mode: Mode
    skin: Skin
    """The skin built, after the upgrade and the fallbacks."""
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
                f"{self.mode}, skin {self.skin}",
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
    return Donor(
        model=mesh.donor(raw, data.p3rd.read(port_manifest.source.geo)),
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
        model=pmo.Pmo.from_bytes(entry[MODEL]) if pmo.Pmo.sniff(entry[MODEL]) else None,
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


def binding(build_spec: Build, donor_source: Donor, host_source: Host, animated: int) -> Binding:
    """The donor's own rig with `animated` bones (`source_skeleton`), or the host's with each
    host joint matched to a donor bone and the animated joints left unmatched dead."""
    if build_spec.source_skeleton:
        rig = rigs.from_donor(donor_source.skeleton, host_source.skeleton, animated)
        bone_of: dict[int, int | None] = {joint: bone for bone, joint in rig.joint_of.items()}
        return Binding("source_skeleton", rig, bone_of, dict(rig.joint_of), frozenset())
    rig = rigs.from_host(host_source.skeleton)
    match = retarget.match(donor_source.skeleton, host_source.skeleton)
    joint_of: dict[int, int] = {}
    for joint in sorted(match):
        bone = match[joint]
        if bone is not None:
            joint_of.setdefault(bone, joint)
    dead = frozenset(joint for joint in range(rig.animated) if match.get(joint) is None)
    return Binding("retarget", rig, dict(match), joint_of, dead)


def bound(
    build_spec: Build, donor_source: Donor, host_source: Host, record_of: Mapping[int, int]
) -> Binding:
    """The `binding` with the bones the port animates."""
    count = animated(build_spec, record_of, len(donor_source.skeleton.bones))
    return binding(build_spec, donor_source, host_source, count)


# 4. the geometry


def parts(donor_source: Donor, build_spec: Build) -> list[Part]:
    """The donor's draw groups, less those riding a `drop_joints` bone."""
    out = mesh.parts(donor_source.model)
    return mesh.drop(out, build_spec.drop_joints) if build_spec.drop_joints else out


def skin(
    parts: Sequence[Part], build_spec: Build, bind: Binding, host_source: Host
) -> tuple[list[Skinned], Skin]:
    """The parts bound to the rig, and the skin used: `auto` means `source` on the donor's own
    rig when the donor carries weights; `source` without weights and `transfer` without a host
    PMO fall back to `auto`."""
    weighted = any(vertex_influences for part in parts for vertex_influences in part.influences)
    mode = build_spec.skin
    if mode == "auto" and bind.mode == "source_skeleton" and weighted:
        mode = "source"
    if mode == "source" and weighted:
        return skins.source(parts, bind.joint_of), "source"
    if mode == "transfer" and host_source.model is not None:
        return skins.transfer(
            parts, host_source.model, bind.rig.parents, dead=bind.dead
        ), "transfer"
    rig = bind.rig
    out = skins.auto(
        parts, rig.bind, rig.parents, exclude=bind.dead, blend_count=build_spec.blend_count
    )
    skins.weld(out, rig.bind)
    return out, "auto"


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
    bind: Binding,
    record_of: Mapping[int, int],
    placed: Layout,
    lift: float = 0.0,
) -> fu.Anim:
    """The donor's moveset on the rig's joints in the entries `placed` gives it, cut where it
    cuts, its pelvis raised by `lift` world units, the entries `placed` lifts raised frame by frame
    (`travel.raised`), and on its own rig its travel and turns where the engine takes them
    (`travel.carry`). Entries it leaves keep the host's clips on the host's rig. Its own clips
    come with fewer keys (`thinning.thin`)."""
    clips: Mapping[int, Clip] = donor_source.clips
    if lift:
        bone_of_record = {record: bone for bone, record in record_of.items()}
        parents = [bone.parent for bone in donor_source.skeleton.bones]
        pelvis = motion.pelvis(clips.values(), bone_of_record, parents)
        if pelvis is not None:
            clips = motion.lift(clips, lift, pelvis)
    # records are not positional in either mode: joint -> donor bone -> record
    track_of = {
        joint: record_of.get(bone) for joint, bone in bind.bone_of.items() if bone is not None
    }
    keep = bind.mode == "retarget"
    if not keep:
        pad_track, root_track = track_of.get(0), track_of.get(travel.root(bind.rig.skeleton))
        if pad_track is not None and root_track is not None:
            clips = travel.hipped(clips, pad_track, root_track)
    played = layouts.clips(placed, clips)
    out = motion.build(
        played,
        {entry: entry for entry in played},
        host_source.anim,
        bind.rig.streams,
        track_of,
        keep,
    )
    if placed.lifts:
        out = travel.raised(out, bind.rig.skeleton, placed.lifts)
    out = out if keep else travel.carry(out, bind.rig.skeleton)
    return thinning.thin(out, keep=host_source.anim)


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
    bind = bound(port_manifest.build, donor_source, host_source, record_of)
    kept = parts(donor_source, port_manifest.build)
    skinned, skin_used = skin(kept, port_manifest.build, bind, host_source)
    model = mesh.build(skinned, donor_source.model.scale, tip=bind.rig.tip)
    placed = layout(port_manifest, donor_source, host_source)
    anim = animation(
        donor_source, host_source, bind, record_of, placed, port_manifest.build.ground_lift
    )
    turned = travel.turns(anim, bind.rig.skeleton, authored(port_manifest, placed))
    placed = dataclasses.replace(placed, turns=turned)
    framed = effects.put(
        host_source.pac,
        port_manifest.effect_meshes,
        donor_source.effects,
        projectiles.drawn(port_manifest),
        projectiles.flying(port_manifest),
    )
    frame = dataclasses.replace(host_source, pac=framed.pac)
    out = pac(frame, bind.rig, model, donor_source.textures, anim)
    summary = Summary(
        mode=bind.mode,
        skin=skin_used,
        lead_pad=bind.rig.lead_pad,
        streams=tuple(bind.rig.streams),
        groups=len(kept),
        vertices=sum(len(part.positions) for part in kept),
        clips=len({id(clip) for clip in donor_source.clips.values()}),
        placed=len(placed.entries),
        entries=placed.capacity,
        size=len(out),
        host_size=len(host_source.pac.to_bytes()),
    )
    return Built(out, summary, placed, bind.rig, framed.slots)
