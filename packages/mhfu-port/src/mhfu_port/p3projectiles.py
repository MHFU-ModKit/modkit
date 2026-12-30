# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How MHP3rd's projectiles fly and hit: what its game_task holds of object class 5, by kind, and
of the thunder of class 40, the orbs and the strikes.

from mhfu_port import p3projectiles

p3projectiles.read(extracted)["5,49"].ahead     # Lagombi's snowball: 90 units a frame
p3projectiles.read(extracted)["40,2"].swing     # a Zinogre orb: 600 units out to its right
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from mhfu.em.moveset import Walker, known
from mhfu.files import Extracted
from mhfu.mips import Code
from mhfu.overlay import Overlay
from rabbitizer import RegGprO32 as Gpr

from .manifest import Hits
from .p3hits import RECORD, RECORD_SET, RECORD_SIZE, Record, Volume, volume_set
from .p3species import GAME_TASK

__all__ = ["Flight", "read"]

FLYING = 5
"""The object class whose nodes fly by these tables."""
KINDS = 64
RECORDS = 0x09D84810  # noaddr: MHP3rd game_task, an attack record per kind
SETS = 0x09D84F10  # noaddr: the volume sets the records index
VELOCITIES = 0x09D85C60  # noaddr: per kind, what its node leaves with (x, y up, z ahead, 0)
GRAVITIES = 0x09D86060  # noaddr: per kind, what each frame adds to it
FLYING_STARTS = 0x09D38F94  # noaddr: (node), the first state of a node of the class
STANDING = 3
"""The object class that stands where it is made and only pushes: wind and tremors."""
STANDING_KINDS = 21
STANDING_RECORDS = 0x09D83CB8  # noaddr: an attack record per kind
STANDING_SETS = 0x09D83F04  # noaddr: the volume sets those index
ORB = 40
"""The object class of the Zinogre's thunder: some of its kinds circle out over the ground."""
ORB_KINDS = 17
ORB_BEHAVIOURS = 0x09D87F00  # noaddr: a byte per kind, what its node does
ORB_STARTS = 0x09D51C2C  # noaddr: as FLYING_STARTS; its NODE_KIND holds the behaviour
CIRCLES = 2
"""The behaviour of a kind that has an `ORB_ROW`."""
STRIKES = 5
"""The behaviour of a kind that stands on the ground and goes off."""
STRIKE_FUSE = 0x09D52198  # noaddr: the low half of the instruction that holds the frame it goes off
HALVES = 2
"""An attack record counts half frames."""
HURTS: dict[int, Hits] = {1: "weak", 2: "hit", 5: "wind", 6: "gale", 18: "tremor", 19: "quake"}
"""By a record's KIND what it does to a hunter; the last four for 41, 66, 35 and 75 frames."""
ORB_RECORDS = 0x09D87E00  # noaddr: an attack record per behaviour
ORB_SETS = 0x09D87C08  # noaddr: the volume sets those index
ORB_ROWS = 0x09D87BA8  # noaddr: per kind, how far out and ahead it goes and its yaw
ORB_ROW = struct.Struct("<2fH2x")
ORB_HEIGHT = 0x09DA8FD8  # noaddr: where it starts over the monster's place, times the size
ORB_HOVER = 0x09DA9024  # noaddr: how high over the ground it stays
ORB_FALL = 0x09DA9010  # noaddr: what it sinks a frame until then
ORB_SWING_FRAMES = 0x09DA8FFC  # noaddr: how long it goes out and back
ORB_LIFE = 0x09D520E0  # noaddr: the low half of the instruction that holds its last frame
VECTOR = struct.Struct("<4f")
NODE_KIND = 0x0D
ATTACH_EFFECT = 0x09C09428  # noaddr: game_sub (package, effect, ...), plays it on a node
STATUS = 0x0C
"""A record's element or status (u32) and its amount (f32)."""


class _Hits(NamedTuple):
    record: Record
    volumes: tuple[Volume, ...]
    status: int


@dataclass(frozen=True)
class Flight:
    """One kind: units and frames are the game's, 30 frames a second as in MHFU."""

    ahead: float
    rise: float
    gravity: float
    """What a frame adds to `rise`."""
    record: Record
    volumes: tuple[Volume, ...]
    status: int
    """The element or status it leaves on the hunter, 0 for none."""
    yaw: int = 0
    """YAW units to the angle it is launched at."""
    swing: float = 0.0
    """How far to the left of its way it goes within `swing_frames`, and back."""
    swing_frames: int = 0
    height: float = 0.0
    """Where it starts over the monster's own place, times its size; 0: at the bone it leaves."""
    hover: float = 0.0
    """How high over the ground it stays; 0: it lands."""
    life: int = 0
    """The frames after which it fades; 0: it flies until it hits."""
    fuse: int = 0
    """The frame it goes off where it stands; 0: it flies."""
    effects: tuple[int, ...] = ()
    """What plays on it, of the monster's effect package (`p3effects`)."""

    def leaves(self) -> float:
        """The degrees above the launch's own angle it starts at."""
        return math.degrees(math.atan2(self.rise, self.ahead))


def _hits(ovl: Overlay, records: int, sets: int, index: int) -> _Hits:
    raw = ovl.read(records + RECORD_SIZE * index, RECORD_SIZE)
    start, length, power, hurts = RECORD.unpack_from(raw)
    record = Record(index, start, length, power, hurts, 0, raw[RECORD_SET])
    (status,) = struct.unpack_from("<I", raw, STATUS)
    return _Hits(record, volume_set(ovl, ovl.u32(sets + 4 * record.volumes)), status)


def _played(ovl: Overlay, starts: int) -> Callable[[int], tuple[int, ...]]:
    """By NODE_KIND, the effects the function at `starts` plays on its node."""
    code = Code(ovl, ovl.text)
    walker = Walker(code, {ATTACH_EFFECT: "effect"}, guards=False, args=(Gpr.a1,))

    def played(kind: int) -> tuple[int, ...]:
        sites = walker.run(starts, facts=known({NODE_KIND: kind}))
        numbers = (site.args[0] for site in sites)
        return tuple(dict.fromkeys(number for number in numbers if isinstance(number, int)))

    return played


def _straight(ovl: Overlay) -> Iterator[tuple[int, Flight]]:
    played = _played(ovl, FLYING_STARTS)
    for kind in range(KINDS):
        side, rise, ahead, _ = ovl.unpack(VECTOR, VELOCITIES + VECTOR.size * kind)
        push = ovl.unpack(VECTOR, GRAVITIES + VECTOR.size * kind)
        if side or ahead <= 0 or push[0] or push[2]:
            continue
        hits = _hits(ovl, RECORDS, SETS, kind)
        yield kind, Flight(ahead, rise, push[1], *hits, effects=played(kind))


def _standing(ovl: Overlay) -> Iterator[tuple[int, Flight]]:
    for kind in range(STANDING_KINDS):
        hits = _hits(ovl, STANDING_RECORDS, STANDING_SETS, kind)
        yield kind, Flight(0.0, 0.0, 0.0, *hits, fuse=max(1, hits.record.start // HALVES))


def _thunder(ovl: Overlay) -> Iterator[tuple[int, Flight]]:
    effects = _played(ovl, ORB_STARTS)(CIRCLES)
    for kind, behaviour in enumerate(ovl.read(ORB_BEHAVIOURS, ORB_KINDS)):
        if behaviour == STRIKES:
            hits = _hits(ovl, ORB_RECORDS, ORB_SETS, behaviour)
            yield kind, Flight(0.0, 0.0, 0.0, *hits, fuse=ovl.u16(STRIKE_FUSE))
        if behaviour != CIRCLES:
            continue
        side, ahead, yaw = ovl.unpack(ORB_ROW, ORB_ROWS + ORB_ROW.size * kind)
        yield (
            kind,
            Flight(
                ahead,
                ovl.f32(ORB_FALL),
                0.0,
                *_hits(ovl, ORB_RECORDS, ORB_SETS, behaviour),
                yaw=yaw,
                swing=side,
                swing_frames=round(ovl.f32(ORB_SWING_FRAMES)),
                height=ovl.f32(ORB_HEIGHT),
                hover=ovl.f32(ORB_HOVER),
                life=ovl.u16(ORB_LIFE),
                effects=effects,
            ),
        )


def read(extracted: Extracted) -> Mapping[str, Flight]:
    """Every kind that flies ahead, circles or strikes, by its key in `[brain.projectiles]`."""
    ovl = extracted.overlay(GAME_TASK)
    return {
        f"{object_class},{kind}": flight
        for object_class, kinds in (
            (STANDING, _standing(ovl)),
            (FLYING, _straight(ovl)),
            (ORB, _thunder(ovl)),
        )
        for kind, flight in kinds
    }
