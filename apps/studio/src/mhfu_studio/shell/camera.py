# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The orbit camera and its 4x4s: numpy only, no GL.

Matrices are `(4, 4)` float64 used as `M @ v` (translation in the last column). World space is
engine space, X across, Y up, +Z forward (a monster's nose), so nothing is converted: yaw 0
looks along -Z at the subject's front. What differs between workspaces (named views, near/far,
zoom limits) is a `Lens`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

Mat = npt.NDArray[np.float64]
Vec = npt.NDArray[np.float64]

WORLD_UP: Vec = np.array([0.0, 1.0, 0.0])

#: name -> (yaw, pitch) in degrees; yaw turns around Y from +Z, pitch lifts the eye.
VIEWS: Mapping[str, tuple[float, float]] = {
    "front": (0.0, 8.0),
    "back": (180.0, 8.0),
    "side": (90.0, 7.0),
    "other_side": (-90.0, 7.0),
    "three": (40.0, 20.0),
    "top": (0.0, 80.0),
}


@dataclass(frozen=True)
class Limit:
    """A distance bound: `max(scale * framed distance, distance * current distance, floor)`."""

    scale: float = 0.0
    distance: float = 0.0
    floor: float = 0.0

    def resolve(self, scale: float, distance: float) -> float:
        return max(self.scale * scale, self.distance * distance, self.floor)


@dataclass(frozen=True)
class Lens:
    """A workspace's camera constants; the defaults suit one object at the origin."""

    views: Mapping[str, tuple[float, float]] = field(default_factory=lambda: dict(VIEWS))
    view: str = "three"
    fov: float = 40.0
    distance: float = 10.0
    #: framing: 1.0 touches the bounding sphere
    margin: float = 1.15
    #: short of the pole, where `look_at`'s up vector is parallel to the view
    max_pitch: float = 89.0
    dolly_rate: float = 1.1
    near: Limit = Limit(scale=1e-3, floor=1e-4)
    far: Limit = Limit(scale=40.0, distance=4.0)
    #: how close a dolly or `fly_to` may come (the distance term is unused)
    closest: Limit = Limit(scale=1e-3)


def look_at(
    eye: Sequence[float] | Vec, target: Sequence[float] | Vec, up_axis: Vec = WORLD_UP
) -> Mat:
    """Right-handed view matrix: `M @ v` takes a world point to eye space."""
    eye_ = np.asarray(eye, dtype=np.float64)
    fwd = np.asarray(target, dtype=np.float64) - eye_
    forward_length = np.linalg.norm(fwd)
    if forward_length < 1e-12:
        raise ValueError("look_at: the eye is at the target")
    fwd /= forward_length
    right = np.cross(fwd, np.asarray(up_axis, dtype=np.float64))
    right_length = np.linalg.norm(right)
    if right_length < 1e-9:  # looking along `up_axis`: any perpendicular will do
        right = np.cross(fwd, np.array([0.0, 0.0, 1.0]))
        right_length = np.linalg.norm(right)
        if right_length < 1e-9:
            right, right_length = np.array([1.0, 0.0, 0.0]), np.float64(1.0)
    right /= right_length
    matrix = np.eye(4)
    matrix[0, :3], matrix[1, :3], matrix[2, :3] = right, np.cross(right, fwd), -fwd
    matrix[:3, 3] = -(matrix[:3, :3] @ eye_)
    return matrix


def perspective(fov_y_deg: float, aspect: float, near: float, far: float) -> Mat:
    """Right-handed projection onto GL's z in [-1, 1]."""
    if aspect <= 0:
        raise ValueError(f"perspective: aspect must be > 0, got {aspect!r}")
    if not 0 < near < far:
        raise ValueError(f"perspective: need 0 < near < far, got {near!r}/{far!r}")
    focal = 1.0 / math.tan(math.radians(fov_y_deg) * 0.5)
    matrix = np.zeros((4, 4))
    matrix[0, 0] = focal / aspect
    matrix[1, 1] = focal
    matrix[2, 2] = (far + near) / (near - far)
    matrix[2, 3] = (2.0 * far * near) / (near - far)
    matrix[3, 2] = -1.0
    return matrix


def gl_bytes(matrix: Mat) -> bytes:
    """A row-major `(4, 4)` as the column-major float32 a GL uniform wants."""
    return np.ascontiguousarray(matrix.T, dtype="f4").tobytes()


@dataclass(frozen=True)
class Bounds:
    """An axis-aligned box; cameras frame its bounding sphere."""

    low: Vec
    high: Vec

    @classmethod
    def from_points(cls, points: npt.ArrayLike) -> Bounds:
        flat_points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        if not len(flat_points):
            return cls(np.zeros(3), np.zeros(3))
        return cls(flat_points.min(axis=0), flat_points.max(axis=0))

    @classmethod
    def union(cls, *parts: Bounds | None) -> Bounds:
        real = [part for part in parts if part is not None]
        if not real:
            return cls(np.zeros(3), np.zeros(3))
        return cls(
            np.min([part.low for part in real], axis=0),
            np.max([part.high for part in real], axis=0),
        )

    @property
    def center(self) -> Vec:
        return (self.low + self.high) * 0.5

    @property
    def size(self) -> Vec:
        return self.high - self.low

    @property
    def radius(self) -> float:
        """Half the diagonal: the bounding sphere."""
        return float(np.linalg.norm(self.size) * 0.5)

    def __repr__(self) -> str:
        return f"<Bounds {np.round(self.low, 1)}..{np.round(self.high, 1)} r={self.radius:.1f}>"


class OrbitCamera:
    """Target, distance, yaw and pitch (degrees); pitch is clamped short of the pole."""

    def __init__(
        self,
        lens: Lens | None = None,
        target: Sequence[float] = (0.0, 0.0, 0.0),
        distance: float | None = None,
        yaw: float | None = None,
        pitch: float | None = None,
    ) -> None:
        self.lens = lens or Lens()
        start = self.lens.views.get(self.lens.view, (0.0, 0.0))
        self.target: Vec = np.asarray(target, dtype=np.float64).copy()
        self.distance = float(self.lens.distance if distance is None else distance)
        self.yaw = float(start[0] if yaw is None else yaw)
        self._pitch = 0.0
        self.pitch = float(start[1] if pitch is None else pitch)
        self.fov = float(self.lens.fov)
        #: the distance `frame` chose: near/far and zoom limits scale with it
        self.scale = self.distance

    @property
    def pitch(self) -> float:
        return self._pitch

    @pitch.setter
    def pitch(self, degrees: float) -> None:
        limit = self.lens.max_pitch
        self._pitch = max(-limit, min(limit, float(degrees)))

    @property
    def direction(self) -> Vec:
        """Unit vector from the target to the eye."""
        y, pitch_radians = math.radians(self.yaw), math.radians(self._pitch)
        cos_pitch = math.cos(pitch_radians)
        return np.array([cos_pitch * math.sin(y), math.sin(pitch_radians), cos_pitch * math.cos(y)])

    @property
    def eye(self) -> Vec:
        return self.target + self.direction * self.distance

    @property
    def forward(self) -> Vec:
        return -self.direction

    @property
    def near(self) -> float:
        return self.lens.near.resolve(self.scale, self.distance)

    @property
    def far(self) -> float:
        return self.lens.far.resolve(self.scale, self.distance)

    def frame(self, bounds: Bounds, margin: float | None = None) -> OrbitCamera:
        """Aims at `bounds` and backs off until its sphere fits the vertical field of view."""
        self.target = bounds.center.copy()
        radius = bounds.radius or 1.0
        used_margin = self.lens.margin if margin is None else margin
        self.distance = radius * used_margin / math.sin(math.radians(self.fov) * 0.5)
        self.scale = self.distance
        return self

    def look(self, name: str) -> OrbitCamera:
        """Snaps to a named view, keeping target and distance."""
        if name not in self.lens.views:
            raise KeyError(f"no view {name!r} (have: {', '.join(sorted(self.lens.views))})")
        self.yaw, self.pitch = self.lens.views[name]
        return self

    def fly_to(self, point: Sequence[float] | Vec, distance: float | None = None) -> OrbitCamera:
        """Re-aims at `point`, keeping the angle; optionally dollies to `distance`."""
        self.target = np.asarray(point, dtype=np.float64).copy()
        if distance is not None:
            self.distance = max(float(distance), self.lens.closest.resolve(self.scale, 0.0))
        return self

    def orbit(self, delta_x: float, delta_y: float, speed: float = 0.4) -> None:
        """Drag pixels to degrees; yaw wraps, pitch clamps."""
        self.yaw = (self.yaw - delta_x * speed) % 360.0
        self.pitch = self._pitch + delta_y * speed

    def pan(self, delta_x: float, delta_y: float, viewport_height: int) -> None:
        """Slides the target in the view plane, a pixel of drag per pixel at the target."""
        if viewport_height <= 0:
            return
        world_per_px = (
            2.0 * self.distance * math.tan(math.radians(self.fov) * 0.5) / viewport_height
        )
        view_matrix = self.view
        self.target += (-delta_x * view_matrix[0, :3] + delta_y * view_matrix[1, :3]) * world_per_px

    def dolly(self, ticks: float) -> None:
        """Wheel ticks to a multiplicative zoom, never closer than the lens allows."""
        closest = self.lens.closest.resolve(self.scale, 0.0)
        self.distance = max(closest, self.distance * (self.lens.dolly_rate**-ticks))

    @property
    def view(self) -> Mat:
        return look_at(self.eye, self.target, WORLD_UP)

    def projection(self, aspect: float) -> Mat:
        return perspective(self.fov, aspect, self.near, self.far)

    def mvp(self, aspect: float, model: Mat | None = None) -> Mat:
        matrix = self.projection(aspect) @ self.view
        return matrix if model is None else matrix @ model

    def ray(self, pixel_x: float, pixel_y: float, size: tuple[int, int]) -> tuple[Vec, Vec]:
        """`(origin, unit direction)` of the world ray through a pixel (row 0 at the top)."""
        width, height = max(int(size[0]), 1), max(int(size[1]), 1)
        ndc_x, ndc_y = 2.0 * pixel_x / width - 1.0, 1.0 - 2.0 * pixel_y / height
        inv = np.linalg.inv(self.mvp(width / float(height)))
        near_clip = inv @ np.array([ndc_x, ndc_y, -1.0, 1.0])
        far_clip = inv @ np.array([ndc_x, ndc_y, 1.0, 1.0])
        near_point, far_point = near_clip[:3] / near_clip[3], far_clip[:3] / far_clip[3]
        ray_direction = far_point - near_point
        return near_point, ray_direction / np.linalg.norm(ray_direction)

    def project(self, points: npt.ArrayLike, size: tuple[int, int]) -> Mat:
        """World points to `(n, 3)`: pixel x, pixel y (row 0 top), clip depth (> 1 behind)."""
        flat_points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        width, height = max(int(size[0]), 1), max(int(size[1]), 1)
        hom = (
            np.concatenate([flat_points, np.ones((len(flat_points), 1))], 1)
            @ self.mvp(width / float(height)).T
        )
        divisor = hom[:, 3:4]
        ok = np.abs(divisor[:, 0]) > 1e-9
        ndc = np.zeros((len(flat_points), 3))
        ndc[ok] = hom[ok, :3] / divisor[ok]
        out = np.empty((len(flat_points), 3))
        out[:, 0] = (ndc[:, 0] + 1.0) * 0.5 * width
        out[:, 1] = (1.0 - ndc[:, 1]) * 0.5 * height
        out[:, 2] = np.where(divisor[:, 0] > 0, ndc[:, 2], 2.0)
        return out

    def __repr__(self) -> str:
        return (
            f"<OrbitCamera target={np.round(self.target, 1)} d={self.distance:.1f} "
            f"yaw={self.yaw:.1f} pitch={self._pitch:.1f} fov={self.fov:.0f}>"
        )
