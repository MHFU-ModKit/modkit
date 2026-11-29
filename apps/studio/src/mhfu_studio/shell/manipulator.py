# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The transform gizmo without a toolkit: handles laid out, hit, dragged and painted in numpy.

A pose goes in and the pose after the drag comes out; `new @ inv(start)` is a transform about
the pivot (the pose's translation). Handles keep a constant size on screen, in view points,
except a scale drag's arms, which grow with the factor so the grabbed one stays under the pointer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from mhfu_studio.shell.camera import Mat, OrbitCamera, Vec
from mhfu_studio.shell.input import Button, Pointer
from mhfu_studio.shell.overlay import Ink, Overlay
from mhfu_studio.shell.workspace import Gesture

Operation = Literal["translate", "rotate", "scale"]
Part = Literal["axis", "plane", "view"]
Ray = tuple[Vec, Vec]

#: an arm's length on screen
ARM_PX = 90.0
#: how far from a handle a press still takes it
GRAB_PX = 8.0
#: an axis shorter than this on screen points at the camera and is left out
MIN_ARM_PX = 12.0
#: the centre handle's radius (translate) or half side (scale)
CENTER_PX = 6.0
#: the view ring's radius, in arms
VIEW_RING = 1.2
#: a plane square's near and far edge, in arms
PLANE = (0.25, 0.5)
#: a plane seen closer to edge-on than this (|cos| of normal and view) is left out
PLANE_MIN = 0.2
#: a ring seen closer to edge-on than this rotates by the screen angle instead
EDGE_ON = 0.15
MIN_SCALE = 1e-3
WIDTH = 2.5
#: the far half of a ring
BACK_WIDTH = 1.0
#: a back half nearer than this to the pointer loses to a front half
BACK_PENALTY = 3.0
HEAD = (12.0, 5.0)
BOX_PX = 4.5
SEGMENTS = 32
INKS = (Ink.AXIS_X, Ink.AXIS_Y, Ink.AXIS_Z)


@dataclass(frozen=True)
class Manipulation:
    """One pointer event's outcome; commit `matrix` when `done`."""

    matrix: Mat
    using: bool
    over: bool
    done: bool = False
    consumed: Gesture = Gesture.NONE


@dataclass(frozen=True)
class Handle:
    """What can be grabbed; a plane is named by its normal, `view` faces the camera."""

    part: Part
    axis: int | None = None

    @property
    def ink(self) -> Ink:
        return Ink.AXIS_VIEW if self.axis is None else INKS[self.axis]

    @property
    def label(self) -> str:
        if self.axis is None:
            return ""
        return "XYZ"[self.axis] if self.part == "axis" else "YZ XZ XY".split()[self.axis]


# ---- math ---------------------------------------------------------------------------------- #


def world_per_px(camera: OrbitCamera, position: Vec, height: int) -> float:
    """World length of one point at `position`'s depth; 0 when `position` is behind the eye."""
    depth = float(np.dot(position - camera.eye, camera.forward))
    if depth <= 0.0:
        return 0.0
    return 2.0 * depth * math.tan(math.radians(camera.fov) * 0.5) / max(height, 1)


def along(pivot: Vec, axis: Vec, origin: Vec, direction: Vec) -> float | None:
    """How far along the unit `axis` from `pivot` the ray passes closest; None when parallel."""
    offset = pivot - origin
    axis_dot = float(axis @ direction)
    denom = 1.0 - axis_dot * axis_dot
    if denom < 1e-9:
        return None
    return (axis_dot * float(direction @ offset) - float(axis @ offset)) / denom


def ray_plane(origin: Vec, direction: Vec, point: Vec, normal: Vec) -> Vec | None:
    """Where the ray meets the plane; None when parallel or behind the origin."""
    den = float(direction @ normal)
    if abs(den) < 1e-9:
        return None
    distance = float((point - origin) @ normal) / den
    if distance < 0.0:
        return None
    out: Vec = origin + direction * distance
    return out


def angle(from_vector: Vec, to_vector: Vec, normal: Vec) -> float:
    """Signed degrees from `from_vector` to `to_vector` about the unit `normal` (right-handed)."""
    return math.degrees(
        math.atan2(float(np.cross(from_vector, to_vector) @ normal), float(from_vector @ to_vector))
    )


def snapped(value: float, step: float | None) -> float:
    """`value` at the nearest multiple of `step`; unchanged without one."""
    return round(value / step) * step if step else value


def rotation(axis: Vec, degrees: float) -> Mat:
    """The 3x3 turning `degrees` about the unit `axis`."""
    x, y, z = axis
    cross_matrix = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    angle = math.radians(degrees)
    out: Mat = (
        np.eye(3)
        + math.sin(angle) * cross_matrix
        + (1.0 - math.cos(angle)) * (cross_matrix @ cross_matrix)
    )
    return out


def about(pivot: Vec, linear: Mat) -> Mat:
    """The 4x4 applying the 3x3 `linear` about `pivot`."""
    matrix = np.eye(4)
    matrix[:3, :3] = linear
    matrix[:3, 3] = pivot - linear @ pivot
    return matrix


def axes(matrix: Mat, local: bool) -> Mat:
    """The gizmo's unit axes as rows: the world's, or the pose's own without its scale."""
    if not local:
        return np.eye(3)
    basis, upper = np.linalg.qr(np.asarray(matrix, dtype=np.float64)[:3, :3])
    diagonal = np.diag(upper)
    if (np.abs(diagonal) < 1e-12).any():
        return np.eye(3)
    out: Mat = (basis * np.sign(diagonal)).T
    return out


# ---- screen shapes -------------------------------------------------------------------------- #


def _point(vector: Vec) -> tuple[float, float]:
    return float(vector[0]), float(vector[1])


def _pts(vectors: Mat) -> list[tuple[float, float]]:
    return [_point(vector) for vector in vectors]


def _poly_dist(point: Vec, pts: Mat, closed: bool) -> float:
    starts = pts if closed else pts[:-1]
    deltas = (np.roll(pts, -1, axis=0) if closed else pts[1:]) - starts
    lengths_squared = (deltas * deltas).sum(1)
    fractions = np.clip(
        ((point - starts) * deltas).sum(1) / np.where(lengths_squared == 0.0, 1.0, lengths_squared),
        0.0,
        1.0,
    )
    return float(np.sqrt(((starts + deltas * fractions[:, None] - point) ** 2).sum(1)).min())


def _inside(point: Vec, pts: Mat) -> bool:
    deltas = np.roll(pts, -1, axis=0) - pts
    cross = deltas[:, 0] * (point[1] - pts[:, 1]) - deltas[:, 1] * (point[0] - pts[:, 0])
    return bool((cross >= 0.0).all() or (cross <= 0.0).all())


@dataclass(frozen=True, eq=False)
class _Shape:
    handle: Handle

    def dist(self, point: Vec) -> float:
        raise NotImplementedError

    def under(self, overlay: Overlay, ink: Ink) -> None:
        """Drawn below every shape's `draw`."""

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        raise NotImplementedError


@dataclass(frozen=True, eq=False)
class _Arm(_Shape):
    """An arrow (translate) or a stick with a box end (scale)."""

    start: Vec
    end: Vec
    box: bool

    def dist(self, point: Vec) -> float:
        return _poly_dist(point, np.array([self.start, self.end]), closed=False)

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        if self.box:
            overlay.line(_point(self.start), _point(self.end), ink, WIDTH)
            overlay.rect(_point(self.end - BOX_PX), _point(self.end + BOX_PX), fill=ink)
            return
        unit = (self.end - self.start) / max(float(np.linalg.norm(self.end - self.start)), 1e-9)
        normal = np.array([-unit[1], unit[0]])
        base = self.end - unit * HEAD[0]
        overlay.line(_point(self.start), _point(base), ink, WIDTH)
        overlay.polygon(
            _pts(np.array([self.end, base + normal * HEAD[1], base - normal * HEAD[1]])), ink
        )


@dataclass(frozen=True, eq=False)
class _Quad(_Shape):
    pts: Mat

    def dist(self, point: Vec) -> float:
        return 0.0 if _inside(point, self.pts) else _poly_dist(point, self.pts, closed=True)

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        overlay.polygon(_pts(self.pts), ink)


@dataclass(frozen=True, eq=False)
class _Center(_Shape):
    """A circle (translate) or a box (scale) on the pivot."""

    center: Vec
    box: bool

    def dist(self, point: Vec) -> float:
        delta = np.abs(point - self.center)
        return max(0.0, float(delta.max() if self.box else np.linalg.norm(delta)) - CENTER_PX)

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        if self.box:
            overlay.rect(_point(self.center - CENTER_PX), _point(self.center + CENTER_PX), fill=ink)
        else:
            overlay.circle(_point(self.center), CENTER_PX, color=ink, width=WIDTH)


@dataclass(frozen=True, eq=False)
class _Ring(_Shape):
    """A rotation ring: its near half drawn full, its far half under everything."""

    front: Mat
    back: Mat
    back_width: float

    def dist(self, point: Vec) -> float:
        back = _poly_dist(point, self.back, closed=False) + BACK_PENALTY
        return min(_poly_dist(point, self.front, closed=False), back)

    def under(self, overlay: Overlay, ink: Ink) -> None:
        overlay.polyline(_pts(self.back), ink, self.back_width)

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        overlay.polyline(_pts(self.front), ink, WIDTH)


@dataclass(frozen=True, eq=False)
class _Circle(_Shape):
    """The view ring, a circle on screen."""

    center: Vec
    radius: float

    def dist(self, point: Vec) -> float:
        return abs(float(np.linalg.norm(point - self.center)) - self.radius)

    def draw(self, overlay: Overlay, ink: Ink) -> None:
        overlay.circle(_point(self.center), self.radius, color=ink, width=WIDTH)


@dataclass(frozen=True, eq=False)
class _Layout:
    pivot: Vec
    center: Vec
    axes: Mat
    #: in pick order: on a tie the earlier wins
    shapes: tuple[_Shape, ...]

    def hit(self, x: float, y: float) -> Handle | None:
        point = np.array([x, y])
        best = min(
            ((shape.dist(point), index) for index, shape in enumerate(self.shapes)),
            default=(math.inf, -1),
        )
        return self.shapes[best[1]].handle if best[0] <= GRAB_PX else None


def _layout(
    camera: OrbitCamera,
    size: tuple[int, int],
    matrix: Mat,
    operation: Operation,
    local: bool,
    grow: Vec | None = None,
) -> _Layout | None:
    """`grow`: each axis arm's length in arms (a scale drag's factors)."""
    matrix_array = np.asarray(matrix, dtype=np.float64)
    pivot = matrix_array[:3, 3].copy()
    wpp = world_per_px(camera, pivot, size[1])
    if wpp <= 0.0:
        return None
    arm = ARM_PX * wpp
    basis = axes(matrix_array, local or operation == "scale")
    eye = camera.eye - pivot
    eye /= max(float(np.linalg.norm(eye)), 1e-12)

    def screen(points: Mat) -> Mat:
        out: Mat = camera.project(points, size)[:, :2]
        return out

    center = screen(pivot[None])[0]
    shapes: list[_Shape] = []
    if operation == "rotate":
        for axis in range(3):
            first_axis, second_axis = basis[(axis + 1) % 3], basis[(axis + 2) % 3]
            phi = math.atan2(float(second_axis @ eye), float(first_axis @ eye))
            facing = math.hypot(float(first_axis @ eye), float(second_axis @ eye))
            half = []
            for start_angle in (phi - math.pi / 2, phi + math.pi / 2):
                angles = np.linspace(start_angle, start_angle + math.pi, SEGMENTS + 1)[:, None]
                half.append(
                    screen(
                        pivot + arm * (np.cos(angles) * first_axis + np.sin(angles) * second_axis)
                    )
                )
            # the far half thins out as the ring turns from face-on
            back = BACK_WIDTH + (WIDTH - BACK_WIDTH) * max(0.0, 1.0 - facing / 0.25)
            shapes.append(_Ring(Handle("axis", axis), half[0], half[1], back))
        shapes.append(_Circle(Handle("view"), center, VIEW_RING * ARM_PX))
        return _Layout(pivot, center, basis, tuple(shapes))
    shapes.append(_Center(Handle("view"), center, box=operation == "scale"))
    if operation == "translate":
        low, high = PLANE[0] * arm, PLANE[1] * arm
        for plane_axis in range(3):
            if abs(float(basis[plane_axis] @ eye)) < PLANE_MIN:
                continue
            first_axis, second_axis = basis[(plane_axis + 1) % 3], basis[(plane_axis + 2) % 3]
            corners = pivot + np.array(
                [
                    low * first_axis + low * second_axis,
                    high * first_axis + low * second_axis,
                    high * first_axis + high * second_axis,
                ]
            )
            corners = np.vstack([corners, pivot + low * first_axis + high * second_axis])
            shapes.append(_Quad(Handle("plane", plane_axis), screen(corners)))
    tips = camera.project(pivot + basis * arm, size)
    ends = tips if grow is None else camera.project(pivot + basis * (arm * grow)[:, None], size)
    for axis in range(3):
        if float(np.linalg.norm(tips[axis, :2] - center)) < MIN_ARM_PX or ends[axis, 2] > 1.0:
            continue
        end = ends[axis, :2]
        length = max(float(np.linalg.norm(end - center)), 1e-9)
        start = center + (end - center) / length * min(CENTER_PX, 0.5 * length)
        shapes.append(_Arm(Handle("axis", axis), start, end, box=operation == "scale"))
    return _Layout(pivot, center, basis, tuple(shapes))


def hit(
    camera: OrbitCamera,
    size: tuple[int, int],
    matrix: Mat,
    operation: Operation,
    x: float,
    y: float,
    *,
    local: bool = False,
) -> Handle | None:
    """The handle at a point of the view, if any."""
    lay = _layout(camera, size, matrix, operation, local)
    return None if lay is None else lay.hit(x, y)


# ---- drags ---------------------------------------------------------------------------------- #


class _Drag:
    """One drag, press to release; `pose` turns the pointer into the pose after it."""

    def __init__(self, handle: Handle, start: Mat, lay: _Layout) -> None:
        self.handle, self.start, self.pivot, self.axes = handle, start, lay.pivot, lay.axes
        self.last = start

    def pose(self, ray: Ray, pos: tuple[float, float], snap: float | None) -> Mat:
        raise NotImplementedError

    def readout(self) -> str:
        raise NotImplementedError


class _Move(_Drag):
    """Along an axis (closest point to the ray), in a plane or in the view plane."""

    def __init__(self, handle: Handle, start: Mat, lay: _Layout, cam: OrbitCamera, ray: Ray):
        super().__init__(handle, start, lay)
        self.delta = np.zeros(3)
        self.steps = np.zeros(3)
        axis = handle.axis
        if handle.part == "axis":
            assert axis is not None
            self.dirs = self.axes[[axis]]
            self.normal: Vec | None = None
            self.start_distance = along(self.pivot, self.dirs[0], *ray) or 0.0
            return
        if handle.part == "plane":
            assert axis is not None
            self.normal, self.dirs = self.axes[axis], np.delete(self.axes, axis, axis=0)
        else:
            self.normal, self.dirs = cam.forward.copy(), self.axes
        hit0 = ray_plane(*ray, self.pivot, self.normal)
        self.start_point = self.pivot if hit0 is None else hit0

    def pose(self, ray: Ray, pos: tuple[float, float], snap: float | None) -> Mat:
        if self.normal is None:
            distance = along(self.pivot, self.dirs[0], *ray)
            raw = None if distance is None else self.dirs[0] * (distance - self.start_distance)
        else:
            hit_point = ray_plane(*ray, self.pivot, self.normal)
            raw = None if hit_point is None else hit_point - self.start_point
        if raw is not None:
            self.steps = np.array(
                [snapped(float(direction @ raw), snap) for direction in self.dirs]
            )
            self.delta = self.steps @ self.dirs
        matrix = self.start.copy()
        matrix[:3, 3] += self.delta
        self.last = matrix
        return matrix

    def readout(self) -> str:
        if self.normal is None:
            return f"{self.handle.label} {self.steps[0]:+.1f}"
        return f"{self.handle.label} {float(np.linalg.norm(self.delta)):.1f}".strip()


class _Turn(_Drag):
    """About a ring's axis or the view axis, by the hit point's angle around the pivot."""

    def __init__(
        self,
        handle: Handle,
        start: Mat,
        lay: _Layout,
        cam: OrbitCamera,
        ray: Ray,
        pos: tuple[float, float],
    ):
        super().__init__(handle, start, lay)
        axis = handle.axis
        self.normal = -cam.forward if axis is None else self.axes[axis]
        self.center = lay.center
        # a ring seen edge-on gives wild plane hits: turn by the screen angle instead
        self.screen = abs(float(self.normal @ ray[1])) < EDGE_ON
        self.sign = 1.0 if float(self.normal @ (cam.eye - self.pivot)) >= 0.0 else -1.0
        self.prev = self._vec(ray, pos)
        self.total = 0.0
        self.degrees = 0.0

    def _vec(self, ray: Ray, pos: tuple[float, float]) -> Vec | None:
        if self.screen:
            vector = np.array([pos[0] - self.center[0], self.center[1] - pos[1], 0.0])
        else:
            hit = ray_plane(*ray, self.pivot, self.normal)
            if hit is None:
                return None
            vector = hit - self.pivot
        return vector if float(np.linalg.norm(vector)) > 1e-9 else None

    def pose(self, ray: Ray, pos: tuple[float, float], snap: float | None) -> Mat:
        vector = self._vec(ray, pos)
        if vector is not None and self.prev is not None:
            if self.screen:
                self.total += self.sign * angle(self.prev, vector, np.array([0.0, 0.0, 1.0]))
            else:
                self.total += angle(self.prev, vector, self.normal)
        if vector is not None:
            self.prev = vector
        self.degrees = snapped(self.total, snap)
        self.last = about(self.pivot, rotation(self.normal, self.degrees)) @ self.start
        return self.last

    def readout(self) -> str:
        return f"{self.handle.label} {self.degrees:+.1f}\N{DEGREE SIGN}".strip()


class _Grow(_Drag):
    """Along a local axis by the ratio of distances from the pivot, or uniformly by a sideways
    drag: one arm rightwards doubles the size, so a rightward arm's end moves with the pointer."""

    def __init__(
        self, handle: Handle, start: Mat, lay: _Layout, ray: Ray, pos: tuple[float, float]
    ):
        super().__init__(handle, start, lay)
        axis = handle.axis
        self.dir = None if axis is None else self.axes[axis]
        self.start_distance = 0.0 if self.dir is None else along(self.pivot, self.dir, *ray) or 0.0
        self.start_x = pos[0]
        self.raw = 1.0
        self.factor = 1.0

    def pose(self, ray: Ray, pos: tuple[float, float], snap: float | None) -> Mat:
        direction = self.dir
        if direction is None:
            self.raw = 1.0 + (pos[0] - self.start_x) / ARM_PX
        else:
            distance = along(self.pivot, direction, *ray)
            if distance is not None and abs(self.start_distance) > 1e-12:
                self.raw = distance / self.start_distance
        new_factor = self.factor = max(1.0 + snapped(self.raw - 1.0, snap), MIN_SCALE)
        lin = (
            new_factor * np.eye(3)
            if direction is None
            else np.eye(3) + (new_factor - 1.0) * np.outer(direction, direction)
        )
        self.last = about(self.pivot, lin) @ self.start
        return self.last

    @property
    def grow(self) -> Vec:
        """Each axis arm's length in arms."""
        out = np.full(3, self.factor)
        if self.handle.axis is not None:
            out = np.ones(3)
            out[self.handle.axis] = self.factor
        return out

    def readout(self) -> str:
        return f"{self.handle.label} \N{MULTIPLICATION SIGN}{self.factor:.2f}".strip()


# ---- the gizmo ------------------------------------------------------------------------------ #


class Manipulator:
    """One viewport's gizmo: feed it pointer events, paint it after the picture."""

    def __init__(self) -> None:
        self._drag: _Drag | None = None
        self._hover: Handle | None = None

    def _grow(self) -> Vec | None:
        return self._drag.grow if isinstance(self._drag, _Grow) else None

    @property
    def hot(self) -> bool:
        """Hovered or dragging."""
        return self._drag is not None or self._hover is not None

    def cancel(self) -> Mat | None:
        """Abandons a drag; the pose it started from."""
        drag, self._drag = self._drag, None
        return None if drag is None else drag.start.copy()

    def pointer(
        self,
        event: Pointer,
        camera: OrbitCamera,
        matrix: Mat,
        operation: Operation,
        *,
        local: bool = False,
        snap: float | None = None,
    ) -> Manipulation:
        """Hover, press, drag and release; a drag consumes every camera gesture."""
        drag = self._drag
        pose = np.array(matrix if drag is None else drag.last, dtype=np.float64)
        if drag is not None and event.kind in ("move", "release"):
            pose = drag.pose(
                camera.ray(event.x, event.y, event.size), event.pos, snap or None
            ).copy()
        lay = (
            None
            if event.kind == "leave"
            else _layout(camera, event.size, pose, operation, local, self._grow())
        )
        self._hover = None if lay is None else lay.hit(event.x, event.y)
        over = self._hover is not None
        if drag is not None:
            done = event.kind == "release" and event.button == Button.LEFT
            if done:
                self._drag = None
            return Manipulation(pose, not done, over, done, Gesture.ALL)
        if event.kind == "press" and event.button == Button.LEFT and lay is not None and over:
            assert self._hover is not None
            self._drag = _begin(self._hover, operation, pose.copy(), lay, camera, event)
            return Manipulation(pose, True, True, consumed=Gesture.ALL)
        return Manipulation(pose, False, over)

    def paint(
        self,
        overlay: Overlay,
        camera: OrbitCamera,
        size: tuple[int, int],
        matrix: Mat,
        operation: Operation,
        *,
        local: bool = False,
    ) -> None:
        """The handles for `matrix`, the hovered or dragged one hot, and a drag's readout."""
        lay = _layout(camera, size, matrix, operation, local, self._grow())
        if lay is None:
            return
        hot = self._drag.handle if self._drag is not None else self._hover
        inks = [Ink.HOT if shape.handle == hot else shape.handle.ink for shape in lay.shapes]
        for shape, ink in zip(lay.shapes, inks, strict=True):
            shape.under(overlay, ink)
        # pick order is front first, so draw it last
        for shape, ink in reversed(list(zip(lay.shapes, inks, strict=True))):
            shape.draw(overlay, ink)
        if self._drag is not None:
            x, y = lay.center + CENTER_PX + 8.0
            overlay.text((float(x), float(y)), self._drag.readout())


def _begin(
    handle: Handle,
    operation: Operation,
    matrix: Mat,
    lay: _Layout,
    cam: OrbitCamera,
    event: Pointer,
) -> _Drag:
    ray = cam.ray(event.x, event.y, event.size)
    if operation == "translate":
        return _Move(handle, matrix, lay, cam, ray)
    if operation == "rotate":
        return _Turn(handle, matrix, lay, cam, ray, event.pos)
    return _Grow(handle, matrix, lay, ray, event.pos)
