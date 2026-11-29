# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map workspace in the real window, offscreen: the view's mouse and keys, the docks and
the menus. The workspace draws on the shared headless context; the view only takes input."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from mhfu.files import Extracted
from mhfu_studio.map.panels.selection import SelectionPanel
from mhfu_studio.map.tools import MOVE, TOOL
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.manipulator import ARM_PX, world_per_px
from mhfu_studio.ui import kit
from mhfu_studio.ui.testing import no_gl_or_skip
from mhfu_studio.ui.window import Window
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QDockWidget

T, B = QEvent.Type, Qt.MouseButton
MINE = ("Selection", "Add", "Groups", "Collision")


def errors(window: Window) -> list[str]:
    """Every action, panel build and sync that raised: none may."""
    return [label for label, _ in window.studio.errors]


def open_map(make_window: Callable[..., Window], workspace: MapWorkspace) -> Window:
    no_gl_or_skip()
    assert workspace.viewport is not None and workspace.scene is not None
    window = make_window(workspace)
    window.sync()
    return window


def screen_of(window: Window, point: Any) -> tuple[float, float]:
    workspace = window.studio.active
    assert isinstance(workspace, MapWorkspace) and workspace.viewport is not None
    x, y, _ = workspace.viewport.camera.project(
        np.asarray(point, np.float64), (window.view.width(), window.view.height())
    )[0]
    return float(x), float(y)


def mouse(window: Window, kind: QEvent.Type, point: tuple[float, float], held: bool) -> None:
    button = B.NoButton if kind == T.MouseMove else B.LeftButton
    event = QMouseEvent(
        kind,
        QPointF(*point),
        QPointF(*point),
        button,
        B.LeftButton if held else B.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    {T.MouseButtonPress: window.view.mousePressEvent, T.MouseMove: window.view.mouseMoveEvent}.get(
        kind, window.view.mouseReleaseEvent
    )(event)


def click(window: Window, point: tuple[float, float]) -> None:
    mouse(window, T.MouseButtonPress, point, True)
    mouse(window, T.MouseButtonRelease, point, False)
    window.sync()


def drag(window: Window, start: tuple[float, float], end: tuple[float, float]) -> None:
    mouse(window, T.MouseButtonPress, start, True)
    mouse(window, T.MouseMove, ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2), True)
    mouse(window, T.MouseMove, end, True)
    mouse(window, T.MouseButtonRelease, end, False)
    window.sync()


def arm(window: Window, fraction: float) -> tuple[float, float]:
    """A point `fraction` arm's lengths along the gizmo's x arrow."""
    workspace = window.studio.active
    assert isinstance(workspace, MapWorkspace) and workspace.viewport is not None
    pivot = workspace.tools.pose()[:3, 3]
    reach = ARM_PX * world_per_px(workspace.viewport.camera, pivot, window.view.height())
    return screen_of(window, pivot + np.array([fraction * reach, 0.0, 0.0]))


def panel(window: Window, label: str) -> Any:
    dock = window.findChild(QDockWidget, f"map/{label}")
    assert dock is not None, label
    return dock.widget()


def test_opens_on_the_village(make_window: Callable[..., Window], workspace: MapWorkspace) -> None:
    window = open_map(make_window, workspace)
    assert workspace.scene is not None and workspace.scene.stage == 139 and workspace.row == 0
    assert window.hint.text().startswith("Click an object") and errors(window) == []
    for label in MINE:
        dock_panel = panel(window, label)
        dock_panel.sync()
        assert dock_panel.gate.currentWidget() is dock_panel.gate.page, label
        assert kit.missing_tips(dock_panel) == [], label
    assert isinstance(panel(window, "Selection"), SelectionPanel)


def test_default_docks(workspace: MapWorkspace) -> None:
    assert [dock.label for dock in workspace.docks() if dock.shown] == ["Areas", "Selection"]


def test_click_drag_undo(make_window: Callable[..., Window], workspace: MapWorkspace) -> None:
    window = open_map(make_window, workspace)
    assert (
        workspace.viewport is not None
        and workspace.scene is not None
        and workspace.session is not None
    )
    workspace.viewport.camera.look("top")
    group = workspace.scene.group(0, 1)
    click(window, screen_of(window, group.positions[group.component_vertices(1)].mean(0)))
    assert workspace.selection.parts == {(0, 1): [1]}
    assert panel(window, "Selection").what.text() == "1 object in group 1"
    workspace.set_tool(TOOL, MOVE)
    start = workspace.selection.centroid(workspace.scene)
    yaw = workspace.viewport.camera.yaw
    drag(window, arm(window, 0.7), arm(window, 1.7))
    assert len(workspace.session.ops) == 1 and workspace.viewport.camera.yaw == yaw, (
        "the drag must not orbit"
    )
    workspace.frame(0.0)
    assert workspace.selection.centroid(workspace.scene)[0] - start[0] > 100.0
    assert window.undo_action.isEnabled()
    window.undo_action.trigger()
    window.sync()
    assert not workspace.session.ops and panel(window, "Selection").count.text() == "No edits yet"
    window.view.keyPressEvent(
        QKeyEvent(T.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    )
    assert workspace.selection.empty
    assert errors(window) == []


def test_real_village(make_window: Callable[..., Window], mhfu_data: Path, gl_context: Any) -> None:
    workspace = MapWorkspace(Extracted.find(mhfu_data))
    workspace.setup(gl_context)
    assert workspace.viewport is not None
    workspace.viewport.resize((640, 400))
    window = open_map(make_window, workspace)
    assert (
        workspace.viewport is not None
        and workspace.scene is not None
        and workspace.session is not None
    )
    assert workspace.scene.stage == 139 and "Pokke" in workspace.scene.name
    click(window, (window.view.width() / 2, window.view.height() / 2))
    assert not workspace.selection.empty, "the middle of the village is not empty"
    workspace.set_tool(TOOL, MOVE)
    drag(window, arm(window, 0.7), arm(window, 1.5))
    assert len(workspace.session.ops) == 1 and workspace.session.ops[0]["op"] == "transform"
    window.undo_action.trigger()
    assert not workspace.session.ops
    assert errors(window) == []
