# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's code pane over a brain file: tints, notes, the context menu and its gestures.
Offscreen, on `world`'s script; the em75 test needs MHFU_DATA."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mhfu import files, inject
from mhfu.files import Extracted
from mhfu_ai_script import brainfile
from mhfu_port.data import Data
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.panels.brain import ROW, BrainPanel
from mhfu_studio.monster.panels.brain_code import DEAD, EDIT, NOTE, TEXT, Spot
from mhfu_studio.monster.species_doc import SpeciesDocument
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.testing import Clock
from mhfu_studio.ui import theme
from PySide6.QtCore import QItemSelectionModel, QPoint
from PySide6.QtGui import QContextMenuEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QMenu

from .test_brain import cursor, make, settle, view


@pytest.fixture
def editor(qtbot: Any, edit_ws: MonsterWorkspace, clock: Clock) -> BrainPanel:
    """The panel on `edit_ws`, with the first build shown."""
    brain_panel = make(qtbot, edit_ws)
    settle(brain_panel, clock)
    return brain_panel


def find(brain_panel: BrainPanel, text: str, nth: int = 0) -> int:
    """The row of the `nth` line that says `text`."""
    return [row for row, line in enumerate(view(brain_panel).lines) if line.text.strip() == text][
        nth
    ]


def node(brain_panel: BrainPanel, text: str, nth: int = 0) -> str:
    """The id of the node whose line says `text`."""
    got = view(brain_panel).lines[find(brain_panel, text, nth)].node
    assert got is not None
    return got


def goto(brain_panel: BrainPanel, text: str, nth: int = 0) -> int:
    """Puts the cursor on the line that says `text`, as the user does."""
    row = find(brain_panel, text, nth)
    brain_panel.tree.setCurrentIndex(brain_panel.model.index_of(row, TEXT))
    return row


def add(brain_panel: BrainPanel, text: str) -> None:
    """Adds the line that says `text` to the selection."""
    brain_panel.tree.selectionModel().select(
        brain_panel.model.index_of(find(brain_panel, text), TEXT),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )


def where(menu: QMenu, *path: str) -> Any:
    """The submenu, or the action, at the end of a path of texts. A step may skip the menus a
    long group is split into: it is looked for below the last one."""
    here: Any = menu
    for step in path:
        found = [action for action in below(here) if action.text() == step]
        assert found, f"{step!r} is not in {[action.text() for action in here.actions()]}"
        here = found[0].menu() or found[0]
    return here


def below(menu: QMenu) -> list[Any]:
    """The actions in a menu and in the menus under it, the nearest first."""
    out = list(menu.actions())
    for action in menu.actions():
        if action.menu() is not None:
            out += below(action.menu())
    return out


def leaves(menu: QMenu) -> set[str]:
    """The texts of the actions under a menu that are not menus."""
    return {action.text() for action in below(menu) if action.menu() is None}


def texts(menu: QMenu) -> list[str]:
    return [action.text() for action in menu.actions() if not action.isSeparator()]


def menu_of(brain_panel: BrainPanel, text: str, nth: int = 0) -> QMenu:
    goto(brain_panel, text, nth)
    menu = brain_panel.tree.menu()
    assert menu is not None
    return menu


def pick(brain_panel: BrainPanel, text: str, *path: str, nth: int = 0) -> None:
    where(menu_of(brain_panel, text, nth), *path).trigger()


def doc_of(brain_panel: BrainPanel) -> SpeciesDocument:
    assert brain_panel.workspace.species_doc is not None
    return brain_panel.workspace.species_doc


def dumped(brain_panel: BrainPanel) -> str:
    return brainfile.dumps(doc_of(brain_panel).brainfile)


def undo_steps(brain_panel: BrainPanel) -> int:
    """How many undos take the document back to where it opened."""
    doc, count = doc_of(brain_panel), 0
    while doc.can_undo():
        doc.undo()
        count += 1
    return count


# ---- tints ------------------------------------------------------------------------------------- #


def test_unedited_lines_have_no_tint(editor: BrainPanel) -> None:
    brain_panel, brain_view = editor, view(editor)
    assert {
        brain_panel.model.data(brain_panel.model.index_of(row, TEXT), EDIT)
        for row in range(len(brain_view.lines))
    } == {""}
    assert not any(
        brain_panel.model.data(brain_panel.model.index_of(row, TEXT), DEAD)
        for row in range(len(brain_view.lines))
    )


def paint(brain_panel: BrainPanel, row: int, x: int = 1) -> str:
    """The colour of the tree's left edge on a line's row, as drawn."""
    brain_panel.tree.scrollTo(brain_panel.model.index_of(row, TEXT))
    box = brain_panel.tree.visualRect(brain_panel.model.index_of(row, TEXT))
    return str(brain_panel.tree.viewport().grab().toImage().pixelColor(x, box.center().y()).name())


def test_an_edited_line_is_tinted(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    brain_panel.goto(find(brain_panel, "routine base_1"))
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node(brain_panel, "enter 5 1 0"), 5, 3)
    )
    settle(brain_panel, clock)
    brain_panel.goto(find(brain_panel, "routine base_1"))
    edited, routine = find(brain_panel, "enter 5 3 0"), find(brain_panel, "routine base_1")
    kind = lambda item: brain_panel.model.data(brain_panel.model.index_of(item, TEXT), EDIT)  # noqa: E731
    assert kind(edited) == "edited" and kind(routine) == "edited"
    assert (
        kind(find(brain_panel, "enter 5 0 0")) == ""
        and kind(find(brain_panel, "routine call_0")) == ""
    )
    assert paint(brain_panel, edited) == theme.edit("edited").name()
    assert paint(brain_panel, find(brain_panel, "enter 5 0 0")) != theme.edit("edited").name()


def test_new_code_is_new(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.insert_entry(brain_edit.Place.after(node(brain_panel, "enter 5 0 0")), move())
    )
    settle(brain_panel, clock)
    brain_panel.goto(find(brain_panel, "routine base_1"))
    brain_view = view(brain_panel)
    new = [
        row
        for row in brain_view.span(find(brain_panel, "routine base_1"))
        if brain_panel.model.edit_kind(row) == "new"
    ]
    assert [brain_view.lines[row].text.strip() for row in new] == ["enter 0 1 0"]
    (fresh,) = new
    assert paint(brain_panel, fresh) == theme.edit("new").name()
    assert (
        brain_panel.model.data(
            brain_panel.model.index_of(find(brain_panel, "enter 5 0 0"), TEXT), EDIT
        )
        == ""
    )


def move() -> brain_edit.PaletteEntry:
    return brain_edit.PALETTE["Moves"][0]


def test_code_after_an_end_is_dead(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    end = node(brain_panel, "end return")  # the first: call_0's
    assert brain_panel.workspace.edit_brain(
        brain_edit.insert_entry(brain_edit.Place.after(end), move())
    )
    settle(brain_panel, clock)
    brain_panel.goto(find(brain_panel, "routine call_0"))
    brain_view = view(brain_panel)
    dead = [
        row
        for row in range(len(brain_view.lines))
        if brain_panel.model.data(brain_panel.model.index_of(row, TEXT), DEAD)
    ]
    assert [brain_view.lines[row].pc is None for row in dead] == [True]
    assert not brain_panel.model.is_dead(find(brain_panel, "end return"))
    assert not brain_panel.model.is_dead(find(brain_panel, "routine call_0"))


def test_notes_follow_their_lines(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_note(node(brain_panel, "goto 0"), "loops back")
    )
    assert brain_panel.workspace.edit_brain(brain_edit.set_note("call_1", "the last"))
    settle(brain_panel, clock)

    def note(text: str) -> object:
        return brain_panel.model.data(
            brain_panel.model.index_of(find(brain_panel, text), TEXT), NOTE
        )

    assert note("goto 0") == "loops back" and note("routine call_1") == "the last"
    assert note("routine call_0") == "" and note("enter 5 0 0") == ""


# ---- the context menu -------------------------------------------------------------------------- #


def test_a_node_offers_its_gestures(editor: BrainPanel) -> None:
    brain_panel = editor
    menu = menu_of(brain_panel, "enter 6 1 0")
    assert texts(menu) == [
        "Insert before",
        "Insert after",
        "Insert at end of scope",
        "Delete",
        "Replace with",
        "Move up",
        "Move down",
        "Wrap in",
        "Note…",
    ]
    groups = texts(where(menu, "Insert before"))
    assert groups == ["Moves", "Conditions", "Switch", "Pick one", "Flow", "Other"]
    assert texts(where(menu, "Insert before", "Moves")) == ["Move"]
    assert len(texts(where(menu, "Insert before", "Conditions"))) < len(
        brain_edit.PALETTE["Conditions"]
    )
    assert "Hunter" in texts(where(menu, "Insert before", "Conditions"))  # a long group by theme
    assert where(menu, "Insert before", "Moves", "Move").toolTip()
    replace = texts(where(menu, "Replace with"))
    assert "Moves" not in replace and "Conditions" not in replace  # a move is no block
    assert "Move" not in leaves(where(menu, "Replace with")) and "Set target" in leaves(
        where(menu, "Replace with")
    )
    wrap = texts(where(menu, "Wrap in"))
    assert "Conditions" in wrap and wrap[-1] == "Pick one" and "Moves" not in wrap


def test_a_block_offers_its_own_kind(editor: BrainPanel) -> None:
    brain_panel = editor
    inside = menu_of(brain_panel, "if_latch")
    assert "Insert inside" in texts(inside) and "Add else" not in texts(inside)  # it has an else
    swaps = where(inside, "Replace with")
    assert texts(swaps) == ["Conditions"] and "Latch" not in leaves(swaps)
    assert texts(where(menu_of(brain_panel, "switch_hp"), "Replace with")) == ["Switch"]
    repeat = menu_of(brain_panel, "repeat 3")
    assert "Insert inside" in texts(repeat) and "Add arm" not in texts(repeat)
    assert not where(repeat, "Replace with").isEnabled()  # the only one of its shape
    assert "Add else" in texts(menu_of(brain_panel, "if_aware"))
    assert "Add arm" in texts(menu_of(brain_panel, "random")) and "Add arm" in texts(
        menu_of(brain_panel, "switch_hp")
    )
    assert "Insert inside" not in texts(menu_of(brain_panel, "random"))
    for line in ("random", "switch_hp"):  # it has a default
        assert "Add default" not in texts(menu_of(brain_panel, line))


def test_a_switch_takes_a_default_once(editor: BrainPanel, clock: Clock) -> None:
    def defaults() -> int:
        settle(editor, clock)
        return [line.text.strip() for line in view(editor).lines].count("default")

    had = defaults()
    pick(editor, "default", "Remove arm")
    assert defaults() == had - 1
    pick(editor, "switch_hp", "Add default")
    assert defaults() == had and "Add default" not in texts(menu_of(editor, "switch_hp"))


def test_an_arm_and_a_routine(editor: BrainPanel) -> None:
    brain_panel = editor
    assert texts(menu_of(brain_panel, "branch 16")) == [
        "Insert at start of arm",
        "Insert at end of arm",
        "Remove arm",
        "Note…",
    ]
    assert "Remove else" in texts(menu_of(brain_panel, "else"))
    assert texts(menu_of(brain_panel, "routine base_1")) == [
        "Insert at start of routine",
        "Insert at end of routine",
        "Note…",
        "Rename…",
    ]


def test_other_lines_have_no_menu(editor: BrainPanel) -> None:
    brain_panel = editor
    for text in (
        "table call_l: call_0 call_1 -",
        "header h1 variants 5-16",
        "tail 00 00 00 00 00 00",
    ):
        goto(brain_panel, text)
        assert brain_panel.tree.menu() is None
    brain_panel.tree.setCurrentIndex(brain_panel.model.index_of(0, TEXT))
    assert brain_panel.tree.spot(0) is None
    brain_panel.tree.editing = False
    goto(brain_panel, "enter 6 1 0")
    assert brain_panel.tree.menu() is None


def test_a_move_that_goes_nowhere_is_off(editor: BrainPanel) -> None:
    brain_panel = editor
    first, last = menu_of(brain_panel, "enter 5 0 0"), menu_of(brain_panel, "goto 0")
    assert not where(first, "Move up").isEnabled() and where(first, "Move down").isEnabled()
    assert where(last, "Move up").isEnabled() and not where(last, "Move down").isEnabled()


def test_the_spot_of_a_line(editor: BrainPanel) -> None:
    brain_panel = editor
    tree = brain_panel.tree
    assert tree.spot(find(brain_panel, "routine base_1")) == Spot("routine", "base_1", "base_1")
    spot = tree.spot(find(brain_panel, "enter 4 0 0"))
    assert (
        spot is not None
        and spot.what == "node"
        and spot.routine == "call_0"
        and spot.opcode == "enter"
    )
    assert (
        spot.scope == node(brain_panel, "branch 20") and spot.position == 0 and spot.size == 1
    )  # an arm's list
    inner = tree.spot(find(brain_panel, "enter 3 0 0"))
    assert inner is not None and inner.scope == node(brain_panel, "repeat 3")  # a body: its block
    top = tree.spot(find(brain_panel, "goto 0"))
    assert top is not None and top.scope == "base_1" and top.position == 3 and top.size == 4
    arm = tree.spot(find(brain_panel, "case 1"))
    assert arm is not None and arm.what == "arm" and arm.shape is not None


@pytest.mark.parametrize(
    ("line", "path"),
    [
        ("enter 6 1 0", ("Insert before", "Move")),
        ("enter 6 1 0", ("Insert after", "Move")),
        ("enter 6 1 0", ("Insert at end of scope", "Move")),
        ("repeat 3", ("Insert inside", "Move")),
        ("branch 16", ("Insert at start of arm", "Move")),
        ("branch 16", ("Insert at end of arm", "Move")),
        ("routine base_1", ("Insert at start of routine", "Move")),
        ("routine base_1", ("Insert at end of routine", "Move")),
        ("enter 6 1 0", ("Delete",)),
        ("enter 6 1 0", ("Replace with", "Set target")),
        ("enter 6 1 0", ("Move down",)),
        ("enter 6 1 0", ("Wrap in", "Pick one")),
        ("enter 6 1 0", ("Wrap in", "Provoked")),
        ("random", ("Add arm",)),
        ("if_aware", ("Add else",)),
        ("branch 16", ("Remove arm",)),
        ("else", ("Remove else",)),
    ],
)
def test_a_gesture_is_one_undo_step(editor: BrainPanel, line: str, path: tuple[str, ...]) -> None:
    brain_panel = editor
    doc = doc_of(brain_panel)
    before = doc.version
    pick(brain_panel, line, *path)
    assert doc.version == before + 1 and doc.dirty and brain_panel.studio.errors == []
    assert brain_panel.studio.message and "nothing changes" not in brain_panel.studio.message
    assert undo_steps(brain_panel) == 1
    assert doc.brainfile.edits(75) is None  # and the file is as it was


def test_one_undo_takes_back_a_build_too(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    first = view(brain_panel)
    pick(brain_panel, "enter 6 1 0", "Delete")
    settle(brain_panel, clock)
    assert view(brain_panel) is not first and "enter 6 1 0" not in [
        line.text.strip() for line in view(brain_panel).lines
    ]
    doc_of(brain_panel).undo()
    brain_panel.studio.changed()
    settle(brain_panel, clock)
    assert "enter 6 1 0" in [line.text.strip() for line in view(brain_panel).lines]
    assert view(brain_panel).edited == frozenset()


def test_an_insert_puts_the_default_node(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    pick(brain_panel, "enter 5 0 0", "Insert after", "Move")
    settle(brain_panel, clock)
    brain_view = view(brain_panel)
    rows = list(brain_view.span(find(brain_panel, "routine base_1")))
    assert [brain_view.lines[row].text.strip() for row in rows][1:4] == [
        "enter 5 0 0",
        "enter 0 1 0",
        "enter 5 1 0",
    ]
    pick(brain_panel, "enter 5 0 0", "Insert before", "Conditions", "Provoked")
    settle(brain_panel, clock)
    assert [line.text.strip() for line in view(brain_panel).lines][
        find(brain_panel, "routine base_1") + 1
    ] == "if_provoked"


def test_a_refusal_changes_nothing(editor: BrainPanel) -> None:
    brain_panel = editor
    doc = doc_of(brain_panel)
    before, version = dumped(brain_panel), doc.version
    brain_panel.tree.run(
        "Insert code",
        lambda: brain_edit.insert_code(
            brain_edit.Place.after(node(brain_panel, "goto 0")), "nonsense"
        ),
    )
    assert (
        brain_panel.studio.message.startswith("Insert code:")
        and "nonsense" in brain_panel.studio.message
    )
    brain_panel.tree.run("Delete", lambda: brain_edit.delete("no such node"))
    assert (
        brain_panel.studio.message.startswith("Delete:")
        and "no such node" in brain_panel.studio.message
    )
    brain_panel.tree.run("Move up", lambda: brain_edit.earlier(node(brain_panel, "enter 5 0 0")))
    assert (
        brain_panel.studio.message.startswith("Earlier:")
        and "first already" in brain_panel.studio.message
    )
    assert (
        doc.version == version
        and dumped(brain_panel) == before
        and not doc.can_undo()
        and not doc.dirty
    )
    assert brain_panel.studio.errors == []


def test_a_gesture_the_build_lags_behind_is_refused(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    pick(
        brain_panel, "enter 5 0 0", "Insert after", "Move"
    )  # new code: the view lags until the build is in
    doc = doc_of(brain_panel)
    version = doc.version
    pick(brain_panel, "enter 5 0 0", "Insert after", "Move")
    assert doc.version == version and "still building" in brain_panel.studio.message
    settle(brain_panel, clock)
    pick(brain_panel, "enter 5 0 0", "Insert after", "Move")
    assert doc.version == version + 1


def keys(brain_panel: BrainPanel) -> dict[str, QShortcut]:
    return {
        shortcut.key().toString(): shortcut for shortcut in brain_panel.tree.findChildren(QShortcut)
    }


def test_the_keys_are_the_gestures(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    key = keys(brain_panel)
    both = {QKeySequence("Delete").toString(), QKeySequence("Backspace").toString()}
    assert {"Alt+Up", "Alt+Down", *both} <= set(key)
    goto(brain_panel, "enter 5 1 0")
    key["Alt+Down"].activated.emit()
    settle(brain_panel, clock)
    brain_view = view(brain_panel)
    after = [
        brain_view.lines[row].text.strip()
        for row in brain_view.span(find(brain_panel, "routine base_1"))
    ]
    assert after[1:5] == ["enter 5 0 0", "enter 5 2 0", "enter 5 1 0", "goto 0"]
    assert cursor(brain_panel) == find(
        brain_panel, "enter 5 1 0"
    )  # the line the cursor was on is still it
    key["Alt+Up"].activated.emit()
    settle(brain_panel, clock)
    assert doc_of(brain_panel).brainfile.edits(75) is None  # back where it was
    key[QKeySequence("Delete").toString()].activated.emit()
    settle(brain_panel, clock)
    assert "enter 5 1 0" not in [line.text.strip() for line in view(brain_panel).lines]
    version = doc_of(brain_panel).version
    goto(brain_panel, "routine base_1")
    key[QKeySequence("Delete").toString()].activated.emit()  # a routine is no node
    brain_panel.tree.editing = False
    goto(brain_panel, "enter 5 0 0")
    key["Alt+Down"].activated.emit()  # and with no file to edit, nothing happens
    assert doc_of(brain_panel).version == version and brain_panel.studio.errors == []


def test_wrap_takes_the_selection(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    goto(brain_panel, "enter 6 0 0")
    add(brain_panel, "enter 6 1 0")
    menu = brain_panel.tree.menu()
    assert menu is not None and texts(menu) == ["Wrap in"]
    where(menu, "Wrap in", "Pick one").trigger()
    settle(brain_panel, clock)
    brain_view = view(brain_panel)
    lines = [
        brain_view.lines[row].text for row in brain_view.span(find(brain_panel, "routine call_1"))
    ]
    assert lines[1:5] == ["  random", "  branch 16", "    enter 6 0 0", "    enter 6 1 0"]
    assert undo_steps(brain_panel) == 1


def test_a_selection_that_is_no_run_is_refused(editor: BrainPanel) -> None:
    brain_panel = editor
    goto(brain_panel, "enter 6 0 0")
    add(brain_panel, "enter 6 2 0")
    menu = brain_panel.tree.menu()
    assert menu is not None
    where(menu, "Wrap in", "Pick one").trigger()
    assert "follow each other" in brain_panel.studio.message and not doc_of(brain_panel).can_undo()
    add(brain_panel, "routine call_1")
    assert brain_panel.tree.menu() is None  # a routine line among them: no wrap


def test_back_to_the_games(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    assert "Back to the game's node" not in texts(menu_of(brain_panel, "enter 5 0 0"))
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node(brain_panel, "enter 5 1 0"), 5, 3)
    )
    assert brain_panel.workspace.edit_brain(
        brain_edit.set_pair(node(brain_panel, "enter 5 2 0"), 5, 4)
    )
    settle(brain_panel, clock)
    menu = menu_of(brain_panel, "enter 5 3 0")
    assert "Back to the game's node" in texts(menu) and "Back to the game's routine" in texts(menu)
    assert "Back to the game's node" not in texts(menu_of(brain_panel, "enter 5 0 0"))
    assert "Back to the game's routine" in texts(
        menu_of(brain_panel, "enter 5 0 0")
    )  # the routine is edited
    assert "Back to the game's routine" not in texts(menu_of(brain_panel, "enter 6 0 0"))
    assert "Back to the game's node" not in texts(menu_of(brain_panel, "routine base_1"))
    where(menu_of(brain_panel, "enter 5 3 0"), "Back to the game's node").trigger()
    settle(brain_panel, clock)
    assert "enter 5 1 0" in [line.text.strip() for line in view(brain_panel).lines]
    assert "enter 5 4 0" in [
        line.text.strip() for line in view(brain_panel).lines
    ]  # the other edit stays
    where(menu_of(brain_panel, "routine base_1"), "Back to the game's routine").trigger()
    settle(brain_panel, clock)
    assert (
        view(brain_panel).edited == frozenset() and doc_of(brain_panel).brainfile.edits(75) is None
    )


def test_a_note_asks_for_its_text(editor: BrainPanel, clock: Clock) -> None:
    brain_panel = editor
    asked: list[tuple[str, str]] = []
    answer: list[str | None] = ["a thought"]

    def ask(parent: Any, what: str, text: str) -> str | None:
        asked.append((what, text))
        return answer[0]

    brain_panel.tree.ask_note = ask
    pick(brain_panel, "goto 0", "Note…")
    assert asked == [(node(brain_panel, "goto 0"), "")] and brain_panel.workspace.brain_notes(
        75
    ) == {node(brain_panel, "goto 0"): "a thought"}
    settle(brain_panel, clock)
    answer[0] = None  # Cancel
    pick(brain_panel, "goto 0", "Note…")
    assert asked[-1][1] == "a thought" and brain_panel.workspace.brain_notes(75) == {
        node(brain_panel, "goto 0"): "a thought"
    }
    answer[0] = ""  # blank takes it away
    pick(brain_panel, "goto 0", "Note…")
    assert brain_panel.workspace.brain_notes(75) == {} and brain_panel.studio.errors == []
    answer[0] = "on the routine"
    pick(brain_panel, "routine call_1", "Note…")
    assert brain_panel.workspace.brain_notes(75) == {"call_1": "on the routine"}


def test_the_menu_event_picks_the_line_under_the_pointer(editor: BrainPanel) -> None:
    brain_panel = editor
    goto(brain_panel, "enter 5 0 0")
    row = find(brain_panel, "enter 5 2 0")
    pos = brain_panel.tree.visualRect(brain_panel.model.index_of(row, TEXT)).center()
    brain_panel.tree.contextMenuEvent(
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, pos, brain_panel.tree.viewport().mapToGlobal(pos)
        )
    )
    assert cursor(brain_panel) == row and brain_panel.tree.selected() == [row]
    [menu] = [marker for marker in brain_panel.tree.findChildren(QMenu) if marker.isVisible()]
    assert "Delete" in texts(menu)
    menu.close()
    blank = QPoint(5, brain_panel.tree.viewport().height() - 2)
    brain_panel.tree.contextMenuEvent(
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, blank, brain_panel.tree.viewport().mapToGlobal(blank)
        )
    )
    assert cursor(brain_panel) == row  # nothing under the pointer: nothing happens
    other = goto(
        brain_panel, "enter 5 1 0"
    )  # the Menu key: the cursor's line, wherever the pointer is
    brain_panel.tree.contextMenuEvent(
        QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(0, 0), QPoint(0, 0))
    )
    [menu] = [marker for marker in brain_panel.tree.findChildren(QMenu) if marker.isVisible()]
    assert cursor(brain_panel) == other and "Delete" in texts(menu)
    menu.close()


# ---- the game's own em75 ----------------------------------------------------------------------- #


@pytest.fixture
def real(
    shipped: Extracted, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MonsterWorkspace]:
    """The game's own em75 open on an empty brain file; no intel, and no scan of every overlay."""
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "no-stick"),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    workspace = MonsterWorkspace(Data(shipped, shipped))
    workspace.intel_cache[75] = None
    workspace.scan_brain = lambda game: {75: 75}
    workspace.open(shipped.path(files.monster_pac(75)))
    yield workspace
    workspace.close()


def test_em75_through_the_menu(qtbot: Any, real: MonsterWorkspace) -> None:
    ticks = itertools.count()
    real.clock = lambda: float(next(ticks))  # each look is a second on: a build is due at once
    brain_panel = make(qtbot, real)
    qtbot.waitUntil(
        lambda: brain_panel.status.text() != "" and not real.brain_pending(75), timeout=30000
    )
    outline = brain_panel.outline
    groups = [
        outline.topLevelItem(index).text(0).split(" (")[0]
        for index in range(outline.topLevelItemCount())
    ]
    assert groups[0] == "Decisions" and "Events" in groups and len(outline.items) > 80
    assert (
        brain_panel.status.text().startswith("longest run ")
        and " of 999 " in brain_panel.status.text()
    )
    rows = [index.data(0, ROW) for index in outline.items.values()]
    callee = next(row for row in rows if row.callers and row.entry == "")
    assert all(row.reached_from == len(row.callers) for row in rows)
    caller = callee.callers[0].routine
    outline.reach_menu(callee).actions()[0].trigger()  # the first call in the first caller
    brain_view = view(brain_panel)
    first = brain_view.lines[brain_view.children[brain_view.routine_row[callee.routine]][0]].node
    assert (
        brain_view.lines[cursor(brain_panel)].target == first
        and brain_view.routine_at(cursor(brain_panel)) == caller
    )
    brain_panel.goto(brain_view.routine_row["base_0"])
    brain_panel.tree.setCurrentIndex(
        brain_panel.model.index_of(brain_view.children[brain_view.routine_row["base_0"]][0], TEXT)
    )
    menu = brain_panel.tree.menu()
    assert menu is not None
    where(menu, "Insert before", "Moves", "Move").trigger()
    qtbot.waitUntil(lambda: bool(view(brain_panel).edited), timeout=30000)
    brain_view = view(brain_panel)
    base = brain_view.routine_row["base_0"]
    assert brain_panel.model.edit_kind(base) == "edited"
    assert [brain_panel.model.edit_kind(row) for row in brain_view.span(base)].count("new") == 1
    assert (
        cursor(brain_panel) == brain_view.children[base][1]
    )  # the line the cursor was on, one down
    assert brain_panel.studio.errors == [] and undo_steps(brain_panel) == 1
