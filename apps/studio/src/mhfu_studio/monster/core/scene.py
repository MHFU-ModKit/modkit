# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A monster PAC as the studio opens it: `mhfu_port.model.Model` with a port manifest's clip
names, the file's build id and `pose()`, its tail tip on the tail unless `severed`."""

from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Any, Self

from mhfu_port import fk, layout, mesh, p3files, rig
from mhfu_port.data import Data
from mhfu_port.manifest import Clip as ManifestClip
from mhfu_port.manifest import Manifest
from mhfu_port.model import MHP3RD, Clip, Model

from mhfu_studio.monster.clips import build_id
from mhfu_studio.monster.core.pose import Pose
from mhfu_studio.monster.inputs import built, placed
from mhfu_studio.shell import places


class Scene(Model):
    """Open one with `open_scene`, `from_bytes`, `from_path` or `from_manifest`."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.manifest: Manifest | None = None
        self.layout: layout.Layout | None = None
        """Where the build put each clip; None: the manifest's pins."""
        self.build_id = (
            None if self.path is None or self.pac is None else build_id(self.path.name, self.pac)
        )
        """`name@digest` of the file, what clip labels are keyed to."""
        self.severed = False
        """Draw the stump: the tail tip hidden, not posed on the tail."""

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        name: str,
        geometry: bytes | None = None,
        moveset: bytes | None = None,
        bone_offset: int | None = None,
        skip_bones: Sequence[int] | None = None,
        path: Path | None = None,
        manifest: Manifest | None = None,
    ) -> Self:
        """`Model.from_bytes`, the clips named by `manifest`."""
        scene = super().from_bytes(data, name, geometry, moveset, bone_offset, skip_bones, path)
        if manifest is not None:
            scene.attach_manifest(manifest)
        return scene

    @classmethod
    def from_manifest(
        cls,
        manifest: Manifest,
        pac: Path | None = None,
        side: str = "port",
        data: Data | None = None,
    ) -> Scene:
        """The port: its built PAC at `pac`, else built in memory from the extracted games; or
        its MHP3rd donor (`side="source"`) through the porter's own reading."""
        if side == "source":
            games, files = data or places.games(), p3files.files(manifest.source)
            return cls.from_bytes(
                games.p3rd.read(files.model),
                f"{manifest.port.name} (source)",
                games.p3rd.read(files.geo),
                games.p3rd.read(files.anim),
                manifest.build.bone_offset,
                manifest.build.skip_bones,
                manifest=manifest,
            )
        if side != "port":
            raise ValueError(f"side is 'port' or 'source', not {side!r}")
        built_port = built(manifest, pac, data)
        scene = cls.from_bytes(built_port.pac, manifest.port.name, path=pac)
        scene.build_id = built_port.id
        scene.layout = built_port.layout or placed(manifest, data)
        scene.attach_manifest(manifest)
        return scene

    # names

    @property
    def placed(self) -> dict[int, int]:
        """Donor clip id -> the anim the build plays it in."""
        return {} if self.layout is None else self.layout.ids

    def attach_manifest(self, manifest: Manifest) -> None:
        """Bind the clip names to a manifest, after an edit renamed them: by executor entry on a
        port, by MHP3rd clip id on its donor."""
        self.manifest = manifest
        by_slot: dict[int, list[str]] = {}
        for name, clip in manifest.clips.items():
            slot = self._slot_of(clip)
            if slot is not None:
                by_slot.setdefault(slot, []).append(name)
        self.rename(by_slot)

    # the tail tip

    @cached_property
    def tip(self) -> rig.Tip | None:
        """`rig.tip_of` the skeleton; None, with a note, where no offset pairs the chain."""
        try:
            return rig.tip_of(self.skeleton)
        except ValueError as error:
            self.notes.append(f"the tail tip stays where it is stored: {error}")
            return None

    def tip_groups(self) -> list[int]:
        """The groups riding only the tip's chain (`mesh.tip_parts`)."""
        if self.tip is None:
            return []
        rows = [
            [
                list(zip(joints, weights, strict=True))
                for joints, weights in zip(
                    group.skin.joints.tolist(), group.skin.weights.tolist(), strict=True
                )
            ]
            for group in self.groups
        ]
        return mesh.tip_parts(rows, self.tip.joints)

    def hidden(self) -> set[int]:
        """The groups not drawn: the tip's, when `severed`."""
        return set(self.tip_groups()) if self.severed else set()

    def world(
        self,
        rot: fk.Floats | None = None,
        loc: fk.Floats | None = None,
        size: fk.Floats | None = None,
    ) -> fk.Floats:
        """`fk.Rig.world`, the tip's chain posed as its carriers unless `severed`, as the game
        does while the tail is whole."""
        world = self.rig.world(rot, loc, size)
        return world if self.severed or self.tip is None else fk.attach(world, self.tip.pairs)

    def clip_table(self) -> dict[int, tuple[int, bool]]:
        return {clip.slot: (clip.frames, clip.loop) for clip in self.clips}

    def pose(self, key: int | str | Clip, frame: float = 0.0) -> Pose:
        """Frames outside the clip hold per channel."""
        clip = self.clip(key)
        curves = self.curves(clip)
        world = self.world(*curves.pose(float(frame)), curves.size(float(frame)))
        return Pose(self.rig, float(frame), world, clip.slot)

    def bind_pose(self) -> Pose:
        return Pose(self.rig, 0.0, self.world())

    # reporting

    def clip_mismatches(self) -> list[str]:
        """Where the manifest's clip fingerprints disagree with this PAC; on a donor a cut's
        fingerprint is its entry's, so only that the clip is there counts."""
        out: list[str] = []
        for name, clip in sorted((self.manifest.clips if self.manifest else {}).items()):
            slot = self._slot_of(clip)
            got = None if slot is None else self._by_slot.get(slot)
            if got is None:
                out.append(f"clips.{name}: clip {clip.id} is in no anim of this PAC")
                continue
            if self.game == MHP3RD and clip.cut is not None:
                continue
            if clip.frames is not None and clip.frames != got.frames:
                out.append(
                    f"clips.{name}: manifest says {clip.frames} frames, the PAC has {got.frames}"
                )
            if clip.loop is not None and clip.loop != got.loop:
                out.append(f"clips.{name}: manifest says loop={clip.loop}, the PAC has {got.loop}")
        return out

    def _slot_of(self, clip: ManifestClip) -> int | None:
        """`clip`'s slot here: its MHP3rd clip id on a donor, its executor entry on a port."""
        return clip.id if self.game == MHP3RD else layout.where(clip, self.placed)

    def summary(self) -> str:
        partial = [clip.slot for clip in self.clips if not clip.whole_rig]
        tex = (
            ", ".join(
                f"#{texture.index} {texture.width}x{texture.height}" for texture in self.textures
            )
            or "none"
        )
        widest = max((group.skin.joints.shape[1] for group in self.groups), default=0)
        lines = [
            f"{self.name}  [{self.game}]" + (f"  {self.path}" if self.path else ""),
            f"  skeleton  {self.rig.joint_count} bones, {int((self.rig.parents < 0).sum())} roots, "
            f"depth {len(self.rig.levels) - 1}",
            f"  geometry  {len(self.groups)} groups, {self.vertex_count} vertices, "
            f"{sum(group.face_count for group in self.groups)} triangles, max {widest} "
            "influences/vertex",
            f"  textures  {len(self.textures)}  ({tex})",
            f"  clips     {len(self.clips)}  ({sum(clip.loop for clip in self.clips)} looping"
            + (f", {len(partial)} partial: {partial}" if partial else "")
            + f"), frames {min((clip.frames for clip in self.clips), default=0)}.."
            f"{max((clip.frames for clip in self.clips), default=0)}",
        ]
        if self.record_to_bone:
            joints = sorted(self.record_to_bone.values())
            lines.append(f"  anim map  {len(joints)} records -> joints {joints[0]}..{joints[-1]}")
        lines += [f"  note: {note}" for note in [*self.notes, *self.clip_mismatches()]]
        return "\n".join(lines)


def open_scene(target: str | Path | Manifest, **kwargs: Any) -> Scene:
    """A PAC path, a manifest path or a loaded manifest; keywords go to `from_manifest` (`pac`,
    `side`, `data`) or `from_path`."""
    if isinstance(target, Manifest):
        return Scene.from_manifest(target, **kwargs)
    path = Path(target)
    if path.suffix == ".toml":
        from mhfu_port import manifest

        return Scene.from_manifest(manifest.load(path), **kwargs)
    return Scene.from_path(path, **kwargs)
