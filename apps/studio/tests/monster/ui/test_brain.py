# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab over a faked decode: the tree is the script, and each control does what it says;
and over the real em75 and em01, how fast the model stays."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from mhfu import files, inject
from mhfu.em.intel import SpeciesIntel
from mhfu.em.script import ir, source
from mhfu.files import Extracted
from mhfu.live.script import Step, Trace
from mhfu.writes import Plan, Pushed
from mhfu_port.data import Data
from mhfu_studio.monster import brain, brain_edit, brain_game, species
from mhfu_studio.monster import workspace as monster_workspace
from mhfu_studio.monster.brain import BrainView
from mhfu_studio.monster.panels import brain_names
from mhfu_studio.monster.panels.brain import PUSH_TIP, ROW, SEND_TIP, BrainPanel, details
from mhfu_studio.monster.panels.brain_code import (
    COUNT,
    KIND,
    LABEL,
    LINK,
    MARKS,
    PAD,
    PC,
    TEXT,
    address,
)
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell import places
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Dock
from mhfu_studio.ui import kit, theme
from mhfu_studio.ui.testing import FakeWorkspace
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTreeWidgetItem, QWidget

from ..conftest import program
from ..test_brain import em_file
from ..test_brain_edit import world
from ..test_brain_game import H0, H1, state

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
READING = "Reading Tigrex (em75)'s AI script…"


def one_header() -> ir.Program:
    """`program()` without its second header."""
    brain_program = program()
    brain_program.items = [
        index
        for index in brain_program.items
        if not (isinstance(index, ir.Header) and index.name == "h1")
    ]
    return brain_program


def decoding(workspace: MonsterWorkspace, build: Callable[[], ir.Program] = program) -> None:
    """Makes `workspace` decode every row as `build()`."""

    def decode(game: Extracted, row: int) -> ir.Program:
        brain_panel = build()
        brain_panel.row = row
        return brain_panel

    workspace.decode_brain = decode


@pytest.fixture
def browsing_workspace(brain_ws: MonsterWorkspace) -> MonsterWorkspace:
    brain_ws.browse_brain(75)
    return brain_ws


def make(qtbot: Any, workspace: MonsterWorkspace, *, ready: bool = True) -> BrainPanel:
    """Shown, synced as the window would, and waited for until it shows a script."""
    studio = Studio([workspace])
    brain_panel = BrainPanel(workspace, studio)
    studio.listen(brain_panel.sync)
    qtbot.addWidget(brain_panel)
    brain_panel.resize(1000, 600)
    brain_panel.show()
    qtbot.waitExposed(brain_panel)
    brain_panel.sync()
    if ready:
        qtbot.waitUntil(lambda: brain_panel.model.view is not None, timeout=20000)
    return brain_panel


@pytest.fixture
def panel(qtbot: Any, browsing_workspace: MonsterWorkspace) -> BrainPanel:
    return make(qtbot, browsing_workspace)


def view(brain_panel: BrainPanel) -> BrainView:
    assert brain_panel.model.view is not None
    return brain_panel.model.view


def shown(brain_panel: BrainPanel) -> list[str]:
    """The lines the tree shows now, top to bottom."""
    out, model_index = [], brain_panel.model.index(0, PC)
    while model_index.isValid():
        out.append(brain_panel.model.data(model_index.siblingAtColumn(TEXT)))
        model_index = brain_panel.tree.indexBelow(model_index)
    return out


def row_of(brain_panel: BrainPanel, text: str) -> int:
    (row,) = [
        line_index
        for line_index, line in enumerate(view(brain_panel).lines)
        if line.text.strip() == text
    ]
    return row


def opened(brain_panel: BrainPanel, row: int) -> bool:
    return brain_panel.tree.isExpanded(brain_panel.model.index_of(row))


def cursor(brain_panel: BrainPanel) -> int:
    model_index = brain_panel.tree.currentIndex()
    assert model_index.isValid()
    return int(model_index.internalId())


def click(widget: Any, pos: QPoint, count: int = 1) -> None:
    QTest.mouseClick(widget.viewport(), LEFT, NONE, pos)
    if count == 2:  # the double click Qt sees follows a press
        QTest.mouseDClick(widget.viewport(), LEFT, NONE, pos)


def row_center(brain_panel: BrainPanel, row: int) -> QPoint:
    return brain_panel.tree.visualRect(brain_panel.model.index_of(row, TEXT)).center()


def node_of(brain_panel: BrainPanel, text: str) -> str:
    """The id of the node whose line says `text`."""
    node = view(brain_panel).lines[row_of(brain_panel, text)].node
    assert node is not None
    return node


def shown_all(brain_panel: BrainPanel) -> list[str]:
    return [line.text.strip() for line in view(brain_panel).lines]


# ---- the tree is the script -------------------------------------------------------------------- #


def test_expanded_is_the_source(panel: BrainPanel) -> None:
    brain_view = view(panel)
    assert shown(panel) == [
        brain_view.lines[row].text for row in brain_view.top
    ]  # routines start folded
    assert panel.tree.model() is panel.model and panel.tree.uniformRowHeights()
    panel.tree.expandAll()
    assert shown(panel) == [line.text for line in brain_view.lines]


def test_model_tree(panel: BrainPanel) -> None:
    model, brain_view = panel.model, view(panel)
    for row in range(len(brain_view.lines)):
        model_index = model.index_of(row, TEXT)
        assert (
            model_index.internalId() == row
            and model.index(model_index.row(), TEXT, model_index.parent()) == model_index
        )
        assert (
            model_index.parent().internalId() if model_index.parent().isValid() else -1
        ) == brain_view.parent[row]
        assert model.rowCount(model_index.siblingAtColumn(PC)) == len(brain_view.children[row])
        assert model.rowCount(model_index) == 0  # only the first column has children
    assert model.rowCount() == len(brain_view.top) and model.columnCount() == 2
    model.set_view(None)
    assert model.rowCount() == 0 and not model.index(0, 0).isValid()


def test_roles(panel: BrainPanel) -> None:
    model, brain_view = panel.model, view(panel)
    kinds = {
        brain_view.lines[row].text.strip(): model.data(model.index_of(row, TEXT), KIND)
        for row in range(len(brain_view.lines))
    }
    assert kinds["if_latch"] == "condition" and kinds["enter 3 0 0"] == "action"
    assert kinds["goto 1"] == "flow" and kinds["routine r_a"] == "structure"
    assert (
        kinds["wait 5"] == "action"
        and kinds["d0: 00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f"] == "data"
    )
    links = {
        row for row in range(len(brain_view.lines)) if model.data(model.index_of(row, TEXT), LINK)
    }
    assert links == {row_of(panel, "goto 1"), row_of(panel, "call 0")}
    labels = {
        brain_view.lines[row].text.strip(): model.data(model.index_of(row, TEXT), LABEL)
        for row in brain_view.enters
    }
    assert labels == {
        "enter 3 0 0": "keeps the last clip",
        "enter 1 4 0": "anim 1",
        "enter 0 3 0": "anim 9",
    }
    assert not model.data(model.index_of(row_of(panel, "goto 1"), TEXT), LABEL)


# ---- the species and the variant --------------------------------------------------------------- #


def test_species_rows(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    release = threading.Event()

    def scan(game: Extracted) -> dict[int, int]:
        release.wait(10)
        return {75: 75, 76: 75, 88: 75}

    browsing_workspace.scan_brain = scan
    brain_panel = make(qtbot, browsing_workspace)
    assert [
        brain_panel.species.itemData(index) for index in range(brain_panel.species.count())
    ] == ["75"]  # until the scan
    assert brain_panel.species.currentText() == "Tigrex (em75)"
    release.set()
    qtbot.waitUntil(lambda: brain_panel.species.count() == 3)
    assert [brain_panel.species.itemText(index) for index in range(3)] == [
        species.label(species_row) for species_row in (75, 76, 88)
    ]
    assert brain_panel.species.currentData() == "75"
    assert not brain_panel.poll.isActive()  # nothing is left to wait for


def test_browse(qtbot: Any, panel: BrainPanel) -> None:
    workspace, first = panel.workspace, view(panel)
    qtbot.waitUntil(lambda: panel.species.count() == 3)
    panel.species.setCurrentIndex(1)
    panel.species.activated.emit(1)
    assert workspace.brain_species == 76
    qtbot.waitUntil(lambda: panel.model.view is not None and panel.model.view.row == 76)
    assert view(panel) is not first and panel.species.currentData() == "76"
    assert panel.history.rows == [] and shown(panel)  # a view of its own, with no way back
    panel.species.setCurrentIndex(0)
    panel.species.activated.emit(0)
    qtbot.waitUntil(lambda: panel.model.view is first)  # the first is kept, not read again


def test_one_header(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    decoding(browsing_workspace, one_header)
    brain_panel = make(qtbot, browsing_workspace)
    assert [header.header for header in browsing_workspace.brain_headers(75)] == [
        "h0"
    ] and not brain_panel.variant.isVisible()


def test_variant(qtbot: Any, panel: BrainPanel) -> None:
    first_view = view(panel)
    assert panel.variant.isVisible() and panel.variant.count() == 2
    assert [panel.variant.itemText(index) for index in range(2)] == [
        "Map types 0-3",
        "Map types 4-6, 8",
    ]
    assert panel.variant.currentData() == "h0"
    panel.goto(row_of(panel, "routine r_b"))
    panel.variant.setCurrentIndex(1)
    panel.variant.activated.emit(1)
    qtbot.waitUntil(lambda: panel.model.view is not None and panel.model.view.header == "h1")
    assert shown(panel) != [first_view.lines[row].text for row in first_view.top]
    assert panel.variant.currentData() == "h1" and panel.history.rows == []
    panel.tree.expandAll()
    assert shown(panel) == [line.text for line in view(panel).lines]


# ---- find -------------------------------------------------------------------------------------- #


def test_find(qtbot: Any, panel: BrainPanel) -> None:
    brain_view = view(panel)
    row = row_of(panel, "routine r_a")
    hits = brain_view.find("enter")
    assert len(hits) == 3 and panel.count.text() == ""
    qtbot.keyClicks(panel.query, "enter")
    assert panel.count.text() == "3 matches" and not panel.tree.currentIndex().isValid()
    for index in (0, 1, 2, 0):  # Return goes on, and round
        qtbot.keyClick(panel.query, Qt.Key.Key_Return)
        assert cursor(panel) == hits[index] and panel.count.text() == f"{index + 1} of 3"
    assert panel.tree.selectionModel().selectedRows(TEXT)[0].internalId() == hits[0]
    assert opened(panel, row) and not opened(panel, row_of(panel, "routine r_b"))
    qtbot.keyClick(panel.query, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert cursor(panel) == hits[2] and panel.count.text() == "3 of 3"  # back, and round
    assert opened(panel, row_of(panel, "routine r_b")) and not opened(panel, row)  # others fold
    qtbot.keyClick(panel.query, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert (
        cursor(panel) == hits[1]
        and opened(panel, row)
        and opened(panel, brain_view.parent[hits[1]])
    )
    assert panel.query.text() == "enter"


def test_find_none(qtbot: Any, panel: BrainPanel) -> None:
    qtbot.keyClicks(panel.query, "no such text")
    assert panel.count.text() == "No match"
    qtbot.keyClick(panel.query, Qt.Key.Key_Return)
    assert not panel.tree.currentIndex().isValid() and panel.history.rows == []
    panel.query.setText("")
    assert panel.count.text() == ""


def test_find_address(qtbot: Any, panel: BrainPanel) -> None:
    panel.query.setText("0x1004")
    assert panel.count.text() == "1 match"
    qtbot.keyClick(panel.query, Qt.Key.Key_Return)
    assert cursor(panel) == view(panel).row_of["n1"] and panel.count.text() == "1 of 1"


def test_find_from_a_click(qtbot: Any, panel: BrainPanel) -> None:
    hits = view(panel).find("enter")
    panel.query.setText("enter")
    panel.goto(hits[1])
    assert panel.count.text() == "2 of 3"
    qtbot.keyClick(panel.query, Qt.Key.Key_Return)
    assert cursor(panel) == hits[2]
    panel.goto(row_of(panel, "routine r_a"))  # not a match
    assert panel.count.text() == "3 matches"
    qtbot.keyClick(panel.query, Qt.Key.Key_Return)
    assert cursor(panel) == hits[0]


# ---- links, history and the outline ------------------------------------------------------------ #


def test_link_and_back(qtbot: Any, panel: BrainPanel) -> None:
    brain_view = view(panel)
    goto, row, second_row = (
        row_of(panel, "goto 1"),
        row_of(panel, "routine r_a"),
        row_of(panel, "routine r_b"),
    )
    target = brain_view.target_row(goto)
    assert target == second_row + 1
    panel.goto(goto)
    assert not panel.back.isEnabled() and not panel.forward.isEnabled()
    qtbot.keyClick(panel.tree, Qt.Key.Key_Return)
    assert cursor(panel) == target and panel.history.rows == [goto, target]
    assert opened(panel, second_row) and not opened(panel, row)
    assert panel.back.isEnabled() and not panel.forward.isEnabled()
    panel.back.click()
    assert cursor(panel) == goto and opened(panel, row) and not opened(panel, second_row)
    assert panel.forward.isEnabled() and not panel.back.isEnabled()
    panel.forward.click()
    assert cursor(panel) == target and not opened(panel, row)


def test_double_click(qtbot: Any, panel: BrainPanel) -> None:
    brain_view = view(panel)
    call = row_of(panel, "call 0")
    panel.goto(call)
    click(panel.tree, row_center(panel, call), 2)
    assert cursor(panel) == brain_view.target_row(call) == row_of(panel, "wait 5")
    assert panel.history.rows == [call, cursor(panel)]


def test_no_link(qtbot: Any, panel: BrainPanel) -> None:
    row = row_of(panel, "enter 3 0 0")
    panel.goto(row)
    qtbot.keyClick(panel.tree, Qt.Key.Key_Return)
    assert cursor(panel) == row and panel.history.rows == [row]


def test_alt_arrows(press: Any, panel: BrainPanel) -> None:
    rows = [row_of(panel, text) for text in ("routine r_b", "routine r_c", "routine r_a")]
    for row in rows:
        panel.goto(row)
    alt = Qt.KeyboardModifier.AltModifier
    press(panel.tree, Qt.Key.Key_Left, alt)
    assert cursor(panel) == rows[1]
    press(panel.tree, Qt.Key.Key_Left, alt)
    assert cursor(panel) == rows[0] and not panel.back.isEnabled()
    press(panel.tree, Qt.Key.Key_Right, alt)
    assert cursor(panel) == rows[1]


def test_back_after_a_click(qtbot: Any, panel: BrainPanel) -> None:
    far, here = row_of(panel, "routine r_c"), row_of(panel, "routine r_a")
    panel.goto(far)
    click(panel.tree, row_center(panel, here))  # a click is no step of the history
    assert cursor(panel) == here
    panel.goto(row_of(panel, "routine r_b"))
    panel.back.click()
    assert cursor(panel) == here
    panel.back.click()
    assert cursor(panel) == far


def test_outline(qtbot: Any, panel: BrainPanel) -> None:
    brain_view, lists = view(panel), panel.lists
    names = [lists.topLevelItem(index).text(0) for index in range(lists.topLevelItemCount())]
    assert names == ["base (2)", "call (2)", "interrupt 0x10 (1)", "stages (1)"]
    slots = [
        [top.child(index).text(0) for index in range(top.childCount())]
        for top in map(lists.topLevelItem, range(4))
    ]
    assert slots == [["0 r_a", "1 r_b"], ["0 r_c", "1 -"], ["0 r_i"], ["0 d1"]]
    base, call = lists.topLevelItem(0), lists.topLevelItem(1)
    click(lists, lists.visualItemRect(base.child(1)).center())
    assert cursor(panel) == brain_view.outline[0].items[1].row == row_of(panel, "routine r_b")
    assert opened(panel, cursor(panel))
    for item in (call.child(1), lists.topLevelItem(3).child(0)):  # an empty slot, and data
        click(lists, lists.visualItemRect(item).center())
        assert cursor(panel) == row_of(panel, "routine r_b")
    click(lists, lists.visualItemRect(call.child(0)).center())
    assert cursor(panel) == row_of(panel, "routine r_c") and panel.history.rows[-2:] == [
        row_of(panel, "routine r_b"),
        row_of(panel, "routine r_c"),
    ]


def test_open_whole(panel: BrainPanel) -> None:
    brain_view = view(panel)
    row, inner = row_of(panel, "routine r_a"), row_of(panel, "if_latch")
    panel.tree.expand(panel.model.index_of(row))
    assert opened(panel, inner)
    now, whole = shown(panel), [brain_view.lines[row].text for row in brain_view.span(row)]
    assert (
        now[row : row + len(whole)] == whole
    )  # the routine's lines, and the next top row after them
    assert now[row + len(whole)] == brain_view.lines[row_of(panel, "routine r_b")].text
    panel.tree.collapse(panel.model.index_of(inner))  # a nested block can still be folded
    assert not opened(panel, inner) and opened(panel, row)


# ---- copy and addresses ------------------------------------------------------------------------ #


def text_of(brain_panel: BrainPanel, rows: Any) -> str:
    return "\n".join(view(brain_panel).lines[row].text for row in rows)


def select(brain_panel: BrainPanel, *rows: int) -> None:
    """Selects exactly `rows`, as a shift-click does."""
    sel = brain_panel.tree.selectionModel()
    sel.clearSelection()
    for row in rows:
        sel.select(
            brain_panel.model.index_of(row, TEXT),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )


def test_copy_routine(panel: BrainPanel) -> None:
    brain_view = view(panel)
    row = row_of(panel, "routine r_a")
    panel.goto(row_of(panel, "enter 1 4 0"))
    panel.copy.click()
    assert QGuiApplication.clipboard().text() == text_of(panel, brain_view.span(row))
    assert (
        "  if_latch" in QGuiApplication.clipboard().text()
        and "routine r_b" not in QGuiApplication.clipboard().text()
    )
    assert panel.studio.message == f"copied {len(brain_view.span(row))} lines"


def test_copy_lines(panel: BrainPanel) -> None:
    panel.tree.expandAll()
    first, last = row_of(panel, "enter 3 0 0"), row_of(panel, "enter 1 4 0")
    select(panel, first, last)
    panel.copy.click()
    assert QGuiApplication.clipboard().text() == text_of(panel, (first, last))
    panel.tree.clearSelection()
    panel.goto(first)
    QGuiApplication.clipboard().clear()
    panel.copy.click()  # one line selected: its routine
    assert QGuiApplication.clipboard().text().startswith("routine r_a")


def test_copy_key(qtbot: Any, panel: BrainPanel) -> None:
    row = row_of(panel, "enter 3 0 0")
    panel.goto(row)
    panel.tree.setFocus()
    qtbot.keyClick(panel.tree, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QGuiApplication.clipboard().text() == view(panel).lines[row].text


def test_copy_folded(panel: BrainPanel) -> None:
    brain_view = view(panel)
    row = row_of(panel, "routine r_a")
    select(panel, row)
    assert not opened(panel, row) and panel.tree.picked() == list(brain_view.span(row))
    panel.tree.expand(panel.model.index_of(row))
    assert panel.tree.picked() == [row]


def test_addresses(qtbot: Any, panel: BrainPanel) -> None:
    model, row = panel.model, view(panel).row_of["n1"]
    assert panel.tree.isColumnHidden(PC) and panel.more.toggle.isVisible()
    assert not panel.addresses.isChecked()
    panel.more.set_open(True)
    panel.addresses.setChecked(True)
    assert not panel.tree.isColumnHidden(PC)
    assert model.data(model.index_of(row, PC)) == "0x00001004" == address(0x1004)
    assert model.data(model.index_of(row, TEXT)) == view(panel).lines[row].text
    no_pc = next(row_index for row_index, line in enumerate(view(panel).lines) if line.pc is None)
    assert model.data(model.index_of(no_pc, PC)) == "" and address(None) == ""
    panel.addresses.setChecked(False)
    assert panel.tree.isColumnHidden(PC)
    panel.addresses.setChecked(True)
    panel.variant.setCurrentIndex(1)  # another script keeps the choice
    panel.variant.activated.emit(1)
    qtbot.waitUntil(lambda: panel.model.view is not None and panel.model.view.header == "h1")
    assert not panel.tree.isColumnHidden(PC)


# ---- the states -------------------------------------------------------------------------------- #


def test_decoding(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    release = threading.Event()

    def slow(game: Extracted, row: int) -> ir.Program:
        release.wait(10)
        brain_program = program()
        brain_program.row = row
        return brain_program

    browsing_workspace.decode_brain = slow
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    assert (
        brain_panel.note.title.text() == READING
        and brain_panel.main.currentWidget() is brain_panel.note
    )
    assert (
        brain_panel.poll.isActive()
        and not brain_panel.query.isEnabled()
        and not brain_panel.copy.isEnabled()
    )
    release.set()
    qtbot.waitUntil(lambda: brain_panel.model.view is not None)
    assert (
        brain_panel.main.currentWidget() is brain_panel.split
        and brain_panel.query.isEnabled()
        and brain_panel.copy.isEnabled()
    )
    qtbot.waitUntil(lambda: not brain_panel.poll.isActive())


def test_error(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    def bad(game: Extracted, row: int) -> ir.Program:
        raise ValueError("a routine does not end")

    browsing_workspace.decode_brain = bad
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    qtbot.waitUntil(lambda: brain_panel.note.title.text() == "No AI script to show")
    assert (
        brain_panel.note.hint.text() == browsing_workspace.brain_error(75)
        and "a routine does not end" in brain_panel.note.hint.text()
    )
    assert (
        brain_panel.model.view is None
        and brain_panel.main.currentWidget() is brain_panel.note
        and not brain_panel.query.isEnabled()
    )
    qtbot.waitUntil(lambda: not brain_panel.poll.isActive())
    assert brain_panel.species.isEnabled()  # another species is a click away


def test_no_script(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    def none(game: Extracted, row: int) -> ir.Program:
        raise brain.NoScript(row)

    browsing_workspace.decode_brain = none
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    qtbot.waitUntil(lambda: brain_panel.note.title.text() == "No AI script to show")
    assert brain_panel.note.hint.text() == "Tigrex (em75) has no AI script the studio reads"


def test_no_species(qtbot: Any, brain_ws: MonsterWorkspace) -> None:
    assert brain_ws.brain_species is None
    brain_panel = make(qtbot, brain_ws, ready=False)
    assert (
        brain_panel.note.title.text() == "No monster to read"
        and brain_panel.main.currentWidget() is brain_panel.note
    )
    assert brain_panel.species.currentData() == "" and not brain_panel.query.isEnabled()
    qtbot.waitUntil(
        lambda: brain_panel.species.count() == 4
    )  # the choice's words, then the scanned rows
    assert [brain_panel.species.itemData(index) for index in range(4)] == ["", "75", "76", "88"]
    brain_panel.species.setCurrentIndex(2)
    brain_panel.species.activated.emit(2)
    qtbot.waitUntil(lambda: brain_panel.model.view is not None)
    assert (
        view(brain_panel).row == 76
        and brain_panel.species.currentData() == "76"
        and brain_panel.species.count() == 3
    )
    qtbot.waitUntil(lambda: not brain_panel.poll.isActive())


def test_no_game(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for place in places.PLACES:
        monkeypatch.delenv(place.env, raising=False)
    workspace = MonsterWorkspace()
    workspace.browse_brain(75)
    brain_panel = make(qtbot, workspace, ready=False)
    assert (
        brain_panel.pages.currentWidget() is brain_panel.gate
        and brain_panel.gate.title.text() == "No game files"
    )
    assert (
        workspace.brain_note in brain_panel.gate.hint.text()
        and "Setup" in brain_panel.gate.hint.text()
    )
    assert not brain_panel.poll.isActive() and workspace._brain_pool is None  # nothing was started
    workspace.close()


def test_game_set_up_later(
    qtbot: Any, browsing_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    browsing_workspace.brain_note = (
        "no MHFU extraction found (choose it under Setup on the start page)"
    )
    gone = [True]
    real = browsing_workspace._brain_game
    monkeypatch.setattr(browsing_workspace, "_brain_game", lambda: None if gone[0] else real())
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    assert brain_panel.pages.currentWidget() is brain_panel.gate
    gone[0] = False
    brain_panel.hide()
    brain_panel.show()
    qtbot.waitUntil(lambda: brain_panel.model.view is not None)
    assert brain_panel.pages.currentWidget() is not brain_panel.gate


def test_hidden_does_not_poll(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    release = threading.Event()
    browsing_workspace.decode_brain = lambda game, row: (release.wait(10), program())[1]
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    assert brain_panel.poll.isActive()
    brain_panel.hide()
    assert not brain_panel.poll.isActive()
    release.set()
    brain_panel.show()
    qtbot.waitUntil(lambda: brain_panel.model.view is not None)


def test_sync_is_cheap(panel: BrainPanel, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    for name in ("brain", "brain_rows", "brain_headers", "brain_error"):
        monkeypatch.setattr(
            panel.workspace, name, lambda *args, method=name, **kwargs: calls.append(method)
        )
    for _ in range(50):
        panel.sync()
    assert calls == []
    panel.workspace.browse_brain(76)
    panel.sync()
    assert "brain" in calls  # another species is noticed


def test_tips(panel: BrainPanel) -> None:
    assert kit.missing_tips(panel) == []
    panel.more.set_open(True)
    assert kit.missing_tips(panel) == []
    panel.pages.show_page(False)
    assert kit.missing_tips(panel) == []
    assert panel.studio.errors == []


# ---- follow the game --------------------------------------------------------------------------- #


class Inline:
    """An executor that runs a call as it is asked, so a poll's read is done at once."""

    def submit(self, func: Callable[..., Any], *args: Any) -> Future[Any]:
        done: Future[Any] = Future()
        try:
            done.set_result(func(*args))
        except Exception as error:
            done.set_exception(error)
        return done

    def shutdown(self, *_: Any, **_kwargs: Any) -> None:
        pass


class Running:
    """A game for Follow to read: `monsters` is what each read finds, `time` the clock (seconds)."""

    def __init__(self, workspace: MonsterWorkspace) -> None:
        self.workspace = workspace
        self.time = [0.0]
        self.monsters: dict[int, Any] = {2: state(0x1008)}
        self.running = True
        self.asked: list[int] = []
        workspace._pool = Inline()  # type: ignore[assignment]
        workspace.read_follow = self.read
        workspace.game_running = lambda: self.running
        workspace.follow.clock = lambda: self.time[0]

    def read(self, attach: Any, row: int, known: Any = None, seen: Any = None) -> brain_game.Read:
        self.asked.append(row)
        return brain_game.Read(row, dict(self.monsters), None)

    def tick(self, brain_panel: BrainPanel, reads: int = 1) -> None:
        """A period on, each: a tick asks and the next takes the answer."""
        for _ in range(reads + 1):
            self.time[0] += brain_game.PERIOD
            brain_panel._tick()


@pytest.fixture
def run(browsing_workspace: MonsterWorkspace) -> Running:
    return Running(browsing_workspace)


def follow(brain_panel: BrainPanel, running: Running) -> None:
    """Follow on, and one read taken."""
    brain_panel.following.setChecked(True)
    running.tick(brain_panel)


def marks_at(brain_panel: BrainPanel, row: int) -> list[str]:
    return [
        marker.kind
        for marker in brain_panel.model.data(brain_panel.model.index_of(row, TEXT), MARKS)
    ]


def test_follow_marks_the_lines(panel: BrainPanel, run: Running) -> None:
    call, enter = row_of(panel, "call 0"), row_of(panel, "enter 3 0 0")
    assert not panel.following.isChecked() and not panel.live.isVisible()
    assert panel.tree.isColumnHidden(PC) and not panel.ticker.isActive()
    panel.following.setChecked(True)
    assert panel.workspace.follow.enabled and panel.live.isVisible() and panel.ticker.isActive()
    assert panel.ticker.interval() == 1000 and not panel.tree.isColumnHidden(PC)
    run.tick(panel)
    assert run.asked[0] == 75
    assert marks_at(panel, call) == ["next"] and marks_at(panel, enter) == ["playing"]
    assert panel.model.data(panel.model.index_of(call, PC), MARKS)[0].kind == "next"
    assert panel.live.text() == "following · slot 2" and panel.following.isChecked()
    assert marks_at(panel, row_of(panel, "routine r_b")) == []


def test_follow_goes_to_next_as_it_moves(panel: BrainPanel, run: Running) -> None:
    call, goto, second_row = (row_of(panel, text) for text in ("call 0", "goto 1", "routine r_b"))
    follow(panel, run)
    assert cursor(panel) == call and opened(panel, row_of(panel, "routine r_a"))
    run.monsters = {2: state(0x1014)}
    run.tick(panel)
    assert cursor(panel) == goto and marks_at(panel, goto) == ["next"]
    assert marks_at(panel, call) == [] and panel.following.isChecked()
    assert panel.history.rows == []  # the history is the user's
    run.monsters = {2: state(0x1018)}  # r_b: a routine folded until now
    run.tick(panel)
    assert opened(panel, second_row) and not opened(panel, row_of(panel, "routine r_a"))


def test_a_parked_line_is_kept_in_sight(panel: BrainPanel, run: Running) -> None:
    row, second_row, third_row = (row_of(panel, f"routine r_{x}") for x in "abc")
    run.monsters = {2: state(0x1008, parked={0x20: 0x1018})}  # r_b's enter
    follow(panel, run)
    assert opened(panel, row) and opened(panel, second_row) and not opened(panel, third_row)
    assert marks_at(panel, row_of(panel, "enter 0 3 0")) == ["parked"]
    run.monsters = {2: state(0x1014, parked={0x20: 0x1018})}  # next moves, within r_a
    run.tick(panel)
    assert opened(panel, row) and opened(panel, second_row)
    run.monsters = {2: state(0x1014)}  # nothing parks in r_b now, and the next move folds it
    run.tick(panel)
    run.monsters = {2: state(0x1008)}
    run.tick(panel)
    assert opened(panel, row) and not opened(panel, second_row)


def test_follow_leaves_the_view_where_it_is_while_next_stays(
    panel: BrainPanel, run: Running
) -> None:
    follow(panel, run)
    other = row_of(panel, "routine r_c")
    panel.tree.setCurrentIndex(panel.model.index_of(other, TEXT))  # a click is no navigation
    run.tick(panel)
    assert cursor(panel) == other and panel.following.isChecked()


def test_the_marks_are_drawn_in_the_gutter(panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    call = row_of(panel, "call 0")
    rect = panel.tree.visualRect(panel.model.index_of(call, PC))
    pill = panel.tree.viewport().grab().toImage()
    pill_point = (rect.left() + PAD + 2, rect.center().y())
    assert pill.pixelColor(*pill_point).name() == theme.mark("next").name()
    blank = panel.tree.visualRect(panel.model.index_of(row_of(panel, "routine r_a"), PC))
    cell = {
        pill.pixel(x, y) for x in range(blank.left(), blank.right()) for y in range(blank.height())
    }
    assert len(cell) == 1  # no address, no tag


def test_a_label_follows_the_line(panel: BrainPanel, run: Running) -> None:
    run.monsters = {2: state(0x1008, pair=(0, 3), parked={0x20: 0x1010})}
    follow(panel, run)
    enter = row_of(panel, "enter 3 0 0")
    (mark,) = panel.model.data(panel.model.index_of(enter, TEXT), MARKS)
    assert mark.label == "plays 0 3 instead (anim 9)"
    assert panel.model.data(panel.model.index_of(row_of(panel, "enter 1 4 0"), TEXT), MARKS)


def test_the_status_says_what_the_game_lacks(panel: BrainPanel, run: Running) -> None:
    run.running = False
    panel.following.setChecked(True)
    assert panel.live.text() == brain_game.NO_GAME and panel.model.marks == {}
    run.running = True
    run.monsters = {}
    run.tick(panel, 2)
    assert panel.live.text() == "no Tigrex (em75) in the game" and panel.model.marks == {}


def test_follow_off_clears_the_marks(panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    assert panel.model.marks
    panel.following.setChecked(False)
    assert (
        panel.model.marks == {}
        and not panel.live.isVisible()
        and not panel.workspace.follow.enabled
    )
    assert panel.tree.isColumnHidden(PC) and not panel.ticker.isActive()
    asked = len(run.asked)
    run.tick(panel)
    assert len(run.asked) == asked


def test_the_gutter_keeps_the_addresses(panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    tags = panel.tree.columnWidth(PC)
    assert not panel.tree.isColumnHidden(PC) and tags > 0 and not panel.delegate.addresses
    panel.more.set_open(True)
    panel.addresses.setChecked(True)
    assert panel.tree.columnWidth(PC) > tags and panel.delegate.addresses
    panel.following.setChecked(False)
    assert not panel.tree.isColumnHidden(PC)  # the addresses stay
    panel.addresses.setChecked(False)
    assert panel.tree.isColumnHidden(PC)


def test_follow_polls_only_while_shown(qtbot: Any, panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    assert panel.ticker.isActive()
    panel.hide()
    assert not panel.ticker.isActive() and panel.workspace.follow.enabled
    panel.show()
    assert panel.ticker.isActive()


def test_follow_switches_to_the_header_the_monster_runs(
    qtbot: Any, browsing_workspace: MonsterWorkspace
) -> None:
    def two() -> ir.Program:
        brain_program = program()
        brain_program.headers()[1].address = H1
        return brain_program

    decoding(browsing_workspace, two)
    running = Running(browsing_workspace)
    brain_panel = make(qtbot, browsing_workspace)
    running.monsters = {2: state(0x1008, header=H1)}
    brain_panel.following.setChecked(True)
    running.tick(brain_panel)
    qtbot.waitUntil(
        lambda: brain_panel.model.view is not None and brain_panel.model.view.header == "h1"
    )
    assert brain_panel.variant.currentData() == "h1" and brain_panel.following.isChecked()
    call = next(
        row for row, line in enumerate(view(brain_panel).lines) if line.text.strip() == "call 0"
    )
    assert marks_at(brain_panel, call) == ["next"] and cursor(brain_panel) == call
    running.monsters = {2: state(0x1008, header=H0)}  # and back, with no help from the user
    running.tick(brain_panel)
    qtbot.waitUntil(
        lambda: brain_panel.model.view is not None and brain_panel.model.view.header == "h0"
    )
    assert brain_panel.following.isChecked() and marks_at(
        brain_panel, row_of(brain_panel, "call 0")
    ) == ["next"]


def test_follow_waits_for_the_script(qtbot: Any, browsing_workspace: MonsterWorkspace) -> None:
    release = threading.Event()
    browsing_workspace.decode_brain = lambda game, row: (release.wait(10), program())[1]
    running = Running(browsing_workspace)
    brain_panel = make(qtbot, browsing_workspace, ready=False)
    brain_panel.following.setChecked(True)
    running.tick(brain_panel)
    assert running.asked == [] and brain_panel.live.text() == brain_game.READING
    release.set()
    qtbot.waitUntil(lambda: brain_panel.model.view is not None)
    running.tick(brain_panel)
    assert marks_at(brain_panel, row_of(brain_panel, "call 0")) == ["next"]


def test_another_species_drops_the_marks(qtbot: Any, panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    panel.workspace.browse_brain(76)  # a new document, say: not the user's move in this tab
    panel.sync()
    assert panel.following.isChecked() and panel.model.marks == {}
    qtbot.waitUntil(lambda: panel.model.view is not None and panel.model.view.row == 76)
    assert panel.live.text() == brain_game.READING


@pytest.mark.parametrize(
    "proceed",
    ["goto", "link", "find", "outline", "back", "forward", "species", "variant"],
)
def test_going_anywhere_ends_follow(
    qtbot: Any, panel: BrainPanel, run: Running, proceed: str
) -> None:
    panel.goto(row_of(panel, "goto 1"))
    panel.goto(row_of(panel, "call 0"))
    if proceed == "forward":
        panel.back.click()  # one step ahead again
    qtbot.waitUntil(lambda: panel.species.count() == 3)
    follow(panel, run)
    assert panel.following.isChecked()
    match proceed:
        case "goto":
            panel.goto(row_of(panel, "routine r_b"))
        case "link":
            panel._follow(row_of(panel, "goto 1"))
        case "find":
            panel.query.setText("enter")
            qtbot.keyClick(panel.query, Qt.Key.Key_Return)
        case "outline":
            lists = panel.lists
            click(lists, lists.visualItemRect(lists.topLevelItem(0).child(1)).center())
        case "back":
            panel.back.click()
        case "forward":
            panel.forward.click()
        case "species":
            panel.species.setCurrentIndex(1)
            panel.species.activated.emit(1)
        case "variant":
            panel.variant.setCurrentIndex(1)
            panel.variant.activated.emit(1)
    assert not panel.following.isChecked() and not panel.workspace.follow.enabled
    assert panel.model.marks == {} and not panel.ticker.isActive() and not panel.live.isVisible()


def test_a_step_with_nowhere_to_go_keeps_follow(panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    panel._step(True)  # Alt+Left with no history
    assert panel.following.isChecked()


def test_follow_has_tips(panel: BrainPanel, run: Running) -> None:
    follow(panel, run)
    assert kit.missing_tips(panel) == [] and panel.following.toolTip()
    assert panel.studio.errors == []


# ---- the window ---------------------------------------------------------------------------- #


class Hosted(FakeWorkspace):
    """A fake workspace carrying the monster workspace's own Brain tab."""

    def __init__(self, own: MonsterWorkspace) -> None:
        super().__init__("monster")
        self.own = own

    def docks(self) -> tuple[Dock, ...]:
        [spec] = [dock for dock in self.own.docks() if dock.label == "Brain"]
        return (*super().docks(), spec)


def test_dock() -> None:
    [dock] = [dock_spec for dock_spec in MonsterWorkspace().docks() if dock_spec.label == "Brain"]
    assert dock.area == "centre" and not dock.shown and dock.tip


def test_window(
    make_window: Callable[..., Any], qtbot: Any, browsing_workspace: MonsterWorkspace
) -> None:
    host = Hosted(browsing_workspace)
    window = make_window(host)
    panel = window.findChild(BrainPanel)
    assert panel is not None and not panel.isVisible() and panel.model.view is None
    assert [window.tabs.tabText(index) for index in range(window.tabs.count())] == [
        "3D view",
        "Brain",
    ]
    assert kit.missing_tips(panel) == []
    [opener] = [action for action in window.panels_menu.actions() if action.text() == "Brain"]
    opener.trigger()
    window.sync()
    qtbot.waitUntil(lambda: panel.model.view is not None)
    assert panel.isVisible() and window.centre.currentWidget() is panel and shown(panel)
    qtbot.waitUntil(lambda: not panel.poll.isActive())
    window.show_tab("3D view")
    assert not panel.isVisible() and not panel.poll.isActive()
    assert window.studio.errors == []


# ---- the editor over a brain file ------------------------------------------------------------- #


class Clock:
    """The debounce's clock: a test moves it."""

    def __init__(self) -> None:
        self.time = 0.0

    def __call__(self) -> float:
        return self.time


def new_pak(tmp_path: Path, synthetic_pac: bytes, monkeypatch: pytest.MonkeyPatch) -> Extracted:
    """An extraction with Tigrex's and its sibling's model PAC; no stick, a cache of its own."""
    (tmp_path / "data_files").mkdir()
    for species_id in (75, 76):
        pac = tmp_path / "data_files" / f"file_{files.monster_pac(species_id):05d}.bin"
        pac.write_bytes(synthetic_pac)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "no-stick"),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return Extracted(tmp_path)


def new_editor_ws(pak: Extracted, intel75: SpeciesIntel, clock: Clock) -> MonsterWorkspace:
    """The Tigrex open on an empty brain file, over a fake decode of `world`."""
    workspace = MonsterWorkspace(Data(pak, pak))
    workspace.intel_cache[75] = intel75
    workspace.decode_brain = lambda game, row: world(row)
    workspace.scan_brain = lambda game: {75: 75, 76: 75}
    workspace.clock = clock
    workspace.open(pak.path(files.monster_pac(75)))
    return workspace


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def pak(tmp_path: Path, synthetic_pac: bytes, monkeypatch: pytest.MonkeyPatch) -> Extracted:
    return new_pak(tmp_path, synthetic_pac, monkeypatch)


@pytest.fixture
def edit_ws(pak: Extracted, intel75: SpeciesIntel, clock: Clock) -> Iterator[MonsterWorkspace]:
    workspace = new_editor_ws(pak, intel75, clock)
    yield workspace
    workspace.close()


def settle(brain_panel: BrainPanel, clock: Clock) -> None:
    """The panel's timer, by hand: the clock passes the debounce each turn, until the build is in
    and shown with its budget."""
    stop = time.monotonic() + 20
    while True:
        clock.time += monster_workspace.DEBOUNCE
        brain_panel._pull()
        if (
            not brain_panel.workspace.brain_pending(75)
            and brain_panel.workspace.brain_built(75) is brain_panel._built
            and brain_panel.status.text()
        ):
            return
        assert time.monotonic() < stop, "the build did not finish"
        time.sleep(0.002)


@pytest.fixture
def editor(qtbot: Any, edit_ws: MonsterWorkspace, clock: Clock) -> BrainPanel:
    """The panel on `edit_ws`, with the first build shown."""
    brain_panel = make(qtbot, edit_ws)
    settle(brain_panel, clock)
    return brain_panel


def test_a_species_file_makes_the_tab_the_editor(editor: BrainPanel) -> None:
    brain_panel = editor
    brain_view = view(brain_panel)
    assert (
        brain_panel._editing
        and brain_panel.tree.editing
        and brain_panel.left.currentWidget() is brain_panel.outline
    )
    assert (
        brain_panel.tools.isVisible()
        and brain_panel.graph_slot.isVisible()
        and brain_panel.bar_slot.isVisible()
    )
    assert brain_view.header == "h1" and shown(brain_panel) == [
        brain_view.lines[row].text for row in brain_view.top
    ]
    budget = brain_panel.workspace.brain_budget(75)
    assert (
        budget is not None
        and brain_panel.status.text()
        == f"longest run {monster_workspace.budget_text(budget)} instructions"
    )
    assert kit.missing_tips(brain_panel) == [] and brain_panel.studio.errors == []


def test_another_overlays_species_opens_that_monster(
    editor: BrainPanel, pak: Extracted, synthetic_pac: bytes
) -> None:
    brain_panel, workspace = editor, editor.workspace
    rathian = pak.path(files.monster_pac(1))
    rathian.write_bytes(synthetic_pac)
    workspace.scan_brain = lambda game: {75: 75, 76: 75, 1: 1}
    brain_panel._pull()
    asked: list[Path] = []
    brain_panel.studio.open_later = lambda path: bool(asked.append(Path(path)))  # type: ignore[method-assign]
    assert (
        workspace.brain_model(76) is None and workspace.brain_model(2) is None
    )  # served here; no model
    brain_panel._pick_species("1")
    assert (
        asked == [rathian] and workspace.brain_species == 75
    )  # its model opens, as File > Open does
    assert brain_panel.species.currentData() == "75"  # until then the list names the script shown
    brain_panel._pick_species("76")
    assert (
        asked == [rathian] and workspace.brain_species == 76
    )  # the open file serves it: read in place


def test_the_monster_opens_after_its_unsaved_edits_are_answered(
    editor: BrainPanel, pak: Extracted, synthetic_pac: bytes, clock: Clock
) -> None:
    brain_panel, workspace = editor, editor.workspace
    pak.path(files.monster_pac(1)).write_bytes(synthetic_pac)
    workspace.scan_brain = lambda game: {75: 75, 76: 75, 1: 1}
    assert workspace.edit_brain(brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5))
    answers = iter(["cancel", "discard"])
    brain_panel.studio.ask_discard = lambda names: next(answers)
    brain_panel._pick_species("1")
    brain_panel.studio.wait()
    assert (
        workspace.species_doc is not None
        and workspace.species_doc.overlay == 75
        and workspace.species_doc.dirty
    )
    brain_panel.sync()
    assert brain_panel.species.currentData() == "75"
    brain_panel._pick_species("1")
    brain_panel.studio.wait()
    assert (
        workspace.species_doc is not None
        and workspace.species_doc.overlay == 1
        and workspace.brain_species == 1
    )


def test_a_port_view_stays_read_only(panel: BrainPanel) -> None:
    brain_panel = panel
    assert (
        not brain_panel._editing
        and not brain_panel.tree.editing
        and brain_panel.left.currentWidget() is brain_panel.lists
    )
    assert (
        not brain_panel.tools.isVisible()
        and not brain_panel.graph_slot.isVisible()
        and not brain_panel.bar_slot.isVisible()
    )
    brain_panel.tree.setCurrentIndex(
        brain_panel.model.index_of(row_of(brain_panel, "enter 3 0 0"), TEXT)
    )
    assert (
        brain_panel.tree.menu() is None
        and brain_panel.workspace.brain_focus is None
        and brain_panel.workspace.brain_focused == 0
    )
    assert (
        brain_panel.model.edit_kind(0) == ""
        and not brain_panel.model.is_dead(1)
        and brain_panel.studio.errors == []
    )


def test_a_row_the_file_does_not_serve_reads_only(qtbot: Any, editor: BrainPanel) -> None:
    brain_panel = editor
    brain_panel.workspace.browse_brain(88)
    brain_panel.sync()
    qtbot.waitUntil(lambda: brain_panel.model.view is not None and brain_panel.model.view.row == 88)
    assert (
        not brain_panel._editing
        and brain_panel.left.currentWidget() is brain_panel.lists
        and not brain_panel.tools.isVisible()
    )
    brain_panel.workspace.browse_brain(76)  # served by the same overlay: editable again
    brain_panel.sync()
    qtbot.waitUntil(lambda: brain_panel._editing and view(brain_panel).row == 76)
    assert brain_panel.left.currentWidget() is brain_panel.outline and brain_panel.tools.isVisible()


def test_the_outline_groups_the_routines(editor: BrainPanel) -> None:
    outline = editor.outline
    groups = [outline.topLevelItem(index).text(0) for index in range(outline.topLevelItemCount())]
    assert groups == ["Decisions (2)", "Calls (2)"]
    rows = {row: outline.items[row].data(0, ROW) for row in outline.items}
    assert list(rows) == ["base_0", "base_1", "call_0", "call_1"]
    assert (
        outline.items["base_0"].text(0) == "base_0"
        and outline.items["base_0"].text(1) == "\u2190 1"
    )
    assert outline.items["base_1"].text(1) == "" and outline.items["call_0"].text(1) == "\u2190 1"
    assert details(rows["base_0"])[0] == ("Top", "muted")
    assert details(rows["base_0"])[2:] == [("shared", "muted"), ("11 nodes", "muted")]
    assert details(rows["base_0"])[1] == (rows["base_0"].hint, "muted") and rows["base_0"].hint
    assert [detail for detail, _ in details(rows["call_1"])][1:] == ["shared", "7 nodes"]
    assert "Top" in outline.items["base_0"].toolTip(0) and "base 0" in outline.items[
        "base_0"
    ].toolTip(0)
    assert outline.items["base_0"].toolTip(1) and not outline.items["base_1"].toolTip(1)


def test_an_edit_shows_on_its_row(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 5 0 0"), 5, 3)
    )
    assert brain_panel.workspace.edit_brain(
        brain_edit.insert_entry(brain_edit.Place.end("call_1"), brain_edit.PALETTE["Moves"][0])
    )
    settle(brain_panel, clock)
    rows = {row: brain_panel.outline.items[row].data(0, ROW) for row in brain_panel.outline.items}
    assert rows["base_1"].edited and rows["call_1"].edited and not rows["base_0"].edited
    assert details(rows["call_1"])[-1] == ("8 nodes", "muted")


def test_the_outline_keeps_its_place(editor: BrainPanel) -> None:
    outline = editor.outline
    calls = next(
        outline.topLevelItem(index)
        for index in range(2)
        if outline.topLevelItem(index).text(0).startswith("Calls")
    )
    calls.setExpanded(False)
    outline.select("base_1")
    outline.verticalScrollBar().setValue(0)
    outline.show_outline(editor.workspace.brain_outline(75, "h1"), editor.workspace.brain_names(75))
    assert not outline.topLevelItem(1).isExpanded() and outline.topLevelItem(0).isExpanded()
    assert outline.routine() == "base_1" and set(outline.items) == {
        "base_0",
        "base_1",
        "call_0",
        "call_1",
    }
    outline.show_outline(None, {})
    assert outline.topLevelItemCount() == 0 and outline.items == {} and outline.routine() is None


def test_a_click_on_a_routine_shows_it(editor: BrainPanel) -> None:
    brain_panel, outline = editor, editor.outline
    item = outline.items["call_1"]
    outline.itemClicked.emit(item, 0)
    assert (
        brain_panel.workspace.brain_routine == "call_1"
        and brain_panel.workspace.brain_focus is None
    )
    assert cursor(brain_panel) == row_of(brain_panel, "routine call_1") and opened(
        brain_panel, cursor(brain_panel)
    )
    assert outline.routine() == "call_1" and brain_panel.studio.errors == []
    outline.itemActivated.emit(outline.items["base_1"], 0)  # Return does the same
    assert cursor(brain_panel) == row_of(brain_panel, "routine base_1")


def test_reached_from_lists_the_callers(editor: BrainPanel) -> None:
    brain_panel, outline = editor, editor.outline
    row = outline.items["base_0"].data(0, ROW)
    menu = outline.reach_menu(row)
    assert [action.text() for action in menu.actions()] == ["base_1 (1 call)"]
    menu.actions()[0].trigger()  # the first call: base_1's goto
    assert (
        brain_panel.workspace.brain_focus == node_of(brain_panel, "goto 0")
        and brain_panel.workspace.brain_routine == "base_1"
    )
    assert cursor(brain_panel) == row_of(brain_panel, "goto 0")
    outline.itemClicked.emit(outline.items["base_1"], 1)  # a row with no caller: the click shows it
    assert cursor(brain_panel) == row_of(brain_panel, "routine base_1")


def test_the_cursor_tells_the_workspace(editor: BrainPanel) -> None:
    brain_panel = editor
    line = row_of(brain_panel, "enter 6 1 0")
    brain_panel.tree.setCurrentIndex(brain_panel.model.index_of(line, TEXT))
    assert (
        brain_panel.workspace.brain_focus == node_of(brain_panel, "enter 6 1 0")
        and brain_panel.workspace.brain_routine == "call_1"
    )
    assert brain_panel.workspace.brain_header == "h1" and brain_panel.outline.routine() == "call_1"
    brain_panel.tree.setCurrentIndex(
        brain_panel.model.index_of(row_of(brain_panel, "routine call_0"), TEXT)
    )
    assert (
        brain_panel.workspace.brain_focus is None
        and brain_panel.workspace.brain_routine == "call_0"
    )
    focused = brain_panel.workspace.brain_focused
    brain_panel.tree.setCurrentIndex(
        brain_panel.model.index_of(row_of(brain_panel, "table call_l: call_0 call_1 -"), TEXT)
    )
    assert brain_panel.workspace.brain_focused == focused  # a list is no place of the script
    assert brain_panel.studio.errors == []


def test_a_place_asked_for_selects_its_line(editor: BrainPanel) -> None:
    brain_panel = editor
    brain_panel.workspace.follow.enabled = True
    brain_panel.following.setChecked(True)
    assert brain_panel.workspace.show_brain_node(node_of(brain_panel, "enter 4 1 0"))
    brain_panel.sync()
    assert cursor(brain_panel) == row_of(brain_panel, "enter 4 1 0") and opened(
        brain_panel, row_of(brain_panel, "routine call_0")
    )
    assert not brain_panel.workspace.follow.enabled and brain_panel.history.rows[-1] == cursor(
        brain_panel
    )  # a jump ends Follow
    brain_panel.workspace.show_brain_node(None, "base_1")
    brain_panel.sync()
    assert (
        cursor(brain_panel) == row_of(brain_panel, "routine base_1")
        and brain_panel.outline.routine() == "base_1"
    )
    brain_panel.workspace.reveal(
        ("node", node_of(brain_panel, "wait 3"))
    )  # the shell's way, from a finding
    brain_panel.sync()
    assert cursor(brain_panel) == row_of(brain_panel, "wait 3")
    assert brain_panel.history.back() == row_of(brain_panel, "routine base_1")


def test_the_graph_hooks(editor: BrainPanel) -> None:
    brain_panel = editor
    brain_panel.on_node(node_of(brain_panel, "enter 1 1 0"))
    assert brain_panel.workspace.brain_focus == node_of(brain_panel, "enter 1 1 0") and cursor(
        brain_panel
    ) == row_of(brain_panel, "enter 1 1 0")
    brain_panel.on_node("call_1")  # a routine's name is a place too
    assert cursor(brain_panel) == row_of(brain_panel, "routine call_1")
    brain_panel.on_node(None)
    brain_panel.on_node("no such node")
    assert cursor(brain_panel) == row_of(brain_panel, "routine call_1")
    arm = node_of(brain_panel, "branch 16")
    brain_panel.on_scope("base_0", arm)
    assert (
        brain_panel.workspace.brain_routine == "base_0" and brain_panel.workspace.brain_scope == arm
    )
    assert (
        cursor(brain_panel) == row_of(brain_panel, "branch 16")
        and brain_panel.outline.routine() == "base_0"
    )
    brain_panel.on_scope("base_1", "")
    assert brain_panel.workspace.brain_scope == "" and cursor(brain_panel) == row_of(
        brain_panel, "routine base_1"
    )
    assert brain_panel.studio.errors == []


def test_a_rebuild_keeps_the_place(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    brain_panel.goto(row_of(brain_panel, "enter 6 1 0"))
    brain_panel.goto(row_of(brain_panel, "goto 0"))
    brain_panel.tree.expand(brain_panel.model.index_of(row_of(brain_panel, "routine call_0")))
    first = view(brain_panel)
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5)
    )
    settle(brain_panel, clock)
    brain_view = view(brain_panel)
    assert brain_view is not first and brain_view.row == 75 and brain_view.header == first.header
    assert cursor(brain_panel) == row_of(brain_panel, "goto 0") and opened(
        brain_panel, row_of(brain_panel, "routine base_1")
    )
    assert opened(brain_panel, row_of(brain_panel, "routine call_0")) and not opened(
        brain_panel, row_of(brain_panel, "routine call_1")
    )
    assert [brain_view.lines[row].text.strip() for row in brain_panel.history.rows] == [
        "enter 6 5 0",
        "goto 0",
    ]
    assert (
        brain_panel.history.position == 1
        and brain_panel.history.can_back
        and not brain_panel.history.can_forward
    )
    assert brain_panel.studio.errors == []


def test_a_node_that_is_gone_leaves_its_routine(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    brain_panel.goto(row_of(brain_panel, "enter 5 1 0"))
    assert brain_panel.workspace.edit_brain(brain_edit.delete(node_of(brain_panel, "enter 5 1 0")))
    settle(brain_panel, clock)
    assert cursor(brain_panel) == row_of(brain_panel, "routine base_1")
    assert "enter 5 1 0" not in shown_all(brain_panel)


def test_a_new_build_stales_the_findings(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    brain_panel.studio.findings.get(brain_panel.workspace.document)
    assert not brain_panel.studio.findings._stale
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5)
    )
    settle(brain_panel, clock)
    assert brain_panel.studio.findings._stale
    brain_panel.studio.findings.get(brain_panel.workspace.document)
    brain_panel._pull()
    assert not brain_panel.studio.findings._stale  # the same build is no news


def test_building_is_said_while_it_builds(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5)
    )
    brain_panel.sync()
    assert brain_panel.status.text() == "building\u2026" and brain_panel.poll.isActive()
    assert not brain_panel.send.isEnabled() and "still building" in brain_panel.send.toolTip()
    settle(brain_panel, clock)
    assert brain_panel.status.text().startswith("longest run") and not brain_panel.poll.isActive()


def test_a_build_with_errors_is_said(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 9, 0)
    )  # main past 0..7
    settle(brain_panel, clock)
    row = brain_panel.outline.items["call_1"].data(0, ROW)
    assert row.findings == 2 and details(row)[-1] == ("2 findings", "error")
    assert row.level == "error" and not brain_panel.outline.items["base_0"].data(0, ROW).findings
    assert (
        brain_panel.workspace.brain_built(75) is not None
        and not brain_panel.workspace.brain_built(75).ok
    )
    assert (
        "main 9" in brain_panel.send.toolTip()
        and not brain_panel.send.isEnabled()
        and not brain_panel.push.isEnabled()
    )
    assert brain_panel.status.text().startswith(
        "longest run"
    )  # the build has a budget; the errors are Findings'


# ---- Send, Push and Count --------------------------------------------------------------------- #


@pytest.fixture
def stick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "PSP"
    (root / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(root),))
    return root


def test_send_waits_for_a_stick(
    editor: BrainPanel, stick: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brain_panel = editor
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(stick.parent / "none"),))
    brain_panel.sync()
    assert not brain_panel.send.isEnabled() and "memory stick" in brain_panel.send.toolTip()
    assert (
        brain_panel.push.isEnabled() and brain_panel.push.toolTip() == PUSH_TIP
    )  # Push goes to the game, not a stick
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(stick),))
    brain_panel.sync()
    assert brain_panel.send.isEnabled() and brain_panel.send.toolTip() == SEND_TIP


def test_send_puts_the_build_on_the_stick(editor: BrainPanel, stick: Path, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5)
    )
    settle(brain_panel, clock)
    brain_panel.sync()
    assert brain_panel.send.isEnabled()
    brain_panel.send.click()
    built = brain_panel.workspace.brain_built(75)
    box = stick / inject.BRAIN_SUBDIR / inject.brain_filename(75)
    assert (
        brain_panel.workspace.message == monster_workspace.SENT
        and box.read_bytes() == built.container
    )
    assert brain_panel.studio.message == monster_workspace.SENT and brain_panel.studio.errors == []


def test_push_writes_the_build_into_the_game(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5)
    )
    settle(brain_panel, clock)
    calls: list[Any] = []
    brain_panel.workspace.game_session = lambda: nullcontext("session")

    def push(session: Any, prog: ir.Program, img: Any) -> Pushed:
        calls.append((session, prog, img))
        return Pushed(Plan((), ()), 0.01, where="the game")

    brain_panel.workspace.push_script = push
    brain_panel.sync()
    assert brain_panel.push.isEnabled()
    brain_panel.push.click()
    built = brain_panel.workspace.brain_built(75)
    assert (
        calls == [("session", built.program, built.image)]
        and brain_panel.workspace.message == monster_workspace.PUSHED
    )


def test_count_waits_for_a_followed_monster(editor: BrainPanel) -> None:
    brain_panel = editor
    assert (
        not brain_panel.counting.isEnabled()
        and brain_game.NOT_FOLLOWING in brain_panel.counting.toolTip()
    )
    brain_panel.workspace.follow.enabled = True
    brain_panel.sync()
    assert not brain_panel.counting.isEnabled()  # on, and nothing read yet
    brain_panel.workspace.follow.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    brain_panel.sync()
    assert brain_panel.counting.isEnabled() and brain_panel.counting.text() == "Count 30 s"


def test_count_shows_on_the_lines(qtbot: Any, editor: BrainPanel) -> None:
    brain_panel, workspace = editor, editor.workspace
    hub = node_of(brain_panel, "if_latch")
    pc = next(node.pc for node in workspace.brain_lift(75).nodes() if node.id == hub)
    workspace.follow.enabled = True
    workspace.follow.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    workspace.game_session = lambda: nullcontext("session")
    workspace.trace_script = lambda session, entity, sec: Trace(
        entity, sec, tuple(Step(10 * index, pc, 0x30) for index in range(3)), 0
    )
    brain_panel.sync()
    brain_panel.counting.click()
    assert (
        workspace.count.busy
        and not brain_panel.counting.isEnabled()
        and brain_panel.poll.isActive()
    )
    qtbot.waitUntil(lambda: workspace.count.result is not None, timeout=10000)
    assert brain_panel.model.counts == {hub: 3} and not workspace.count.busy
    assert brain_panel.status.text().endswith("counted 3 instructions in 30 s")
    assert brain_panel.counting.isEnabled() and not brain_panel.poll.isActive()
    row = row_of(brain_panel, "if_latch")
    assert brain_panel.model.data(brain_panel.model.index_of(row, TEXT), COUNT) == 3
    assert (
        brain_panel.model.data(
            brain_panel.model.index_of(row_of(brain_panel, "goto 0"), TEXT), COUNT
        )
        is None
    )
    brain_panel.following.setChecked(True)
    brain_panel.following.setChecked(
        False
    )  # Follow off, as any navigation does: the count stays to read
    brain_panel._pull()
    assert workspace.count.result is not None and brain_panel.model.counts == {hub: 3}


def test_follow_off_drops_a_count_in_flight(qtbot: Any, editor: BrainPanel) -> None:
    brain_panel, workspace = editor, editor.workspace
    proceed = threading.Event()

    def trace(session: object, entity: int, sec: float) -> Trace:
        proceed.wait(10)
        return Trace(entity, sec, (), 0)

    workspace.game_session = lambda: nullcontext("session")
    workspace.trace_script = trace
    brain_panel.following.setChecked(True)
    workspace.follow.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    brain_panel.sync()
    brain_panel.counting.click()
    assert workspace.count.busy
    brain_panel.following.setChecked(False)
    proceed.set()
    qtbot.waitUntil(lambda: not workspace.count.busy, timeout=10000)
    assert workspace.count.result is None and brain_panel.model.counts == {}


def test_count_says_why_it_did_not_start(editor: BrainPanel, clock: Clock) -> None:
    brain_panel, workspace = editor, editor.workspace
    assert workspace.edit_brain(brain_edit.set_pair(node_of(brain_panel, "enter 6 1 0"), 6, 5))
    settle(brain_panel, clock)
    built = workspace.brain_built(75)
    assert built is not None
    workspace.follow.enabled = True
    workspace.follow.target = brain_game.Target(
        0x1234, brain_game.BUILD, (built.id or 0) + 1, 0x4000
    )  # another build
    brain_panel.sync()
    brain_panel.counting.click()
    assert "older build" in brain_panel.studio.message and brain_panel.studio.errors == []
    assert not workspace.count.busy and not brain_panel.poll.isActive()


def test_next_tags_its_routine_in_the_outline(editor: BrainPanel) -> None:
    brain_panel = editor
    running = Running(brain_panel.workspace)
    header_address = {
        header.header: header.address for header in brain_panel.workspace.brain_headers(75)
    }["h1"]
    line = view(brain_panel).lines[row_of(brain_panel, "goto 0")]
    running.monsters = {2: state(line.pc, header=header_address)}
    brain_panel.following.setChecked(True)
    running.tick(brain_panel)
    assert (
        brain_panel.workspace.follow.next_row == row_of(brain_panel, "goto 0")
        and brain_panel.outline.rows.next == "base_1"
    )
    assert (
        cursor(brain_panel) == row_of(brain_panel, "goto 0")
        and brain_panel.workspace.brain_focus is None
    )  # Follow moves no one else
    brain_panel.following.setChecked(False)
    assert brain_panel.outline.rows.next is None


def test_a_new_document_reloads_the_tab(qtbot: Any, editor: BrainPanel, pak: Extracted) -> None:
    brain_panel, first = editor, editor.workspace.species_doc
    brain_panel.workspace.open(pak.path(files.monster_pac(76)))
    assert (
        brain_panel.workspace.species_doc is not first and brain_panel.workspace.brain_species == 76
    )
    brain_panel.sync()
    qtbot.waitUntil(
        lambda: (
            brain_panel.model.view is not None
            and brain_panel.model.view.row == 76
            and brain_panel._editing
        )
    )
    assert brain_panel._doc is brain_panel.workspace.species_doc and brain_panel.outline.items


def test_follow_says_it_runs_your_edits(editor: BrainPanel, clock: Clock) -> None:
    brain_panel, finding = editor, editor.workspace.follow
    finding.enabled, finding.status = True, "following \u00b7 slot 2"
    finding.target = brain_game.Target(0x1234, brain_game.BUILD, 7, 0x4000)
    brain_panel._marks()
    assert brain_panel.live.text() == "following \u00b7 slot 2 \u00b7 runs your edits"
    finding.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    brain_panel._marks()
    assert brain_panel.live.text() == "following \u00b7 slot 2"


def test_plugged_widgets_are_synced(editor: BrainPanel) -> None:
    class Part(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.synced = 0

        def sync(self) -> None:
            self.synced += 1

    brain_panel, graph, bar = editor, Part(), Part()
    first = (brain_panel.graph_slot, brain_panel.bar_slot)
    brain_panel.plug(graph, bar)
    assert (
        brain_panel.graph_slot is graph
        and brain_panel.bar_slot is bar
        and brain_panel.views.widget(0) is graph
    )
    assert brain_panel.views.indexOf(first[0]) == -1
    brain_panel.sync()
    assert (graph.synced, bar.synced) == (1, 1) and graph.isVisible() and bar.isVisible()
    brain_panel.workspace.browse_brain(88)
    brain_panel.sync()
    assert not graph.isVisible() and not bar.isVisible()


def test_window_editor(
    make_window: Callable[..., Any], qtbot: Any, edit_ws: MonsterWorkspace
) -> None:
    workspace = make_window(Hosted(edit_ws))
    panel = workspace.findChild(BrainPanel)
    assert panel is not None
    [opener] = [action for action in workspace.panels_menu.actions() if action.text() == "Brain"]
    opener.trigger()
    workspace.sync()
    qtbot.waitUntil(lambda: panel._editing and panel.model.view is not None)
    assert panel.isVisible() and kit.missing_tips(panel) == []
    qtbot.waitUntil(lambda: bool(panel.status.text()) and not panel.poll.isActive())
    panel.tree.setCurrentIndex(panel.model.index_of(row_of(panel, "routine base_1"), TEXT))
    assert edit_ws.brain_routine == "base_1" and panel.outline.routine() == "base_1"
    workspace.show_tab("3D view")
    assert not panel.isVisible() and not panel.poll.isActive() and workspace.studio.errors == []


# ---- colours ----------------------------------------------------------------------------------- #


@pytest.mark.parametrize("family", theme.FAMILIES)
@pytest.mark.parametrize("dark", [True, False])
def test_theme_colours(family: str, dark: bool) -> None:
    theme_colours = theme.theme(family, dark)
    assert (
        set(theme_colours.code) == {*theme.CODE_KINDS, "label"}
        and len(set(theme_colours.code.values())) == 8
    )


def test_every_kind_has_a_colour() -> None:
    kinds = {line.kind for line in source.render(program(), "h0")}
    assert kinds <= set(theme.CODE_KINDS) and len(theme.CODE_KINDS) == 7


def test_current_theme(qapp: Any) -> None:
    theme.apply(theme.theme("Moss", True))
    dark = theme.code("flow")
    theme.apply(theme.theme("Moss", False))
    assert theme.code("flow") != dark and theme.code("no such kind") == theme.text()


@pytest.mark.parametrize("family", theme.FAMILIES)
@pytest.mark.parametrize("dark", [True, False])
def test_theme_marks(family: str, dark: bool) -> None:
    theme_colours = theme.theme(family, dark)
    assert (
        set(theme_colours.marks) == {*theme.MARK_KINDS, "ink"}
        and len(set(theme_colours.marks.values())) == 4
    )


def test_every_mark_has_a_colour() -> None:
    assert brain_game.KINDS == theme.MARK_KINDS


def test_current_marks(qapp: Any) -> None:
    theme.apply(theme.theme("Moss", True))
    dark = theme.mark("next")
    theme.apply(theme.theme("Moss", False))
    assert theme.mark("next") != dark and theme.mark("no such kind") == theme.accent()
    assert theme.mark("ink") != theme.mark("next")


# ---- the real scripts -------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def game(mhfu_data: Path) -> Extracted:
    return Extracted.find(mhfu_data)


@pytest.fixture
def real(game: Extracted) -> Iterator[MonsterWorkspace]:
    """The game's own scripts; no intel (labelling takes a minute) and no scan of every overlay."""
    workspace = MonsterWorkspace(Data(game, game))
    workspace.intel_cache.update({75: None, 1: None})
    workspace.scan_brain = lambda game: {75: 75, 1: 1}
    yield workspace
    workspace.close()


@pytest.mark.parametrize(("row", "lines"), [(75, 1700), (1, 10000)])
def test_real_speed(
    qtbot: Any, real: MonsterWorkspace, row: int, lines: int, capsys: pytest.CaptureFixture[str]
) -> None:
    real.browse_brain(row)
    start_time = time.perf_counter()
    brain_panel = make(qtbot, real)
    load = time.perf_counter() - start_time
    brain_view = view(brain_panel)
    assert len(brain_view.lines) >= lines and brain_view.header == brain.default_header(
        real._programs[real.extracted().root, row]
    )
    assert shown(brain_panel) == [brain_view.lines[row_index].text for row_index in brain_view.top]
    start_time = time.perf_counter()
    brain_panel.tree.expandAll()
    expand = time.perf_counter() - start_time
    start_time = time.perf_counter()
    every = shown(brain_panel)
    walk = time.perf_counter() - start_time
    assert every == [line.text for line in brain_view.lines]
    brain_panel.query.setText("enter")
    start_time = time.perf_counter()
    hits = len(brain_panel._matches)
    qtbot.keyClick(brain_panel.query, Qt.Key.Key_Return)
    first = time.perf_counter() - start_time
    start_time = time.perf_counter()
    for _ in range(20):
        qtbot.keyClick(brain_panel.query, Qt.Key.Key_Return)
    step = (time.perf_counter() - start_time) / 20
    start_time = time.perf_counter()
    brain_panel.query.setText("0x")
    typing = time.perf_counter() - start_time
    link = next(
        row_index
        for row_index in range(len(brain_view.lines))
        if brain_view.target_row(row_index) is not None
    )
    start_time = time.perf_counter()
    brain_panel._follow(link)
    follow = time.perf_counter() - start_time
    with capsys.disabled():
        print(
            f"\nem{row:02d} {len(brain_view.lines)} lines: load {load:.2f}s (decode and view, the "
            "worker's),"
            f" expand all {expand:.3f}s, walk {walk:.3f}s, find 'enter' ({hits} hits) {first:.3f}s,"
            f" next match {step * 1000:.0f} ms, retype {typing * 1000:.0f} ms,"
            f" follow {follow * 1000:.0f} ms"
        )
    assert expand < 2 and walk < 2 and first < 0.5 and step < 0.2 and typing < 0.5 and follow < 0.5
    assert opened(brain_panel, brain_view.top_of(cursor(brain_panel)))


# ---- names ---------------------------------------------------------------------------------- #


def answer(monkeypatch: pytest.MonkeyPatch, got: str | None) -> list[tuple[str, str]]:
    """The name prompt, answered with `got`; what it was asked, as (what, current)."""
    asked: list[tuple[str, str]] = []

    def ask(parent: QWidget, what: str, current: str) -> str | None:
        asked.append((what, current))
        return got

    monkeypatch.setattr(brain_names, "ask_name", ask)
    return asked


def test_f2_names_a_routine(
    editor: BrainPanel, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    brain_panel, outline = editor, editor.outline
    asked = answer(monkeypatch, "Opening")
    outline.setCurrentItem(outline.items["base_0"])
    QTest.keyClick(outline, Qt.Key.Key_F2)
    assert asked == [("routine base_0", "")] and brain_panel.workspace.brain_names(75) == {
        "base_0": "Opening"
    }
    assert brain_panel.workspace.brain_built(
        75
    ) is brain_panel._built and not brain_panel.workspace.brain_pending(75)  # no bytes change
    brain_panel._pull()
    assert brain_panel.outline.items["base_0"].text(0) == "Opening (base_0)"
    answer(monkeypatch, None)  # Cancel
    outline.renamed.emit("base_0")
    assert brain_panel.workspace.brain_names(75) == {"base_0": "Opening"}


def test_the_names_list(editor: BrainPanel, monkeypatch: pytest.MonkeyPatch) -> None:
    brain_panel, names = editor, editor.names
    assert names.isVisible()
    groups = [names.topLevelItem(index) for index in range(names.topLevelItemCount())]
    assert [group.text(0) for group in groups] == ["Variables", "Distance ranges (1 switches)"]
    assert [groups[0].child(index).text(0) for index in range(9)][:2] == ["var 1", "var 2"]
    ranges = groups[1]
    assert [ranges.child(index).text(0) for index in range(5)] == [
        "range 1",
        "range 2",
        "range 3",
        "range 4",
        "beyond",
    ]
    asked = answer(monkeypatch, "melee")
    names.itemActivated.emit(ranges.child(0), 0)
    assert asked == [("distance range 1", "")]
    doc = brain_panel.workspace.species_doc
    assert doc is not None and doc.brainfile.ranges == {1: "melee"}
    brain_panel._pull()
    assert names.topLevelItem(1).child(0).text(1) == "melee"
    bucket = next(
        row for row, line in enumerate(view(brain_panel).lines) if line.text.strip() == "bucket"
    )
    assert (
        brain_panel.model.data(brain_panel.model.index_of(bucket, TEXT), LABEL) == "melee range 1"
    )
    answer(monkeypatch, "hunt")
    names.itemActivated.emit(names.topLevelItem(0).child(3), 0)
    assert doc.brainfile.vars == {4: "hunt"}


def var_rows(brain_panel: BrainPanel) -> list[QTreeWidgetItem]:
    return [brain_panel.names.topLevelItem(0).child(index) for index in range(9)]


def test_the_names_mark_the_free_variables(editor: BrainPanel) -> None:
    rows = var_rows(editor)
    assert [row.text(3) for row in rows] == ["engine", "free", "engine", "free", *["code"] * 5]
    engine, free, _, _, code = rows[0], rows[1], rows[2], rows[3], rows[4]
    assert free.foreground(3).color() == theme.accent()
    assert engine.foreground(3).color() == theme.level("warning")
    assert code.foreground(3).color() == theme.text(muted=True)
    assert "safe to use" in free.toolTip(1) and "MONSTER_STEP" in engine.toolTip(1)
    assert "not safe" in engine.toolTip(3) and "not safe" in code.toolTip(0)
    assert all(not row.text(2) for row in rows)  # the fake script names none
    assert kit.missing_tips(editor) == []


def test_the_names_scan_the_species_overlay(
    qtbot: Any, pak: Extracted, edit_ws: MonsterWorkspace, clock: Clock
) -> None:
    em_file(pak.root, 75, 0x52B)
    brain_panel = make(qtbot, edit_ws)
    settle(brain_panel, clock)
    rows = var_rows(brain_panel)
    assert [row.text(3) for row in rows][:4] == ["engine", "species", "engine", "free"]
    assert "1 store in the species overlay" in rows[1].toolTip(1)
    assert rows[1].foreground(3).color() == theme.level("warning")


def test_the_survey_is_made_once_a_build(
    editor: BrainPanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    uses = brain.uses

    def counted(brain_program: ir.Program, overlay: object = None) -> brain.Uses:
        calls.append(brain_program)
        return uses(brain_program)

    monkeypatch.setattr(brain, "uses", counted)
    for _ in range(3):
        editor._pull()
    assert calls == []  # the build shown is the one surveyed
    editor._uses = None
    editor._pull()
    editor._pull()
    assert len(calls) == 1


def test_a_line_says_more_than_its_numbers(editor: BrainPanel) -> None:
    brain_panel = editor
    assert (
        brain_panel.model.data(
            brain_panel.model.index_of(row_of(brain_panel, "end base"), TEXT), LABEL
        )
        == "Restart"
    )
    return_row = next(
        row for row, line in enumerate(view(brain_panel).lines) if line.text.strip() == "end return"
    )
    assert brain_panel.model.data(brain_panel.model.index_of(return_row, TEXT), LABEL) == ""
    assert (
        brain_panel.model.data(
            brain_panel.model.index_of(row_of(brain_panel, "wait 3"), TEXT), LABEL
        )
        == ""
    )
    case_row = next(
        row for row, line in enumerate(view(brain_panel).lines) if line.text.strip() == "case 1"
    )
    assert (
        brain_panel.model.data(brain_panel.model.index_of(case_row, TEXT), LABEL) == "HP below 1 %"
    )
