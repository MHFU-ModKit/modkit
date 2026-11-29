# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

import numpy as np
import pytest
from mhfu_studio.shell.camera import OrbitCamera
from mhfu_studio.shell.input import Button, Pointer
from mhfu_studio.shell.manipulator import (
    ARM_PX,
    MIN_SCALE,
    VIEW_RING,
    Handle,
    Manipulation,
    Manipulator,
    Operation,
    along,
    angle,
    axes,
    hit,
    ray_plane,
    rotation,
    snapped,
    world_per_px,
)
from mhfu_studio.shell.overlay import Ink, Recorder
from mhfu_studio.shell.workspace import Gesture

SIZE = (800, 600)
CAM = OrbitCamera()  # three-quarter view from distance 10


def arm(position: Sequence[float] = (0.0, 0.0, 0.0), cam: OrbitCamera = CAM) -> float:
    return ARM_PX * world_per_px(cam, np.asarray(position, dtype=np.float64), SIZE[1])


ARM = arm()
X, Y, Z = np.eye(3)
I4 = np.eye(4)


def to_pixel(point: Sequence[float], cam: OrbitCamera = CAM) -> tuple[float, float]:
    x, y, _ = cam.project(np.asarray(point, dtype=np.float64), SIZE)[0]
    return float(x), float(y)


def pointer_event(
    kind: str, screen_point: tuple[float, float], button: Button = Button.NONE
) -> Pointer:
    held = Button.LEFT if kind in ("press", "move") and button != Button.NONE else Button.NONE
    return Pointer(kind, screen_point[0], screen_point[1], SIZE, button=button, buttons=held)


def pose(
    position: Sequence[float] = (0.0, 0.0, 0.0), linear: np.ndarray | None = None
) -> np.ndarray:
    matrix = np.eye(4)
    matrix[:3, 3] = position
    if linear is not None:
        matrix[:3, :3] = linear
    return matrix


def drag(
    manipulator: Manipulator,
    operation: Operation,
    start_point: tuple[float, float],
    end_point: tuple[float, float],
    matrix: np.ndarray = I4,
    cam: OrbitCamera = CAM,
    rec: Recorder | None = None,
    **kwargs: object,
) -> list[Manipulation]:
    """Press at `start_point`, move to `end_point` (painting into `rec`), release."""
    out = [
        manipulator.pointer(
            pointer_event("press", start_point, Button.LEFT), cam, matrix, operation, **kwargs
        )
    ]
    out.append(
        manipulator.pointer(
            pointer_event("move", end_point, Button.LEFT), cam, out[-1].matrix, operation, **kwargs
        )
    )
    if rec is not None:
        manipulator.paint(rec, cam, SIZE, out[-1].matrix, operation)
    out.append(
        manipulator.pointer(
            pointer_event("release", end_point, Button.LEFT),
            cam,
            out[-1].matrix,
            operation,
            **kwargs,
        )
    )
    return out


# ---- math ---- #


def test_along() -> None:
    assert along(np.zeros(3), X, np.array([5.0, 10.0, 0.0]), -Y) == pytest.approx(5.0)
    assert along(np.zeros(3), X, Y, X) is None


def test_ray_plane() -> None:
    assert np.allclose(ray_plane(np.array([1.0, 5.0, 2.0]), -Y, np.zeros(3), Y), [1, 0, 2])
    assert ray_plane(Y, X, np.zeros(3), Y) is None
    assert ray_plane(Y, Y, np.zeros(3), Y) is None


def test_angle() -> None:
    assert angle(X, Y, Z) == pytest.approx(90.0)
    assert angle(Y, X, Z) == pytest.approx(-90.0)
    assert snapped(37.0, 15.0) == 30.0 and snapped(38.0, 15.0) == 45.0
    assert snapped(37.0, None) == 37.0


def test_axes_drop_scale() -> None:
    turn = rotation(Y, 30.0)
    assert np.allclose(axes(pose(linear=turn @ np.diag([2.0, 3.0, 4.0])), True), turn.T)
    assert np.array_equal(axes(pose(linear=turn), False), np.eye(3))


# ---- hit-testing ---- #


@pytest.mark.parametrize(
    ("operation", "position", "want"),
    [
        ("translate", 0.7 * ARM * X, Handle("axis", 0)),
        ("translate", 0.7 * ARM * Y, Handle("axis", 1)),
        ("translate", 0.7 * ARM * Z, Handle("axis", 2)),
        ("translate", 0.375 * ARM * (Y + Z), Handle("plane", 0)),
        ("translate", 0.375 * ARM * (Z + X), Handle("plane", 1)),
        ("translate", 0.375 * ARM * (X + Y), Handle("plane", 2)),
        ("translate", np.zeros(3), Handle("view")),
        ("rotate", ARM * np.array([0.0, 0.6, 0.8]), Handle("axis", 0)),
        ("rotate", ARM * np.array([0.8, 0.0, 0.6]), Handle("axis", 1)),
        ("rotate", ARM * np.array([0.6, 0.8, 0.0]), Handle("axis", 2)),
        ("scale", 0.7 * ARM * X, Handle("axis", 0)),
        ("scale", ARM * Z, Handle("axis", 2)),
        ("scale", np.zeros(3), Handle("view")),
    ],
)
def test_hit(operation: Operation, position: np.ndarray, want: Handle) -> None:
    assert hit(CAM, SIZE, I4, operation, *to_pixel(position)) == want


def test_hit_view_ring() -> None:
    centre_x, centre_y = to_pixel((0.0, 0.0, 0.0))
    assert hit(CAM, SIZE, I4, "rotate", centre_x + VIEW_RING * ARM_PX, centre_y) == Handle("view")


@pytest.mark.parametrize("operation", ["translate", "rotate", "scale"])
def test_miss(operation: Operation) -> None:
    assert hit(CAM, SIZE, I4, operation, 5.0, 5.0) is None


def test_press_off_handles() -> None:
    manipulator = Manipulator()
    got = manipulator.pointer(pointer_event("press", (5.0, 5.0), Button.LEFT), CAM, I4, "translate")
    assert got.consumed == Gesture.NONE and not got.using and not got.over and not manipulator.hot


def test_behind_camera() -> None:
    matrix = pose(CAM.eye - CAM.forward * 5.0)
    manipulator = Manipulator()
    for x in range(0, SIZE[0], 40):
        for y in range(0, SIZE[1], 40):
            assert hit(CAM, SIZE, matrix, "translate", x, y) is None
    rec = Recorder()
    manipulator.paint(rec, CAM, SIZE, matrix, "rotate")
    assert rec.calls == []


# ---- drags ---- #


def test_drag_x_snaps() -> None:
    manipulator, rec = Manipulator(), Recorder()
    start_point, end_point = to_pixel(0.5 * ARM * X), to_pixel((0.5 * ARM + 2.3) * X)
    press, move, release = drag(manipulator, "translate", start_point, end_point, rec=rec, snap=0.5)
    assert rec.texts() == ["X +2.5"]
    assert press.using and press.consumed == Gesture.ALL and np.array_equal(press.matrix, I4)
    assert move.using and move.consumed == Gesture.ALL
    assert release.done and not release.using
    assert np.allclose(release.matrix, pose((2.5, 0.0, 0.0)), atol=1e-9)
    assert not manipulator.pointer(
        pointer_event("move", (5.0, 5.0)), CAM, release.matrix, "translate"
    ).using


def test_plane_keeps_third() -> None:
    start = pose((0.0, 0.5, 0.0))
    grab_point = start[:3, 3] + 0.375 * arm(start[:3, 3]) * (Z + X)
    *_, got = drag(
        Manipulator(),
        "translate",
        to_pixel(grab_point),
        to_pixel(grab_point + [3.0, 0.0, -2.0]),
        start,
    )
    assert got.matrix[1, 3] == 0.5
    assert np.allclose(got.matrix[[0, 2], 3], [3.0, -2.0], atol=1e-6)


def test_view_plane_move() -> None:
    right = CAM.view[0, :3]
    *_, got = drag(Manipulator(), "translate", to_pixel((0.0, 0.0, 0.0)), to_pixel(right))
    assert np.allclose(got.matrix[:3, 3], right, atol=1e-6)


def test_rotate_snaps_to_90() -> None:
    pivot = np.array([0.4, 0.5, -0.3])
    start = pose(pivot)
    angles = np.radians([53.13, 53.13 + 88.0])
    ring = [arm(pivot) * np.array([np.cos(theta), np.sin(theta), 0.0]) for theta in angles]
    rec = Recorder()
    start_point, end_point = to_pixel(pivot + ring[0]), to_pixel(pivot + ring[1])
    *_, got = drag(Manipulator(), "rotate", start_point, end_point, start, rec=rec, snap=15.0)
    assert rec.texts() == ["Z +90.0\N{DEGREE SIGN}"]
    assert np.allclose(got.matrix[:3, :3], [[0, -1, 0], [1, 0, 0], [0, 0, 1]], atol=1e-12)
    assert np.allclose(got.matrix[:3, 3], pivot)


def test_rotate_past_half_turn() -> None:
    manipulator, rec = Manipulator(), Recorder()
    angles = np.radians(53.13 + np.arange(0.0, 271.0, 30.0))
    pts = [to_pixel(ARM * np.array([np.cos(theta), np.sin(theta), 0.0])) for theta in angles]
    manipulator.pointer(pointer_event("press", pts[0], Button.LEFT), CAM, I4, "rotate")
    for point in pts[1:]:
        got = manipulator.pointer(pointer_event("move", point, Button.LEFT), CAM, I4, "rotate")
    manipulator.paint(rec, CAM, SIZE, got.matrix, "rotate")
    assert rec.texts() == ["Z +270.0\N{DEGREE SIGN}"]


def test_rotate_edge_on() -> None:
    cam = OrbitCamera(yaw=0.0, pitch=0.0)
    centre_x, centre_y = to_pixel((0.0, 0.0, 0.0), cam)
    grab_point = to_pixel(0.5 * arm(cam=cam) * X, cam)
    assert hit(cam, SIZE, I4, "rotate", *grab_point) == Handle("axis", 1)
    *_, got = drag(
        Manipulator(),
        "rotate",
        grab_point,
        (centre_x, centre_y - (grab_point[0] - centre_x)),
        cam=cam,
        snap=15.0,
    )
    assert np.allclose(got.matrix[:3, :3], rotation(Y, 90.0))


def test_scale_axis() -> None:
    rec = Recorder()
    *_, got = drag(
        Manipulator(),
        "scale",
        to_pixel(0.5 * ARM * X),
        to_pixel(0.81 * ARM * X),
        rec=rec,
        snap=0.25,
    )
    assert rec.texts() == ["X \N{MULTIPLICATION SIGN}1.50"]
    assert np.allclose(got.matrix, pose(linear=np.diag([1.5, 1.0, 1.0])))


def boxes(rec: Recorder) -> dict[Ink, np.ndarray]:
    """Each scale arm's box centre by its ink."""
    return {call[4]: (np.add(call[1], call[2])) / 2 for call in rec.calls if call[0] == "rect"}


def test_scale_handle_follows() -> None:
    rec = Recorder()
    drag(Manipulator(), "scale", to_pixel(ARM * X), to_pixel(1.5 * ARM * X), rec=rec)
    got = boxes(rec)
    assert np.allclose(got[Ink.HOT], to_pixel(1.5 * ARM * X), atol=1e-6)
    assert np.allclose(got[Ink.AXIS_Y], to_pixel(ARM * Y), atol=1e-6)


def test_uniform_scale() -> None:
    start, rec = pose((1.0, 0.0, 0.0)), Recorder()
    centre = to_pixel(start[:3, 3])
    *_, got = drag(
        Manipulator(), "scale", centre, (centre[0] + ARM_PX, centre[1] + 30.0), start, rec=rec
    )
    assert np.allclose(got.matrix, pose((1.0, 0.0, 0.0), 2.0 * np.eye(3)))
    arm_length = arm(start[:3, 3])
    assert np.allclose(
        boxes(rec)[Ink.AXIS_Z], to_pixel(start[:3, 3] + 2.0 * arm_length * Z), atol=1e-6
    )
    *_, got = drag(
        Manipulator(), "scale", centre, (centre[0] - 0.4 * ARM_PX, centre[1]), start, snap=0.25
    )
    assert np.allclose(got.matrix[:3, :3], 0.5 * np.eye(3))
    *_, got = drag(Manipulator(), "scale", centre, (centre[0] - 2 * ARM_PX, centre[1]), start)
    assert np.allclose(got.matrix[:3, :3], MIN_SCALE * np.eye(3))


def test_local_axes() -> None:
    start = pose(linear=rotation(Y, 90.0))
    local_x = rotation(Y, 90.0) @ X
    assert np.allclose(local_x, -Z)
    start_point, end_point = to_pixel(0.5 * ARM * local_x), to_pixel((0.5 * ARM + 1.0) * local_x)
    *_, got = drag(Manipulator(), "translate", start_point, end_point, start, local=True)
    assert np.allclose(got.matrix[:3, 3], -Z, atol=1e-6)
    start_point, end_point = to_pixel(0.5 * ARM * X), to_pixel((0.5 * ARM + 1.0) * X)
    *_, got = drag(Manipulator(), "translate", start_point, end_point, start)
    assert np.allclose(got.matrix[:3, 3], X, atol=1e-6)


def test_cancel() -> None:
    manipulator = Manipulator()
    start = pose((1.0, 2.0, 3.0))
    grab_point = to_pixel(start[:3, 3] + 0.5 * arm(start[:3, 3]) * X)
    manipulator.pointer(pointer_event("press", grab_point, Button.LEFT), CAM, start, "translate")
    manipulator.pointer(
        pointer_event("move", (grab_point[0] + 40, grab_point[1]), Button.LEFT),
        CAM,
        start,
        "translate",
    )
    back = manipulator.cancel()
    assert back is not None and np.array_equal(back, start) and manipulator.cancel() is None
    got = manipulator.pointer(
        pointer_event("release", (grab_point[0] + 40, grab_point[1]), Button.LEFT),
        CAM,
        start,
        "translate",
    )
    assert not got.done and not got.using and got.consumed == Gesture.NONE


# ---- paint ---- #


@pytest.mark.parametrize(
    ("operation", "kinds"),
    [
        ("translate", {"line": 3, "polygon": 6, "circle": 1}),
        ("rotate", {"polyline": 6, "circle": 1}),
        ("scale", {"line": 3, "rect": 4}),
    ],
)
def test_paint_shapes(operation: Operation, kinds: dict[str, int]) -> None:
    rec = Recorder()
    Manipulator().paint(rec, CAM, SIZE, I4, operation)
    assert Counter(rec.kinds()) == kinds
    assert not any(Ink.HOT in call for call in rec.calls)


@pytest.mark.parametrize(
    ("operation", "position", "hot"),
    [("translate", 0.7 * ARM * X, 2), ("rotate", ARM * np.array([0.6, 0.8, 0.0]), 2)],
)
def test_paint_hot(operation: Operation, position: np.ndarray, hot: int) -> None:
    manipulator = Manipulator()
    assert (
        manipulator.pointer(pointer_event("move", to_pixel(position)), CAM, I4, operation).over
        and manipulator.hot
    )
    rec = Recorder()
    manipulator.paint(rec, CAM, SIZE, I4, operation)
    assert sum(Ink.HOT in call for call in rec.calls) == hot
