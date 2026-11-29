# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Editing where the port hits: the attack volume sets and the levers on attack records.

A handler spawns an attack by id, the record names a volume set, and the set is the same volume
record a hurtbox is, keyed by `set`. Bones index the port's own rig. The runtime writes each set
in place over the host's set of that index, so a set holds at most its `capacities` entry; only
`power`, `element` and `volume` of a record are decoded and authorable. Both are species data.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Any

from mhfu.em.intel import HitSphere
from mhfu_port.manifest import BYTE, Attack, Hitbox, Manifest, ManifestError

from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.parts import VolumeAdoption, volume_fields

LEVERS = ("power", "element", "volume")


def hitbox_of(sphere: HitSphere, set_index: int, label: str = "") -> Hitbox:
    capsule = sphere.is_capsule and sphere.far is not None
    return Hitbox(
        bone=sphere.bone,
        radius=sphere.radius,
        set=set_index,
        shape="capsule" if capsule else "sphere",
        offset=list(sphere.offset),
        far=list(sphere.far) if capsule and sphere.far is not None else None,
        flags=sphere.flags,
        label=label,
    )


class AttackSession:
    """Hitbox and attack-record edits on a document, each one undo step. `capacities` maps a set
    to the records that fit in place; a set missing from it is not checked."""

    _FIELDS = ("bone", "radius", "set", "shape", "offset", "far", "flags", "label")

    def __init__(self, doc: PortDocument, bone_count: int | None = None) -> None:
        self.doc = doc
        self.bone_count = bone_count
        self.capacities: dict[int, int] = {}

    @property
    def manifest(self) -> Manifest:
        return self.doc.manifest

    def volumes(self) -> list[Hitbox]:
        return list(self.manifest.hitboxes)

    def sets(self) -> list[int]:
        return sorted({hitbox.set for hitbox in self.manifest.hitboxes})

    def volumes_of(self, set_index: int) -> list[tuple[int, Hitbox]]:
        """`(index into volumes(), volume)` for one set."""
        return [
            (hitbox_index, hitbox)
            for hitbox_index, hitbox in enumerate(self.manifest.hitboxes)
            if hitbox.set == set_index
        ]

    def volume_changed(self, index: int) -> bool:
        saved = self.doc.saved_manifest.hitboxes
        return index >= len(saved) or saved[index] != self.manifest.hitboxes[index]

    def attack(self, id: int) -> Attack | None:
        return next((attack for attack in self.manifest.attacks if attack.id == id), None)

    def attacks(self) -> list[Attack]:
        return sorted(self.manifest.attacks, key=lambda attack: attack.id)

    def over_capacity(self, set_index: int) -> int:
        cap = self.capacities.get(set_index)
        return 0 if cap is None else max(0, len(self.volumes_of(set_index)) - cap)

    def over_capacity_all(self) -> dict[int, int]:
        return {
            set_index: over_count
            for set_index in self.sets()
            if (over_count := self.over_capacity(set_index))
        }

    def edit_volume(self, index: int, **fields: Any) -> Hitbox:
        cur = self._volume(index)
        new = dataclasses.replace(cur, **volume_fields(cur, fields, self._FIELDS))
        self.doc.edit(lambda draft: draft.hitboxes.__setitem__(index, new))
        return new

    def scale_volume(self, index: int, factor: float) -> Hitbox:
        return self.edit_volume(index, radius=self._volume(index).radius * factor)

    def remove_volume(self, index: int) -> None:
        self._volume(index)
        self.doc.edit(lambda draft: draft.hitboxes.__delitem__(index))

    def keep_only(self, index: int) -> int:
        """Drop every other volume of the same set (the other sets are other attacks)."""
        volume_set = self._volume(index).set
        keep = [
            hitbox
            for hitbox_index, hitbox in enumerate(self.manifest.hitboxes)
            if hitbox.set != volume_set or hitbox_index == index
        ]
        gone = len(self.manifest.hitboxes) - len(keep)
        self.doc.edit(lambda draft: setattr(draft, "hitboxes", keep))
        return gone

    def add_volume(self, hitbox: Hitbox) -> int:
        hitbox = dataclasses.replace(
            hitbox, **volume_fields(hitbox, dataclasses.asdict(hitbox), self._FIELDS)
        )
        self.doc.edit(lambda draft: draft.hitboxes.append(hitbox))
        return len(self.manifest.hitboxes) - 1

    def drop_set(self, set_index: int) -> int:
        """Remove the port's volumes of one set: the host's stands at runtime."""
        keep = [hitbox for hitbox in self.manifest.hitboxes if hitbox.set != set_index]
        gone = len(self.manifest.hitboxes) - len(keep)
        if gone:
            self.doc.edit(lambda draft: setattr(draft, "hitboxes", keep))
        return gone

    def adopt_set(
        self,
        set_index: int,
        spheres: Iterable[HitSphere],
        source: str = "the host overlay",
        label: str = "",
    ) -> VolumeAdoption:
        """Replace the port's volumes of one set with the host's, markers kept in order."""
        new = [hitbox_of(sphere, set_index, label) for sphere in spheres]
        keep = [hitbox for hitbox in self.manifest.hitboxes if hitbox.set != set_index] + new
        self.doc.edit(lambda draft: setattr(draft, "hitboxes", keep))
        off = [
            hitbox.bone
            for hitbox in new
            if not hitbox.is_marker
            and self.bone_count is not None
            and not 0 <= hitbox.bone < self.bone_count
        ]
        return VolumeAdoption(len(new), off, source)

    def set_attack(self, id: int, **levers: Any) -> Attack:
        """Set levers on record `id`; a lever given as None goes back to the host's byte."""
        bad = sorted(set(levers) - {*LEVERS, "label"})
        if bad:
            raise ManifestError(f"an attack record has no lever {bad[0]!r}: only {LEVERS}")
        for lever in LEVERS:
            value = levers.get(lever)
            if value is not None and int(value) not in BYTE:
                raise ManifestError(f"{lever} {value!r} is outside a byte")
        new = dataclasses.replace(self.attack(id) or Attack(id), **levers)

        def apply(manifest: Manifest) -> None:
            position = next(
                (position for position, attack in enumerate(manifest.attacks) if attack.id == id),
                len(manifest.attacks),
            )
            manifest.attacks[position : position + 1] = [new]

        self.doc.edit(apply)
        return new

    def clear_attack(self, id: int) -> None:
        """Drop the port's record `id`: the host's stands."""
        if self.attack(id) is not None:
            self.doc.edit(
                lambda draft: setattr(
                    draft, "attacks", [attack for attack in draft.attacks if attack.id != id]
                )
            )

    def _volume(self, index: int) -> Hitbox:
        if not 0 <= index < len(self.manifest.hitboxes):
            raise ManifestError(f"no volume {index}: the list has {len(self.manifest.hitboxes)}")
        return self.manifest.hitboxes[index]


def summarise(manifest: Manifest, host_records: int | None = None) -> list[str]:
    sets = sorted({hitbox.set for hitbox in manifest.hitboxes})
    out = [
        f"hitboxes: {len(manifest.hitboxes)} volume(s) over set(s) {', '.join(map(str, sets))}"
        if manifest.hitboxes
        else "hitboxes: none authored; the port hits with the host's own sets"
    ]
    if manifest.attacks:
        tuned = (
            f"{attack.id}({','.join(name for name in LEVERS if getattr(attack, name) is not None)})"
            for attack in manifest.attacks
        )
        out.append(f"attacks: {len(manifest.attacks)} record(s) tuned: " + ", ".join(tuned))
    elif host_records is not None:
        out.append(f"attacks: none tuned; the host's {host_records} record(s) stand")
    return out
