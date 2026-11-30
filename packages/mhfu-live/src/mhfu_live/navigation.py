# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Walking the player closed-loop. The stick is camera-relative, so every heading is re-solved
from live memory each tick:

    world_move_angle = view_yaw - stick_angle       stick_angle = atan2(sx, sy), 0 = up
    view_yaw = atan2(look.x - eye.x, look.z - eye.z)

Angles are the game's atan2(dx, dz): 0 = +z, 90 degrees = +x. The camera is fixed in the village
and indoors and turns in a quest (the D-pad, or the game when scenery blocks the shot).

Each read and stick send stops the emulated CPU briefly, and a sustained high rate wedges
PPSSPP's debugger while the game runs on, so the loops re-read the camera every few ticks and
re-send the stick only when it moves.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from mhfu import addresses
from mhfu.views import View, vec3

from mhfu_live import dialog
from mhfu_live.session import Session

__all__ = [
    "Camera",
    "DETOUR_DISTANCE",
    "GroundPoint",
    "Pose",
    "Stick",
    "Walk",
    "climb",
    "creep_to",
    "distance",
    "face",
    "pose",
    "push",
    "stick_for",
    "wait_for_room",
    "walk_path",
    "walk_to",
    "where",
    "world_angle",
]

GroundPoint = tuple[float, float]

PROGRESS = 4.0  # units of closing distance that count as progress
DETOUR = math.radians(70.0)  # off the direct line, to clear a corner after a stall
DETOUR_DISTANCE = 100.0  # how far a detour goes, so a fast-forwarded game goes no further
DETOUR_SECONDS = 0.7  # the most a detour lasts, where the hunter is wedged and cannot go far
CAMERA_EVERY = 4  # walk ticks between camera reads
STICK_EPS = 0.05  # stick change worth re-sending
WALK = 0.7  # stick magnitude of a walk (about 70 units/s); 0.5 and less do not move the hunter


class Camera(View):
    """The view the stick is relative to."""

    eye = vec3(addresses.CAM_VIEW_EYE)
    look = vec3(addresses.CAM_LOOK_AT)

    @property
    def yaw(self) -> float:
        (eye_x, _, eye_z), (look_x, _, look_z) = self.eye, self.look
        return math.atan2(look_x - eye_x, look_z - eye_z)


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    z: float
    yaw: float  # radians, the way the player faces

    @property
    def ground_point(self) -> GroundPoint:
        return self.x, self.z


@dataclass(frozen=True)
class Walk:
    """How a walk ended: `reason` is "arrived", "blocked" or "timeout"."""

    reached: bool
    position: GroundPoint
    remaining: float
    elapsed: float
    reason: str
    detours: int = 0


def where(session: Session) -> GroundPoint:
    x, _, z = session.game.player.translation
    return x, z


def pose(session: Session) -> Pose:
    player = session.game.player
    x, y, z = player.translation
    return Pose(x, y, z, player.facing)


def world_angle(start: GroundPoint, end: GroundPoint) -> float:
    return math.atan2(end[0] - start[0], end[1] - start[1])


def stick_for(angle: float, view_yaw: float, magnitude: float = 1.0) -> tuple[float, float]:
    """The stick that walks along world `angle` under a camera at `view_yaw`."""
    delta = view_yaw - angle
    return magnitude * math.sin(delta), magnitude * math.cos(delta)


def distance(first: GroundPoint, second: GroundPoint) -> float:
    return math.hypot(second[0] - first[0], second[1] - first[1])


class Stick:
    """The left stick; `set` sends only a vector that moved, `release` centres it."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.sent: tuple[float, float] | None = None

    def set(self, x: float, y: float) -> None:
        if self.sent is None or max(abs(x - self.sent[0]), abs(y - self.sent[1])) > STICK_EPS:
            self.session.client.analog(x, y)
            self.sent = x, y

    def toward(self, angle: float, view_yaw: float, magnitude: float = 1.0) -> None:
        self.set(*stick_for(angle, view_yaw, magnitude))

    def release(self) -> None:
        self.session.client.analog(0.0, 0.0)
        self.sent = 0.0, 0.0


def walk_to(
    session: Session,
    x: float,
    z: float,
    *,
    tolerance: float = 60.0,
    timeout: float = 40.0,
    tick: float = 0.12,
    slow_radius: float = 220.0,
    patience: int = 14,
    max_detours: int = 4,
    release: bool = True,
    until: Callable[[], object] | None = None,
) -> Walk:
    """Walk to world (x, z), re-solving the heading every `tick`; `until` ends it early.

    Progress is closing distance, since the player slides along fences and still gets closer.
    After `patience` ticks without it the walk strafes off the line, alternating sides, and
    gives up as "blocked" after `max_detours`. It is no pathfinder: give `walk_path` waypoints
    round real corners. The player is about 100 units wide, so a `tolerance` under 40
    oscillates; inside `slow_radius` the hunter walks instead of running so the walk does not
    overshoot.
    """
    target = (x, z)
    start = session.now()
    here = where(session)
    best = distance(here, target)
    stalled = detours = 0
    side = 1
    camera = Camera(session.mem)
    yaw, age = camera.yaw, 0
    stick = Stick(session)

    def end(reached: bool, reason: str) -> Walk:
        return Walk(reached, here, distance(here, target), session.now() - start, reason, detours)

    try:
        while session.now() < start + timeout:
            here = where(session)
            age += 1
            if age >= CAMERA_EVERY:
                yaw, age = camera.yaw, 0
            remaining = distance(here, target)
            if remaining <= tolerance:
                return end(True, "arrived")
            if until is not None and until():
                return end(True, "until")
            if remaining < best - PROGRESS:
                best, stalled = remaining, 0
            else:
                stalled += 1
            if stalled >= patience:
                if detours >= max_detours:
                    return end(False, "blocked")
                detours += 1
                side = -side
                stick.toward(world_angle(here, target) + side * DETOUR, yaw)
                detour(session, here, tick)
                best, stalled = distance(where(session), target), 0
                yaw, age = camera.yaw, 0
                continue
            magnitude = 1.0 if remaining >= slow_radius else WALK
            stick.toward(world_angle(here, target), yaw, magnitude)
            session.sleep(tick)
        here = where(session)
        return end(False, "timeout")
    finally:
        if release:
            stick.release()


def detour(session: Session, origin: GroundPoint, tick: float) -> None:
    """Hold the stick as set until the hunter is DETOUR_DISTANCE from `origin`, at most
    DETOUR_SECONDS: a distance, not a time, so fast-forward does not stretch it."""
    end = session.now() + DETOUR_SECONDS
    while session.now() < end:
        session.sleep(tick)
        if distance(where(session), origin) >= DETOUR_DISTANCE:
            return


def walk_path(
    session: Session,
    points: Iterable[GroundPoint],
    *,
    tolerance: float = 60.0,
    timeout: float = 40.0,
    until: Callable[[], object] | None = None,
    patience: int = 14,
    max_detours: int = 4,
) -> Walk:
    """Walk waypoints in order, stopping at the first that is not reached or once `until`."""
    points = list(points)
    if not points:
        raise ValueError("no waypoints")
    for index, (x, z) in enumerate(points):
        last = index == len(points) - 1
        walk = walk_to(
            session,
            x,
            z,
            tolerance=tolerance,
            timeout=timeout,
            release=last,
            until=until,
            patience=patience,
            max_detours=max_detours,
        )
        if not walk.reached or walk.reason == "until":
            if not last:
                Stick(session).release()
            break
    return walk


def face(
    session: Session,
    x: float,
    z: float,
    tolerance_deg: float = 25.0,
    timeout: float = 6.0,
    tick: float = 0.1,
) -> bool:
    """Turn the player toward world (x, z). There is no turn in place, so this walks slowly."""
    stick = Stick(session)
    camera = Camera(session.mem)
    deadline = session.now() + timeout
    try:
        while session.now() < deadline:
            current_pose = pose(session)
            want = world_angle(current_pose.ground_point, (x, z))
            error = (want - current_pose.yaw + math.pi) % (2 * math.pi) - math.pi
            if abs(math.degrees(error)) <= tolerance_deg:
                return True
            stick.toward(want, camera.yaw, 0.45)
            session.sleep(tick)
        return False
    finally:
        stick.release()


def creep_to(
    session: Session,
    x: float,
    z: float,
    until: Callable[[Session], bool] | None = None,
    seconds: float = 10.0,
    magnitude: float = 0.55,
    tick: float = 0.2,
    wedge_after: float = 2.0,
    wedge_eps: float = 6.0,
) -> bool:
    """Push toward (x, z) at walking pace until `until(s)`; True if it came true.

    For trigger zones (doors, item boxes, counters): they fire from a box the player can stand
    in 100 units from the point aimed at, wedged against furniture where `walk_to` reports
    "blocked". The default `until` is any prompt showing. A creep that has not moved
    `wedge_eps` in `wedge_after` seconds is pressed against something solid and stops.
    """
    done = until or dialog.prompt_showing
    stick = Stick(session)
    camera = Camera(session.mem)
    yaw, age = camera.yaw, 0
    end = session.now() + seconds
    last, moved = where(session), session.now()
    try:
        while session.now() < end:
            if done(session):
                return True
            here = where(session)
            if distance(here, last) > wedge_eps:
                last, moved = here, session.now()
            elif session.now() - moved > wedge_after:
                break
            age += 1
            if age >= CAMERA_EVERY:
                yaw, age = camera.yaw, 0
            stick.toward(world_angle(here, (x, z)), yaw, magnitude)
            session.sleep(tick)
    finally:
        stick.release()
    return done(session)


def push(
    session: Session,
    heading_deg: float,
    seconds: float,
    magnitude: float = 1.0,
    tick: float = 0.2,
    until: Callable[[Session], bool] | None = None,
) -> Pose:
    """Hold the stick along a world heading, as toward a gate whose position is unknown.

    Stops early once `until(s)` holds (say, the section changed).
    """
    angle = math.radians(heading_deg)
    stick = Stick(session)
    camera = Camera(session.mem)
    end = session.now() + seconds
    try:
        while session.now() < end:
            stick.toward(angle, camera.yaw, magnitude)
            session.sleep(tick)
            if until is not None and until(session):
                break
    finally:
        stick.release()
    return pose(session)


def climb(
    session: Session,
    heading_deg: float,
    hold: float = 5.0,
    square_up: float = 1.2,
    tick: float = 0.3,
    lift: float = 40.0,
    onto: float = 150.0,
) -> tuple[Pose, Pose]:
    """Climb the ledge ahead; returns the poses before and after.

    A ledge and a wall both stop a walk. Shoving into the face squares the player up to it,
    circle grabs, and holding the direction climbs. The heading must be perpendicular to the
    face. A climb shows in Y, a step up with the footprint barely moving. The shove ends
    `onto` units out where there is no face, the hold once the player is `lift` higher and
    `onto` units on: distances, so a fast-forwarded game does not run on past the ledge.
    """
    angle = math.radians(heading_deg)
    stick = Stick(session)
    camera = Camera(session.mem)
    start = pose(session)

    def steer() -> None:
        stick.toward(angle, camera.yaw)

    try:
        _hold(
            session,
            square_up,
            tick,
            steer,
            lambda pose: distance(pose.ground_point, start.ground_point) >= onto,
        )
        stick.release()
        before = pose(session)
        session.press("circle", 4)
        session.sleep(0.6)
        _hold(
            session,
            hold,
            tick,
            steer,
            lambda pose: (
                pose.y - before.y >= lift
                and distance(pose.ground_point, before.ground_point) >= onto
            ),
        )
    finally:
        stick.release()
    session.sleep(0.6)
    return before, pose(session)


def _hold(
    session: Session,
    seconds: float,
    tick: float,
    steer: Callable[[], None],
    enough: Callable[[Pose], bool],
) -> None:
    """Steer every tick for `seconds`, or until `enough(pose)`."""
    end = session.now() + seconds
    while session.now() < end:
        steer()
        session.sleep(tick)
        if enough(pose(session)):
            return


def wait_for_room(
    session: Session, there: Callable[[], bool], inside: bool, timeout: float
) -> bool:
    """Wait for a load to put the player in (or out of) a room; it can read right mid-load."""

    def settled() -> bool:
        return there() == inside

    try:
        session.wait(
            lambda: settled() and session.holds(settled, 0.6, poll=0.3),
            timeout,
            "the room",
            poll=0.4,
        )
    except TimeoutError:
        return False
    return True
