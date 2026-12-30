# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a port's own projectile kinds fly and end (src/projectile.cpp), on the host."""

import ctypes
import math
import struct
from collections.abc import Callable
from typing import Any

import pytest
from mhfu import addresses

NODE, OWN = addresses.PROJECTILE_NODE, addresses.OWN_PROJECTILE
KIND, PLAIN, LOOK, IMPACT = addresses.OWN_PROJECTILE_KIND, 17, 34, 41
PLACE, PARTS = 3, addresses.OWN_PROJECTILE_PARTS
MESH, SPLASH_MESH, FRAMES, LIFE, SWINGING = 3, 5, 10, 56, 30
FUSE, HITS = 20, 25
OWNER = 0x09000000  # noaddr
SPLASHES, SWINGS = OWN.SPLASHES.count or 0, OWN.SWINGS.count or 0
SWING = 1 + SPLASHES
"""The part of the first swing or pattern."""
CLIP = 0x1111
TINT = (10, 20, 30)
HERE = (7.0, 8.0, 9.0)
"""Where the game draws the projectile."""
RECORD = bytes(range(1, 0x19))
OWN_MODEL, SHARED_MODEL = (0x100, 0x200), (0x300, 0x400)
"""Each a model and its textures."""
TRAIL_ALPHA, TRAIL_MESH, EVERY, TRAIL_LIFE, BLEND = 200, 9, 5, 12, 2
PATTERNS = (((66, 0x4000, 400), (106, 0, 300), (107, 0x8000, 200)), ((80, 0, 100),))
"""Frame, angle, distance."""


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib(
        "modules/monster-ai/src/projectile.cpp",
        "src/core/steer.cpp",
        "modules/monster-ai/tests/projectile_host.cpp",
    )
    u32, pointer, real = ctypes.c_uint32, ctypes.c_void_p, ctypes.c_float
    lib.mhfu_projectile_own.argtypes = [pointer, u32]
    lib.mhfu_projectile_draw.argtypes = [pointer, pointer, pointer, u32, u32, u32, u32]
    lib.mhfu_projectile_draw.restype = ctypes.c_uint64
    lib.host_reset.argtypes = [pointer, *[real] * 5]
    lib.host_call.restype = u32
    lib.host_place.restype = real
    lib.host_draw.restype = pointer
    lib.host_clip.argtypes = [u32, real]
    for name in ("init", "spin", "motion", "land", "impact"):
        case = getattr(lib, f"mhfu_projectile_{name}")
        case.argtypes, case.restype = [pointer, u32][: 1 + (name == "impact")], u32
    return lib


class Flying:
    """One projectile of an own kind in the fake game."""

    def __init__(self, lib: ctypes.CDLL, part: int = 0, yaw: int = 0, **fields: Any) -> None:
        said = {
            "life": 0,
            "height": 0.0,
            "hover": 0.0,
            "splashes": 2,
            "fuse": 0,
            "warns": True,
            **fields,
        }
        self.lib = lib
        records = bytearray(OWN.step * addresses.OWN_PROJECTILES + 64)
        at = OWN.step * PLACE
        fuse = int(said["fuse"])
        struct.pack_into("<4B", records, at, LOOK, IMPACT, fuse, int(said.get("turns", 0)))
        frames = (fuse if said["warns"] else 0) if fuse else SWINGING
        numbers = (int(said["life"]), HITS if fuse else 0, MESH, frames)
        struct.pack_into("<4H", records, at + OWN.LIFE, *numbers)
        struct.pack_into(
            "<5f", records, at + OWN.SPEED, 90.0, -2.0, 0.0, *said.get("offset", (0.0, 0.0))
        )
        struct.pack_into(f"<{SWINGS}f", records, at + OWN.SWINGS, *range(10, 10 + SWINGS))
        struct.pack_into(
            "<4H", records, at + OWN.PATTERNS, *(OWN.step + 28 * index for index in (0, 1)), 0, 0
        )
        struct.pack_into("<2f", records, at + OWN.HEIGHT, said["height"], said["hover"])
        for index in range(int(said["splashes"])):
            splash = at + OWN.SPLASHES + index * int(addresses.PROJECTILE_SPLASH.size or 0)
            struct.pack_into(
                "<3B B 3H", records, splash, *TINT, FRAMES, SPLASH_MESH + index, 0x100, 0x300
            )
        if "trail" in said:
            shows = (TRAIL_MESH, 0x80, 0x180, EVERY, TRAIL_LIFE, BLEND, *said["trail"])
            struct.pack_into("<4B3H6B", records, at + OWN.TRAIL, *TINT, TRAIL_ALPHA, *shows)
        struct.pack_into("<3B", records, at + OWN.TINT, *TINT)
        records[at + OWN.RECORD : at + OWN.VOLUME] = RECORD
        for index, strikes in enumerate(PATTERNS):
            rows = [word for strike in (*strikes, (0xFFFF, 0, 0)) for word in strike]
            struct.pack_into(f"<{len(rows)}H", records, at + OWN.step + 28 * index, *rows)
        self.records = ctypes.create_string_buffer(bytes(records))
        self.volumes = ctypes.addressof(self.records) + at + OWN.VOLUME
        self.node = ctypes.create_string_buffer(0x250)
        self.put(NODE.KIND, "B", KIND)
        self.put(NODE.VARIANT, "B", PARTS * PLACE + part)
        self.put(NODE.OWNER, "I", OWNER)
        self.put(NODE.ALIVE, "B", 2)
        self.put(NODE.YAW, "I", yaw)
        self.put(NODE.VELOCITY, "3f", 0.0, 0.6, 0.8)
        self.floor(-1e6)
        lib.mhfu_projectile_own(self.records, KIND)

    def floor(self, height: float) -> None:
        self.lib.host_reset(self.node, height, 100.0, 200.0, 300.0, 2.0)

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
        job = struct.pack("<I12x3f", step, *HERE)
        at, color = ctypes.create_string_buffer(job), ctypes.c_uint32(0x12345678)
        out = self.lib.mhfu_projectile_draw(
            self.node, at, ctypes.byref(color), *OWN_MODEL, *SHARED_MODEL
        )
        alpha = None if color.value == 0x12345678 else color.value >> 24
        assert alpha is None or color.value.to_bytes(4, "little")[:3] == bytes(TINT)
        return out >> 32, out & 0xFFFFFFFF, struct.unpack_from("<I", at.raw)[0], alpha

    def trail(self) -> list[tuple[Any, ...]]:
        """What the last draw left behind: model, textures, color, blend, mesh and the matrix."""
        return [
            struct.unpack("<5I16f", ctypes.string_at(self.lib.host_draw(index), 84))
            for index in range(self.lib.host_draws())
        ]

    def calls(self) -> list[tuple[int, ...]]:
        return [
            tuple(self.lib.host_call(index, field) for field in range(4))
            for index in range(self.lib.host_calls())
        ]


def case(table: int, kind: int) -> int:
    return int(table) + 4 * kind


CHILD = int(addresses.PROJECTILE_CHILD)
MOVES = case(addresses.PROJECTILE_MOTION_CASES, PLAIN)


def test_a_plain_one_leaves_as_its_record_says(lib):
    ball = Flying(lib, offset=(10.0, 40.0))
    ball.put(NODE.POSITION, "3f", 1.0, 2.0, 3.0)
    assert [ball.move(clock) for clock in (1, 2, 500)] == [MOVES] * 3
    assert ball.place() == (41.0, 12.0, 3.0) and ball.calls() == []  # 10 up, 40 ahead of the bone
    velocity = struct.unpack_from("<3f", ball.node, int(NODE.VELOCITY))
    assert velocity == pytest.approx((0.0, 54.0, 72.0))
    assert ball.get(NODE.GRAVITY, "f") == -2.0
    assert ball.node.raw[NODE.RECORD : NODE.VOLUMES] == RECORD
    assert ball.get(NODE.VOLUMES, "I") == ball.volumes & 0xFFFFFFFF
    lands = case(addresses.PROJECTILE_LAND_CASES, PLAIN)
    assert lib.mhfu_projectile_land(ball.node) == lands


def test_its_parts_are_those_of_what_it_is_drawn_as(lib):
    ball = Flying(lib)
    assert lib.mhfu_projectile_init(ball.node) == case(addresses.PROJECTILE_INIT_CASES, LOOK)
    assert lib.mhfu_projectile_spin(ball.node) == case(addresses.PROJECTILE_SPIN_CASES, LOOK)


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
    orb = Flying(lib, part=SWING + index)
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
    orb = Flying(lib, part=SWING, yaw=0x4000)
    orb.move(2)
    side, _, ahead = orb.place()
    assert side == pytest.approx(0, abs=0.1) and ahead < -9


@pytest.mark.parametrize(
    ("before", "height", "after"),
    [(530.0, 500.0, 500.0), (220.0, 150.0, 220.0), (220.0, -40.0, 220.0), (100.0, 170.0, 170.0)],
)
def test_a_hover_holds_it_over_the_floor(lib, before, height, after):
    """It lands only where the floor rises over the place it had before."""
    orb = Flying(lib, part=SWING, hover=120.0)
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
    assert orb.draw(LIFE - 13) == (MESH, kinds, 0, None)
    alphas = [orb.draw(clock)[3] for clock in range(LIFE - 12, LIFE + 1)]
    assert alphas[0] == 255 and alphas[-1] == 0 and alphas == sorted(alphas, reverse=True)
    assert orb.move(LIFE) == MOVES and orb.get(NODE.STATE, "I") == 0
    assert orb.move(LIFE + 1) == addresses.PROJECTILE_MOTION_END
    assert orb.get(NODE.ALIVE, "B") == 0
    assert orb.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS


def test_no_shadow_is_drawn(lib):
    ball = Flying(lib)
    assert [ball.draw(3, step)[2] for step in (0, 1, 2)] == [0, 2, 2]


def fly(ball: Flying, until: int) -> list[tuple[Any, ...]]:
    """Its trail once it has been there `until` frames, a unit up the x axis each."""
    for clock in range(1, until + 1):
        ball.put(NODE.POSITION, "3f", float(clock), 0.0, 0.0)
        ball.put(NODE.CLOCK, "h", clock)
        ball.lib.mhfu_projectile_motion(ball.node)
    ball.draw(until)
    return ball.trail()


def test_a_trail_stays_where_it_was_left(lib):
    parts = fly(Flying(lib, trail=(0, 0, 1)), 22)  # left at 1, 6, 11, 16 and 21, there for 12
    assert [part[5 + 12] for part in parts] == [21.0, 16.0, 11.0]
    assert {part[0:2] + part[3:5] for part in parts} == {(*OWN_MODEL, BLEND, TRAIL_MESH)}
    ages = (1, 6, 11)
    sizes = [math.hypot(*part[5:8]) for part in parts]
    assert sizes == pytest.approx(
        [(0x80 + int(0x100 * age / 12)) / 0x100 for age in ages], abs=0.01
    )
    assert [part[2] >> 24 for part in parts] == [200, 200, 200 * 2 // 12]
    assert all(part[2].to_bytes(4, "little")[:3] == bytes(TINT) for part in parts)


def test_a_trail_hides_nothing(lib):
    fly(Flying(lib, trail=(0, 0, 1)), 22)
    said = [lib.host_command(index) & 0xFFFFFFFF for index in range(lib.host_commands())]
    assert said == [0xE7000001, 0, 0, 0, 0xE7000000]  # noaddr: the depth's mask, the meshes


def test_a_trail_faces_the_camera_and_turns(lib):
    first, second, _ = fly(Flying(lib, trail=(0, 0, 1)), 22)
    for part in (first, second):
        side, above, ahead = part[5:8], part[9:12], part[13:16]
        assert ahead[1:] == (0, 0) and ahead[0] > 0 and side[0] == above[0] == 0
        assert sum(one * other for one, other in zip(side, above, strict=True)) == pytest.approx(
            0, abs=1e-5
        )
        assert (part[8], part[12], part[16], part[20]) == (0, 0, 0, 1)
    ways = [math.atan2(part[6], part[7]) for part in (first, second)]
    assert abs(ways[0] - ways[1]) > 0.1


def test_a_trail_may_ride_and_be_the_games(lib):
    ball = Flying(lib, trail=(1, 1, 1))
    assert [part[17:20] for part in fly(ball, 22)] == [HERE] * 3
    ball.draw(22)
    assert {part[0:2] for part in ball.trail()} == {SHARED_MODEL}


def test_a_trail_may_point_the_way_it_flies(lib):
    ball = Flying(lib, trail=(0, 1, 0))
    ball.put(NODE.YAW, "I", 0x4000)  # along x
    for part in fly(ball, 22):
        size, side, above = math.hypot(*part[13:16]), part[5:8], part[9:12]
        assert part[13:16] == pytest.approx((size, 0, 0), abs=1e-5)
        assert side[0] == above[0] == pytest.approx(0, abs=1e-5)


def test_a_trail_is_gone_before_its_projectile(lib):
    ball = Flying(lib, trail=(0, 0, 1), life=LIFE)
    left = [len(fly(ball, clock)) for clock in range(LIFE - 15, LIFE + 1)]
    assert left[0] == 3 and left[-4:] == [0] * 4 and left == sorted(left, reverse=True)


@pytest.mark.parametrize(
    ("part", "step", "said"),
    [(1, 0, {}), (0, 1, {}), (0, 0, {"fuse": FUSE}), (SWING, 0, {"fuse": FUSE})],
)
def test_only_what_flies_has_a_trail(lib, part, step, said):
    other = Flying(lib, part=part, trail=(0, 0, 1), **said)
    other.draw(3, step)
    assert other.trail() == []


def test_an_impact_leaves_its_splashes(lib):
    ball = Flying(lib)
    goes_on = lib.mhfu_projectile_impact(ball.node, 0x1234)
    assert ball.calls() == [(CHILD, PARTS * PLACE + part, KIND, 0x1234) for part in (1, 2)]
    assert goes_on == case(addresses.PROJECTILE_IMPACT_CASES, IMPACT)
    assert ball.get(NODE.KIND, "B") == IMPACT


@pytest.mark.parametrize("index", range(2))
def test_a_splash_grows_fades_and_hits_nobody(lib, index):
    splash = Flying(lib, part=1 + index, life=LIFE, height=350.0, hover=120.0)
    sizes = []
    for clock in range(1, FRAMES):
        assert splash.move(clock) == addresses.PROJECTILE_MOTION_END
        sizes.append(splash.get(NODE.SCALE, "f"))
    assert sizes == pytest.approx([1 + 2 * clock / FRAMES for clock in range(1, FRAMES)])
    assert splash.get(NODE.ALIVE, "B") == 0 and splash.place() == (0.0, 0.0, 0.0)
    assert lib.mhfu_projectile_land(splash.node) == addresses.PROJECTILE_LAND_END
    mesh, _, _, alpha = splash.draw(1)
    assert mesh == SPLASH_MESH + index and alpha
    assert splash.draw(0)[3] == 0  # not sized yet
    splash.move(FRAMES)
    assert splash.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS


def test_a_strike_warns_goes_off_and_hits(lib):
    strike = Flying(lib, fuse=FUSE, life=30)
    strike.floor(150.0)
    strike.put(NODE.POSITION, "3f", 1.0, 200.0, 3.0)
    alive, shown = [], []
    for clock in range(1, 31):
        assert strike.move(clock) == addresses.PROJECTILE_MOTION_END
        alive.append(strike.get(NODE.ALIVE, "B"))
        shown.append(strike.draw(clock)[3])
        assert len(strike.calls()) == (0 if clock < FUSE else 2)
    assert alive == [0] * (HITS - 1) + [2] * (31 - HITS)
    assert strike.place() == (1.0, 150.0, 3.0)
    assert lib.mhfu_projectile_land(strike.node) == addresses.PROJECTILE_LAND_END
    assert shown[0] == 255 and shown[FUSE - 2] and not any(shown[FUSE - 1 :])
    strike.move(31)
    assert strike.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS


def test_a_strike_without_a_warning_is_never_seen(lib):
    strike = Flying(lib, fuse=FUSE, warns=False)
    assert not any(strike.draw(clock)[3] for clock in range(HITS))


def test_a_strike_that_hits_shows_nothing_more(lib):
    strike = Flying(lib, fuse=FUSE)
    lib.mhfu_projectile_impact(strike.node, 0)
    assert strike.calls() == []


@pytest.mark.parametrize(
    ("turns", "ways"), [(0, [(400, 0), (0, 300), (0, -200)]), (1, [(0, -400), (300, 0), (-200, 0)])]
)
def test_a_pattern_strikes_as_the_clip_goes(lib, turns, ways):
    pattern = Flying(lib, part=SWING, yaw=0x4000, fuse=FUSE, turns=turns)
    seen = []
    for clock, cursor in enumerate((60.0, 65.9, 66.0, 90.0, 108.0), 1):
        lib.host_clip(CLIP, cursor)
        assert pattern.move(clock) == addresses.PROJECTILE_MOTION_END
        assert pattern.get(NODE.ALIVE, "B") == 0 and pattern.draw(clock)[3] == 0
        seen.append(len(pattern.calls()))
    assert seen == [0, 0, 1, 1, 3]
    assert {(call[0], call[1]) for call in pattern.calls()} == {(CHILD, PARTS * PLACE)}
    places = [tuple(lib.host_place(index, axis) for axis in range(3)) for index in range(3)]
    wanted = [(100 + side, 200, 300 + ahead) for side, ahead in ways]
    assert places == [pytest.approx(each, abs=0.1) for each in wanted]
    assert pattern.get(NODE.STATE, "I") == 0
    pattern.move(6)
    assert pattern.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS


def test_a_pattern_stops_with_the_clip(lib):
    pattern = Flying(lib, part=SWING + 1, fuse=FUSE)
    lib.host_clip(CLIP, 60.0)
    pattern.move(1)
    lib.host_clip(CLIP + 1, 90.0)
    pattern.move(2)
    assert pattern.calls() == [] and pattern.get(NODE.STATE, "I") == addresses.PROJECTILE_ENDS
