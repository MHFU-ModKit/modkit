# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a port's own projectile kinds fly and end (src/projectile.cpp), on the host."""

import ctypes
import math
import struct
from collections.abc import Callable

import pytest
from mhfu import addresses

NODE, OWN = addresses.PROJECTILE_NODE, addresses.OWN_PROJECTILE
KIND, OTHER, PLAIN, LOOK, IMPACT = 14, 29, 17, 34, 41
MESH, FRAMES, LIFE, SWINGING = 5, 10, 56, 30
OWNER = 0x09000000  # noaddr
SPLASHES, SWINGS = OWN.SPLASHES.count or 0, OWN.SWINGS.count or 0
SWING = 1 + SPLASHES
"""The variant of the first swing."""


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib(
        "modules/monster-ai/src/projectile.cpp",
        "src/core/steer.cpp",
        "modules/monster-ai/tests/projectile_host.cpp",
    )
    u32, pointer, real = ctypes.c_uint32, ctypes.c_void_p, ctypes.c_float
    lib.mhfu_projectile_own.argtypes = [pointer, u32]
    lib.mhfu_projectile_motion.argtypes = lib.mhfu_projectile_land.argtypes = [pointer]
    lib.mhfu_projectile_impact.argtypes = [pointer, u32]
    lib.mhfu_projectile_draw.argtypes = [pointer, pointer, pointer]
    lib.mhfu_projectile_draw.restype = ctypes.c_uint64
    lib.host_reset.argtypes = [real] * 5
    lib.host_call.restype = u32
    for name in ("motion", "land", "impact"):
        getattr(lib, f"mhfu_projectile_{name}").restype = u32
    return lib


class Flying:
    """One projectile of an own kind in the fake game."""

    def __init__(self, lib: ctypes.CDLL, variant: int = 0, yaw: int = 0, **fields: float) -> None:
        said = {"life": 0, "height": 0.0, "hover": 0.0, "splashes": 2, **fields}
        self.lib = lib
        records = bytearray(int(OWN.size or 0) * addresses.OWN_PROJECTILES)
        records[OWN.KIND] = OTHER
        at = int(OWN.size or 0)
        struct.pack_into("<3B", records, at, KIND, LOOK, IMPACT)
        struct.pack_into("<2H", records, at + OWN.LIFE, said["life"], SWINGING)
        struct.pack_into(f"<{SWINGS}f", records, at + OWN.SWINGS, *range(10, 10 + SWINGS))
        struct.pack_into("<2f", records, at + OWN.HEIGHT, said["height"], said["hover"])
        for index in range(int(said["splashes"])):
            splash = at + OWN.SPLASHES + index * int(addresses.PROJECTILE_SPLASH.size or 0)
            struct.pack_into("<2H2f", records, splash, MESH + index, FRAMES, 1.0, 3.0)
        self.records = ctypes.create_string_buffer(bytes(records))
        self.node = ctypes.create_string_buffer(0x250)
        self.put(NODE.KIND, "B", KIND)
        self.put(NODE.VARIANT, "B", variant)
        self.put(NODE.OWNER, "I", OWNER)
        self.put(NODE.ALIVE, "B", 1)
        self.put(NODE.YAW, "I", yaw)
        self.floor(-1e6)
        lib.mhfu_projectile_own(self.records, KIND)

    def floor(self, height: float) -> None:
        self.lib.host_reset(height, 100.0, 200.0, 300.0, 2.0)

    def put(self, offset: int, form: str, *values: float) -> None:
        struct.pack_into("<" + form, self.node, int(offset), *values)

    def get(self, offset: int, form: str) -> float:
        return float(struct.unpack_from("<" + form, self.node, int(offset))[0])

    def place(self) -> tuple[float, ...]:
        return struct.unpack_from("<3f", self.node, int(NODE.POSITION))

    def move(self, clock: int) -> int:
        self.put(NODE.CLOCK, "h", clock)
        return int(self.lib.mhfu_projectile_motion(self.node))

    def draw(self, clock: int, step: int = 0) -> tuple[int, int, int, int | None]:
        """The mesh, where it goes on, the step after and the alpha, if it set one."""
        self.put(NODE.CLOCK, "h", clock)
        at, color = ctypes.c_uint32(step), ctypes.c_uint32(0x12345678)
        out = self.lib.mhfu_projectile_draw(self.node, ctypes.byref(at), ctypes.byref(color))
        alpha = None if color.value == 0x12345678 else color.value >> 24
        return out >> 32, out & 0xFFFFFFFF, at.value, alpha

    def calls(self) -> list[tuple[int, ...]]:
        return [
            tuple(self.lib.host_call(index, field) for field in range(4))
            for index in range(self.lib.host_calls())
        ]


def case(table: int, kind: int) -> int:
    return int(table) + 4 * kind


MOVES = case(addresses.PROJECTILE_MOTION_CASES, PLAIN)


def test_one_without_settings_flies_as_the_plain_kind(lib):
    ball = Flying(lib)
    ball.put(NODE.POSITION, "3f", 1.0, 2.0, 3.0)
    assert [ball.move(clock) for clock in (1, 2, 500)] == [MOVES] * 3
    assert ball.place() == (1.0, 2.0, 3.0) and ball.calls() == []
    lands = case(addresses.PROJECTILE_LAND_CASES, PLAIN)
    assert lib.mhfu_projectile_land(ball.node) == lands


def test_a_height_starts_it_over_the_monster(lib):
    orb = Flying(lib, height=350.0)
    orb.move(1)
    assert orb.place() == (100.0, 900.0, 300.0)
    assert orb.get(NODE.BEFORE + 4, "f") == 900.0
    orb.put(NODE.POSITION, "3f", 0.0, 0.0, 0.0)
    orb.move(2)
    assert orb.place() == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("index", range(SWINGS))
def test_a_swing_goes_out_and_back(lib, index):
    orb = Flying(lib, variant=SWING + index)
    sides = []
    for clock in range(1, 60):
        orb.move(clock)
        sides.append(orb.place()[0])
    most = 10 + index
    out = most / (2 * math.sin(math.pi / (2 * SWINGING)))
    assert sides[0] == 0
    assert max(sides) == pytest.approx(out, rel=0.01)
    assert sides.index(max(sides)) in range(SWINGING // 2, SWINGING // 2 + 2)
    assert sides[SWINGING] == pytest.approx(0, abs=0.01 * out)
    # it leaves with the swing's last step
    assert sides[-1] - sides[-2] == pytest.approx(sides[SWINGING] - sides[SWINGING - 1], rel=0.05)


def test_a_swing_goes_with_the_yaw(lib):
    orb = Flying(lib, variant=SWING, yaw=0x4000)
    orb.move(2)
    side, _, ahead = orb.place()
    assert side == pytest.approx(0, abs=0.1) and ahead < -9


def test_a_swings_record_is_the_kinds_own(lib):
    orb = Flying(lib, variant=SWING + 1)
    orb.put(NODE.SET_INDEX, "B", 22)
    orb.move(1)
    ((called, *_),) = orb.calls()
    assert called == addresses.PROJECTILE_PICK_RECORD
    assert orb.get(NODE.VARIANT, "B") == SWING + 1 and orb.get(NODE.ALIVE, "B") == 1
    assert orb.get(NODE.VOLUMES, "I") == case(addresses.PROJECTILE_SETS, 22)
    orb.move(2)
    assert len(orb.calls()) == 1


@pytest.mark.parametrize(
    ("before", "height", "after"),
    [(530.0, 500.0, 500.0), (220.0, 150.0, 220.0), (220.0, -40.0, 220.0), (100.0, 170.0, 170.0)],
)
def test_a_hover_holds_it_over_the_floor(lib, before, height, after):
    """It lands only where the floor rises over the place it had before."""
    orb = Flying(lib, variant=SWING, hover=120.0)
    orb.floor(100.0)
    orb.put(NODE.BEFORE, "3f", 0.0, before, 0.0)
    orb.put(NODE.POSITION, "3f", 0.0, height, 0.0)
    goes_on = lib.mhfu_projectile_land(orb.node)
    assert orb.place()[1] == after
    lands = case(addresses.PROJECTILE_LAND_CASES, PLAIN)
    assert goes_on == (addresses.PROJECTILE_LAND_END if before > 100 else lands)


def test_a_life_ends_it_faded(lib):
    orb = Flying(lib, life=LIFE)
    kinds = case(addresses.PROJECTILE_DRAW_CASES, LOOK)
    assert orb.draw(LIFE - 13) == (KIND, kinds, 0, None)
    alphas = [orb.draw(clock)[3] for clock in range(LIFE - 12, LIFE + 1)]
    assert alphas[0] == 252 and alphas[-1] == 0 and alphas == sorted(alphas, reverse=True)
    assert orb.move(LIFE) == MOVES and orb.get(NODE.STATE, "I") == 0
    assert orb.move(LIFE + 1) == addresses.PROJECTILE_MOTION_END
    assert orb.get(NODE.ALIVE, "B") == 0
    assert orb.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS


def test_no_shadow_is_drawn(lib):
    ball = Flying(lib)
    assert [ball.draw(3, step)[2] for step in (0, 1, 2)] == [0, 2, 2]


def test_an_impact_leaves_its_splashes(lib):
    ball = Flying(lib)
    goes_on = lib.mhfu_projectile_impact(ball.node, 0x1234)
    child = addresses.PROJECTILE_CHILD
    assert ball.calls() == [(child, 1, KIND, 0x1234), (child, 2, KIND, 0x1234)]
    assert goes_on == case(addresses.PROJECTILE_IMPACT_CASES, IMPACT)
    assert ball.get(NODE.KIND, "B") == IMPACT


@pytest.mark.parametrize("index", range(2))
def test_a_splash_grows_fades_and_hits_nobody(lib, index):
    splash = Flying(lib, variant=1 + index, life=LIFE, height=350.0, hover=120.0)
    sizes = []
    for clock in range(1, FRAMES):
        assert splash.move(clock) == addresses.PROJECTILE_MOTION_END
        sizes.append(splash.get(NODE.SCALE, "f"))
    assert sizes == pytest.approx([1 + 2 * clock / FRAMES for clock in range(1, FRAMES)])
    assert splash.get(NODE.ALIVE, "B") == 0 and splash.place() == (0.0, 0.0, 0.0)
    assert lib.mhfu_projectile_land(splash.node) == addresses.PROJECTILE_LAND_END
    mesh, _, _, alpha = splash.draw(1)
    assert mesh == MESH + index and alpha
    assert splash.draw(0)[3] == 0  # not sized yet
    splash.move(FRAMES)
    assert splash.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS
