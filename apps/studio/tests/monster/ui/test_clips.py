# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from mhfu_live.clips import Played
from mhfu_studio.monster import clip_game, clips
from mhfu_studio.monster.panels.clips import ClipsPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.ui import kit, theme
from mhfu_studio.ui.testing import show_panel


def test_empty(qtbot: Any) -> None:
    panel = show_panel(qtbot, MonsterWorkspace(), ClipsPanel)
    assert panel.pages.currentWidget() is panel.pages.empty and kit.audit(panel) == []


def test_loaded(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = show_panel(qtbot, workspace, ClipsPanel)
    assert panel.pages.currentWidget() is panel.pages.page and kit.audit(panel) == []
    assert panel.table.rowCount() == 2 and panel.count.text() == "2 clips, 1 looping"
    assert not panel.kind_row.isVisibleTo(panel) and panel.notes.isVisibleTo(panel)


def test_travel_fits_a_dock(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = show_panel(qtbot, workspace, ClipsPanel)
    panel.resize(317, 700)
    panel.show()
    table, header = panel.table, panel.table.horizontalHeader()
    assert table.horizontalHeaderItem(3).text() == "Travel" and table.item(0, 2).text().endswith(
        "loop"
    )
    assert header.sectionPosition(3) + header.sectionSize(3) <= table.viewport().width()


def test_pick_name_save(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, show_panel(qtbot, workspace, ClipsPanel)
    assert (
        monster_workspace.doc is not None
        and monster_workspace.scene is not None
        and monster_workspace.viewport is not None
    )
    panel.table.cellClicked.emit(1, 0)
    assert (
        monster_workspace.viewport.clip is not None
        and monster_workspace.viewport.clip.slot == 2
        and monster_workspace.edit_slot == 2
    )
    assert panel.name.text() == "clip_02" and panel.table.currentRow() == 1
    panel.name.setText("strike")
    panel.label.setText("the head comes down")
    panel.apply.click()
    assert monster_workspace.doc.dirty and monster_workspace.doc.manifest.clips["strike"].slot == 2
    assert monster_workspace.scene.clip(2).names == ("strike",)
    panel.studio.save()
    assert not monster_workspace.doc.dirty


def test_outside_pick_shows(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace, panel = workspace, show_panel(qtbot, workspace, ClipsPanel)
    monster_workspace.play_slot(1)
    panel.sync()
    assert panel.table.currentRow() == 0 and panel.name.text() == "walk"


def test_filter(workspace: MonsterWorkspace, qtbot: Any) -> None:
    panel = show_panel(qtbot, workspace, ClipsPanel)
    panel.filter.setText("walk")
    assert workspace.clip_filter == "walk" and panel.table.rowCount() == 1


def test_filler_is_loud(workspace: MonsterWorkspace, qtbot: Any) -> None:
    monster_workspace = workspace
    cov = clips.Coverage(has_source=True)
    cov.slots[1] = clips.SlotCoverage(1, clips.CARRIED, 10, True)
    cov.slots[2] = clips.SlotCoverage(2, clips.FILLER, 6, False)
    monster_workspace._coverage, monster_workspace._vocab = (cov, []), None
    panel = show_panel(qtbot, monster_workspace, ClipsPanel)
    assert panel.filler.isVisibleTo(panel) and "idle copies" in panel.filler.text()
    assert panel.kinds[clips.FILLER][1].text() == "1 idle copy"
    assert not panel.kinds[clips.HOST][1].isVisibleTo(panel), "a kind nobody has is not listed"
    item = panel.table.item(1, 0)
    assert item is not None and item.foreground().color() == theme.level("warning")
    assert "idle copy" in item.toolTip()
    panel.filter.setText("idle")
    assert panel.table.rowCount() == 1, "the filter reads the kind's words"
    panel.filter.setText("")
    panel.table.cellClicked.emit(1, 0)
    assert panel.why.property("level") == "warning"


# ---- the Zinogre: every clip of the original by MHP3rd id ----


@pytest.fixture
def zinogre(games: Any, qtbot: Any, zinogre_toml: Path) -> ClipsPanel:
    path = zinogre_toml
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None
    workspace.open(path)
    return show_panel(qtbot, workspace, ClipsPanel)


def ids(panel: ClipsPanel) -> list[str]:
    return [panel.table.item(row, 0).text() for row in range(panel.table.rowCount())]


def test_a_port_from_frontier(espinas: MonsterWorkspace, mhfu_data: Path, qtbot: Any) -> None:
    panel = show_panel(qtbot, espinas, ClipsPanel)
    assert "streams" not in panel.count.text()
    assert panel.table.item(0, 0).toolTip().startswith(f"Frontier clip {ids(panel)[0]}\n")
    panel.filter.setText("stream")
    assert panel.table.rowCount() == 0


def test_every_clip(zinogre: ClipsPanel) -> None:
    panel = zinogre
    assert panel.table.rowCount() == 102 and not panel.table.isColumnHidden(0)
    named = len(panel.workspace.doc.manifest.clips)
    assert panel.count.text() == f"102 clips in 3 streams, {named} named"
    assert kit.audit(panel) == []
    assert ids(panel)[:3] == ["1", "2", "4"] and panel.table.item(101, 1).text() == "56"
    assert panel.table.item(0, 0).toolTip().startswith("MHP3rd clip 1: stream 0, slot 1\n")
    panel.filter.setText("stream 2")
    assert panel.table.rowCount() == 39
    panel.filter.setText("unnamed")
    assert panel.table.rowCount() == 102 - named


def test_name_and_next(zinogre: ClipsPanel) -> None:
    """Return in Shows applies and plays the next clip, its name ready to type over."""
    panel, workspace = zinogre, zinogre.workspace
    panel.table.setCurrentCell(0, 0)
    assert workspace.edit_clip == 1 and panel.name.text() == "clip_01" and panel.anim.value() == 1
    panel.name.setText("idle")
    panel.label.setText("stands and breathes")
    panel.label.returnPressed.emit()
    idle = workspace.doc.manifest.clips["idle"]
    assert (idle.slot, idle.id, idle.label) == (None, 1, "stands and breathes")
    assert workspace.edit_clip == 2 and panel.name.text() == "welcome_howl"
    assert panel.label.text() == "the howling he does when he notices you"
    panel.name.setText("welcome howl")
    panel.label.returnPressed.emit()
    assert workspace.edit_clip == 2 and "not a name" in workspace.message, (
        "a refusal stays on the clip"
    )


def test_place(zinogre: ClipsPanel) -> None:
    panel, workspace = zinogre, zinogre.workspace
    row = ids(panel).index("248")
    panel.table.cellClicked.emit(row, 0)
    assert workspace.edit_clip == 248 and panel.anim.value() == 50
    panel.anim.setValue(7)
    panel.place.click()
    assert workspace.message == "clip 7 anim 7 -> anim 50; clip 248 anim 50 -> anim 7"
    assert (
        panel.table.item(row, 1).text() == "7"
        and workspace.doc.manifest.clips["clip_07"].source == 248
    )


def test_play_in_game(zinogre: ClipsPanel, monkeypatch: pytest.MonkeyPatch) -> None:
    panel, workspace, sent = zinogre, zinogre.workspace, []

    def force(session: object, entry: int, species: int | None) -> clip_game.Held:
        sent.append((entry, species))
        return clip_game.Held(3, Played(entry, (), True, False, 0.1, (1, 0)))

    monkeypatch.setattr(clip_game, "force", force)
    workspace.game_session = lambda: nullcontext(None)  # type: ignore[assignment,arg-type,return-value]
    panel.table.cellClicked.emit(ids(panel).index("248"), 0)
    panel.in_game.click()
    assert sent == [(50, 75)] and workspace.message.startswith(
        "anim 50 held on monster 3 until Release"
    )


def test_turn_and_new_move(carried: MonsterWorkspace, qtbot: Any) -> None:
    workspace, panel = carried, show_panel(qtbot, carried, ClipsPanel)
    panel.table.cellClicked.emit(0, 0)
    assert panel.turn_label.text() == "Turn (own)" and panel.turn.value() == 0.0
    assert not panel.own_turn.isEnabled() and kit.audit(panel) == []
    panel.turn.setValue(-90.0)
    assert workspace.manifest is not None and workspace.manifest.clips["walk"].turn == -90.0
    assert panel.turn_label.text() == "Turn" and panel.own_turn.isEnabled()
    panel.own_turn.click()
    assert workspace.manifest.clips["walk"].turn is None
    panel.gizmo.click()
    assert not workspace.turn.shown
    panel.new_move.click()
    assert (
        workspace.move == "walk"
        and workspace.own_move() is not None
        and workspace.take_focus() == "Moves"
    )
