# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.common import NO_AREA, NO_DATA
from mhfu_studio.map.panels.groups import GroupsPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtWidgets import QPushButton


@pytest.fixture
def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> GroupsPanel:
    groups_panel = GroupsPanel(workspace, studio)
    qtbot.addWidget(groups_panel)
    groups_panel.sync()
    return groups_panel


def press(panel: GroupsPanel, text: str) -> None:
    panel.sync()
    push_button = next(
        push_button for push_button in panel.findChildren(QPushButton) if push_button.text() == text
    )
    assert push_button.isEnabled(), text
    push_button.click()
    panel.sync()


def row_of(panel: GroupsPanel, label: str) -> int:
    return next(
        row for row in range(panel.table.rowCount()) if panel.table.item(row, 0).text() == label
    )


def test_empty(qtbot: Any, game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    for map_workspace, title in ((MapWorkspace(), NO_DATA), (MapWorkspace(game, atlas), NO_AREA)):
        groups_panel = GroupsPanel(map_workspace, Studio([map_workspace]))
        qtbot.addWidget(groups_panel)
        groups_panel.sync()
        assert (
            groups_panel.gate.empty.title.text() == title and kit.missing_tips(groups_panel) == []
        )


def test_lists_groups(panel: GroupsPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    assert kit.missing_tips(panel) == []
    assert panel.table.rowCount() == len(workspace.scene.groups)
    assert panel.summary.text().startswith("Model: 4 groups")
    more = panel.findChild(kit.More)
    assert more is not None and more.isAncestorOf(panel.backdrop) and more.inner.isHidden()
    assert panel.table.item(row_of(panel, "group 1"), 1).text() == "1"
    assert any("(far)" in panel.table.item(row, 0).text() for row in range(panel.table.rowCount()))
    panel.backdrop.setChecked(False)
    panel.sync()
    assert panel.table.rowCount() == len(workspace.scene.groups) - 1
    assert panel.material.isHidden() and not panel.frame.isEnabled()


def test_pick_and_frame(panel: GroupsPanel, workspace: MapWorkspace) -> None:
    assert workspace.viewport is not None
    panel.table.cellClicked.emit(row_of(panel, "group 1"), 0)
    panel.sync()
    assert workspace.selected_group == (0, 1) and "group 1: material 1" in panel.details.text()
    assert panel.hint.isHidden() and not panel.material.isHidden()
    target = workspace.viewport.camera.target.copy()
    press(panel, "Frame")
    assert (workspace.viewport.camera.target != target).any()
    panel.table.cellClicked.emit(row_of(panel, "group 1"), 0)
    panel.sync()
    assert workspace.selected_group is None and workspace.selection.empty
    target = workspace.viewport.camera.target.copy()
    panel.table.cellDoubleClicked.emit(row_of(panel, "group 0"), 0)
    assert (workspace.viewport.camera.target != target).any()


def test_hide_and_show(panel: GroupsPanel, workspace: MapWorkspace) -> None:
    assert workspace.viewport is not None and workspace.viewport.mesh is not None
    workspace.select_group((0, 1))
    press(panel, "Hide")
    assert workspace.viewport.mesh.is_hidden((0, 1)) and panel.hide_button.text() == "Show"
    assert panel.table.item(row_of(panel, "group 1 (hidden)"), 0) is not None
    press(panel, "Show all")
    assert not workspace.viewport.mesh.is_hidden((0, 1)) and not panel.show_all.isEnabled()


def test_material(panel: GroupsPanel, workspace: MapWorkspace) -> None:
    assert workspace.session is not None
    workspace.select_group((0, 1))
    panel.sync()
    assert not panel.material.isHidden()
    assert panel.slot.currentData() == "1" and panel.rgba[3].value() == 255
    panel.slot.setCurrentIndex(panel.slot.findData("0"))
    panel.rgba[0].setValue(10)
    press(panel, "Apply material")
    operation = workspace.session.ops[-1]
    assert (
        operation["op"] == "material" and operation["texture"] == 0 and operation["rgba"][0] == 10
    )
    assert panel.slot.currentData() == "0" and panel.rgba[0].value() == 10
    workspace.document.undo()
    workspace.refresh()
    workspace.frame(0.0)
    panel.sync()
    assert panel.slot.currentData() == "1"


def test_unresolved(panel: GroupsPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    group = next(group for group in workspace.scene.groups if group.material is not None)
    group.material = None
    workspace.select_group(group.key)
    panel.sync()
    assert not panel.apply.isEnabled() and not panel.unresolved.isHidden()
