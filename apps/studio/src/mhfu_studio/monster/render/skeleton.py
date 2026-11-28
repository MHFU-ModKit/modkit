# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The bone overlay: joints, bones, the body fork and the leading chain, and joint picking.

Amber is the fork (`mhfu_port.records.body_fork`), green the leading chain above it (where a
location channel may land), red the selection, dim grey a joint the clip does not drive.
"""

from __future__ import annotations

from collections.abc import Iterable

import moderngl
import numpy as np
import numpy.typing as npt
from mhfu_port import records

from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.playback import leading_chain
from mhfu_studio.shell.camera import Mat, OrbitCamera
from mhfu_studio.shell.lines import Lines

COLOR_BONE_ALPHA = 0.90
COLOR_JOINT = (0.62, 0.72, 0.86, 1.00)
COLOR_FORK = (0.98, 0.70, 0.20, 1.00)
COLOR_LEAD = (0.36, 0.82, 0.42, 1.00)
COLOR_SELECTED = (0.95, 0.20, 0.22, 1.00)
COLOR_DRIVEN = (0.55, 0.62, 0.78, 1.00)
COLOR_UNDRIVEN = (0.40, 0.40, 0.44, 0.75)
#: past this fraction outside the image a projected joint is off screen
MARGIN = 0.1


def undriven_geometry(scene: Scene) -> dict[int, int]:
    """`{joint: vertices}` for joints that carry geometry no clip drives: it stays at bind
    (the native Tigrex's 150 vertices on 46/47, a second root chain no stream covers)."""
    if not scene.clips:
        return {}
    ever = {joint for clip in scene.clips for joint in clip.driven}
    return {
        joint: count for joint, count in sorted(vertex_counts(scene).items()) if joint not in ever
    }


def vertex_counts(scene: Scene) -> dict[int, int]:
    """Vertices each joint dominates."""
    joints, counts = np.unique(scene.merged.dominant(), return_counts=True)
    return {
        int(joint): int(count) for joint, count in zip(joints, counts, strict=True) if joint >= 0
    }


def project(
    camera: OrbitCamera, points: npt.ArrayLike, size: tuple[int, int]
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.bool_]]:
    """`(n, 2)` pixels (row 0 at the top) and whether each is in front and near the image."""
    projected = camera.project(points, size)
    width, height = size
    ok = (
        (projected[:, 2] < 2.0)
        & (projected[:, 0] >= -MARGIN * width)
        & (projected[:, 0] <= (1 + MARGIN) * width)
    )
    ok &= (projected[:, 1] >= -MARGIN * height) & (projected[:, 1] <= (1 + MARGIN) * height)
    return projected[:, :2], ok


def nearest(
    camera: OrbitCamera,
    points: npt.ArrayLike,
    size: tuple[int, int],
    x: float,
    y: float,
    radius: float,
) -> int | None:
    """The index of the point nearest pixel `(x, y)`, or None past `radius`; points behind the
    camera never win."""
    pts = np.asarray(points, np.float64).reshape(-1, 3)
    if not len(pts):
        return None
    screen_points, ok = project(camera, pts, size)
    distance = np.hypot(screen_points[:, 0] - x, screen_points[:, 1] - y)
    distance[~ok] = np.inf
    nearest = int(np.argmin(distance))
    return nearest if distance[nearest] <= radius else None


class SkeletonOverlay:
    """Joints as points, bones as segments; a bone takes its child's colour."""

    def __init__(self, ctx: moderngl.Context, scene: Scene) -> None:
        self.parents = np.asarray(scene.rig.parents, np.int32)
        self.fork = records.body_fork(self.parents.tolist())
        self.lead = leading_chain(self.parents)
        self.selected: int | None = None
        #: joints the playing clip drives; the rest draw dimmed. None: all alike
        self.driven: tuple[int, ...] | None = None
        self.joint_size = 6.0
        self._bones = Lines(ctx)
        self._joints = Lines(ctx, ctx.POINTS)
        joint_count = len(self.parents)
        self._pairs = np.array(
            [
                (int(parent), joint)
                for joint, parent in enumerate(self.parents)
                if 0 <= parent < joint_count
            ],
            np.int32,
        ).reshape(-1, 2)
        self._positions = scene.rig.bind_joints.copy()
        self._rebuild()

    @property
    def positions(self) -> npt.NDArray[np.float64]:
        return self._positions

    def set_positions(self, joints: npt.ArrayLike) -> None:
        self._positions = np.asarray(joints, np.float64).reshape(-1, 3)
        self._rebuild()

    def set_selected(self, joint: int | None) -> None:
        if joint != self.selected:
            self.selected = joint
            self._rebuild()

    def set_driven(self, driven: Iterable[int] | None) -> None:
        driven_joints = None if driven is None else tuple(sorted(driven))
        if driven_joints != self.driven:
            self.driven = driven_joints
            self._rebuild()

    def joint_colors(self) -> npt.NDArray[np.float32]:
        joint_count = len(self._positions)
        col = np.tile(np.array(COLOR_JOINT, "f4"), (joint_count, 1))
        if self.driven is not None:
            col[:] = COLOR_UNDRIVEN
            driven_joints = [joint for joint in self.driven if 0 <= joint < joint_count]
            col[driven_joints] = COLOR_DRIVEN
        col[[joint for joint in self.lead if 0 <= joint < joint_count]] = COLOR_LEAD
        if 0 <= self.fork < joint_count:
            col[self.fork] = COLOR_FORK
        if self.selected is not None and 0 <= self.selected < joint_count:
            col[self.selected] = COLOR_SELECTED
        return col

    def _rebuild(self) -> None:
        colors = self.joint_colors()
        if len(self._pairs):
            seg = self._positions[self._pairs.reshape(-1)]
            cols = np.repeat(colors[self._pairs[:, 1]], 2, axis=0) * 0.85
            cols[:, 3] = COLOR_BONE_ALPHA
            self._bones.set(seg, cols)
        self._joints.set(self._positions, colors)

    def render(self, mvp: Mat, *, alpha: float = 1.0) -> None:
        self._bones.alpha = self._joints.alpha = alpha
        self._joints.point_size = self.joint_size
        self._bones.render(mvp)
        self._joints.render(mvp)

    def pick(
        self, camera: OrbitCamera, size: tuple[int, int], x: float, y: float, radius: float = 14.0
    ) -> int | None:
        """The joint nearest pixel `(x, y)`, row 0 at the top."""
        return nearest(camera, self._positions, size, x, y, radius)

    def release(self) -> None:
        self._bones.release()
        self._joints.release()

    def __repr__(self) -> str:
        return (
            f"<SkeletonOverlay {len(self._positions)} joints, fork={self.fork}, "
            f"lead={list(self.lead)}, selected={self.selected}>"
        )
