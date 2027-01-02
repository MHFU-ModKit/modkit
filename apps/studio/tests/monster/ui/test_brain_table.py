# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's Table page over a faked decode, a faked splice, and the real em75 and em01."""

from __future__ import annotations

import dataclasses
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from mhfu.cli import main
from mhfu_ai_script import combat, combat_edit, combat_text, edit, ir, situations
from mhfu_ai_script.build import Built
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.editset import EditSet
from mhfu_ai_script.testing import native, program_of
from mhfu_live.script import Step, Trace
from mhfu_port.brain import cells as port_cells
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.brain_game import BUILD, NATIVE, NO_GAME, OTHER, Counted, Target
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.errands import Errand
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import KEY, CombatPage, moves_of
from mhfu_studio.monster.panels.share_table import steps_of
from mhfu_studio.monster.workspace import MonsterWorkspace, PortBrain
from mhfu_studio.shell.workers import Task
from mhfu_studio.ui import kit, theme
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QTreeWidgetItem

from ..conftest import PORT, await_errand
from .test_brain import make, real  # noqa: F401 (a fixture)


def enter(main_id: int, sub: int) -> ir.Insn:
    return edit.insn("enter", main_id, sub, 0)


def end() -> ir.Insn:
    return edit.insn("end", 0)


def fight() -> ir.Block:
    close = edit.random([(16, [enter(1, 1), enter(3, 0)]), (16, [enter(1, 2)])])
    near = edit.random([(32, [enter(1, 2)]), (0, [enter(1, 1), enter(3, 0)])])
    return edit.switch("switch_range", cases=[([close],), ([near],), ([],), ([],), ([],)])


def fighting(row: int = 75) -> ir.Program:
    """A base routine with a sheet for enraged and one for calm, and a special case."""
    enraged = edit.if_("if_enraged", then=[fight()], else_=[fight(), enter(2, 2)])
    routines = {"base_0": [enraged, end()], "base_1": [enter(2, 1), end()]}
    lists = {"base": ["base_0", "base_1"]}
    return program_of(routines, {"h0": lists}, row=row)


@pytest.fixture
def fight_ws(brain_ws: MonsterWorkspace) -> MonsterWorkspace:
    brain_ws.decode_brain = lambda game, row: fighting(row)
    brain_ws.browse_brain(75)
    return brain_ws


def opened(qtbot: Any, workspace: MonsterWorkspace) -> BrainPanel:
    """The panel once its sheets show."""
    panel = make(qtbot, workspace, page="table")
    qtbot.waitUntil(lambda: sheets_shown(panel.combat), timeout=60000)
    return panel


def sheets_shown(page: CombatPage) -> bool:
    return page.pages.currentWidget() is not page.empty and page.sheets.currentItem() is not None


def entries(page: CombatPage) -> list[QTreeWidgetItem]:
    out = []
    for index in range(page.sheets.topLevelItemCount()):
        group = page.sheets.topLevelItem(index)
        assert group is not None
        out += [group.child(child) for child in range(group.childCount())]
    return out


def cells(page: CombatPage) -> list[list[str]]:
    table = page.table
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def heads(page: CombatPage) -> list[str]:
    return [
        page.table.horizontalHeaderItem(column).text() for column in range(page.table.columnCount())
    ]


def test_the_table_is_the_first_page(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    assert panel.view_choice.value == "table"
    assert panel.content.currentWidget() is panel.combat
    assert not panel.tree.isVisible()
    current = panel.combat.sheets.currentItem()
    assert current is entries(panel.combat)[0]
    group = current.parent()
    assert group is not None and group.text(0).startswith("Fight")


def test_the_page_says_what_the_command_says(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    program = fighting()
    model = combat.read(program)
    words = fight_ws.brain_words(75)
    found = combat_text.groups(model, program)
    page = panel.combat
    listed = [item.text(0) for item in entries(page)]
    titles = []
    for group in found:
        titles += combat_text.titles(group, words)[1]
        if group.specials:
            titles.append(f"Special cases ({len(group.specials)})")
    assert listed == titles
    common, _ = combat_text.titles(found[0], words)
    names = combat_text.sheet_names(found, words)
    for index, sheet in enumerate(found[0].sheets):
        page.sheets.setCurrentItem(entries(page)[index])
        said = combat_text.sheet_table(sheet, common, names, words)
        assert heads(page) == ["", *said.heads]
        assert cells(page) == [
            [row.label, *["" if cell.kind == "none" else cell.text for cell in row.cells]]
            for row in said.parts[0].rows
        ]
        assert page.notes.text() == "\n".join(said.notes)


def test_numbers_are_right_aligned_and_nought_is_muted(
    qtbot: Any, fight_ws: MonsterWorkspace
) -> None:
    table = opened(qtbot, fight_ws).combat.table
    zeros = [
        table.item(row, column)
        for row in range(table.rowCount())
        for column in range(1, table.columnCount())
        if table.item(row, column).text() == "0%"
    ]
    assert zeros
    assert all(item.foreground().color() == theme.text(muted=True) for item in zeros)
    assert table.item(0, 1).textAlignment() & Qt.AlignmentFlag.AlignRight
    assert not table.item(0, 0).textAlignment() & Qt.AlignmentFlag.AlignRight


def test_special_cases_are_a_list(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    special = next(item for item in entries(page) if item.text(0).startswith("Special"))
    page.sheets.setCurrentItem(special)
    assert heads(page) == ["When", "Plays", "Routine"]
    assert ["calm", "move 2-2", "base_0"] in cells(page)
    page.table.selectRow(0)
    assert page.detail.isVisible()


def test_the_sheet_picked_stays(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    page = panel.combat
    page.sheets.setCurrentItem(entries(page)[1])
    page.table.selectRow(1)
    picked, shown = entries(page)[1].data(0, KEY), page.text.toPlainText()
    before = page._sheets
    fight_ws._combats.clear()  # as a new build would
    panel._pull()
    qtbot.waitUntil(lambda: page._sheets is not before and sheets_shown(page))
    assert page.sheets.currentItem().data(0, KEY) == picked
    assert page.text.toPlainText() == shown


def test_a_row_says_its_detail(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    page.table.selectRow(0)
    said = page.text.toPlainText()
    assert "16/32" in said and "Ways in:" in said
    assert [page.moves.item(row).text() for row in range(page.moves.count())]
    assert "move 1-" in page.moves.item(0).text()


def test_a_move_is_listed_once() -> None:
    program = fighting()
    model = combat.read(program)
    row = model.sheets[0].rows[0]
    assert len(list(moves_of(row.combo.steps))) == len(set(moves_of(row.combo.steps)))


def test_show_in_script_lands_on_the_line(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    page = panel.combat
    page.table.selectRow(0)
    node = page._picked.node
    page.show_button.click()
    assert panel.view_choice.value == "script"
    assert panel.content.currentWidget() is panel.main
    view = panel.model.view
    assert panel.tree.row() == view.row_for(node, "base_0")
    assert panel.tree.row() is not None


def test_asking_for_a_line_opens_the_script(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    panel._look()
    assert panel.view_choice.value == "script" and panel.tree.isVisible()


def test_typing_in_find_opens_the_script(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    qtbot.keyClicks(panel.query, "enter")
    assert panel.view_choice.value == "script"


def test_the_choice_of_page_lasts(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    panel.view_choice.buttons["script"].click()
    assert panel.tree.isVisible()
    assert make(qtbot, fight_ws, page=None).view_choice.value == "script"


def test_every_control_is_named(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    panel.combat.table.selectRow(0)
    assert kit.audit(panel) == []
    assert panel.studio.errors == []


# ---- typing into it ---------------------------------------------------------------------------- #


CLOSE, NEAR = 1, 2
"""The table's columns that are a draw."""


Typing = Callable[[ir.Program], BrainPanel]


@pytest.fixture
def typing_on(qtbot: Any, edit_ws: MonsterWorkspace) -> Typing:
    """The page on a brain file for a program, with the first table shown."""

    def show(program: ir.Program) -> BrainPanel:
        edit_ws.decode_brain = lambda game, row: native(program, pc_ids=True)
        edit_ws.clock = time.monotonic
        panel = opened(qtbot, edit_ws)
        qtbot.waitUntil(lambda: panel.combat._closed == "")
        return panel

    return show


@pytest.fixture
def typing(typing_on: Typing) -> BrainPanel:
    return typing_on(fighting())


def column(page: CombatPage, at: int) -> list[str]:
    """Of the two rows that are combos; the third is a distance with none."""
    return [line[at] for line in cells(page)[:2]]


def enter_share(
    qtbot: Any, page: CombatPage, row: int, at: int, text: str, last: Qt.Key = Qt.Key.Key_Return
) -> None:
    """Typed into the cell, and Return."""
    page.table.setCurrentCell(row, at)
    qtbot.keyClicks(page.table, text[:1])
    editor = page.table.findChild(QLineEdit)
    assert editor is not None
    qtbot.keyClicks(editor, text[1:])
    qtbot.keyClick(editor, last)
    qtbot.waitUntil(lambda: page.table.findChild(QLineEdit) is None)


def saved(panel: BrainPanel) -> dict[str, ColumnEdit]:
    doc = panel.workspace.species_doc
    assert doc is not None
    edit_set = doc.brainfile.edits(75)
    return {} if edit_set is None else edit_set.cells


def test_a_typed_share_moves_the_others(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    assert column(page, CLOSE) == ["50%", "50%"]
    enter_share(qtbot, page, 0, CLOSE, "26")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    here, other = page.table.cell(0, CLOSE), page.table.cell(1, CLOSE)
    assert here is not None and other is not None
    assert (here.state, here.was, here.most) == ("set", "was 50%", 32)
    assert (other.state, other.was, other.most) == ("moved", "was 50%", 24)
    ((_, edited),) = saved(typing).items()
    assert list(edited.shares.values()) == [8]
    assert edited.said == f"{page.title.text()} > {heads(page)[CLOSE]}"
    assert page.table.currentColumn() == CLOSE and "set by you" in page.cell.text()
    widths = sum(map(page.table.columnWidth, range(page.table.columnCount())))
    assert widths == page.table.viewport().width()
    assert page.sheets.currentItem().text(1) == "1"
    assert typing.workspace.species_doc is not None
    typing.workspace.species_doc.undo()
    typing.sync()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert saved(typing) == {}


def test_keys_step_a_share_and_give_it_back(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    page.table.setCurrentCell(1, CLOSE)
    for key in "++-":
        qtbot.keyClicks(page.table, key)
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["47%", "53%"])
    qtbot.keyClick(page.table, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert saved(typing) == {}


def test_an_empty_cell_takes_a_copy_of_its_combo(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    row = next(at for at, line in enumerate(cells(page)) if line[NEAR] == "100%")
    enter_share(qtbot, page, 1 - row, NEAR, "25")
    qtbot.waitUntil(lambda: column(page, NEAR)[row] == "75%")
    assert column(page, NEAR)[1 - row] == "25%"


def test_more_than_fits_is_not_typed(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    enter_share(qtbot, page, 1, CLOSE, "30", Qt.Key.Key_Escape)
    assert "At most 25% fits: the others you set here take 75%" in page.cell.text()
    assert [list(one.shares.values()) for one in saved(typing).values()] == [[24]]


def test_a_refused_share_puts_the_table_back(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    enter_share(qtbot, page, 1, CLOSE, "12")
    assert column(page, CLOSE) == ["75%", "25%"]
    assert "no combo is left to take the other 4 of 32" in page.cell.text()


def test_a_table_goes_back_to_the_game(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    first, second = entries(page)[:2]
    assert not page.undo_table.isEnabled() and not page.undo_all.isEnabled()
    for name in (first.text(0), second.text(0)):
        item = next(one for one in entries(page) if one.text(0) == name)
        page.sheets.setCurrentItem(item)
        enter_share(qtbot, page, 0, CLOSE, "75")
        qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    page.undo_table.click()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert len(saved(typing)) == 1 and not page.undo_table.isEnabled()
    page.undo_all.click()
    qtbot.waitUntil(lambda: not page.undo_all.isEnabled())
    assert saved(typing) == {}


def test_what_fits_no_more_is_told_and_removed(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    edit_set = EditSet.from_lift(native(fighting()))
    edit_set.cells["75:00000001"] = ColumnEdit({"75:00000002": 4}, "calm > far")
    typing.workspace.species_doc.edit(lambda brain_file: brain_file.put(edit_set))
    typing.sync()
    qtbot.waitUntil(page.misfit_bar.isVisible)
    assert "calm > far: the choice is gone" in page.misfits.text()
    page.table.setCurrentCell(0, CLOSE)
    assert kit.audit(typing) == []
    page.drop_misfits.click()
    qtbot.waitUntil(lambda: not page.misfit_bar.isVisible())
    assert saved(typing) == {}


def four() -> ir.Program:
    """Two distances with two combos each."""
    pairs = [[enter(number, 1)] for number in (1, 2, 3, 4)]
    close, near = (edit.random([(16, one), (16, two)]) for one, two in (pairs[:2], pairs[2:]))
    bodies = ([close], [near], [], [], [])
    body = [edit.switch("switch_range", cases=[(one,) for one in bodies]), end()]
    return program_of({"base_0": body}, {"h0": {"base": ["base_0"]}}, row=75)


def read_anew(qtbot: Any, panel: BrainPanel) -> None:
    """Until the script of the last change is read, whatever the page shows."""
    workspace, before = panel.workspace, panel.combat._sheets
    header = panel.combat._header
    qtbot.waitUntil(
        lambda: (
            not workspace.brain_pending(75)
            and workspace.brain_combat(75, header) is not before
            and not workspace.brain_combat_pending()
        )
    )
    panel._pull()


def test_a_build_does_not_touch_what_is_being_typed(qtbot: Any, typing_on: Typing) -> None:
    panel = typing_on(four())
    page = panel.combat
    enter_share(qtbot, page, 3, CLOSE, "25")
    page.table.setCurrentCell(2, NEAR)
    qtbot.keyClicks(page.table, "7")
    read_anew(qtbot, panel)
    editor = page.table.findChild(QLineEdit)
    assert editor is not None and editor.text() == "7"
    qtbot.keyClicks(editor, "5")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: sorted(column(page, NEAR) + [cells(page)[3][NEAR]])[-1] == "75%")
    shares = [list(one.shares.values()) for one in saved(panel).values()]
    assert sorted(shares) == [[8], [24]]


def test_what_waited_for_the_keys_shows_after_them(qtbot: Any, typing_on: Typing) -> None:
    panel = typing_on(four())
    page = panel.combat
    enter_share(qtbot, page, 3, CLOSE, "25")
    page.table.setCurrentCell(2, NEAR)
    qtbot.keyClicks(page.table, "7")
    read_anew(qtbot, panel)
    before = column(page, CLOSE)
    editor = page.table.findChild(QLineEdit)
    assert editor is not None
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: column(page, CLOSE) != before)


def test_what_was_typed_stays_while_the_words_change(qtbot: Any, typing: BrainPanel) -> None:
    page, workspace = typing.combat, typing.workspace
    enter_share(qtbot, page, 0, CLOSE, "25")
    words = workspace.brain_words(75)
    workspace.brain_words = lambda row: dataclasses.replace(words)
    assert workspace.brain_pending(75)
    page.refresh(75, page._header or "")
    assert column(page, CLOSE) == ["25%", "50%"]


def test_the_row_picked_stays_when_it_gets_a_branch(qtbot: Any, typing_on: Typing) -> None:
    page = typing_on(four()).combat
    name = page.table.item(3, 0).text()
    enter_share(qtbot, page, 3, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) != ["50%", "50%"])
    row = page.table.currentRow()
    assert page.table.item(row, 0).text() == name and page.table.currentColumn() == CLOSE
    added = page.table.cell(row, CLOSE)
    assert added is not None and (added.state, added.was) == ("set", "new here")
    assert cells(page)[row][CLOSE] == "25%"


def test_the_chance_it_has_is_held(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClick(page.table, Qt.Key.Key_Return)
    editor = page.table.findChild(QLineEdit)
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: page.table.findChild(QLineEdit) is None)
    assert saved(typing) == {}, "opened and closed again"
    enter_share(qtbot, page, 0, CLOSE, "50")
    assert [list(one.shares.values()) for one in saved(typing).values()] == [[16]]


def test_a_cell_of_two_branches_counts_once(qtbot: Any, typing_on: Typing) -> None:
    arms = [(8, [enter(1, 1)]), (16, [enter(1, 2)]), (8, [enter(1, 1)])]
    page = typing_on(program_of({"base_0": [edit.random(arms), end()]}, row=75)).combat
    enter_share(qtbot, page, 0, CLOSE, "0")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["0%", "100%"])
    assert page.sheets.currentItem().text(1) == "1"


def refused(qtbot: Any, page: CombatPage, row: int, at: int) -> str:
    page.table.setCurrentCell(row, at)
    page.cell.setText("")
    for key in "4+":
        qtbot.keyClicks(page.table, key)
    qtbot.keyClick(page.table, Qt.Key.Key_Delete)
    assert page.table.findChild(QLineEdit) is None
    return page.cell.text()


def test_a_second_way_s_chances_are_read(qtbot: Any, typing_on: Typing) -> None:
    before = edit.random([(8, [edit.insn("rng_step")]), (24, [enter(3, 3), end()])])
    pick = edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])])
    body = [edit.if_("if_latch", then=[before]), pick, end()]
    panel = typing_on(program_of({"base_0": body}, row=75))
    page = panel.combat
    page.sheets.setCurrentItem(entries(page)[1])
    assert page.coming.count() == 2
    enter_share(qtbot, page, 1, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    page.coming.setCurrentIndex(1)
    page._fill(1)
    assert "the draw was used before" in refused(qtbot, page, 0, CLOSE)
    assert len(saved(panel)) == 1


def test_a_locked_column_takes_no_keys(qtbot: Any, typing_on: Typing) -> None:
    inside = edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])], shift=3)
    shifted = edit.random([(16, [inside]), (16, [enter(2, 2)])])
    page = typing_on(program_of({"base_0": [shifted, end()]}, row=75)).combat
    assert "draws by other bits" in refused(qtbot, page, 0, CLOSE)


def test_a_change_says_the_maps_it_counts_on(qtbot: Any, typing_on: Typing) -> None:
    routines = {"base_0": [fight(), end()], "h1_base_0": [enter(4, 4), fight(), end()]}
    lists = {"h0": {"base": ["base_0"]}, "h1": {"base": ["h1_base_0"]}}
    panel = typing_on(program_of(routines, lists, row=75))
    assert "runs on 1 more kinds of map" in panel.combat.notes.text()
    enter_share(qtbot, panel.combat, 0, CLOSE, "25")
    assert len(saved(panel)) == 2


def test_a_double_click_types_and_opens_no_script(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    asked: list[str] = []
    page.shown.connect(lambda node, routine: asked.append(routine))
    for at, want in ((CLOSE, []), (0, ["base_0"])):
        page.table.selectRow(0)
        page.table.itemDoubleClicked.emit(page.table.item(0, at))
        assert asked == want


def test_without_a_brain_file_the_table_is_read(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "4")
    assert page.table.findChild(QLineEdit) is None
    assert "cannot be set" in page.cell.text()
    assert not page.hint.isVisible() and not page.undo_all.isVisible()


@pytest.mark.parametrize(
    ("percent", "draws"), [(0, 0), (1, 1), (3, 1), (40, 13), (50, 16), (99, 32)]
)
def test_a_percentage_in_draws(percent: int, draws: int) -> None:
    assert steps_of(percent) == draws


# ---- the hunt ---------------------------------------------------------------------------------- #


LOAD = 0x100


def followed(panel: BrainPanel, runs: str, id_: int | None, port: str = "") -> str:
    """What the page says of a hunt whose monster runs that."""
    follow = panel.workspace.follow
    follow.enabled, follow.status = True, "following"
    follow.target = Target(0x1234, runs, id_, LOAD, port)
    panel._say_live()
    return panel.live.text()


def drawn(page: CombatPage, id_: int | None, times: tuple[int, int]) -> Counted:
    """A count that saw the branches of the first column drawn so often."""
    sheet = page._model
    assert sheet is not None
    arms = [row.cells[0].weights[0].node for row in sheet.rows if 0 in row.cells]
    taken, nodes = dict(zip(arms, times, strict=True)), {sheet.columns[0].pick: sum(times)}
    return Counted(0x1234, 30.0, id_, 99, 0, 0, nodes, taken, {}, frozenset())


def test_the_page_says_what_the_hunt_runs(qtbot: Any, typing: BrainPanel) -> None:
    page, workspace = typing.combat, typing.workspace
    typing.following.setChecked(True)
    assert typing.view_choice.value == "table" and typing.live.text() == NO_GAME
    assert followed(typing, NATIVE, None) == "The Tigrex in the hunt runs these tables"
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    yet = "The Tigrex in the hunt does not run these tables yet: Send puts them in"
    assert followed(typing, NATIVE, None) == followed(typing, OTHER, 0x1234) == yet
    built = workspace.brain_built(75)
    assert built is not None
    assert followed(typing, BUILD, built.id) == "The Tigrex in the hunt runs these tables"
    typing.view_choice.buttons["script"].click()
    assert typing.live.text() == "following \u00b7 runs this script"


def test_a_count_stands_in_the_cells_while_it_is_theirs(qtbot: Any, typing: BrainPanel) -> None:
    page, workspace = typing.combat, typing.workspace
    workspace.count.result = drawn(page, None, (14, 24))
    typing._pull()
    seen = [page.table.cell(row, CLOSE) for row in range(2)]
    assert [cell and cell.below for cell in seen] == ["14 of 38", "24 of 38"]
    other = page.table.cell(0, NEAR)
    assert other is not None and other.below == ""
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    cell = page.table.cell(0, CLOSE)
    assert cell is not None and cell.below == "was 50%"
    built = workspace.brain_built(75)
    assert built is not None
    workspace.count.result = drawn(page, built.id, (9, 30))
    typing._pull()
    cell = page.table.cell(0, CLOSE)
    assert cell is not None and cell.below == "was 50%, 9 of 39"


def test_a_count_waits_for_the_keys(qtbot: Any, typing: BrainPanel) -> None:
    page, workspace = typing.combat, typing.workspace
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "2")
    editor = page.table.findChild(QLineEdit)
    workspace.count.result = drawn(page, None, (14, 24))
    typing._pull()
    assert editor is not None and editor.text() == "2"
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: page.table.cell(0, CLOSE).below == "14 of 38")


# ---- a port ------------------------------------------------------------------------------------ #


STANDS = "every combo here can play nothing"


def waiting() -> ir.Program:
    """A combo, and one that only an enraged monster plays."""
    sometimes = edit.if_("if_enraged", then=[enter(1, 2)])
    pick = edit.random([(16, [enter(1, 1)]), (16, [sometimes])])
    return program_of({"base_0": [pick, end()]}, row=75)


def test_a_column_that_can_play_nothing_is_told(qtbot: Any, typing_on: Typing) -> None:
    page = typing_on(waiting()).combat
    assert STANDS not in page.notes.text()
    enter_share(qtbot, page, 0, CLOSE, "0")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["0%", "100%"])
    assert page.notes.text().startswith(f"{heads(page)[CLOSE]}: {STANDS}")
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert STANDS not in page.notes.text()


@pytest.fixture
def port_ws(fight_ws: MonsterWorkspace, tmp_path: Path) -> MonsterWorkspace:
    path = tmp_path / "port.toml"
    path.write_text(PORT + "\n[brain]\ndonor = 43\n", encoding="utf-8")
    fight_ws.doc = PortDocument.open(path)
    fight_ws.brain_pick = None
    return fight_ws


def brain_of(program: ir.Program, edit_set: EditSet | None = None) -> PortBrain:
    built = Built.from_lift(program, edit_set or EditSet.from_lift(program))
    misfits = brain_edit.misfits_of(built.applied.findings)
    stalls = brain_edit.stalls_of(built.findings)
    return PortBrain(built, misfits=tuple(misfits.values()), stalls=stalls)


def test_no_splice_unasked(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    asked: list[object] = []
    port_ws.splice_brain = lambda manifest, games: asked.append(manifest) or PortBrain()
    page = opened(qtbot, port_ws).combat
    assert page.bar.isVisible() and page.switch.isVisible()
    assert page.whose.text() == "This is the Tigrex's own brain"
    assert asked == []


def test_the_port_s_brain_on_request(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    program = fighting()
    program.routines()[1].body[0].args["sub"] = 9
    port_ws.splice_brain = lambda manifest, games: brain_of(program)
    panel = opened(qtbot, port_ws)
    page = panel.combat
    base = page._sheets
    page.switch.click()
    qtbot.waitUntil(lambda: page._sheets is not base and sheets_shown(page))
    assert page._sheets.program is program
    assert page.whose.text() == "This is the port's brain"
    page.table.selectRow(0)
    assert not page.show_button.isEnabled()
    page.switch.click()
    qtbot.waitUntil(lambda: page.whose.text().endswith("own brain"))
    qtbot.waitUntil(lambda: page._sheets is not None and page._sheets.program is not program)


def test_a_splice_says_its_errors(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    port_ws.splice_brain = lambda manifest, games: PortBrain(errors=("error: no routine",))
    page = opened(qtbot, port_ws).combat
    page.switch.click()
    qtbot.waitUntil(page.failed.isVisible)
    assert page.failed.text() == "error: no routine"
    assert sheets_shown(page)


def test_a_changed_manifest_drops_the_splice(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    port_ws.splice_brain = lambda manifest, games: brain_of(fighting())
    panel = opened(qtbot, port_ws)
    panel.combat.switch.click()
    qtbot.waitUntil(lambda: port_ws.port_brain() is not None)
    path = port_ws.doc.path
    port_ws.doc = PortDocument.open(path)
    assert port_ws.port_brain() is None and port_ws.port_shown() is None
    panel.sync()
    qtbot.waitUntil(lambda: panel.combat.whose.text().endswith("own brain"))


OWN = {"spin": ("enter 16 4 0",)}
"""The move of its own that the fake port has."""


def spliced(manifest: Any, games: Any) -> PortBrain:
    """As the porter does: the donor's addresses on the choices, and the manifest's tables in it.
    It pasted the fight for an enraged monster twice."""
    program = native(fighting())
    for number, node in enumerate(program.nodes()):
        node.origin, node.pc = f"43:{number:08X}", None  # pasted code is at no address
    enraged = program.routines()[0].body[0]
    assert isinstance(enraged, ir.Block)
    for one, other in zip(
        *map(edit.everything, (enraged.head, enraged.arms[0].body[:1])), strict=True
    ):
        other.origin = one.origin
    edit_set = EditSet.from_lift(program)
    cells = combat_edit.columns(manifest.brain.cells)
    combos = combat_edit.combo_lines(manifest.brain.combo)
    edit_set.combos, faults = port_cells.steps(combos, OWN)
    edit_set.tables = situations.read(manifest.brain.table)
    edit_set.cells = port_cells.placed(program, edit_set, cells)
    made = brain_of(program, edit_set)
    misfits = (*(fault.message for fault in faults), *made.misfits)
    return dataclasses.replace(made, misfits=misfits, moves=OWN)


def held_splice() -> tuple[threading.Event, Any]:
    """`spliced`, which waits while the event is clear."""
    ready = threading.Event()
    ready.set()

    def held(manifest: Any, games: Any) -> PortBrain:
        assert ready.wait(10)
        return spliced(manifest, games)

    return ready, held


def port_page(qtbot: Any, port_ws: MonsterWorkspace, splice: Any = spliced) -> BrainPanel:
    """The page on the port's own brain."""
    port_ws.splice_brain = splice
    panel = opened(qtbot, port_ws)
    page = panel.combat
    page.switch.click()
    qtbot.waitUntil(lambda: page.whose.text() == "This is the port's brain" and sheets_shown(page))
    return panel


def test_a_port_keeps_its_shares_by_the_donors_addresses(
    qtbot: Any, port_ws: MonsterWorkspace
) -> None:
    page = port_page(qtbot, port_ws).combat
    enter_share(qtbot, page, 0, CLOSE, "25")
    assert page.whose.text() != "This is the Tigrex's own brain"  # the last one stays meanwhile
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    ((pick, changed),) = port_ws.manifest.brain.cells.items()
    said, *shares = changed.items()
    assert pick.startswith("43:") and [key[:3] for key, _ in shares] == ["43:"]
    assert said[1] and [share for _, share in shares] == [8]
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "+")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["28%", "72%"])
    enter_share(qtbot, page, 0, CLOSE, "97")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["97%", "3%"])
    page.table.setCurrentCell(1, CLOSE)
    qtbot.keyClicks(page.table, "++")
    qtbot.waitUntil(lambda: "adds up to 33 of 32" in page.cell.text())
    assert column(page, CLOSE) == ["97%", "3%"]
    page.undo_all.click()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert port_ws.manifest.brain.cells == {}


def in_manifest(port_ws: MonsterWorkspace) -> list[dict[str, Any]]:
    """What is set in the port's tables, without the words for messages."""
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    return [
        {key: share for key, share in column.items() if key != "said"}
        for column in port_ws.manifest.brain.cells.values()
    ]


def test_a_port_refuses_what_does_not_fit(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    page = port_page(qtbot, port_ws).combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    for ready in (False, True):  # the splice of the first may not be there yet
        if ready:
            qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
        enter_share(qtbot, page, 1, CLOSE, "12")
        assert "no combo is left to take the other 4 of 32" in page.cell.text()
        assert [list(one.values()) for one in in_manifest(port_ws)] == [[24]]


def test_every_step_counts_while_a_port_is_spliced(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    ready, held = held_splice()
    page = port_page(qtbot, port_ws, held).combat
    ready.clear()
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "+++")
    assert [list(one.values()) for one in in_manifest(port_ws)] == [[19]]
    ready.set()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["59%", "41%"])


def test_remove_takes_only_what_does_not_fit(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    ready, held = held_splice()
    gone = {"43:00FFFFFF": {"said": "calm > far", "43:00FFFFFE": 4}}
    assert isinstance(port_ws.doc, PortDocument)
    port_ws.doc.edit(lambda manifest: setattr(manifest.brain, "cells", gone))
    page = port_page(qtbot, port_ws, held).combat
    qtbot.waitUntil(page.misfit_bar.isVisible)
    assert "calm > far: the choice is gone" in page.misfits.text()
    ready.clear()
    enter_share(qtbot, page, 0, CLOSE, "75")
    page.drop_misfits.click()
    assert [list(one.values()) for one in in_manifest(port_ws)] == [[24]]
    ready.set()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    assert not page.misfit_bar.isVisible()


def test_undo_brings_a_failed_port_back(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    def failing(manifest: Any, games: Any) -> PortBrain:
        cells = manifest.brain.cells
        return PortBrain(errors=("error: too long",)) if cells else spliced(manifest, games)

    panel = port_page(qtbot, port_ws, failing)
    page = panel.combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(page.failed.isVisible)
    assert "cannot be set" in refused(qtbot, page, 0, CLOSE), "these are the base monster's"
    assert isinstance(port_ws.doc, PortDocument)
    port_ws.doc.undo()
    panel.sync()
    qtbot.waitUntil(lambda: page.whose.text() == "This is the port's brain" and sheets_shown(page))
    assert not page.failed.isVisible() and column(page, CLOSE) == ["50%", "50%"]


def test_a_choice_pasted_twice_says_where(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    page = port_page(qtbot, port_ws).combat
    other = entries(page)[1].text(0)
    assert f"stand in other tables too (Fight, {other})" in page.notes.text()
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    page.sheets.setCurrentItem(entries(page)[1])
    assert column(page, CLOSE) == ["75%", "25%"]


def test_a_port_s_column_that_can_play_nothing_is_told(
    qtbot: Any, port_ws: MonsterWorkspace
) -> None:
    def splice(manifest: Any, games: Any) -> PortBrain:
        program = native(waiting(), pc_ids=True)
        edit_set = EditSet.from_lift(program)
        pick, plays, *_ = program.nodes()
        edit_set.cells[pick.id] = ColumnEdit({plays.id: 0}, "")
        return brain_of(program, edit_set)

    assert STANDS in port_page(qtbot, port_ws, splice).combat.notes.text()


def test_a_port_s_tables_are_followed_and_counted(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    port_ws.splice_brain = spliced
    panel = opened(qtbot, port_ws)
    page = panel.combat
    assert not panel.tools.isVisible()
    other = "The zinogre in the hunt runs a script of its own, not these tables"
    assert followed(panel, OTHER, 0x1234, "zinogre") == other
    page.switch.click()
    qtbot.waitUntil(lambda: page.port and sheets_shown(page))
    assert port_ws.manifest is not None
    opened_port = port_ws.manifest.port.name
    yet = f"The {opened_port} in the hunt does not run these tables yet: Send puts them in"
    assert followed(panel, OTHER, 0x1234, opened_port) == yet
    assert followed(panel, OTHER, 0x1234, "zinogre") == other, "Send refuses another port"
    shown = port_ws.port_shown()
    assert shown is not None and shown.built is not None and shown.built.id is not None
    runs = f"The {opened_port} in the hunt runs these tables"
    assert followed(panel, OTHER, shown.built.id, opened_port) == runs
    panel._pull()
    assert panel.tools.isVisible() and panel.counting.isEnabled()
    asked: list[int] = []
    gate = threading.Event()
    waits = Errand("sending the port", "", gate.wait, str)
    port_ws.errands.start(port_ws.workers, waits)
    panel.sync()
    assert not panel.counting.isEnabled() and "sending the port" in panel.counting.toolTip()
    gate.set()
    await_errand(port_ws)
    panel.sync()
    assert panel.counting.isEnabled()
    got: Task[Any] = Task(Future())
    port_ws._run_trace = lambda entity, seconds: asked.append(entity) or got
    panel.counting.click()
    assert asked == [0x1234] and panel.status.text() == "counting 30 s\u2026"
    assert panel.poll.isActive() and not panel.counting.isEnabled()
    image, model = shown.built.image, page._model
    assert image is not None and model is not None
    chosen = model.rows[1].cells[0].weights[0].node
    played = next(one.body[0] for one in shown.built.program.nodes() if one.id == chosen)
    at = [image.nodes[one][0] for one in (model.columns[0].pick, played.id)]
    steps = [Step(time, LOAD + offset, 0) for time, offset in enumerate(at * 3)]
    got.future.set_result(Trace(0x1234, 30.0, tuple(steps), 0))
    qtbot.waitUntil(lambda: page.table.cell(0, CLOSE).below != "")
    assert [page.table.cell(row, CLOSE).below for row in range(2)] == ["0 of 3", "3 of 3"]
    page.switch.click()
    qtbot.waitUntil(lambda: not page.port)
    assert port_ws.table_counts(75) is None and not panel.tools.isVisible()


# ---- the game's own --------------------------------------------------------------------------- #


def printed(line: str) -> tuple[str, ...]:
    return tuple(re.split(r"\s{2,}", line.strip()))


@pytest.mark.parametrize("row", [75, 1])
def test_real_sheets_are_the_command_s(
    qtbot: Any,
    real: MonsterWorkspace,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    row: int,
) -> None:
    real.browse_brain(row)
    panel = make(qtbot, real, page="table")
    start = time.process_time()
    page = panel.combat
    qtbot.waitUntil(lambda: sheets_shown(page), timeout=30000)
    took = time.process_time() - start
    out = tmp_path / "table.txt"
    data = str(real.extracted().root)
    start = time.process_time()
    assert main(["script", str(row), "--table", "all", "--out", str(out), "--data", data]) == 0
    command = time.process_time() - start
    lines = {printed(line) for line in out.read_text().splitlines() if line.strip()}
    text = out.read_text()
    count = 0
    for item in entries(page):
        page.sheets.setCurrentItem(item)
        if item.text(0).startswith("Special"):
            for when, plays, routine in cells(page):
                assert f"  {when}: {plays} ({routine})" in text
            continue
        count += 1
        assert item.text(0) in {line[0] for line in lines}
        for index in range(max(page.coming.count(), 1)):
            page.coming.setCurrentIndex(index)
            page._fill(index)
            for row_cells in cells(page):
                assert tuple(value or "-" for value in row_cells) in lines
    assert count
    with capsys.disabled():
        print(f"em{row:02d}: {count} sheets, {took:.2f} s of work, the command's {command:.2f} s")
    assert took < 2 * command
