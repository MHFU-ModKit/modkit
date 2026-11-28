# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu.stage import stage_name
from mhfu_studio.map.core.atlas import Atlas, Section
from mhfu_studio.map.panels.browser import BrowserPanel, section_text
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import Qt


def panel(qtbot: Any, workspace: MapWorkspace) -> BrowserPanel:
    browser_panel = BrowserPanel(workspace, Studio([workspace]))
    qtbot.addWidget(browser_panel)
    browser_panel.sync()
    return browser_panel


def test_no_data(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    browser_panel = panel(qtbot, MapWorkspace())
    assert (
        browser_panel.gate.currentWidget() is browser_panel.gate.empty
        and kit.missing_tips(browser_panel) == []
    )


def test_unnamed_section() -> None:
    assert section_text(Section(140, 3, 0, stage_name(140), False)) == ("Area", "st140")


def test_click_loads(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    browser_panel = panel(qtbot, workspace)
    assert kit.missing_tips(browser_panel) == [] and browser_panel.tree.topLevelItemCount() == 1
    assert browser_panel.here.isHidden()
    browser_panel.tree.itemClicked.emit(browser_panel._items[(0, 98)], 0)
    assert workspace.scene is not None and (workspace.scene.stage, workspace.row) == (98, 0)
    browser_panel.sync()
    assert browser_panel._items[(0, 98)].font(0).bold() and not browser_panel.here.isHidden()
    assert (
        browser_panel.title.text() == "Snowy base camp (st098)"
        and "no exits" in browser_panel.arrivals.text()
    )


def test_follows_the_workspace(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    browser_panel = panel(qtbot, workspace)
    workspace.load_stage(98, row=0)
    browser_panel.sync()
    workspace.load_stage(139, row=0)
    browser_panel.sync()
    bold = [key for key, item in browser_panel._items.items() if item.font(0).bold()]
    assert bold == [(0, 139)] and not browser_panel._items[(0, 139)].icon(0).isNull()
    assert not workspace.load_stage(131) and workspace.load_error
    browser_panel.sync()
    assert not browser_panel.error.isHidden() and browser_panel.error.text()


def test_real_exits(qtbot: Any, shipped: Extracted) -> None:
    workspace = MapWorkspace(shipped)
    browser_panel = panel(qtbot, workspace)
    assert workspace.atlas is not None and browser_panel.tree.topLevelItemCount() == len(
        workspace.atlas.live_rows()
    )
    browser_panel.tree.itemClicked.emit(browser_panel._items[(11, 98)], 0)
    browser_panel.sync()
    assert browser_panel.exits.count() > 0 and "arrives here from" in browser_panel.arrivals.text()
    target = browser_panel.exits.item(0).data(Qt.ItemDataRole.UserRole)
    browser_panel.exits.itemClicked.emit(browser_panel.exits.item(0))
    assert workspace.scene is not None and workspace.scene.stage == target and workspace.row == 11
