# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from mhfu_port.testing import model_pac
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.skeleton import project
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.camera import OrbitCamera
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Gesture, Workspace
from mhfu_studio.ui import theme, view
from mhfu_studio.ui.testing import FakeWorkspace
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QWheelEvent,
)
from PySide6.QtTest import QTest

T, B, M = QEvent.Type, Qt.MouseButton, Qt.KeyboardModifier
#: both views take the same input (`ViewBase`)
VIEWS = pytest.mark.parametrize("kind", [view.GLView, view.HeadlessView])
SIZE = (320, 240)
Headless = Callable[..., view.HeadlessView]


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


@VIEWS
def test_press_holds_orbit(qtbot: Any, kind: type[view.ViewBase]) -> None:
    workspace = FakeWorkspace()
    workspace._viewport = SimpleNamespace(camera=OrbitCamera())  # type: ignore[assignment]
    cam = workspace.viewport.camera
    gl_view = kind(Studio([workspace]))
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


@VIEWS
def test_wheel_dollies(qtbot: Any, kind: type[view.ViewBase]) -> None:
    workspace = FakeWorkspace()
    workspace._viewport = SimpleNamespace(camera=OrbitCamera())  # type: ignore[assignment]
    gl_view = kind(Studio([workspace]))
    qtbot.addWidget(gl_view)
    before = workspace.viewport.camera.distance
    gl_view.wheelEvent(wheel(120))
    assert workspace.viewport.camera.distance != before


@VIEWS
def test_keys_reach_workspace(qtbot: Any, kind: type[view.ViewBase]) -> None:
    workspace = FakeWorkspace()
    studio = Studio([workspace])
    changes: list[int] = []
    studio.listen(lambda: changes.append(1))
    gl_view = kind(studio)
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


# ---- the headless view: GLView's frame where Qt has no GL -------------------------------------- #


@pytest.fixture
def port() -> MonsterWorkspace:
    """The synthetic port, no viewport yet."""
    workspace = MonsterWorkspace()
    workspace.load(Scene.from_bytes(model_pac(), "t"))
    return workspace


@pytest.fixture
def headless(qtbot: Any, gl_context: Any) -> Iterator[Headless]:
    """`headless(workspace)`: a shown headless view over it, released at the end."""
    made: list[view.HeadlessView] = []

    def make(workspace: Workspace) -> view.HeadlessView:
        studio = Studio([workspace])
        shown = view.HeadlessView(studio)
        studio.gl_current = shown.current
        qtbot.addWidget(shown)
        made.append(shown)
        shown.resize(*SIZE)
        shown.show()
        qtbot.waitExposed(shown)
        return shown

    yield make
    for shown in made:
        shown.release()


def joints(workspace: MonsterWorkspace) -> list[tuple[int, int, int]]:
    """Each joint on screen: its index and pixel."""
    viewport = workspace.viewport
    assert viewport is not None and viewport.skeleton is not None
    points, ok = project(viewport.camera, viewport.skeleton.positions, SIZE)
    return [
        (int(index), round(points[index][0]), round(points[index][1]))
        for index in np.flatnonzero(ok)
    ]


def assert_drawn(img: QImage, workspace: MonsterWorkspace) -> None:
    """Every joint on screen has a pixel near it that is not the background."""
    background = img.pixel(SIZE[0] // 2, 2)
    found = joints(workspace)
    assert found
    for index, x, y in found:
        near = {img.pixel(x + step_x, y + step_y) for step_x in (-1, 0, 1) for step_y in (-1, 0, 1)}
        assert near != {background}, f"joint {index} at {x},{y} is not drawn"


def test_offscreen_takes_the_headless_view(qtbot: Any) -> None:
    shown = view.make_view(Studio([FakeWorkspace()]))
    qtbot.addWidget(shown)
    headless = QGuiApplication.platformName() in view.HEADLESS_PLATFORMS
    assert isinstance(shown, view.HeadlessView if headless else view.GLView)


def test_the_headless_view_draws_the_synthetic_port(
    headless: Headless, port: MonsterWorkspace
) -> None:
    shown = headless(port)
    img = shown.grabFramebuffer()
    studio = shown.studio
    assert studio.errors == [] and studio.error is None and "|" in studio.renderer
    assert port.viewport is not None and port.viewport.background == theme.current().view
    assert_drawn(img, port)


def test_an_action_inside_a_frame_leaves_the_frame_its_context(
    headless: Headless, port: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = headless(port)
    frame = port.frame

    def frame_then_act(seconds: float) -> None:
        frame(seconds)
        shown.studio.act("inside", lambda: None)()

    monkeypatch.setattr(port, "frame", frame_then_act)
    img = shown.grabFramebuffer()
    assert shown.studio.errors == []
    assert_drawn(img, port)


def test_a_click_on_the_headless_view_picks_a_joint(
    headless: Headless, port: MonsterWorkspace
) -> None:
    shown = headless(port)
    shown.grabFramebuffer()
    index, x, y = joints(port)[-1]
    QTest.mouseClick(shown, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
    assert port.viewport is not None and port.viewport.selected_joint == index


def test_the_headless_view_follows_resize(headless: Headless, port: MonsterWorkspace) -> None:
    shown = headless(port)
    for size in ((400, 300), (640, 360)):
        shown.resize(*size)
        shown.grabFramebuffer()
        ratio = shown.devicePixelRatioF()
        assert port.viewport is not None
        assert port.viewport.target.size == (round(size[0] * ratio), round(size[1] * ratio))


def test_actions_run_in_the_headless_context(
    headless: Headless, port: MonsterWorkspace, gl_context: Any
) -> None:
    """Whatever context is current, what an action makes belongs to the view's."""
    shown = headless(port)
    shown.grabFramebuffer()
    viewport = port.viewport
    assert viewport is not None and viewport.ctx is not gl_context
    made: list[Any] = []
    with gl_context:
        shown.studio.act(
            "make", lambda: made.append(viewport.ctx.texture((2, 2), 4, b"\x7f" * 16))
        )()
    with viewport.ctx:
        assert made[0].read() == b"\x7f" * 16 and shown.studio.errors == []
        made[0].release()


def test_a_paint_leaves_the_context_it_found(
    headless: Headless, port: MonsterWorkspace, gl_context: Any
) -> None:
    shown = headless(port)
    shown.grabFramebuffer()
    texture = gl_context.texture((2, 2), 4, b"\x40" * 16)  # made in whichever is current
    with gl_context:
        assert texture.read() == b"\x40" * 16, "the view's context was left current"
        texture.release()


def test_a_workspace_set_up_elsewhere_draws_on_its_own_context(
    headless: Headless, port: MonsterWorkspace, gl_context: Any
) -> None:
    """A test's workspace on the session context: drawn there, and that context outlives the
    view."""
    port.setup(gl_context)
    shown = headless(port)
    shown.grabFramebuffer()
    assert shown.studio.errors == [] and shown.studio.ctx is None
    shown.release()
    texture = gl_context.texture((2, 2), 4, b"\x40" * 16)
    with gl_context:
        assert texture.read() == b"\x40" * 16
        texture.release()


def test_release_frees_the_view_context_once(headless: Headless, port: MonsterWorkspace) -> None:
    shown = headless(port)
    shown.grabFramebuffer()
    studio = shown.studio
    ctx = studio.ctx
    assert ctx is not None
    shown.release()
    shown.release()
    assert studio.ctx is None and port.viewport is None
    shown.grabFramebuffer()  # a paint after: the reason, no error
    assert studio.errors == []


def test_animation_repaints_ten_times_a_second(headless: Headless) -> None:
    workspace = FakeWorkspace()
    playing = [True]
    workspace.animating = lambda: playing[0]  # type: ignore[method-assign]
    shown = headless(workspace)
    shown.grabFramebuffer()
    assert shown._frames.isActive() and shown._frames.interval() == view.HEADLESS_FRAME_MS
    playing[0] = False
    shown.grabFramebuffer()
    assert not shown._frames.isActive()
