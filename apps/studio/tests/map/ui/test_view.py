# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.view import ViewPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtWidgets import QPushButton


def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio | None = None) -> ViewPanel:
    view_panel = ViewPanel(workspace, studio or Studio([workspace]))
    qtbot.addWidget(view_panel)
    view_panel.sync()
    return view_panel


def button(view_panel: ViewPanel, text: str) -> QPushButton:
    return next(
        push_button
        for push_button in view_panel.findChildren(QPushButton)
        if push_button.text() == text
    )


def test_before_the_view(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    view_panel = panel(qtbot, MapWorkspace(game, atlas))
    assert (
        view_panel.gate.empty.title.text() == "The view is starting"
        and kit.missing_tips(view_panel) == []
    )


def test_toggles_and_modes(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> None:
    view_panel = panel(qtbot, workspace, studio)
    viewport = workspace.viewport
    assert viewport is not None and viewport.mesh is not None and kit.missing_tips(view_panel) == []
    assert "show_collision" not in [attr for _, _, attr in view_panel._toggles]  # the toolbar's
    more = view_panel.findChild(kit.More)
    lattice = next(
        push_button for push_button, _, attr in view_panel._toggles if attr == "show_lattice"
    )
    assert more is not None and more.isAncestorOf(lattice) and more.isAncestorOf(view_panel.gain)
    lattice.click()
    assert viewport.show_lattice
    view_panel.mode.setCurrentIndex(3)
    view_panel.mode.activated.emit(3)
    view_panel.gain.slider.setValue(500)
    assert viewport.mesh.mode == 3 and viewport.mesh.gain == pytest.approx(1.5)
    button(view_panel, "Top").click()
    assert viewport.camera.pitch == pytest.approx(89.0)
    button(view_panel, "Hunter's eye").click()
    assert viewport.camera.pitch == 0.0


def test_follows_the_view(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> None:
    view_panel = panel(qtbot, workspace, studio)
    assert workspace.viewport is not None and workspace.viewport.mesh is not None
    workspace.viewport.wireframe = True
    workspace.viewport.mesh.mode = 4
    workspace.viewport.camera.fov = 70.0
    view_panel.sync()
    wire = next(push_button for push_button, _, attr in view_panel._toggles if attr == "wireframe")
    assert wire.isChecked() and view_panel.mode.currentData() == "4"
    assert view_panel.fov.value() == pytest.approx(70.0, abs=0.1)
