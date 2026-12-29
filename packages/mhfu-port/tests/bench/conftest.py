# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A made-up move: two clips of 40 frames that walk forward, with one hit in the first, and what
it throws."""

from collections.abc import Callable

import numpy as np
import pytest
from mhfu_port.bench.track import Launch, Track

SHAPE = np.array([[0, 0, 0], [0, 40, 300], [90, -60, 20], [-90, -60, 20]], float)
WATCHED = 120
STEP = 2.0
FLIGHT = 20


def spun(points: np.ndarray, degrees: float) -> np.ndarray:
    cos, sin = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return points @ np.array([[cos, 0, -sin], [0, 1, 0], [sin, 0, cos]])


def ball(
    start: int, pose: np.ndarray, turn: float, aim: float, speed: float, radius: float
) -> Launch:
    """Thrown from before the monster, `aim` degrees off where it faces."""
    flown = np.arange(FLIGHT)[:, None] * [0.0, 0.0, speed]
    path = pose[0] * (1, 0, 1) + spun([0.0, 120.0, 200.0] + spun(flown, aim), turn)
    return Launch(start, path, tuple(np.array([[*at, *at, radius]]) for at in path))


def made(
    clips: tuple[tuple[int, int], ...] = ((5, 40), (6, 40)),
    hits: tuple[int, ...] = tuple(range(20, 30)),
    radius: float = 100.0,
    size: float = 1.0,
    side: float = 0.0,
    lift: float = 0.0,
    turn: float = 0.0,
    step: float = STEP,
    halt: int = 0,
    thrown: tuple[tuple[int, float], ...] = (),
    speed: float = 90.0,
    wide: float = 130.0,
) -> Track:
    """`clips` as (clip, frames), the rest of the watch another; the first stands still for `halt`
    frames, in which half of `turn` happens. What depends on the time goes by the clip frame.
    `thrown` is each ball's frame and aim."""
    clip, phase, joints, volumes = [], [], [], []
    before = 0.0
    for number, frames in (*clips, (99, WATCHED - sum(frames for _, frames in clips))):
        still = halt if not clip else 0
        for frame in range(frames):
            at = max(0, frame - still) * step
            share = min(frame / still, 1.0) if still else 1.0
            root = np.array([side, 200.0 + lift, before + 3 * at])
            pose = root + spun(SHAPE * size, turn * (0.5 + 0.5 * share))
            volumes.append(
                np.array([[pose[1][0], 0, pose[1][2]] * 2 + [radius]])
                if len(clip) in hits
                else np.empty((0, 7))
            )
            clip.append(number)
            phase.append(at)
            joints.append(pose)
        before += 3 * phase[-1]
    end = sum(frames for _, frames in clips)
    balls = tuple(ball(at, joints[at], turn, aim, speed, wide) for at, aim in thrown)
    return Track(np.array(clip), np.array(phase), np.array(joints), tuple(volumes), end, balls)


@pytest.fixture
def track() -> Callable[..., Track]:
    return made
