# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

from mhfu_port.manifest import Part
from mhfu_studio.monster.panels.parts import PartsPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import Qt


def build(workspace: MonsterWorkspace, qtbot: Any) -> PartsPanel:
    studio = Studio([workspace])
    panel = PartsPanel(workspace, studio)
    qtbot.addWidget(panel)
    studio.listen(panel.sync)
    panel.sync()
    return panel


def on_port(workspace: MonsterWorkspace, qtbot: Any) -> PartsPanel:
    panel = build(workspace, qtbot)
    qtbot.mouseClick(panel.source.buttons["port"], Qt.MouseButton.LeftButton)
    panel.draw.click()
    return panel


def test_empty(qtbot: Any) -> None:
    panel = build(MonsterWorkspace(), qtbot)
    assert panel.pages.currentWidget() is panel.pages.empty and kit.missing_tips(panel) == []


def test_host_tables(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = build(workspace, qtbot)
    assert kit.missing_tips(panel) == [] and panel.parts.rowCount() == 8
    assert not panel.provenance.isVisibleTo(panel) and panel.to_port.isVisibleTo(panel)
    panel.more.set_open(True)
    assert panel.provenance.isVisibleTo(panel) and kit.missing_tips(panel) == []
    assert "base monster's, read only" in panel.grid_head.text() and not panel.form_box.isVisibleTo(
        panel
    )


def test_edit_volume_and_undo(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, on_port(workspace, qtbot)
    assert (
        monster_workspace.doc is not None
        and monster_workspace.viewport is not None
        and monster_workspace.viewport.hitboxes is not None
    )
    panel.vols.cellClicked.emit(0, 0)
    assert monster_workspace.selected_volume == 0 and panel.form_box.isVisibleTo(panel)
    panel.form.radius.setValue(30.0)
    assert (
        monster_workspace.doc.dirty and monster_workspace.doc.manifest.hurtboxes[0].radius == 30.0
    )
    assert (
        monster_workspace.viewport.hitboxes.volumes[0].radius == 30.0
        and panel.vols.item(0, 0).text() == "0 *"
    )
    panel.studio.undo()  # the window's Edit > Undo
    assert (
        monster_workspace.doc.manifest.hurtboxes[0].radius == 9.0
        and panel.form.radius.value() == 9.0
    )
    panel.part_box.setValue(3)
    assert monster_workspace.doc.manifest.hurtboxes[0].part == 3


def test_orphans_warn(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = on_port(workspace, qtbot)
    assert panel.orphans.isVisibleTo(panel) and "(40)" in panel.orphans.text()


def test_grid_adopt_and_edit(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    assert monster_workspace.doc is not None
    assert panel.adopt_grid.isVisibleTo(panel) and not panel.shared.isVisibleTo(panel)
    panel.adopt_grid.click()
    assert (
        monster_workspace.parts_source == "port"
        and len(monster_workspace.doc.manifest.hitzones) == 1
    )
    assert panel.shared.isVisibleTo(panel) and "native Tigrex" in panel.shared.text()
    assert "again" in panel.adopt_grid.text() and not panel.adopt_grid.isVisibleTo(panel)
    item = panel.grid.item(2, 0)
    assert item is not None and item.flags() & Qt.ItemFlag.ItemIsEditable
    item.setText("77")
    assert monster_workspace.doc.manifest.hitzones[0].rows[2][0] == 77
    panel.grid.setCurrentCell(3, 0)
    panel.max_row.click()
    assert monster_workspace.doc.manifest.hitzones[0].rows[3][:4] == [3, 255, 255, 255]


def test_name_part(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    assert monster_workspace.doc is not None
    panel.parts.cellClicked.emit(2, 0)
    assert monster_workspace.selected_part == 2 and panel.name_row.isVisibleTo(panel)
    panel.part_name.setText("body")
    panel.name_button.click()
    assert monster_workspace.doc.manifest.parts["body"].index == 2


def test_outside_pick_shows(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, on_port(workspace, qtbot)
    monster_workspace.select_volume(1)
    panel.sync()
    assert panel.vols.currentRow() == 1 and panel.form.bone.value() == 40


def test_adopt_volumes(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    assert monster_workspace.doc is not None
    panel.adopt_vols.click()
    assert len(monster_workspace.doc.manifest.hurtboxes) == 5 and panel.vols.rowCount() == 5


def test_no_intel_says_why(workspace: MonsterWorkspace, qtbot: Any) -> None:
    workspace.intel_cache.pop(75)
    panel = build(workspace, qtbot)
    text = panel.no_intel.text()
    assert panel.no_intel.isVisibleTo(panel) and "start page" in text and "survey" not in text
    assert "Your port still takes" in text


def test_a_bare_pac_has_no_host(qtbot: Any, synthetic_pac: bytes, gl_context: Any) -> None:
    from mhfu_studio.monster.core.scene import Scene

    workspace = MonsterWorkspace()
    workspace.setup(gl_context)
    workspace.load(Scene.from_bytes(synthetic_pac, "t"))
    panel = build(workspace, qtbot)
    assert panel.source.buttons["host"].text() == "No base monster"
    assert "No base monster" in panel.no_intel.text()
    workspace.close()


def severable_tail(workspace: MonsterWorkspace, panel: PartsPanel) -> None:
    assert workspace.doc is not None
    workspace.doc.edit(
        lambda port_manifest: port_manifest.parts.__setitem__("tail", Part(3, severable=True))
    )
    workspace.sync()
    panel.sync()


def test_the_sever_box_is_on_a_severable_part(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    severable_tail(monster_workspace, panel)
    for part, shown in ((3, True), (1, False), (5, False)):  # tail; head, unsevered; unnamed
        panel.parts.cellClicked.emit(part, 0)
        assert (
            monster_workspace.selected_part == part and panel.sever_form.isVisibleTo(panel) == shown
        )
    assert (
        panel.sever.minimum() == 0
        and panel.sever.maximum() == 100
        and kit.missing_tips(panel) == []
    )


def test_sever_below_is_one_undo_step(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    severable_tail(monster_workspace, panel)
    assert monster_workspace.doc is not None
    panel.parts.cellClicked.emit(3, 0)
    assert panel.sever.value() == 0
    panel.sever.setValue(40)
    assert monster_workspace.doc.manifest.parts["tail"].sever_below == 40
    panel.studio.undo()
    assert (
        monster_workspace.doc.manifest.parts["tail"].sever_below is None
        and panel.sever.value() == 0
    )
    panel.sever.setValue(40)
    panel.sever.setValue(0)
    assert monster_workspace.doc.manifest.parts["tail"].sever_below is None
    panel.sever.setValue(30)
    panel.part_name.setText("stump")
    panel.name_button.click()
    assert (
        monster_workspace.doc.manifest.parts["stump"].sever_below == 30
        and panel.sever.value() == 30
    )


def test_a_refused_sever_below_is_reported_and_goes_back(
    workspace: MonsterWorkspace, qtbot: Any
) -> None:
    monster_workspace, panel = workspace, build(workspace, qtbot)
    severable_tail(monster_workspace, panel)
    assert monster_workspace.doc is not None
    panel.parts.cellClicked.emit(1, 0)  # the head: named, not severable
    assert not panel.sever_form.isVisibleTo(panel)
    before = monster_workspace.doc.manifest
    panel.sever.setValue(40)  # as a script or a stale box would
    assert (
        monster_workspace.doc.manifest is before
        and "sever_below goes with severable" in monster_workspace.message
    )
    monster_workspace.doc.edit(
        lambda port_manifest: port_manifest.parts.__setitem__("wing", Part(4, severable=True))
    )
    monster_workspace.sync()
    panel.sync()
    panel.parts.cellClicked.emit(3, 0)
    panel.sever.setValue(50)
    panel.parts.cellClicked.emit(4, 0)
    assert panel.sever_form.isVisibleTo(panel) and panel.sever.value() == 0
    panel.sever.setValue(30)  # the gate holds one
    assert (
        "the gate holds one" in monster_workspace.message
        and monster_workspace.doc.manifest.parts["wing"].sever_below is None
    )
    assert panel.sever.value() == 0
