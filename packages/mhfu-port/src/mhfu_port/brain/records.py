# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A donor's attacks as attack records of the port's own, with the donor's volumes on its joints.

`Records` makes one for each donor record it is asked for: power, kind, active frames and volumes
are the donor's, every other byte is `templates`'. They go behind the host's own records and sets
in the port's block (`hit_tables.Brought`), so any host takes them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal, NamedTuple

from mhfu import addresses, hitbox

from ..hit_tables import Brought, attack_volume, levered
from ..manifest import Attack, Hitbox
from ..p3hits import Hits, Record
from ..volumes import Floats, ride

__all__ = [
    "HOST_NO_DAMAGE",
    "MAX_ACTIVE",
    "NO_DAMAGE",
    "Own",
    "POWER_SCALE",
    "Records",
    "WEAK",
    "family",
    "templates",
]

Family = Literal["hit", "weak", "roar"]

NO_DAMAGE = 0x34
"""The donor record kind of the roar's and the slams' node, which hurts nobody."""
HOST_NO_DAMAGE = 0x1D
"""The host record kind it pairs with."""
WEAK = 1
"""The donor kind of the small hits (power 5 to 35)."""
HOST_KIND: dict[Family, int] = {"hit": 2, "weak": 1, "roar": HOST_NO_DAMAGE}
"""The host kind byte of each family."""
POWER_SCALE = 0.78
"""Host power over donor power where no record of the port matched: em75's against em058's, the
median over the records the two share."""
MAX_ACTIVE = 255
ORIGIN = (0.0, 0.0, 0.0)

_RECORD = addresses.ATTACK_RECORD
_BLOW = {0x07: 0xE0, 0x0F: 1, 0x10: 5}
"""What a blow's record holds at the offsets without a name."""
TEMPLATE: Mapping[Family, Mapping[int, int]] = {
    "hit": {**_BLOW, _RECORD.TAG: 40, _RECORD.ELEMENT: 0x21, _RECORD.VALUE_14: 20},
    "weak": {**_BLOW, _RECORD.TAG: 30, _RECORD.ELEMENT: 1},
    "roar": {0x07: 0xE0, 0x0B: 1, _RECORD.FAMILY: 0x10, _RECORD.TAG: 10, _RECORD.ELEMENT: 1},
}
"""The bytes of each family's record by offset, the rest 0: as most of the game's plain ones."""


class Own(NamedTuple):
    """One donor record as the port's own."""

    id: int
    set: int
    family: Family
    joints: tuple[int, ...]
    """The port joint each of its volumes sits on."""
    attack: Attack
    """What it has of the donor's."""
    like: bytes | None
    """The host's record it stands for: one that hurts nobody."""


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


def templates(species: int, table: hitbox.AttackTable, families: Iterable[Family]) -> list[bytes]:
    """A record for each of `families`, to be `levered`: the family's `TEMPLATE`.

    On em75 each "hit" has instead what the next plain hit of the two species that share its table
    has, by id, as the ports were tuned with; those its node code treats by id lend nothing."""
    ruled = {39, 40, 99, 100}
    lending = (
        attack.raw
        for attack in table.attacks[hitbox.own_ids(species, len(table.attacks)).stop :]
        if attack.index not in ruled
        and attack.kind == HOST_KIND["hit"]
        and not (attack.half_0c or attack.angle or attack.family)
    )
    fixed = {
        name: bytes(held.get(offset, 0) for offset in range(_RECORD.step))
        for name, held in TEMPLATE.items()
    }
    return [next(lending, fixed[one]) if one == "hit" else fixed[one] for one in families]


class Records:
    """The attack records a port brings, each made when first asked for."""

    def __init__(
        self,
        species: int,
        hits: Hits | None,
        table: hitbox.AttackTable | None,
        joint_of: Mapping[int, int],
        bind: Floats,
        scale: float = POWER_SCALE,
    ) -> None:
        self.species, self.hits, self.table = species, hits, table
        self.joint_of, self.bind, self.scale = joint_of, bind, scale
        self._asked: dict[int, Own | str] = {}
        self._sets: dict[int, tuple[bytes, ...]] = {}
        """Donor volume set -> its volumes on the port, in the order of their numbers."""

    def take(
        self,
        record: int,
        frames: int = 0,
        like: hitbox.Attack | None = None,
        stands: Sequence[float] = ORIGIN,
    ) -> Own | str:
        """Donor `record` as the port's own; `frames` is how long a move keeps the node, which its
        active frames grow to cover; `like` is the host's record a node that hurts nobody does what
        it does as; `stands` is where the port's joint 0 is off the monster's place at the first
        ask, which the donor's is at. A str says why there is none."""
        got = self._asked.get(record)
        if got is None:
            got = self._asked[record] = self._made(record, like, stands)
        if isinstance(got, Own):
            got.attack.active = max(got.attack.active or 0, min(frames, MAX_ACTIVE))
        return got

    def _made(self, record: int, like: hitbox.Attack | None, stands: Sequence[float]) -> Own | str:
        if self.table is None or self.hits is None:
            return "the host has no attack table"
        donor = self.hits.records[record] if 0 <= record < len(self.hits.records) else None
        if donor is None:
            return "the donor has no such record"
        rows = [
            row
            for volume in self.hits.volumes(record)
            for row in ride(volume, self.joint_of, self.bind, stands=stands)
        ]
        if not rows:
            return "none of its volumes lands on the port's rig"
        if len(rows) > hitbox.MAX_SET:
            return f"{len(rows)} volumes, a set holds {hitbox.MAX_SET}"
        if donor.volumes not in self._sets:
            self._sets[donor.volumes] = tuple(
                attack_volume(Hitbox(row.joint, row.radius, 0, row.shape, row.offset, row.far))
                for row in rows
            )
        kind = family(donor)
        number = len(self.table.volumes) + [*self._sets].index(donor.volumes)
        attack = Attack(
            len(self.table.attacks) + len(self.own),
            0 if kind == "roar" else max(1, min(255, round(donor.power * self.scale))),
            None,
            number,
            HOST_KIND[kind] if like is None else like.kind,
            max(1, min(MAX_ACTIVE, donor.length)),
            record_label(record),
        )
        joints = tuple(row.joint for row in rows)
        return Own(attack.id, number, kind, joints, attack, None if like is None else like.raw)

    @property
    def own(self) -> list[Own]:
        """The records made, in the order of their ids."""
        return [got for got in self._asked.values() if isinstance(got, Own)]

    def brought(self) -> Brought | None:
        """What the port brings; None for no record."""
        if self.table is None or not self.own:
            return None
        families = [one.family for one in self.own if one.like is None]
        plain = iter(templates(self.species, self.table, families))
        return Brought(
            tuple(levered(one.like or next(plain), one.attack) for one in self.own),
            tuple(self._sets.values()),
            labels=tuple(one.attack.label for one in self.own),
        )
