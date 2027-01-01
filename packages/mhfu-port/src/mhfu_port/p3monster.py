# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""An MHP3rd monster fitted to its host: the donor's model, rig and moveset, a step a function, so
a tool or a test can stop at any of them."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mhp_formats import fu, p3rd
from mhp_formats.anim import Clip
from mhp_formats.pac import Pac
from mhp_formats.pmo import Influence
from mhp_formats.skeleton import Skeleton
from mhp_formats.tmh import Tmh

from . import donors, effects, fk, mesh, motion, p3effects, records, thinning, travel
from . import layout as layouts
from . import rig as rigs
from .build import Fitted, Host
from .data import Data
from .layout import Layout
from .manifest import Build, Manifest, Source
from .mesh import PALETTE, Part, Skinned
from .p3files import files
from .rig import Rig

__all__ = [
    "Monster",
    "animated",
    "animation",
    "parts",
    "read",
    "record_map",
    "rigged",
    "skin",
]


@dataclass(frozen=True)
class Monster(donors.Monster):
    """An MHP3rd monster's parts, as its files hold them."""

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

    def moveset(self, build_spec: Build) -> donors.Moveset:
        """By MHP3rd id, with the port's map from animation record to bone."""
        return donors.Moveset(self.clips, self.skeleton, record_map(self, build_spec))

    def meshes(self) -> list[tuple[int, list[int]]]:
        """A mesh is a mesh record, all its groups together."""
        every = iter(mesh.parts(self.model))
        drawn = [[next(every) for _ in source.groups] for source in self.model.meshes]
        return [
            (sum(len(part.triangles) for part in group), sorted({part.texture for part in group}))
            for group in drawn
        ]

    def layout(self, port_manifest: Manifest, host: Host) -> Layout:
        """The manifest's, else the packer's."""
        placed = layouts.for_manifest(port_manifest, self.clips, host.anim)
        clips = layouts.clips(placed, self.clips)
        return dataclasses.replace(
            placed, frames={entry: motion.frames(clip) for entry, clip in clips.items()}
        )

    def fitted(self, port_manifest: Manifest, host: Host) -> Fitted:
        """On the rig `[build]` asks for, with the turns its clips make."""
        spec = port_manifest.build
        record_of = record_map(self, spec)
        rig = rigged(spec, self, host, record_of)
        placed = self.layout(port_manifest, host)
        anim = animation(self, host, rig, record_of, placed, spec.ground_lift)
        turned = travel.turns(anim, rig.skeleton, layouts.authored(port_manifest, placed))
        return Fitted(
            rig=rig,
            skinned=skin(parts(self, spec), rig.joint_of),
            scale=self.model.scale,
            textures=self.textures,
            anim=anim,
            layout=dataclasses.replace(placed, turns=turned),
            clips=len({id(clip) for clip in self.clips.values()}),
            effects=self.effects,
            tail=host.pac.tail,
        )

    def clip(self, port_manifest: Manifest, host: Host, number: int) -> Clip:
        """`number` is an MHP3rd id, in the layout or not."""
        if number not in self.clips:
            raise KeyError(f"the original has no clip {number}")
        spec = port_manifest.build
        record_of = record_map(self, spec)
        rig = rigged(spec, self, host, record_of)
        alone = Layout({0: number})
        pack = animation(self, host, rig, record_of, alone, spec.ground_lift)
        clip = fk.rig_clip(pack, 0, rig.skeleton)
        if clip is None:
            raise ValueError(f"clip {number} builds to no motion")
        return clip


def read(source: Source, data: Data) -> Monster:
    """The donor's model PAC, geometry and moveset."""
    file = files(source)
    raw = data.p3rd.read(file.model)
    pac = Pac.from_bytes(raw)
    entries = pac.entries
    skeleton = next(
        (Skeleton.from_bytes(entry) for entry in entries if Skeleton.sniff(entry)), None
    )
    if skeleton is None:
        raise ValueError(f"MHP3rd file {file.model} carries no skeleton")
    model = mesh.donor(raw, data.p3rd.read(file.geo))
    if not any(any(part.influences) for part in mesh.parts(model)):
        raise ValueError(f"MHP3rd file {file.geo} carries no skin weights")
    return Monster(
        model=model,
        skeleton=skeleton,
        textures=next((entry for entry in entries if Tmh.sniff(entry)), None),
        clips=motion.moveset(data.p3rd.read(file.anim)),
        effects=effects.from_p3rd(pac),
        effect_package=entries[p3effects.PACKAGE] if len(entries) > p3effects.PACKAGE else b"",
    )


def record_map(monster: Monster, build_spec: Build) -> dict[int, int]:
    """`{donor bone: record}`; the manifest's `bone_offset` and `skip_bones` override the rig's."""
    return records.for_moveset(
        monster.clips.values(),
        monster.skeleton,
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


def rigged(build_spec: Build, monster: Monster, host: Host, record_of: Mapping[int, int]) -> Rig:
    """The donor's own rig with the bones the port animates."""
    count = animated(build_spec, record_of, len(monster.skeleton.bones))
    return rigs.from_donor(monster.skeleton, host.skeleton, count)


def parts(monster: Monster, build_spec: Build) -> list[Part]:
    """The donor's draw groups, less those riding a `drop_joints` bone."""
    out = mesh.parts(monster.model)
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


def animation(
    monster: Monster,
    host: Host,
    rig: Rig,
    record_of: Mapping[int, int],
    placed: Layout,
    lift: float = 0.0,
) -> fu.Anim:
    """The donor's moveset on the rig's joints in the entries `placed` gives it, cut where it
    cuts, its pelvis raised by `lift` world units, the entries `placed` lifts raised frame by frame
    (`travel.raised`), and its travel and turns where the engine takes them (`travel.carry`).
    Entries it leaves stay empty. Its clips come with fewer keys (`thinning.thin`)."""
    clips: Mapping[int, Clip] = monster.clips
    if lift:
        bone_of_record = {record: bone for bone, record in record_of.items()}
        parents = [bone.parent for bone in monster.skeleton.bones]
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
        host.anim,
        rig.streams,
        track_of,
    )
    if placed.lifts:
        out = travel.raised(out, rig.skeleton, placed.lifts)
    return thinning.thin(travel.carry(out, rig.skeleton))
