# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How an MHP3rd handler moves its monster by code: the Hermite curves it samples and the
kinematic cells its helpers act on.

    motion = Motion(ovl)
    motion.begin(cursor=40.0, end=70.0)
    motion.call(VEL_ACC, ())          # position += velocity turned by yaw, then velocity += accel
    motion.cells[Y]                   # the height over the floor, as the handler's tests read it

A walk (`p3hits.Walk`) hands `cells` and `words` to the walker, which reads and writes them as the
handler's loads and stores go, and answers each helper call through `call`. Positions are the
world's, the monster at the origin facing +z when the run begins (x to its left); the yaw is the
entity's own cell, counted from there; the cursor is the playing clip's, in clip frames, `step` of
them to an AI frame. The donor's x is MHFU's: a clip that looks to the monster's right (the
Zinogre's 40) has its head at -x in the port's model space and its code slides it toward -x.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

from mhfu.em.moveset import Cell, Pointed
from mhfu.memory import Memory
from mhfu.mips import Fpr, Gpr, float_of, signed
from mhfu.steering import LungePath

__all__ = [
    "A1",
    "ACCELERATION",
    "ARGS",
    "AWAY",
    "CLIP_END",
    "CURSOR",
    "CURSOR_STEP",
    "CURVE_DELTA",
    "CURVE_MOVE",
    "CURVE_MOVE_INIT",
    "CURVE_VALUE",
    "Curve",
    "Event",
    "F12",
    "F13",
    "LIFT",
    "LUNGE",
    "MAX_KEYS",
    "Motion",
    "Pose",
    "ROT_Y",
    "SCALE",
    "SET_SPEED",
    "SIZE",
    "SPEED",
    "STEP_FRAMES",
    "Spread",
    "TARGETS",
    "TOWARD",
    "TURN",
    "Toward",
    "VELOCITY",
    "VEL_ACC",
    "VEL_ACC_ZERO",
    "VEL_APPLY",
    "VEL_WORLD",
    "VEL_ZERO",
    "aim_of",
    "near",
    "rotated",
    "signed16",
    "turned",
    "X",
    "Y",
    "YAW",
    "YAW_SPREAD",
    "Z",
]

ARGS = (
    Gpr.a1,
    Gpr.a2,
    Gpr.a3,
    Gpr.t0,
    Fpr.fa0,
    Fpr.fa0f,
    Gpr.t1,
    Fpr.fa1,
    Fpr.fa1f,
    Fpr.ft4,
    Fpr.ft4f,
    Fpr.ft5,
    Gpr.a0,
    Pointed(Gpr.a1, 4),
)
"""What a walk reads at a call: a1-a3 and t0, $f12 and $f13 (a cursor gate's two frames), then t1
and $f14-$f18 (what the lunge helper takes), a0 (a curve) and the yaw of the angles a1 points to."""
A1, A2, A3, T0, F12, F13, _T1, F14, F15, F16, F17, F18, A0, ANGLES_YAW = range(len(ARGS))
"""Where each sits in a call's `args`."""

CURSOR = 0x09C9DF3C  # noaddr: () $f0 the playing clip's cursor, in clip frames
CURSOR_STEP = 0x09C9DF10  # noaddr: () $f0 the clip cursor's step this frame
SET_SPEED = 0x09C9DDB0  # noaddr: (entity, $f12) the playing clip's speed, 1 until the next clip
TOWARD = 0x09CA12F4  # noaddr: (entity, rate) turns toward the target by at most rate YAW units
AWAY = 0x09CA1368  # noaddr: the same, away from it
CLIP_END = 0x09C9DF68  # noaddr: () $f0 the playing clip's last frame
SCALE = 0x09C9E888  # noaddr: () $f0 the monster's size against its species'
SIZE = 0x09C9E860  # noaddr: () $f0 the monster's size
HOVER = 0x09C976B0  # noaddr: () $f0 how high above the floor the species flies
VEL_APPLY = 0x09CA1BB0  # noaddr: (entity, angles) position += velocity turned by the yaw
VEL_ACC = 0x09CA20EC  # noaddr: (entity, angles) VEL_APPLY, then velocity += acceleration
VEL_WORLD = 0x09CA1F34  # noaddr: position += velocity, unturned
VEL_WORLD_ACC = 0x09CA1FB4  # noaddr: VEL_WORLD, then velocity += acceleration
VEL_ZERO = 0x09CA19E0  # noaddr: velocity = 0
VEL_ACC_ZERO = 0x09CA1B58  # noaddr: velocity and acceleration = 0
LIFT = 0x09C9E8D4  # noaddr: (entity, $f12) height += $f12 * SIZE where it stands; it is in the air
MOVE_MODE = 0x09C9778C  # noaddr: (entity, mode) 0 on the floor, 1 in the air
ROT_Y = 0x08875BD8  # noaddr: (vector, $f12 radians) turns x and z about y
YAW_SPREAD = 0x09CA15AC  # noaddr: (entity, total, $f12 lo, $f13 hi) yaw += total over (lo, hi]
CURVE_VALUE = 0x0889F098  # noaddr: (curve, $f12 frame) $f0 the curve's value
CURVE_DELTA = 0x09DB3FB4  # noaddr: (entity, curve, $f12 t) $f0 the curve's change over a step
CURVE_DELTA_RAW = 0x09DB3EAC  # noaddr: the same unscaled by the monster's size: the yaw curves'
CURVE_SPEED = 0x09CA2190  # noaddr: (entity, line curve) $f0 its value at the cursor, a step's worth
LUNGE = 0x09DB44F0  # noaddr: (entity, bearing, $f12..$f18) travel toward the target
CURVE_MOVE = 0x09DB4030  # noaddr: (entity, x, y, z, yaw curves, bias) a curve walk
CURVE_MOVE_INIT = 0x09DB3FFC  # noaddr: (entity) zero the velocity, keep the yaw

X, Y, Z = 0x80, 0x84, 0x88
"""The entity's position cells."""
VELOCITY, ACCELERATION, GROUND = 0xB0, 0xC0, 0xD8
"""Velocity (x, y, z), acceleration (x, y, z) and the floor height, in cells 4 bytes apart."""
YAW = (0x74, 4)
"""The entity's yaw, as a cell."""
SPEED = 0xAC4
"""The cell of the clip's speed, the factor a handler's turn rates go by."""
STEP_FRAMES = 2.0
"""Clip frames the cursor advances in an AI frame at speed 1."""
NOMINAL = 0x2000
"""Where the target of a turn stands, YAW units to the left, in a run that is at no bearing: what
the turn itself comes to is left to the game, but it tells travel along the yaw as it is from
travel along one the handler kept."""
TURN = 0x10000
"""YAW units in a full turn."""
LIFTED = (0, 3)
"""The modes `LIFT` adds a height in."""
MODES = 4
"""The highest mode; above it `MOVE_MODE` only asks."""
MAX_KEYS = 256
"""Keys a curve is read with: the donor's hold a few dozen."""
_POINT = struct.Struct("<ff")
_HEADER = struct.Struct("<HhI")
_KEY = struct.Struct("<fiff")


class Key(NamedTuple):
    """A curve key: a value at a clip frame with the slopes (per frame) it arrives and leaves by."""

    value: float
    time: int
    ease_in: float
    ease_out: float


@dataclass(frozen=True)
class Curve:
    """A Hermite curve of clip frames, as the donor's curve sampler reads it."""

    keys: tuple[Key, ...]

    @classmethod
    def read(cls, mem: Memory, address: int) -> Curve:
        """The curve whose header, `{u16 keys, s16 hint, u32 table}`, is at `address`."""
        count, _, table = mem.unpack(_HEADER, address)
        if count > MAX_KEYS:
            raise ValueError(f"the curve at 0x{address:08X} claims {count} keys")
        keys = tuple(Key(*mem.unpack(_KEY, table + _KEY.size * index)) for index in range(count))
        if not keys:
            raise ValueError(f"the curve at 0x{address:08X} has no keys")
        return cls(keys)

    def value(self, frame: float) -> float:
        """The value at clip frame `frame`: the first key's before it, the last's after."""
        keys = self.keys
        if frame <= keys[0].time:
            return keys[0].value
        for left, right in zip(keys, keys[1:], strict=False):
            if frame <= right.time and right.time > left.time:
                return _hermite(frame, left, right)
        return keys[-1].value

    def delta(self, frame: float, step: float) -> float:
        """The change over the `step` frames up to `frame` (from the start at the earliest); 0 at
        the start."""
        return 0.0 if frame == 0 else self.value(frame) - self.value(max(frame - step, 0.0))


def _line(mem: Memory, address: int, frame: float) -> float:
    """The value at clip frame `frame` of the line curve at `address`, points `{f32 frame, f32
    value}` up to one before frame 0: the first point's before it, the last's after."""
    before: tuple[float, float] | None = None
    for index in range(MAX_KEYS):
        time, value = mem.unpack(_POINT, address + _POINT.size * index)
        if time < 0:
            break
        if frame <= time:
            if before is None:
                return float(value)
            share = (frame - before[0]) / (time - before[0])
            return float(before[1] + share * (value - before[1]))
        before = time, value
    if before is None:
        raise ValueError(f"the line curve at 0x{address:08X} has no points")
    return before[1]


def _hermite(frame: float, left: Key, right: Key) -> float:
    span = right.time - left.time
    fraction = (frame - left.time) / span
    return (
        (2 * fraction**3 - 3 * fraction**2 + 1) * left.value
        + (fraction**3 - 2 * fraction**2 + fraction) * span * left.ease_out
        + (3 * fraction**2 - 2 * fraction**3) * right.value
        + (fraction**3 - fraction**2) * span * right.ease_in
    )


class Toward(NamedTuple):
    """An AI frame's turn toward the target, or away from it."""

    rate: int | None
    """The most it turns, YAW units at clip speed 1; None: the walk does not know it."""
    away: bool = False


class Spread(NamedTuple):
    """A turn of `total` YAW units spread over the clip frames `window` (lo, hi]."""

    total: int | None
    """None: the walk does not know it."""
    window: tuple[float, float]
    aims: bool = False
    """It turns the angle to the target as the clip starts, `total` the most of it: the short way,
    or over half a turn always to the side of its sign."""

    @property
    def degrees(self) -> float:
        return (self.total or 0) / TURN * 360


Event = LungePath | Spread | Toward
"""What a helper asked for, for the walk to take."""


def aim_of(turned: Mapping[int, int]) -> int | None:
    """The `total` of the aiming `Spread` that turns `turned`: YAW units by bearing (the short way,
    signed). None where none does."""
    most, seen = max(map(abs, turned.values())), max(map(abs, turned))
    if all(near(total, max(-most, min(most, bearing))) for bearing, total in turned.items()):
        return TURN // 2 if near(most, seen) else most
    for side in (TURN, -TURN):
        if all(near(total, bearing % side) for bearing, total in turned.items()):
            return side
    return None


def reached(cursor: float) -> int:
    """The whole clip frame that a cursor is past from the AI frame it stands at `cursor` in: AI
    frames are a clip frame apart or more."""
    return math.floor(cursor + 1e-3)


def near(value: int, target: int) -> bool:
    """`value` is `target` YAW units, within what rounding along a curve costs."""
    return abs(value - target) <= 64 + abs(target) // 32


class Pose(NamedTuple):
    """A position in the frame of the step it moved in."""

    x: float
    y: float
    z: float


Args = tuple[int | None, ...]
"""What a call's `ARGS` registers held, where known."""


def _float(bits: int | None) -> float | None:
    if bits is None:
        return None
    return float_of(bits)


def signed16(units: int) -> int:
    """The low 16 bits of `units` as a signed YAW difference."""
    units &= 0xFFFF
    return units - TURN if units >= TURN // 2 else units


def turned(x: float, z: float, yaw: int) -> tuple[float, float]:
    """`x` and `z` turned about y by `yaw` YAW units, as the donor's rotation does."""
    return rotated(x, z, yaw / TURN * math.tau)


def rotated(x: float, z: float, angle: float) -> tuple[float, float]:
    """`x` and `z` turned about y by `angle` radians."""
    sine, cosine = math.sin(angle), math.cos(angle)
    return x * cosine + z * sine, z * cosine - x * sine


@dataclass
class Motion:
    """The kinematic cells of one walk and the effect of each helper on them."""

    mem: Memory
    """Where the curves are."""
    cells: dict[int, float] = field(default_factory=dict)
    """The float cells by entity offset: what a walker run reads and writes."""
    words: dict[Cell, int] = field(default_factory=dict)
    """The integer cells the handler stored, the yaw among them."""
    target: int = NOMINAL
    """The bearing of the target, YAW units to the left of the facing the run began with."""
    behind: bool = False
    """The handler aims at the point opposite the target."""
    cursor: float | None = None
    end: float | None = None
    yaw0: int = 0
    """The yaw a curve walk began at."""
    steered: int = 0
    """The YAW units the turning helpers (`TOWARD`, `AWAY`, `YAW_SPREAD`) added so far."""
    kept: bool = False
    """This AI frame's travel went along a yaw the handler kept, not the one now."""
    faced: int | None = None
    """The yaw this AI frame's travel went along, where it was the one it had then."""
    sight: int | None = None
    """The bearing of the target the last lunge went by."""
    reach: float | None = None
    """The distance the last lunge went by."""
    mode: int = 0
    """`MOVE_MODE`: it takes the floor's height as this turns 0."""
    handed: float = 0.0
    """The height `LIFT` added this AI frame: it belongs to the step the frame ends in."""
    lost: str = ""
    """What the model could not follow: a value it does not know, a curve it cannot read."""
    events: list[Event] = field(default_factory=list)
    """What helpers asked for, for the walk to take."""
    rate: float = STEP_FRAMES
    """Clip frames an AI frame at speed 1."""
    hover: float = 0.0
    """How high above the floor the species flies."""
    size: float = 1.0
    """The monster's size: its species' own."""
    root: tuple[float, float] = (0.0, 0.0)
    """How much of its x and z is the clips' doing."""
    was: tuple[float, float] = (0.0, 0.0)
    """Its x and z as the AI frame before this one began."""
    _now: tuple[float, float] = (0.0, 0.0)
    _curves: dict[int, Curve] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for base in (X, VELOCITY, ACCELERATION):
            self.cells.update({base: 0.0, base + 4: 0.0, base + 8: 0.0})
        self.cells[GROUND] = 0.0
        self.cells[SPEED] = 1.0
        self.words.setdefault(YAW, 0)

    @property
    def speed(self) -> float:
        """The playing clip's speed against normal."""
        return self.cells.get(SPEED, 1.0)

    @property
    def step(self) -> float:
        """Clip frames the cursor advances this AI frame."""
        return self.rate * self.speed

    @property
    def yaw(self) -> int:
        return self.words.get(YAW, 0)

    @property
    def place(self) -> tuple[float | None, ...]:
        """Its position as the cells have it, None for what is not known."""
        return tuple(self.cells.get(cell) for cell in (X, Y, Z))

    def steer(self, units: int) -> None:
        """Turn the entity by YAW `units`, counted as the engine's own turning."""
        self.words[YAW] = (self.yaw + units) & 0xFFFFFFFF
        self.steered += units

    # --- a step and an AI frame ---

    def begin(self, cursor: float | None, end: float | None) -> None:
        """An AI frame starts: the clip's cursor and last frame (None where none plays)."""
        self.cursor, self.end, self.handed, self.kept = cursor, end, 0.0, False
        self.faced = None
        self.was, self._now = self._now, (self.cells.get(X, 0.0), self.cells.get(Z, 0.0))

    def turn_over(self, start: float) -> None:
        """A clip starts at its frame `start`, at normal speed."""
        self.cursor = start
        self.yaw0 = self.yaw
        self.cells[SPEED] = 1.0

    def carry(self, x: float, z: float) -> None:
        """The clip moves the monster by its own (x, z)."""
        world_x, world_z = turned(x * self.size, z * self.size, self.yaw)
        self.root = self.root[0] + world_x, self.root[1] + world_z
        for cell, way in ((X, world_x), (Z, world_z)):
            if cell in self.cells:
                self.cells[cell] += way

    def now(self) -> Pose:
        """Where the code put it: without what the clips did."""
        cells, (x, z) = self.cells, self.root
        return Pose(cells.get(X, x) - x, cells.get(Y, 0.0), cells.get(Z, z) - z)

    def before_hand_over(self) -> Pose:
        """Where it is without the height this frame's `LIFT` added."""
        pose = self.now()
        return Pose(pose.x, pose.y - self.handed, pose.z)

    # --- the helpers ---

    def call(self, target: int, args: Args) -> float | None:
        """The effect of a call to `target`, and its $f0 where it answers one."""
        if target == CURSOR:
            return self.cursor
        if target == CLIP_END:
            return self.end
        if target == CURSOR_STEP:
            return self.step
        if target == SCALE:
            return 1.0
        if target == SIZE:
            return self.size
        if target == HOVER:
            return self.hover
        helper = _HELPERS.get(target)
        return None if helper is None else helper(self, args)

    def _lose(self, why: str) -> None:
        self.lost = self.lost or why

    def _axes(self, base: int) -> tuple[float, float, float] | None:
        cells = self.cells
        x, y, z = (cells.get(base + 4 * axis) for axis in range(3))
        if x is None or y is None or z is None:
            self._lose(f"the cell 0x{base:02X} is not known")
            return None
        return x, y, z

    def _move(self, yaw: int | None) -> None:
        """Position += velocity, turned by `yaw` YAW units (None: not turned)."""
        velocity, position = self._axes(VELOCITY), self._axes(X)
        if velocity is None or position is None:
            return
        x, y, z = velocity
        if yaw:
            x, z = turned(x, z, yaw)
        self.cells.update({X: position[0] + x, Y: position[1] + y, Z: position[2] + z})

    def _goes(self, yaw: int | None) -> None:
        """This AI frame's travel goes along `yaw` (None: the one it has)."""
        if yaw is None or near(signed16(yaw - self.yaw), 0):
            self.faced = self.yaw
        else:
            self.kept = True

    def _set_speed(self, args: Args) -> float | None:
        speed = _float(args[F12])
        if speed is None:
            self._lose("a clip's speed is not known")
        else:
            self.cells[SPEED] = speed
        return None

    def turn(self, rate: int | None, away: bool) -> None:
        """Toward the target, or away from it, by at most `rate` YAW units; 0 is no turn."""
        if rate == 0:
            return
        away = away != self.behind
        want = self.target + TURN // 2 * away
        if rate is not None:
            rate &= 0xFFFF
            self.steer(max(-rate, min(rate, signed16(want - self.yaw))))
        speed = self.speed or 1.0
        self.events.append(Toward(None if rate is None else round(rate / speed), away))

    def _toward(self, args: Args) -> float | None:
        self.turn(args[A1], False)
        return None

    def _away(self, args: Args) -> float | None:
        self.turn(args[A1], True)
        return None

    def _vel_apply(self, args: Args) -> float | None:
        """Turned by the angles it is given: the entity's, or ones the handler made of a yaw."""
        yaw = args[ANGLES_YAW]
        self._goes(yaw)
        self._move(self.yaw if yaw is None else yaw)
        return None

    def _vel_acc(self, args: Args) -> float | None:
        self._vel_apply(args)
        self._accelerate()
        return None

    def _accelerate(self) -> None:
        velocity, acceleration = self._axes(VELOCITY), self._axes(ACCELERATION)
        if velocity is not None and acceleration is not None:
            for axis in range(3):
                self.cells[VELOCITY + 4 * axis] = velocity[axis] + acceleration[axis]

    def _vel_world(self, args: Args) -> float | None:
        """Its velocity was turned into world axes: in this AI frame (`_rot_y`), or before it."""
        x, z = self.cells.get(VELOCITY), self.cells.get(VELOCITY + 8)
        if self.faced is None and not self.kept and x is not None and z is not None and (x or z):
            self._goes(round(math.atan2(x, z) / math.tau * TURN))
        self._move(None)
        return None

    def _vel_world_acc(self, args: Args) -> float | None:
        self._vel_world(args)
        self._accelerate()
        return None

    def _vel_zero(self, args: Args) -> float | None:
        self.cells.update({VELOCITY: 0.0, VELOCITY + 4: 0.0, VELOCITY + 8: 0.0})
        return None

    def _vel_acc_zero(self, args: Args) -> float | None:
        self._vel_zero(args)
        self.cells.update({ACCELERATION: 0.0, ACCELERATION + 4: 0.0, ACCELERATION + 8: 0.0})
        return None

    def _lift(self, args: Args) -> float | None:
        height = _float(args[F12])
        if height is None or Y not in self.cells:
            self._lose("a height it adds is not known")
        elif self.mode in LIFTED:
            self.cells[Y] += height * self.size
            self.handed += height * self.size
        self.mode = 1
        return None

    def _move_mode(self, args: Args) -> float | None:
        mode = args[A1]
        if mode == 0 != self.mode and GROUND in self.cells:
            self.cells[Y] = self.cells[GROUND]
        self.mode = self.mode if mode is None or mode > MODES else mode
        return None

    def _rot_y(self, args: Args) -> float | None:
        """The handler turns its velocity into world axes, by the yaw or one it kept."""
        velocity, angle = self._axes(VELOCITY), _float(args[F12])
        yaw = self.yaw if angle is None else round(angle / math.tau * TURN)
        self._goes(yaw)
        if velocity is not None:
            self.cells[VELOCITY], self.cells[VELOCITY + 8] = turned(velocity[0], velocity[2], yaw)
        return None

    def _curve(self, address: int | None) -> Curve | None:
        if address is None:
            self._lose("a curve is not known")
            return None
        if address not in self._curves:
            try:
                self._curves[address] = Curve.read(self.mem, address)
            except (ValueError, LookupError, struct.error) as err:
                self._lose(f"the curve at 0x{address:08X} cannot be read ({err})")
                return None
        return self._curves[address]

    def _curve_delta(self, args: Args) -> float | None:
        read = self._read_curve(args[A1], args)
        return None if read is None else read[0].delta(read[1], self.step)

    def _curve_value(self, args: Args) -> float | None:
        read = self._read_curve(args[A0], args)
        return None if read is None else read[0].value(read[1])

    def _read_curve(self, address: int | None, args: Args) -> tuple[Curve, float] | None:
        """The curve at `address` and the clip frame it is asked for."""
        curve, frame = self._curve(address), _float(args[F12])
        if curve is None or frame is None:
            self._lose("a curve's cursor is not known")
            return None
        return curve, frame

    def _curve_speed(self, args: Args) -> float | None:
        address = args[A1]
        if address is None or self.cursor is None:
            self._lose("a speed curve is not known")
            return None
        return _line(self.mem, address, self.cursor) * self.step

    def _curve_move_init(self, args: Args) -> float | None:
        self._vel_acc_zero(args)
        self.yaw0 = self.yaw
        return None

    def _curve_move(self, args: Args) -> float | None:
        """The x, y and z curves read at the cursor into the velocity (a curve left out leaves its
        axis alone), y then zeroed, the move turned by the yaw `CURVE_MOVE_INIT` kept."""
        if self.cursor is None:
            self._lose("a curve walk without a clip")
            return None
        if args[T0]:
            self._lose("a curve walk's yaw curve is not followed")
        for axis, arg in enumerate((A1, A2, A3)):
            if args[arg]:
                curve = self._curve(args[arg])
                if curve is None:
                    return None
                self.cells[VELOCITY + 4 * axis] = curve.delta(self.cursor, self.step)
        self.cells[VELOCITY + 4] = 0.0
        self.kept = True
        self._move(self.yaw0)
        return None

    def _yaw_spread(self, args: Args) -> float | None:
        total, low, high = args[A1], _float(args[F12]), _float(args[F13])
        if low is None or high is None or high <= low:
            self._lose("a turn's window is not known")
            return None
        spread = Spread(None if total is None else signed(total), (low, high))
        if spread not in self.events:
            self.events.append(spread)
        if self.cursor is None or self.end is None or spread.total is None:
            return None
        if not low < min(self.cursor + self.step, self.end) <= high + self.step:
            return None
        part = self.step + min(self.cursor - low, 0.0)  # the frames of the step inside the window
        part -= max(part + self.cursor - high, 0.0)
        self.steer(int(part * (spread.total / (high - low))))
        return None

    def _lunge(self, args: Args) -> float | None:
        """Along the bearing it is given: the target's, or the one away from it."""
        along = args[A1]
        away = along is not None and abs(signed16(along - self.target)) > TURN // 4
        self.sight = None if along is None else along - TURN // 2 * away
        low, high, near, far = (_float(args[slot]) for slot in (F12, F13, F15, F16))
        speed_start, speed_end = _float(args[F17]), _float(args[F18])
        self.reach = _float(args[F14])
        if (
            low is None
            or high is None
            or near is None
            or far is None
            or speed_start is None
            or speed_end is None
        ):
            self._lose("a lunge's window or lengths are not known")
        elif far <= near or high <= low:
            self._lose("a lunge's distances or its window do not grow")
        else:
            # an equal part in each AI frame drawn at `low` to `high`, both ends in
            more = (1 + self.step / (high - low)) * (-1 if away else 1)
            grows = (speed_end - speed_start) * more
            window = low - self.step, high
            lunge = LungePath(window, near, far - near, speed_start * more, grows)
            if lunge not in self.events:
                self.events.append(lunge)
        return None


_HELPERS: dict[int, Callable[[Motion, Args], float | None]] = {
    SET_SPEED: Motion._set_speed,
    TOWARD: Motion._toward,
    AWAY: Motion._away,
    VEL_APPLY: Motion._vel_apply,
    VEL_ACC: Motion._vel_acc,
    VEL_WORLD: Motion._vel_world,
    VEL_WORLD_ACC: Motion._vel_world_acc,
    VEL_ZERO: Motion._vel_zero,
    VEL_ACC_ZERO: Motion._vel_acc_zero,
    LIFT: Motion._lift,
    MOVE_MODE: Motion._move_mode,
    ROT_Y: Motion._rot_y,
    YAW_SPREAD: Motion._yaw_spread,
    CURVE_VALUE: Motion._curve_value,
    CURVE_DELTA: Motion._curve_delta,
    CURVE_DELTA_RAW: Motion._curve_delta,
    CURVE_SPEED: Motion._curve_speed,
    LUNGE: Motion._lunge,
    CURVE_MOVE: Motion._curve_move,
    CURVE_MOVE_INIT: Motion._curve_move_init,
}
"""The effect of each helper on a `Motion`."""
TARGETS = frozenset(_HELPERS)
"""The helpers the model acts for, which a walk does not descend into."""
