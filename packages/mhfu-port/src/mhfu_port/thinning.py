# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A built animation with fewer keys, the same motion: donors key far denser than the engine needs.

Each rotation and location channel keeps some of its keys, with the slopes between them refitted
(least squares). A constant channel of any kind keeps one key; a clip keeps its length.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from itertools import pairwise

import numpy as np
from mhp_formats import fu
from mhp_formats.anim import Channel, Clip, Keyframe, Track, channel_kind

from .fk import Floats, spline
from .motion import frames, values_at

__all__ = ["TOLERANCE", "thin"]

TOLERANCE = 4
"""Raw units a thinned curve may leave the old one by, at any quarter frame."""
_ROUNDING = 1e-6
"""Many fits miss by TOLERANCE exactly: no machine's last bit may decide them."""
_STEPS = 4
"""Samples a frame: the engine's cursor lands between frames."""
_THINNED = ("rot", "loc")
"""A size's raw unit is a sixteenth of the joint's size, too coarse to give any away."""


def thin(anim: fu.Anim, keep: fu.Anim | None = None) -> fu.Anim:
    """`anim` with each stored clip thinned once, so shared stay shared; the clips that are
    `keep`'s own (a host's) stay as they are."""
    done: dict[int, Clip] = {
        id(clip): clip
        for stream in (keep.streams if keep else [])
        for clip in stream
        if clip is not None
    }
    out: list[list[Clip | None]] = []
    for stream in anim.streams:
        out.append([])
        for clip in stream:
            if clip is not None and id(clip) not in done:
                done[id(clip)] = _clip(clip)
            out[-1].append(None if clip is None else done[id(clip)])
    return fu.Anim(out, anim.tail)


def _clip(clip: Clip) -> Clip:
    out = Clip(
        [
            Track([Channel(one.bit, _channel(one.bit, one.keyframes)) for one in track.channels])
            for track in clip.tracks
        ],
        clip.loop,
        clip.loop_start,
    )
    end = frames(clip)
    if frames(out) < end:  # only constants reached the end: one has to go on doing so
        track_index, index, keys = next(
            (track_index, index, channel.keyframes)
            for track_index, track in enumerate(clip.tracks)
            for index, channel in enumerate(track.channels)
            if channel.keyframes and channel.keyframes[-1].frame == end
        )
        out.tracks[track_index].channels[index].keyframes = [keys[0], keys[-1]]
    return out


def _channel(bit: int, keys: Sequence[Keyframe]) -> list[Keyframe]:
    """`keys` thinned; left alone where their frames do not rise."""
    if len(keys) < 2 or any(after.frame <= before.frame for before, after in pairwise(keys)):
        return list(keys)
    if all(
        after.value == before.value and not before.ease_out and not after.ease_in
        for before, after in pairwise(keys)
    ):
        return [keys[0]]
    named = channel_kind(bit)
    if named is None or named[0] not in _THINNED:
        return list(keys)
    return _fewer(keys)


def _fewer(keys: Sequence[Keyframe]) -> list[Keyframe]:
    """From each kept key, on to the furthest one a refitted segment reaches."""
    times = np.arange((keys[-1].frame - keys[0].frame) * _STEPS + 1) / _STEPS
    wanted = values_at(keys, keys[0].frame + times)
    out = [keys[0]]
    start = 0
    while start < len(keys) - 1:
        reach, slopes = start + 1, (keys[start].ease_out, keys[start + 1].ease_in)
        beyond, step = len(keys), 1  # the nearest key found out of reach
        while beyond - reach > 1:
            probe = reach + min(step, (beyond - reach) // 2)
            first = (keys[start].frame - keys[0].frame) * _STEPS
            last = (keys[probe].frame - keys[0].frame) * _STEPS
            fitted = _fit(keys[start], keys[probe], wanted[first : last + 1])
            if fitted is None:
                beyond = probe
            else:
                reach, slopes, step = probe, fitted, 2 * step
        out[-1] = out[-1]._replace(ease_out=slopes[0])
        out.append(keys[reach]._replace(ease_in=slopes[1]))
        start = reach
    return out


def _fit(left: Keyframe, right: Keyframe, wanted: Floats) -> tuple[int, int] | None:
    """The slopes out of `left` and into `right` that follow `wanted`, the old curve between
    them; None where they leave it by more than TOLERANCE."""
    basis, solve = _basis(right.frame - left.frame)
    ends, slopes = basis[:, :2], basis[:, 2:]
    rest = wanted - ends @ (left.value, right.value)
    fitted = np.clip(np.round(solve @ rest), -0x8000, 0x7FFF)
    if np.abs(slopes @ fitted - rest).max() > TOLERANCE + _ROUNDING:
        return None
    return int(fitted[0]), int(fitted[1])


@lru_cache(maxsize=1024)
def _basis(span: int) -> tuple[Floats, Floats]:
    """For a segment `span` frames long, at its quarter frames: what one unit of each end value
    and of each end slope adds (four columns), and the least-squares solver for the two slopes."""
    times = np.arange(span * _STEPS + 1) / _STEPS
    units = [
        spline(times, 0, start_value, start_slope, span, end_value, end_slope)
        for start_value, end_value, start_slope, end_slope in np.eye(4)
    ]
    basis: Floats = np.stack(units, axis=1)
    solve: Floats = np.asarray(np.linalg.pinv(basis[:, 2:]), dtype=np.float64)
    return basis, solve
