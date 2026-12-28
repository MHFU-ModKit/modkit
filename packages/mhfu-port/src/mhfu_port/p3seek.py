# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The engine's two ways to a target that most MHP3rd handlers call, as `p3hits` runs them.

A turn on the spot (`TURN`, then `TURN_STEP` every AI frame until it answers 1) goes by a
`TurnRecord`: it keeps the target's bearing, plays one of four clips by the side and size of the
angle, spreads the angle over a window of the clip and starts over while it is not there.

A walk (`WALK`, then `WALK_STEP`) keeps how far the target is, turns toward it and answers 1 once
the monster has gone that far."""

from __future__ import annotations

import math
import struct
from typing import NamedTuple, Protocol

from mhfu.memory import Memory

from .p3motion import TURN as WHOLE
from .p3motion import YAW, Motion, Spread, Toward, X, Z, signed16
from .p3moveset import DESCRIPTOR

__all__ = [
    "TURN",
    "TURNS",
    "TURN_STEP",
    "TURN_STEP_TWO",
    "WALK",
    "WALKS",
    "WALK_STEP",
    "Descriptor",
    "TurnRecord",
    "World",
    "turn",
    "turn_step",
    "walk",
    "walk_step",
]

TURN = 0x09CAC330  # noaddr: (entity, record, mode, flags, offset)
TURN_STEP = 0x09CABFC4  # noaddr: (entity, record) 1 once it is there
TURN_STEP_TWO = 0x09CABC40  # noaddr: the same, a second record timing the small angles
TURNS = frozenset([TURN, TURN_STEP, TURN_STEP_TWO])
WALK = 0x09CAAE74  # noaddr: (entity, flags, $f12 how much further than the target)
WALK_STEP = 0x09CA5F44  # noaddr: (entity, offset, rate) 1 once it is there
WALKS = frozenset([WALK, WALK_STEP])

AIM, SMALL, HOW = (0x4D4, 4), (0x5E6, 1), (0x5E7, 1)
"""Where a turn keeps the bearing it goes to, whether the angle is a small one, and its flags."""
EVEN, LEFTWARD, RIGHTWARD, OPEN, ONCE, OTHER = 1, 2, 4, 0x10, 0x40, 0x80
"""A turn's flags: the angle is spread evenly over the window, not turned at the record's most; it
goes one way round only; it may end outside the window; it does not start over; a small angle to
the left has a clip of its own."""
LEFT, WALK_HOW, WALK_AIM = 0x4D0, (0x5E4, 2), (0x5E0, 4)
"""Where a walk keeps how far it still is, its flags and the bearing `STRAIGHT` goes along."""
FIXED, STRAIGHT = 1, 8
"""A walk's flags: it does not turn; it goes along the bearing the target had at the start."""
ONWARD, CROSSED, INSIDE = None, 1, 3
"""What `World.gate` is asked: whether the clip runs out, comes past a frame, is in a window."""


class Descriptor(NamedTuple):
    """The arguments a clip is started with."""

    clip: int
    blend: int
    start: int
    mode: int


class TurnRecord(NamedTuple):
    """How a species turns on the spot."""

    window: tuple[int, int]
    """The clip frames a large angle is turned in; (0, 0): the whole clip."""
    small_to: int
    """The clip frame a small one is done at; 0: the clip's end."""
    most: int
    """YAW units a large one turns at most in the window."""
    small: int
    """The largest small angle, and what one turns at most; 0: there are none."""
    clips: tuple[Descriptor, ...]
    """Those of a small angle, a large one to the left, one to the right, and `OTHER`."""

    @classmethod
    def read(cls, mem: Memory, address: int) -> TurnRecord:
        """The record at `address` of the donor's overlay."""
        low, high, small_to, most, small = struct.unpack("<iiiHH", mem.read(address, 16))
        clips = []
        for index in range(1, 5):
            clip, _, *rest = DESCRIPTOR.unpack(mem.read(address + 16 * index, DESCRIPTOR.size))
            clips.append(Descriptor(clip, *rest))
        return cls((low, high), max(0, small_to), most, small, tuple(clips))

    def pick(self, angle: int, other: bool) -> tuple[Descriptor, bool]:
        """The clip for `angle`, and whether that is a small one."""
        if self.small and abs(angle) <= self.small:
            return self.clips[3 if other and angle >= 0 else 0], True
        return self.clips[2 if angle < 0 else 1], False


class World(Protocol):
    """What the helpers ask of a run."""

    away: bool | None
    """Whether the turn it is in goes away from the target; None: to a bearing of its own."""

    @property
    def mem(self) -> Memory: ...
    @property
    def kin(self) -> Motion: ...
    def gate(self, mode: int | None, low: float = 0.0, high: float = 0.0) -> bool:
        """The answer of the engine's cursor test `mode`, None: whether the clip runs out."""
        ...

    def bearing(self) -> int | None:
        """The target's, in YAW units off straight ahead; None: not known."""
        ...

    def distance(self) -> float:
        """How far off the target is."""
        ...

    def play(self, clip: Descriptor) -> None:
        """Start `clip`."""
        ...


# --- a turn on the spot ---


def turn(world: World, record: int, mode: int, flags: int, offset: int) -> None:
    """Keep the bearing to turn to (`mode` 0: the target's, 1: away from it, 2: the one there is),
    `offset` further on, and start the clip."""
    held, cells = TurnRecord.read(world.mem, record), world.kin.words
    if mode != 2:
        bearing = world.bearing()
        cells[AIM] = (world.kin.yaw if bearing is None else bearing) + WHOLE // 2 * (mode == 1)
    cells[AIM] = (cells.get(AIM, world.kin.yaw) + offset) & 0xFFFFFFFF
    world.away = None if offset or mode > 1 else mode == 1
    cells[HOW] = flags & 0xFF
    _start(world, held)
    if held.window[0] == 0:
        _turn_by(world, held, bool(cells[SMALL]))


def turn_step(world: World, record: int, second: int | None = None) -> int:
    """An AI frame of it; `second` is the record a small angle goes by."""
    first, cells = TurnRecord.read(world.mem, record), world.kin.words
    small, flags = bool(cells.get(SMALL, 0)), cells.get(HOW, 0)
    held = first if second is None or not small else TurnRecord.read(world.mem, second)
    _turn_by(world, held, small and second is None)
    there = bool(flags & OPEN)
    if small and held.small_to:
        there = world.gate(CROSSED, held.small_to)
    over = world.gate(ONWARD)
    if not there and not over:
        return 0
    if abs(_angle(world)) <= _most(world, held, small):
        return 1
    if over and not flags & ONCE:
        _start(world, first)
        return 0
    return int(over)


def _angle(world: World) -> int:
    return signed16(world.kin.words.get(AIM, world.kin.yaw) - world.kin.yaw)


def _start(world: World, record: TurnRecord) -> None:
    flags = world.kin.words[HOW]
    clip, world.kin.words[SMALL] = record.pick(_angle(world), bool(flags & OTHER))
    world.play(clip)


def _window(world: World, record: TurnRecord, small: bool) -> tuple[float, float]:
    end = world.kin.end or 0.0
    if small:
        return 0.0, record.small_to or end
    return (0.0, end) if record.window == (0, 0) else record.window


def _most(world: World, record: TurnRecord, small: bool) -> int:
    """The most it turns in an AI frame."""
    low, high = _window(world, record, small)
    total = record.small if small else record.most
    return math.ceil(total * world.kin.step / (high - low)) if high > low else 0


def _rate(world: World, record: TurnRecord, small: bool) -> int:
    """What it turns at most in this AI frame."""
    low, high = _window(world, record, small)
    whole = not small and record.window == (0, 0)
    if small and record.small_to:
        inside = not world.gate(CROSSED, record.small_to)
    else:
        inside = small or whole or world.gate(INSIDE, low, high)
    if not inside:
        return 0
    most, left = _most(world, record, small), high - (world.kin.cursor or 0.0)
    if world.kin.words.get(HOW, 0) & EVEN and left > 0:
        return min(most, math.ceil(_way_round(world) * world.kin.step / left))
    return most


def _way_round(world: World) -> int:
    """How far it is, the way round it goes."""
    angle, flags = _angle(world), world.kin.words.get(HOW, 0)
    if flags & LEFTWARD:
        return angle % WHOLE
    return WHOLE - angle % WHOLE if flags & RIGHTWARD else abs(angle)


def _turn_by(world: World, record: TurnRecord, small: bool) -> None:
    """Its share in this AI frame, told as the aim or the turn toward the target it is, else left
    as a turn by code."""
    kin, rate = world.kin, _rate(world, record, small)
    angle, flags = _angle(world), kin.words.get(HOW, 0)
    left = bool(flags & LEFTWARD) or (not flags & RIGHTWARD and angle >= 0)
    turned = angle if abs(angle) < rate else rate if left else -rate
    if flags & (LEFTWARD | RIGHTWARD) or world.away is None or (world.away and flags & EVEN):
        kin.words[YAW] = (kin.yaw + turned) & 0xFFFFFFFF
        return
    kin.steer(turned)
    if flags & EVEN:
        most = min(record.small if small else record.most, WHOLE // 2)
        kin.events.append(Spread(most, _window(world, record, small), aims=True))
    elif rate:
        kin.events.append(Toward(round(rate / (kin.speed or 1.0)), world.away))


# --- a walk to the target ---


def walk(world: World, flags: int, further: float) -> None:
    """Keep how far the target is, `further` more."""
    kin = world.kin
    kin.cells[LEFT] = max(0.0, world.distance() + further)
    kin.words[WALK_HOW] = flags & 0xFFFF
    if flags & STRAIGHT and (bearing := world.bearing()) is not None:
        kin.words[WALK_AIM] = bearing


def walk_step(world: World, offset: int, rate: int) -> int:
    """An AI frame of it, along the facing and `offset` further on; one that was not started here
    goes on with what the walk before it left, nothing."""
    kin = world.kin
    flags, left = kin.words.get(WALK_HOW, 0), kin.cells.get(LEFT, 0.0)
    aim = kin.words.get(WALK_AIM) if flags & STRAIGHT else None
    along = ((kin.yaw if aim is None else aim) + offset) / WHOLE * math.tau
    x, z = (kin.cells.get(cell, 0.0) - before for cell, before in zip((X, Z), kin.was, strict=True))
    left -= x * math.sin(along) + z * math.cos(along)
    kin.cells[LEFT] = max(0.0, left)
    if left <= 0:
        return 1
    if flags & FIXED or not rate:
        return 0
    if aim is None and not offset:
        kin.turn(rate, False)
    elif (want := world.bearing() if aim is None else aim) is not None:
        angle = signed16(want - offset - kin.yaw)
        kin.words[YAW] = (kin.yaw + max(-rate, min(rate, angle))) & 0xFFFFFFFF
    return 0
