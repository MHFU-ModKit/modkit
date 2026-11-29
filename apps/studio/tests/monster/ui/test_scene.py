# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu_studio.monster.panels.scene import JointsPanel, ScenePanel, ViewPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton


def build(cls: Any, workspace: MonsterWorkspace, qtbot: Any) -> Any:
    """The panel on a studio that syncs it after every action, as the window does."""
    studio = Studio([workspace])
    panel = cls(workspace, studio)
    qtbot.addWidget(panel)
    studio.listen(panel.sync)
    panel.sync()
    return panel


@pytest.mark.parametrize("cls", [ScenePanel, ViewPanel, JointsPanel])
def test_empty(cls: Any, qtbot: Any) -> None:
    panel = build(cls, MonsterWorkspace(), qtbot)
    assert panel.pages.currentWidget() is panel.pages.empty
    assert kit.missing_tips(panel) == []


@pytest.mark.parametrize("cls", [ScenePanel, ViewPanel, JointsPanel])
def test_loaded(cls: Any, workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = build(cls, workspace, qtbot)
    assert panel.pages.currentWidget() is panel.pages.page
    assert kit.missing_tips(panel) == []


def test_scene_counts(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = build(ScenePanel, workspace, qtbot)
    assert panel.name.text() == "t" and panel.values["bones"][1].text() == "3"
    assert panel.values["host"][1].text() == "Tigrex (em75)"
    assert not panel.values["vertices"][1].isVisibleTo(panel), "the mesh's counts are in More"


def test_revert_is_undone(workspace: MonsterWorkspace) -> None:
    studio, doc = Studio([workspace]), workspace.doc
    assert doc is not None
    doc.edit(lambda port_manifest: setattr(port_manifest.hurtboxes[0], "radius", 1.0))
    studio.revert()
    assert not doc.dirty and doc.manifest.hurtboxes[0].radius != 1.0
    studio.undo()
    assert doc.manifest.hurtboxes[0].radius == 1.0


def test_view_toggles(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel, viewport = build(ViewPanel, workspace, qtbot), workspace.viewport
    assert viewport is not None and viewport.mesh is not None
    panel.wire.click()
    qtbot.mouseClick(panel.shading.buttons["flat"], Qt.MouseButton.LeftButton)
    assert viewport.wireframe and viewport.mesh.mode == 1
    yaw = viewport.camera.yaw
    next(button for button in panel.findChildren(QPushButton) if button.text() == "Side").click()
    assert viewport.camera.yaw != yaw
    panel.host.click()
    assert workspace.show_host and viewport.reference is not None
    viewport.show_ground = False
    panel.sync()
    assert not panel.ground.isChecked() and panel.host.text() == "Base monster beside"
    assert not panel.axes.isVisibleTo(panel)
    panel.more.set_open(True)
    assert panel.axes.isVisibleTo(panel) and panel.fov.isVisibleTo(panel)


def test_joints_pick_and_tag(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel, viewport = build(JointsPanel, workspace, qtbot), workspace.viewport
    assert viewport is not None and viewport.mesh is not None
    panel.table.cellClicked.emit(2, 1)
    assert viewport.selected_joint == 2 and panel.table.currentRow() == 2
    panel.table.cellClicked.emit(2, 2)
    assert viewport.selected_joint is None
    panel.table.cellClicked.emit(1, 0)
    assert viewport.mesh.tagged == (1,) and viewport.selected_joint is None
    assert viewport.skeleton is not None and viewport.skeleton.fork is not None
    assert "(the fork)" in panel.table.item(viewport.skeleton.fork, 1).toolTip()
    assert panel.head.text().startswith(f"fork {viewport.skeleton.fork}")
    qtbot.mouseClick(panel.isolate.buttons["only"], Qt.MouseButton.LeftButton)
    assert viewport.mesh.isolate == 1
    viewport.select_joint(0)
    viewport.tag_joints(())
    panel.sync()
    assert panel.table.currentRow() == 0 and panel._tags[1] == frozenset()
