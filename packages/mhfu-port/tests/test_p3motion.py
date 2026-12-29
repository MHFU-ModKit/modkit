# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from dataclasses import replace

import pytest
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu.steering import LungePath
from mhfu_port import p3motion
from mhfu_port.p3motion import (
    ACCELERATION,
    VELOCITY,
    Curve,
    Motion,
    Spread,
    X,
    Y,
    Z,
)

BASE = 0x0010_0000
KEYS = BASE + 0x100
UNKNOWN = (None,) * len(p3motion.ARGS)


def float_bits(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0]


def image(*curves: list[tuple[float, int, float, float]]) -> Image:
    """Curves back to back, each a header and its keys: the first at BASE."""
    blob = bytearray(0x400)
    header_offset, table = 0, 0x100
    for keys in curves:
        struct.pack_into("<HhI", blob, header_offset, len(keys), 0, BASE + table)
        for key in keys:
            struct.pack_into("<fiff", blob, table, *key)
            table += 16
        header_offset += 8
    return Image(bytes(blob), BASE)


def test_a_curve_is_exact_on_its_keys_and_held_outside_them():
    curve = Curve.read(image([(5.0, 10, 0.0, 0.0), (9.0, 20, 0.0, 0.0), (1.0, 40, 0.0, 0.0)]), BASE)
    assert [curve.value(sample_time) for sample_time in (0, 10, 20, 40)] == [5.0, 5.0, 9.0, 1.0]
    assert curve.value(-3) == 5.0 and curve.value(99) == 1.0


def test_a_curve_between_keys_is_the_hermite_spline():
    flat = Curve.read(image([(0.0, 0, 0.0, 0.0), (8.0, 8, 0.0, 0.0)]), BASE)
    assert flat.value(4) == pytest.approx(4.0)
    assert flat.value(2) == pytest.approx(8 * (3 * 0.25**2 - 2 * 0.25**3))  # smoothstep
    line = Curve.read(image([(0.0, 0, 1.0, 1.0), (8.0, 8, 1.0, 1.0)]), BASE)
    assert [line.value(sample_time) for sample_time in (1, 2.5, 7)] == pytest.approx(
        [1.0, 2.5, 7.0]
    )
    swing = Curve.read(image([(0.0, 0, 0.0, 2.0), (0.0, 4, -2.0, 0.0)]), BASE)
    assert (
        swing.value(2) == pytest.approx(2.0) and swing.value(1) > 0 and swing.value(3) > 0
    )  # an arch


def test_a_curve_changes_over_the_last_step():
    curve = Curve.read(image([(0.0, 0, 1.0, 1.0), (100.0, 100, 1.0, 1.0)]), BASE)
    assert curve.delta(10, 2) == pytest.approx(2.0)
    assert curve.delta(1, 2) == pytest.approx(1.0)  # from the start at the earliest
    assert curve.delta(0, 2) == 0.0


def test_a_curve_that_claims_too_many_keys_is_refused():
    blob = bytearray(0x400)
    struct.pack_into("<HhI", blob, 0, p3motion.MAX_KEYS + 1, 0, KEYS)
    with pytest.raises(ValueError, match="claims"):
        Curve.read(Image(bytes(blob), BASE), BASE)


def motion() -> Motion:
    return Motion(Image(bytes(8), BASE))


def read_cell(kinematics: Motion, off: int) -> float:
    return kinematics.cells[off]


def test_the_clip_speed_cell_starts_at_one():
    assert read_cell(motion(), p3motion.SPEED) == 1.0


def test_velocity_moves_and_then_accelerates():
    kinematics = motion()
    kinematics.cells.update({VELOCITY + 4: 10.0, ACCELERATION + 4: -3.0})
    kinematics.call(p3motion.VEL_ACC, UNKNOWN)
    assert (read_cell(kinematics, Y), read_cell(kinematics, VELOCITY + 4)) == (10.0, 7.0)
    kinematics.call(p3motion.VEL_ACC, UNKNOWN)
    assert (read_cell(kinematics, Y), read_cell(kinematics, VELOCITY + 4)) == (17.0, 4.0)
    kinematics.call(p3motion.VEL_APPLY, UNKNOWN)
    assert read_cell(kinematics, Y) == 21.0


def test_a_velocity_in_world_axes_accelerates_too():
    kinematics = motion()
    kinematics.words[p3motion.YAW] = 0x4000
    kinematics.cells.update({VELOCITY + 8: 10.0, ACCELERATION + 8: -3.0})
    kinematics.call(p3motion.VEL_WORLD_ACC, UNKNOWN)
    assert (read_cell(kinematics, Z), read_cell(kinematics, VELOCITY + 8)) == (10.0, 7.0)


def test_the_height_a_species_hovers_at():
    assert Motion(None, hover=250.0).call(p3motion.HOVER, UNKNOWN) == 250.0


def test_the_yaw_turns_a_move_toward_its_left():
    kinematics = motion()
    kinematics.cells[VELOCITY + 8] = 100.0  # forward
    kinematics.words[p3motion.YAW] = 0x4000  # a quarter turn the way YAW grows: toward +x
    kinematics.call(p3motion.VEL_APPLY, UNKNOWN)
    assert (read_cell(kinematics, X), read_cell(kinematics, Z)) == pytest.approx((100.0, 0.0))
    kinematics.call(p3motion.VEL_WORLD, ())  # unturned
    assert (read_cell(kinematics, X), read_cell(kinematics, Z)) == pytest.approx((100.0, 100.0))


def test_a_velocity_goes_by_the_yaw_it_is_given():
    """A kept yaw, not the one the monster has turned to since."""
    kinematics = motion()
    kinematics.cells[VELOCITY + 8] = 100.0
    kinematics.words[p3motion.YAW] = 0x4000
    kinematics.call(p3motion.VEL_APPLY, (*UNKNOWN[:-1], 0))
    assert (read_cell(kinematics, X), read_cell(kinematics, Z)) == (0.0, 100.0)
    assert kinematics.kept


@pytest.mark.parametrize(
    ("speed", "yaw", "faced"),
    [((0.0, 5.0), 0, True), ((5.0, 0.0), 0x4000, True), ((5.0, 0.0), 0, False)],
)
def test_a_velocity_in_world_axes_goes_the_way_it_points(speed, yaw, faced):
    kinematics = motion()
    kinematics.words[p3motion.YAW] = yaw
    kinematics.cells[VELOCITY], kinematics.cells[VELOCITY + 8] = speed
    kinematics.call(p3motion.VEL_WORLD, UNKNOWN)
    assert (read_cell(kinematics, X), read_cell(kinematics, Z)) == speed
    assert (kinematics.faced is not None, kinematics.kept) == (faced, not faced)


@pytest.mark.parametrize(
    ("cursor", "value"), [(0.0, 2.0), (4.0, 2.0), (6.0, 6.0), (8.0, 10.0), (30.0, 10.0)]
)
def test_a_speed_curve_is_straight_between_its_points_and_held_outside(cursor, value):
    blob = struct.pack("<6f", 4.0, 2.0, 8.0, 10.0, -1.0, 0.0)
    kinematics = Motion(Image(blob, BASE))
    kinematics.begin(cursor, 70.0)
    speed = kinematics.call(p3motion.CURVE_SPEED, (BASE, *UNKNOWN[1:]))
    assert speed == pytest.approx(value * kinematics.step)


def test_a_handler_turns_its_velocity_into_world_axes():
    kinematics = motion()
    kinematics.cells[VELOCITY + 8] = 5.0
    kinematics.words[p3motion.YAW] = 0x8000
    kinematics.call(p3motion.ROT_Y, UNKNOWN)
    assert (read_cell(kinematics, VELOCITY), read_cell(kinematics, VELOCITY + 8)) == pytest.approx(
        (0.0, -5.0)
    )


def test_a_lift_is_the_next_steps_height():
    kinematics = motion()
    kinematics.begin(0.0, 70.0)
    kinematics.call(p3motion.VEL_APPLY, UNKNOWN)
    kinematics.call(p3motion.LIFT, (None,) * 4 + (float_bits(25.0),))
    assert read_cell(kinematics, Y) == 25.0 and kinematics.before_hand_over().y == 0.0
    kinematics.begin(2.0, 70.0)
    assert kinematics.before_hand_over().y == 25.0


def test_a_lift_and_the_clips_travel_go_by_the_size():
    kinematics = replace(motion(), size=1.5)
    kinematics.begin(0.0, 70.0)
    kinematics.call(p3motion.LIFT, (None,) * 4 + (float_bits(20.0),))
    kinematics.carry(0.0, 10.0)
    assert (read_cell(kinematics, Y), read_cell(kinematics, Z)) == (30.0, 15.0)
    sizes = [kinematics.call(target, UNKNOWN) for target in (p3motion.SIZE, p3motion.SCALE)]
    assert sizes == [1.5, 1.0]


def test_zeroing_clears_velocity_and_acceleration():
    kinematics = motion()
    kinematics.cells.update({VELOCITY: 1.0, ACCELERATION + 8: 2.0})
    kinematics.call(p3motion.VEL_ZERO, ())
    assert (read_cell(kinematics, VELOCITY), read_cell(kinematics, ACCELERATION + 8)) == (0.0, 2.0)
    kinematics.call(p3motion.VEL_ACC_ZERO, ())
    assert read_cell(kinematics, ACCELERATION + 8) == 0.0


def spread_args(total: int, low: float, high: float) -> tuple[int | None, ...]:
    return (total & 0xFFFFFFFF, None, None, None, float_bits(low), float_bits(high))


def test_a_spread_turns_by_its_total_across_the_window_and_is_noted_once():
    kinematics = motion()
    args = spread_args(-1200, 4.0, 16.0)  # 100 units a clip frame
    for cursor in range(0, 20, 2):
        kinematics.begin(float(cursor), 70.0)
        kinematics.call(p3motion.YAW_SPREAD, args)
    assert p3motion.signed16(kinematics.yaw) == -1200
    assert kinematics.events == [Spread(-1200, (4.0, 16.0))]
    assert Spread(-16384, (0, 1)).degrees == -90.0


def test_a_spread_of_an_unknown_total_is_noted_and_loses_nothing():
    kinematics = motion()
    kinematics.begin(6.0, 70.0)
    kinematics.call(p3motion.YAW_SPREAD, (None, *spread_args(0, 4.0, 16.0)[1:]))
    assert (kinematics.yaw, kinematics.lost) == (0, "")
    assert kinematics.events == [Spread(None, (4.0, 16.0))]


BEARINGS = (1, 8193, 16385, 24577, -32767, -24575, -8191, -255)


@pytest.mark.parametrize(
    ("turned", "total"),
    [
        (lambda bearing: bearing, 0x8000),
        (lambda bearing: max(-0x5555, min(0x5555, bearing)), 0x5555),
        (lambda bearing: bearing % 0x10000, 0x10000),
        (lambda bearing: bearing % -0x10000, -0x10000),
        (lambda bearing: -bearing, None),
        (lambda bearing: 0x1000 if bearing > 0 else -0x1000, None),
    ],
)
def test_aim_of_the_turns_at_some_bearings(turned, total):
    assert p3motion.aim_of({bearing: turned(bearing) for bearing in BEARINGS}) == total


@pytest.mark.parametrize(
    ("value", "target", "near"),
    [(100, 100, True), (164, 100, True), (168, 100, False), (36, 100, True), (-100, 100, False)]
    + [(-3000, -3000, True), (-3000 + 64 + 93, -3000, True), (-3000 + 64 + 94, -3000, False)],
)
def test_near(value, target, near):
    assert p3motion.near(value, target) is near


def test_a_spread_outside_its_window_turns_nothing():
    kinematics = motion()
    kinematics.begin(30.0, 70.0)
    kinematics.call(p3motion.YAW_SPREAD, spread_args(1000, 4.0, 16.0))
    assert kinematics.yaw == 0


def test_a_curve_walk_moves_by_the_curve_in_the_yaw_it_began_in():
    img = image(
        [(0.0, 0, 1.0, 1.0), (100.0, 100, 1.0, 1.0)],
        [(0.0, 0, 3.0, 3.0), (300.0, 100, 3.0, 3.0)],
    )
    kinematics = Motion(img)
    kinematics.words[p3motion.YAW] = 0x4000
    kinematics.call(p3motion.CURVE_MOVE_INIT, ())
    kinematics.words[p3motion.YAW] = 0  # the curve walk keeps the yaw it began at
    kinematics.begin(10.0, 70.0)
    kinematics.call(p3motion.CURVE_MOVE, (BASE, 0, BASE + 8, 0, None, None, 0))
    assert read_cell(kinematics, VELOCITY + 4) == 0.0
    # x 2 and z 6 turned a quarter toward +x
    assert (read_cell(kinematics, X), read_cell(kinematics, Z)) == pytest.approx((6.0, -2.0))


@pytest.mark.parametrize(("frame", "value"), [(100.0, 300.0), (None, None)])
def test_a_curve_answers_its_value_at_a_frame(frame, value):
    kinematics = Motion(image([(0.0, 0, 3.0, 3.0), (300.0, 100, 3.0, 3.0)]))
    asked = dict.fromkeys(range(len(p3motion.ARGS)))
    asked |= {p3motion.A0: BASE, p3motion.F12: None if frame is None else float_bits(frame)}
    assert kinematics.call(p3motion.CURVE_VALUE, tuple(asked.values())) == value


def test_a_curve_delta_call_answers_the_curves_step():
    img = image([(0.0, 0, 1.0, 1.0), (100.0, 100, 1.0, 1.0)])
    kinematics = Motion(img)
    kinematics.begin(10.0, 70.0)
    assert kinematics.call(
        p3motion.CURVE_DELTA, (BASE, None, None, None, float_bits(10.0))
    ) == pytest.approx(2.0)


def lunge_args(
    low: float,
    high: float,
    near: float,
    far: float,
    start_speed: float,
    end_speed: float,
    bearing: int | None = None,
):
    return (
        bearing,
        None,
        None,
        None,
        float_bits(low),
        float_bits(high),
        None,
        None,
        float_bits(near),
        float_bits(far),
        float_bits(start_speed),
        float_bits(end_speed),
    )


def test_a_lunge_is_taken_down_as_its_constants():
    kinematics = motion()
    kinematics.call(p3motion.LUNGE, lunge_args(0, 32, 400, 2200, -700, 1100))
    # a sixteenth in each of the AI frames drawn at 0 to 32
    assert kinematics.events == [LungePath((-2.0, 32.0), 400.0, 1800.0, -743.75, 1912.5)]


@pytest.mark.parametrize("bearing", [0x100, 0x9000])
def test_a_lunge_along_the_bearing_away_from_the_target_is_a_negative_one(bearing: int):
    kinematics = motion()
    kinematics.target = bearing
    lengths = (0, 32, 0, 800, 800, 0)
    kinematics.call(p3motion.LUNGE, lunge_args(*lengths, bearing))
    kinematics.call(p3motion.LUNGE, lunge_args(*lengths, bearing + 0x8000))
    toward, away = kinematics.events
    assert (toward.base, toward.range) == (850.0, -850.0)
    assert (away.base, away.range) == (-850.0, 850.0)
    assert kinematics.sight == bearing


def test_what_the_model_cannot_follow_is_said():
    kinematics = motion()
    kinematics.call(p3motion.LUNGE, lunge_args(0, 32, 400, 2200, -700, 1100)[:11] + (None,))
    assert "lunge" in kinematics.lost
    velocity_kinematics = motion()
    del velocity_kinematics.cells[VELOCITY]
    velocity_kinematics.call(p3motion.VEL_APPLY, UNKNOWN)
    assert "0xB0" in velocity_kinematics.lost
    curve_kinematics = motion()
    curve_kinematics.call(p3motion.CURVE_DELTA, (BASE + 0x300, None, None, None, float_bits(1.0)))
    assert "curve" in curve_kinematics.lost


def test_clip_reads_answer_the_cursor_and_the_clips_end():
    kinematics = motion()
    kinematics.begin(12.0, 70.0)
    assert [
        kinematics.call(helper, ())
        for helper in (p3motion.CURSOR, p3motion.CLIP_END, p3motion.SCALE)
    ] == [
        12.0,
        70.0,
        1.0,
    ]
    kinematics.begin(None, None)
    assert kinematics.call(p3motion.CURSOR, ()) is None


def test_the_zinogres_curves_give_the_numbers_the_donor_walks(p3rd: Extracted):
    """The somersault's three curves, read from the overlay, at the cursors the research took
    them at (units a frame at a step of 2): the first rows of its table."""
    from mhfu_port.p3species import Species

    found = Species.read(p3rd).slots[40][0]
    ovl = p3rd.overlay(found.file)
    curve_addresses = (0x09DD9850, 0x09DD96E8, 0x09DD9580)  # noaddr: curves
    x, y, z = (Curve.read(ovl, address) for address in curve_addresses)
    got = {
        sample_time: (x.delta(sample_time, 2), y.delta(sample_time, 2), z.delta(sample_time, 2))
        for sample_time in (2.0, 30.0, 38.0)
    }
    assert got[2.0] == pytest.approx((-7.6, 14.7, 27.1), abs=0.1)
    assert got[30.0] == pytest.approx((10.9, -31.2, 128.3), abs=0.1)
    assert got[38.0] == pytest.approx((16.3, -187.8, 31.8), abs=0.1)
