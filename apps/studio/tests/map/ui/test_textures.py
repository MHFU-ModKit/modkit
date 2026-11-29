# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.textures import TexturesPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QColorDialog, QFileDialog


def panel(qtbot: Any, workspace: MapWorkspace) -> TexturesPanel:
    studio = Studio([workspace])
    textures_panel = TexturesPanel(workspace, studio)
    qtbot.addWidget(textures_panel)
    studio.listen(textures_panel.sync)
    textures_panel.sync()
    return textures_panel


def loaded(game: Extracted, atlas: Atlas) -> MapWorkspace:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    return workspace


def test_nothing_loaded(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    textures_panel = panel(qtbot, MapWorkspace(game, atlas))
    assert (
        textures_panel.gate.currentWidget() is textures_panel.gate.empty
        and kit.missing_tips(textures_panel) == []
    )


def test_grid_picks_the_target(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = loaded(game, atlas)
    textures_panel = panel(qtbot, workspace)
    assert kit.missing_tips(textures_panel) == [] and textures_panel.grid.count() == 2
    assert (
        not textures_panel.grid.item(1).icon().isNull()
        and textures_panel.grid.item(0).text() == "0\n1 group"
    )
    assert (
        "group 0" in textures_panel.grid.item(0).toolTip() and textures_panel.grid.currentRow() == 0
    )
    textures_panel.grid.itemClicked.emit(textures_panel.grid.item(1))
    assert (
        workspace.tex_target == 1
        and textures_panel.grid.currentRow() == 1
        and "32 x 8" in textures_panel.target.text()
    )
    more = textures_panel.findChild(kit.More)
    assert (
        more is not None
        and more.isAncestorOf(textures_panel.keep)
        and more.isAncestorOf(textures_panel.copy)
    )
    textures_panel.keep.click()
    assert workspace.tex_keep
    workspace.tex_target = 0
    textures_panel.sync()
    assert textures_panel.grid.currentRow() == 0 and textures_panel.from_stage.value() == 139


def test_imports(
    qtbot: Any, game: Extracted, atlas: Atlas, doc_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = loaded(game, atlas)
    textures_panel = panel(qtbot, workspace)
    sess = workspace.session
    assert (
        sess is not None
        and not textures_panel.picture.isEnabled()
        and not textures_panel.unsaved.isHidden()
    )
    workspace.tex_target = 1
    monkeypatch.setattr(QColorDialog, "getColor", lambda *args: QColor(10, 20, 30))
    textures_panel.flat.click()
    assert sess.ops[-1] == {"op": "texture", "slot": 1, "rgb": [10, 20, 30]}
    before = workspace.scene.textures if workspace.scene else None
    textures_panel.from_stage.setValue(98)
    textures_panel.from_slot.setValue(0)
    textures_panel.copy.click()
    assert sess.ops[-1] == {"op": "texture", "slot": 1, "from": {"stage": 98, "slot": 0}}
    assert workspace.scene is not None and workspace.scene.textures is not before
    assert (
        textures_panel._iconed is not None and textures_panel._iconed[0] is workspace.scene.textures
    )
    workspace.doc.save(doc_dir)
    textures_panel.sync()
    assert textures_panel.picture.isEnabled() and textures_panel.unsaved.isHidden()
    png = doc_dir.parent / "pic.png"
    img = QImage(8, 8, QImage.Format.Format_RGBA8888)
    img.fill(QColor(200, 0, 0))
    assert img.save(str(png))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(png), ""))
    textures_panel.picture.click()
    operation = sess.ops[-1]
    assert operation["slot"] == 1 and (doc_dir / operation["png"]).is_file()


def test_village_bank(qtbot: Any, shipped: Extracted) -> None:
    workspace = MapWorkspace(shipped)
    workspace.load_stage(139, row=0)
    textures_panel = panel(qtbot, workspace)
    assert (
        workspace.scene is not None
        and textures_panel.grid.count() == len(workspace.scene.textures) > 0
    )
    assert all(
        not textures_panel.grid.item(index).icon().isNull()
        for index in range(textures_panel.grid.count())
    )
