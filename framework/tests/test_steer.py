# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A move's per-frame steering (steer.cpp) on the host."""

import ctypes
import math
import struct
from collections.abc import Callable

import pytest
from mhfu import addresses

TURN = 0x10000
GO, WALL, STUCK = 0, 1, 2
STILL, HUNTER, AWAY, FIXED = 0, 1, 2, 3


class Vec3(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float), ("z", ctypes.c_float)]


class Steer(ctypes.Structure):
    _fields_ = [
        ("turn", ctypes.c_uint8),
        ("walls", ctypes.c_uint8),
        ("rate", ctypes.c_uint16),
        ("total", ctypes.c_int32),
        ("frames", ctypes.c_uint16),
        ("dir", ctypes.c_uint16),
        ("win_from", ctypes.c_uint16),
        ("win_to", ctypes.c_uint16),
    ]


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("src/core/steer.cpp")
    u16, u32 = ctypes.c_uint16, ctypes.c_uint32
    lib.mhfu_steer_bearing.restype = u16
    lib.mhfu_steer_bearing.argtypes = [ctypes.c_float, ctypes.c_float]
    lib.mhfu_steer_toward.restype = u16
    lib.mhfu_steer_toward.argtypes = [u16, u16, u16]
    lib.mhfu_steer_share.restype = ctypes.c_int32
    lib.mhfu_steer_share.argtypes = [ctypes.c_int32, u16, u16]
    lib.mhfu_steer_ahead.restype = u32
    lib.mhfu_steer_ahead.argtypes = [u16]
    lib.mhfu_steer_wall.argtypes = [u32, ctypes.c_uint8, u16]
    lib.mhfu_steer_step.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(Vec3),
        ctypes.POINTER(Steer),
        u16,
    ]
    return lib


def test_bearing(lib: ctypes.CDLL) -> None:
    for degrees in range(360):
        delta_x, delta_z = (
            math.sin(math.radians(degrees + 0.3)) * 500,
            math.cos(math.radians(degrees + 0.3)) * 500,
        )
        want = round(math.atan2(delta_x, delta_z) / math.tau * TURN) % TURN
        got = lib.mhfu_steer_bearing(delta_x, delta_z)
        assert abs((got - want + TURN // 2) % TURN - TURN // 2) <= 1, degrees
    assert lib.mhfu_steer_bearing(0, 0) == 0


def test_sincos(lib: ctypes.CDLL) -> None:
    sine, cosine = ctypes.c_float(), ctypes.c_float()
    lib.mhfu_steer_sincos.argtypes = [ctypes.c_uint16, ctypes.c_void_p, ctypes.c_void_p]
    worst = 0.0
    for yaw in range(TURN):
        lib.mhfu_steer_sincos(yaw, ctypes.byref(sine), ctypes.byref(cosine))
        angle = yaw / TURN * math.tau
        worst = max(worst, abs(sine.value - math.sin(angle)), abs(cosine.value - math.cos(angle)))
    assert worst < 1e-6


def test_toward(lib: ctypes.CDLL) -> None:
    assert lib.mhfu_steer_toward(0x8000, 0x9000, 64) == 0x8040
    assert lib.mhfu_steer_toward(0x8000, 0x7000, 64) == 0x7FC0
    assert lib.mhfu_steer_toward(0x8000, 0x8030, 64) == 0x8030
    assert lib.mhfu_steer_toward(0xFFF0, 0x0100, 64) == 0x0030  # the short way, across 0
    assert lib.mhfu_steer_toward(0x0000, 0x8000, 64) == 0x0040  # a half turn goes positive


def test_share_sums_to_total(lib: ctypes.CDLL) -> None:
    for total, frames in ((0x4000, 41), (-0x2AAA, 7), (5, 30)):
        shares = [lib.mhfu_steer_share(total, frames, frame) for frame in range(frames)]
        assert sum(shares) == total
        assert max(shares) - min(shares) <= 1
    assert lib.mhfu_steer_share(0x4000, 41, 41) == 0
    assert lib.mhfu_steer_share(TURN, 41, 0) == 0


def test_ahead(lib: ctypes.CDLL) -> None:
    assert lib.mhfu_steer_ahead(0) == 0xC0000003
    assert lib.mhfu_steer_ahead(0x4000) == 0x3C0
    assert lib.mhfu_steer_ahead(0xF800) == 0xE0000001


def test_wall(lib: ctypes.CDLL) -> None:
    assert lib.mhfu_steer_wall(0x80000000, 1, 0) == STUCK  # the Tigrex charge's (0,6)
    assert lib.mhfu_steer_wall(0x00000001, 1, 0) == STUCK
    assert lib.mhfu_steer_wall(0x40000000, 0, 0) == WALL
    assert lib.mhfu_steer_wall(0x00000100, 1, 0) == GO  # beside, not ahead
    assert lib.mhfu_steer_wall(0x00000100, 0, 0x4000) == WALL


def entity(yaw: int, pos: tuple[float, float, float], sectors: int = 0, stuck: int = 0):
    entity_buffer = ctypes.create_string_buffer(0x800)
    struct.pack_into("<H", entity_buffer, addresses.ENTITY.YAW, yaw)
    struct.pack_into("<3f", entity_buffer, addresses.ENTITY.POSITION, *pos)
    struct.pack_into("<I", entity_buffer, addresses.ENTITY.WALL_SECTORS, sectors)
    entity_buffer[addresses.ENTITY.STUCK_WALL] = stuck
    return entity_buffer


def yaw_of(entity_buffer) -> int:
    return int(struct.unpack_from("<H", entity_buffer, addresses.ENTITY.YAW)[0])


def test_step_turns_toward_the_hunter(lib: ctypes.CDLL) -> None:
    entity_buffer = entity(0x0000, (0.0, 0.0, 0.0))
    hunter = Vec3(1000.0, 0.0, 0.0)  # bearing 0x4000
    params = Steer(turn=HUNTER, walls=1, rate=64)
    for frame in range(10):
        assert lib.mhfu_steer_step(entity_buffer, hunter, params, frame) == GO
    assert yaw_of(entity_buffer) == 640
    params.turn = AWAY
    assert lib.mhfu_steer_step(entity_buffer, hunter, params, 0) == GO
    assert yaw_of(entity_buffer) == 640 - 64


def test_step_fixed_turn(lib: ctypes.CDLL) -> None:
    entity_buffer = entity(0xF000, (0.0, 0.0, 0.0))
    params = Steer(turn=FIXED, total=0x2000, frames=30)
    for frame in range(30):
        assert lib.mhfu_steer_step(entity_buffer, Vec3(), params, frame) == GO
    assert yaw_of(entity_buffer) == 0x1000


def test_step_stops_at_a_wall_before_turning(lib: ctypes.CDLL) -> None:
    entity_buffer = entity(0x8000, (0.0, 0.0, 0.0), sectors=0x80000000, stuck=1)
    params = Steer(turn=FIXED, walls=1, total=0x1000, frames=4)
    assert lib.mhfu_steer_step(entity_buffer, Vec3(), params, 0) == STUCK
    assert yaw_of(entity_buffer) == 0x8000
    params.walls = 0
    assert lib.mhfu_steer_step(entity_buffer, Vec3(), params, 0) == GO
    assert yaw_of(entity_buffer) == 0x8400


def test_layout() -> None:
    layout = addresses.STEER_PARAMS
    assert ctypes.sizeof(Steer) == layout.size
    assert (Steer.dir.offset, Steer.win_from.offset, Steer.win_to.offset) == (
        layout.DIR,
        layout.WIN_FROM,
        layout.WIN_TO,
    )


def turned(lib: ctypes.CDLL, params: Steer, frames: int = 30) -> list[int]:
    """The YAW change of each clip frame 0..frames-1, the hunter 90 degrees to the left."""
    entity_buffer = entity(0x0000, (0.0, 0.0, 0.0))
    out = []
    for frame in range(frames):
        before = yaw_of(entity_buffer)
        assert lib.mhfu_steer_step(entity_buffer, Vec3(1000.0, 0.0, 0.0), params, frame) == GO
        out.append((yaw_of(entity_buffer) - before + TURN // 2) % TURN - TURN // 2)
    return out


@pytest.mark.parametrize("mode", [HUNTER, AWAY])
def test_window_edges(lib: ctypes.CDLL, mode: int) -> None:
    """Turns in [from, to) only: the frame before from and the frame at to do not."""
    step = 64 if mode == HUNTER else -64
    got = turned(lib, Steer(turn=mode, rate=64, win_from=10, win_to=20))
    assert got == [0] * 10 + [step] * 10 + [0] * 10


def test_no_window_is_the_whole_move(lib: ctypes.CDLL) -> None:
    assert turned(lib, Steer(turn=HUNTER, rate=64)) == [64] * 30


def test_a_window_needs_both_ends_to_be_open(lib: ctypes.CDLL) -> None:
    """Only 0, 0 means no window: from > 0 with to 0 is an empty one, as is from == to."""
    assert turned(lib, Steer(turn=HUNTER, rate=64, win_from=5)) == [0] * 30
    assert turned(lib, Steer(turn=HUNTER, rate=64, win_from=7, win_to=7)) == [0] * 30


def test_window_from_zero(lib: ctypes.CDLL) -> None:
    assert turned(lib, Steer(turn=HUNTER, rate=64, win_from=0, win_to=4)) == [64] * 4 + [0] * 26


def test_window_leaves_fixed_and_walls_alone(lib: ctypes.CDLL) -> None:
    entity_buffer = entity(0xF000, (0.0, 0.0, 0.0))
    params = Steer(turn=FIXED, total=0x2000, frames=30, win_from=40, win_to=50)
    for frame in range(30):
        assert lib.mhfu_steer_step(entity_buffer, Vec3(), params, frame) == GO
    assert yaw_of(entity_buffer) == 0x1000
    wall = entity(0x8000, (0.0, 0.0, 0.0), sectors=0x80000000, stuck=1)
    params = Steer(turn=HUNTER, walls=1, rate=64, win_from=40, win_to=50)
    assert lib.mhfu_steer_step(wall, Vec3(1000.0, 0.0, 0.0), params, 0) == STUCK
