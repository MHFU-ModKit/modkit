# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.edit import COLLISION, CollisionSelection, Selection
from mhfu_studio.map.panels.common import NO_AREA, NO_DATA
from mhfu_studio.map.panels.selection import SelectionPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from mhfu_studio.ui.testing import click_button, show_panel


@pytest.fixture
def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> SelectionPanel:
    return show_panel(qtbot, workspace, SelectionPanel, studio=studio)


def test_empty(qtbot: Any, game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    for map_workspace, title in ((MapWorkspace(), NO_DATA), (MapWorkspace(game, atlas), NO_AREA)):
        selection_panel = SelectionPanel(map_workspace, Studio([map_workspace]))
        qtbot.addWidget(selection_panel)
        selection_panel.sync()
        assert (
            selection_panel.gate.currentWidget() is selection_panel.gate.empty
            and selection_panel.gate.empty.title.text() == title
        )
        assert kit.audit(selection_panel) == []


def test_tips(panel: SelectionPanel) -> None:
    assert panel.gate.currentWidget() is panel.gate.page
    assert kit.audit(panel) == []


def test_nothing_selected(panel: SelectionPanel) -> None:
    assert panel.what.text() == "Nothing selected" and not panel.hint.isHidden()
    assert not panel.frame.isEnabled() and not panel.transform.isEnabled()
    assert "Space left to draw" in panel.budget.text() and panel.count.text() == "No edits yet"
    more = panel.findChild(kit.More)
    assert more is not None and more.inner.isHidden() and more.isAncestorOf(panel.budget)


def test_collision_hints(panel: SelectionPanel, workspace: MapWorkspace) -> None:
    """The panel and the status line offer only what the pick at hand can do."""
    assert "Pick: Collision" in panel.hint.text()
    workspace.tools.set_kind(COLLISION)
    panel.sync()
    assert "Pick: Collision" not in panel.hint.text() and "climbable" in panel.hint.text()
    workspace.tools.select_collision(CollisionSelection(((0, 1),)))
    panel.sync()
    assert "make it climbable" in workspace.hint()
    assert not panel.remove.isEnabled() and "remove" not in workspace.hint()
    assert workspace.session is not None
    workspace.perform("climb", workspace.session.set_climbable, [(0, 1)], True, 10)
    assert "make it climbable" not in workspace.hint()
    workspace.tools.select_collision(CollisionSelection([(1, 0)]))
    assert "make it climbable" not in workspace.hint()  # a floor


def test_transform(panel: SelectionPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 1))
    panel.sync()
    assert panel.what.text() == "1 object in group 1" and "centre " in panel.stats.text()
    assert "group 1: texture slot" in panel.groups.text() and panel.remove.isEnabled()
    panel.shift.boxes[0].setValue(100.0)
    panel.factor.boxes[1].setValue(2.0)
    click_button(panel, "Apply")
    operation = workspace.session.ops[0]
    assert operation["by"][0] == pytest.approx(100.0) and operation["scale"][1] == pytest.approx(
        2.0
    )
    assert panel.count.text() == "1 edit"
    assert panel.ops.item(0).text() == "1. group 1: moved by 100, 0, 0; scaled \u00d71, 2, 1"
    click_button(panel, "Reset fields")
    assert panel.shift.value() == [0.0, 0.0, 0.0] and panel.factor.value() == [1.0, 1.0, 1.0]


def test_edits_follow_undo(panel: SelectionPanel, workspace: MapWorkspace, studio: Studio) -> None:
    assert workspace.scene is not None and workspace.session is not None
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 1))
    workspace.apply_numeric([0.0, 50.0, 0.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
    panel.sync()  # an edit from elsewhere shows
    assert panel.ops.count() == 1
    studio.undo()  # the Edit menu's
    panel.sync()
    assert not workspace.session.ops and panel.ops.item(0).text().startswith("No")
    studio.redo()
    panel.sync()
    assert len(workspace.session.ops) == 1 and panel.ops.count() == 1


def test_frame_clear_remove(panel: SelectionPanel, workspace: MapWorkspace) -> None:
    assert (
        workspace.scene is not None
        and workspace.session is not None
        and workspace.viewport is not None
    )
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 1))
    panel.sync()
    target = workspace.viewport.camera.target.copy()
    click_button(panel, "Frame")
    assert (workspace.viewport.camera.target != target).any()
    click_button(panel, "Remove")
    assert workspace.session.ops[-1]["op"] == "clear" and workspace.selection.empty
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 0))
    click_button(panel, "Remove + collision")
    assert workspace.session.ops[-1]["op"] == "clear" and workspace.session.ops[-1].get("solid")
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 0))
    click_button(panel, "Clear")
    assert workspace.selection.empty


def test_collision_kind(panel: SelectionPanel, workspace: MapWorkspace) -> None:
    assert workspace.session is not None
    workspace.tools.set_kind(COLLISION)
    workspace.tools.select_collision(CollisionSelection([(1, 0)]))
    panel.sync()
    assert panel.what.text() == "1 collision triangle: floor" and not panel.surface.isHidden()
    assert not panel.remove.isEnabled() and panel.transform.isEnabled()
    panel.shift.boxes[2].setValue(30.0)
    click_button(panel, "Apply")
    assert workspace.session.ops[-1]["op"] == "collision" and "verts" in workspace.session.ops[-1]
