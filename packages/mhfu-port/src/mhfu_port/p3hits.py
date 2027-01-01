# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What an MHP3rd big monster's pair does to the hunter: its hit block and, per pair, the clips it
plays, the attack nodes it spawns with their frames, and how it turns.

    ms = Moveset(extracted.overlay(slot.file), monster)
    hits = Hits.read(ms.ovl, slot.addr)         # the species' attack records and volume sets
    plan = Walk(ms, hits, lengths).plan(ms.pairs[7, 13])
    plan.steps[0].clip, plan.steps[0].hits      # 61, the nodes with their active frames

A record (28 bytes) says when a node is active: START, a clip frame, and LEN, in clip frames,
against the clip cursor when a handler spawns it; its volume set says where. A handler is a phase
machine on one entity byte that plays clips, spawns, kills and turns behind tests of the clip
cursor (`CURSOR_GATES`) and of the clip's end. `Walk` runs it an AI frame at a time on a clip
cursor it keeps, answering those tests itself and reading what `Walker` records; where the code
branches on something it cannot know (a bearing, a counter, a wait) the plan is the path, of those
tried, that spawns the most attacks and plays the fewest clips.

A walk carries every entity cell the handler stores from one AI frame to the next (its phase, its
flags, a counter, the yaw), starts them at known values (`facts`), and answers the float tests of
the monster's HP ratio against a constant (`health`); `Walk.settle` runs a pair so and returns the
cells where it ends. The monster is calm.

It keeps a `p3motion.Motion` too, the cells a handler moves the monster by (position, velocity,
acceleration, the floor, the yaw) and the clip's speed, which the loads, stores and helpers of the
code act on, so the tests of the clip cursor and of the height come out as they do in the game.
Each step carries what that motion came to: `travel`, `lift`, `lunge`, `code`, `spreads`, `turns`
and `speeds`. A clip that blends in stands still for it, as in the game.

A handler that reads the bearing of its target (`ANGLE`, the side rule `SIDE`) has the walk answer
it for a bearing `D` (a `plan` with `bearing`): the target stands D YAW units to the left of the
monster's facing. `arms` walks such a handler at 45 degree steps of D,
finds each change of plan to 1/256 of a turn (the script's arc resolution) and gives the arcs
that play one plan alike: `Arm`.
"""

from __future__ import annotations

import bisect
import copy
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import zip_longest
from typing import Any, Literal, NamedTuple, cast

import rabbitizer
from mhfu import hitbox
from mhfu.em.moveset import Cell, Decide, Place, Site, Walker, cell_value, known, seed_of
from mhfu.files import Extracted
from mhfu.memory import Memory, Unmapped
from mhfu.mips import Code, Register, float_of
from mhfu.overlay import Overlay
from mhfu.steering import NEAR_FRAMES, Along, Hold, LungePath, Near, Sight
from rabbitizer import InstrId, Instruction

from . import motion, p3motion, p3moveset, p3seek, p3travel
from .p3motion import STEP_FRAMES, YAW, Motion, Pose, Spread, Toward, signed16, turned
from .p3moveset import Moveset, Pair, Pairs
from .p3species import GLOBAL_540, Species
from .travel import KEY_STEP

__all__ = [
    "ANGLE",
    "ANY_SIDE",
    "AWAY",
    "Arm",
    "BLEND_IN",
    "CARRIED",
    "CLIP_ENDED",
    "CURSOR_GATES",
    "DESCRIPTOR_HITS",
    "ELEMENTS",
    "FLAG_JOINS",
    "FLAG_OPENS",
    "FLAG_REFRESH",
    "HIT_SETS",
    "Hit",
    "Hits",
    "LAUNCHERS",
    "LOOK",
    "Launch",
    "Length",
    "NO_BLIGHT",
    "Note",
    "PHASE",
    "PIERCES",
    "Plan",
    "RESISTANCES_DOWN",
    "Record",
    "SIDE",
    "STATUSES",
    "STEP_FRAMES",
    "STORES",
    "Step",
    "TURN",
    "Turn",
    "VOLUME_SIZE",
    "Volume",
    "Walk",
    "held_frames",
    "volume_set",
    "window",
]

DESCRIPTOR_HITS = 0xA4
"""A species descriptor's pointer to its hit block."""
DESCRIPTOR_SIZE = 0x08
"""A descriptor's size of the species, what `p3motion.SCALE` is against."""
DESCRIPTOR_HOVER = 0x70
"""A descriptor's height above the floor the species flies at."""
FLOAT = struct.Struct("<f")
HIT_SETS, HIT_RECORDS = 0x5C, 0x60
"""The hit block's pointers to the table of volume sets and to the record array, which ends where
that table starts."""
HIT_BANDS = 0x24
"""Its pointer to `BAND`, the distances, ascending, by which the species' code tells near from
far."""
BAND = struct.Struct("<4f")
RECORD = struct.Struct("<3h4BHI2B2xB7x")
"""A record: start, length, power, kind, flags, angle, tag, element, status, amount, volume set and
stun. The byte at +0x12 is the spark it shows."""
RECORD_SIZE = RECORD.size
AWAY, PIERCES, ANY_SIDE = 0x10, 0x20, 0x40
"""Of a record's flags: it pushes away from the hit, not by the angle; only Guard Inc. holds it; a
guard holds it whichever way the hunter faces."""
ELEMENTS: dict[int, hitbox.Element] = {
    0x0204: "fire",
    0x0410: "water",
    0x1040: "thunder",
    0x0020: "dragon",
    0x0880: "ice",
}
"""By a strong hit's bit and a weak one's. All but the dragon's leave their blight on the hunter."""
NO_BLIGHT = 0x4000
STATUSES: dict[int, hitbox.Status] = {
    0x000001: "sleep",
    0x010000: "deadly_poison",
    0x000002: "poison",
    0x000004: "paralysis",
    0x000400: "stench",
    0x800800: "defence_down",
}
RESISTANCES_DOWN = 0x408000
"""The status bits MHFU has nothing like. What its other bits do is not known."""
VOLUME = struct.Struct("<HhHxxI4f3f")
"""A volume: bone, second bone, shape, flags, radius, then its offset and far end (x, y, z)."""
VOLUME_SIZE = 0x28
END_OF_SET = 0xFFFF
MAX_SET = 32
SHAPES = ("sphere", "capsule", "capsule2", "box")

PHASE = 0x5D
"""The entity byte a handler's phase machine switches on."""
STORES: dict[rabbitizer.Enum, int] = {
    InstrId.cpu_sb: 1,
    InstrId.cpu_sh: 2,
    InstrId.cpu_sw: 4,
}
"""The integer stores, and their widths."""
COMPARES = {
    InstrId.cpu_c_lt_s: lambda left, right: left < right,
    InstrId.cpu_c_le_s: lambda left, right: left <= right,
    InstrId.cpu_c_eq_s: lambda left, right: left == right,
}
"""The float compares `Walk.health` answers, as the test of their two operands."""
SCAN = 16
"""Instructions back from a float compare the constant it tests is searched for."""
HOOK = 0x90
"""The species vtable slot called every frame: the attacks a clip spawns on its own."""
ENTERED = 0x8C
"""The slot called with a pair as it is entered: what the one before it carried over is unpacked."""
CARRIED = (0x38F, 1)
"""The cell a handler packs what it carries over in (a side, a blend), for the pair it enters."""
UNCARRIED: dict[Cell, int] = {(0xFBC, 4): 0, (0xFEC, 2): 0, (0xFEE, 1): 0}
"""The side, the start frame and the blend a hand-over sets, as a pair that ends leaves them."""
LAST_BLEND = (0xF6C, 1)
"""The cell a turn that hands over leaves its blend in as well: what the angle left goes by."""
ANGLE_SHARE = 0xFD8
"""The float cell of what a follower turns of that angle in each AI frame it blends in. One that
is left none does not set it, and adds what an earlier pair left there: nothing, for the walk."""
LOOK, LOOK_RATE = 0xA48, 0xA44
"""The entity byte a handler sets in each AI frame its monster turns its neck toward the target in,
and the float cell of the share of each joint's reach that turns at most; both are the engine's
again after the frame."""
USUAL_RATE = 0.03
"""That share where the handler sets none."""
LEFT = 0x100
"""The bit of `carried` for a blend that is in `LAST_BLEND` too."""
FROM = 16
"""The bits of `carried` below the clip that was playing."""
STILL = 2
"""The bit of a clip start's mode (t0 of the core one) that keeps the clips from moving the monster
while it blends in."""
KILL = 0x09C94AFC  # noaddr: (entity, slot) ends the attack node in that slot
CURSOR_GATES = (0x09C9DF94, 0x09C9E000)  # noaddr: (entity, mode, $f12, $f13) tests the clip cursor
CLIP_ENDED = 0x09CA6730  # noaddr: (entity) 1 once the playing clip has run out
CLIP_ID = 0x09CA699C  # noaddr: (entity) the clip playing now
LANDED = 0x09C9ECDC  # noaddr: (entity, $f12) 1 once it is down on the floor
TURN = p3motion.TOWARD
MOTION = (
    *sorted(p3motion.TARGETS - {p3motion.TOWARD, p3motion.AWAY, p3motion.SET_SPEED}),
    0x0889F098,  # noaddr: a curve table read at the cursor
)
"""Calls that move the monster by code rather than by the clip."""
ENRAGED = 0x09C97AC4  # noaddr: (entity) 1 while the monster is enraged
HOLDS = 0x09C9AD10  # noaddr: (entity, group) the hunter the monster's bite holds, or `NOBODY`
NOBODY = 0xFF
GLOBALS = 0x09DA9600  # noaddr: a pointer to the global object a handler tests a word of
GLOBAL_WORD = 0x540
"""That word's offset: the handlers compare it with `GLOBAL_540` as the script does."""
ANGLE = 0x08876E84  # noaddr: (from, to) the bearing of a point from another, in YAW units
DISTANCE = 0x08876484  # noaddr: (from, to) $f0 how far a point is from another over the ground
REACH = 0x088760F4  # noaddr: (from, to) $f0 how far a point is from another, height too
BANDS = 0x09C953A0  # noaddr: (entity) the address of its species' `HIT_BANDS`
USUAL = 700.0
"""How far off the target is where nothing says so: the reach of most attacks."""
TARGET = 0x4C0
"""Where the entity keeps its target's position."""
SIDE = 0x09DB41B8  # noaddr: (entity) 1 when the target's bearing minus the yaw is 0 to a half turn
RUN_HERE = (
    0x09C94940  # noaddr: (entity) 1 where this console runs the monster: a quest played alone
)
FREE_AT = 0x09CA4DB8  # noaddr: (entity, bone, offset, $f12) 1 where no wall is before that bone
CLIP_FRAMES = 0x08880678  # noaddr: (clip) $f0 the frames it is long
BLEND_IN = 0x09CA67D8  # noaddr: (entity) 1 while the playing clip is blending in
QUARTER = 0x4000
HALF = 0x8000
"""YAW units in half a turn; bit 15 of a bearing minus the yaw is the side."""
BUCKETS = 256
"""The script's arc resolution: a turn in 256ths. Bucket `k` is judged at bearing `256 k + 1`."""
BUCKET = 2 * HALF // BUCKETS
"""YAW units in one."""
SAMPLE = 32
"""Buckets between the bearings a handler is first walked at: 45 degrees."""
SAMPLES = (*range(0, BUCKETS, SAMPLE), BUCKETS - 1)
"""The buckets a handler is first walked at."""
NEAR = 16
"""Buckets off the facing a handler with one arm is walked at, and twice that beside it."""
FAR = 3000.0
"""World units off a target is that a handler takes for far."""
CLOSE = (0.0, 150.0, 250.0)
"""And how near it is walked at, for what a step's travel makes of that."""
HANDS = 16
"""The steps of the angle left at a hand-over that `Walk.hand` tells apart."""
MIN_CODE = 16
"""YAW units a code turn comes to under which it is left out."""
MIN_TRAVEL, MIN_LIFT = 0.5, 1.0
"""World units under which a step's travel, or its height over rest, is not kept."""
MAX_TICKS = 3000
MAX_STEPS = 24
MAX_RUNS = 32
MAX_MOVED = 400
"""Bounds on one simulation (AI frames, clips played), on the runs of a pair with their
branches going the other way, and on the AI frames of a run that move the monster by code, which
cannot be skipped over."""
FALL, TAKEN, LOOPS, EXITS = 0, 1, 2, 3
"""How a branch the walk cannot decide goes: falls through, is taken, is taken until the clip ends
and then falls through (a wait), or falls through until the clip ends and then is taken."""
BRANCHES = {
    TAKEN: "is taken",
    LOOPS: "is taken until the clip ends",
    EXITS: "is taken once the clip ends",
}
ARGS = p3motion.ARGS
MODE, F12, F13 = p3motion.A1, p3motion.F12, p3motion.F13
"""Where a cursor gate's mode and its two frames sit in `ARGS`."""
WINDOWS = frozenset([3, 4, 5, 7])
"""The cursor gate modes that test a window of frames; the others test one frame."""
HELD = frozenset([2, 6, 7])
"""The cursor gate modes that are answered while the clip blends in; the others say no."""
NEUTRAL = frozenset(["motion"])
"""What a tick can do without changing what the next does."""

FLAG_OUTLIVES, FLAG_REFRESH, FLAG_OPENS, FLAG_JOINS = 1, 2, 8, 16
"""A node's spawn flags: it outlives a clip change; its life is refreshed until it is killed; it
opens a hit group; it joins one (a hit lands once between the nodes of a group)."""


class Launcher(NamedTuple):
    """A function of the donor's engine that adds an object of a class of its own, which hits by
    itself, to the list the attacks are in."""

    object_class: int
    """The object's class byte: with its kind, what it is."""
    kind: int
    """Where `ARGS` holds the kind."""
    aimed: bool = False
    """a1 points to a `LAUNCH_*` block; else the walk does not work out where it starts."""
    heading: int | None = None
    """Where `ARGS` holds the yaw it leaves at, in the world."""
    around: int | None = None
    """Where `ARGS` holds the angle it stands at from the monster's place, in the world, `F12`
    away."""
    stands: bool = False
    """a1 points to the place it stands at."""


LAUNCHERS = {
    0x09D357E8: Launcher(3, p3motion.A2, stands=True),  # noaddr: (entity, place, kind)
    0x09D38D50: Launcher(5, p3motion.A2, True),  # noaddr: (entity, block, kind) flies
    0x09D47658: Launcher(16, p3motion.A1),  # noaddr: (entity, kind, record, ...) a tongue's joint
    # (entity, yaw, kind, group, $f12) stands round the monster
    0x09D519C4: Launcher(40, p3motion.A2, around=p3motion.A1),  # noaddr
    # (entity, place, yaw, kind, group) circles
    0x09D51A78: Launcher(40, p3motion.A3, heading=p3motion.A2),  # noaddr
}
OWN_PLACE = Place(p3motion.X)
"""The address of the monster's own place."""
LAUNCH_BONE, LAUNCH_OFFSET, LAUNCH_PITCH, LAUNCH_YAW = 0x00, 0x10, 0x22, 0x24
"""A launch block: the bone (word), the place on its axes (3 floats) and the angles added to the
monster's own (u16)."""

WATCH = {
    **dict.fromkeys(p3moveset.PLAYERS, "play"),
    **{address: f"record:{address:x}" for address in p3moveset.RECORDS},
    **dict.fromkeys(p3moveset.REACTIONS, "react"),
    **dict.fromkeys(p3moveset.ENTER, "enter"),
    **{address: f"end:{address:x}" for address in p3moveset.END},
    **dict.fromkeys(p3seek.TURNS, "turn"),
    p3moveset.ATTACK: "spawn",
    p3moveset.ATTACK0: "spawn0",
    KILL: "kill",
    **{address: f"launch:{address:x}" for address in LAUNCHERS},
    SIDE: "side",
    **dict.fromkeys(MOTION, "motion"),
}
"""What the walk records, by call target; a kind that needs its target carries it after a colon."""
SPAWNERS = {p3moveset.ATTACK: "spawn", p3moveset.ATTACK0: "spawn0", KILL: "kill"}
HANDLED = p3motion.TARGETS | {
    p3motion.CURSOR,
    p3motion.CURSOR_STEP,
    p3motion.CLIP_END,
    p3motion.SCALE,
    p3motion.SIZE,
    p3motion.HOVER,
}
"""The calls whose effect or answer the walk's motion supplies."""
SEEKS = p3seek.TURNS | p3seek.WALKS
PLACED = frozenset(address for address, launcher in LAUNCHERS.items() if launcher.stands)
"""The launchers whose place is an address."""
TAILED = HANDLED | SEEKS | PLACED
"""Those a handler's tail call counts of too."""
STARTERS = frozenset(["play", "record", "react"])
"""The kinds of call that start a clip."""


class Record(NamedTuple):
    """One attack record of a species."""

    id: int
    start: int
    """The clip frame it turns active (against the cursor at spawn); 0 or less: at once."""
    length: int
    """How many clip frames it stays active."""
    power: int
    kind: int
    tag: int
    """Its weight on a guard, as in MHFU."""
    volumes: int
    """Its volume set's index."""
    flags: int = 0
    angle: int = 0
    """Where it pushes the hunter, off the monster's yaw: 256 a turn."""
    element: int = 0
    status: int = 0
    amount: int = 0
    stun: int = 0

    @classmethod
    def read(cls, index: int, raw: bytes) -> Record:
        """The record of `RECORD_SIZE` bytes at `raw`, the `index`th of its array."""
        start, length, power, kind, flags, angle, tag, element, status, *last = RECORD.unpack(raw)
        amount, volumes, stun = last
        return cls(
            index,
            start,
            length,
            power,
            kind,
            tag,
            volumes,
            flags,
            angle,
            element,
            status,
            amount,
            stun,
        )


class Volume(NamedTuple):
    """One sphere, capsule or box of a volume set, on its bone's axes."""

    bone: int
    bone2: int
    shape: str
    flags: int
    radius: float
    offset: tuple[float, float, float]
    far: tuple[float, float, float]


@dataclass(frozen=True)
class Hits:
    """A species' attack records, the volume sets they index, how high it flies and its size."""

    records: tuple[Record, ...]
    sets: tuple[tuple[Volume, ...], ...]
    hover: float = 0.0
    size: float = 1.0
    bands: int = 0
    """The address of its `HIT_BANDS`; 0: it has none."""

    @classmethod
    def read(cls, ovl: Overlay, descriptor: int) -> Hits:
        """The hit block of the species whose descriptor is at `descriptor`; ValueError where it
        has none or the block is not laid out as expected."""
        hits = ovl.u32(descriptor + DESCRIPTOR_HITS)
        if hits not in ovl.initialised:
            raise ValueError(f"no hit block at descriptor 0x{descriptor:08X}")
        sets_at, records_at = ovl.u32(hits + HIT_SETS), ovl.u32(hits + HIT_RECORDS)
        if not (records_at in ovl.initialised and records_at <= sets_at):
            raise ValueError(f"the hit block at 0x{hits:08X} has no record array")
        records = [
            Record.read(index, ovl.read(records_at + index * RECORD_SIZE, RECORD_SIZE))
            for index in range((sets_at - records_at) // RECORD_SIZE)
        ]
        needed = max((record.volumes for record in records), default=-1) + 1
        sets: list[tuple[Volume, ...]] = []
        for candidate in range(sets_at, sets_at + 4 * needed, 4):
            if (
                candidate not in ovl.initialised
                or (address := ovl.u32(candidate)) not in ovl.initialised
            ):
                raise ValueError(f"the hit block at 0x{hits:08X} lacks volume set {len(sets)}")
            sets.append(volume_set(ovl, address))
        (hover,) = ovl.unpack(FLOAT, descriptor + DESCRIPTOR_HOVER)
        (size,) = ovl.unpack(FLOAT, descriptor + DESCRIPTOR_SIZE)
        bands = ovl.u32(hits + HIT_BANDS)
        size = round(size, 4) or 1.0
        return cls(
            tuple(records), tuple(sets), hover, size, bands if bands in ovl.initialised else 0
        )

    def volumes(self, record: int) -> tuple[Volume, ...]:
        """The volumes the record's node walks; none for a record or set the block lacks."""
        if not 0 <= record < len(self.records):
            return ()
        set_index = self.records[record].volumes
        return self.sets[set_index] if set_index < len(self.sets) else ()


def held_frames(blend: int, step: float) -> int:
    """The AI frames a clip blending in stands still for; `step` is what its cursor advances."""
    return int((blend + 2) / step + 0.5) - 1 if step > 0 else 0


ANY_SHARE = 5
"""A blend, in AI frames, long enough that any follower that turns out the angle does."""
NEVER = 16
"""`Step.settles` of a follower that leaves the angle: more than any n `CARRIED` packs."""


def hand_blend(carried: int) -> int:
    """The blend, in clip frames, packed in what a handler carries over (`CARRIED`)."""
    return (carried & 0xF) << 1


def carried_by(run: _Run) -> int:
    """What a run that handed over carries: `CARRIED` with `LEFT` and the clip it ended in; 0:
    nothing."""
    packed = run.cells.get(CARRIED, 0) if run.left else 0
    if not packed:
        return 0
    return packed | LEFT * bool(run.cells.get(LAST_BLEND)) | (run.clip or 0) << FROM


def came_from(carried: int, clip: int) -> int:
    """`carried` out of clip `clip`; 0: whichever."""
    return carried & (1 << FROM) - 1 | clip << FROM


def clip_before(carried: int) -> int:
    """The clip the pair that handed `carried` over ended in; 0: whichever."""
    return carried >> FROM


def carry_kind(carried: int) -> int:
    """What a hand-over is, packed in `carried` (`CARRIED`): 1 for a follower that turns out what
    is left of the turn from its first frame, above it for one that starts at a later frame."""
    return carried >> 4 & 3


def any_carry(carried: int) -> int:
    """One `carried` for every one of its kind: the blend and the side it packs are told in play
    (`Walk.hand`)."""
    return carried & ~0x4F | ANY_SHARE if carried else 0


def volume_set(mem: Memory, address: int) -> tuple[Volume, ...]:
    """The volumes at `address`, up to the end of their set."""
    out = []
    for _ in range(MAX_SET):
        if mem.u16(address) == END_OF_SET:
            break
        bone, bone2, shape, flags, radius, *rest = VOLUME.unpack(mem.read(address, VOLUME.size))
        name = SHAPES[shape] if shape < len(SHAPES) else str(shape)
        out.append(
            Volume(
                bone,
                bone2,
                name,
                flags,
                radius,
                (rest[0], rest[1], rest[2]),
                (rest[3], rest[4], rest[5]),
            )
        )
        address += VOLUME_SIZE
    return tuple(out)


def window(record: Record, cursor: float, flags: int = 0) -> tuple[float, float | None] | None:
    """The clip frames a node spawned at `cursor` is active in: `(from, to)`, `to` None while it
    is refreshed until killed; None where it is over before it starts."""
    if record.start > 0:
        over = record.start + record.length
        if over <= cursor:
            return None
        start, end = max(float(record.start), cursor), float(over)
    else:
        start, end = cursor, cursor + record.length
    return start, None if flags & FLAG_REFRESH else end


class Length(NamedTuple):
    """A clip as the walk needs it."""

    frames: float
    loop: bool = False
    heights: tuple[float, ...] = ()
    """Joint 0's height at each whole frame, which the donor moves the monster by off the floor
    and MHFU draws; empty where it has none."""
    loop_start: float = 0.0
    ways: tuple[tuple[float, ...], tuple[float, ...]] = ((), ())
    """Joint 0's x and z at each whole frame, which both games move the monster by."""
    root: tuple[tuple[float, ...], ...] = ((), (), ())
    """The next joint's x, y and z at each whole frame, which the port's joint 0 is drawn at."""

    def wraps(self, cursor: float, step: float) -> bool:
        """Whether a loop starts over within `step` frames from `cursor`."""
        return self.loop and cursor + step > self.frames

    def after(self, cursor: float, step: float) -> float:
        """The cursor `step` frames on: past the end a loop starts over, another clip stands."""
        if cursor + step <= self.frames:
            return cursor + step
        return self.loop_start if self.loop else self.frames

    def height(self, frame: float) -> float:
        """`heights` at clip frame `frame`, straight between two."""
        return _between(self.heights, frame)

    def way(self, start: float, end: float) -> tuple[float, float]:
        """What the clip moves the monster by from clip frame `start` to `end`."""
        across, along = (_between(way, end) - _between(way, start) for way in self.ways)
        return across, along

    def stands(self, start: int, end: int) -> tuple[float, ...]:
        """Where the port's joint 0 is off the monster's place between clip frames `start` and
        `end`, on average; the donor's is at that place."""
        held = (axis[start : max(start + 1, end)] for axis in self.root)
        return tuple(sum(places) / len(places) if places else 0.0 for places in held)

    def lead(self, start: float, speed: float = 1.0) -> tuple[float, float]:
        """What the donor moves the monster by while the clip blends in at `start` (`Move.lead`):
        the step up to it at `speed`, for full speed; the clip's first where there is none."""
        step = STEP_FRAMES * speed
        across, along = self.way(max(0.0, start - step), max(step, start))
        return across / speed, along / speed


def _between(values: Sequence[float], frame: float) -> float:
    """`values`, one a whole frame, at `frame`, straight between two; 0 for none."""
    if not values:
        return 0.0
    low = min(max(int(frame), 0), len(values) - 1)
    high = min(low + 1, len(values) - 1)
    return values[low] + (frame - low) * (values[high] - values[low])


How = Literal["clip", "cursor", "pair"]
"""What ended a step: its clip ran out, the cursor reached a frame the handler tests, or the pair
handed over."""


@dataclass(frozen=True)
class Hit:
    """An attack node on one clip of a step."""

    slot: int
    record: int
    flags: int
    frame: float
    """The clip frame it turns active; for a node carried over from the clip before: 0."""
    end: float | None
    """The frame it ends; None: with the step."""
    carried: bool = False
    """It was spawned on an earlier clip and outlives it."""


@dataclass(frozen=True)
class Launch:
    """An object a step sends off (`Launcher`)."""

    object_class: int
    kind: int
    frame: float
    bone: int | None = None
    """The donor's bone it leaves; None, as the rest: not worked out."""
    offset: tuple[float, float, float] | None = None
    """Where, on the bone's axes."""
    pitch: int | None = None
    yaw: int | None = None
    """YAW units to the monster's own."""
    distance: float | None = None
    """How far from the monster's place it stands, at `yaw` in the world."""

    @property
    def key(self) -> str:
        """What `[brain.projectiles]` calls it."""
        return f"{self.object_class},{self.kind}"


@dataclass(frozen=True)
class Turn:
    """A stretch of AI frames the handler turned the monster toward its target."""

    rate: int | None
    """YAW units an AI frame at clip speed 1; None where the walk could not work it out."""
    window: tuple[float, float]
    """The cursor frames it turned in: the cursor at the first of those AI frames and at the end of
    the last."""
    away: bool = False
    """It turned it away from the target."""
    hold: Hold = "turns"
    """What it does while the clip stands still blending in."""


@dataclass(frozen=True)
class Step:
    """One clip a pair plays."""

    clip: int
    blend: int | None
    start: float
    """The frame it starts from."""
    ended: How
    ticks: int
    """AI frames it played, from the first after the play to the one that ended it."""
    hits: tuple[Hit, ...]
    turns: tuple[Turn, ...]
    stop: float | None = None
    """The clip frame the cursor test that ended it was crossed at; None when its clip or the
    pair ended it, or no test of the cursor changed its answer on the tick."""
    travel: tuple[tuple[float, float], ...] = ()
    """The monster's travel by code, cumulative (x, z) every KEY_STEP frames of the step's clock:
    an AI frame counts KEY_STEP while the clip blends in and what the cursor advances after that.
    Each is where it stands as the clip frame there is drawn, the first what the AI frame that
    started the clip moved it. In the frame `along` says. Empty: none."""
    lift: tuple[float, ...] = ()
    """How much higher than the clip itself draws it, its height over rest is at each whole clip
    frame from `start` to the step's last, one more than the frames it covers; empty where it
    stands on the floor."""
    lunge: LungePath | None = None
    spreads: tuple[Spread, ...] = ()
    """The turns of a fixed total it makes."""
    code: tuple[int, ...] = ()
    """The yaw its code adds, but for `turns` and `spreads`: cumulative YAW units on the clock of
    `travel`. Empty: none."""
    aim: bool = False
    """`code` is the curve for an `aim` turn: its total is the angle its arm ends at, and the
    handler turns exactly the bearing."""
    held: int = 0
    """The AI frames the clip stood still blending in, of `ticks`."""
    speeds: tuple[tuple[float, float], ...] = ()
    """The clip's speed against normal from a clip frame on, where the handler sets one."""
    along: Along = "start"
    """The frame `travel` is in: the monster's own as the clip starts, its own as it turns
    (`facing`), turns toward the target included, or one with z toward where the target stands as
    the clip starts."""
    reached: float = 0.0
    """The clip frame its cursor had come to when it ended."""
    settles: int = 0
    """While it blends in it turns out the angle the pair before left, for as long as that says
    (`Walk.hand`), if that is at least this n; 0: it does not. `held` stands for one such blend, and
    `travel` and `code` begin after it."""
    still: bool = False
    """No clip moves the monster while it blends in."""
    slides: tuple[tuple[int, float, float], ...] = ()
    """With `settles`: (the least size of that angle, x, z), by the angle: what each AI frame of the
    blend moves the monster by at clip speed 1, along the world's axes, whatever n."""
    near: Near | None = None
    """How it ends earlier with the target near: the rest of it is for one far off."""
    rings: bool = False
    """It starts over at its end, till `near` ends it."""
    waits: int = 0
    """AI frames it stays at its clip's end."""
    look: float = 0.0
    """The share of each joint's reach the neck turns toward the target by in an AI frame
    (`brain.look`); 0: it does not."""
    launches: tuple[Launch, ...] = ()

    @property
    def speed(self) -> float:
        """The clip's speed against normal as the step starts."""
        return self.speed_at(self.start)

    def speed_at(self, frame: float) -> float:
        """The clip's speed against normal at its `frame`."""
        return next((speed for since, speed in reversed(self.speeds) if since <= frame), 1.0)


@dataclass(frozen=True)
class Note:
    """What a plan cannot say."""

    code: Literal["branch", "motion", "unresolved", "limit", "record", "look", "launch"]
    text: str


@dataclass(frozen=True)
class Plan:
    """A pair's default path through its handler."""

    pair: Pairs
    steps: tuple[Step, ...]
    leaves: tuple[Pairs, ...]
    """The pairs it hands over to, its end helpers' rest pairs included."""
    complete: bool
    """The handler ended, rather than the walk giving up."""
    notes: tuple[Note, ...] = ()
    alternatives: tuple[tuple[int, ...], ...] = ()
    """The clips of the other paths its branches could take."""
    reads: bool = False
    """A run asked for the bearing of the target (`ANGLE`, `SIDE`)."""
    bearing: int | None = None
    """The bearing it was walked at; None: not at one."""
    carried: int = 0
    """What it was entered with: a `carries` of the plan before it."""
    carries: int = 0
    """What it hands over to the pair it goes on to (`carried_by`); 0: nothing."""
    follows: bool = False
    """It goes by the clip the pair before it left playing."""
    stands: int | None = None
    """How it leaves the monster standing, the byte of the `Moveset.stance` it was walked in."""


class Arm(NamedTuple):
    """The bearings a handler plays one plan at."""

    arcs: tuple[tuple[int, int], ...]
    """Runs of buckets (lo, hi), 256ths of a turn to the left of the facing, both ends in."""
    plan: Plan
    """The plan, walked at `plan.bearing`."""


@dataclass(frozen=True)
class Settled:
    """Where a handler run for `Walk.settle` ended."""

    cells: Mapping[Cell, int]
    """The entity cells the handler stored."""
    left: bool
    """The handler handed over: it ended, rather than the walk giving up."""
    ticks: int
    """AI frames it ran."""
    undecided: tuple[int, ...]
    """The branches it met and could not decide, which fell through."""


def _numbers(args: tuple[int | None, ...]) -> tuple[int | None, ...]:
    """`args` without the addresses in the entity."""
    return tuple(None if isinstance(arg, Place) else arg for arg in args)


class _Asked(NamedTuple):
    """A call the walk asks about."""

    pc: int
    target: int
    args: tuple[int | None, ...]


class _Query(NamedTuple):
    """A test of the clip cursor or of the clip's end the handler made, to ask again later."""

    mode: int | None
    """The cursor gate's mode; None for the clip's end."""
    low: float = 0.0
    high: float = 0.0


@dataclass
class _Node:
    """A live attack node: the hit it makes and the clip frames it has left."""

    hit: Hit
    left: float | None
    """None while refreshed until killed."""


class _Mark(NamedTuple):
    """Where a run's monster is and how it stands."""

    pose: Pose = Pose(0.0, 0.0, 0.0)
    yaw: int = 0
    steered: int = 0
    """`Motion.steered`."""


@dataclass(frozen=True)
class _Way:
    """A walk to the target."""

    further: float
    """How much further than the target it goes."""
    began: int | None = None
    """The step of the pair it began in."""
    since: int = 0
    """The clip frame of that step it can first be over at, where it began within its clip."""


@dataclass
class _Step:
    clip: int
    blend: int | None
    start: float
    ticks: int = 0
    hits: list[Hit] = field(default_factory=list)
    launches: list[Launch] = field(default_factory=list)
    turns: list[tuple[Toward, float, float, bool]] = field(default_factory=list)
    """The turns toward the target, with the cursor before and after their AI frame, and whether
    the clip stood still in it, blending in."""
    origin: _Mark = field(default_factory=lambda: _Mark())
    """Where the monster was when it began."""
    elapsed: float = 0.0
    """The step's clock (`Step.travel`) at the handler's cursor, a loop's wraps counted."""
    held: int = 0
    trace: dict[float, Pose] = field(default_factory=dict)
    """The position after each AI frame by the clock of the clip frame it draws, x and z from
    `origin` in the frame of its yaw, y over rest."""
    rises: dict[float, tuple[float]] = field(default_factory=dict)
    """Its height over rest by the `elapsed` of the clip frame it is drawn at."""
    aloft: bool = False
    """The engine did not put it on the floor."""
    last: _Mark = field(default_factory=lambda: _Mark())
    """Where the last AI frame left it."""
    way: tuple[float, float] = (0.0, 0.0)
    """Its x and z travel so far, each AI frame's along the yaw it had by then."""
    ways: dict[float, tuple[float, float]] = field(default_factory=dict)
    """`way` after each AI frame, as `trace`."""
    kept: bool = False
    """It travelled along a yaw the handler kept."""
    leads: bool = False
    """It travelled along the yaw it had before the same AI frame turned it."""
    still: bool = False
    """No clip moves the monster while it blends in."""
    lunge: LungePath | None = None
    sight: int | None = None
    """The bearing of the target its lunge goes by."""
    later: int | None = None
    """The one it goes by in the last AI frame of its window."""
    reach: float | None = None
    """The distance of the target its lunge goes by."""
    spreads: list[Spread] = field(default_factory=list)
    looped: bool = False
    """Its clip has started over."""
    killed: dict[int, int] = field(default_factory=dict)
    """The AI frame the handler ended an attack in, by its place in `hits`."""
    stood: int = 0
    """AI frames that began with its clip over."""
    turned: int = 0
    """The YAW units the code added since the step began, but for the turning helpers'."""
    yaws: dict[float, int] = field(default_factory=dict)
    """`turned` after each AI frame, as `trace`."""
    speeds: list[tuple[float, float]] = field(default_factory=list)
    looks: list[float] = field(default_factory=list)
    """`Step.look` of each AI frame."""
    walks: _Way | None = None
    """`_Run.walk`, which it ends by."""

    @property
    def moves(self) -> Along:
        """The frame `ways` are in."""
        return "faced" if self.leads else "facing"

    @property
    def path(self) -> p3travel.Path:
        """Its travel in the monster's frame as it began."""
        return _path({at: (pose.x, pose.z) for at, pose in self.trace.items()})


class Visit(NamedTuple):
    """The target comes near for some AI frames of a run: from `since`, before `until`."""

    since: int
    until: int = MAX_TICKS
    distance: float = USUAL


@dataclass
class _Run:
    """One simulation: the clip cursor, the phase and what the handler did."""

    vector: dict[int, int]
    """How each branch the walk cannot decide goes: FALL, TAKEN, LOOPS or EXITS."""
    kin: Motion
    """The kinematic cells of the run."""
    trail: list[int] = field(default_factory=list)
    """Those branches, in the order the run met them."""
    steps: list[_Step] = field(default_factory=list)
    done: list[Step] = field(default_factory=list)
    ran: list[_Step] = field(default_factory=list)
    """What each of `done` was made from."""
    nodes: dict[int, _Node] = field(default_factory=dict)
    clip: int | None = None
    cursor: float = 0.0
    before: float = 0.0
    """`cursor` an AI frame ago."""
    ticks: int = 0
    leaves: tuple[Pairs, ...] = ()
    finished: bool = False
    """The run stopped, for whatever reason."""
    left: bool = False
    """The handler handed over: the run reached the end of the pair."""
    notes: list[Note] = field(default_factory=list)
    asked: list[tuple[_Query, bool]] = field(default_factory=list)
    """This tick's tests and their answers."""
    ended: bool = False
    """The clip-ended test answered yes this tick."""
    crossed: list[float] = field(default_factory=list)
    """The frames of the one-frame cursor gates that answered yes this tick."""
    played: bool = False
    """A clip started this tick."""
    health: float | None = None
    """The HP ratio the float tests of it are answered for."""
    moved: bool = False
    """A helper acted on, or a read of, the motion this tick: it cannot be skipped."""
    moving: int = 0
    """The AI frames so far that were."""
    plays: int = 0
    """The clip starts this tick's code has made so far."""
    marks: dict[int, _Mark] = field(default_factory=dict)
    """Where the monster was at each clip start of this tick, by call site."""
    events: list[tuple[int, p3motion.Event]] = field(default_factory=list)
    """What the helpers asked for this tick, with the clip starts that came before it."""
    own_places: set[int] = field(default_factory=set)
    """The calls that launched at the monster's own place."""
    bearing: int | None = None
    """Where the target is, YAW units to the left of the facing the run began with; None: not
    known."""
    distance: float = USUAL
    """How far off the target is, wherever the monster goes."""
    visit: Visit | None = None
    off: int | None = None
    """How far off the facing it stood when the run began; at every AI frame where it `circles`."""
    circles: bool = False
    drifts: bool = False
    """It stands a YAW unit further to the left each AI frame, and a unit further off."""
    earlier: int = 0
    """The clip the pair before it left playing; 0: not known."""
    follows: bool = False
    """The handler asked for that."""
    still: bool = False
    """The clip this AI frame started keeps the monster where it is while it blends in."""
    looked: dict[int, float] = field(default_factory=dict)
    """The clip's cursor by each AI frame that asked for the distance."""
    sought: dict[int, int] = field(default_factory=dict)
    """How far to the left the target stood by each AI frame that asked for its bearing."""
    turns: dict[int, p3seek.Descriptor] = field(default_factory=dict)
    """The clips the engine's turn started this tick, by call site."""
    began: tuple[float, bool] = 0.0, False
    """Where the clip `started` stands, and whether it blends in."""
    away: bool | None = None
    """Whether the engine's turn it is in goes away from the target; None: to neither."""
    walk: _Way | None = None
    """The walk to the target it is on; None: on none, or it has come there and goes on."""
    walked: bool = False
    """It has walked to the target, if only to find itself there."""
    came: int | None = None
    """The step it came there in."""
    started: int | None = None
    """The clip this AI frame started by its id."""
    read: bool = False
    """The handler asked for the bearing."""
    ranged: bool = False
    """The handler asked for the distance."""
    blend: int = 0
    """The playing clip's blend."""
    held: int = 0
    """The AI frames the playing clip still stands still, blending in."""
    stance: Cell | None = None
    """The cell that says how the monster stands."""

    @property
    def stands(self) -> int | None:
        """How the monster stands now."""
        return None if self.stance is None else self.cells.get(self.stance)

    @property
    def current(self) -> _Step | None:
        return self.steps[-1] if self.steps else None

    @property
    def cells(self) -> dict[Cell, int]:
        """The entity cells the handler stored."""
        return self.kin.words

    def tell(self) -> None:
        """Take what a helper asked the motion for."""
        self.events += [(self.plays, event) for event in self.kin.events]
        self.kin.events.clear()

    def mark(self) -> _Mark:
        """Where the monster is, without the height this frame's `LIFT` added."""
        return _Mark(self.kin.before_hand_over(), self.kin.yaw, self.kin.steered)


@dataclass
class _World:
    """The run a helper of the engine asks (`p3seek.World`), called at `pc`."""

    walk: Walk
    run: _Run
    pc: int

    @property
    def away(self) -> bool | None:
        return self.run.away

    @away.setter
    def away(self, away: bool | None) -> None:
        self.run.away = away

    @property
    def mem(self) -> Memory:
        return self.walk.moveset.ovl

    @property
    def kin(self) -> Motion:
        return self.run.kin

    def gate(self, mode: int | None, low: float = 0.0, high: float = 0.0) -> bool:
        """No for a clip that has just started: it stands still, blending in."""
        if self.run.started is not None:
            return False
        return bool(self.walk._ask(self.run, _Query(mode, low, high)))

    def bearing(self) -> int | None:
        self.run.read = True
        return self.run.bearing

    def distance(self) -> float:
        return self.run.distance

    def play(self, clip: p3seek.Descriptor) -> None:
        run, length = self.run, self.walk.lengths.get(clip.clip)
        run.tell()
        run.marks[self.pc], run.turns[self.pc] = run.mark(), clip
        run.plays += 1
        run.started, run.still = clip.clip, bool(clip.mode & STILL)
        run.kin.turn_over(float(clip.start))
        run.kin.end = None if length is None else float(length.frames)


class Walk:
    """The pairs of one MHP3rd overlay, read by running their handlers."""

    def __init__(
        self,
        moveset: Moveset,
        hits: Hits,
        lengths: Mapping[int, Length],
        step: float = STEP_FRAMES,
        *,
        facts: Mapping[Cell, int] | None = None,
    ) -> None:
        """`facts` are the values entity cells (offset, width) hold when a run starts."""
        self.moveset, self.hits, self.lengths, self.step = moveset, hits, lengths, step
        self.facts = {**moveset.facts, **(facts or {})}
        self.stance: Cell | None = None
        """The cell that says how the monster stands, where that is among `facts` (`standing`)."""
        self._standing: dict[int, Walk] = {}
        self._walker = Walker(
            moveset.code,
            WATCH,
            depth=4,
            guards=False,
            args=ARGS,
            pointers={GLOBALS: {GLOBAL_WORD: GLOBAL_540}},
            rotations={p3motion.ROT_Y: p3motion.rotated},
            asks=ANSWERS,
            counts=True,
            max_paths=512,
        )
        self._linking = frozenset(
            instruction.vram for instruction in moveset.code if instruction.doesLink()
        )
        """The calls that are no tail call."""
        self._held: Pair | None = None
        """The pair whose AI frames the walker holds: the runs of one pair share most of them."""
        self._plans: dict[tuple[Pair, int | None, int], Plan] = {}
        self._idle: dict[Pair, set[tuple[int, int]]] = {}
        """The branches, and how they went, that changed nothing in a pair's first plan: its plans
        by bearing and by what it is handed do not try them again."""
        self._probes: dict[tuple[object, ...], _Run] = {}
        """The runs of `_probe` by its arguments."""
        self._entries: dict[tuple[Pair, int], dict[Cell, int]] = {}
        self._hands: dict[tuple[object, ...], tuple[int, ...]] = {}
        self._ranges: dict[Pair, tuple[tuple[int, Near | None], ...]] = {}
        """What `_nears` found."""
        self._walkers: set[Pair] = set()
        """The pairs found so far that walk to the target."""
        self._reaches: set[int] = set()
        """The distances a target found so far is near at."""
        self._edges: set[int] = set()
        """The angles left at which a slide found so far changes."""
        self._armed: dict[int | None, list[tuple[tuple[object, ...], tuple[Arm, ...]]]] = {}
        self._hook = self._hook_function()
        self._hook_walker = Walker(
            moveset.code,
            SPAWNERS,
            follow=_wrappers(moveset.code),
            depth=1,
            guards=False,
            args=ARGS,
            asks=ANSWERS,
            max_paths=512,
        )

    @classmethod
    def from_monster(
        cls, extracted: Extracted, monster: int, anim: bytes, slot: int = 0, **options: Any
    ) -> Walk:
        """The walk of MHP3rd monster `monster`'s overlay in `slot`, with the clips of its
        animation file `anim` (the lengths its handlers' tests are answered from); `options` are
        `__init__`'s `facts`."""
        found = Species.read(extracted).slots.get(monster, ())
        if slot >= len(found):
            raise ValueError(f"monster {monster} has {len(found)} slots, not {slot + 1}")
        moveset = _moveset(extracted, found[slot].file, monster)
        clips = motion.moveset(anim)
        lengths = {
            clip_id: Length(
                motion.frames(clip),
                bool(clip.loop),
                motion.places(clip, 0, 1),
                clip.loop_start,
                (motion.places(clip, 0, 0), motion.places(clip, 0, 2)),
                tuple(motion.places(clip, 1, axis) for axis in range(3)),
            )
            for clip_id, clip in clips.items()
        }
        return cls(moveset, Hits.read(moveset.ovl, found[slot].addr), lengths, **options)

    def _hook_function(self) -> int | None:
        vtable = self.moveset.vtable
        if vtable is None:
            return None
        function = self.moveset.ovl.u32(vtable + HOOK)
        return function if function in self.moveset.code.text else None

    def again(self) -> Walk:
        """This walk with what it ran, for another derivation: which pairs share their arms goes by
        the order they are asked in, so that starts over."""
        other = copy.copy(self)
        other._armed = {}
        return other

    def standing(self, stance: p3moveset.Stance, value: int) -> Walk:
        """The walk of the same monster as it stands with `value` in the cell of `stance`; what one
        ran, the next has."""
        if value not in self._standing:
            facts = {**self.facts, stance.cell: value}
            made = Walk(self.moveset, self.hits, self.lengths, self.step, facts=facts)
            made.stance = stance.cell
            self._standing[value] = made
        return self._standing[value].again()

    # --- the plan ---

    def plan(self, pair: Pair, bearing: int | None = None, carried: int = 0) -> Plan:
        """The default path through `pair`'s handler. Every branch the walk cannot decide falls
        through; then each is tried alone another way (`BRANCHES`). The outcome that spawns the
        most attacks wins, then the one that plays the fewest clips, then the first tried.

        With a `bearing` (YAW units, the target to the left of the facing) the handler's reads of
        the target's bearing are answered. `carried` is what the pair before it hands over
        (`Plan.carries`)."""
        key = pair, bearing, carried
        if key not in self._plans:
            plan, nears = self._plan(pair, bearing, carried), self._nears(pair)
            steps = [
                replace(step, near=near[1])
                if near and near[0] == step.clip and step.near is None
                else step
                for step, near in zip_longest(plan.steps, nears[: len(plan.steps)])
            ]
            self._plans[key] = replace(plan, steps=tuple(steps))
        return self._plans[key]

    def _plan(self, pair: Pair, bearing: int | None, carried: int) -> Plan:
        entry_pair = (pair.main, pair.sub)
        if pair.handler is None or self.moveset.tick_entry is None:
            return Plan(
                entry_pair, (), (), False, (Note("unresolved", "it has no handler of its own"),)
            )
        first = self._run(pair, {}, bearing=bearing, carried=carried)
        runs = [first]
        tries = [(pc, how) for how in BRANCHES for pc in first.trail][: MAX_RUNS - 1]
        found, idle = self._idle.get(pair), set[tuple[int, int]]()
        for pc, how in tries:
            if found is not None and (pc, how) in found:
                continue
            vector = {**first.vector, pc: how}
            runs.append(self._run(pair, vector, bearing=bearing, carried=carried))
            if _outcome(runs[-1]) == _outcome(first):
                idle.add((pc, how))
        self._idle.setdefault(pair, idle)
        best = min(runs, key=lambda run: (not run.left, -_spawns(run), len(run.done)))
        chain = tuple(step.clip for step in best.done)
        others: list[tuple[int, ...]] = []
        for run in runs:
            other = tuple(step.clip for step in run.done)
            if run.left and other != chain and other not in others:
                others.append(other)
        notes = list(best.notes)
        notes += [
            Note("branch", f"the branch at 0x{pc:08X} {BRANCHES[how]}")
            for pc, how in best.vector.items()
            if how != FALL
        ]
        if len(first.trail) * len(BRANCHES) >= MAX_RUNS:
            notes.append(Note("limit", f"only {len(tries)} runs of its branches were tried"))
        notes += self._launched_elsewhere(pair, best, bearing, carried)
        reads = any(run.read for run in runs)
        plan = Plan(
            entry_pair,
            _ringed(best),
            best.leaves,
            best.left,
            tuple(notes),
            tuple(others),
            reads,
            bearing,
            carried,
            carried_by(best),
            any(run.follows for run in runs),
            best.stands,
        )
        if bearing is not None or not any(step.spreads for step in plan.steps):
            return plan
        probes = [self._probe(pair, bucket, carried, True) for bucket in SAMPLES] if reads else []
        return _spread_by(plan, probes)

    def _launched_elsewhere(
        self, pair: Pair, best: _Run, bearing: int | None, carried: int
    ) -> list[Note]:
        """What `best` launches instead for a target in another of the species' `BAND`."""
        usual = _launched(best)
        if not (usual and best.ranged and self.hits.bands):
            return []
        notes: list[Note] = []
        for far in self.moveset.code.mem.unpack(BAND, self.hits.bands):
            run = self._run(pair, best.vector, bearing=bearing, carried=carried, distance=far)
            sent = _launched(run)
            if sent != usual:
                usual = sent
                text = f"it launches {', '.join(sent) or 'nothing'} from {far:g} away on: left out"
                notes.append(Note("launch", text))
        return notes

    def _probe(
        self,
        pair: Pair,
        bucket: int,
        carried: int = 0,
        circles: bool = False,
        distance: float | None = None,
        yaw: int = 0,
        drifts: bool = False,
    ) -> _Run:
        """The default run with the target at `bucket`. One that `circles` stays there as the
        monster turns, which tells what a later clip makes of the angle: a hunter that stands
        still is in front once a turn has come to him. One that `drifts` tells the AI frame a
        bearing was read in."""
        key = pair, bucket, carried, circles, distance, yaw, drifts
        if key not in self._probes:
            self._probes[key] = self._run(
                pair,
                {},
                bearing=_bearing_of(bucket),
                carried=carried,
                circles=circles,
                distance=distance,
                yaw=yaw,
                drifts=drifts,
            )
        return self._probes[key]

    # --- the target's distance ---

    def _usual(self, pair: Pair) -> float:
        """How far off the target is in the runs of `pair` that do not say."""
        nears = self._nears(pair)
        return FAR if pair in self._walkers or any(near for _, near in nears) else USUAL

    def _nears(self, pair: Pair) -> tuple[tuple[int, Near | None], ...]:
        """Each clip `pair` plays for a far target, and how a near one ends it earlier; empty where
        a near target makes any other difference, or none."""
        if pair not in self._ranges:
            self._ranges[pair] = ()

            def run(distance: float, visit: Visit | None = None) -> _Run:
                return self._run(pair, {}, bearing=256 * NEAR, distance=distance, visit=visit)

            close = run(USUAL)
            if close.walked:
                self._walkers.add(pair)
                return ()
            far = run(FAR) if close.ranged else close
            if _cut(close, far) is not None:
                found = [self._near(run, far, index) for index in range(len(far.done))]
                if any(found):
                    clips = (step.clip for step in far.done)
                    self._ranges[pair] = tuple(zip(clips, found, strict=True))
        return self._ranges[pair]

    def _near(self, run: Callable[..., _Run], far: _Run, index: int) -> Near | None:
        """How step `index` of `far` ends earlier with the target near: walked with one that comes
        near at one AI frame or another, which tells the frames the handler looks at that and how
        many of them it lets pass, and at one distance or another."""
        begin = sum(step.ticks for step in far.done[:index])
        step = far.done[index]

        def ending(since: int, until: int = MAX_TICKS, off: float = USUAL) -> int | None:
            """The AI frame it ends in with the target near in these; None as for a far one."""
            ran = run(FAR, Visit(since, until, float(off)))
            if _cut(ran, far) != index:
                return None
            return begin + ran.done[index].ticks

        # from after the play, whose AI frame may keep the distance to go by
        after = begin + 1
        first = ending(after)
        if first is None:
            return None
        gates: list[int] = []
        since, now = after, first
        frames: list[int] = []
        while len(frames) <= NEAR_FRAMES:
            low, high = since, now + 1
            while high - low > 1:
                middle = (low + high) // 2
                low, high = (middle, high) if ending(middle) == now else (low, middle)
            if low not in far.looked:
                return None
            frame = round(min(far.looked[low] + self.step, self.lengths[step.clip].frames))
            if frame in frames:
                break
            gates.append(low)
            frames.append(frame)
            later = ending(high)
            if later is None:
                break
            since, now = high, later
        if first not in gates or len(frames) > NEAR_FRAMES:
            return None
        outside = [known for known in self._reaches if ending(after, off=known) is None]
        reach = next((known for known in outside if ending(after, off=known - 1) == first), 0)
        if not reach:
            low, reach = round(USUAL), round(FAR)
            while reach - low > 1:
                middle = (low + reach) // 2
                low, reach = (low, middle) if ending(after, off=middle) is None else (middle, reach)
            self._reaches.add(reach)
        rest = run(FAR, Visit(after)).done[index + 1 :]
        return Near(
            tuple(frames),
            reach,
            ends=not rest and index + 1 < len(far.done),
            once=ending(after, gates[0]) == first,
            past=run(2 * FAR).done[index].ticks != step.ticks,
            lets_pass=gates.index(first),
        )

    def settle(self, pair: Pair, health: float | None = None) -> Settled:
        """`pair`'s handler run to its end on the default path, with the float tests of the HP
        ratio against a constant answered for `health` (the branches it cannot decide fall through):
        the cells where it stopped."""
        run = self._run(pair, {}, health)
        return Settled(dict(run.cells), run.left, run.ticks, tuple(run.trail))

    # --- the arms ---

    def arms(self, pair: Pair, base: Plan | None = None) -> tuple[Arm, ...]:
        """`_arms` with every length against the species' own size: a move's are scaled by the
        monster's (`_unsized`)."""
        size = self.hits.size
        return tuple(Arm(arm.arcs, _unsized(arm.plan, size)) for arm in self._arms(pair, base))

    def _arms(self, pair: Pair, base: Plan | None) -> tuple[Arm, ...]:
        """The plans `pair`'s handler plays by the target's bearing, entered as `base` was: where it
        asks for it, the handler is walked with the target at every 45 degrees, each change of plan
        found to a bucket (1/256 of a turn, `BUCKETS`) by bisection, and the runs of buckets that
        play one plan are an arm. Plans are compared by their clips, where they start and stop,
        where they hand over to, and whether the first clip's turn by code goes by the bearing. A
        handler that never asks has one arm, its plan walked with no bearing (`base`, if the caller
        has it). An arm's plan is walked at the middle of its widest run, or near the facing where
        there is one arm; where it turns by code, a second bearing in the run tells a turn that goes
        by the bearing (the curve scaled to it) from one that does not.

        Pairs of one handler that differ in what they hand over to alone (the wrappers of a turn,
        each leading to another pair) walk alike at every bearing sampled: they share the arms."""
        base = base if base is not None else self.plan(pair)
        carried = base.carried
        whole = ((0, BUCKETS - 1),)
        if pair.handler is None or self.moveset.tick_entry is None:
            return (Arm(whole, _paced(base)),)
        if not base.reads:
            ranged = self._probe(pair, NEAR, carried, True).ranged
            told = self._travelled(base, pair, (NEAR,), NEAR) if ranged else base
            return (Arm(whole, _paced(told)),)

        def probe(bucket: int) -> _Run:
            return self._probe(pair, bucket, carried)

        turns = any(_turned(probe(bucket)) for bucket in SAMPLES)

        def signature_at(bucket: int) -> tuple[object, ...]:
            run = probe(bucket)
            goes = turns and (self._follows(pair, carried, bucket) or _side(_turned(run)))
            return *_signature(run), goes

        seen = tuple((tuple(probe(bucket).done), probe(bucket).left) for bucket in SAMPLES)
        if len({signature_at(bucket) for bucket in SAMPLES}) == 1:
            return (Arm(whole, self._told(pair, carried, *whole, whole)),)
        for earlier, held in self._armed.get(pair.handler, []):
            if earlier == seen:
                return tuple(_rehanded(arm, pair, probe) for arm in held)
        edges = [0]
        between = [*zip(SAMPLES, SAMPLES[1:], strict=False)][::-1]
        while between:
            low, high = between.pop()
            if signature_at(low) == signature_at(high):
                continue
            if high - low == 1:
                edges.append(high)
                continue
            mid = (low + high) // 2
            between += [(mid, high), (low, mid)]
        spans = [(low, high - 1) for low, high in zip(edges, [*edges[1:], BUCKETS], strict=True)]
        groups: dict[tuple[object, ...], list[tuple[int, int]]] = {}
        for span in spans:
            groups.setdefault(signature_at(span[0]), []).append(span)
        planned: dict[tuple[object, ...], Arm] = {}
        for arcs in groups.values():
            told = self._told(pair, carried, _widest(arcs), arcs)
            same = planned.get(key := _plan_signature(told), Arm((), told))
            wider = same if same.arcs and _wide(same.arcs) >= _wide(arcs) else Arm((), told)
            planned[key] = Arm(tuple(sorted((*same.arcs, *arcs))), wider.plan)
        out = tuple(planned.values())
        if len(out) == 1:
            out = (Arm(whole, self._told(pair, carried, *whole, whole)),)
        self._armed.setdefault(pair.handler, []).append((seen, out))
        return out

    def parting(self, pair: Pair, arms: Sequence[Arm]) -> list[tuple[int, int, int]] | None:
        """`arms`, by number, over the buckets the target stands in as the handler hands over; None
        unless they differ in what they hand over to alone, and it asks for the bearing then."""
        if len({arm.plan.steps for arm in arms}) > 1:
            return None

        carried = arms[0].plan.carried

        def edge(low: int) -> tuple[_Run, _Run]:
            """The runs of two bearings beside each other told as the bucket before `low` and as
            `low` are; those of the two buckets where both are told alike."""
            under, over = _bearing_of(low) - BUCKET, _bearing_of(low)
            before = self._probe(pair, (low - 1) % BUCKETS, carried)
            after = self._probe(pair, low, carried)
            while over - under > 1 and before.leaves != after.leaves:
                middle = (under + over) // 2
                run = self._run(pair, {}, bearing=signed16(middle), carried=carried)
                if run.leaves == before.leaves:
                    under, before = middle, run
                else:
                    over, after = middle, run
            return before, after

        starts = []
        for low, index in sorted(
            (low, index) for index, arm in enumerate(arms) for low, _ in arm.arcs
        ):
            sides = edge(low)
            if any(not run.left or [*run.sought] != [run.ticks] for run in sides):
                return None
            last, first = (run.sought[run.ticks] for run in sides)
            middle = last + ((first - last) % (2 * HALF) + 1) // 2
            starts.append((round(middle / BUCKET) % BUCKETS, index))
        starts.sort()
        ends = [*(low for low, _ in starts[1:]), BUCKETS]
        out = [(low, end - 1, index) for (low, index), end in zip(starts, ends, strict=True)]
        first_low, wrapped = starts[0][0], starts[-1][1]
        return [*([(0, first_low - 1, wrapped)] if first_low else []), *out]

    def _follows(self, pair: Pair, carried: int, bucket: int) -> bool:
        """Whether what the first clip turns by code at `bucket` goes by the bearing: it is another
        a bucket or a few beside it, on the same side."""
        run = self._probe(pair, bucket, carried)
        for apart in (1, 2, 4):
            beside = self._probe(pair, bucket ^ apart, carried)
            if _signature(beside) == _signature(run):
                return abs(_turned(beside) - _turned(run)) > 128 * apart
        return False

    def _beside(self, pair: Pair, carried: int) -> tuple[int, int]:
        """The two buckets a handler with one arm is walked at: to the left of the facing, or to
        the right where its first clip only comes to a target there, one that turns that way
        always."""

        def comes(bucket: int) -> bool:
            run = self._probe(pair, bucket, carried)
            return p3motion.near(_turned(run), run.off or 0)

        right = not comes(NEAR) and comes(BUCKETS - NEAR)
        return (BUCKETS - NEAR, BUCKETS - 2 * NEAR) if right else (NEAR, 2 * NEAR)

    def _told(
        self, pair: Pair, carried: int, span: tuple[int, int], arcs: Sequence[tuple[int, int]]
    ) -> Plan:
        """The plan `pair` plays in the buckets `arcs`, walked in `span`, one of them, and told by
        the bearing."""
        low, high = span
        if span == (0, BUCKETS - 1):
            walked, alt = self._beside(pair, carried)
        else:
            walked = (low + high) // 2
            alt = low if walked - low >= high - walked else high
        plan = self._settling(pair, carried, span) or self.plan(pair, _bearing_of(walked), carried)
        told = [
            [self._probe(pair, bucket, carried, circles) for bucket in (walked, alt)]
            for circles in (False, True)
        ]
        plan = _aimed(plan, span, told[0], told[1])
        inside = {alt, walked}.union(
            bucket for bucket in SAMPLES if any(first <= bucket <= last for first, last in arcs)
        )
        buckets = sorted(inside)
        plan = _spread_by(plan, [self._probe(pair, bucket, carried, True) for bucket in buckets])
        return _paced(self._travelled(self._sighted(plan, pair, walked), pair, buckets, walked))

    def _sighted(self, plan: Plan, pair: Pair, walked: int) -> Plan:
        """`plan` with each lunge told where it takes the target from: the bearing
        (`LungePath.sight`), the distance at a clip frame of its own (`LungePath.at`)."""
        steps, notes, starts = list(plan.steps), list(plan.notes), [0]
        for index, step in enumerate(plan.steps):
            starts.append(starts[-1] + step.ticks)
            if step.lunge is None:
                continue
            run = self._probe(pair, walked, plan.carried, distance=FAR, drifts=True)
            ran = run.ran[index] if _plays(run, index, step.clip) else None
            if ran is None or ran.sight is None or ran.reach is None:
                continue
            read, seen = signed16(ran.sight - _bearing_of(walked)), round(ran.reach - FAR)
            kept = read < starts[index]
            if kept and (not index or read < starts[index - 1]):
                text = f"clip {step.clip}: its lunge goes along a bearing it cannot say"
                notes.append(Note("motion", text))
            at = run.looked.get(seen, 0.0) + self.step if seen > starts[index] else 0.0
            sight: Sight = "kept" if kept else "start" if ran.later == ran.sight else "now"
            steps[index] = replace(step, lunge=replace(step.lunge, sight=sight, at=at))
        return replace(plan, steps=tuple(steps), notes=tuple(notes))

    def _settling(self, pair: Pair, carried: int, span: tuple[int, int]) -> Plan | None:
        """The plan of a pair that turns out what the pair before left; None where it does not, or
        where `span` has no target ahead."""
        ahead = 0 if span[0] == 0 else BUCKETS - 1 if span[1] == BUCKETS - 1 else None
        if not carried or ahead is None:
            return None
        beside = self._probe(pair, ahead + NEAR if ahead == 0 else ahead - NEAR, carried)
        handed = _handed(self.plan(pair, _bearing_of(ahead), carried), beside)
        if handed is None:
            return None
        first = replace(
            handed.steps[0],
            settles=self._least_share(pair, beside, carried),
            slides=self._slides(pair, carried),
        )
        return replace(handed, steps=(first, *handed.steps[1:]))

    def _travelled(self, plan: Plan, pair: Pair, buckets: Sequence[int], walked: int) -> Plan:
        """`plan` with each step's travel in the frame it is one path in for a target at any of
        `buckets`, and what it makes of a near one, told at `walked`, as a lunge."""

        def run(bucket: int, distance: float | None, yaw: int = 0) -> _Run:
            return self._probe(pair, bucket, plan.carried, True, distance, yaw)

        ranged = any(run(bucket, None).ranged for bucket in buckets)
        far = FAR if ranged else None
        steps, notes = [], list(plan.notes)
        for index, step in enumerate(plan.steps):
            twins = [run(bucket, far) for bucket in buckets]
            twins = [twin for twin in twins if _plays(twin, index, step.clip)]
            if step.settles or step.along != "start" or not twins:
                steps.append(step)
                continue
            found = _frame(twins, index)
            if found is not None and found[0] == "target_z":
                beside = run(walked, far, QUARTER)
                shown = p3travel.placed(found[1], "target_z", beside.off or 0, QUARTER)
                if not _plays(beside, index, step.clip) or not p3travel.same(
                    shown, beside.ran[index].path
                ):
                    found = None
            if found is None:
                text = (
                    f"clip {step.clip}: its travel by code goes by the bearing as none it can say"
                )
                notes.append(Note("motion", text))
                steps.append(step)
                continue
            step = replace(step, along=found[0], travel=found[1])
            if ranged and _plays(run(walked, far), index, step.clip):
                close = {
                    distance: run(walked, distance).ran[index].path
                    for distance in CLOSE
                    if _plays(run(walked, distance), index, step.clip)
                }
                extra = p3travel.nearer(close, run(walked, far).ran[index].path)
                if extra:
                    lunge = p3travel.lunge_of(
                        extra, found[0], _bearing_of(walked), step.start - KEY_STEP * step.held
                    )
                    if lunge is None or step.lunge is not None:
                        text = (
                            f"clip {step.clip}: what its travel makes of the distance is left out"
                        )
                        notes.append(Note("motion", text))
                    else:
                        step = replace(step, lunge=lunge)
                        if not close.get(0.0, step.travel):
                            whole = replace(lunge, base=0.0)
                            step = replace(step, travel=(), lunge=whole)
            steps.append(step)
        return replace(plan, steps=tuple(steps), notes=tuple(notes))

    def _least_share(self, pair: Pair, beside: _Run, carried: int) -> int:
        """The least n a follower turns out the angle at, given that it does at `carried`'s: below
        it the donor blends the clip in and leaves the angle."""
        least = hand_blend(carried) // 2
        for share in range(least - 1, 0, -1):
            run = self._run(pair, {}, bearing=beside.bearing, carried=carried & ~0xF | share)
            if not run.done or not any(run.done[0].code[: run.done[0].held + 1]):
                break
            least = share
        return least

    def _slides(self, pair: Pair, carried: int) -> tuple[tuple[int, float, float], ...]:
        """What a follower slides by while it blends in, by the size of the angle left
        (`Step.slides`): walked at the middle of every 30 degrees of it, each change found by
        bisection, one of an earlier pair's edges first."""

        def slide(angle: int) -> tuple[float, float]:
            run = self._run(pair, {}, bearing=angle, carried=carried)
            held, path = (run.done[0].held, run.ran[0].path) if run.done else (0, ())
            if not 0 < held < len(path):
                return 0.0, 0.0
            (x, z), (start_x, start_z) = path[held], path[0]
            frames = held * run.done[0].speed
            return round((x - start_x) / frames, 2), round((z - start_z) / frames, 2)

        middles = [(2 * index + 1) * HALF // 12 for index in range(6)]
        low, held = 0, slide(middles[0])
        found = []
        for high in middles:
            now = slide(high)
            if now != held:
                edges = (edge for edge in self._edges if low < edge <= high)
                edge = next((at for at in edges if slide(at - 1) == held and slide(at) == now), 0)
                if not edge:
                    edge = high
                    while edge - low > 1:
                        middle = (low + edge) // 2
                        low, edge = (middle, edge) if slide(middle) == held else (low, middle)
                    self._edges.add(edge)
                found.append((edge, *now))
                held = now
            low = high
        return tuple(found)

    def hand(self, plan: Plan) -> tuple[int, ...]:
        """How long the pair `plan` hands over to blends in, by the angle to the target `plan`
        leaves: `hand_blend` halved, for each of `HANDS` equal steps of it up to half a turn.
        Empty where it hands nothing over.

        The handler is walked with the target moved, once it has begun, to where it leaves each
        angle."""
        pair = self.moveset.pairs.get(plan.pair)
        if pair is None or not plan.carries:
            return ()
        if plan.bearing is None:
            return (hand_blend(plan.carries) // 2,) * HANDS
        key = pair.handler, plan.bearing, plan.carries, plan.steps
        if key not in self._hands:
            ended = self._run(pair, {}, bearing=plan.bearing).kin.yaw
            blends = []
            for step in range(HANDS):
                left = (2 * step + 1) * HALF // (2 * HANDS)
                run = self._run(pair, {}, bearing=plan.bearing, later=signed16(ended + left))
                blends.append(hand_blend(run.cells.get(CARRIED, 0)) // 2)
            self._hands[key] = tuple(blends)
        return self._hands[key]

    def _run(
        self,
        pair: Pair,
        vector: dict[int, int],
        health: float | None = None,
        bearing: int | None = None,
        carried: int = 0,
        later: int | None = None,
        circles: bool = False,
        distance: float | None = None,
        yaw: int = 0,
        drifts: bool = False,
        visit: Visit | None = None,
    ) -> _Run:
        """One simulation of a monster that faces `yaw`; `later` is where the target has moved to
        from the second AI frame on."""
        tick = self.moveset.tick_entry
        assert tick is not None
        if pair != self._held:
            self._walker.forget()
            self._held = pair
        kin = Motion(self.moveset.ovl, rate=self.step, hover=self.hits.hover, size=self.hits.size)
        kin.words.update({(PHASE, 1): 0, **self._entry(pair, carried), **self.facts})
        kin.words[YAW] = yaw or kin.yaw
        if carried:
            kin.cells[ANGLE_SHARE] = 0.0
        if bearing is not None:
            kin.target = bearing
        run = _Run(
            dict(vector),
            kin,
            health=health,
            bearing=bearing,
            distance=self._usual(pair) if distance is None else distance,
            visit=visit,
            off=bearing,
            circles=circles,
            drifts=drifts,
            earlier=clip_before(carried),
            stance=self.stance,
        )
        decide = self._decider(run)
        main, sub = self.dispatched((pair.main, pair.sub))
        dispatched = known({p3moveset.MAIN: main, p3moveset.SUB: sub})
        while run.ticks < MAX_TICKS:
            run.ended = run.played = run.moved = False
            run.crossed, run.asked = [], []
            run.plays, run.marks, run.events = 0, {}, []
            self._begin(run)
            before, place, moving = dict(run.cells), run.kin.place, dict(run.kin.cells)
            sites = self._walker.run(
                tick, None, {**run.cells, **dispatched}, decide, run.kin.cells, run.cells
            )
            run.moved |= run.kin.place != place  # with no helper, by its own arithmetic
            for cell in (YAW, (PHASE, 1)):  # a store of a value it does not know changes neither
                run.cells.setdefault(cell, before[cell])
            if self._hook is not None and run.clip is not None:
                sites += self._hook_walker.run(self._hook, None, self.moveset.facts, decide)
            rate = run.kin.cells.pop(LOOK_RATE, USUAL_RATE)
            look = rate if run.cells.pop((LOOK, 1), 0) else 0.0
            self._apply(run, sites)
            self._sample(run, look)
            if run.finished:
                break
            if later is not None:
                run.bearing = run.kin.target = later
            run.moving += run.moved and run.walk is None
            if run.moving > MAX_MOVED:
                run.notes.append(Note("limit", f"the handler moved the monster {MAX_MOVED} frames"))
                break
            if run.current is None and not sites:
                run.notes.append(Note("unresolved", "the handler plays no clip"))
                break
            still = run.cells == before and not run.played and not run.moved and not run.held
            still = still and run.kin.cells == moving  # not at rest at the top of a jump
            self._advance(run, 1)
            if still and _neutral(sites):
                self._skip(run)
        else:
            run.notes.append(Note("limit", f"the handler ran {MAX_TICKS} frames without ending"))
        self._close(run)
        return run

    def _entry(self, pair: Pair, carried: int) -> dict[Cell, int]:
        """The cells the species stores as `pair` is entered with `carried`."""
        if (pair, carried) not in self._entries:
            vtable = self.moveset.vtable
            left = hand_blend(carried) if carried & LEFT else 0
            cells = {**UNCARRIED, CARRIED: carried & 0xFF, LAST_BLEND: left}
            function = None if vtable is None else self.moveset.ovl.u32(vtable + ENTERED)
            if function is not None and function in self.moveset.code.text:
                main, sub = self.dispatched((pair.main, pair.sub))
                seed = seed_of({"a1": main, "a2": sub})
                self._walker.run(
                    function, seed, {**self.moveset.facts, **cells}, _entering, {}, cells
                )
            self._entries[pair, carried] = cells
        return self._entries[pair, carried]

    def dispatched(self, pair: Pairs) -> Pairs:
        """The pair the tick dispatches `pair` as: the one the species translator rewrites it to."""
        destinations = self.moveset.translator.get(pair, frozenset())
        return next(iter(destinations)) if len(destinations) == 1 else pair

    # --- the world the walk answers from ---

    def _decider(self, run: _Run) -> Decide:
        def decide(pc: int, target: int | None, args: tuple[int | None, ...]) -> int | float | None:
            if target is None:
                return self._branch(run, pc)
            if target not in TAILED and pc not in self._linking:
                return None  # a tail call: only the motion is told of those
            places = args if target in PLACED | {DISTANCE, REACH} else _numbers(args)
            return ANSWERS[target](self, run, _Asked(pc, target, places))

        return decide

    def _blending(self, run: _Run, asked: _Asked) -> int:
        return int(run.held > 0)

    def _calm(self, run: _Run, asked: _Asked) -> int:
        return 0

    def _nobody(self, run: _Run, asked: _Asked) -> int:
        """MHFU has no bite that holds a hunter."""
        return NOBODY

    def _here(self, run: _Run, asked: _Asked) -> int:
        return 1

    def _long(self, run: _Run, asked: _Asked) -> float:
        """The frames of the clip a pair starts at a frame carried over: more than that frame."""
        return math.inf

    def _clip_ended(self, run: _Run, asked: _Asked) -> int | None:
        return self._ask(run, _Query(None))

    def _landed(self, run: _Run, asked: _Asked) -> int:
        cells = run.kin.cells
        return int(cells.get(p3motion.Y, 0.0) <= cells.get(p3motion.GROUND, 0.0))

    def _clip(self, run: _Run, asked: _Asked) -> int:
        """The clip playing now: one the same AI frame has just started, if any; before its first
        the one the pair before it left."""
        run.follows = run.follows or (run.clip is None and run.started is None)
        return next((clip for clip in (run.started, run.clip) if clip is not None), run.earlier)

    def _seeks(self, run: _Run, asked: _Asked) -> int | None:
        """The engine's own turn or walk to the target."""
        run.moved = True
        world, args = _World(self, run, asked.pc), asked.args
        record, second, flags, offset = (
            args[slot] for slot in (MODE, p3motion.A2, p3motion.A3, p3motion.T0)
        )
        if asked.target == p3seek.WALK:
            further = float_of(args[F12] or 0)
            p3seek.walk(world, record or 0, further)
            run.walk, run.came = _Way(further), None
            return None
        if asked.target == p3seek.WALK_STEP:
            there = p3seek.walk_step(world, record or 0, (second or 0) & 0xFFFF)
            run.tell()
            run.walked = run.walked or run.walk is not None
            if run.walk is not None and run.current is not None:
                run.current.walks = run.walk
                if there and run.came is None:
                    run.came = len(run.done)
            return there
        if record is None:
            run.kin.lost = run.kin.lost or "the record it turns by is not known"
            return 1
        if asked.target == p3seek.TURN:
            p3seek.turn(world, record, second or 0, flags or 0, offset or 0)
            run.tell()
            return None
        two = asked.target == p3seek.TURN_STEP_TWO
        there = p3seek.turn_step(world, record, second if two else None)
        run.tell()
        return there

    def _starts(self, run: _Run, asked: _Asked) -> None:
        """A clip starts: nothing to answer, but the motion turns over with a played one."""
        run.marks[asked.pc] = run.mark()
        run.plays += 1
        if WATCH[asked.target].startswith("play"):
            run.started = asked.args[p3motion.A1]
            mode = asked.args[p3motion.T0] if asked.target == p3moveset.CLIP_CORE else 0
            run.still = bool((mode or 0) & STILL)
            start, blend = float(asked.args[p3motion.A3] or 0), asked.args[p3motion.A2] or 0
            run.kin.turn_over(start)
            run.began = start, held_frames(blend, run.kin.step) > 0

    def _bearing(self, run: _Run, asked: _Asked) -> int | None:
        """The bearing of the target (`ANGLE`: the world's, as it stood when the run began) or its
        side of the yaw (`SIDE`), for the bearing the run is at; None where it is at none."""
        run.read = True
        if run.bearing is None:
            return None
        run.sought[run.ticks] = signed16(run.bearing - run.kin.yaw)
        if asked.target == ANGLE:
            return run.bearing & 0xFFFF
        return int(not (run.bearing - run.kin.yaw) & HALF)

    def _placed(self, run: _Run, asked: _Asked) -> None:
        """Keeps whether a launch is at the monster's own place, which its site does not tell."""
        if asked.args[p3motion.A1] == OWN_PLACE:
            run.own_places.add(asked.pc)

    def _distance(self, run: _Run, asked: _Asked) -> float | None:
        """How far the monster is from the target, or from a place it saved."""
        place = asked.args[p3motion.A1]
        if isinstance(place, Place) and place != TARGET:
            run.moved = True
            now = [run.kin.cells.get(cell) for cell in (p3motion.X, p3motion.Z)]
            saved = [run.cells.get((place + cell, 4)) for cell in (0, p3motion.Z - p3motion.X)]
            if None in now or None in saved:
                return None
            return math.dist(cast("list[float]", now), map(float_of, cast("list[int]", saved)))
        run.ranged = True
        run.looked[run.ticks] = run.cursor
        if run.visit is not None and run.visit.since <= run.ticks < run.visit.until:
            return run.visit.distance
        return run.distance + run.ticks * run.drifts

    def _bands(self, run: _Run, asked: _Asked) -> int | None:
        return self.hits.bands or None

    def _reach(self, run: _Run, asked: _Asked) -> float | None:
        """How far the target is; a handler that turns the sign puts its aim as far behind it."""
        if asked.args[p3motion.A1] != OWN_PLACE:
            return None
        if self.moveset.code.instruction_at(asked.pc + 8).uniqueId == InstrId.cpu_neg_s:
            run.kin.behind = True
        return run.distance

    def _act(self, run: _Run, asked: _Asked) -> float | None:
        """A helper the motion acts for, or a read of the clip it answers."""
        run.moved = True
        out = run.kin.call(asked.target, asked.args)
        run.tell()
        return out

    def _begin(self, run: _Run) -> None:
        """The motion's view of the clip for the AI frame about to run."""
        length = self.lengths.get(run.clip) if run.clip is not None else None
        cursor = run.cursor if length is not None else None
        run.started, run.turns = None, {}
        run.kin.begin(cursor, None if length is None else float(length.frames))
        if run.circles and run.off is not None:
            run.bearing = run.kin.target = signed16(run.kin.yaw + run.off)
        elif run.drifts and run.off is not None:
            run.bearing = run.kin.target = signed16(run.off + run.ticks)

    def _sample(self, run: _Run, look: float) -> None:
        """Where the AI frame left the monster, for the step it ended in, and its `Step.look`."""
        step = run.current
        if step is None:
            return
        step.looks.append(look)
        self._trace(run, step, _Mark(run.kin.now(), run.kin.yaw, run.kin.steered))
        if run.kin.speed != (step.speeds[-1][1] if step.speeds else 1.0):
            step.speeds.append((run.cursor, run.kin.speed))

    def _trace(self, run: _Run, step: _Step, now: _Mark) -> None:
        """The monster is at `now` as this AI frame draws."""
        drawn, stands = self._drawn(run, step), step.elapsed
        if step.trace and stands not in step.trace:  # AI frames `_skip` left out
            step.trace[stands] = step.trace[max(step.trace)]
            step.ways[stands], step.yaws[stands] = step.way, step.turned
        last, first = step.last, step.origin
        moved = now.pose.x - last.pose.x, now.pose.z - last.pose.z
        faced = now.yaw if run.kin.faced is None else run.kin.faced
        along = turned(*moved, -faced)
        step.leads = step.leads or (faced != now.yaw and math.hypot(*moved) >= MIN_TRAVEL)
        step.way = step.way[0] + along[0], step.way[1] + along[1]
        step.kept = step.kept or (run.kin.kept and math.hypot(*moved) >= MIN_TRAVEL)
        step.turned += signed16(now.yaw - last.yaw - (now.steered - last.steered))
        x, z = turned(now.pose.x - first.pose.x, now.pose.z - first.pose.z, -first.yaw)
        step.trace[drawn] = Pose(x, now.pose.y, z)
        step.ways[drawn], step.yaws[drawn] = step.way, step.turned
        step.last = now

    def _drawn(self, run: _Run, step: _Step) -> float:
        """The step's clock at the clip frame this AI frame draws: 0 where it plays the clip. The
        last one draws the next clip, and counts as if this one went on."""
        return step.elapsed + (0 if run.played else KEY_STEP if run.held else run.kin.step)

    def _branch(self, run: _Run, pc: int) -> int:
        if run.health is not None and (said := self._test_hp(pc, run.health)) is not None:
            return said
        if pc not in run.vector:
            run.vector[pc] = FALL
            run.trail.append(pc)
        how = run.vector[pc]
        if how in (LOOPS, EXITS):
            over = bool(self._ask(run, _Query(None)))
            return int(over == (how == EXITS))
        return int(how == TAKEN)

    def _gate(self, run: _Run, asked: _Asked) -> int | None:
        mode, f12, f13 = asked.args[MODE], asked.args[F12], asked.args[F13]
        if mode is None or f12 is None or mode > max(WINDOWS):
            return None
        return self._ask(
            run, _Query(mode, float_of(f12), float_of(f13) if f13 is not None else 0.0)
        )

    def _test_hp(self, pc: int, health: float) -> int | None:
        """The outcome of the float-compare branch at `pc` when one operand is a constant loaded
        from the species' data and the other, the HP ratio, is `health`; None for any other
        branch."""
        code = self.moveset.code
        branch = code.instruction_at(pc)
        if branch.uniqueId not in (InstrId.cpu_bc1t, InstrId.cpu_bc1f):
            return None
        back = [
            code.instruction_at(address)
            for address in range(pc - 4, pc - 4 * SCAN, -4)
            if address in code.text
        ]
        compare = next(
            (instruction for instruction in back if instruction.uniqueId in COMPARES), None
        )
        if compare is None:
            return None
        value = {
            register: self._constant(code, compare, register)
            for register in (compare.fs, compare.ft)
        }
        known_ = {register: value for register, value in value.items() if value is not None}
        if len(known_) != 1:
            return None
        left, right = (known_.get(register, health) for register in (compare.fs, compare.ft))
        holds = COMPARES[compare.uniqueId](left, right)
        return int(holds == (branch.uniqueId == InstrId.cpu_bc1t))

    def _constant(self, code: Code, before: Instruction, reg: Register) -> float | None:
        """The float `reg` holds at `before` when the nearest `lwc1` into it before it loads a
        constant off a base the code knows."""
        for address in range(before.vram - 4, before.vram - 4 * SCAN, -4):
            if address not in code.text:
                return None
            ins = code.instruction_at(address)
            if ins.uniqueId == InstrId.cpu_lwc1 and ins.ft == reg:
                base = code.constant(address, ins.rs)
                if base is None:
                    return None
                try:
                    return float_of(code.mem.u32((base + ins.getProcessedImmediate()) & 0xFFFFFFFF))
                except Unmapped:
                    return None
            if ins.modifiesFd() and ins.fd == reg or ins.modifiesFt() and ins.ft == reg:
                return None
        return None

    def _ask(self, run: _Run, question: _Query) -> int | None:
        """The answer; one about a clip that has just started tells nothing of the step it ends."""
        if run.started is not None:
            cursor, blending = run.began
            yes = self._answer(question, run.started, cursor, run.kin.step, blending)
            return None if yes is None else int(yes)
        yes = self._answer(question, run.clip, run.cursor, run.kin.step, run.held > 0)
        if yes is None:
            return None
        run.asked.append((question, yes))
        if question.mode is None:
            run.ended = run.ended or yes
        elif yes and question.mode not in WINDOWS:
            run.crossed.append(question.low)
        return int(yes)

    def _answer(
        self,
        question: _Query,
        clip: int | None,
        cursor: float,
        step: float = STEP_FRAMES,
        blending: bool = False,
    ) -> bool | None:
        """The test's answer with `clip` at `cursor`, `step` frames on by the AI frame's end, or
        standing still while `blending` in; None where the clip is unknown."""
        length = self.lengths.get(clip) if clip is not None else None
        if length is None:
            return None
        if blending:
            if question.mode not in HELD:
                return False
            step = 0.0
        over = cursor + step > length.frames
        if question.mode is None:
            return over
        nxt = length.after(cursor, step)
        low, high = question.low, question.high
        return (
            cursor < low or low == nxt if over and length.loop else cursor < low <= nxt,
            nxt >= low,
            nxt < low,
            low <= nxt <= high,
            low < nxt <= high,
            low <= nxt < high,
            cursor >= low,
            low <= cursor <= high,
        )[question.mode]

    def _skip(self, run: _Run) -> None:
        """Past the AI frames that would ask the same and so do the same as the one just run."""
        length = self.lengths.get(run.clip) if run.clip is not None else None
        if length is None or run.current is None:
            return
        skipped, cursor = 0, run.cursor
        while run.ticks + skipped < MAX_TICKS and all(
            self._answer(question, run.clip, cursor, run.kin.step) == yes
            for question, yes in run.asked
        ):
            skipped += 1
            cursor = length.after(cursor, run.kin.step)
        if skipped:
            self._advance(run, skipped)

    # --- what the handler did in a tick ---

    def _take(self, run: _Run, after: bool) -> None:
        """What the helpers asked for, before the tick's first clip start or after it."""
        step = run.current
        for plays, event in run.events:
            if step is None or (plays > 0) != after:
                continue
            if isinstance(event, Toward):
                moved = 0.0 if run.held or after else run.kin.step
                step.turns.append((event, run.cursor, run.cursor + moved, run.held > 0))
            elif isinstance(event, LungePath):
                if step.lunge is None or run.cursor <= event.window[0]:
                    step.lunge, step.sight, step.reach = event, run.kin.sight, run.kin.reach
                if run.cursor <= event.window[1]:
                    step.later = run.kin.sight
            elif event not in step.spreads:
                step.spreads.append(event)

    def _apply(self, run: _Run, sites: Sequence[Site]) -> None:
        self._take(run, False)
        self._apply_sites(run, sites)
        self._take(run, True)
        if run.walk is not None and run.walk.began is None:
            since = 0 if run.played else p3motion.reached(run.cursor + 2 * run.kin.step)
            run.walk = replace(run.walk, began=len(run.done), since=since)
        if run.came == len(run.done) and run.current is not None and not run.finished:
            run.walk = run.current.walks = None
        if run.played:
            run.held = held_frames(run.blend, run.kin.step)

    def _apply_sites(self, run: _Run, sites: Sequence[Site]) -> None:
        for site in sites:
            if run.finished:
                return
            kind, _, target = site.kind.partition(":")
            if kind == "play":
                self._play(run, site)
            elif kind == "record":
                helper = p3moveset.RECORDS[int(target, 16)]
                self._play_first(
                    run, self.moveset.descriptors(site.args[helper.arg], helper.offsets), site
                )
            elif kind == "turn":
                if (clip := run.turns.get(site.site)) is not None:
                    self._start(run, clip.clip, clip.blend, clip.start, site.site)
            elif kind == "react":
                self._play_first(
                    run, None if site.args[0] is None else self.moveset.steps(site.args[0]), site
                )
            elif kind in ("spawn", "spawn0"):
                self._spawn(run, site, kind == "spawn")
            elif kind == "launch":
                self._launch(run, site, LAUNCHERS[int(target, 16)])
            elif kind == "kill":
                self._kill(run, site.args[0])
            elif kind == "motion":
                if not any(note.code == "motion" for note in run.notes):
                    run.notes.append(Note("motion", "the handler moves the monster by code"))
            elif kind == "end":
                self._leave(run, p3moveset.END[int(target, 16)])
            elif kind == "enter":
                main, sub = site.args[:2]
                self._leave(run, ((main, sub),) if main is not None and sub is not None else ())

    def _play(self, run: _Run, site: Site) -> None:
        clip = site.args[0]
        if clip is None:
            run.notes.append(
                Note("unresolved", f"the clip played at 0x{site.site:08X} is computed")
            )
            run.finished = True
            return
        self._start(run, clip, site.args[1], site.args[2] or 0, site.site)
        if run.steps:
            run.steps[-1].still = run.still

    def _play_first(self, run: _Run, ids: Sequence[int] | None, site: Site) -> None:
        """A helper that plays one of several clips it is given a record of: the first."""
        if not ids:
            run.notes.append(
                Note("unresolved", f"the clips played at 0x{site.site:08X} are computed")
            )
            run.finished = True
            return
        if ids[0] == run.clip:  # such a helper is called every frame and keeps its clip playing
            return
        if len(ids) > 1:
            run.notes.append(Note("record", f"clip {ids[0]} of {', '.join(map(str, ids))}"))
        self._start(run, ids[0], None, 0, site.site)

    def _start(self, run: _Run, clip: int, blend: int | None, start: int, site: int) -> None:
        if clip not in self.lengths:
            run.notes.append(Note("unresolved", f"the donor has no clip {clip}"))
            run.finished = True
            return
        if len(run.done) >= MAX_STEPS:
            run.notes.append(Note("limit", f"the handler played {MAX_STEPS} clips without ending"))
            run.finished = True
            return
        where = run.marks.get(site) or run.mark()
        if run.current is not None:
            self._trace(run, run.current, where)
        self._close_step(run, "clip" if run.ended else "cursor", self._crossed(run))
        carried = {}
        for slot, node in run.nodes.items():
            if not node.hit.flags & FLAG_OUTLIVES or (node.left is not None and node.left <= 0):
                continue
            end = None if node.left is None else start + node.left
            hit = Hit(slot, node.hit.record, node.hit.flags, float(start), end, True)
            carried[slot] = _Node(hit, node.left)
        run.nodes = carried
        step = _Step(clip, blend, float(start), origin=where, last=where)
        step.hits.extend(carry.hit for carry in carried.values())
        run.steps.append(step)
        run.clip, run.cursor, run.played = clip, float(start), True
        run.blend = blend or 0

    def _event_frame(self, run: _Run) -> float:
        """The clip frame an event of this tick happens at: the frame of the crossing that let it
        through, else the cursor."""
        return max(run.crossed) if run.crossed and not run.played else run.cursor

    def _spawn(self, run: _Run, site: Site, with_flags: bool) -> None:
        slot, record = site.args[0], site.args[1]
        flags = (site.args[2] or 0) if with_flags else 0
        step = run.current
        if slot is None or record is None or step is None:
            run.notes.append(
                Note("unresolved", f"the attack spawned at 0x{site.site:08X} is computed")
            )
            return
        if not 0 <= record < len(self.hits.records):
            run.notes.append(Note("unresolved", f"attack record {record} is not in the hit block"))
            return
        self._kill(run, slot)
        frame = self._event_frame(run)
        when = window(self.hits.records[record], frame, flags)
        if when is None:
            return
        hit = Hit(slot, record, flags, when[0], when[1])
        step.hits.append(hit)
        run.nodes[slot] = _Node(hit, None if when[1] is None else when[1] - frame)

    def _launch(self, run: _Run, site: Site, launcher: Launcher) -> None:
        kind, step = site.args[launcher.kind], run.current
        if kind is None or step is None:
            text = f"the object launched at 0x{site.site:08X} is computed"
            run.notes.append(Note("unresolved", text))
            return
        launch = Launch(launcher.object_class, kind & 0xFF, self._event_frame(run))
        block = site.args[p3motion.A1]
        if launcher.aimed and block is not None:
            facts = dict(site.facts)
            place = [cell_value(facts, block + LAUNCH_OFFSET + 4 * axis, 4) for axis in range(3)]
            pitch, yaw = (
                cell_value(facts, block + angle, 2) for angle in (LAUNCH_PITCH, LAUNCH_YAW)
            )
            x, y, z = (None if word is None else round(float_of(word), 2) for word in place)
            launch = replace(
                launch,
                bone=cell_value(facts, block + LAUNCH_BONE, 4),
                offset=None if x is None or y is None or z is None else (x, y, z),
                pitch=None if pitch is None else signed16(pitch),
                yaw=None if yaw is None else signed16(yaw),
            )
        if launcher.heading is not None:
            heading = site.args[launcher.heading]
            if heading is not None:  # to the yaw this AI frame ends at: a port launches in the next
                launch = replace(launch, yaw=signed16(heading - run.kin.yaw))
        if launcher.around is not None and (away := site.args[F12]) is not None:
            launch = replace(launch, yaw=site.args[launcher.around], distance=float_of(away))
        if launcher.stands and site.site in run.own_places:
            launch = replace(launch, yaw=0, distance=0.0)
        step.launches.append(launch)

    def _kill(self, run: _Run, slot: int | None) -> None:
        node = run.nodes.pop(slot, None) if slot is not None else None
        step = run.current
        if node is None or step is None:
            return
        frame, end = self._event_frame(run), node.hit.end
        place = step.hits.index(node.hit)
        step.hits[place] = _ended(node.hit, frame if end is None else min(end, frame))
        step.killed[place] = run.ticks

    def _leave(self, run: _Run, destinations: tuple[Pairs, ...]) -> None:
        run.leaves = destinations
        run.finished = run.left = True

    def _advance(self, run: _Run, count: int) -> None:
        """`count` AI frames further: the cursor, the nodes' lives and the step's count."""
        run.ticks += count
        step = run.current
        if step is None:
            return
        height = (run.kin.now().y,)
        step.aloft = step.aloft or run.kin.mode != 0
        step.rises.setdefault(step.elapsed, height)
        if run.played:
            return
        step.ticks += count
        speed = run.kin.step
        length = self.lengths.get(step.clip, Length(math.inf))
        if run.held > 0:
            if not run.still:
                blended = (step.held + 1) / (step.held + run.held + 1)
                share = blended * blended * (3 - 2 * blended) * run.kin.speed
                across, along = length.lead(run.cursor, run.kin.speed)
                run.kin.carry(across * share, along * share)
            run.held -= 1
            step.held += 1
            step.elapsed += KEY_STEP
            step.rises[step.elapsed] = height
            return
        step.elapsed += count * speed
        step.rises[step.elapsed] = height
        for _ in range(count):
            loops = length.wraps(run.cursor, speed)
            step.stood += not loops and run.cursor >= length.frames
            step.looped = step.looped or loops
            run.before, run.cursor = run.cursor, length.after(run.cursor, speed)
            run.kin.carry(*length.way(run.before, length.frames if loops else run.cursor))
        for node in run.nodes.values():
            if node.left is not None:
                node.left -= count * speed

    def _crossed(self, run: _Run) -> float | None:
        """The clip frame the step ends at: of the last cursor test this tick whose answer changed
        since the tick before, its `low`, or its `high` for a window the cursor left. None on a
        step's first tick, which has no tick before, and once its clip loops: the cursor was at
        that frame before."""
        step, clip = run.current, run.clip
        length = self.lengths.get(clip) if clip is not None else None
        if step is None or step.ticks < 1 or run.ended or clip is None or length is None:
            return None
        if step.looped or length.wraps(run.cursor, run.kin.step):
            return None
        for question, yes in reversed(run.asked):
            was = (
                None
                if question.mode is None
                else self._answer(question, clip, run.before, run.kin.step)
            )
            if was is not None and was != yes:
                return question.high if was and question.mode in WINDOWS else question.low
        return None

    def _next_cursor(self, run: _Run) -> float:
        """The playing clip's cursor once this AI frame is over, were it to play on."""
        moved = 0.0 if run.held else run.kin.step
        length = self.lengths.get(run.clip) if run.clip is not None else None
        return run.cursor + moved if length is None else min(run.cursor + moved, length.frames)

    def _close_step(self, run: _Run, how: How, stop: float | None = None) -> None:
        step = run.current
        if step is None:
            return
        length = self.lengths.get(step.clip)
        end = None if length is None else length.frames
        live = [node.hit for node in run.nodes.values() if node.left is None or node.left > 0]
        hits = []
        for place, hit in enumerate(step.hits):
            if step.looped and (hit in live or step.killed.get(place) == run.ticks):
                hits.append(_ended(hit, None))  # a clip frame says nothing of a later pass
            elif end is not None and hit.end is not None:
                hits.append(_ended(hit, min(hit.end, end)))
            else:
                hits.append(hit)
        ticks = step.ticks + 1
        aims = any(spread.aims or spread.total is None for spread in step.spreads)
        look = max(step.looks, default=0.0)
        if any(rate != look for rate in step.looks[1:]):
            run.notes.append(Note("look", f"clip {step.clip} looks at the target for a part of it"))
        facing = bool((step.turns or aims) and not step.kept)
        run.ran.append(step)
        run.done.append(
            Step(
                step.clip,
                step.blend,
                step.start,
                how,
                ticks,
                tuple(hits),
                _turns(step),
                stop,
                _path(step.ways) if facing else step.path,
                _height(step, length, run.kin.step),
                step.lunge,
                tuple(step.spreads),
                _code(step.yaws),
                False,
                step.held,
                tuple(step.speeds),
                step.moves if facing else "start",
                self._next_cursor(run),
                still=step.still and step.held > 0,
                waits=step.stood,
                look=look,
                near=self._walked(run, step),
                launches=tuple(step.launches),
            )
        )
        run.steps.pop()

    def _walked(self, run: _Run, step: _Step) -> Near | None:
        """How `step`, about to end, does so once the monster has come to its target."""
        if step.walks is None:
            return None
        way = run.done[step.walks.began :]
        counted = any(before.near is not None and before.near.covers for before in way)
        frames = (step.walks.since,) if step.walks.since and not way else ()
        further = 0 if counted else round(step.walks.further)
        return Near(frames, further, covers=True, keeps=bool(way))

    def _close(self, run: _Run) -> None:
        how: How = "clip" if run.ended else "pair" if run.left else "cursor"
        self._close_step(run, how)
        if run.kin.lost:
            run.notes.append(Note("motion", f"its motion could not be followed: {run.kin.lost}"))


def _spawns(run: _Run) -> int:
    hits = sum(not hit.carried for step in run.done for hit in step.hits)
    return hits + sum(len(step.launches) for step in run.done)


@lru_cache(maxsize=1)
def _moveset(extracted: Extracted, file: int, monster: int) -> Moveset:
    """The moveset of an overlay, whose pairs every `Walk` of the monster starts from."""
    return Moveset(extracted.overlay(file), monster)


ANSWERS: dict[int, Callable[[Walk, _Run, _Asked], float | None]] = {
    **{
        target: Walk._starts for target, kind in WATCH.items() if kind.partition(":")[0] in STARTERS
    },
    **dict.fromkeys(HANDLED, Walk._act),
    **dict.fromkeys(SEEKS, Walk._seeks),
    CLIP_ID: Walk._clip,
    CLIP_ENDED: Walk._clip_ended,
    LANDED: Walk._landed,
    BLEND_IN: Walk._blending,
    ENRAGED: Walk._calm,
    HOLDS: Walk._nobody,
    CLIP_FRAMES: Walk._long,
    RUN_HERE: Walk._here,
    FREE_AT: Walk._here,
    **dict.fromkeys((ANGLE, SIDE), Walk._bearing),
    DISTANCE: Walk._distance,
    **dict.fromkeys(PLACED, Walk._placed),
    REACH: Walk._reach,
    BANDS: Walk._bands,
    **dict.fromkeys(CURSOR_GATES, Walk._gate),
}
"""What a call does to a run or answers, by target; the walkers ask about no other."""


def _entering(pc: int, target: int | None, args: tuple[int | None, ...]) -> int:
    """What the code run as a pair is entered is told: calm, and every branch falls through."""
    return int(target == RUN_HERE)


def _launched(run: _Run) -> list[str]:
    return [launch.key for step in run.done for launch in step.launches]


def _neutral(sites: Sequence[Site]) -> bool:
    return all(site.kind in NEUTRAL for site in sites)


def _ended(hit: Hit, end: float | None) -> Hit:
    return Hit(hit.slot, hit.record, hit.flags, hit.frame, end, hit.carried)


def _turns(step: _Step) -> tuple[Turn, ...]:
    """The turns toward the target: of one rate and in one AI frame after the other, one turn; the
    passes of a loop that turn over the same frames, one as well."""
    spans: dict[Toward, list[_Span]] = {}
    for turn, start, end, stood in step.turns:
        held = spans.setdefault(turn, [])
        span = next((span for span in held if span.low <= start <= span.high), None)
        if span is None:
            held.append(span := _Span(start, end))
        span.high = max(span.high, end)
        span.stood |= stood
    return tuple(
        Turn(turn.rate, (span.low, max(span.high, span.low + 1)), turn.away, span.hold(step.held))
        for turn, held in spans.items()
        for span in held
    )


@dataclass
class _Span:
    """The clip frames a turn goes on over."""

    low: float
    high: float
    stood: bool = False
    """It turned in AI frames the clip stood still in."""

    def hold(self, held: int) -> Hold:
        """What it does in the `held` AI frames its clip blends in."""
        if self.stood:
            return "turns" if self.high > self.low else "only"
        return "stands" if held else "turns"


def _bearing_of(bucket: int) -> int:
    """The bearing, YAW units to the left of the facing, a bucket is judged at: one unit past its
    lower edge, so that a compare at a whole fraction of a turn judges it by the bearings above."""
    bearing = bucket * 256 + 1
    return bearing - 0x10000 if bearing >= HALF else bearing


def _cut(close: _Run, far: _Run) -> int | None:
    """The step of `far` that ends earlier in `close`, which plays the same up to it and after it
    the same clips or none; None where it differs in another way, or not at all."""
    for index, (one, other) in enumerate(zip(close.done, far.done, strict=False)):
        if (one.clip, one.start) != (other.clip, other.start):
            return None
        if one.ticks != other.ticks:
            rests = [
                [(step.clip, step.start) for step in run.done[index + 1 :]] for run in (close, far)
            ]
            goes_on = not rests[0] or rests[0] == rests[1]
            same = goes_on and one.ticks < other.ticks and close.leaves == far.leaves
            return index if same else None
    return None


def _outcome(run: _Run) -> tuple[object, ...]:
    """All a plan is made of."""
    ends = run.left, run.leaves, carried_by(run), run.stands
    return tuple(run.done), run.read, run.follows, *ends


def _turned(run: _Run) -> int:
    """What its first clip turns by code in all."""
    return run.done[0].code[-1] if run.done and run.done[0].code else 0


def _widest(arcs: Sequence[tuple[int, int]]) -> tuple[int, int]:
    return max(arcs, key=lambda arc: arc[1] - arc[0])


def _wide(arcs: Sequence[tuple[int, int]]) -> int:
    low, high = _widest(arcs)
    return high - low


def _side(turned: int) -> str:
    """Which way that is: said as text, to be told from whether it goes by the bearing."""
    return "" if abs(turned) < MIN_CODE else "left" if turned > 0 else "right"


def _signature(run: _Run) -> tuple[object, ...]:
    """What makes two runs one plan: the clips, from where to where, and what they hand over to."""
    return tuple((step.clip, step.start, step.stop) for step in run.done), run.leaves, run.left


def _plan_signature(plan: Plan) -> tuple[object, ...]:
    """What makes two plans one arm: their clips, from where to where, how they turn, and where they
    lead."""
    return (
        tuple(
            (step.clip, step.start, step.stop, step.aim or _side((step.code or (0,))[-1]))
            for step in plan.steps
        ),
        plan.leaves,
        plan.complete,
    )


def _rehanded(arm: Arm, pair: Pair, probe: Callable[[int], _Run]) -> Arm:
    """`arm` of another pair of the handler, with what `pair` hands over to at a bearing in it."""
    run = probe(arm.arcs[0][0])
    plan = replace(
        arm.plan,
        pair=(pair.main, pair.sub),
        leaves=run.leaves,
        carries=carried_by(run),
        stands=run.stands,
    )
    return Arm(arm.arcs, plan)


def _outer(span: tuple[int, int]) -> int:
    """The largest angle, in YAW units, a bearing of the buckets `span` is off the facing."""
    low, high = span
    if high < BUCKETS // 2:
        return (high + 1) * 256
    return (BUCKETS - low) * 256 if low >= BUCKETS // 2 else HALF


def _spread_by(plan: Plan, runs: Sequence[_Run]) -> Plan:
    """`plan` with each step's fixed turns (`spreads`) told by the bearing, from the totals `runs`
    at bearings turn in the same step: one alike at all of them stands, one that goes by the
    bearing as an aim does says so, any other is dropped, with a note."""
    steps, notes = [], list(plan.notes)
    for index, step in enumerate(plan.steps):
        twins = [run for run in runs if _plays(run, index, step.clip)]
        spreads = []
        for spread in step.spreads:
            if spread.aims:
                spreads.append(spread)
                continue
            turned = {
                run.off: other.total
                for run in twins
                for other in run.done[index].spreads
                if other.window == spread.window and run.off is not None and other.total is not None
            }
            told, aims = None if twins else spread.total, False
            if twins and len(turned) == len(twins):
                aims = len(set(turned.values())) > 1
                told = p3motion.aim_of(turned) if aims else next(iter(turned.values()))
            if told is not None:
                spreads.append(Spread(told, spread.window, aims))
                continue
            why = "is not known" if spread.total is None else "depends on the bearing"
            notes.append(Note("motion", f"clip {step.clip}: the total of a turn {why}"))
        steps.append(replace(step, spreads=tuple(spreads)))
    return replace(plan, steps=tuple(steps), notes=tuple(notes))


def _frame(twins: Sequence[_Run], index: int) -> tuple[Along, p3travel.Path] | None:
    """The frame step `index` travels one path in, whatever the bearing of each of `twins`, and
    that path."""
    found = p3travel.frame_of({twin.off or 0: twin.ran[index].path for twin in twins})
    if found is None:
        rans = [twin.ran[index] for twin in twins]
        ways = [_path(ran.ways) for ran in rans]
        if all(p3travel.same(ways[0], way) for way in ways):
            return next((ran.moves for ran in rans if ran.leads), "facing"), ways[0]
    return found


def _plays(run: _Run, index: int, clip: int) -> bool:
    return index < len(run.done) and run.done[index].clip == clip


def _aimed(
    plan: Plan, span: tuple[int, int], still: Sequence[_Run], circling: Sequence[_Run]
) -> Plan:
    """`plan` with each step's turn by code told by the bearing, from two runs of the same arm, the
    first at the plan's own, that come to the first clip by a target that stands `still` and to the
    later ones by one that is `circling`: one that comes to the bearing itself at both is one that
    goes by the bearing: `Step.code` is the curve scaled to the angle `span` ends at, and `aim` is
    set; one that comes to the same at both is a curve that stands as it is; any other is dropped,
    with a note. One after a clip that settles goes on doing so while it blends in itself."""
    near_bearing, alt_bearing = still[0].off or 0, still[1].off or 0
    steps, notes = [], list(plan.notes)
    for step_index, step in enumerate(plan.steps):
        if step.settles:
            steps.append(step)
            continue
        run, other = circling if step_index else still
        if (
            step_index
            and steps[-1].settles
            and all(_plays(at, step_index, step.clip) for at in circling)
        ):
            own, twin = (at.done[step_index] for at in circling)
            share = hand_blend(plan.carried) // 2
            if settled := _settled(own, twin, alt_bearing - near_bearing, share):
                before = steps[-1]
                steps.append(replace(settled, settles=before.settles, slides=before.slides))
                continue
        told = _plays(other, step_index, step.clip) and abs(near_bearing - alt_bearing) >= 512
        if told and step_index and _plays(run, step_index, step.clip):
            step = replace(step, code=run.done[step_index].code)
        if told and step.code:
            twin = other.done[step_index]
            step_end, twin_end = step.code[-1], twin.code[-1] if twin.code else 0
            if p3motion.near(step_end, twin_end):
                pass
            elif p3motion.near(step_end, near_bearing) and p3motion.near(twin_end, alt_bearing):
                size = min(_outer(span), 0x7FFF) * (1 if step_end > 0 else -1)
                code = tuple(
                    max(-0x7FFF, min(0x7FFF, round(code_value * size / step_end)))
                    for code_value in step.code
                )
                step = replace(step, code=code, aim=True)
            else:
                step = replace(step, code=())
                text = f"clip {step.clip}: a turn by code depends on the bearing, not as an aim"
                notes.append(Note("motion", text))
        steps.append(step)
    return replace(plan, steps=tuple(steps), notes=tuple(notes))


def _ringed(run: _Run) -> tuple[Step, ...]:
    """The steps of `run`, one that a walk to the target ends on, over and over, told once."""
    steps, last = run.done, len(run.done) - 1
    if run.came != last:
        return tuple(steps)
    first = last
    while first and _again(steps[first - 1], steps[last]):
        first -= 1
    walk = steps[first].near
    if first == last or walk is None:
        return tuple(steps)
    return (*steps[:first], replace(steps[first], near=replace(walk, ends=True), rings=True))


def _again(step: Step, after: Step) -> bool:
    """Whether `after` is `step` over again, at most cut short."""
    plays = [(told.clip, told.start, told.blend, told.near) for told in (step, after)]
    return plays[0] == plays[1]


def _handed(ahead: Plan, beside: _Run) -> Plan | None:
    """`ahead`, walked with the target in front, as a pair whose first clip turns out the angle the
    pair before left while it blends in; None where the run with the target `beside` it says it does
    not."""
    if not ahead.steps or not beside.done:
        return None
    apart = (beside.bearing or 0) - (ahead.bearing or 0)
    first = _settled(ahead.steps[0], beside.done[0], apart, hand_blend(ahead.carried) // 2)
    return None if first is None else replace(ahead, steps=(first, *ahead.steps[1:]))


def _settled(step: Step, twin: Step, apart: int, share: int) -> Step | None:
    """`step` as one that turns out the `share`th part of the angle the pair before left in each AI
    frame it blends in (`Step.settles`); None where `twin`, walked with that angle `apart` YAW units
    larger, says it does not."""
    held = step.held
    if not share or not held or twin.held != held or len(twin.code) <= held:
        return None
    still = step.code[held] if step.code else 0
    if not p3motion.near(twin.code[held] - still, round(apart * held / share)):
        return None
    return _from_blend(step, share)


def _unsized(plan: Plan, size: float) -> Plan:
    """`plan`, told in world units for a monster of `size`, for one of size 1."""
    if size == 1.0:
        return plan

    def unsized(value: float) -> float:
        return round(value / size, 2)

    steps = []
    for step in plan.steps:
        lunge, near = step.lunge, step.near
        if lunge is not None:
            lengths = {
                name: round(getattr(lunge, name) / size, 1)
                for name in ("near", "span", "base", "range")
            }
            lunge = replace(lunge, **lengths)
        if near is not None:
            near = replace(near, distance=round(near.distance / size))
        steps.append(
            replace(
                step,
                travel=tuple((unsized(x), unsized(z)) for x, z in step.travel),
                lift=tuple(unsized(height) for height in step.lift),
                slides=tuple((angle, unsized(x), unsized(z)) for angle, x, z in step.slides),
                lunge=lunge,
                near=near,
            )
        )
    return replace(plan, steps=tuple(steps))


def _paced(plan: Plan) -> Plan:
    """`plan` with what its first clip moves and turns by code told from the end of its blend on:
    after a hand-over that is as long as the angle left says. As it is where the code moves the
    monster in the blend."""
    step = plan.steps[0] if plan.steps else None
    if step is None or not plan.carried or not step.held or step.settles:
        return plan
    series: tuple[Sequence[object], ...] = (step.code, step.travel)
    if any(len({*told[: step.held + 1]}) > 1 or 0 < len(told) <= step.held for told in series):
        return plan
    return replace(plan, steps=(_from_blend(step, NEVER), *plan.steps[1:]))


def _from_blend(step: Step, settles: int) -> Step:
    """`step` as one that `settles`: what the AI frame that started its clip did by code stays,
    what the held ones did goes."""
    held = step.held
    still = step.code[held] - step.code[0] if step.code else 0
    code = tuple(value - still for value in step.code[held:])
    travel = step.travel
    if travel:
        x_held, z_held = travel[held][0] - travel[0][0], travel[held][1] - travel[0][1]
        travel = tuple((round(x - x_held, 2), round(z - z_held, 2)) for x, z in travel[held:])
    moves = any(max(abs(x), abs(z)) >= MIN_TRAVEL for x, z in travel)
    return replace(
        step,
        settles=settles,
        code=code if any(abs(value) >= MIN_CODE for value in code) else (),
        travel=travel if moves else (),
    )


def _interp(keys: Sequence[float], series: Mapping[float, int], frame: float) -> float:
    """The series at clip frame `frame`: straight lines between its points (`keys`, in order),
    held past them."""
    if frame <= keys[0]:
        return series[keys[0]]
    if frame >= keys[-1]:
        return series[keys[-1]]
    upper = bisect.bisect_right(keys, frame)
    before, after = keys[upper - 1], keys[upper]
    return series[before] + (frame - before) / (after - before) * (series[after] - series[before])


def _code(turns: Mapping[float, int]) -> tuple[int, ...]:
    """The code turn: the cumulative yaw every KEY_STEP of the step's clock; empty where it comes to
    nothing."""
    if not turns:
        return ()
    keys = sorted(turns)
    count = math.ceil(keys[-1] / KEY_STEP - 1e-9)
    out = [round(_interp(keys, turns, KEY_STEP * index)) for index in range(count + 1)]
    return tuple(out) if max(abs(value) for value in out) >= MIN_CODE else ()


def _along(
    keys: Sequence[float], trace: Mapping[float, tuple[float, ...]], frame: float, axis: int
) -> float:
    """The trace's `axis` at clip frame `frame`: straight lines between its points (`keys`, in
    order), held past them."""
    if frame <= keys[0]:
        return trace[keys[0]][axis]
    if frame >= keys[-1]:
        return trace[keys[-1]][axis]
    upper = bisect.bisect_right(keys, frame)
    before, after = keys[upper - 1], keys[upper]
    return trace[before][axis] + (frame - before) / (after - before) * (
        trace[after][axis] - trace[before][axis]
    )


def _path(trace: Mapping[float, tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    """The trace's (x, z) every KEY_STEP of the step's clock."""
    if not trace:
        return ()
    keys = sorted(trace)
    count = math.ceil(keys[-1] / KEY_STEP - 1e-9)
    out = [
        (
            round(_along(keys, trace, KEY_STEP * index, 0), 2),
            round(_along(keys, trace, KEY_STEP * index, 1), 2),
        )
        for index in range(count + 1)
    ]
    return tuple(out) if max(max(abs(x), abs(z)) for x, z in out) >= MIN_TRAVEL else ()


def _height(step: _Step, length: Length | None, more: float) -> tuple[float, ...]:
    """`Step.lift` of `step`, whose last AI frame would have taken its clip `more` further, the
    clip's own `Length.heights` left out: off the floor the donor adds each AI frame what they
    change by, the first change twice where the clip did not blend in."""
    rises, held = step.rises, step.held * KEY_STEP
    keys = sorted(rises)
    if not keys or length is None:
        return ()
    tops = [height for (height,) in rises.values()]
    stands = max(tops) - min(tops) < MIN_LIFT
    if stands and not (step.aloft and max(map(abs, tops)) >= MIN_LIFT):
        return ()  # one that landed low and lies there has the engine's floor to stand on
    last = keys[-1] + more - held
    last = last if length.loop else min(last, length.frames - step.start)
    extra = 0.0
    if length.heights and step.aloft:
        first = 0.0 if held or len(keys) < 2 else keys[1]
        extra = length.height(step.start + first) - 2 * length.height(step.start)
    return tuple(
        round(_along(keys, rises, held + frame, 0) + extra, 2) for frame in range(round(last) + 1)
    )


def _wrappers(code: Code) -> frozenset[int]:
    """The functions that test the clip cursor and then tail-call an attack spawner: the form a
    species' clip hook spawns through."""
    calls: dict[int, list[int | None]] = {}
    for call in code.calls:
        calls.setdefault(code.function(call.site).start, []).append(call.target)
    return frozenset(
        function
        for function, targets in calls.items()
        if targets[0] in CURSOR_GATES and targets[-1] in (p3moveset.ATTACK, p3moveset.ATTACK0)
    )
