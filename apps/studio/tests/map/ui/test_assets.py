# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.core.edit import Selection
from mhfu_studio.map.panels.assets import AssetsPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit


def panel(qtbot: Any, workspace: MapWorkspace) -> AssetsPanel:
    studio = Studio([workspace])
    assets_panel = AssetsPanel(workspace, studio)
    qtbot.addWidget(assets_panel)
    studio.listen(assets_panel.sync)
    assets_panel.sync()
    return assets_panel


def pick(box: Any, data: str) -> None:
    index = box.findData(data)
    assert index >= 0, data
    box.setCurrentIndex(index)
    box.activated.emit(index)


def loaded(game: Extracted, atlas: Atlas) -> MapWorkspace:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    return workspace


def test_nothing_loaded(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    assets_panel = panel(qtbot, MapWorkspace(game, atlas))
    assert (
        assets_panel.gate.currentWidget() is assets_panel.gate.empty
        and kit.missing_tips(assets_panel) == []
    )


def test_lists(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = loaded(game, atlas)
    assets_panel = panel(qtbot, workspace)
    assert kit.missing_tips(assets_panel) == [] and assets_panel.section.count() == 2
    assert assets_panel.section.itemText(0) == "Pokke village (st139)  (this one)"
    pick(assets_panel.section, "98")
    assert (
        assets_panel.src == 98
        and assets_panel.group.count() == 5
        and assets_panel.slot_box.count() == 2
    )
    pick(assets_panel.group, "0.1")
    assert assets_panel.object.count() == 2 and "72 triangles" in assets_panel.object.itemText(0)
    more = assets_panel.findChild(kit.More)
    assert more is not None and more.isAncestorOf(assets_panel.target) and more.inner.isHidden()
    assert not assets_panel.unsaved.isHidden() and not assets_panel.copy_button.isEnabled()


def test_copy_object(qtbot: Any, game: Extracted, atlas: Atlas, doc_dir: Path) -> None:
    workspace = loaded(game, atlas)
    workspace.doc.save(doc_dir)
    scene, sess = workspace.scene, workspace.session
    assert scene is not None and sess is not None
    workspace.tools.select(Selection.object(scene, (0, 1), 1))
    assets_panel = panel(qtbot, workspace)
    pick(assets_panel.section, "98")
    pick(assets_panel.group, "0.3")
    assert assets_panel.into == "0.1" and "replacing the selection" in assets_panel.need.text()
    assert assets_panel.copy_button.isEnabled()
    assets_panel.copy_button.click()
    operation = sess.ops[-1]
    assert operation["op"] == "pack" and (operation["sub"], operation["group"]) == (0, 1)
    assert (doc_dir / operation["obj"]).is_file() and operation["obj"].startswith("assets/st098_g3")


def test_copy_texture(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = loaded(game, atlas)
    assets_panel = panel(qtbot, workspace)
    pick(assets_panel.section, "98")
    pick(assets_panel.slot_box, "1")
    workspace.tex_target = 0
    assets_panel.sync()
    assert (
        assets_panel.copy_tex.text() == "Copy into slot 0"
        and assets_panel.thumb.pixmap().width() == 96
    )
    assets_panel.copy_tex.click()
    assert workspace.session is not None
    assert workspace.session.ops[-1] == {
        "op": "texture",
        "slot": 0,
        "from": {"stage": 98, "slot": 1},
    }
