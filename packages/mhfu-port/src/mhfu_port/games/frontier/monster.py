# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A Monster Hunter Frontier monster fitted to its host: its own skeleton, mesh, textures and clips.

`read` takes a monster PAC as ReFrontier unpacks it; modkit neither decrypts nor decompresses
Frontier's files.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from mhp_formats import Vec3, fu
from mhp_formats.anim import Clip
from mhp_formats.frontier import Anim, Fmod, fmod
from mhp_formats.frontier.anim import narrow
from mhp_formats.pmo import Triangle
from mhp_formats.skeleton import Skeleton
from mhp_formats.tmh import Clut, Tmh, TmhImage
from PIL import Image

from ... import constraints, donors, effects, fk, mesh, motion, thinning
from ... import layout as layouts
from ... import rig as rigs
from ...build import Fitted, Host
from ...layout import Layout
from ...manifest import Build, Manifest
from ...mesh import Part, Skinned

__all__ = [
    "Monster",
    "animation",
    "effect_parts",
    "parts",
    "read",
    "texture",
]

_TEXTURE_LIMIT = 512
"""The widest and tallest texture the GE samples."""
_CLUT8, _RGBA8888 = 5, 3
"""The TMH pixel and palette formats written, a big monster's own."""


@dataclass
class Monster(donors.Monster):
    """A Frontier monster's parts, as its files hold them."""

    model: Fmod
    skeleton: Skeleton
    textures: list[Image.Image]
    anim: Anim
    effects: Fmod | None = None
    """The model its projectiles and bursts are drawn from."""
    effect_textures: list[Image.Image] = field(default_factory=list)

    def moveset(self, build_spec: Build) -> donors.Moveset:
        """By the entry a clip has in its pack; bone and animation record share a number."""
        anim, _ = animation(self)
        found = {entry: fk.rig_clip(anim, entry, self.skeleton) for entry in motion.filled(anim)}
        clips = {entry: clip for entry, clip in found.items() if clip is not None}
        bones = range(constraints.animated(self.skeleton))
        return donors.Moveset(clips, self.skeleton, {bone: bone for bone in bones})

    def meshes(self) -> list[tuple[int, list[int]]]:
        """A mesh wears a texture for each of its materials that has one."""
        materials, images = self.model.materials(), self.model.textures()
        out = []
        for source in self.model.meshes():
            slots = {materials[material] for material in source.triangles}
            worn = sorted({images[slot] for slot in slots if slot is not None})
            out.append((sum(map(len, source.triangles.values())), worn))
        return out

    def layout(self, port_manifest: Manifest, host: Host) -> Layout:
        """Each clip in the entry of its own number."""
        anim, _ = self._on_host(host, animation(self)[0])
        return _placed(anim, port_manifest.port.host_species)

    def fitted(self, port_manifest: Manifest, host: Host) -> Fitted:
        """On its own rig; the host's clips fill the empty entries when that is the host's too."""
        drawn = parts(self, port_manifest.build.glow or [])
        farthest = np.abs(np.concatenate([part.positions for part in drawn])).max(axis=0)
        scale = [float(reach) for reach in farthest * mesh.HEADROOM]
        own, left_out = animation(self)
        anim, notes = self._on_host(host, thinning.thin(own))
        wanted = {each.source for each in port_manifest.effect_meshes.values()}
        return Fitted(
            rig=rigs.as_it_is(
                self.skeleton, [count for _, count in constraints.runs(self.skeleton)]
            ),
            skinned=[Skinned(part, part.influences) for part in drawn],
            scale=(scale[0], scale[1], scale[2]),
            textures=Tmh([texture(image) for image in self.textures]).to_bytes(),
            anim=anim,
            layout=_placed(anim, port_manifest.port.host_species),
            clips=len({id(clip) for stream in own.streams for clip in stream if clip is not None}),
            effects=_effects(self, wanted),
            notes=(*(f"left out: {clip}" for clip in left_out), *notes),
        )

    def clip(self, port_manifest: Manifest, host: Host, number: int) -> Clip:
        """`number` is an entry, so a clip the port has of its host is there too."""
        anim, _ = self._on_host(host, animation(self)[0])
        clip = fk.rig_clip(anim, number, self.skeleton)
        if clip is None:
            raise KeyError(f"the port has no clip {number}")
        return clip

    def _on_host(self, host: Host, anim: fu.Anim) -> tuple[fu.Anim, list[str]]:
        """The pack the port ships of `anim`, and what of the host's it plays."""
        if _same_rig(host.skeleton, self.skeleton):
            return _filled(anim, host.anim)
        return anim, [
            "another rig than the host's: its empty slots stay empty, and a move of the host\n"
            "that plays one never ends"
        ]


def read(folder: Path) -> Monster:
    """The monster in `folder`, ReFrontier's output for one `emNNN.pac`."""
    body = _unpacked(_entry(folder, 1))
    effect_model = next(iter(sorted(folder.glob("0004_*.bin"))), None)
    return Monster(
        Fmod.from_bytes(_entry(body, 1).read_bytes()),
        Skeleton.from_bytes(_entry(body, 2).read_bytes()),
        _images(folder, 2),
        Anim.from_bytes(_entry(folder, 3).read_bytes()),
        None
        if effect_model is None
        else Fmod.from_bytes(_entry(_unpacked(effect_model), 1).read_bytes()),
        [] if effect_model is None else _images(folder, 5),
    )


def _images(folder: Path, number: int) -> list[Image.Image]:
    found = _unpacked(_entry(folder, number)).glob("*.png")
    return [Image.open(path).convert("RGBA") for path in sorted(found)]


def _entry(folder: Path, number: int) -> Path:
    found = sorted(folder.glob(f"{number:04d}_*.bin"))
    if not found:
        raise FileNotFoundError(f"{folder} has no {number:04d}_*.bin: unpack it with ReFrontier")
    return found[0]


def _unpacked(path: Path) -> Path:
    return path.with_name(f"{path.name}.unpacked")


def _joints(skeleton: Skeleton) -> list[int]:
    """The joints of each animation stream."""
    return [count for _, count in constraints.runs(skeleton)]


def _placed(anim: fu.Anim, species: int) -> Layout:
    """Each clip of `anim` in the entry of its own number; the port brings the action rows its host
    has none for."""
    capacity = layouts.capacity(anim, species, max(motion.filled(anim), default=-1) + 1)
    clips = {entry: fk.part_clip(anim, 0, entry) for entry in range(capacity)}
    frames = {entry: motion.frames(clip) for entry, clip in clips.items() if clip is not None}
    return Layout({entry: entry for entry in frames}, capacity=capacity, frames=frames)


def _same_rig(first: Skeleton, second: Skeleton) -> bool:
    """Whether a clip of one plays on the other: the same tree in the same body parts."""
    return [bone.parent for bone in first.bones] == [
        bone.parent for bone in second.bones
    ] and constraints.runs(first) == constraints.runs(second)


def _filled(anim: fu.Anim, host: fu.Anim) -> tuple[fu.Anim, list[str]]:
    """`anim` with the host's clip in each slot only the host fills, and those slots: the engine
    leaves the old clip running on an empty slot, and a move that waits for its own clip's end never
    ends."""
    streams, said = [], []
    for stream_index, (slots, theirs) in enumerate(zip(anim.streams, host.streams, strict=False)):
        slots = [*slots, *[None] * (len(theirs) - len(slots))]
        taken = [
            slot for slot, clip in enumerate(theirs) if clip is not None and slots[slot] is None
        ]
        for slot in taken:
            slots[slot] = theirs[slot]
        if taken:
            said.append(
                f"the host's clip: stream {stream_index}: slots {', '.join(map(str, taken))}"
            )
        streams.append(slots)
    return fu.Anim([*streams, *anim.streams[len(streams) :]]), said


def parts(monster: Monster, glow: Collection[int] = ()) -> list[Part]:
    """The meshes as draw groups of one texture and at most `mesh.PALETTE` joints."""
    meshes = monster.model.meshes()
    unknown = sorted(set(glow) - set(range(len(meshes))))
    if unknown:
        raise ValueError(f"no mesh {unknown}: the model has {len(meshes)}")
    if loose := [index for index, source in enumerate(meshes) if not any(source.influences)]:
        raise ValueError(f"meshes {loose} ride no bone")
    materials, images = monster.model.materials(), monster.model.textures()
    return [
        part
        for mesh_index, source in enumerate(meshes)
        for part in _parts(source, mesh_index, materials, images, mesh_index in glow)
    ]


def effect_parts(monster: Monster, wanted: Collection[int]) -> dict[int, list[Part]]:
    """The `wanted` meshes of its effect model as draw groups, those it has."""
    if monster.effects is None:
        return {}
    materials, images = monster.effects.materials(), monster.effects.textures()
    return {
        mesh_index: _parts(source, mesh_index, materials, images)
        for mesh_index, source in enumerate(monster.effects.meshes())
        if mesh_index in wanted
    }


def _effects(monster: Monster, wanted: Collection[int]) -> effects.Effects | None:
    if monster.effects is None:
        return None
    images = [texture(image) for image in monster.effect_textures] if wanted else []
    return effects.Effects(effect_parts(monster, wanted), images)


def _parts(
    source: fmod.Mesh,
    mesh_index: int,
    materials: Sequence[int | None],
    images: Sequence[int],
    glow: bool = False,
) -> list[Part]:
    out = []
    by_image: dict[int, list[Triangle]] = {}
    for material, triangles in source.triangles.items():
        slot = materials[material]
        if slot is None:
            raise ValueError(f"mesh {mesh_index} draws material {material}, untextured")
        by_image.setdefault(images[slot], []).extend(triangles)
    joints = [frozenset(joint for joint, _ in row) for row in source.influences]
    for image, triangles in by_image.items():
        for group in _groups(triangles, joints):
            used = sorted({vertex for triangle in group for vertex in triangle})
            at = {vertex: index for index, vertex in enumerate(used)}
            out.append(
                Part(
                    [source.positions[vertex] for vertex in used],
                    [_finite(source.normals[vertex]) for vertex in used],
                    [source.uvs[vertex] for vertex in used],
                    [],
                    [(at[first], at[second], at[third]) for first, second, third in group],
                    [source.influences[vertex] for vertex in used],
                    image,
                    glow=glow,
                )
            )
    return out


def _finite(normal: Vec3) -> Vec3:
    """`normal`, none where the file holds NaNs, as a few models do."""
    return normal if all(map(math.isfinite, normal)) else mesh.NO_NORMAL


def _groups(
    triangles: Sequence[Triangle], joints: Sequence[frozenset[int]]
) -> list[list[Triangle]]:
    """`triangles` in groups the GE can blend: each goes where it adds the fewest joints, to the
    smallest group on a tie."""
    out: list[tuple[set[int], list[Triangle]]] = []
    for triangle in triangles:
        need = frozenset[int]().union(*(joints[vertex] for vertex in triangle))
        fitting = [group for group in out if len(group[0] | need) <= mesh.PALETTE]
        if fitting:
            best = min(fitting, key=lambda group: (len(need - group[0]), len(group[1])))
        else:
            best = (set(), [])
            out.append(best)
        best[0].update(need)
        best[1].append(triangle)
    return [group for _, group in out]


def texture(image: Image.Image) -> TmhImage:
    """`image` with a palette of 256 colours, scaled down to what the GE samples."""
    width, height = (min(side, _TEXTURE_LIMIT) for side in image.size)
    fitted = image.resize((width, height), Image.Resampling.LANCZOS)
    blank = TmhImage(_CLUT8, width, height, bytes(width * height), Clut(_RGBA8888, bytes(4 * 256)))
    return blank.encode(fitted.tobytes())


def animation(monster: Monster) -> tuple[fu.Anim, list[str]]:
    """The clips in MHFU's keys, slot for slot, and the ones left out:
    a clip whose keys have no known meaning or start before frame 0, or that has other tracks than
    its body part joints."""
    joints = _joints(monster.skeleton)
    done: dict[int, Clip | None] = {}
    left_out = []
    streams = []
    for stream_index, stream in enumerate(monster.anim.streams):
        part = stream_index // 2
        want = joints[part] if part < len(joints) else 0
        slots: list[Clip | None] = []
        for slot, clip in enumerate(stream):
            if clip is None:
                slots.append(None)
                continue
            if id(clip) not in done:
                done[id(clip)] = narrow(clip)
            narrowed = done[id(clip)]
            why = None
            if narrowed is None:
                why = "keys of an unknown form"
            elif len(narrowed.tracks) != want:
                why = f"{len(narrowed.tracks)} tracks for {want} joints"
            elif any(
                key.frame < 0
                for track in narrowed.tracks
                for channel in track.channels
                for key in channel.keyframes
            ):
                why = "keys before frame 0"
            if why:
                left_out.append(f"stream {stream_index} slot {slot}: {why}")
            slots.append(None if why else narrowed)
        streams.append(slots)
    return fu.Anim(streams), left_out
