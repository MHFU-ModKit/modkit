# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map's tool groups on the window's toolbar."""

from collections.abc import Callable
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.core.edit import COLLISION, FACE
from mhfu_studio.map.tools import MOVE, PICK, SCALE, TOOL
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.ui.testing import gl_or_skip
from mhfu_studio.ui.window import Window
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

LABELS = ["Select", "Move", "Rotate", "Scale", "Point", "Groups", "Objects", "Faces", "Collision"]


@pytest.fixture
def window(make_window: Callable[..., Window], game: Extracted, atlas: Atlas) -> Window:
    return make_window(MapWorkspace(game, atlas), show=False)


def action(main_window: Window, text: str) -> QAction:
    return next(
        tool_action for _, _, tool_action in main_window._tool_actions if tool_action.text() == text
    )


def checked(main_window: Window) -> list[str]:
    main_window.sync()
    return [
        tool_action.text()
        for _, _, tool_action in main_window._tool_actions
        if tool_action.isChecked()
    ]


def test_toolbar(window: Window) -> None:
    buttons = [
        push_button
        for push_button in window.tools.findChildren(QToolButton)
        if push_button.defaultAction()
    ]
    toggles = ["Snap", "Local", "Show collision"]
    assert [push_button.text() for push_button in buttons] == [*LABELS, *toggles]
    assert [
        push_button.text() for push_button in buttons if push_button.property("toggle")
    ] == toggles
    assert (
        len(
            [
                widget
                for widget in window.tools.findChildren(QWidget)
                if widget.objectName() == "Seg"
            ]
        )
        == 2
    )
    keys = [action(window, label_text).shortcut().toString() for label_text in LABELS]
    assert keys == ["Q", "W", "E", "R", "P", "1", "2", "3", "4"]
    assert "(W)" in action(window, "Move").toolTip()
    assert all(not tool_action.icon().isNull() for _, _, tool_action in window._tool_actions)
    assert checked(window) == ["Select", "Objects"]


def test_trigger(window: Window) -> None:
    workspace = window.studio.active
    assert isinstance(workspace, MapWorkspace)
    action(window, "Scale").trigger()
    action(window, "Faces").trigger()
    assert (workspace.tools.tool, workspace.tools.kind) == (SCALE, FACE)
    assert checked(window) == ["Scale", "Faces"]
    action(window, "Snap").trigger()
    assert workspace.tools.snap and checked(window) == ["Scale", "Faces", "Snap"]
    action(window, "Snap").trigger()
    assert not workspace.tools.snap


def test_collision_key(
    make_window: Callable[..., Window], game: Extracted, atlas: Atlas, qtbot: Any
) -> None:
    gl_or_skip()
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139)  # with nothing loaded the start page shows, and no view
    main_window = make_window(workspace)
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)
    main_window.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is main_window)
    main_window.view.setFocus()
    assert (
        workspace.viewport is not None
        and action(main_window, "Show collision").shortcut().toString() == "C"
    )
    qtbot.keyClick(main_window.view, Qt.Key.Key_C)
    assert workspace.viewport.show_collision and "Show collision" in checked(main_window)
    qtbot.keyClick(main_window.view, Qt.Key.Key_C)
    assert not workspace.viewport.show_collision
    qtbot.keyClick(main_window.view, Qt.Key.Key_4)
    assert workspace.viewport.show_collision and checked(main_window) == [
        "Select",
        "Collision",
        "Show collision",
    ]
    qtbot.keyClick(main_window.view, Qt.Key.Key_2)
    assert not workspace.viewport.show_collision and checked(main_window) == ["Select", "Objects"]


def test_follows_the_workspace(window: Window) -> None:
    workspace = window.studio.active
    workspace.set_tool(TOOL, MOVE)
    workspace.set_tool(PICK, COLLISION)
    assert checked(window) == ["Move", "Collision"]


def test_shortcuts(
    make_window: Callable[..., Window], game: Extracted, atlas: Atlas, qtbot: Any
) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139)  # with nothing loaded the start page shows, and no tools
    main_window = make_window(workspace)
    main_window.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is main_window)
    main_window.view.setFocus()
    qtbot.keyClick(main_window.view, Qt.Key.Key_E)
    qtbot.keyClick(main_window.view, Qt.Key.Key_3)
    assert (workspace.tools.tool, workspace.tools.kind) == ("rotate", FACE)
