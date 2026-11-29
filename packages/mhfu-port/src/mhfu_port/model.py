# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A monster model PAC of either game, assembled into one object to draw, pose or export.

An MHFU model PAC (a native monster or a built port), or an MHP3rd donor: its model PAC, the
geometry companion and the moveset, the separate `emNNN` animation file. A donor's records map
to bones through `records`, never a local offset. An MHFU slot is joined over its skeleton parts
by `fk.rig_clip`; a slot only some parts play poses the joints it owns and leaves the rest at
bind. Nothing here imports `mhfu`, so a Blender extension can bundle it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

import numpy as np
from mhp_formats import anim, fu, p3rd, pmo
from mhp_formats.anim import channel_kind
from mhp_formats.pac import Pac
from mhp_formats.skeleton import P3RD_MAGIC, Skeleton
from mhp_formats.tmh import Tmh
from numpy.typing import NDArray

from . import fk, mesh, motion, records

MHFU = "mhfu"
MHP3RD = "mhp3rd"

SKELETON, MODEL, TEXTURES, ANIMATION = range(4)
"""An MHFU model PAC's entries; the others and the tail ride along."""


class ModelError(ValueError):
    """The file cannot be assembled into a model."""


def clip_key(slot: int) -> str:
    """An unnamed slot's clip name, in a port manifest and on screen alike."""
    return f"clip_{slot:02d}"


@dataclass
class TextureImage:
    index: int
    """The TMH image number."""
    width: int
    height: int
    rgba: NDArray[np.uint8]
    """`(height, width, 4)`, row 0 at the top."""


@dataclass
class MeshGroup:
    index: int
    """The PMO group."""
    material: int | None
    """The TMH image the group's material names; None where it resolves to none."""
    texture: int | None
    """Position in `Model.textures`; None when that image is not there."""
    positions: fk.Floats
    triangles: NDArray[np.int32]
    skin: fk.Skin
    uvs: fk.Floats | None = None
    """`(vertices, 2)` as the GE samples them: the mesh's scale and offset applied."""
    normals: fk.Floats | None = None

    @property
    def vertex_count(self) -> int:
        return len(self.positions)

    @property
    def face_count(self) -> int:
        return len(self.triangles)


@dataclass
class Clip:
    slot: int
    """The executor entry (a1); a donor's MHP3rd clip id."""
    frames: int
    """The last keyframe."""
    loop: bool
    tracks: int
    driven: tuple[int, ...]
    """Joints with keyframes in this clip."""
    source: anim.Clip = field(repr=False, compare=False)
    """An MHFU slot over the whole rig (`fk.rig_clip`); a donor's clip as stored."""
    joint_tracks: dict[int, int] | None = field(default=None, repr=False, compare=False)
    """Joint -> track for a donor clip; None: track i drives joint i."""
    names: tuple[str, ...] = ()
    """What a port manifest calls this slot."""
    whole_rig: bool = True
    """False when only some skeleton parts play the slot."""

    @property
    def name(self) -> str:
        return self.names[0] if self.names else clip_key(self.slot)


class Model:
    """Bind skeleton, skinned groups, textures and clips. Open one with `from_bytes` or
    `from_path`."""

    def __init__(
        self,
        name: str,
        game: str,
        skeleton: Skeleton,
        groups: list[MeshGroup],
        textures: list[TextureImage],
        clips: Sequence[Clip],
        *,
        anim: fu.Anim | None = None,
        record_to_bone: dict[int, int] | None = None,
        notes: Sequence[str] = (),
        pac: bytes | None = None,
        path: Path | None = None,
        geometry: bytes | None = None,
        moveset: bytes | None = None,
        em_id: int | None = None,
    ) -> None:
        self.name = name
        self.game = game
        """`MHFU` or `MHP3RD`."""
        self.skeleton = skeleton
        self.rig = fk.Rig.from_skeleton(skeleton)
        self.groups = groups
        self.textures = textures
        self.clips = sorted(clips, key=lambda clip: clip.slot)
        self.anim = anim
        """The MHFU animation pack the clips come from, which `motion.put` writes back into;
        None for a donor."""
        self.record_to_bone = record_to_bone
        """A donor's record -> joint map; None for an MHFU pack."""
        self.notes = list(notes)
        self.pac = pac
        """The model PAC it was read from."""
        self.path = path
        self.geometry = geometry
        self.moveset = moveset
        self.em_id = em_id
        """A donor's companions and em id as `from_bytes` was given them, to read it again."""
        self._by_slot = {clip.slot: clip for clip in self.clips}
        self._by_name: dict[str, Clip] = {}
        self._curves: dict[int, fk.Curves] = {}
        self._merged: fk.Skin | None = None
        self._ranges: list[tuple[int, int]] = []
        self.rename({clip.slot: clip.names for clip in self.clips})

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        name: str,
        geometry: bytes | None = None,
        moveset: bytes | None = None,
        em_id: int | None = None,
        bone_offset: int | None = None,
        skip_bones: Sequence[int] | None = None,
        path: Path | None = None,
    ) -> Self:
        """A model PAC; for a donor, its geometry companion, its moveset, its em id (negative:
        unmapped) and overrides of its record map (`records.for_monster`)."""
        try:
            entries = Pac.from_bytes(data).entries
        except ValueError as error:
            raise ModelError(f"{name}: not a model PAC: {error}") from None
        skeleton_index = next(
            (index for index, entry in enumerate(entries) if Skeleton.sniff(entry)), None
        )
        skeleton = None if skeleton_index is None else Skeleton.from_bytes(entries[skeleton_index])
        if skeleton is None or not skeleton.bones:
            raise ModelError(f"{name}: no skeleton, so not a big-monster PAC")
        tmh = next((entry for entry in entries if Tmh.sniff(entry)), None)
        notes: list[str] = []
        textures = _textures(tmh, notes)
        by_image = {texture.index: index for index, texture in enumerate(textures)}
        bone_count = len(skeleton.bones)
        if skeleton.magic == P3RD_MAGIC:
            try:
                donor = mesh.donor(data, geometry)
                groups = _donor_groups(donor, bone_count, by_image)
                moves = motion.moveset(moveset) if moveset is not None else {}
                species = em_id if em_id is not None and em_id >= 0 else None
                clips, r2b = _donor_clips(moves, skeleton, species, bone_offset, skip_bones, notes)
            except ValueError as error:
                raise ModelError(f"{name}: {error}") from None
            return cls(
                name,
                MHP3RD,
                skeleton,
                groups,
                textures,
                clips,
                record_to_bone=r2b,
                notes=notes,
                pac=data,
                path=path,
                geometry=geometry,
                moveset=moveset,
                em_id=em_id,
            )
        try:
            if skeleton_index != SKELETON:
                raise ValueError(f"the skeleton is entry {skeleton_index}, not {SKELETON}")
            model = pmo.Pmo.from_bytes(entries[MODEL])
            pack = fu.Anim.from_bytes(entries[ANIMATION])
        except (ValueError, IndexError) as error:
            raise ModelError(f"{name}: not an MHFU monster PAC: {error}") from None
        groups = _fu_groups(model, bone_count, by_image)
        clips = _fu_clips(pack, skeleton, notes)
        if not clips:
            notes.append("no clips: bind pose only")
        return cls(
            name,
            MHFU,
            skeleton,
            groups,
            textures,
            clips,
            anim=pack,
            notes=notes,
            pac=data,
            path=path,
        )

    @classmethod
    def from_path(
        cls,
        path: Path,
        em_id: int | None = None,
        geometry: Path | None = None,
        moveset: Path | None = None,
    ) -> Self:
        """A model PAC file. A donor's geometry and moveset default to the files `records.GEO`
        and `records.ANIM` after a `file_NNNNN` name, its em id to `records.em_for_model`."""
        data = path.read_bytes()
        given = [geometry, moveset]
        notes = []
        if _is_donor(data):
            stem = path.stem
            file_id = int(stem[5:]) if stem.startswith("file_") and stem[5:].isdigit() else None
            if file_id is None and None in given:
                notes.append(f"{path.name} is not a file_NNNNN name: no companions probed")
            for step_index, step in enumerate((records.GEO, records.ANIM)):
                if given[step_index] is None and file_id is not None:
                    other = path.with_name(f"file_{file_id + step:05d}{path.suffix}")
                    if other.is_file():
                        given[step_index] = other
                    else:
                        notes.append(f"{other.name} is missing")
            if em_id is None and file_id is not None:
                em_id = records.em_for_model(file_id)
        geo, moves = (None if path is None else path.read_bytes() for path in given)
        out = cls.from_bytes(data, path.stem, geo, moves, em_id, path=path)
        out.notes[:0] = notes
        return out

    # clips

    def rename(self, names: Mapping[int, Sequence[str]]) -> None:
        """Name the clips by slot; a slot missing from `names` goes unnamed."""
        for clip in self.clips:
            clip.names = tuple(sorted(names.get(clip.slot, ())))
        self._by_name = {name: clip for clip in self.clips for name in clip.names}

    def clip(self, key: int | str | Clip) -> Clip:
        """By slot, by name, or passed through."""
        if isinstance(key, Clip):
            return key
        found = self._by_name.get(key) if isinstance(key, str) else self._by_slot.get(key)
        if found is None:
            raise KeyError(f"no clip {key!r}")
        return found

    def curves(self, key: int | str | Clip) -> fk.Curves:
        clip = self.clip(key)
        if clip.slot not in self._curves:
            self._curves[clip.slot] = fk.Curves(clip.source, self.rig, clip.joint_tracks)
        return self._curves[clip.slot]

    # geometry

    @property
    def vertex_count(self) -> int:
        return sum(group.vertex_count for group in self.groups)

    @property
    def merged(self) -> fk.Skin:
        """Every group in one skin, a viewer's single buffer; `group_range` slices it."""
        if self._merged is None:
            positions: list[list[float]] = []
            influences: list[list[tuple[int, float]]] = []
            for group in self.groups:
                start = len(positions)
                positions += group.skin.positions.tolist()
                influences += [
                    [
                        (int(joint), float(weight))
                        for joint, weight in zip(joints, weights, strict=True)
                        if weight > 0
                    ]
                    for joints, weights in zip(group.skin.joints, group.skin.weights, strict=True)
                ]
                self._ranges.append((start, len(positions)))
            self._merged = fk.Skin(positions, influences, self.rig.joint_count)
        return self._merged

    def group_range(self, index: int) -> tuple[int, int]:
        _ = self.merged
        return self._ranges[index]

    def __repr__(self) -> str:
        return (
            f"<{type(self).__name__} {self.name!r} {self.game}: {self.rig.joint_count} bones, "
            f"{len(self.groups)} groups, {len(self.clips)} clips>"
        )


def _array(rows: Sequence[Sequence[float]], width: int) -> fk.Floats | None:
    return np.array(rows, dtype=np.float64).reshape(-1, width) if rows else None


def _group(
    index: int,
    positions: Sequence[Sequence[float]],
    triangles: Sequence[tuple[int, int, int]],
    influences: Sequence[Sequence[tuple[int, float]]],
    joints: int,
    material: int | None,
    textures: dict[int, int],
    uvs: Sequence[Sequence[float]],
    normals: Sequence[Sequence[float]],
) -> MeshGroup:
    skin = fk.Skin(positions, influences, joints)
    tris = np.array(
        [triangle for triangle in triangles if len(set(triangle)) == 3], dtype=np.int32
    ).reshape(-1, 3)
    return MeshGroup(
        index,
        material,
        None if material is None else textures.get(material),
        skin.positions,
        tris,
        skin,
        _array(uvs, 2),
        _array(normals, 3),
    )


def _fu_groups(model: pmo.Pmo, joints: int, textures: dict[int, int]) -> list[MeshGroup]:
    out = []
    for group_index, group in enumerate(model.groups()):
        vertices = group.block.vertices
        scale_u, scale_v = model.mesh_of(group_index).uv_scale
        material = model.material(group_index)
        out.append(
            _group(
                group_index,
                model.positions(group_index),
                model.triangles(group_index),
                model.influences(group_index),
                joints,
                None if material is None else material.texture,
                textures,
                [(tex_u * scale_u, tex_v * scale_v) for tex_u, tex_v in vertices.uvs()],
                vertices.normals(),
            )
        )
    return out


def _donor_groups(model: p3rd.Pmo, joints: int, textures: dict[int, int]) -> list[MeshGroup]:
    """The porter's own view of the donor's groups (`mesh.parts`)."""
    return [
        _group(
            group_index,
            part.positions,
            part.triangles,
            part.influences,
            joints,
            part.texture,
            textures,
            part.uvs,
            part.normals,
        )
        for group_index, part in enumerate(mesh.parts(model))
    ]


def _textures(tmh: bytes | None, notes: list[str]) -> list[TextureImage]:
    if tmh is None:
        notes.append("no TMH: the model has no textures")
        return []
    out = []
    for index, image in enumerate(Tmh.from_bytes(tmh).images):
        try:
            rgba = image.decode()
        except ValueError as error:
            notes.append(f"texture {index} does not decode: {error}")
            continue
        pixels = np.frombuffer(rgba, dtype=np.uint8).reshape(image.height, image.width, 4)
        out.append(TextureImage(index, image.width, image.height, pixels))
    return out


def _driven(
    clip: anim.Clip, joint_tracks: dict[int, int] | None, bone_count: int
) -> tuple[int, ...]:
    keyed = {
        track_index
        for track_index, track in enumerate(clip.tracks)
        if any(channel.keyframes for channel in track.channels)
    }
    if joint_tracks is None:
        return tuple(sorted(joint for joint in keyed if joint < bone_count))
    return tuple(
        sorted(
            joint
            for joint, track_index in joint_tracks.items()
            if track_index in keyed and joint < bone_count
        )
    )


def _fu_clips(pack: fu.Anim, skeleton: Skeleton, notes: list[str]) -> list[Clip]:
    parts = sorted({bone.stream for bone in skeleton.bones})
    live = [
        part
        for part in parts
        if any(fk.part_clip(pack, part, slot) is not None for slot in motion.filled(pack))
    ]
    bone_count = len(skeleton.bones)
    out = []
    for slot in motion.filled(pack):
        clip = fk.rig_clip(pack, slot, skeleton)
        if clip is None:
            continue
        held = [
            held_clip for part in live if (held_clip := fk.part_clip(pack, part, slot)) is not None
        ]
        out.append(
            Clip(
                slot,
                motion.frames(clip),
                bool(clip.loop),
                sum(len(clip.tracks) for clip in held),
                _driven(clip, None, bone_count),
                clip,
                whole_rig=len(held) == len(live),
            )
        )
    partial = [clip.slot for clip in out if not clip.whole_rig]
    if partial:
        notes.append(
            f"anims {', '.join(map(str, partial))} are partial: they move the joints of only "
            f"some of the {len(live)} skeleton parts and leave the rest still"
        )
    return out


def _donor_clips(
    moves: Mapping[int, anim.Clip],
    skeleton: Skeleton,
    species: int | None,
    bone_offset: int | None,
    skip_bones: Sequence[int] | None,
    notes: list[str],
) -> tuple[list[Clip], dict[int, int] | None]:
    """Clips through the porter's record map; `{record: bone}` alongside."""
    if not moves:
        notes.append("no MHP3rd moveset was loaded: bind pose only")
        return [], None
    if species is None:
        notes.append(
            f"no em id for the original, so the record map falls back to offset "
            f"{records.DEFAULT_OFFSET} with no skips: very probably WRONG. Pin it with the fork "
            "rule (mhfu_port.records)."
        )
    bone_count = len(skeleton.bones)
    bone_record = records.for_moveset(moves.values(), species, bone_count, bone_offset, skip_bones)
    parents = [bone.parent for bone in skeleton.bones]
    loc = {
        bone
        for clip in moves.values()
        for bone, record in bone_record.items()
        if record < len(clip.tracks)
        and any(
            channel.keyframes
            and (kind := channel_kind(channel.bit)) is not None
            and kind[0] == "loc"
            for channel in clip.tracks[record].channels
        )
    }
    below = records.loc_below_fork(parents, loc)
    if below:
        notes.append(
            f"the record map puts LOCATION channels on joints {below}, below the body fork "
            f"(joint {records.body_fork(parents)}): half the animal lifts and the waist tears"
        )
    out = [
        Clip(
            slot,
            motion.frames(clip),
            bool(clip.loop),
            len(clip.tracks),
            _driven(clip, bone_record, bone_count),
            clip,
            bone_record,
        )
        for slot, clip in sorted(moves.items())
    ]
    return out, {record: bone for bone, record in bone_record.items()}


def _is_donor(data: bytes) -> bool:
    try:
        entries = Pac.from_bytes(data).entries
    except ValueError:
        return False
    return any(
        Skeleton.sniff(entry) and Skeleton.from_bytes(entry).magic == P3RD_MAGIC
        for entry in entries
    )
