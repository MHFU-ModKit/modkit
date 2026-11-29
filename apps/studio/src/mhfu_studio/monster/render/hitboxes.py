# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Collision volumes on the live pose: hurtboxes (by part) and attack volumes (by set).

A volume sits at a bone-relative offset, so it rides the bone's whole world matrix, not only
its origin (one that followed the origin would look right at bind and drift as soon as the
bone turned). A volume on a bone the rig lacks draws nowhere and is counted in `orphans`.
Bones 126/127 are the attack node's own space and draw at the actor's origin; 125 is a joiner
with no geometry, like the hurtboxes' 0x7D.
"""

from __future__ import annotations

import colorsys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import moderngl
import numpy as np
import numpy.typing as npt
from mhfu import hitzone
from mhfu.em.intel import AttackSet, HitSphere
from mhfu_port.manifest import NODE_CAPSULE, NODE_SPHERE, Hitbox, Hurtbox

from mhfu_studio.shell.camera import Mat, OrbitCamera
from mhfu_studio.shell.lines import Lines
from mhfu_studio.shell.viewport import depth_write_off

from .skeleton import nearest

Floats = npt.NDArray[np.float64]
Palette = Literal["part", "set"]
RGB = tuple[float, float, float]

#: one per part, the `entity+0x3B8` accumulator (em75's 0 is the head)
PART_COLORS: tuple[RGB, ...] = (
    (0.95, 0.42, 0.75),
    (0.95, 0.35, 0.35),
    (0.98, 0.68, 0.25),
    (0.92, 0.88, 0.30),
    (0.42, 0.82, 0.45),
    (0.30, 0.75, 0.80),
    (0.45, 0.60, 0.95),
    (0.80, 0.50, 0.92),
)
#: an unselected group while something is selected, the rest, and the selection's shell
DIM_ALPHA = 0.05
LIVE_ALPHA = 0.85
FILL_ALPHA = 0.16
RINGS_SEGMENTS = 24
FILL_LAT = 8
FILL_LON = 14


def set_color(group: int) -> RGB:
    """A golden-angle hue per attack set, folded warm: the hurtboxes own blue and green."""
    hue = (0.02 + int(group) * 0.381966) % 1.0
    hue = hue * 0.55 if hue < 0.5 else 0.72 + (hue - 0.5) * 0.56
    return colorsys.hsv_to_rgb(hue % 1.0, 0.72, 0.96)


def group_color(group: int, palette: Palette) -> RGB:
    return set_color(group) if palette == "set" else PART_COLORS[int(group) % len(PART_COLORS)]


def sphere_geometry(centre: npt.ArrayLike, radius: float, segments: int = RINGS_SEGMENTS) -> Floats:
    """Three great circles as line endpoints."""
    centre_point = np.asarray(centre, np.float64).reshape(3)
    angles = np.linspace(0.0, 2.0 * np.pi, segments + 1)
    cos, sin, z = np.cos(angles) * radius, np.sin(angles) * radius, np.zeros(segments + 1)
    rings = (
        np.stack(axes, axis=1) + centre_point
        for axes in ((cos, sin, z), (cos, z, sin), (z, cos, sin))
    )
    return np.concatenate(
        [
            np.stack([ring_points[:-1], ring_points[1:]], axis=1).reshape(-1, 3)
            for ring_points in rings
        ]
    )


def _basis(axis: Floats) -> tuple[Floats, Floats]:
    seed = np.array([1.0, 0.0, 0.0]) if abs(float(axis[1])) > 0.9 else np.array([0.0, 1.0, 0.0])
    basis_u = np.cross(axis, seed)
    basis_u /= np.linalg.norm(basis_u)
    return basis_u, np.cross(axis, basis_u)


def capsule_geometry(
    start: npt.ArrayLike, end: npt.ArrayLike, radius: float, segments: int = RINGS_SEGMENTS
) -> Floats:
    """Both end spheres and four rails along the axis."""
    start_point, end_point = (
        np.asarray(start, np.float64).reshape(3),
        np.asarray(end, np.float64).reshape(3),
    )
    parts = [
        sphere_geometry(start_point, radius, segments),
        sphere_geometry(end_point, radius, segments),
    ]
    length = float(np.linalg.norm(end_point - start_point))
    if length > 1e-9:
        basis_u, basis_v = _basis((end_point - start_point) / length)
        parts += [
            np.stack([start_point + direction * radius, end_point + direction * radius])
            for direction in (basis_u, -basis_u, basis_v, -basis_v)
        ]
    return np.concatenate(parts)


def _grid_tris(pts: Floats) -> Floats:
    """An `(R, C, 3)` lattice as a triangle soup."""
    top_left, bottom_left, bottom_right, top_right = (
        pts[:-1, :-1],
        pts[1:, :-1],
        pts[1:, 1:],
        pts[:-1, 1:],
    )
    return np.stack(
        [top_left, bottom_left, bottom_right, top_left, bottom_right, top_right], axis=2
    ).reshape(-1, 3)


def sphere_surface(
    centre: npt.ArrayLike, radius: float, lat: int = FILL_LAT, lon: int = FILL_LON
) -> Floats:
    theta = np.linspace(0.0, np.pi, 2 * lat + 1)[:, None]
    phi = np.linspace(0.0, 2.0 * np.pi, lon + 1)[None, :]
    sine, cosine = np.sin(theta), np.cos(theta)
    unit = np.stack([sine * np.cos(phi), np.tile(cosine, (1, lon + 1)), sine * np.sin(phi)], axis=2)
    return _grid_tris(unit * radius + np.asarray(centre, np.float64).reshape(1, 1, 3))


def capsule_surface(
    start: npt.ArrayLike,
    end: npt.ArrayLike,
    radius: float,
    lat: int = FILL_LAT,
    lon: int = FILL_LON,
) -> Floats:
    """One sphere lattice whose centre is `end` above the equator and `start` below, the equator
    ring twice: the quads between the two copies are the tube."""
    start_point, end_point = (
        np.asarray(start, np.float64).reshape(3),
        np.asarray(end, np.float64).reshape(3),
    )
    length = float(np.linalg.norm(end_point - start_point))
    if length <= 1e-9:
        return sphere_surface(start_point, radius, lat, lon)
    axis = (end_point - start_point) / length
    basis_u, volume = _basis(axis)
    half = np.linspace(0.0, np.pi / 2.0, lat + 1)
    theta = np.concatenate([half, np.pi - half[::-1]])[:, None]
    phi = np.linspace(0.0, 2.0 * np.pi, lon + 1)[None, :]
    radial = basis_u * np.cos(phi)[..., None] + volume * np.sin(phi)[..., None]
    dirs = axis * np.cos(theta)[..., None] + radial * np.sin(theta)[..., None]
    centre = np.where((np.cos(theta) >= 0.0)[..., None], end_point, start_point)
    return _grid_tris(centre + dirs * radius)


@dataclass(frozen=True)
class Volume:
    """One drawable volume in the rig's own indices; `group` is the part for a hurtbox and
    the set for an attack volume, what it is coloured and filtered by."""

    bone: int
    radius: float
    part: int = 0
    hitzone_row: int = 0
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    far: tuple[float, float, float] | None = None
    label: str = ""
    group: int = 0

    @property
    def is_capsule(self) -> bool:
        return self.far is not None

    @property
    def is_node_space(self) -> bool:
        return self.bone in (NODE_CAPSULE, NODE_SPHERE)

    @property
    def is_marker(self) -> bool:
        return self.bone in hitzone.MARKER_BONES


def _vec(values: Sequence[float] | None) -> tuple[float, float, float] | None:
    return None if values is None else (float(values[0]), float(values[1]), float(values[2]))


def volume(shape: HitSphere | Hurtbox | Hitbox | Volume, group: int | None = None) -> Volume:
    """A host sphere (stamped with `group`, its set, when it is an attack's), a manifest
    hurtbox, or a manifest hitbox (grouped by its set)."""
    if isinstance(shape, Volume):
        return shape
    if isinstance(shape, HitSphere):
        part = shape.part & hitzone.PART_MASK
        end = _vec(shape.far) if shape.is_capsule else None
        volume_group = part if group is None else group
        return Volume(
            shape.bone,
            shape.radius,
            part,
            shape.hitzone_row,
            _vec(shape.offset) or (0, 0, 0),
            end,
            "",
            volume_group,
        )
    start = _vec(shape.offset) or (0.0, 0.0, 0.0)
    end = _vec(shape.far) if shape.is_capsule else None
    if isinstance(shape, Hitbox):
        return Volume(shape.bone, shape.radius, 0, 0, start, end, shape.label, int(shape.set))
    part = (shape.part or 0) & hitzone.PART_MASK
    return Volume(
        shape.bone, shape.radius, part, shape.hitzone_row or 0, start, end, shape.label, part
    )


def volumes(source: Iterable[HitSphere | Hurtbox | Hitbox | Volume]) -> list[Volume]:
    return [volume(sphere) for sphere in source]


def attack_volumes(sets: Iterable[AttackSet]) -> list[Volume]:
    """The host's attack sets as one list, each sphere grouped by its set."""
    return [volume(sphere, host_set.index) for host_set in sets for sphere in host_set.spheres]


def _upload(batch: Lines, pos: list[Floats], col: list[npt.NDArray[np.float32]]) -> None:
    if pos:
        batch.set(np.concatenate(pos), np.concatenate(col))
    else:
        batch.set(np.zeros((0, 3), "f4"), np.zeros((0, 4), "f4"))


class HitboxOverlay:
    """Volumes placed by the pose's world matrices, rebuilt whenever the pose moves; the
    selected group (or one selected volume) gets a translucent shell and the rest dims."""

    def __init__(
        self,
        ctx: moderngl.Context,
        vols: Sequence[Volume],
        bone_count: int,
        palette: Palette = "part",
    ) -> None:
        self.ctx = ctx
        self.volumes = list(vols)
        #: as given: `preview` puts one back from here
        self._given = list(vols)
        self.bone_count = int(bone_count)
        self.palette: Palette = palette
        self.visible: frozenset[int] | None = None
        self.selected_group: int | None = None
        self.selected_volume: int | None = None
        self.orphans = tuple(
            volume
            for volume in self.volumes
            if not 0 <= volume.bone < self.bone_count and not volume.is_marker
        )
        self._lines = Lines(ctx)
        self._fill = Lines(ctx, ctx.TRIANGLES)
        self._world: Floats | None = None
        self._dirty = True

    def set_pose(self, world: npt.ArrayLike) -> None:
        """`(joints, 4, 4)` world matrices, `Pose.world`."""
        self._world = np.asarray(world, np.float64)
        self._dirty = True

    def _key(self, group: int) -> int:
        return int(group) & hitzone.PART_MASK if self.palette == "part" else int(group)

    def set_visible(self, groups: Iterable[int] | None) -> None:
        keys = None if groups is None else frozenset(self._key(group) for group in groups)
        if keys != self.visible:
            self.visible, self._dirty = keys, True

    def set_selected_group(self, group: int | None) -> None:
        key = None if group is None else self._key(group)
        if key != self.selected_group:
            self.selected_group, self._dirty = key, True

    def set_selected_volume(self, index: int | None) -> None:
        """Out of range clears: the list may have just shrunk."""
        valid_index = index if index is not None and 0 <= index < len(self.volumes) else None
        if valid_index != self.selected_volume:
            self.selected_volume, self._dirty = valid_index, True

    def index_of(self, volume: Volume) -> int | None:
        return next((index for index, x in enumerate(self.volumes) if x is volume), None)

    def preview(self, index: int, volume: Volume | None) -> None:
        """Draws `volume` in place of volume `index`, a drag under way; None puts it back."""
        self.volumes[index] = self._given[index] if volume is None else volume
        self._dirty = True

    def drawable(self, volume: Volume) -> bool:
        return 0 <= volume.bone < self.bone_count or volume.is_node_space

    def shows(self, index: int) -> bool:
        """Volume `index` is drawn: on the rig and in a visible group."""
        if not 0 <= index < len(self.volumes):
            return False
        volume = self.volumes[index]
        return self.drawable(volume) and (self.visible is None or volume.group in self.visible)

    def shown(self) -> list[Volume]:
        return [volume for index, volume in enumerate(self.volumes) if self.shows(index)]

    def groups(self) -> list[int]:
        return sorted({volume.group for volume in self.volumes})

    def frame(self, volume: Volume) -> Mat:
        """Its bone's world matrix under the current pose; the identity for the attack's own
        place, which draws at the actor's origin."""
        if volume.is_node_space or self._world is None or not 0 <= volume.bone < len(self._world):
            return np.eye(4)
        out: Mat = self._world[volume.bone]
        return out

    def place(self, volume: Volume) -> tuple[Floats, Floats | None]:
        """Its end points in world space under the current pose."""
        matrix = self.frame(volume)
        rot, translation = matrix[:3, :3], matrix[:3, 3]
        start = rot @ np.asarray(volume.offset, np.float64) + translation
        return start, None if volume.far is None else rot @ np.asarray(
            volume.far, np.float64
        ) + translation

    def world_centres(self) -> Floats:
        """One point per shown volume."""
        out = []
        for volume in self.shown():
            start, end = self.place(volume)
            out.append(start if end is None else (start + end) * 0.5)
        return np.array(out, np.float64).reshape(-1, 3)

    def _rebuild(self) -> None:
        pos: list[Floats] = []
        col: list[npt.NDArray[np.float32]] = []
        fpos: list[Floats] = []
        fcol: list[npt.NDArray[np.float32]] = []
        one = None if self.selected_volume is None else self.volumes[self.selected_volume]
        focusing = one is not None or self.selected_group is not None
        for volume in self.shown():
            start, end = self.place(volume)
            geometry = (
                sphere_geometry(start, volume.radius)
                if end is None
                else capsule_geometry(start, end, volume.radius)
            )
            rgb = group_color(volume.group, self.palette)
            focus = volume is one if one is not None else volume.group == self.selected_group
            alpha = DIM_ALPHA if focusing and not focus else LIVE_ALPHA
            pos.append(geometry)
            col.append(np.tile(np.array((*rgb, alpha), "f4"), (len(geometry), 1)))
            if focus:
                surface = (
                    sphere_surface(start, volume.radius)
                    if end is None
                    else capsule_surface(start, end, volume.radius)
                )
                fpos.append(surface)
                fcol.append(np.tile(np.array((*rgb, FILL_ALPHA), "f4"), (len(surface), 1)))
        _upload(self._lines, pos, col)
        _upload(self._fill, fpos, fcol)
        self._dirty = False

    @property
    def filled(self) -> int:
        """Vertices in the selection's shell, as last built."""
        return self._fill.count

    def render(self, mvp: Mat, *, alpha: float = 1.0) -> None:
        if self._dirty:
            self._rebuild()
        if self._fill.count:  # the shell first, depth writes off, or it hides its own outline
            with depth_write_off(self.ctx):
                self._fill.alpha = alpha
                self._fill.render(mvp)
        self._lines.alpha = alpha
        self._lines.render(mvp)

    def pick(
        self, camera: OrbitCamera, size: tuple[int, int], x: float, y: float, radius: float = 18.0
    ) -> Volume | None:
        """The shown volume whose centre is nearest pixel `(x, y)`, row 0 at the top."""
        nearest_index = nearest(camera, self.world_centres(), size, x, y, radius)
        return None if nearest_index is None else self.shown()[nearest_index]

    def release(self) -> None:
        self._lines.release()
        self._fill.release()

    def __repr__(self) -> str:
        kind = "sets" if self.palette == "set" else "parts"
        return (
            f"<HitboxOverlay {len(self.volumes)} volume(s), {len(self.orphans)} orphan(s), "
            f"{kind} {self.groups()}>"
        )
