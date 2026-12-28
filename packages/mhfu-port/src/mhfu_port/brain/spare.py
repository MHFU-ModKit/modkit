# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Spare host attack records for the donor records that play their own volumes.

em75's record table holds two more species' records (`hitbox.ID_OFFSETS`), on volume sets of
their own, which a species-75 port never spawns. A donor record takes one of them:
`[[attack]]` sets its power, kind and active frames from the donor's and points it at one of
those sets, and `[[hitbox]]` makes that set the donor's volumes on the port's joints. `Spares`
allocates and appends both to the manifest it is given (`brain.own.expand` hands it the copy it
returns); nothing is saved.

A spare record keeps the bytes the game's own record has that no lever reaches (`KEPT`): the
allocator takes the free record whose kind is wanted and those bytes are the plainest, so a spare
is not a knockdown by accident; one for a record that hurts nobody is the most like the host's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, NamedTuple

import numpy as np
from mhfu import hitbox, hitzone
from numpy.typing import NDArray

from ..manifest import Attack, Hitbox, Manifest
from ..p3hits import Hits, Record, Volume

__all__ = [
    "HOST_NO_DAMAGE",
    "MAX_ACTIVE",
    "NO_DAMAGE",
    "POWER_SCALE",
    "RULED",
    "Spare",
    "Spares",
    "WEAK",
    "family",
]

Floats = NDArray[np.float64]
Family = Literal["hit", "weak", "roar"]

NO_DAMAGE = 0x34
"""The donor record kind of the roar's and the slams' node, which hurts nobody."""
HOST_NO_DAMAGE = 0x1D
"""The host record kind it pairs with."""
WEAK = 1
"""The donor kind of the small hits (power 5 to 35)."""
HOST_KIND: dict[Family, int] = {"hit": 2, "weak": 1, "roar": HOST_NO_DAMAGE}
"""The host kind byte of each family."""
HOST_FAMILY_BYTE = {"hit": 0, "weak": 0, "roar": 0x10}
"""The family byte (+0x05) the host's own records of each family carry."""
RULED: dict[int, frozenset[int]] = {
    75: frozenset({5, 6, 21, 22, 24, 28, 31, 39, 40, 99, 100}),
}
"""By overlay species, the ids its attack-node code treats by id, read from the overlay: the
initialiser (24 starts at bone 43) and the two per-frame steps (5, 6, 21, 22, 28, 31 in the one,
39, 40, 99, 100 in the other; 6 is refreshed). A spare never takes one."""
POWER_SCALE = 0.78
"""Host power over donor power where no record of the port matched: em75's against em058's, the
median over the records the two share."""
MAX_ACTIVE = 255
ORIGIN = (0.0, 0.0, 0.0)
KEPT = ("angle", "tag", "element", "half_0c", "value_14")
"""What a record keeps of the game's own bytes, its family apart."""


class Spare(NamedTuple):
    """One donor record's host record."""

    id: int
    """The host record."""
    set: int
    """The volume set it is pointed at."""
    family: Family
    volumes: int
    """How many volumes the set carries."""
    attack: Attack
    """Its `[[attack]]` entry, in the manifest."""
    joints: tuple[int, ...]
    """The port joints the volumes sit on."""


def family(record: Record) -> Family:
    """What kind of node a donor record is."""
    if record.power == 0 or record.kind == NO_DAMAGE:
        return "roar"
    return "weak" if record.kind == WEAK else "hit"


def record_label(record: int) -> str:
    """The label of what donor record `record` was turned into."""
    return f"donor {record}"


def labelled_record(label: str) -> int | None:
    """The donor record `record_label` named; None for any other label."""
    name, _, number = label.partition(" ")
    return int(number) if name == "donor" and number.isdigit() else None


class Row(NamedTuple):
    """One donor volume on the port's rig."""

    joint: int
    shape: Literal["sphere", "capsule"]
    radius: float
    offset: list[float]
    far: list[float] | None

    @classmethod
    def between(cls, joint: int, radius: float, start: Floats, end: Floats | None) -> Row:
        """A sphere, or the capsule to `end`."""
        far = None if end is None else end.tolist()
        return cls(joint, "sphere" if end is None else "capsule", radius, start.tolist(), far)


class Spares:
    """The free records and volume sets of the host's table, and what has been taken."""

    def __init__(
        self,
        port_manifest: Manifest,
        hits: Hits | None,
        table: hitbox.AttackTable | None,
        joint_of: Mapping[int, int],
        bind: Floats,
        scale: float = POWER_SCALE,
    ) -> None:
        self.manifest, self.hits, self.table = port_manifest, hits, table
        self.joint_of, self.bind, self.scale = joint_of, bind, scale
        self._ids: list[int] = []
        self._places: dict[int, tuple[int, int]] = {}
        """Set -> its address and record count."""
        self._sets: set[int] = set()
        """The free ones."""
        self._taken: dict[int, Spare | str] = {}
        self._shared: dict[int, int] = {}
        """Donor volume set -> the host set that carries it."""
        if table is not None:
            self._free(port_manifest, table)

    def _free(self, port_manifest: Manifest, table: hitbox.AttackTable) -> None:
        species = port_manifest.port.host_species
        starts = {offset for offset in hitbox.ID_OFFSETS.get(species, {}).values() if offset > 0}
        if not starts:
            return
        asked = set() if port_manifest.brain is None else set(port_manifest.brain.attacks.values())
        used = (
            {attack.id for attack in port_manifest.attacks}
            | asked
            | RULED.get(species, frozenset())
        )
        attack_count = len(table.attacks)
        self._ids = [
            index
            for index in range(hitbox.own_ids(species, attack_count).stop, attack_count)
            if index not in starts and index not in used
        ]
        held = {hit.set for hit in port_manifest.hitboxes} | {
            attack.volume for attack in port_manifest.attacks if attack.volume is not None
        }
        self._places = {
            index: (volume_set.address, len(volume_set.volumes))
            for index, volume_set in enumerate(table.volumes)
        }
        asked_sets = [attack.volume_set for attack in table.attacks]
        self._sets = {*hitbox.spare_sets(species, asked_sets, len(table.volumes))} - held

    def take(
        self,
        record: int,
        frames: int = 0,
        like: hitbox.Attack | None = None,
        stands: Sequence[float] = ORIGIN,
    ) -> Spare | str:
        """The spare for donor `record`, allocated at the first ask; `frames` is how long a move
        keeps the node, which its active frames grow to cover; `like` is the host's record a node
        that hurts nobody does what it does as; `stands` is where the port's joint 0 is off the
        monster's place at the first ask, which the donor's is at. A str says why there is none."""
        got = self._taken.get(record)
        if got is None:
            got = self._taken[record] = self._allocate(record, like, stands)
        if isinstance(got, Spare) and got.attack.active is not None:
            got.attack.active = max(got.attack.active, min(frames, MAX_ACTIVE))
        return got

    def _over(self, count: int) -> tuple[int, ...]:
        """The free sets `count` volumes go over, the least room that holds them; empty: none."""
        runs = (hitbox.covered(self._places, self._sets, first, count) for first in self._sets)
        return min(
            (run for run in runs if run),
            key=lambda run: (hitbox.room(self._places, run), run),
            default=(),
        )

    def _allocate(
        self, record: int, like: hitbox.Attack | None, stands: Sequence[float]
    ) -> Spare | str:
        if self.table is None or self.hits is None:
            return "the host has no attack table"
        if not self._ids:
            return "the host's table has no spare record"
        donor = self.hits.records[record] if 0 <= record < len(self.hits.records) else None
        if donor is None:
            return "the donor has no such record"
        fam = family(donor)
        attack_index = min(self._ids, key=lambda index: self._rank(index, fam, like))
        if like is not None and self.table.attacks[attack_index].family != like.family:
            return f"the host's table has no spare record like its {like.index}"
        volumes = self.hits.volumes(record)
        rows = self._rows(volumes, stands, halved=True)
        if not rows:
            return "none of its volumes lands on the port's rig"
        host_set = self._shared.get(donor.volumes)
        if host_set is None:
            over = self._over(len(rows))
            if not over:
                rows = self._rows(volumes, stands, halved=False)
                over = self._over(len(rows))
            if not over:
                return f"{len(rows)} volume(s), no free sets hold them"
            host_set = self._shared[donor.volumes] = over[0]
            self._sets -= {*over}
            label = record_label(record)
            self.manifest.hitboxes += [
                Hitbox(row.joint, row.radius, host_set, row.shape, row.offset, row.far, 0, label)
                for row in rows
            ]
        self._ids.remove(attack_index)
        power = 0 if fam == "roar" else max(1, min(255, round(donor.power * self.scale)))
        active = max(1, min(MAX_ACTIVE, donor.length))
        label = record_label(record)
        kind = HOST_KIND[fam] if like is None else like.kind
        attack = Attack(attack_index, power, None, host_set, kind, active, label)
        self.manifest.attacks.append(attack)
        return Spare(
            attack_index, host_set, fam, len(rows), attack, tuple(row.joint for row in rows)
        )

    def _rank(self, attack_index: int, fam: Family, like: hitbox.Attack | None) -> tuple[int, ...]:
        """Best first: the kind wanted, then the bytes no lever sets plain (`+0x0C` and the angle
        zero, the family byte the host's own records of the kind carry), then the lowest id. With
        `like`: its family, then the fewest other bytes apart from its own."""
        assert self.table is not None
        attack = self.table.attacks[attack_index]
        if like is not None:
            apart = sum(getattr(attack, name) != getattr(like, name) for name in KEPT)
            return attack.family != like.family, apart, attack.kind != like.kind, attack_index
        return (
            attack.kind != HOST_KIND[fam],
            attack.half_0c != 0,
            attack.angle != 0,
            attack.family != HOST_FAMILY_BYTE[fam],
            attack_index,
        )

    def _rows(self, volumes: Sequence[Volume], stands: Sequence[float], halved: bool) -> list[Row]:
        """The donor's volumes on the port's joints, joint 0 being at `stands`: markers, bones
        off the rig and empty volumes are left out. The host has no capsule across two bones: one
        becomes two, each on its bone from its own end to the middle of both in bind pose, or
        without `halved` one on the first."""
        out = []
        for volume in volumes:
            joint = self.joint_of.get(volume.bone)
            if volume.bone in hitzone.MARKER_BONES or volume.radius <= 0 or joint is None:
                continue
            radius, start = float(volume.radius), np.asarray(volume.offset, float)
            far = np.asarray(volume.far, float)
            second = self.joint_of.get(volume.bone2) if volume.shape == "capsule2" else None
            if second is None:
                if joint == 0:
                    start, far = start - stands, far - stands
                end = far if volume.shape == "capsule" else None
                out.append(Row.between(joint, radius, start, end))
                continue
            across = self.bind[second] + far - self.bind[joint]
            if not halved:
                out.append(Row.between(joint, radius, start, across))
                continue
            middle = (start + across) / 2
            out.append(Row.between(joint, radius, start, middle))
            back = self.bind[joint] + middle - self.bind[second]
            out.append(Row.between(second, radius, far, back))
        return out
