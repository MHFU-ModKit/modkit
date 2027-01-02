# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How far each executor entry moves a big monster in the game, which way it turns it, and the
motion a port leaves where the engine does not take it.

The engine moves a monster by its ROOT joint, joint 0's first child (`root`): each AI frame it
adds the root's location change over the frames the clip advanced, turned by YAW and scaled by
the monster's size, to its position, and the floor then sets y. The FK draws the root's rotation
but none of its translation, and joint 0 with both, so travel keyed on joint 0 shows the model
running off and snapping back while the monster stands still. Only YAW turns the monster, so a
body that ends a clip turned snaps back with the next one. `carry` puts a donor's travel on the
root and takes its turn out of the clip; `turns` is the curve YAW follows instead.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from mhfu.entries import PART_STREAMS
from mhp_formats import fu
from mhp_formats.anim import (
    CHANNEL_BITS,
    Channel,
    Clip,
    Keyframe,
    Kind,
    Track,
    dequantize,
    quantize,
)
from mhp_formats.skeleton import Skeleton
from numpy.typing import ArrayLike

from . import fk, motion
from .motion import KEY_STEP, s16, slope_at, value_at

__all__ = [
    "KEY_STEP",
    "SPEED",
    "TURN",
    "Travel",
    "Turn",
    "body_turn",
    "carry",
    "hipped",
    "measure",
    "pace",
    "path",
    "raised",
    "root",
    "turn_of",
    "turns",
]

AI_HZ = 30
"""AI frames a second."""
SPEED = 2.0
"""Clip frames per AI frame: CLIP_BLOCK.SPEED as the engine sets it each frame, before a move's
own percentage (the Tigrex charge plays at 2.4)."""

_LOC = {axis: bit for bit, (kind, axis) in CHANNEL_BITS.items() if kind == "loc"}
_ROT = {bit for bit, (kind, _) in CHANNEL_BITS.items() if kind == "rot"}
X, Y, Z = 0, 1, 2
TURN = 0x10000
"""YAW units in a full turn."""
TURN_MIN = math.radians(2.0)
"""A body that ends its clip turned less than this stays in the clip: the snap is not seen."""
FAST_TURN = math.radians(10.0)
"""A turn between two keys past which joint 0's sway is baked on every frame: turned back
fast, it bends between keys."""
FLIP = 0.7
"""The length of the children's summed (w, y), per child, under which `body_turn` takes the body
for near upside down (tipped past vertical is 1/sqrt 2) and its twist about y for ill-defined.
Clip 225's somersault is under it from frame 32 to the end, where the twist runs on from 12 to
171 degrees."""
_ROT_Y = next(bit for bit, kind in CHANNEL_BITS.items() if kind == ("rot", Y))

Vec2 = tuple[float, float]


@dataclass(frozen=True)
class Travel:
    """One entry's clip, in model units before the monster's size: z is forward."""

    entry: int
    frames: int
    loop: bool
    carried: Vec2
    """(x, z) the monster travels over the clip, in the frame YAW has at its start: the root's
    moves, each turned by the root's own turn (`carry`'s), which YAW follows."""
    drawn: Vec2
    """(x, z) the joints above the root move: drawn, then dropped when the clip ends."""
    turn: int = 0
    """YAW units the body (the root's children) ends the clip turned (`body_turn`): it snaps
    back with the next clip unless YAW turns as much."""

    @property
    def distance(self) -> float:
        return math.hypot(*self.carried)

    def seconds(self, speed: float = SPEED) -> float:
        return self.frames / speed / AI_HZ


def root(skeleton: Skeleton) -> int:
    """The joint whose motion the engine carries: joint 0's first child."""
    child = skeleton.bones[0].child if skeleton.bones else -1
    if not 0 < child < len(skeleton.bones):
        raise ValueError("joint 0 has no child, so the monster has no root to move by")
    return child


def measure(
    anim: fu.Anim, skeleton: Skeleton, entries: Iterable[int] | None = None
) -> list[Travel]:
    """Each entry's travel (every filled entry by default)."""
    root_joint = root(skeleton)
    rig = fk.Rig.from_skeleton(skeleton)
    above = _above(skeleton, root_joint)
    out = []
    for entry in motion.filled(anim) if entries is None else entries:
        clip = fk.rig_clip(anim, entry, skeleton)
        if clip is None:
            continue
        frame_count = motion.frames(clip)
        rot, loc = fk.Curves(clip, rig).pose(_grid(frame_count))
        moved = loc[-1] - loc[0]
        drawn = moved[above].sum(axis=0)
        heading = body_turn(rig, clip, skeleton, np.arange(frame_count + 1.0))
        turn = heading[-1] - heading[0]
        x, z = (
            _turn_xz(np.diff(loc[:, root_joint], axis=0), -rot[1:, root_joint, Y])
            .sum(axis=1)
            .tolist()
        )
        out.append(
            Travel(
                entry,
                frame_count,
                bool(clip.loop),
                (x, z),
                (float(drawn[X]), float(drawn[Z])),
                round(float(turn) / math.tau * TURN),
            )
        )
    return out


def pace(clip: Clip) -> float:
    """World units a frame a looping clip goes forward, by its first two tracks: joint 0's and the
    root's. 0.0 for a clip that plays once."""
    length = motion.frames(clip)
    if not clip.loop or not length:
        return 0.0
    ways = (motion.places(clip, track, Z) for track in (0, 1))
    return sum(way[-1] - way[0] for way in ways if way) / length


def path(anim: fu.Anim, skeleton: Skeleton, entry: int, frames: ArrayLike) -> fk.Floats:
    """`(len(frames), 2)`: the root's (x, z) at those clip frames, model units."""
    clip = fk.rig_clip(anim, entry, skeleton)
    if clip is None:
        raise ValueError(f"no clip in entry {entry}")
    root_joint = root(skeleton)
    _, loc = fk.Curves(clip, fk.Rig.from_skeleton(skeleton)).pose(np.asarray(frames, float))
    out: fk.Floats = loc[:, root_joint][:, [X, Z]]
    return out


def carry(anim: fu.Anim, skeleton: Skeleton) -> fu.Anim:
    """`anim` as the engine plays it right: joint 0's x and z travel on the root, which the
    engine carries, the root's x and z sway and both joints' height on joint 0, which the FK
    draws; and where the body starts or ends a clip facing TURN_MIN or more off the model's
    forward, its facing taken out of it, so every clip starts and ends facing YAW.

    Travel: a clip whose root holds a height (a donor's hip, which the FK drops) has its x and
    z swapped with joint 0's and its height added to joint 0's; both joints only translate, so
    their locations add and the pose is unchanged. A native's root holds none,
    nor does a carried one, nor a donor's clip that moves joint 0 alone (`hipped` first).

    Turn: the root's rotation turns everything below it back by `body_turn`'s curve, and joint
    0's sway and the root's travel turn with it (baked every KEY_STEP frames), so the clip played
    with YAW following `turns` draws the source's pose and path. Raises ValueError where joint 0
    rotates, is not the root's parent or sits off the origin, or where the root already
    rotates."""
    root_joint = root(skeleton)
    bones = skeleton.bones
    if bones[root_joint].parent != 0 or any(
        bones[joint].position != (0.0, 0.0, 0.0) for joint in (0, root_joint)
    ):
        raise ValueError("carry needs joint 0 at the origin as the root's only parent")
    part = bones[root_joint].stream
    if bones[0].stream != part:
        raise ValueError(f"joint 0 plays part {bones[0].stream}, the root part {part}")
    joints = fk.part_joints([bone.stream for bone in bones])[part]
    pad_track, root_track = joints.index(0), joints.index(root_joint)
    streams = range(PART_STREAMS * part, min(PART_STREAMS * (part + 1), len(anim.streams)))
    swapped = _each(
        anim,
        streams,
        lambda clip: (
            _carried(clip, pad_track, root_track) if len(clip.tracks) > root_track else clip
        ),
    )
    rig = fk.Rig.from_skeleton(skeleton)
    turned: dict[int, Clip] = {}
    for entry in motion.filled(swapped):
        stream_index, slot = fk.entry_slot(part, entry)
        own = swapped.streams[stream_index][slot] if stream_index < len(swapped.streams) else None
        whole = fk.rig_clip(swapped, entry, skeleton)
        if own is None or whole is None or id(own) in turned or len(own.tracks) <= root_track:
            continue
        turned[id(own)] = _turned(own, whole, rig, skeleton, pad_track, root_track)
    return _each(swapped, streams, lambda clip: turned.get(id(clip), clip))


def hipped(clips: Mapping[int, Clip], pad_track: int, root_track: int) -> dict[int, Clip]:
    """A donor's `clips`, the height of one that holds all its motion on joint 0 (track `pad_track`)
    moved to the root's track, where the donor's other clips have it and `carry` looks for it."""
    done: dict[int, Clip] = {}
    return {
        key: done.setdefault(id(clip), _hipped(clip, pad_track, root_track))
        for key, clip in clips.items()
    }


def _hipped(clip: Clip, pad_track: int, root_track: int) -> Clip:
    if len(clip.tracks) <= max(pad_track, root_track):
        return clip
    base, top = clip.tracks[pad_track], clip.tracks[root_track]
    base_locs, top_locs = _locs(base), _locs(top)
    if _keyed(top_locs.get(Y)) or not _keyed(base_locs.get(Y)):
        return clip
    span = motion.frames(clip) or 2
    tracks = list(clip.tracks)
    tracks[pad_track] = _track(base, {**base_locs, Y: None}, span)
    tracks[root_track] = _track(top, {**top_locs, Y: base_locs[Y]}, span)
    return Clip(tracks, clip.loop, clip.loop_start)


def _keyed(channel: Channel | None) -> bool:
    return channel is not None and any(keyframe.value for keyframe in channel.keyframes)


def raised(anim: fu.Anim, skeleton: Skeleton, lifts: Mapping[int, Sequence[float]]) -> fu.Anim:
    """`anim` with joint 0 of each entry in `lifts` raised by its height over rest, one value per
    clip frame from 0: the engine puts the monster's Y back on the floor every frame, and draws
    joint 0's height, so a jump lives only there. Keyed on every frame, added to the height
    joint 0 already carries; the entry's clip is its own, so one that shared a stored clip stops
    sharing it. Raises ValueError for an entry joint 0 has no clip in, or one a lift outruns."""
    part = skeleton.bones[0].stream
    pad_track = fk.part_joints([bone.stream for bone in skeleton.bones])[part].index(0)
    out = [list(stream) for stream in anim.streams]
    for entry, lift in lifts.items():
        stream_index, slot = fk.entry_slot(part, entry)
        clip = (
            out[stream_index][slot]
            if stream_index < len(out) and slot < len(out[stream_index])
            else None
        )
        if clip is None or pad_track >= len(clip.tracks):
            raise ValueError(f"entry {entry}: joint 0 has no clip to raise")
        if len(lift) != motion.frames(clip) + 1:
            raise ValueError(
                f"entry {entry}: {len(lift)} lift values for {motion.frames(clip)} frames"
            )
        base = clip.tracks[pad_track]
        y = _sum(_locs(base).get(Y), _lift_channel(lift))
        tracks = list(clip.tracks)
        tracks[pad_track] = _track(base, {**_locs(base), Y: y}, motion.frames(clip))
        out[stream_index][slot] = Clip(tracks, clip.loop, clip.loop_start)
    return fu.Anim(out, anim.tail)


def _lift_channel(lift: Sequence[float]) -> Channel:
    """A location-Y channel through `lift` at every frame, each key's slope the change across it
    per frame."""
    raw = [quantize("loc", value) for value in lift]
    count = len(raw)
    keys = []
    for frame in range(count):
        slope = (raw[min(frame + 1, count - 1)] - raw[max(frame - 1, 0)]) / max(
            min(frame + 1, count - 1) - max(frame - 1, 0), 1
        )
        keys.append(Keyframe(s16(raw[frame]), frame, s16(slope), s16(slope)))
    return Channel(_LOC[Y], keys)


def _each(anim: fu.Anim, streams: Iterable[int], transform: Callable[[Clip], Clip]) -> fu.Anim:
    """`anim` with `transform` of each clip in `streams`, once per stored clip, so shared stay
    shared."""
    done: dict[int, Clip] = {}
    out = [list(stream) for stream in anim.streams]
    for stream_index in streams:
        for slot, clip in enumerate(out[stream_index]):
            if clip is not None:
                if id(clip) not in done:
                    done[id(clip)] = transform(clip)
                out[stream_index][slot] = done[id(clip)]
    return fu.Anim(out, anim.tail)


def body_turn(rig: fk.Rig, clip: Clip, skeleton: Skeleton, frames: ArrayLike) -> fk.Floats:
    """Radians the body (the root's rotating children, averaged) faces off the model's forward
    about y at each of `frames` (whole clip frames, one apart, for the unwrap): the twist of
    its rotation, from within half a turn at the first, ending within half a turn of the
    turn between its first and last pose. Where the body is near upside down (`FLIP`) its twist
    is ill-defined: those frames take the facing interpolated between the nearest frames that
    are not, held beyond the first and last; a clip with no such frame takes `_rolled`."""
    sampled = np.asarray(frames, dtype=np.float64)
    root_joint = root(skeleton)
    kids = [
        joint
        for joint, bone in enumerate(skeleton.bones)
        if bone.parent == root_joint and joint < len(clip.tracks)
        if any(channel.bit in _ROT and channel.keyframes for channel in clip.tracks[joint].channels)
    ]
    if not kids or len(sampled) < 2:
        return np.zeros(len(sampled))
    rotations = rig.world(*fk.Curves(clip, rig).pose(sampled))[:, kids, :3, :3]
    quaternions = _quat(rotations)
    flip = np.cumprod(
        np.where(np.einsum("tkq,tkq->tk", quaternions[1:], quaternions[:-1]) < 0, -1.0, 1.0), axis=0
    )
    quaternions[1:] *= flip[..., None]
    scalar_sum, y = quaternions[..., 0].sum(axis=1), quaternions[..., 2].sum(axis=1)
    twist = _twist(scalar_sum, y, len(kids))
    if (np.hypot(scalar_sum, y) < FLIP * len(kids)).all():
        twist = _rolled(rotations[..., 0].mean(axis=1), twist)
    net = _wrap(twist[-1] - twist[0])
    out: fk.Floats = twist - (twist[-1] - twist[0] - net) * (sampled - sampled[0]) / (
        sampled[-1] - sampled[0]
    )
    return out


def _twist(scalar_sum: fk.Floats, y: fk.Floats, kids: int) -> fk.Floats:
    """`2 atan2(y, w)` unwrapped, the frames where `hypot(w, y)` is under `FLIP` per child
    interpolated from those where it is not."""
    raw = 2 * np.arctan2(y, scalar_sum)
    sure = np.flatnonzero(np.hypot(scalar_sum, y) >= FLIP * kids)
    if not len(sure) or len(sure) == len(raw):
        out: fk.Floats = np.unwrap(_wrap(raw))
        return out
    out = np.interp(np.arange(len(raw)), sure, np.unwrap(_wrap(raw[sure])))
    return out


def _rolled(side: fk.Floats, twist: fk.Floats) -> fk.Floats:
    """The facing of a body rolled up all clip long: the heading of `side`, its left-right axis
    (`(n, 3)`), which stays level while it rolls, on the side nearest `twist` at the first frame;
    `twist` where the axis tips more than `FLIP` off level."""
    if np.hypot(side[:, X], side[:, Z]).min() < FLIP:
        return twist
    heading = np.unwrap(np.arctan2(-side[:, Z], side[:, X]))
    out: fk.Floats = heading - math.pi * np.round((heading[0] - twist[0]) / math.pi)
    return out


def _wrap(angle: ArrayLike) -> fk.Floats:
    """Radians within half a turn."""
    out: fk.Floats = (np.asarray(angle, dtype=np.float64) + math.pi) % math.tau - math.pi
    return out


def _quat(matrices: fk.Floats) -> fk.Floats:
    """`(..., 3, 3)` rotations to `(..., 4)` quaternions (w, x, y, z), w >= 0."""
    diagonal = np.stack([matrices[..., 0, 0], matrices[..., 1, 1], matrices[..., 2, 2]], axis=-1)
    scalar = (
        np.sqrt(np.maximum(0.0, 1 + diagonal[..., 0] + diagonal[..., 1] + diagonal[..., 2])) / 2
    )
    x = np.sqrt(np.maximum(0.0, 1 + diagonal[..., 0] - diagonal[..., 1] - diagonal[..., 2])) / 2
    y = np.sqrt(np.maximum(0.0, 1 - diagonal[..., 0] + diagonal[..., 1] - diagonal[..., 2])) / 2
    z = np.sqrt(np.maximum(0.0, 1 - diagonal[..., 0] - diagonal[..., 1] + diagonal[..., 2])) / 2
    x = np.copysign(x, matrices[..., 2, 1] - matrices[..., 1, 2])
    y = np.copysign(y, matrices[..., 0, 2] - matrices[..., 2, 0])
    z = np.copysign(z, matrices[..., 1, 0] - matrices[..., 0, 1])
    out: fk.Floats = np.stack([scalar, x, y, z], axis=-1)
    return out


def _grid(frames: int) -> fk.Floats:
    """The key frames of a clip `frames` long: every KEY_STEP, and its end."""
    out: fk.Floats = np.unique(np.append(np.arange(0, frames, KEY_STEP), frames)).astype(float)
    return out


def _turned(
    own: Clip, whole: Clip, rig: fk.Rig, skeleton: Skeleton, pad_track: int, root_track: int
) -> Clip:
    """The root's part clip `own` with the body's turn over `whole` taken out (`carry`)."""
    frame_count = motion.frames(whole)
    theta = (
        body_turn(rig, whole, skeleton, np.arange(frame_count + 1.0))
        if frame_count > 0
        else np.zeros(1)
    )
    if max(abs(theta[0]), abs(theta[-1])) < TURN_MIN:
        return own
    root_joint = root(skeleton)
    top = own.tracks[root_track]
    if any(
        channel.bit in _ROT and any(keyframe.value for keyframe in channel.keyframes)
        for channel in top.channels
    ):
        raise ValueError("the root rotates, so a turn cannot go on it")
    grid = _grid(frame_count)
    turn_samples = theta[grid.astype(int)]
    turn = _curve(grid, turn_samples)
    curves = fk.Curves(whole, rig)

    def back(joint: int) -> Callable[[fk.Floats], fk.Floats]:
        """`joint`'s x and z at frames, turned back by the curve."""
        return lambda frames: _turn_xz(curves.pose(frames)[1][:, joint], -turn(frames))

    def bake(sample_frames: fk.Floats, values: fk.Floats, joint: int) -> list[Channel]:
        ins, outs = _ease(back(joint), sample_frames, -1), _ease(back(joint), sample_frames, 1)
        return [
            Channel(0, _keys(sample_frames, values[axis], ins[axis], outs[axis], "loc"))
            for axis in (0, 1)
        ]

    base, travel = (
        own.tracks[pad_track],
        Track([channel for channel in top.channels if channel.bit not in _ROT]),
    )
    tracks = list(own.tracks)
    sways, travels = _locs(base), _locs(top)
    if X in sways or Z in sways:
        fast = np.flatnonzero(np.abs(np.diff(turn_samples)) > FAST_TURN)
        dense = [
            frame for knot in fast for frame in range(int(grid[knot]), int(grid[knot + 1]) + 1)
        ]
        sample_frames = np.union1d(
            grid, [keyframe.frame for sway in sways.values() for keyframe in sway.keyframes] + dense
        )
        sample_frames = sample_frames[(sample_frames >= 0) & (sample_frames <= frame_count)]
        x, z = bake(sample_frames, back(0)(sample_frames), 0)
        tracks[pad_track] = _track(base, {X: x, Y: sways.get(Y), Z: z}, frame_count)
    if X in travels or Z in travels:
        loc = curves.pose(grid)[1][:, root_joint]
        steps = _turn_xz(np.diff(loc, axis=0), -turn_samples[1:])
        path = loc[0, [X, Z]][:, None] + np.hstack([[[0.0], [0.0]], np.cumsum(steps, axis=1)])
        x, z = bake(grid, path, root_joint)
        travel = _track(travel, {X: x, Y: None, Z: z}, frame_count)
    lines = -np.diff(turn_samples) / np.diff(grid)
    ins, outs = np.append(0.0, lines), np.append(lines, 0.0)
    rot = Channel(_ROT_Y, _keys(grid, -turn_samples, ins, outs, "rot"))
    tracks[root_track] = Track(sorted([*travel.channels, rot], key=lambda channel: channel.bit))
    return Clip(tracks, own.loop, own.loop_start)


def _turn_xz(vectors: fk.Floats, theta: fk.Floats) -> fk.Floats:
    """`(2, n)`: the x and z of `(n, 3)` vectors turned by `theta` the way YAW grows."""
    cosine, sine = np.cos(theta), np.sin(theta)
    out: fk.Floats = np.stack(
        [
            vectors[:, X] * cosine + vectors[:, Z] * sine,
            -vectors[:, X] * sine + vectors[:, Z] * cosine,
        ]
    )
    return out


_EPS = 1e-3
"""Clip frames a one-sided slope is measured over."""


def _ease(
    curve_func: Callable[[fk.Floats], fk.Floats], sample_frames: fk.Floats, side: int
) -> fk.Floats:
    """The slope of `curve_func` at `sample_frames` from the left (`side` -1) or the right (1),
    per clip frame."""
    out: fk.Floats = (curve_func(sample_frames + side * _EPS) - curve_func(sample_frames)) / (
        side * _EPS
    )
    return out


def _curve(grid: fk.Floats, values: fk.Floats) -> Callable[[ArrayLike], fk.Floats]:
    """`values` at `grid` joined by straight lines, held outside it, as the framework joins YAW's
    keys: what the root's turn and `Turn.yaw` follow, so the two cancel but for
    what thinning moves the root."""

    def evaluate(frame: ArrayLike) -> fk.Floats:
        out: fk.Floats = np.interp(np.asarray(frame, dtype=np.float64), grid, values)
        return out

    return evaluate


def _keys(
    sample_frames: fk.Floats, values: fk.Floats, ins: fk.Floats, outs: fk.Floats, kind: Kind
) -> list[Keyframe]:
    """Keys through `values` at frames `sample_frames`, entering and leaving with slopes `ins`,
    `outs`."""
    unit = dequantize(kind, 1)
    return [
        Keyframe(s16(value / unit), int(frame), s16(ease_in / unit), s16(ease_out / unit))
        for frame, value, ease_in, ease_out in zip(sample_frames, values, ins, outs, strict=True)
    ]


@dataclass(frozen=True)
class Turn:
    """What YAW turns while an entry's clip plays: `keys[k]` YAW units at clip frame
    `k * KEY_STEP`, the last at the clip's end, the body's own facing (`body_turn`), which
    `carry` turned the clip back by. YAW reads its value at the clip's start plus the key at
    the cursor less the key there, as the root motion is applied; `total` is the turn."""

    frames: int
    keys: tuple[int, ...]
    data: int
    """YAW units the clip's own body turned from its first frame to its last."""
    authored: float | None
    """The manifest's `turn`, degrees."""

    @property
    def total(self) -> int:
        """YAW units turned over the clip."""
        return self.keys[-1] - self.keys[0]

    def yaw(self, frame: ArrayLike) -> fk.Floats:
        """YAW units at clip frame `frame`, on the curve the root's turn follows."""
        return _curve(_grid(self.frames), np.asarray(self.keys, dtype=np.float64))(frame)

    def lua(self) -> str:
        """The keys as 4 hex digits each, YAW's own 16 bits: the port's turns module."""
        return "".join(f"{key & 0xFFFF:04x}" for key in self.keys)


def turn_of(clip: Clip, skeleton: Skeleton, authored: float | None = None) -> Turn | None:
    """YAW's curve over a carried whole-rig `clip`: the turn `carry` put on its root, plus the
    difference to the manifest's `authored` degrees eased in (smoothstep), as a scale would blow
    a small turn's sway up. None where neither turns it."""
    root_joint = root(skeleton)
    frame_count = motion.frames(clip)
    turns = root_joint < len(clip.tracks) and any(
        channel.bit == _ROT_Y and channel.keyframes for channel in clip.tracks[root_joint].channels
    )
    if frame_count <= 0 or (not turns and authored is None):
        return None
    grid = _grid(frame_count)
    rot, _ = fk.Curves(clip, fk.Rig.from_skeleton(skeleton)).pose(grid)
    data = -rot[:, root_joint, Y]
    net = float(data[-1] - data[0])
    theta = data
    if authored is not None:
        progress = grid / frame_count
        theta = data + (math.radians(authored) - net) * (3 * progress**2 - 2 * progress**3)
    keys = tuple(int(key) for key in np.round(theta / math.tau * TURN))
    if authored is None and not any(keys):
        return None
    return Turn(frame_count, keys, round(net / math.tau * TURN), authored)


def turns(
    anim: fu.Anim, skeleton: Skeleton, authored: Mapping[int, float] | None = None
) -> dict[int, Turn]:
    """`turn_of` each filled entry of a carried `anim`, `authored` degrees by entry."""
    out = {}
    for entry in motion.filled(anim):
        clip = fk.rig_clip(anim, entry, skeleton)
        turn = None if clip is None else turn_of(clip, skeleton, (authored or {}).get(entry))
        if turn is not None:
            out[entry] = turn
    return out


def _carried(clip: Clip, pad_track: int, root_track: int) -> Clip:
    base, top = clip.tracks[pad_track], clip.tracks[root_track]
    if any(
        channel.bit in _ROT and any(keyframe.value for keyframe in channel.keyframes)
        for channel in base.channels
    ):
        raise ValueError("joint 0 rotates, so its travel cannot move to the root")
    base_locs, top_locs = _locs(base), _locs(top)
    if not _keyed(top_locs.get(Y)):
        return clip
    span = motion.frames(clip) or 2
    new_base = _track(
        base,
        {X: top_locs.get(X), Y: _sum(base_locs.get(Y), top_locs.get(Y)), Z: top_locs.get(Z)},
        span,
    )
    new_top = _track(top, {X: base_locs.get(X), Y: None, Z: base_locs.get(Z)}, span)
    tracks = list(clip.tracks)
    tracks[pad_track], tracks[root_track] = new_base, new_top
    return Clip(tracks, clip.loop, clip.loop_start)


def _locs(track: Track) -> dict[int, Channel]:
    return {
        axis: channel
        for axis, bit in _LOC.items()
        for channel in track.channels
        if channel.bit == bit
    }


def _track(old: Track, loc: dict[int, Channel | None], span: int) -> Track:
    """`old` with its location channels replaced by `loc`'s; a track left empty that had
    channels rests instead of collapsing its joint."""
    kept = [channel for channel in old.channels if channel.bit not in _LOC.values()]
    moved = [
        Channel(_LOC[axis], list(channel.keyframes))
        for axis, channel in loc.items()
        if channel is not None
    ]
    channels = sorted(kept + moved, key=lambda channel: channel.bit)
    if not channels and old.channels:
        return motion.rest(span)
    return Track(channels)


def _sum(left: Channel | None, right: Channel | None) -> Channel | None:
    """The channel whose spline is `left`'s plus `right`'s: keyed on both key sets, each key's value
    and its two slopes summed, which is exact between keys (raw units, rounded)."""
    if left is None or right is None:
        return left or right
    frames = sorted(
        {keyframe.frame for keyframe in left.keyframes}
        | {keyframe.frame for keyframe in right.keyframes}
    )
    keys = []
    for frame in frames:
        value = value_at(left.keyframes, frame) + value_at(right.keyframes, frame)
        ease_in = slope_at(left.keyframes, frame, left=True) + slope_at(
            right.keyframes, frame, left=True
        )
        ease_out = slope_at(left.keyframes, frame, left=False) + slope_at(
            right.keyframes, frame, left=False
        )
        keys.append(Keyframe(*(s16(x) for x in (value, frame, ease_in, ease_out))))
    return Channel(left.bit, keys)


def _above(skeleton: Skeleton, joint: int) -> list[int]:
    """`joint`'s ancestors."""
    out = []
    parent = skeleton.bones[joint].parent
    while 0 <= parent < len(skeleton.bones) and parent not in out:
        out.append(parent)
        parent = skeleton.bones[parent].parent
    return out
