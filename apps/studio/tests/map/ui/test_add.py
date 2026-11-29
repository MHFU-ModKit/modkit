# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.adding import KINDS, PLACES
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.core.edit import OBJECT, Selection
from mhfu_studio.map.panels.add import AddPanel
from mhfu_studio.map.panels.common import NO_AREA, NO_DATA
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtWidgets import QPushButton


@pytest.fixture
def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> AddPanel:
    add_panel = AddPanel(workspace, studio)
    qtbot.addWidget(add_panel)
    add_panel.sync()
    return add_panel


def press(panel: AddPanel, text: str) -> None:
    panel.sync()
    push_button = next(
        push_button for push_button in panel.findChildren(QPushButton) if push_button.text() == text
    )
    assert push_button.isEnabled(), text
    push_button.click()
    panel.sync()


def test_empty(qtbot: Any, game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    for map_workspace, title in ((MapWorkspace(), NO_DATA), (MapWorkspace(game, atlas), NO_AREA)):
        add_panel = AddPanel(map_workspace, Studio([map_workspace]))
        qtbot.addWidget(add_panel)
        add_panel.sync()
        assert add_panel.gate.empty.title.text() == title and kit.missing_tips(add_panel) == []


def test_tips(panel: AddPanel) -> None:
    assert panel.gate.currentWidget() is panel.gate.page
    assert kit.missing_tips(panel) == []
    more = panel.findChild(kit.More)
    assert more is not None and more.isAncestorOf(panel.group) and more.isAncestorOf(panel.replace)
    assert "room for" in panel.fits.text() and not more.isAncestorOf(panel.fits)


def test_rows_follow_the_shape(panel: AddPanel, workspace: MapWorkspace) -> None:
    rows = panel.what.layout_
    assert rows.isRowVisible(panel.dims) and not rows.isRowVisible(panel.radius)
    panel.shape.setCurrentIndex(KINDS.index("cylinder"))
    panel.shape.activated.emit(KINDS.index("cylinder"))
    panel.sync()
    assert workspace.add.kind == "cylinder"
    assert rows.isRowVisible(panel.radius) and rows.isRowVisible(panel.tall)
    assert not rows.isRowVisible(panel.dims) and not rows.isRowVisible(panel.rotate)
    assert "Needs 32 triangles" in panel.fits.text()


def test_fields_write_the_form(panel: AddPanel, workspace: MapWorkspace) -> None:
    panel.dims.boxes[0].setValue(250.0)
    panel.rotate.slider.setValue(750)
    panel.replace.setChecked(False)
    assert workspace.add.size[0] == 250.0 and workspace.add.rotate == pytest.approx(90.0)
    assert not workspace.add.replace
    workspace.add.radius = 321.0  # from elsewhere
    panel.sync()
    assert panel.radius.value() == 321.0


def test_placement(panel: AddPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 1))
    panel.sync()
    x, y, z = workspace.add.placement()
    assert panel.at_shown.text() == f"({x:.0f}, {y:.0f}, {z:.0f})"
    assert not panel.where.layout_.isRowVisible(panel.position)
    place_index = PLACES.index("typed")
    panel.place.setCurrentIndex(place_index)
    panel.place.activated.emit(place_index)
    panel.sync()
    assert panel.where.layout_.isRowVisible(panel.position)
    panel.position.boxes[1].setValue(77.0)
    assert workspace.add.placement()[1] == 77.0


def test_add_needs_a_folder(panel: AddPanel, workspace: MapWorkspace) -> None:
    press(panel, "Add")
    assert "save the document first" in panel.message.text()


def test_add_and_remove(panel: AddPanel, workspace: MapWorkspace, doc_dir: Path) -> None:
    assert workspace.scene is not None and workspace.session is not None
    workspace.document.save(doc_dir)
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 1))
    panel.sync()
    assert panel.group.currentText() == "group 1"
    press(panel, "Add")
    assert (
        workspace.session.ops[-1]["op"] == "pack" and (doc_dir / "assets" / "box_1.obj").is_file()
    )
    assert "added box_1.obj" in panel.message.text()
    assert workspace.selection.vertex_count == 24 and workspace.tools.kind == OBJECT
    press(panel, "Remove the selection")
    assert workspace.session.ops[-1]["op"] == "clear"


def test_over_budget(panel: AddPanel, workspace: MapWorkspace, doc_dir: Path) -> None:
    workspace.document.save(doc_dir)
    workspace.add.shape = KINDS.index("sphere")
    workspace.add.rings, workspace.add.segments = 16, 24
    panel.sync()
    assert panel.fits.property("level") == "error"
    press(panel, "Add")
    assert "refused" in panel.message.text() or "no free primitive" in panel.message.text()
