# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MHFU in-game animation: the donor's moveset rebuilt as the clips the engine plays on the port's
joints, and an edited whole-rig clip written back into an executor entry.

MHFU splits one rig into parts by `Bone.stream` (the Tigrex: 31 body, 9 head, 5 tail joints),
each part's clips in its own animation streams (`mhfu.entries.PART_STREAMS`), all playing the same
executor entry together (`fk.entry_slot`). `fk.rig_clip` joins an entry's parts into one clip;
`split` and `put` undo it. MHP3rd keeps each clip whole, in independent streams.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

import numpy as np
from mhfu import addresses
from mhfu.entries import PART_STREAMS
from mhp_formats import fu, p3rd
from mhp_formats.anim import (
    CHANNEL_BITS,
    AnimPack,
    Channel,
    Clip,
    Keyframe,
    Track,
    dequantize,
    quantize,
)
from mhp_formats.skeleton import Skeleton
from numpy.typing import ArrayLike

from .fk import Floats, entry_of, entry_slot, part_clip, part_joints, rig_clip, spline

__all__ = [
    "KEY_STEP",
    "SOURCE_BANK",
    "build",
    "clip_id",
    "cut",
    "filled",
    "frames",
    "lift",
    "moveset",
    "pelvis",
    "put",
    "rest",
    "s16",
    "slope_at",
    "split",
    "value_at",
]

_BIT = {kind: bit for bit, kind in CHANNEL_BITS.items()}
_ROTATION = tuple(_BIT["rot", axis] for axis in range(3))
_LOCATION = {_BIT["loc", axis] for axis in range(3)}
_LOC_Y = _BIT["loc", 1]
_PLAYABLE = 0x1FF
"""Size, rotation and location. The engine looks a channel up in a table indexed by its bit and
crashes on the scale bits."""
_MIN_SPAN = 2
"""Frames a rest track spans on a clip without keyframes, so the interpolator has a span."""
KEY_STEP = int(addresses.STEER_KEY_STEP)
"""Clip frames between the keys `travel.carry` bakes and `travel.Turn` holds, and between travel
samples: the engine's clip speed, so its cursor lands on them; the framework's constant."""
SOURCE_BANK = 100
"""MHP3rd motion ids per stream: a clip's id is `stream * SOURCE_BANK + slot`."""


def clip_id(stream: int, slot: int) -> int:
    """MHP3rd's motion id of `slot` in `stream`."""
    if not 0 <= slot < SOURCE_BANK:
        raise ValueError(f"slot {slot} of stream {stream} has no motion id")
    return stream * SOURCE_BANK + slot


def moveset(anim: bytes) -> dict[int, Clip]:
    """A donor's clips by MHP3rd motion id (`clip_id`), every stream of its animation file."""
    out = {}
    for stream_index, stream in enumerate(p3rd.Anim.from_bytes(anim).streams):
        for slot, clip in enumerate(stream):
            if clip is not None:
                out[clip_id(stream_index, slot)] = clip
    return out


def frames(clip: Clip) -> int:
    """The last keyframe: a clip's length."""
    return max(
        (
            keyframe.frame
            for track in clip.tracks
            for channel in track.channels
            for keyframe in channel.keyframes
        ),
        default=0,
    )


def places(clip: Clip, track: int, axis: int) -> tuple[float, ...]:
    """What the location of `track` is on `axis` (1 the height) at each whole frame, in world
    units; empty where it has none."""
    channels = clip.tracks[track].channels if track < len(clip.tracks) else []
    keys = next(
        (one.keyframes for one in channels if CHANNEL_BITS.get(one.bit) == ("loc", axis)), []
    )
    if not any(keyframe.value for keyframe in keys):
        return ()
    return tuple(
        dequantize("loc", round(value_at(keys, frame))) for frame in range(frames(clip) + 1)
    )


def cut(clip: Clip, start: int, length: int) -> Clip:
    """Frames `start` to `start + length` of `clip` as a clip of their own, from frame 0.

    Each keyed channel gets a key at both ends on the source's curve, its keys between them
    kept, so two cuts that meet share the pose there. It loops only where it runs to the
    clip's end, from the source's loop start; past the end of a looping clip it goes on round
    the loop, as the engine's cursor does, a location from where the last round left it, and
    plays once."""
    end = start + length
    have = frames(clip)
    around = clip.loop and 0 <= clip.loop_start < have
    if start < 0 or length < 1 or start >= have or (end > have and not around):
        raise ValueError(f"frames {start}..{end} are not within the clip's {have}")
    pieces = _pieces(start, end, have, round(clip.loop_start))
    tracks = [Track([_cut(channel, pieces) for channel in track.channels]) for track in clip.tracks]
    if clip.loop and end == have:
        return Clip(tracks, clip.loop, max(0.0, clip.loop_start - start))
    return Clip(tracks)


def _pieces(start: int, end: int, have: int, loop_start: int) -> list[tuple[int, int, int]]:
    """Frames `start` to `end` as (first, last, how far to move them) of a clip `have` long; a
    loop's start shows one step after its end."""
    out = [(start, min(end, have), -start)]
    around = have + KEY_STEP - loop_start
    for shown in range(around, end - loop_start + 1, around):
        out.append((loop_start, min(end - shown, have), shown - start))
    last, moved = out[-1][1:]
    return out if last + moved == end - start else [*out, (last, last, end - start - last)]


def _cut(channel: Channel, pieces: Sequence[tuple[int, int, int]]) -> Channel:
    keys = channel.keyframes
    if not keys:
        return Channel(channel.bit, [])

    def edge(frame: int, moved: int) -> Keyframe:
        ease = (slope_at(keys, frame, left=True), slope_at(keys, frame, left=False))
        return Keyframe(*(s16(x) for x in (value_at(keys, frame), frame + moved, *ease)))

    out = list[Keyframe]()
    for first, last, moved in pieces:
        inner = [
            keyframe._replace(frame=keyframe.frame + moved)
            for keyframe in keys
            if first < keyframe.frame < last
        ]
        piece = [edge(first, moved), *sorted(inner, key=_frame)]
        piece += [edge(last, moved)] if last > first else []
        carried = out[-1].value - piece[0].value if out and channel.bit in _LOCATION else 0
        out += [keyframe._replace(value=s16(keyframe.value + carried)) for keyframe in piece]
    return Channel(channel.bit, out)


def _frame(keyframe: Keyframe) -> int:
    return keyframe.frame


def s16(x: float) -> int:
    """`x` rounded to a keyframe word."""
    rounded = round(x)
    if not -0x8000 <= rounded <= 0x7FFF:
        raise ValueError(f"{x:.0f} does not fit a keyframe")
    return rounded


def _segment(
    keys: Sequence[Keyframe], frame: float, left: bool
) -> tuple[Keyframe, Keyframe] | None:
    """The keys around `frame`, the one ending at `frame` when `left`; None outside them, where the
    channel holds."""
    ordered = sorted(keys, key=_frame)
    for key_before, key_after in zip(ordered, ordered[1:], strict=False):
        inside = (
            key_before.frame < frame <= key_after.frame
            if left
            else key_before.frame <= frame < key_after.frame
        )
        if inside and key_after.frame > key_before.frame:
            return key_before, key_after
    return None


def values_at(keys: Sequence[Keyframe], times: ArrayLike) -> Floats:
    """A channel's raw values at `times` (`fk.spline`), held before its first key and after its
    last."""
    value, frame, ease_in, ease_out = np.array(sorted(keys, key=_frame), dtype=np.float64).T
    held = np.clip(np.asarray(times, dtype=np.float64), frame[0], frame[-1])
    upper = np.minimum(np.searchsorted(frame, held, side="right"), len(frame) - 1)
    lower = np.maximum(upper - 1, 0)
    return spline(
        held,
        frame[lower],
        value[lower],
        ease_out[lower],
        frame[upper],
        value[upper],
        ease_in[upper],
    )


def value_at(keys: Sequence[Keyframe], frame: float) -> float:
    """`values_at` for one frame."""
    return float(values_at(keys, frame))


def slope_at(keys: Sequence[Keyframe], frame: float, *, left: bool) -> float:
    """A channel's slope at `frame` from the left or the right, raw units per frame: a key's own
    ease there, 0 where the channel holds."""
    seg = _segment(keys, frame, left)
    if seg is None:
        return 0.0
    key_before, key_after = seg
    if frame == key_before.frame:
        return float(key_before.ease_out)
    if frame == key_after.frame:
        return float(key_after.ease_in)
    span = key_after.frame - key_before.frame
    fraction = (frame - key_before.frame) / span
    return (
        (
            key_before.value * (6 * fraction * fraction - 6 * fraction)
            + key_after.value * (6 * fraction - 6 * fraction * fraction)
        )
        / span
        + key_before.ease_out * (3 * fraction * fraction - 4 * fraction + 1)
        + key_after.ease_in * (3 * fraction * fraction - 2 * fraction)
    )


def filled(anim: AnimPack) -> list[int]:
    """Every executor entry some stream fills."""
    return sorted(
        {
            entry_of(stream_index, slot)
            for stream_index, stream in enumerate(anim.streams)
            for slot, clip in enumerate(stream)
            if clip is not None
        }
    )


def split(clip: Clip, streams: Sequence[int]) -> dict[int, Clip]:
    """A whole-rig `clip` (track j drives joint j) dealt to the skeleton's parts, `streams[j]`
    being joint j's part (`Bone.stream`): each part's tracks in joint order, `clip`'s loop."""
    if len(clip.tracks) != len(streams):
        raise ValueError(f"{len(clip.tracks)} tracks for {len(streams)} joints")
    return {
        part: Clip([clip.tracks[joint] for joint in joints], clip.loop, clip.loop_start)
        for part, joints in part_joints(streams).items()
    }


def put(anim: fu.Anim, slot: int, clip: Clip, skeleton: Skeleton) -> fu.Anim:
    """`anim` with the whole-rig `clip` (as `fk.rig_clip` reads it) written back into executor
    entry `slot`.

    A part whose tracks and loop come out unchanged keeps its own clip object, so the slots
    sharing it still share one copy in the file. A part keeps its own `loop` and `loop_start`
    unless `clip` changes the slot's (`rig_clip` reports the first part's), and its tracks past
    its joints. A track `clip` leaves empty where the part's own is keyed plays `rest` instead:
    an empty track collapses its joint's geometry. Raises ValueError where `clip` keys a joint
    whose part does not play `slot`."""
    streams = [bone.stream for bone in skeleton.bones]
    whole = rig_clip(anim, slot, skeleton)
    span = frames(clip) or _MIN_SPAN
    retimed = whole is not None and (clip.loop, clip.loop_start) != (whole.loop, whole.loop_start)
    out = [list(stream) for stream in anim.streams]
    joints = part_joints(streams)
    for part, new in split(clip, streams).items():
        native = part_clip(anim, part, slot)
        if native is None:
            keyed = [
                joint
                for joint, track in zip(joints[part], new.tracks, strict=True)
                if track.channels
            ]
            if keyed:
                raise ValueError(
                    f"slot {slot}: joints {keyed} are keyed, but their part does not play it"
                )
            continue
        tracks = list(native.tracks)
        for track_index, track in enumerate(new.tracks):
            if track_index < len(tracks):
                emptied = not track.channels and tracks[track_index].channels
                tracks[track_index] = rest(span) if emptied else track
            elif track.channels:
                raise ValueError(
                    f"slot {slot}: joint {joints[part][track_index]} is keyed, but its part's clip "
                    "has "
                    f"{len(tracks)} tracks"
                )
        loop = (clip.loop, clip.loop_start) if retimed else (native.loop, native.loop_start)
        if tracks != native.tracks or loop != (native.loop, native.loop_start):
            stream_index, slot_index = entry_slot(part, slot)
            out[stream_index][slot_index] = Clip(tracks, *loop)
    return fu.Anim(out, anim.tail)


def rest(frames: int) -> Track:
    """A track holding its joint at the bind pose for `frames` frames.

    A joint with no channels keeps a zeroed matrix and collapses its geometry to the origin; zero
    rotation poses it at its bind offset from its parent."""
    keys = [Keyframe(0, 0), Keyframe(0, frames)]
    return Track([Channel(bit, list(keys)) for bit in _ROTATION])


def build(
    clips: Mapping[int, Clip],
    layout: Mapping[int, int],
    host: fu.Anim,
    streams: Sequence[int],
    track_of: Mapping[int, int | None] | None = None,
    keep_host: bool = False,
) -> fu.Anim:
    """The donor's `clips` (by id) as an in-game animation on the host's stream layout, each in
    the executor entry `layout` (entry -> id) gives it.

    `streams` is the joint count of each skeleton part (`Bone.stream`), in joint order; joint `j`
    plays donor track `track_of[j]`, or track `j` without a map, and rests for the clip's own
    length where that is None or missing. Scale channels are dropped. An entry the layout leaves
    keeps the host's clips with `keep_host` (they fit the host's rig only), else stays empty."""
    if any(width < 0 for width in streams):
        raise ValueError(f"negative stream width in {list(streams)}")
    for part, width in enumerate(streams):
        stream_index = PART_STREAMS * part
        if width and not any(clip is not None for clip in _stream(host, stream_index)):
            raise ValueError(f"part {part} plays stream {stream_index}, where the host has no clip")
    if not layout:
        raise ValueError("the layout places no clip")
    part_of = [part for part, width in enumerate(streams) for _ in range(width)]
    parts: dict[int, dict[int, Clip]] = {}
    out: list[list[Clip | None]] = [
        list(host_stream) if keep_host else [None for _ in host_stream]
        for host_stream in host.streams
    ]
    for entry, cid in sorted(layout.items()):
        clip = clips.get(cid)
        if clip is None:
            raise ValueError(f"entry {entry}: the donor has no clip {cid}")
        if id(clip) not in parts:
            tracks = _joint_tracks(clip, len(part_of), track_of)
            parts[id(clip)] = split(Clip(tracks, clip.loop, clip.loop_start), part_of)
        for part, width in enumerate(streams):
            stream_index, slot = entry_slot(part, entry)
            if not width:
                continue
            if slot >= len(_stream(host, stream_index)):
                raise ValueError(
                    f"entry {entry}: stream {stream_index} has {len(_stream(host, stream_index))} "
                    "slots"
                )
            out[stream_index][slot] = parts[id(clip)][part]
    return fu.Anim(out)


def pelvis(
    clips: Iterable[Clip | None],
    bone_of_track: Mapping[int, int] | None = None,
    parents: Sequence[int] = (),
) -> int | None:
    """The track a ground lift moves: the root-most bone with a location-Y channel, else the
    track with the largest mean location Y. None when no track has one.

    `bone_of_track` places tracks on the bones `parents` links. Root-most, not largest: a rig
    that forks into front and rear halves carries the body height below the fork on one side,
    and lifting that side stands the monster on its hind legs."""
    score: dict[int, float] = {}
    for clip in clips:
        if clip is None:
            continue
        for track_index, track in enumerate(clip.tracks):
            for channel in track.channels:
                if channel.bit == _LOC_Y and channel.keyframes:
                    mean = sum(abs(keyframe.value) for keyframe in channel.keyframes) / len(
                        channel.keyframes
                    )
                    score[track_index] = score.get(track_index, 0.0) + mean
    if not score:
        return None
    if bone_of_track and parents:
        placed = [track_index for track_index in score if track_index in bone_of_track]
        if placed:
            return min(placed, key=lambda track: (_depth(bone_of_track[track], parents), track))
    return max(score, key=score.__getitem__)


def lift(clips: Mapping[int, Clip], units: float, track: int) -> dict[int, Clip]:
    """`clips` with `units` (world units) added to `track`'s location Y in every clip.

    The whole body rises with the pelvis and its bob is kept; this moves a donor rig authored
    against another game's floor onto MHFU's, where the rest pose stands on the origin."""
    raw = quantize("loc", units)
    done: dict[int, Clip] = {}
    out: dict[int, Clip] = {}
    for key, clip in clips.items():
        if track >= len(clip.tracks):
            out[key] = clip
            continue
        if id(clip) not in done:
            tracks = list(clip.tracks)
            tracks[track] = Track([_lifted(channel, raw) for channel in tracks[track].channels])
            done[id(clip)] = Clip(tracks, clip.loop, clip.loop_start)
        out[key] = done[id(clip)]
    return out


def _lifted(channel: Channel, raw: int) -> Channel:
    if channel.bit != _LOC_Y:
        return channel
    keys = [
        keyframe._replace(value=max(-0x8000, min(0x7FFF, keyframe.value + raw)))
        for keyframe in channel.keyframes
    ]
    return Channel(channel.bit, keys)


def _joint_tracks(
    clip: Clip, joints: int, track_of: Mapping[int, int | None] | None
) -> list[Track]:
    """One engine track per joint: the donor's playable channels in bit order, or a rest track
    spanning the clip."""
    span = frames(clip)
    span = span if span > 0 else _MIN_SPAN
    out = []
    for joint in range(joints):
        track_index = joint if track_of is None else track_of.get(joint)
        if track_index is None or not 0 <= track_index < len(clip.tracks):
            out.append(rest(span))
            continue
        channels = [
            channel for channel in clip.tracks[track_index].channels if not channel.bit & ~_PLAYABLE
        ]
        out.append(
            Track(
                [
                    Channel(channel.bit, list(channel.keyframes))
                    for channel in sorted(channels, key=_bit)
                ]
            )
        )
    return out


def _bit(channel: Channel) -> int:
    return channel.bit


def _stream(anim: fu.Anim, index: int) -> list[Clip | None]:
    return anim.streams[index] if index < len(anim.streams) else []


def _depth(bone: int, parents: Sequence[int]) -> int:
    depth = 0
    while 0 <= bone < len(parents) and parents[bone] >= 0 and depth < len(parents):
        bone = parents[bone]
        depth += 1
    return depth
