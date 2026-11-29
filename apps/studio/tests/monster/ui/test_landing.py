# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A finding clicked lands on the Clips, Parts or Hitboxes control that fixes it."""

from typing import Any

from mhfu_port.manifest import Hitbox, Hurtbox
from mhfu_studio.monster import validate
from mhfu_studio.monster.panels.clips import ClipsPanel
from mhfu_studio.monster.panels.hitboxes import HitboxesPanel
from mhfu_studio.monster.panels.parts import PartsPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.findings import Finding
from mhfu_studio.shell.studio import Studio


def shown(cls: Any, workspace: MonsterWorkspace, qtbot: Any) -> Any:
    panel = cls(workspace, Studio([workspace]))
    qtbot.addWidget(panel)
    panel.resize(320, 260)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    return panel


def finding(workspace: MonsterWorkspace, code: str) -> Finding:
    assert workspace.doc is not None
    return next(finding for finding in workspace.doc.findings() if finding.code == code)


def test_an_unnamed_part_lands_on_its_name(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    found_finding = finding(monster_workspace, "HURTBOX_PART_UNNAMED")
    assert found_finding.target == ("hurtbox", 1) and found_finding.focus == validate.PART_NAME
    panel = shown(PartsPanel, monster_workspace, qtbot)
    monster_workspace.reveal(found_finding.target, found_finding.focus)
    assert monster_workspace.take_focus() == "Parts" and monster_workspace.selected_part == 2
    panel.sync()
    assert monster_workspace.landing == "" and panel.name_row.isVisibleTo(panel)
    qtbot.waitUntil(lambda: panel.focusWidget() is panel.part_name)


def test_a_part_0_hurtbox_lands_on_part_0(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    assert monster_workspace.part_session is not None and monster_workspace.doc is not None
    index = monster_workspace.part_session.add_volume(Hurtbox(bone=1, radius=5.0, part=0))
    finding = next(
        finding
        for finding in monster_workspace.doc.findings()
        if finding.target == ("hurtbox", index)
    )
    assert finding.code == "HURTBOX_PART_UNNAMED"
    shown(PartsPanel, monster_workspace, qtbot)
    monster_workspace.reveal(finding.target, finding.focus)
    assert monster_workspace.take_focus() == "Parts" and monster_workspace.selected_part == 0


def test_a_group_over_capacity_lands_on_its_row(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    sess = monster_workspace.attack_session
    assert sess is not None
    for _ in range(2):
        sess.add_volume(Hitbox(bone=1, radius=5.0, set=2))
    found_finding = finding(monster_workspace, "HITBOX_OVER_CAPACITY")
    assert found_finding.target == ("set", 2) and found_finding.focus == validate.HIT_GROUP
    panel = shown(HitboxesPanel, monster_workspace, qtbot)
    monster_workspace.reveal(found_finding.target, found_finding.focus)
    assert monster_workspace.selected_set == 2 and monster_workspace.attacks_source == "port"
    panel.sync()
    row = panel.sets.currentRow()
    assert row >= 0 and panel.sets.item(row, 0).text() == "2"
    qtbot.waitUntil(lambda: panel.focusWidget() is panel.sets)


def test_an_empty_attack_opens_more(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    assert monster_workspace.attack_session is not None
    monster_workspace.attack_session.set_attack(7, power=None)
    found_finding = finding(monster_workspace, "ATTACK_EMPTY")
    panel = shown(HitboxesPanel, monster_workspace, qtbot)
    monster_workspace.reveal(found_finding.target, found_finding.focus)
    assert monster_workspace.selected_set == 3, "the base monster's group for attack 7"
    panel.sync()
    assert panel.more.toggle.isChecked() and panel.records.rowCount() == 1
    qtbot.waitUntil(lambda: panel.focusWidget() is panel.records)


def test_a_joint_off_the_rig_lands_on_the_joint(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    found_finding = finding(monster_workspace, "HURTBOX_BONE_RANGE")
    panel = shown(PartsPanel, monster_workspace, qtbot)
    monster_workspace.reveal(found_finding.target, found_finding.focus)
    panel.sync()
    assert panel.form_box.isVisibleTo(panel)
    qtbot.waitUntil(lambda: panel.focusWidget() is panel.form.bone)


def test_a_clip_finding_lands_on_its_name(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    panel = shown(ClipsPanel, monster_workspace, qtbot)
    monster_workspace.reveal(("clips", "walk"), validate.CLIP_NAME)
    assert monster_workspace.take_focus() == "Clips" and monster_workspace.edit_slot == 1
    panel.sync()
    assert monster_workspace.landing == "" and panel.name.text() == "walk"
    qtbot.waitUntil(lambda: panel.focusWidget() is panel.name)
