# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu_studio.monster.panels.hitboxes import HitboxesPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton


def build(workspace: MonsterWorkspace, qtbot: Any) -> HitboxesPanel:
    studio = Studio([workspace])
    panel = HitboxesPanel(workspace, studio)
    qtbot.addWidget(panel)
    studio.listen(panel.sync)
    panel.sync()
    return panel


def on_port(workspace: MonsterWorkspace, qtbot: Any, set_index: int = 2) -> HitboxesPanel:
    """The port's hitboxes shown, set `set_index` picked."""
    panel = build(workspace, qtbot)
    qtbot.mouseClick(panel.source.buttons["port"], Qt.MouseButton.LeftButton)
    panel.draw.click()
    panel.sets.picked.emit(set_index)
    return panel


def test_empty(qtbot: Any) -> None:
    panel = build(MonsterWorkspace(), qtbot)
    assert panel.pages.currentWidget() is panel.pages.empty and kit.missing_tips(panel) == []


def test_host_sets(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = build(workspace, qtbot)
    assert kit.missing_tips(panel) == [] and panel.sets.rowCount() == 4
    assert panel.to_port.isVisibleTo(panel) and not panel.edit_box.isVisibleTo(panel)
    assert "measured" in panel.join.text() and not panel.join.isVisibleTo(panel)
    panel.more.set_open(True)
    assert panel.join.isVisibleTo(panel) and kit.missing_tips(panel) == []


def test_edit_hitbox_and_undo(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = on_port(workspace, qtbot)
    assert workspace.doc is not None and workspace.viewport is not None
    assert workspace.viewport.attacks is not None and workspace.selected_set == 2
    assert panel.vols.rowCount() == 1
    panel.vols.cellClicked.emit(0, 0)
    assert workspace.selected_attack_volume == 0 and panel.edit_box.isVisibleTo(panel)
    assert panel.shared.isVisibleTo(panel) and "native Tigrex" in panel.shared.text()
    panel.form.radius.setValue(60.0)
    assert workspace.doc.dirty and workspace.doc.manifest.hitboxes[0].radius == 60.0
    assert (
        workspace.viewport.attacks.volumes[0].radius == 60.0
        and panel.vols.item(0, 0).text() == "0 *"
    )
    panel.studio.undo()  # the window's Edit > Undo
    assert workspace.doc.manifest.hitboxes[0].radius == 30.0 and panel.form.radius.value() == 30.0
    next(button for button in panel.form.findChildren(QPushButton) if button.text() == "×2").click()
    assert workspace.doc.manifest.hitboxes[0].radius == 60.0
    workspace.viewport.select_joint(1)
    panel.sync()
    panel.form.joint.click()
    assert workspace.doc.manifest.hitboxes[0].bone == 1
    panel.studio.save()
    assert not workspace.doc.dirty


def test_offset_and_capsule(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = on_port(workspace, qtbot)
    assert workspace.doc is not None
    panel.vols.picked.emit(0)
    panel.form.offset.boxes[1].setValue(25.0)
    assert workspace.doc.manifest.hitboxes[0].offset == [0.0, 25.0, 0.0]
    qtbot.mouseClick(panel.form.shape.buttons["capsule"], Qt.MouseButton.LeftButton)
    hitbox = workspace.doc.manifest.hitboxes[0]
    assert (
        hitbox.shape == "capsule"
        and hitbox.far == [0.0, 0.0, 200.0]
        and panel.form.far.isVisibleTo(panel)
    )


def test_adopt_an_empty_set(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = on_port(workspace, qtbot, 3)
    assert workspace.doc is not None
    assert panel.set_hint.isVisibleTo(panel) and "none of yours yet" in panel.set_hint.text()
    assert panel.adopt_set.isVisibleTo(panel)
    panel.adopt_set.click()
    assert [hitbox.set for hitbox in workspace.doc.manifest.hitboxes] == [
        2,
        3,
    ] and panel.vols.rowCount() == 1


def test_levers(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = on_port(workspace, qtbot)
    assert workspace.doc is not None
    assert panel.records.rowCount() == 1 and panel.records.item(0, 1).text() == "40"  # type: ignore[union-attr]
    panel.records.item(0, 2).setText("0x20")  # type: ignore[union-attr]
    assert workspace.doc.manifest.attacks[0].element == 0x20
    panel.records.item(0, 1).setText("64")  # type: ignore[union-attr]
    assert workspace.doc.manifest.attacks[0].power is None
    panel.records.setCurrentCell(0, 0)
    panel.to_host.click()
    assert workspace.doc.manifest.attacks == []


def test_move_sets_and_keep_only(workspace: MonsterWorkspace, qtbot: Any) -> None:
    workspace.select_pair(1, 4)
    panel = on_port(workspace, qtbot)
    assert workspace.doc is not None and panel.move_only.isVisibleTo(panel)
    assert not panel.adopt_pair.isVisibleTo(panel), "yours has hitboxes: copying again is in More"
    panel.more.set_open(True)
    assert panel.adopt_pair.isVisibleTo(panel)
    panel.sets.picked.emit(2)  # unpick
    panel.adopt_pair.click()
    assert [hitbox.set for hitbox in workspace.doc.manifest.hitboxes] == [2, 2]
    workspace.select_set(2)
    workspace.select_attack_volume(1)
    panel.sync()
    assert panel.vols.currentRow() == 1 and panel.form.bone.value() == 1
    panel.keep.click()
    assert len(workspace.doc.manifest.hitboxes) == 1 and workspace.selected_attack_volume == 0


def test_export_and_deploy(
    workspace: MonsterWorkspace, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = on_port(workspace, qtbot)
    mods = tmp_path / "mods"
    mods.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(MonsterWorkspace, "mods_dir", staticmethod(lambda: mods))
    panel.sync()
    assert panel.send.send.isEnabled() and not panel.send.hint.isVisibleTo(panel)
    panel.send.send.click()
    assert (mods / "t_hit.lua").is_file() and not (tmp_path / "t_hit.lua").exists()
    assert workspace.message.startswith("sent t_hit.lua")


def test_push(workspace: MonsterWorkspace, qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from mhfu.live import rig

    monkeypatch.setenv("MHFU_LANE", "9")
    monkeypatch.setattr(rig, "running", lambda launcher: False)
    panel = on_port(workspace, qtbot)
    assert panel.push.push.isEnabled() and not panel.push.hint.isVisibleTo(panel)
    panel.push.push.click()
    assert (
        workspace.message
        == "push failed: no game attached: no PPSSPP with its debugger runs on lane 9"
    )
    workspace.intel_cache[75] = None
    panel.sync()
    assert not panel.push.push.isEnabled() and "cannot push" in panel.push.hint.text()


def test_no_intel_says_why(workspace: MonsterWorkspace, qtbot: Any) -> None:
    workspace.intel_cache.pop(75)
    panel = build(workspace, qtbot)
    text = panel.no_intel.text()
    assert text.startswith("No attack data for Tigrex (em75): no MHFU extraction found")
    assert "survey" not in text


def test_start_from_the_base(workspace: MonsterWorkspace, qtbot: Any) -> None:
    assert workspace.doc is not None
    workspace.select_pair(1, 4)
    workspace.doc.edit(lambda port_manifest: setattr(port_manifest, "hitboxes", []))
    panel = build(workspace, qtbot)
    assert panel.start_box.isVisibleTo(panel) and panel.adopt_pair.isVisibleTo(panel)
    panel.adopt_pair.click()
    assert [hitbox.set for hitbox in workspace.doc.manifest.hitboxes] == [2, 2]
    assert not panel.start_box.isVisibleTo(panel)
