# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A Monster Hunter Frontier monster as an MHFU model PAC: its own skeleton, mesh, textures and
clips. No attacks, AI or manifest: what the host's overlay does with it is not looked at.

`read` takes a monster PAC as ReFrontier unpacks it; modkit neither decrypts nor decompresses
Frontier's files.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from mhp_formats import Vec3, fu
from mhp_formats.anim import Clip
from mhp_formats.frontier import Anim, Fmod, fmod
from mhp_formats.frontier.anim import narrow
from mhp_formats.pac import Pac
from mhp_formats.pmo import Triangle
from mhp_formats.skeleton import Skeleton
from mhp_formats.tmh import Clut, Tmh, TmhImage
from PIL import Image

from . import constraints, effects, mesh, thinning
from .manifest import EffectMesh
from .mesh import Part, Skinned
from .rig import Tip, tip_of

__all__ = [
    "Converted",
    "Monster",
    "animation",
    "convert",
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
class Monster:
    """What a port takes from one Frontier monster."""

    model: Fmod
    skeleton: Skeleton
    textures: list[Image.Image]
    anim: Anim
    effects: Fmod | None = None
    """The model its projectiles and bursts are drawn from."""
    effect_textures: list[Image.Image] = field(default_factory=list)


@dataclass
class Converted:
    """A finished model PAC and what became of the clips."""

    pac: Pac
    clips: int
    left_out: list[str] = field(default_factory=list)
    """The clips MHFU cannot play, and why."""
    filled: list[str] = field(default_factory=list)
    """The slots per stream that play the host's clip."""
    parks: bool = False
    """The host's own clips do not fit the rig, so its moves wait forever on an empty slot."""
    glow_mesh: int | None = None
    """The model's mesh that is drawn additively."""
    tip: Tip | None = None
    """How the tail's tip rides the tail."""
    effect_slots: dict[str, int] = field(default_factory=dict)
    """`effects.Placed.slots`."""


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


def convert(
    monster: Monster,
    frame: Pac,
    glow: Collection[int] = (),
    effect_meshes: Mapping[str, EffectMesh] | None = None,
    mesh_sizes: Mapping[str, effects.Size] | None = None,
    flying: Mapping[str, bool] | None = None,
) -> Converted:
    """`frame`, a host's model PAC, with the monster's model in it, and the host's clip in a slot
    the monster leaves empty where both share a rig. `glow` lists the meshes drawn additively,
    `effect_meshes` the ones its projectiles take, `mesh_sizes` and `flying` how the game draws
    them (`effects.put`); raises where the engine's rules (`constraints`) do not hold."""
    drawn = parts(monster, glow)
    farthest = (
        np.abs(np.concatenate([part.positions for part in drawn])).max(axis=0) * mesh.HEADROOM
    )
    scale = (float(farthest[0]), float(farthest[1]), float(farthest[2]))
    tip = tip_of(monster.skeleton)
    model = mesh.build([Skinned(part, part.influences) for part in drawn], scale, tip=tip)
    anim, left_out = animation(monster)
    clip_count = len({id(clip) for stream in anim.streams for clip in stream if clip is not None})
    fits = _same_rig(Skeleton.from_bytes(frame.entries[0]), monster.skeleton)
    filled = _fill(anim, fu.Anim.from_bytes(frame.entries[3])) if fits else []
    constraints.check(model, monster.skeleton, anim)
    bank = Tmh([texture(image) for image in monster.textures])
    encoded = [monster.skeleton.to_bytes(), model.to_bytes(), bank.to_bytes(), anim.to_bytes()]
    wanted = effect_meshes or {}
    placed = effects.put(
        frame,
        wanted,
        _effects(monster, {each.source for each in wanted.values()}),
        mesh_sizes,
        flying,
    )
    pac = Pac([*encoded, *placed.pac.entries[len(encoded) :]])
    glow_mesh = len(model.meshes) - 1 if any(part.glow for part in drawn) else None
    return Converted(pac, clip_count, left_out, filled, not fits, glow_mesh, tip, placed.slots)


def _same_rig(first: Skeleton, second: Skeleton) -> bool:
    """Whether a clip of one plays on the other: the same tree in the same body parts."""
    return [bone.parent for bone in first.bones] == [
        bone.parent for bone in second.bones
    ] and constraints.runs(first) == constraints.runs(second)


def _fill(anim: fu.Anim, host: fu.Anim) -> list[str]:
    """Puts the host's clip in each slot only the host fills: the engine leaves the old clip
    running on an empty slot, and a move that waits for its own clip's end never ends."""
    out = []
    for stream_index, (slots, theirs) in enumerate(zip(anim.streams, host.streams, strict=False)):
        slots.extend([None] * (len(theirs) - len(slots)))
        taken = [
            slot for slot, clip in enumerate(theirs) if clip is not None and slots[slot] is None
        ]
        for slot in taken:
            slots[slot] = theirs[slot]
        if taken:
            out.append(f"stream {stream_index}: slots {', '.join(map(str, taken))}")
    return out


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
    """The clips in MHFU's keys (thinned, `thinning.thin`), slot for slot, and the ones left out:
    a clip whose keys have no known meaning or start before frame 0, or that has other tracks than
    its body part joints."""
    joints = [count for _, count in constraints.runs(monster.skeleton)]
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
    return thinning.thin(fu.Anim(streams)), left_out
