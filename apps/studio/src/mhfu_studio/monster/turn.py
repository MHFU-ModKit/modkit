# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The turn gizmo: a ring on the floor around where the clip starts, an arrow for the facing at
frame 0, one following the facing as the clip plays, and a handle with a number for the facing
at its end. Dragging the handle sets the clip's `turn`, or an own move's fixed steer angle,
in whole degrees (Shift: 15), positive the way YAW grows; one commit on release.

YAW turns the monster about its own position, the world origin of the preview (`playback.yaw_at`),
so the ring sits there whatever the clip's travel.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np

from mhfu_studio.monster.render.playback import end_turn, yaw_at
from mhfu_studio.shell.input import Button, Mod, Pointer
from mhfu_studio.shell.manipulator import GRAB_PX, ray_plane
from mhfu_studio.shell.overlay import Color, Ink, Overlay, Point
from mhfu_studio.shell.workspace import Gesture, Shortcut

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace

TURN_KEY = Shortcut(("T",), "Shows or hides the turn gizmo on the floor")
#: the ring's radius, a share of the monster's bind radius
RING = 0.8
SEGMENTS = 64
SNAP = 15.0
#: the loader's bound on a fixed steer: under one turn either way
MOST = 359.0
WORLD_UP = np.array([0.0, 1.0, 0.0])


@dataclass(frozen=True)
class Target:
    """What the gizmo shows: the end facing in degrees (None: decided in the game), what a drag
    writes (None: nothing), and a line about it."""

    end: float | None
    writes: Literal["clip", "steer"] | None
    text: str


def heading(deg: float) -> np.ndarray:
    """The floor direction a monster faces `deg` degrees turned from +z."""
    radians = math.radians(deg)
    return np.array([math.sin(radians), 0.0, math.cos(radians)])


class TurnGizmo:
    def __init__(self, workspace: MonsterWorkspace) -> None:
        self.workspace = workspace
        self.shown = True
        self.hot = False
        #: the angle under a drag, unwrapped from the press
        self.dragged: float | None = None

    def cancel(self) -> None:
        self.dragged, self.hot = None, False

    def target(self) -> Target | None:
        """None while no clip of a port is on screen."""
        workspace, viewport = self.workspace, self.workspace.viewport
        if not self.shown or viewport is None or viewport.clip is None or viewport.scene is None:
            return None
        manifest = workspace.manifest
        if manifest is None:
            return None
        scene, clip = viewport.scene, viewport.clip
        move_def = workspace.own_move_on_screen()
        steer = None if move_def is None else move_def.steer
        if steer is None or steer.turn == "clip":
            found = workspace.clip_name_on_screen()
            who = f"clip {found}" if found else f"anim {clip.slot}"
            given = found is not None and manifest.clips[found].turn is not None
            how = "set here" if given else "its own body's"
            return Target(end_turn(scene, clip), "clip", f"{who}: turns {how}")
        if steer.turn == "fixed":
            return Target(steer.angle or 0.0, "steer", f"fixed: over {steer.frames} AI frames")
        if steer.turn == "still":
            return Target(0.0, None, "still: no turn")
        if steer.turn == "aim":
            return Target(None, None, "aim: turns exactly the angle to the target by its code turn")
        rate = "the charge's rate" if steer.rate is None else f"{steer.rate} a frame"
        way = "toward" if steer.turn == "hunter" else "away from"
        return Target(None, None, f"turns {way} the target at {rate}")

    # drawing

    def _radius(self) -> float:
        viewport = self.workspace.viewport
        return 0.0 if viewport is None else max(viewport.bind_bounds.radius * RING, 1.0)

    def _screen(self, pts: np.ndarray, size: tuple[int, int]) -> list[Point]:
        viewport = self.workspace.viewport
        assert viewport is not None
        got = viewport.camera.project(pts, size)
        return [(float(x), float(y)) for x, y, _ in got]

    def handle(self, size: tuple[int, int]) -> Point | None:
        target = self.target()
        if target is None or target.end is None:
            return None
        deg = target.end if self.dragged is None else self.dragged
        return self._screen(heading(deg)[None] * self._radius(), size)[0]

    def paint(self, canvas: Overlay) -> None:
        target, viewport = self.target(), self.workspace.viewport
        if target is None or viewport is None or viewport.clip is None or viewport.scene is None:
            return
        radius, size = self._radius(), canvas.size
        ring = self._screen(
            np.array([heading(angle) * radius for angle in np.linspace(0.0, 360.0, SEGMENTS + 1)]),
            size,
        )
        canvas.polyline(ring, Ink.AXIS_VIEW, 1.0, closed=True)
        centre = self._screen(np.zeros((1, 3)), size)[0]
        canvas.text(
            (min(x for x, _ in ring), max(y for _, y in ring) + 6), target.text, Ink.TEXT, 11.0
        )
        self._arrow(canvas, centre, heading(0.0) * radius, Ink.AXIS_Z, 1.5, size)
        steer = None if viewport.actor is None else viewport.actor.steer
        now = math.degrees(
            yaw_at(viewport.scene, viewport.clip, viewport.frame, steer, viewport.playback.speed)
        )
        self._arrow(canvas, centre, heading(now) * radius * 0.8, Ink.TEXT, 2.5, size)
        end = target.end if self.dragged is None else self.dragged
        if end is None:
            return
        arc = np.array(
            [heading(angle) * radius for angle in np.linspace(0.0, end, max(2, int(abs(end)) // 4))]
        )
        ink: Color = Ink.HOT if self.hot or self.dragged is not None else Ink.SELECTION
        canvas.polyline(self._screen(arc, size), ink, 3.0)
        tip_point = self._screen(heading(end)[None] * radius, size)[0]
        canvas.line(centre, tip_point, ink, 1.0)
        canvas.circle(tip_point, 6.0, Ink.SHADOW, ink if target.writes else None, 1.5)
        canvas.text((tip_point[0] + 9, tip_point[1] - 7), f"{end:+.0f}°", Ink.TEXT, 13.0)

    def _arrow(
        self,
        canvas: Overlay,
        centre: Point,
        tip: np.ndarray,
        ink: Color,
        width: float,
        size: tuple[int, int],
    ) -> None:
        base_point, left_wing, right_wing = self._screen(
            np.array([tip, tip * 0.88 + _side(tip, 0.06), tip * 0.88 - _side(tip, 0.06)]), size
        )
        canvas.line(centre, base_point, ink, width)
        canvas.polygon([base_point, left_wing, right_wing], ink)

    # the pointer

    def pointer(self, event: Pointer) -> Gesture | None:
        """The handle's events; None for one it leaves to the rest of the view."""
        if self.dragged is not None:
            if event.kind == "move":
                self._drag(event)
            elif event.kind == "release" and event.button == Button.LEFT:
                self._commit(event)
            elif event.kind == "leave":
                return None
            return Gesture.ALL
        handle = self.handle(event.size)
        over = handle is not None and math.dist(handle, event.pos) <= GRAB_PX + 2.0
        target = self.target()
        if event.kind == "move":
            self.hot = over and target is not None and target.writes is not None
            return None
        if event.kind == "leave":
            self.hot = False
            return None
        if event.kind == "press" and event.button == Button.LEFT and over and target is not None:
            if target.writes is None:
                self.workspace.message = (
                    target.text + ": nothing to drag. Set the move's steer to clip or fixed."
                )
                return Gesture.ALL
            self.dragged = target.end
            if self.workspace.viewport is not None:
                self.workspace.viewport.playback.pause()
            return Gesture.ALL
        return None

    def _drag(self, event: Pointer) -> None:
        viewport = self.workspace.viewport
        if viewport is None or self.dragged is None:
            return
        origin, direction = viewport.camera.ray(event.x, event.y, event.size)
        hit = ray_plane(origin, direction, np.zeros(3), WORLD_UP)
        if hit is None or math.hypot(hit[0], hit[2]) < 1e-6:
            return
        angle = math.degrees(math.atan2(hit[0], hit[2]))
        step = (angle - self.dragged + 180.0) % 360.0 - 180.0
        self.dragged = max(-MOST, min(MOST, self.dragged + step))

    def _commit(self, event: Pointer) -> None:
        got, self.dragged = self.dragged, None
        if got is None:
            return
        snap = SNAP if Mod.SHIFT in event.mods else 1.0
        deg = float(round(got / snap) * snap) + 0.0  # + 0.0: no -0.0
        target = self.target()
        if target is not None and target.end is not None and deg == round(target.end, 6):
            return
        self.workspace.set_turn(deg)


def _side(vector: np.ndarray, scale: float) -> np.ndarray:
    """`vector` turned a quarter about y, scaled by `scale`: an arrowhead's half width."""
    return np.array([vector[2], 0.0, -vector[0]]) * scale
