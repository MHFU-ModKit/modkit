# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How far one track is from another: the port's move against the donor's.

Both play the same clips, so a frame is compared with the frame that shows the same clip at the
same clip frame, whatever the time: a delay counts once, as time, and not again in every pose.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import NamedTuple

import numpy as np

from ..manifest import Measure
from ..volumes import Floats, reach
from .rules import MEASURES, Limit
from .track import Launch, Track

__all__ = ["Gap", "compare"]

BLEND = 8
"""Frames a move still blends out of the pose before it, which is not the move's."""
TOUCH = 0.3
"""Clip frames a pose may lie before a clip's first or past its last and still be it."""
CLOSE = 1e-3
"""Clip frames two cursors may differ by and be the same."""


class Gap(NamedTuple):
    """The most two tracks differ by one measure."""

    measure: Measure
    value: float
    clip: int | None = None
    """The donor clip it is largest in."""


class Stretch(NamedTuple):
    """The frames from `start` to before `end` that play one clip, once or in a loop."""

    clip: int
    start: int
    end: int


class Match(NamedTuple):
    """Frame `frame` of the donor's track shows what the port's shows `share` of the way from
    frame `low` to the next."""

    frame: int
    low: int
    share: float


class Window(NamedTuple):
    """The frames from `start` to before `end` in which something hits, by the donor's clock."""

    start: float
    end: float
    frames: tuple[int, ...]
    """The same by the track's own."""
    open: bool
    """It was still hitting when the watch ended."""


@dataclass
class Piece:
    """One clip both play."""

    donor: Stretch
    port: Stretch
    matches: list[Match]
    poses: list[float] = field(default_factory=list)
    paths: list[float] = field(default_factory=list)
    heights: list[float] = field(default_factory=list)
    turns: list[float] = field(default_factory=list)


def compare(donor: Track, port: Track, limits: dict[str, Limit]) -> tuple[Gap, ...]:
    """The largest gap per measure, in the order of `MEASURES`. `limits` says how far apart two
    hits may be and still be the same one."""
    played, answers = _stretches(donor), _stretches(port)
    pieces: list[Piece] = []
    missing: list[int] = []
    after = 0
    for stretch in played:
        found = next(
            (index for index in range(after, len(answers)) if answers[index].clip == stretch.clip),
            None,
        )
        if found is None:
            missing.append(stretch.clip)
            continue
        after = found + 1
        pieces.append(_piece(donor, port, stretch, answers[found]))
    known = {stretch.clip for stretch in played}
    extra = [stretch.clip for stretch in answers if stretch.clip not in known]
    gaps = {
        "missing_clip": Gap("missing_clip", len(missing), missing[0] if missing else None),
        "extra_clip": Gap("extra_clip", len(extra), extra[0] if extra else None),
        "pose": _worst("pose", pieces, lambda piece: float(np.median(piece.poses))),
        "path": _worst("path", pieces, lambda piece: max(piece.paths)),
        "height": _worst("height", pieces, lambda piece: max(piece.heights)),
        "turn": _worst("turn", pieces, lambda piece: max(piece.turns)),
        "time": _time(donor, port, pieces),
    }
    clock = _clock(port, pieces)
    gaps |= {
        gap.measure: gap
        for gap in (
            *_hits(donor, port, pieces, clock, limits["hit_time"]),
            *_launches(donor, port, pieces, clock, limits["launch_time"]),
        )
    }
    return tuple(gaps[measure] for measure in MEASURES)


def _worst(measure: Measure, pieces: list[Piece], value: Callable[[Piece], float]) -> Gap:
    """The largest `value` among the pieces with a frame compared."""
    found = [(value(piece), piece.donor.clip) for piece in pieces if piece.poses]
    return Gap(measure, *max(found, key=lambda one: one[0], default=(0.0, None)))


def _stretches(track: Track) -> list[Stretch]:
    clips = track.clip[: track.end]
    cuts = [0, *(np.flatnonzero(np.diff(clips)) + 1), len(clips)]
    return [Stretch(int(clips[low]), int(low), int(high)) for low, high in pairwise(cuts)]


def _held(phase: Floats, start: int, end: int) -> int:
    """The last frame before `end` that still shows the clip frame of `start`."""
    while start + 1 < end and abs(phase[start + 1] - phase[start]) <= CLOSE:
        start += 1
    return start


def _shown(phase: Floats, wanted: float, start: int, end: int) -> tuple[int, float] | None:
    """The first place from `start` to before `end` that shows clip frame `wanted`."""
    for low in range(start, end - 1):
        before, behind = phase[low], phase[low + 1]
        if abs(before - wanted) <= CLOSE:
            return low, 0.0
        if before < wanted < behind - CLOSE:
            return low, float((wanted - before) / (behind - before))
    if abs(phase[end - 1] - wanted) <= CLOSE:
        return end - 1, 0.0
    return (start, 0.0) if abs(phase[start] - wanted) <= TOUCH else None


def _matches(donor: Track, port: Track, left: Stretch, right: Stretch) -> list[Match]:
    """Where the port shows each of the donor's clip frames, going forward through a loop. Where
    a clip stands still, as it does while a move blends in, the frames go by their share of the
    halt: the monster may turn or travel by then."""
    out: list[Match] = []
    frame, at = left.start, right.start
    while frame < left.end:
        last = _held(donor.phase, frame, left.end)
        found = _shown(port.phase, donor.phase[frame], at, right.end)
        if found is not None:
            at, share = found
            until = at if share else _held(port.phase, at, right.end)
            for one in range(frame, last + 1):
                through = (one - frame) / (last - frame) if last > frame else 1.0
                place = at + share + through * (until - at)
                out.append(Match(one, int(place), place - int(place)))
            at = until
        frame = last + 1
    return out


def _between(values: Floats, match: Match) -> Floats:
    if not match.share:
        return np.asarray(values[match.low], float)
    low, high = values[match.low], values[match.low + 1]
    return np.asarray(low * (1 - match.share) + high * match.share, float)


def _spun(points: Floats, angle: float) -> Floats:
    """`points` turned about y the way a yaw grows."""
    cos, sin = np.cos(angle), np.sin(angle)
    return np.asarray(points @ np.array([[cos, 0, -sin], [0, 1, 0], [sin, 0, cos]]), float)


def _angle(left: Floats, right: Floats) -> float:
    """The turn about y that lays `right` on `left` best, both from their roots."""
    cross = (right[:, 2] * left[:, 0] - right[:, 0] * left[:, 2]).sum()
    return float(np.arctan2(cross, (left[:, 0] * right[:, 0] + left[:, 2] * right[:, 2]).sum()))


def _piece(donor: Track, port: Track, left: Stretch, right: Stretch) -> Piece:
    piece = Piece(left, right, _matches(donor, port, left, right))
    for match in piece.matches:
        if match.frame < BLEND:
            continue
        ours, theirs = donor.joints[match.frame], _between(port.joints, match)
        angle = _angle(ours - ours[0], theirs - theirs[0])
        rest = ours - ours[0] - _spun(theirs - theirs[0], angle)
        off = ours[0] - theirs[0]
        piece.poses.append(float(np.linalg.norm(rest, axis=1).mean()))
        piece.paths.append(float(np.hypot(off[0], off[2])))
        piece.heights.append(abs(float(off[1])))
        piece.turns.append(abs(float(np.degrees(angle))))
    return piece


def _time(donor: Track, port: Track, pieces: list[Piece]) -> Gap:
    """A clip still playing when the watch ended is only known to be at least that long."""
    found: list[tuple[float, int | None]] = [(0.0, None)]
    for piece in pieces:
        longer = (piece.donor.end - piece.donor.start) - (piece.port.end - piece.port.start)
        shorter = piece.port if longer > 0 else piece.donor
        if shorter.end < len(port if longer > 0 else donor):
            found.append((float(abs(longer)), piece.donor.clip))
    return Gap("time", *max(found, key=lambda one: one[0]))


# hits


def _clock(port: Track, pieces: list[Piece]) -> Floats:
    """The donor's frame each of the port's stands for; NaN in a clip the donor does not play."""
    clock = np.full(port.end, np.nan)
    for piece in pieces:
        if not piece.matches:
            continue
        frames = np.arange(piece.port.start, piece.port.end, dtype=float)
        at = np.array([match.low + match.share for match in piece.matches])
        shown = np.array([match.frame for match in piece.matches], float)
        times = np.interp(frames, at, shown)
        times += np.minimum(frames - at[0], 0) + np.maximum(frames - at[-1], 0)
        clock[piece.port.start : piece.port.end] = times
    return clock


def _windows(track: Track, clock: Floats, hole: float) -> list[Window]:
    """When `track` hits; a pause of up to `hole` frames does not split a window."""
    hot = np.flatnonzero([len(volumes) > 0 for volumes in track.hits[: track.end]])
    out: list[Window] = []
    for run in np.split(hot, np.flatnonzero(np.diff(hot) > hole + 1) + 1):
        if len(run):
            start, end = clock[run[0]], clock[run[-1]] + 1
            length = float(run[-1] - run[0] + 1)
            start = end - length if np.isnan(start) else start
            end = start + length if np.isnan(end) else end
            frames = tuple(range(run[0], run[-1] + 1))
            out.append(Window(float(start), float(end), frames, run[-1] == len(track) - 1))
    return out


def _apart(left: Window, right: Window) -> float:
    """Frames between two windows, 0 when they overlap, NaN when one is outside the donor's
    clock."""
    return float(np.maximum(0, np.maximum(right.start - left.end, left.start - right.end)))


def _near(limit: Limit) -> float:
    """How many frames apart two are no longer the same one."""
    return np.inf if limit.wrong is None else limit.wrong


def _hits(donor: Track, port: Track, pieces: list[Piece], clock: Floats, limit: Limit) -> list[Gap]:
    ours = _windows(donor, np.arange(donor.end, dtype=float), limit.same)
    theirs = _windows(port, clock, limit.same)
    answers: dict[Window, list[Window]] = {
        window: [one for one in theirs if _apart(window, one) == 0] for window in ours
    }
    extra = 0
    for window in theirs:
        closest = min(ours, key=lambda one: _apart(one, window), default=None)
        if closest is None or not _apart(closest, window) < _near(limit):
            extra += 1
        elif window not in answers[closest]:
            answers[closest].append(window)
    late, reaches = [0.0], [0.0]
    for window, found in answers.items():
        if found:
            late.append(_late(window, sorted(found)))
            reaches.append(_reach(donor, port, pieces, window))
    return [
        Gap("missing_hit", sum(not found for found in answers.values())),
        Gap("extra_hit", extra),
        Gap("hit_time", max(late)),
        Gap("hit_reach", max(reaches)),
    ]


def _late(window: Window, found: list[Window]) -> float:
    """How far `found`, in order, start or end off `window`, or pause within it."""
    apart = [abs(found[0].start - window.start)]
    if not (window.open or found[-1].open):
        apart.append(abs(found[-1].end - window.end))
    apart += [after.start - before.end for before, after in pairwise(found)]
    return max(apart)


def _reach(donor: Track, port: Track, pieces: list[Piece], window: Window) -> float:
    """What the volumes come to over the frames of `window` in which both hit; that one starts or
    ends early is a matter of time."""
    ours, theirs = [], []
    for match in (match for piece in pieces for match in piece.matches):
        if match.frame not in window.frames:
            continue
        left, right = donor.hits[match.frame], _volumes(port, match)
        if len(left) and len(right):
            pose, image = donor.joints[match.frame], _between(port.joints, match)
            angle = _angle(pose - pose[0], image - image[0])
            ours.append(_seen(left, pose[0], 0.0))
            theirs.append(_seen(right, image[0], angle))
    return reach(ours, theirs) if ours else 0.0


def _volumes(port: Track, match: Match) -> Floats:
    """The port's volumes at `match`; none unless both its frames hit alike."""
    low = port.hits[match.low]
    if not match.share:
        return low
    high = port.hits[match.low + 1]
    if low.shape != high.shape:
        return low[:0]
    return np.asarray(low * (1 - match.share) + high * match.share, float)


def _seen(volumes: Floats, root: Floats, angle: float) -> Floats:
    """`volumes` from over the monster's `root`, turned by `angle`."""
    under = root * (1, 0, 1)
    start, end = (_spun(volumes[:, low : low + 3] - under, angle) for low in (0, 3))
    return np.hstack([start, end, volumes[:, 6:]])


# launches


def _launches(
    donor: Track, port: Track, pieces: list[Piece], clock: Floats, limit: Limit
) -> list[Gap]:
    """What the monster sends off during the move. Where it goes is seen from the monster as it
    stands when the donor's launches, on both sides."""
    free = list(port.launches)
    missing: list[int] = []
    found: dict[Measure, list[tuple[float, int | None]]] = {
        "launch_time": [(0.0, None)],
        "launch_path": [(0.0, None)],
        "launch_reach": [(0.0, None)],
    }
    matches = [match for piece in pieces for match in piece.matches]
    for launch in donor.launches:
        clip = int(donor.clip[launch.start])
        near = [one for one in free if abs(clock[one.start] - launch.start) < _near(limit)]
        if not near:
            missing.append(clip)
            continue
        moment = min(matches, key=lambda match: abs(match.frame - launch.start))
        pose, image = donor.joints[moment.frame], _between(port.joints, moment)
        angle = _angle(pose - pose[0], image - image[0])
        sent = _sent(launch, pose[0], 0.0)
        paths = [(_sent(one, image[0], angle), one) for one in near]
        seen, answer = min(paths, key=lambda pair: _parted(sent, pair[0]))
        free.remove(answer)
        found["launch_time"].append((abs(float(clock[answer.start]) - launch.start), clip))
        found["launch_path"].append((_parted(sent, seen), clip))
        found["launch_reach"].append((reach(sent.hits, seen.hits), clip))
    extra = [int(port.clip[one.start]) for one in free]
    return [
        Gap("missing_launch", len(missing), missing[0] if missing else None),
        Gap("extra_launch", len(extra), extra[0] if extra else None),
        *(Gap(name, *max(values, key=lambda one: one[0])) for name, values in found.items()),
    ]


def _sent(launch: Launch, root: Floats, angle: float) -> Launch:
    """`launch` from over the monster's `root`, turned by `angle`."""
    path = _spun(launch.path - root * (1, 0, 1), angle)
    hits = tuple(_seen(hit, root, angle) for hit in launch.hits)
    return replace(launch, path=path, hits=hits)


def _parted(left: Launch, right: Launch) -> float:
    """The most two are apart as long after their starts, while both fly."""
    waits, both = max(left.waits, right.waits), min(len(left.path), len(right.path))
    apart = np.linalg.norm(left.path[waits:both] - right.path[waits:both], axis=1)
    return float(apart.max(initial=0.0))
