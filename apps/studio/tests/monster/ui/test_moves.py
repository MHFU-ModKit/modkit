# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import threading
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from mhfu_port.behaviour import KINDS
from mhfu_port.manifest import Steer
from mhfu_studio.monster.errands import Errand
from mhfu_studio.monster.panels.moves import MovesPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from mhfu_studio.ui.testing import show_panel

from ..conftest import until_done

make = partial(show_panel, cls=MovesPanel, size=(460, 900))


@pytest.fixture
def panel(qtbot: Any, workspace: MonsterWorkspace) -> MovesPanel:
    workspace.play_slot(1)
    return make(qtbot, workspace)


def rows(panel: MovesPanel) -> list[list[str]]:
    table = panel.table
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def test_empty(qtbot: Any) -> None:
    panel = make(qtbot, MonsterWorkspace())
    assert panel.pages.currentWidget() is panel.no_scene and kit.audit(panel) == []


def test_new_from_the_clip_on_screen(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    assert rows(panel) == [["charge", "(1,4)", "walk", "the action's"]]
    assert not panel.editor.isVisible() and kit.audit(panel) == []
    panel.new.click()
    assert workspace.move == "walk" and rows(panel)[1] == ["walk", "own move", "walk", "·"]
    assert panel.editor.isVisible() and panel.own_body.isVisible()
    assert panel.title.text() == "walk · own move" and not panel.play_clip.isVisible()
    assert kit.audit(panel) == []


def test_fields(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.new.click()
    panel.length.setValue(40)
    panel.hub.click()
    panel.sub.setValue(7)
    panel.host_attacks.click()
    panel.after.activated.emit(panel.after.findData("charge"))
    move = workspace.own_move()
    assert move is not None and (move.length, move.carrier, move.host_attacks, move.after) == (
        40,
        (0, 7),
        True,
        "charge",
    ), "the carrier starts at the base monster's first hub"
    panel.length.setValue(0)
    panel.hub.click()
    move = workspace.own_move()
    assert move is not None and (move.length, move.carrier) == (None, None)
    assert panel.length.text() == "until the clip ends" and not panel.main.isEnabled()


def test_steer(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.new.click()
    assert not panel.angle.isVisible() and not panel.rate.isVisible()
    panel.turn.buttons["fixed"].click()
    assert panel.angle.isVisible() and panel.frames.value() == 5
    panel.angle.setValue(90.0)
    panel.walls.click()
    panel.dir.setValue(180.0)
    move = workspace.own_move()
    assert move is not None
    assert move.steer == Steer("fixed", angle=90.0, frames=5, walls=False, dir=180.0)
    panel.turn.buttons["hunter"].click()
    assert panel.rate.isVisible() and not panel.angle.isVisible()
    assert panel.rate.text() == "the charge's"
    panel.rate.setValue(64)
    assert workspace.own_move().steer.rate == 64  # type: ignore[union-attr]


def test_an_aim_move_shows_and_round_trips(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.new.click()
    aim = panel.turn.buttons["aim"]
    assert not aim.isEnabled(), "no code turn: the game would refuse it"
    assert "target" in panel.turn.buttons["hunter"].toolTip() and "target" in aim.toolTip()
    name, turn = workspace.move, [0, 2048, 4096]  # a derivation gives the move its code turn
    assert name is not None and workspace.doc is not None
    workspace.doc.edit(
        lambda port_manifest: setattr(port_manifest.moves[name], "code_turn", list(turn))
    )
    workspace.set_steer(turn="aim")
    panel.sync()
    assert panel.turn.value == "aim" and aim.isChecked() and aim.isEnabled()
    assert not panel.rate.isVisible() and not panel.angle.isVisible()
    panel.turn.buttons["hunter"].click()
    move = workspace.own_move()
    assert move is not None and move.steer.turn == "hunter" and not aim.isChecked()
    aim.click()
    move = workspace.own_move()
    assert move is not None and (move.steer.turn, move.steer.rate, move.code_turn) == (
        "aim",
        None,
        turn,
    )
    assert panel.turn.value == "aim" and kit.audit(panel) == []


def test_rename_and_delete(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.new.click()
    panel.name.setText("stomp")
    panel.name.editingFinished.emit()
    assert workspace.move == "stomp" and [row[0] for row in rows(panel)] == ["charge", "stomp"]
    panel.delete.click()
    assert workspace.move is None and [row[0] for row in rows(panel)] == ["charge"]
    assert not panel.editor.isVisible()


def test_attacks_and_findings(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.new.click()
    workspace.next_window_id = 6
    workspace.press_window(0, 2.0)
    workspace.windows.release(5.0)
    workspace.next_window_id = 3
    workspace.press_window(1, 6.0)
    workspace.windows.release(9.0)
    panel.sync()
    assert panel.attacks.item(0).text() == "attack 6: frames 2-5 (power 64, hit group 2)"
    assert panel.attacks.item(1).text() == "attack 3: frames 6-9 (no record)"
    alerts = [widget.text() for widget in panel.found.findChildren(kit.Alert)]
    assert any("has no attack record 3" in alert for alert in alerts) and panel.found.isVisible()
    panel.attacks.picked.emit(0)
    assert workspace.picked_window == 0


def test_a_pair_move_points_to_actions(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.table.picked.emit("charge")
    assert workspace.pair == (1, 4) and workspace.move == "charge"
    assert panel.pair_note.isVisible() and not panel.own_body.isVisible()
    assert "(1,4)" in panel.pair_note.text()


def test_the_behaviour_button_opens_the_tab(panel: MovesPanel, workspace: MonsterWorkspace) -> None:
    panel.behaviour.click()
    assert workspace.take_focus() == "Behaviour" and kit.audit(panel) == []


def test_force_says_what_the_block_says(panel: MovesPanel) -> None:
    assert panel.force.toolTip() == KINDS["force"].tip


def test_play_in_game_waits_for_what_is_on_its_way(
    qtbot: Any, workspace: MonsterWorkspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace.play_slot(1)
    studio, gate = Studio([workspace]), threading.Event()
    panel = make(qtbot, workspace, studio=studio)
    panel.new.click()
    monkeypatch.setattr(workspace, "games", lambda manifest: None)
    monkeypatch.setattr(workspace, "mods_dir", lambda: tmp_path)
    workspace.game_running = lambda: True
    panel.sync()
    assert workspace.move == "walk" and panel.in_game.isEnabled()
    held = Errand("playing walk in the game", "not played", gate.wait, lambda _: "walk plays")
    try:
        studio.act("play", lambda: workspace.errands.start(workspace.workers, held))()
        assert not panel.in_game.isEnabled() and not panel.force.isEnabled()
        assert panel.game_hint.text() == "Play in game: busy: playing walk in the game"
        panel.length.setValue(40)  # the port stays editable meanwhile
        assert workspace.own_move().length == 40  # type: ignore[union-attr]
    finally:
        gate.set()  # a worker left waiting holds the interpreter at exit
    until_done(workspace)
    studio.poll()
    assert studio.message == "walk plays" and panel.in_game.isEnabled()
    assert not panel.game_hint.isVisible()


def test_play_in_game_button(qtbot: Any, workspace: MonsterWorkspace) -> None:
    workspace.play_slot(1)
    panel = make(qtbot, workspace)
    panel.table.picked.emit("charge")
    assert not panel.in_game.isEnabled() and "rides the base monster's" in panel.game_hint.text()
    panel.new.click()
    assert not panel.in_game.isEnabled() and "nothing to build" in panel.game_hint.text()
    assert not panel.force.isEnabled() and '"!"' in panel.force.toolTip()
    played: list[bool] = []
    workspace.play_move_blocker = lambda: None  # type: ignore[method-assign]
    workspace.play_move_in_game = played.append  # type: ignore[method-assign,assignment]
    shown_panel = make(qtbot, workspace)
    assert (
        shown_panel.in_game.isEnabled()
        and shown_panel.force.isEnabled()
        and not shown_panel.game_hint.isVisible()
    )
    shown_panel.in_game.click()
    shown_panel.force.click()
    shown_panel.in_game.click()
    assert played == [False, True]
