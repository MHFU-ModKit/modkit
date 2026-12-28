# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A clip as Blender F-curves and back, without bpy.

Bones rest at their bind joint with an identity orientation, so a pose bone's channels are the
engine's: `rotation_euler` (mode XYZ, the engine's Rz·Ry·Rx) is the rotation channel, `location`
the location channel less the bind offset, `scale` the size channel (the bones inherit scale
ALIGNED, as the engine sizes joints). A key is Bezier with FREE handles a third of the span
out, which makes Blender's curve the engine's spline (`fk.spline`): a handle's slope is its ease.
Channels Blender does not pose (`scl`, the unnamed bits) ride on custom properties of the pose
bone, so they come back unchanged and move nothing.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from mhp_formats.anim import Channel, Clip, Keyframe, Track, channel_kind, dequantize
from numpy.typing import NDArray

Floats = NDArray[np.float64]

ROTATION = "rotation_euler"
LOCATION = "location"
SIZE = "scale"
POSED = (ROTATION, LOCATION, SIZE)
"""The pose-bone properties that move it."""
_KIND_PROPS = {"rot": ROTATION, "loc": LOCATION, "size": SIZE}
_FIRST_BITS = {ROTATION: 0x008, LOCATION: 0x040, SIZE: 0x001}
EXTRA = "mhfu_ch_{:03x}"
"""The pose-bone custom property carrying a channel Blender does not pose, by bit."""
LINEAR = "LINEAR"
_S16 = (-0x8000, 0x7FFF)
_UNNAMED_STEP = 1 / 16
"""The engine dequantizes every channel but rotation by 1/16."""
_PATH = re.compile(r'pose\.bones\["((?:[^"\\]|\\.)*)"\](?:\.(\w+)|\["((?:[^"\\]|\\.)*)"\])$')


@dataclass(frozen=True)
class Target:
    """Where a channel lives on its pose bone."""

    prop: str
    """One of `POSED` or a custom property name."""
    index: int
    step: float
    """What one raw unit is worth there."""

    @property
    def custom(self) -> bool:
        return self.prop not in POSED


def target(bit: int) -> Target:
    named = channel_kind(bit)
    if named is not None and named[0] in _KIND_PROPS:
        kind, axis = named
        return Target(_KIND_PROPS[kind], axis, dequantize(kind, 1))
    step = _UNNAMED_STEP if named is None else dequantize(named[0], 1)
    return Target(EXTRA.format(bit), 0, step)


def bit_of(prop: str, index: int) -> int | None:
    """The channel bit `target` puts on `prop[index]`; None for anything else. A size channel
    on a custom property, as add-on 0.1.1 stored it, still reads."""
    if prop in POSED:
        return _FIRST_BITS[prop] << index if 0 <= index < 3 else None
    if index == 0 and prop.startswith("mhfu_ch_"):
        try:
            bit = int(prop.removeprefix("mhfu_ch_"), 16)
        except ValueError:
            return None
        return bit if target(bit).prop in (prop, SIZE) else None
    return None


def data_path(bone: str, prop: str) -> str:
    owner = f'pose.bones["{_escape(bone)}"]'
    return f"{owner}.{prop}" if prop in POSED else f'{owner}["{_escape(prop)}"]'


def parse_path(path: str) -> tuple[str, str] | None:
    """`(bone, prop)` of a pose-bone data path, None for any other."""
    match = _PATH.match(path)
    if match is None:
        return None
    return _unescape(match[1]), match[2] if match[2] is not None else _unescape(match[3])


@dataclass
class Curve:
    """One F-curve: key points `(frame, value)` and their handles, each `(keys, 2)`."""

    bone: str
    prop: str
    index: int
    coords: Floats
    left: Floats
    right: Floats
    interpolation: Sequence[str] = field(default=())
    """Per key, Blender's names; empty means Bezier throughout."""

    @property
    def data_path(self) -> str:
        return data_path(self.bone, self.prop)


def points(keys: Sequence[Keyframe], step: float, offset: float = 0.0) -> tuple[Floats, ...]:
    """`(coords, left, right)` for engine keys, in Blender's units (`raw * step - offset`).

    A handle sits a third of the way to the neighbouring key, or one frame out where there is
    none; its y comes from its x as Blender stores it, so the slope reads back exactly."""
    key_count = len(keys)
    frame = np.array([key.frame for key in keys], dtype=np.float64)
    value = np.array([key.value for key in keys], dtype=np.float64) * step - offset
    coords = np.stack([frame, value], axis=-1).reshape(key_count, 2)
    gap = np.diff(frame)
    before = np.concatenate([[0.0], gap])
    after = np.concatenate([gap, [0.0]])
    out = []
    for span, ease, sign in ((before, "ease_in", -1.0), (after, "ease_out", 1.0)):
        reach = np.where(span > 0, span / 3, 1.0)
        x = (frame + sign * reach).astype(np.float32).astype(np.float64)
        slope = np.array([getattr(key, ease) for key in keys], dtype=np.float64) * step
        out.append(np.stack([x, value + slope * (x - frame)], axis=-1).reshape(key_count, 2))
    return coords, out[0], out[1]


def keyframes(
    coords: Floats,
    left: Floats,
    right: Floats,
    step: float,
    offset: float = 0.0,
    interpolation: Sequence[str] = (),
) -> list[Keyframe]:
    """Engine keys for Blender key points: `points`' inverse, which rounds to the format.

    A key's ease is its handle's slope; a Linear segment gives both its ends the chord's slope.
    Other interpolation modes are read as Bezier."""
    coords, left, right = (
        np.asarray(array, dtype=np.float64).reshape(-1, 2) for array in (coords, left, right)
    )
    key_count = len(coords)
    frame, value = coords[:, 0], coords[:, 1]
    ease_in = _slope(value - left[:, 1], frame - left[:, 0])
    ease_out = _slope(right[:, 1] - value, right[:, 0] - frame)
    linear = np.array(
        [index < key_count - 1 and mode == LINEAR for index, mode in enumerate(interpolation)],
        dtype=bool,
    )
    if linear.any():
        linear_keys = np.flatnonzero(linear)
        chord = _slope(
            value[linear_keys + 1] - value[linear_keys], frame[linear_keys + 1] - frame[linear_keys]
        )
        ease_out[linear_keys] = chord
        ease_in[linear_keys + 1] = chord
    return [
        Keyframe(
            _raw(key_value + offset, step),
            _raw(key_frame, 1.0),
            _raw(key_ease_in, step),
            _raw(key_ease_out, step),
        )
        for key_frame, key_value, key_ease_in, key_ease_out in zip(
            frame, value, ease_in, ease_out, strict=True
        )
    ]


def to_curves(
    clip: Clip,
    bones: Sequence[str],
    bind_local: Floats,
    joint_tracks: Mapping[int, int] | None = None,
) -> list[Curve]:
    """`clip`'s channels on the bones that play them; `bones[j]` names joint j.

    `joint_tracks` maps joint to track (a donor's records); without it track j drives joint j.
    Tracks no joint plays have no curve."""
    out = []
    for joint, track_index in _track_of(joint_tracks, len(bones), len(clip.tracks)).items():
        for channel in clip.tracks[track_index].channels:
            channel_target = target(channel.bit)
            coords, left, right = points(
                channel.keyframes, channel_target.step, _offset(channel_target, bind_local, joint)
            )
            out.append(
                Curve(bones[joint], channel_target.prop, channel_target.index, coords, left, right)
            )
    return out


def to_clip(
    curves: Iterable[Curve],
    joints: Mapping[str, int],
    bind_local: Floats,
    loop: int,
    loop_start: float,
    base: Clip | None = None,
    joint_tracks: Mapping[int, int] | None = None,
) -> Clip:
    """`to_curves`' inverse: the clip a set of F-curves plays; `joints` maps bone name to joint.

    A track a joint plays holds that bone's curves, in `base`'s channel order where `base` has
    the channel, the rest by bit; a track no joint plays comes from `base`. Without `base` the
    clip has a track for every joint, or for every mapped track. Curves of other bones and
    properties are ignored."""
    joint_count = len(bind_local)
    width = len(base.tracks) if base is not None else 0
    if joint_tracks is not None:
        width = max(width, max(joint_tracks.values(), default=-1) + 1)
    track_of = _track_of(joint_tracks, joint_count, width or joint_count)
    width = width or joint_count
    by_track: dict[int, dict[int, list[Keyframe]]] = {
        track_index: {} for track_index in track_of.values()
    }
    for curve in curves:
        joint = joints.get(curve.bone)
        bit = bit_of(curve.prop, curve.index)
        if joint is None or bit is None or joint not in track_of:
            continue
        channel_target = target(bit)
        offset = _offset(channel_target, bind_local, joint)
        by_track[track_of[joint]][bit] = keyframes(
            curve.coords, curve.left, curve.right, channel_target.step, offset, curve.interpolation
        )
    native = [] if base is None else list(base.tracks)
    tracks = native + [Track() for _ in range(width - len(native))]
    for track_index, found in by_track.items():
        order = (
            [channel.bit for channel in native[track_index].channels]
            if track_index < len(native)
            else []
        )
        bits = [bit for bit in order if bit in found] + sorted(set(found) - set(order))
        tracks[track_index] = Track([Channel(bit, found[bit]) for bit in bits])
    return Clip(tracks, loop, loop_start)


def _offset(channel_target: Target, bind_local: Floats, joint: int) -> float:
    """What a location curve leaves out: the joint's bind offset on that axis."""
    return (
        float(bind_local[joint][channel_target.index]) if channel_target.prop == LOCATION else 0.0
    )


def _track_of(joint_tracks: Mapping[int, int] | None, joints: int, tracks: int) -> dict[int, int]:
    if joint_tracks is None:
        return {joint: joint for joint in range(min(joints, tracks))}
    return {
        joint: track_index
        for joint, track_index in sorted(joint_tracks.items())
        if 0 <= joint < joints and 0 <= track_index < tracks
    }


def _slope(delta_y: Floats, delta_x: Floats) -> Floats:
    out: Floats = np.divide(delta_y, delta_x, out=np.zeros_like(delta_y), where=delta_x > 0)
    return out


def _raw(x: float, step: float) -> int:
    scaled = x / step
    if not math.isfinite(scaled):
        return 0
    return max(_S16[0], min(_S16[1], round(scaled)))


def _escape(name: str) -> str:
    return name.replace("\\", "\\\\").replace('"', '\\"')


def _unescape(name: str) -> str:
    return re.sub(r"\\(.)", r"\1", name)
