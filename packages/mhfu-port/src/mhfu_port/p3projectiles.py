# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How MHP3rd's projectiles fly and hit: the tables its game_task holds for object class 5, by kind.

from mhfu_port import p3projectiles

p3projectiles.read(extracted)["5,49"].ahead     # Lagombi's snowball: 90 units a frame
"""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass

from mhfu.files import Extracted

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
VECTOR = struct.Struct("<4f")
STATUS = 0x0C
"""A record's element or status (u32) and its amount (f32)."""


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

    def leaves(self) -> float:
        """The degrees above the launch's own angle it starts at."""
        return math.degrees(math.atan2(self.rise, self.ahead))


def read(extracted: Extracted) -> Mapping[str, Flight]:
    """Every kind that flies straight ahead, by its key in `[brain.projectiles]`."""
    ovl = extracted.overlay(GAME_TASK)
    out = {}
    for kind in range(KINDS):
        side, rise, ahead, _ = ovl.unpack(VECTOR, VELOCITIES + VECTOR.size * kind)
        push = ovl.unpack(VECTOR, GRAVITIES + VECTOR.size * kind)
        if side or ahead <= 0 or push[0] or push[2]:
            continue
        raw = ovl.read(RECORDS + RECORD_SIZE * kind, RECORD_SIZE)
        start, length, power, hurts = RECORD.unpack_from(raw)
        record = Record(kind, start, length, power, hurts, 0, raw[RECORD_SET])
        volumes = volume_set(ovl, ovl.u32(SETS + 4 * record.volumes))
        (status,) = struct.unpack_from("<I", raw, STATUS)
        out[f"{FLYING},{kind}"] = Flight(ahead, rise, push[1], record, volumes, status)
    return out
