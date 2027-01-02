# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The modder's own combos on the Table page, and the editor of their steps."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from mhfu_ai_script import edit
from mhfu_ai_script.testing import program_of
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import CombatPage
from mhfu_studio.monster.panels.combo_editor import ComboEditor, Playable
from mhfu_studio.monster.workspace import MonsterWorkspace, PortBrain
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QListWidget

from .test_brain_table import (  # noqa: F401 (fixtures)
    CLOSE,
    NEAR,
    Typing,
    cells,
    column,
    end,
    enter,
    enter_share,
    fight_ws,
    held_splice,
    port_page,
    port_ws,
    spliced,
    typing,
    typing_on,
)

MOVES = [
    Playable("1,1", "bite (move 1-1)", (1, 1)),
    Playable("2,1", "roar (move 2-1)", (2, 1)),
    Playable("2,2", "rock throw (move 2-2)", (2, 2)),
]


def listed(box: QListWidget) -> list[str]:
    return [box.item(row).text() for row in range(box.count())]


# ---- the editor ------------------------------------------------------------------------------- #


@pytest.fixture
def steps(qtbot: Any) -> ComboEditor:
    editor = ComboEditor()
    qtbot.addWidget(editor)
    editor.start("mine", ("1,1", "2,1"), MOVES, str.upper, about="", kept=True)
    editor.show()
    return editor


def result(qtbot: Any, editor: ComboEditor) -> list[Any]:
    with qtbot.waitSignal(editor.saved) as got:
        editor.save.click()
    return list(got.args)


def test_steps_move_and_go(qtbot: Any, steps: ComboEditor) -> None:
    assert listed(steps.steps) == ["1. 1,1", "2. 2,1"]
    assert (steps.earlier.isEnabled(), steps.later.isEnabled()) == (True, False)
    steps.earlier.click()
    assert result(qtbot, steps) == ["mine", ("2,1", "1,1")]
    assert (steps.earlier.isEnabled(), steps.later.isEnabled()) == (False, True)
    steps.later.click()
    steps.out.click()
    assert result(qtbot, steps) == ["mine", ("1,1",)]
    steps.out.click()
    assert listed(steps.steps) == ["No steps yet"]
    buttons = (steps.earlier, steps.later, steps.out, steps.save)
    assert not any(button.isEnabled() for button in buttons)


def test_a_move_is_found_and_added(qtbot: Any, steps: ComboEditor) -> None:
    steps.steps.setCurrentRow(0)
    qtbot.keyClicks(steps.wanted, "Rock")
    assert listed(steps.moves) == ["rock throw (move 2-2)"]
    qtbot.keyClick(steps.wanted, Qt.Key.Key_Return)
    assert result(qtbot, steps)[1] == ("1,1", "2,2", "2,1")
    assert steps.steps.currentRow() == 1
    steps.wanted.setText("nothing is called this")
    assert not steps.add.isEnabled() and listed(steps.moves) == ["No move is called that"]
    qtbot.keyClick(steps.wanted, Qt.Key.Key_Return)
    steps.wanted.clear()
    steps.moves.itemDoubleClicked.emit(steps.moves.item(0))
    assert result(qtbot, steps)[1] == ("1,1", "2,2", "1,1", "2,1")


def test_a_move_goes_in_front_of_the_ending(qtbot: Any) -> None:
    editor = ComboEditor()
    qtbot.addWidget(editor)
    editor.start("mine", ("1,1", "2,1", "end base"), MOVES, str.upper, about="", kept=True)
    assert editor.steps.currentRow() == 1 and not editor.later.isEnabled()
    for selected, made in ((1, 2), (3, 3)):
        editor.steps.setCurrentRow(selected)
        editor.wanted.setText("rock")
        editor.add.click()
        assert editor.steps.currentRow() == made
    assert result(qtbot, editor)[1] == ("1,1", "2,1", "2,2", "2,2", "end base")
    editor.steps.setCurrentRow(4)
    assert not editor.earlier.isEnabled() and not editor.later.isEnabled()


# ---- on the page ------------------------------------------------------------------------------ #


def names(page: CombatPage) -> list[str]:
    return [line[0] for line in cells(page)]


def own_row(page: CombatPage, name: str) -> int:
    return next(at for at, text in enumerate(names(page)) if text.startswith(f"{name}:"))


def combos(panel: BrainPanel) -> dict[str, tuple[str, ...]]:
    return dict(panel.workspace.table_combos(75))


def make_combo(qtbot: Any, page: CombatPage, name: str, *wanted: str) -> None:
    page.new_combo.click()
    page.editor.name.setText(name)
    for text in wanted:
        page.editor.wanted.setText(text)
        qtbot.keyClick(page.editor.wanted, Qt.Key.Key_Return)
    page.editor.save.click()


def test_a_new_combo_is_a_row_to_type_in(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    before = len(names(page))
    page.new_combo.click()
    assert page.editor.isVisible() and page.editor.name.text() == "my combo 1"
    assert not page.editor.remove.isVisible() and not page.editor.save.isEnabled()
    page.editor.left.emit()
    assert page.editor.isHidden()
    make_combo(qtbot, page, "slam", "3-0", "1-2")
    assert page.editor.isHidden() and combos(typing) == {"slam": ("3,0", "1,2")}
    qtbot.waitUntil(lambda: len(names(page)) == before + 1)
    row = own_row(page, "slam")
    assert cells(page)[row][1:] == [""] * (page.table.columnCount() - 1)
    assert page.table.currentRow() == row
    enter_share(qtbot, page, row, CLOSE, "25")

    def seen() -> tuple[str, str]:
        cell = page.table.cell(own_row(page, "slam"), CLOSE)
        return ("", "") if cell is None else (cell.state, cell.was)

    qtbot.waitUntil(lambda: seen() == ("set", "new here"))
    row = own_row(page, "slam")
    assert cells(page)[row][CLOSE] == "25%" and len(names(page)) == before + 1
    assert page.table.currentRow() == row


def test_one_of_the_games_becomes_an_own(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    row = next(at for at, line in enumerate(cells(page)) if line[NEAR] == "100%")
    page.table.selectRow(row)
    page.change_combo.click()
    editor = page.editor
    assert "becomes a combo of your own" in editor.about.text()
    assert len(listed(editor.steps)) == 1 and "move 1-2" in listed(editor.steps)[0]
    editor.wanted.setText("3-0")
    editor.add.click()
    editor.save.click()
    assert combos(typing) == {"my combo 1": ("1,2", "3,0")}
    qtbot.waitUntil(lambda: any(name.startswith("my combo 1:") for name in names(page)))
    lines = cells(page)
    made = own_row(page, "my combo 1")
    assert (lines[made][CLOSE], lines[made][NEAR]) == ("50%", "100%")
    old = next(at for at, line in enumerate(lines) if at != made and "1-2" in line[0])
    assert (lines[old][CLOSE], lines[old][NEAR]) == ("0%", "0%")
    doc = typing.workspace.species_doc
    assert doc is not None
    doc.undo()
    assert not doc.dirty and not doc.can_undo()


def test_an_own_combo_is_changed_and_removed(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    make_combo(qtbot, page, "slam", "3-0")
    qtbot.waitUntil(lambda: any(name.startswith("slam:") for name in names(page)))
    enter_share(qtbot, page, own_row(page, "slam"), CLOSE, "25")
    qtbot.waitUntil(lambda: cells(page)[own_row(page, "slam")][CLOSE] == "25%")
    page.change_combo.click()
    assert page.editor.name.text() == "slam" and page.editor.remove.isVisible()
    page.editor.name.setText("jump")
    page.editor.save.click()
    qtbot.waitUntil(lambda: any(name.startswith("jump:") for name in names(page)))
    assert cells(page)[own_row(page, "jump")][CLOSE] == "25%" and combos(typing) == {
        "jump": ("3,0",)
    }
    assert page.table.currentRow() == own_row(page, "jump")
    page.change_combo.click()
    page.editor.remove.click()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert combos(typing) == {} and not any(name.startswith("jump:") for name in names(page))


def test_the_editor_says_why_not_and_keeps_the_steps(
    qtbot: Any,
    typing: BrainPanel,  # noqa: F811
) -> None:
    page = typing.combat
    make_combo(qtbot, page, "slam", "3-0")
    make_combo(qtbot, page, "slam", "1-2")
    assert page.editor.isVisible() and "is called slam already" in page.editor.why.text()
    assert len(listed(page.editor.steps)) == 1 and combos(typing) == {"slam": ("3,0",)}
    page.sheets.setCurrentItem(page.sheets.itemBelow(page.sheets.currentItem()))
    assert page.editor.isHidden()


def test_a_locked_column_keeps_the_games_combo(typing_on: Typing) -> None:  # noqa: F811
    near = edit.random([(16, [enter(1, 1)]), (16, [enter(1, 3)])])
    case = edit.switch("switch_range", cases=[([enter(1, 1)],), ([near],)])
    panel = typing_on(program_of({"base_0": [case, end()]}, row=75))
    page = panel.combat
    page.table.selectRow(names(page).index("move 1-1"))
    page.change_combo.click()
    assert "; not where " in page.editor.about.text()
    page.editor.save.click()
    (held,) = [panel.workspace.species_doc.brainfile.edits(75)]
    assert held is not None and [list(one.shares.values()) for one in held.cells.values()] == [
        [0, 16]
    ]


def test_a_call_that_asks_is_a_step_that_says_what_it_does(typing_on: Typing) -> None:  # noqa: F811
    asks = edit.if_("if_latch", then=[enter(1, 1)], else_=[enter(1, 2)])
    bodies = {
        "base_0": [edit.random([(16, [edit.insn("call", 0), enter(3, 3)]), (16, [end()])]), end()],
        "call_0": [asks, edit.insn("end", 1)],
    }
    lists = {"h0": {"base": ["base_0"], "call": ["call_0"]}}
    page = typing_on(program_of(bodies, lists, row=75)).combat
    page.table.selectRow(next(at for at, name in enumerate(names(page)) if "3-3" in name))
    page.change_combo.click()
    first, second = listed(page.editor.steps)
    assert "move 1-1 | move 1-2" in first and second == "2. move 3-3"


def test_a_combo_that_asks_is_not_changed(typing_on: Typing) -> None:  # noqa: F811
    asks = edit.if_("if_latch", then=[enter(1, 1)], else_=[enter(1, 3)])
    draws = edit.random([(16, [asks]), (16, [enter(1, 2)])])
    page = typing_on(program_of({"base_0": [draws, end()]}, row=75)).combat
    row = next(at for at, name in enumerate(names(page)) if "|" in name)
    page.table.selectRow(row)
    page.change_combo.click()
    assert page.editor.isHidden() and "decides on its way" in page.cell.text()


def test_a_move_is_shown_while_the_mouse_is_on_it(
    qtbot: Any,
    typing: BrainPanel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = typing.combat
    asked = []
    monkeypatch.setattr(page.preview, "ask", lambda row, pair, near, **more: asked.append(pair))
    page.new_combo.click()
    moves = page.editor.moves
    item = moves.item(1)
    middle = moves.visualItemRect(item).center()
    qtbot.mouseMove(moves.viewport(), QPoint(middle.x(), middle.y() - 1))
    qtbot.mouseMove(moves.viewport(), middle)
    moves.itemEntered.emit(item)
    assert asked and asked[-1] == item.data(Qt.ItemDataRole.UserRole).pair


def test_a_port_s_combo_plays_its_own_moves(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    ready, held = held_splice()
    page = port_page(qtbot, port_ws, held).combat
    ready.clear()
    make_combo(qtbot, page, "slam", "spin", "1-2")
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    assert port_ws.manifest.brain.combo == {"slam": ["spin", "1,2"]}
    enter_share(qtbot, page, own_row(page, "slam"), CLOSE, "25")
    ready.set()
    qtbot.waitUntil(lambda: cells(page)[own_row(page, "slam")][CLOSE] == "25%")
    ((_, changed),) = port_ws.manifest.brain.cells.items()
    assert changed["slam"] == 8
    page.table.selectRow(own_row(page, "slam"))
    page.change_combo.click()
    assert listed(page.editor.steps) == ["1. spin", "2. move 1-2"]


def test_the_steps_of_a_port_go_by_its_own_names(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    def splice(manifest: Any, games: Any) -> PortBrain:
        return dataclasses.replace(spliced(manifest, games), moves={"hug": ("1,2",)})

    page = port_page(qtbot, port_ws, splice).combat
    page.table.selectRow(names(page).index("move 1-2"))
    page.change_combo.click()
    assert listed(page.editor.steps) == ["1. hug"]


def test_a_port_s_combo_that_cannot_be_played(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    assert isinstance(port_ws.doc, PortDocument)
    port_ws.doc.edit(lambda manifest: setattr(manifest.brain, "combo", {"bad": ["bite"]}))
    page = port_page(qtbot, port_ws).combat
    assert page.misfit_bar.isVisible() and "'bad'" in page.misfits.text()
    page.drop_misfits.click()
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    assert port_ws.manifest.brain.combo == {}


def test_steps_of_a_script_that_changed_meanwhile_are_not_saved(
    qtbot: Any,
    typing: BrainPanel,  # noqa: F811
) -> None:
    page = typing.combat
    page.table.selectRow(next(at for at, line in enumerate(cells(page)) if line[NEAR] == "100%"))
    page.change_combo.click()
    arm = page._edited.columns[0][1][0]
    more = brain_edit.insert(brain_edit.Place.start(arm), [enter(3, 3)])
    page.studio.act("insert", lambda: typing.workspace.edit_brain(more, 75))()
    qtbot.waitUntil(lambda: any("3-3" in name for name in names(page)))
    page.editor.save.click()
    assert "has changed since" in page.editor.why.text() and combos(typing) == {}


def test_an_ending_goes_by_the_chances_of_the_game(qtbot: Any, typing_on: Typing) -> None:  # noqa: F811
    arms = [(20, [enter(1, 1), end()]), (12, [enter(1, 2), edit.insn("end", 3)])]
    lists = {"h0": {"base": ["base_0"], "ret": ["base_0"]}}
    page = typing_on(program_of({"base_0": [edit.random(arms), end()]}, lists, row=75)).combat
    row = next(at for at, name in enumerate(names(page)) if "1-2" in name)
    enter_share(qtbot, page, row, 1, "75")
    qtbot.waitUntil(lambda: column(page, 1) == ["25%", "75%"])
    page.table.selectRow(row)
    page.change_combo.click()
    assert len(listed(page.editor.steps)) == 2, "the move, and the ending most did not have"
