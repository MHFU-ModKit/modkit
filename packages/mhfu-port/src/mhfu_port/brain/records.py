# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A donor's attacks as attack records of the port's own, with the donor's volumes on its joints.

`Records` makes one for each donor record it is asked for: power, active frames, volumes and what
it does to a hunter (`blow`) are the donor's. They go behind the host's own records and sets in the
port's block (`hit_tables.Brought`), so any host takes them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, NamedTuple

from mhfu import addresses, hitbox

from .. import p3hits
from ..hit_tables import Brought, attack_volume, levered, struck
from ..manifest import Attack, Blow, Hitbox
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
    "blow",
    "family",
    "lost",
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

TURN = 256
"""A donor angle's units a turn."""
NEAR = 10
"""The degrees a push may be off the donor's: the host's byte ends short of a half turn."""

_RECORD = addresses.ATTACK_RECORD
PLAIN = bytes({0x07: 0xE0, 0x0F: 1, 0x10: 5}.get(at, 0) for at in range(_RECORD.step))
"""What a record that hurts holds beside what the donor says, as most of the game's."""
NOBODY = struck(
    bytes({0x07: 0xE0, 0x0B: 1}.get(at, 0) for at in range(_RECORD.step)), Blow(stun=0, guard=10)
)
"""A record that hurts nobody where no record of the host's does the same."""


class Own(NamedTuple):
    """One donor record as the port's own."""

    id: int
    set: int
    family: Family
    joints: tuple[int, ...]
    """The port joint each of its volumes sits on."""
    attack: Attack
    """Its power, active frames and volumes."""
    record: bytes
    """What the rest of it holds."""


def family(record: Record) -> Family:
    """What kind of node a donor record is; one without power may still stun or leave a status."""
    does = record.power or record.stun or blow(record).status
    if record.kind == NO_DAMAGE or not does:
        return "roar"
    return "weak" if record.kind == WEAK else "hit"


def record_label(record: int) -> str:
    """The label of what donor record `record` was turned into."""
    return f"donor {record}"


def labelled_record(label: str) -> int | None:
    """The donor record `record_label` named; None for any other label."""
    name, _, number = label.partition(" ")
    return int(number) if name == "donor" and number.isdigit() else None


def blow(record: Record) -> Blow:
    """What the donor's hit does to a hunter, as far as MHFU can (`lost`)."""
    turned = ((record.angle + TURN // 2) % TURN - TURN // 2) * 360 / TURN
    degrees = max(-0x80, min(0x7F, round(turned)))
    away = record.flags & p3hits.AWAY or abs(turned - degrees) > NEAR
    status = next((name for bits, name in p3hits.STATUSES.items() if record.status & bits), None)
    return Blow(
        next((name for bits, name in p3hits.ELEMENTS.items() if record.element & bits), None),
        status,
        0 if status is None else record.amount,
        record.stun,
        record.tag,
        None if away else degrees,
        bool(record.flags & p3hits.PIERCES),
    )


def lost(record: Record) -> list[str]:
    """What the donor's hit does to a hunter that MHFU has nothing like."""
    if family(record) == "roar":
        return []
    does = blow(record)
    element, aimed = does.element, not record.flags & p3hits.AWAY
    return [
        text
        for holds, text in (
            (
                element not in (None, "dragon") and not record.element & p3hits.NO_BLIGHT,
                f"its {element} leaves no blight",
            ),
            (record.status & p3hits.RESISTANCES_DOWN, "it lowers no resistance"),
            (record.flags & p3hits.ANY_SIDE, "a guard has to face it"),
            (aimed and does.angle is None, "it pushes away from the hit, not backward"),
        )
        if holds
    ]


class Records:
    """The attack records a port brings, each made when first asked for."""

    def __init__(
        self,
        hits: Hits | None,
        table: hitbox.AttackTable | None,
        joint_of: Mapping[int, int],
        bind: Floats,
        scale: float = POWER_SCALE,
    ) -> None:
        self.hits, self.table = hits, table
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
        hurts = donor.power > 0 and kind != "roar"
        number = len(self.table.volumes) + [*self._sets].index(donor.volumes)
        attack = Attack(
            len(self.table.attacks) + len(self.own),
            max(1, min(255, round(donor.power * self.scale))) if hurts else 0,
            None,
            number,
            HOST_KIND[kind] if like is None else like.kind,
            max(1, min(MAX_ACTIVE, donor.length)),
            record_label(record),
        )
        joints = tuple(row.joint for row in rows)
        held = NOBODY if kind == "roar" else struck(PLAIN, blow(donor))
        return Own(attack.id, number, kind, joints, attack, held if like is None else like.raw)

    @property
    def own(self) -> list[Own]:
        """The records made, in the order of their ids."""
        return [got for got in self._asked.values() if isinstance(got, Own)]

    def brought(self) -> Brought | None:
        """What the port brings; None for no record."""
        if self.table is None or not self.own:
            return None
        return Brought(
            tuple(levered(one.record, one.attack) for one in self.own),
            tuple(self._sets.values()),
            labels=tuple(one.attack.label for one in self.own),
        )
