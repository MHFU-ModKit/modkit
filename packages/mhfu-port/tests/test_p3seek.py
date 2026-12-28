# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from dataclasses import dataclass, field

import pytest
from mhfu.memory import Image
from mhfu_port import p3seek
from mhfu_port.p3motion import Motion, Spread, Toward, X, Z
from mhfu_port.p3moveset import DESCRIPTOR

RECORD, SECOND = 0x1000, 0x1100
SMALL, LEFT, RIGHT, SMALL_LEFT = 10, 11, 12, 13
LAST = 40
"""Each clip's last frame."""


def record(window=(10, 30), small_to=0, most=0x2000, small=0x800) -> bytes:
    clips = [
        DESCRIPTOR.pack(clip, 0, 4, 0, 0) + bytes(16 - DESCRIPTOR.size)
        for clip in (SMALL, LEFT, RIGHT, SMALL_LEFT)
    ]
    return b"".join([struct.pack("<iiiHH", *window, small_to, most, small), *clips])


@dataclass
class Field:
    """A monster at the origin that faces +z, and a target `at` YAW units, `far` off."""

    held: bytes
    at: int
    far: float = 1000.0
    second: bytes = b""
    kin: Motion = field(init=False)
    mem: Image = field(init=False)
    away: bool | None = None
    played: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.mem = Image(self.held.ljust(SECOND - RECORD, b"\0") + self.second, RECORD)
        self.kin = Motion(self.mem, target=self.at)

    def gate(self, mode: int | None, low: float = 0.0, high: float = 0.0) -> bool:
        cursor = self.kin.cursor or 0.0
        if mode is p3seek.ONWARD:
            return cursor >= LAST
        return low <= cursor if mode == p3seek.CROSSED else low <= cursor < high

    def bearing(self) -> int:
        return self.at

    def distance(self) -> float:
        return self.far

    def play(self, clip: p3seek.Descriptor) -> None:
        self.played.append(clip.clip)
        self.kin.cursor, self.kin.end = 0.0, float(LAST)


def spin(world: Field, flags: int = 0, mode: int = 0, offset: int = 0) -> int:
    """The AI frames a turn takes; it is over within 200."""
    p3seek.turn(world, RECORD, mode, flags, offset)
    for frame in range(1, 200):
        assert world.kin.cursor is not None
        world.kin.cursor += world.kin.step
        if p3seek.turn_step(world, RECORD, SECOND if world.second else None):
            return frame
    raise AssertionError("it never ends")


@pytest.mark.parametrize(
    ("angle", "clips"),
    [
        (0x700, [SMALL]),
        (-0x700, [SMALL]),
        (0x1800, [LEFT]),
        (-0x1800, [RIGHT]),
        (0x5000, [LEFT, LEFT, LEFT]),
    ],
)
def test_a_turn_plays_its_sides_clip_until_it_faces_the_target(angle, clips):
    world = Field(record(), angle)
    spin(world)
    assert world.played == clips and p3seek.signed16(world.kin.yaw - angle) == 0


def test_a_small_angle_to_the_left_may_have_its_own_clip():
    played = []
    for angle in (0x700, -0x700):
        world = Field(record(), angle)
        spin(world, p3seek.OTHER)
        played += world.played
    assert played == [SMALL_LEFT, SMALL]


def test_a_large_angle_is_turned_within_the_window():
    world = Field(record(), 0x1800)
    p3seek.turn(world, RECORD, 0, 0, 0)
    turned = []
    for cursor in range(0, LAST, 2):
        world.kin.cursor, before = float(cursor), world.kin.yaw
        p3seek.turn_step(world, RECORD)
        turned.append(cursor) if world.kin.yaw != before else None
    assert (turned[0], turned[-1]) == (10, 24)  # 0x2000 over 20 frames, there after 0x1800
    assert {event.rate for event in world.kin.events} == {0x2000 // 10 + 1}


def test_a_turn_that_does_not_start_over_ends_short():
    world = Field(record(), 0x5000)
    spin(world, p3seek.ONCE)
    assert world.played == [LEFT] and 0x2000 <= world.kin.yaw < 0x2010


def test_an_open_turn_ends_once_it_is_there():
    ends = [spin(Field(record(), 0x1000), flags) for flags in (0, p3seek.OPEN)]
    assert ends[0] == LAST // 2 and ends[1] < ends[0]


def test_an_even_turn_is_the_aim_it_is():
    world = Field(record(), 0x1000)
    spin(world, p3seek.EVEN)
    assert world.kin.yaw == 0x1000
    assert set(world.kin.events) == {Spread(0x2000, (10, 30), aims=True)}


@pytest.mark.parametrize(
    ("flags", "angle", "way"),
    [(p3seek.LEFTWARD, -0x1000, 0xF000), (p3seek.RIGHTWARD, 0x1000, -0xF000)],
)
def test_a_turn_may_go_the_long_way_round(flags, angle, way):
    """Told so it is a turn by code, not one toward the target."""
    world = Field(record(window=(0, 0), most=0x4000, small=0), angle)
    p3seek.turn(world, RECORD, 0, flags, 0)
    total = p3seek.signed16(world.kin.yaw)  # its first share comes at once
    for _ in range(200):
        assert world.kin.cursor is not None
        world.kin.cursor, before = world.kin.cursor + world.kin.step, world.kin.yaw
        done = p3seek.turn_step(world, RECORD)
        total += p3seek.signed16(world.kin.yaw - before)
        if done:
            break
    assert total == way and not world.kin.events


@pytest.mark.parametrize(("mode", "offset", "facing"), [(1, 0, 0x9000), (0, 0x400, 0x1400)])
def test_a_turn_away_or_beside(mode, offset, facing):
    world = Field(record(), 0x1000)
    spin(world, mode=mode, offset=offset)
    assert p3seek.signed16(world.kin.yaw - facing) == 0
    aways = {event.away for event in world.kin.events if isinstance(event, Toward)}
    assert aways == ({True} if mode else set())


def test_a_second_record_times_a_small_angle():
    ends = [spin(Field(record(), 0x700, second=second)) for second in (b"", record(small_to=20))]
    assert ends == [LAST // 2, 10]


# --- walks


def stride(world: Field, flags: int, further: float = -200.0, rate: int = 64) -> int:
    """The AI frames of a walk at 50 a frame along the facing."""
    p3seek.walk(world, flags, further)
    for frame in range(1, 100):
        world.kin.begin(0.0, None)
        if p3seek.walk_step(world, 0, rate):
            return frame
        world.kin.carry(0.0, 50.0)
    raise AssertionError("it never ends")


def test_a_walk_goes_as_far_as_the_target_was():
    world = Field(b"", 0)
    assert stride(world, 0) == 17  # 800 at 50 a frame, told the frame after
    assert world.kin.cells[Z] == pytest.approx(800.0) and world.kin.cells[X] == 0.0


def test_a_walk_turns_toward_the_target_unless_fixed():
    yaws = []
    for flags in (0, p3seek.FIXED):
        world = Field(b"", 0x400)
        stride(world, flags)
        yaws.append(world.kin.yaw)
    assert yaws == [0x400, 0]


def test_a_walk_nothing_set_off_is_over():
    assert p3seek.walk_step(Field(b"", 0), 0, 64) == 1
