# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace
from typing import Any

from mhfu_studio.shell.camera import OrbitCamera
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Gesture
from mhfu_studio.ui import theme, view
from mhfu_studio.ui.testing import FakeWorkspace
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QImage, QKeyEvent, QMouseEvent, QPainter, QWheelEvent

T, B, M = QEvent.Type, Qt.MouseButton, Qt.KeyboardModifier


def mouse(kind: QEvent.Type, x: float, y: float, button: B, held: B, mods: M = M.NoModifier) -> Any:
    return QMouseEvent(kind, QPointF(x, y), QPointF(x, y), button, held, mods)


def wheel(delta_y: int, mods: M = M.NoModifier) -> QWheelEvent:
    position, phase = QPointF(1, 2), Qt.ScrollPhase.NoScrollPhase
    return QWheelEvent(
        position, position, QPoint(0, 0), QPoint(0, delta_y), B.NoButton, mods, phase, False
    )


def test_pointer(qapp: object) -> None:
    held, mods = B.LeftButton | B.RightButton, M.ShiftModifier | M.ControlModifier
    event = mouse(T.MouseButtonPress, 5, 6, B.LeftButton, held, mods)
    got = view.pointer("press", event, (100, 50))
    assert got == Pointer(
        "press", 5, 6, (100, 50), Button.LEFT, Button.LEFT | Button.RIGHT, Mod.SHIFT | Mod.CTRL
    )


def test_wheel(qapp: object) -> None:
    got = view.pointer("wheel", wheel(240, M.AltModifier), (10, 10))
    assert (got.kind, got.wheel, got.mods, got.button) == ("wheel", 2.0, Mod.ALT, Button.NONE)


def test_keys(qapp: object) -> None:
    def map_key(code: Qt.Key, mods: M = M.NoModifier) -> Key | None:
        return view.key(QKeyEvent(T.KeyPress, code, mods))

    assert map_key(Qt.Key.Key_Escape) == Key("Escape")
    assert map_key(Qt.Key.Key_Delete) == Key("Delete")
    assert map_key(Qt.Key.Key_F, M.ControlModifier) == Key("F", Mod.CTRL)
    assert map_key(Qt.Key.Key_1) == Key("1")
    assert map_key(Qt.Key.Key_Shift, M.ShiftModifier) is None


def test_press_holds_orbit(qtbot: Any) -> None:
    workspace = FakeWorkspace()
    workspace._viewport = SimpleNamespace(camera=OrbitCamera())  # type: ignore[assignment]
    cam = workspace.viewport.camera
    gl_view = view.GLView(Studio([workspace]))
    qtbot.addWidget(gl_view)
    gl_view.resize(300, 200)

    def drag(button: B, delta_x: float) -> None:
        gl_view.mousePressEvent(mouse(T.MouseButtonPress, 50, 50, button, button))
        gl_view.mouseMoveEvent(mouse(T.MouseMove, 50 + delta_x, 50, B.NoButton, button))
        gl_view.mouseReleaseEvent(mouse(T.MouseButtonRelease, 50 + delta_x, 50, button, B.NoButton))

    workspace.consume = Gesture.ORBIT
    yaw = cam.yaw
    drag(B.LeftButton, 40)
    assert cam.yaw == yaw
    target = cam.target.copy()
    drag(B.RightButton, 40)
    assert (cam.target != target).any(), "ORBIT consumed, PAN not"
    workspace.consume = Gesture.NONE
    drag(B.LeftButton, 40)
    assert cam.yaw != yaw
    assert [pointer.kind for pointer in workspace.pointers[:3]] == ["press", "move", "release"]


def test_wheel_dollies(qtbot: Any) -> None:
    workspace = FakeWorkspace()
    workspace._viewport = SimpleNamespace(camera=OrbitCamera())  # type: ignore[assignment]
    gl_view = view.GLView(Studio([workspace]))
    qtbot.addWidget(gl_view)
    before = workspace.viewport.camera.distance
    gl_view.wheelEvent(wheel(120))
    assert workspace.viewport.camera.distance != before


def test_keys_reach_workspace(qtbot: Any) -> None:
    workspace = FakeWorkspace()
    studio = Studio([workspace])
    changes: list[int] = []
    studio.listen(lambda: changes.append(1))
    gl_view = view.GLView(studio)
    qtbot.addWidget(gl_view)
    gl_view.keyPressEvent(QKeyEvent(T.KeyPress, Qt.Key.Key_X, M.NoModifier))
    gl_view.keyPressEvent(QKeyEvent(T.KeyPress, Qt.Key.Key_Delete, M.NoModifier))
    assert [key.name for key in workspace.keys] == ["X", "Delete"] and changes == [1]


def test_overlay_paints(qapp: object) -> None:
    img = QImage(80, 40, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    overlay = view.QtOverlay(painter, QFont())
    overlay.rect((2, 2), (20, 20), fill=Ink.SELECTION)
    overlay.circle((30, 10), 4, color=(1.0, 0.0, 0.0, 1.0), width=2)
    overlay.text((40, 2), "Hi", size=14)
    painter.end()
    assert img.pixelColor(10, 10).rgb() == theme.color(Ink.SELECTION).rgb()
    assert any(img.pixelColor(x, y).alpha() for x in range(40, 80) for y in range(0, 20))
