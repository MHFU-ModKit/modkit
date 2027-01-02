# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's code pane: the script's lines as a tree, and the gestures a species file takes.

The model walks a `BrainView` as it is and one delegate draws the lines, so a script of ten
thousand lines opens as fast as one of a thousand. Edited and new lines are tinted (`theme.edit`),
dead ones dimmed. With a brain file open a context menu on a line runs a gesture of `brain_edit` as
one undo step through `studio.act`; a refusal says why in `workspace.message` and commits nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import ir
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.graph import ROOT, RoutineGraph, Stmt, head_key
from mhfu_ai_script.opcodes import Shape
from PySide6.QtCore import (
    QAbstractItemModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QContextMenuEvent,
    QFontMetricsF,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeView,
    QWidget,
)

from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.brain import BrainView, var_of
from mhfu_studio.monster.brain_game import Mark, Marks
from mhfu_studio.monster.panels import brain_names
from mhfu_studio.ui import dialogs, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

#: the model's columns: the address of a line, and the line, which the tree is drawn in
PC, TEXT = 0, 1
#: item roles: a line's kind, whether it leads to a routine, what an `enter` line plays, Follow the
#: game's marks on it, what an edit did to it (`theme.EDIT_KINDS` but dead), whether it never runs,
#: the user's note on it, and how often Count saw it run
KIND = Qt.ItemDataRole.UserRole
LINK = Qt.ItemDataRole.UserRole + 1
LABEL = Qt.ItemDataRole.UserRole + 2
MARKS = Qt.ItemDataRole.UserRole + 3
EDIT = Qt.ItemDataRole.UserRole + 4
DEAD = Qt.ItemDataRole.UserRole + 5
NOTE = Qt.ItemDataRole.UserRole + 6
COUNT = Qt.ItemDataRole.UserRole + 7
PAD = 4
INDENT = 16
#: a selected row is one band: the branches' own fill would be a second layer over the gutter
ROW_QSS = "QTreeView { show-decoration-selected: 0; }"
#: an edited row's tint (its alpha) and the bar at its left edge
TINT, BAR = 0.16, 3
ARROW = "  \u2192 "
BACK = "  \u2190 "
TIMES = "  \u00d7"
HASH = "  # "
NO_INDEX = QModelIndex()
#: a palette group longer than this is split by what the catalogue files its opcodes under
TIER = 12
#: a line's key: what it is, its id or name, and its routine; what a rebuilt view looks it up by
Key = tuple[Literal["node", "routine"], str, str]
What = Literal["node", "arm", "routine"]


def tag_width(word: str) -> int:
    """The width a tag of `word` takes, with the space round it."""
    font = theme.mono()
    font.setBold(True)
    return round(QFontMetricsF(font).horizontalAdvance(word)) + 3 * PAD


def address(pc: int | None) -> str:
    """A line's address as the column writes it; empty for a line that has none."""
    return "" if pc is None else f"0x{pc:08X}"


def key_of(view: BrainView, row: int) -> Key | None:
    """What a view of the next build finds `row` again by: a node's id, a routine's name."""
    name = view.routine_at(row)
    if name is None:
        return None
    node = view.node_at(row)
    return ("routine", name, name) if node is None else ("node", node, name)


def row_of(view: BrainView, key: Key | None) -> int | None:
    """The row `key` is in `view`; a node that is gone falls back to its routine's line."""
    if key is None:
        return None
    kind, ref, routine = key
    if kind == "node" and (row := view.row_for(ref)) is not None:
        return row
    return view.routine_row.get(routine)


def dead_ids(routine_graph: RoutineGraph) -> frozenset[str]:
    """The ids of the statements that never run, and of the arms of those that are blocks."""
    dead = {
        node_id
        for node_id, node in routine_graph.nodes.items()
        if isinstance(node, Stmt) and node.dead
    }
    arms = {
        key
        for key, scope in routine_graph.scopes.items()
        if scope.owner in dead and key != head_key(scope.owner or "")
    }
    return frozenset(dead | arms)


class BrainModel(QAbstractItemModel):
    """A `BrainView` as a tree of its lines: an index's id is its line's row in the view."""

    def __init__(self) -> None:
        super().__init__()
        self.view: BrainView | None = None
        self.marks: Marks = {}
        #: the ids of the game's nodes the edits change (`graph.edited_ids`): an edited node has no
        #: native address either, which new code has none of but a game node's id
        self.changed: Collection[str] = frozenset()
        #: the user's notes by node id or routine name, and Count's counts by node id
        self.notes: dict[str, str] = {}
        self.counts: dict[str, int] = {}
        #: what the numbers are called, and what each line says beyond them, asked once a row
        self.words = cat.NO_WORDS
        self._glosses: dict[int, str] = {}
        #: the ids of a routine's lines that never run; asked once per routine and view
        self.dead: Callable[[str], Collection[str]] = lambda routine: ()
        #: a row's place among its siblings
        self._at: list[int] = []
        self._never: dict[str, Collection[str]] = {}

    def set_view(self, view: BrainView | None) -> None:
        self.beginResetModel()
        self.view = view
        self.marks = {}
        self._never = {}
        self._glosses = {}
        self._at = [0] * (0 if view is None else len(view.lines))
        for siblings in () if view is None else (view.top, *view.children):
            for position, row in enumerate(siblings):
                self._at[row] = position
        self.endResetModel()

    def set_words(self, words: cat.Words) -> bool:
        """Names the lines with `words`; True when they changed, so the lines need painting."""
        if words == self.words:
            return False
        self.words, self._glosses = words, {}
        return True

    def gloss(self, row: int) -> str:
        """What a line says quietly after it: what an `enter` plays, else `BrainView.gloss`."""
        view = self.view
        if view is None:
            return ""
        if row in view.labels:
            return view.labels[row]
        if row not in self._glosses:
            self._glosses[row] = view.gloss(row, self.words)
        return self._glosses[row]

    def set_marks(self, marks: Marks) -> None:
        """Shows `marks` on the lines, repainting the ones whose marks changed."""
        old, self.marks = self.marks, marks
        for row in sorted({*old, *marks}):
            if old.get(row) != marks.get(row) and row < len(self._at):
                self.dataChanged.emit(self.index_of(row, PC), self.index_of(row, TEXT))

    def index_of(self, row: int, column: int = PC) -> QModelIndex:
        """The index of line `row`. Expanding and folding go by the first column."""
        return self.createIndex(self._at[row], column, row)

    def edit_kind(self, row: int) -> str:
        """`edited` for a game line the edits changed, `new` for code they add, else empty."""
        view = self.view
        if view is None or row not in view.edited:
            return ""
        line = view.lines[row]
        fresh = line.pc is None and (line.node is None or line.node not in self.changed)
        return "new" if fresh else "edited"

    def is_dead(self, row: int) -> bool:
        view = self.view
        if view is None or (node := view.lines[row].node) is None:
            return False
        name = view.routine_at(row)
        if name is None:
            return False
        if name not in self._never:
            self._never[name] = self.dead(name)
        return node in self._never[name]

    def _note(self, row: int) -> str:
        view = self.view
        if view is None:
            return ""
        node = view.lines[row].node
        if node is not None:
            return self.notes.get(node, "")
        name = view.routine_at(row)
        return "" if name is None else self.notes.get(name, "")

    def _below(self, parent: QModelIndex | QPersistentModelIndex) -> Sequence[int]:
        view = self.view
        if view is None:
            return ()
        if not parent.isValid():
            return view.top
        return view.children[parent.internalId()] if parent.column() == 0 else ()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = NO_INDEX) -> int:  # noqa: N802
        return len(self._below(parent))

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = NO_INDEX) -> int:  # noqa: N802
        return 2

    def index(
        self, row: int, column: int, parent: QModelIndex | QPersistentModelIndex = NO_INDEX
    ) -> QModelIndex:
        below = self._below(parent)
        if 0 <= row < len(below) and 0 <= column < 2:
            return self.createIndex(row, column, below[row])
        return QModelIndex()

    def parent(self, child: QModelIndex | QPersistentModelIndex | None = None) -> Any:
        if child is None:
            return super().parent()
        if self.view is None or not child.isValid():
            return QModelIndex()
        parent_row = self.view.parent[child.internalId()]
        return (
            QModelIndex()
            if parent_row < 0
            else self.createIndex(self._at[parent_row], 0, parent_row)
        )

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> Any:
        view = self.view
        if view is None or not index.isValid():
            return None
        row = index.internalId()
        if role == Qt.ItemDataRole.DisplayRole:
            line = view.lines[row]
            return address(line.pc) if index.column() == PC else line.text
        if role == KIND:
            return view.lines[row].kind
        if role == LINK:
            return view.target_row(row) is not None
        if role == LABEL:
            return self.gloss(row)
        if role == MARKS:
            return self.marks.get(row, ())
        if role == EDIT:
            return self.edit_kind(row)
        if role == DEAD:
            return self.is_dead(row)
        if role == NOTE:
            return self._note(row)
        if role == COUNT:
            node = view.lines[row].node
            return None if node is None else self.counts.get(node)
        return None


class Lines(QStyledItemDelegate):
    """A line: its text in the colour of its kind (grey when it never runs), underlined when it
    leads to a routine, and after it, quiet, what an `enter` plays, how often Count saw it run, the
    user's note and what Follow the game says of it. The tree indents, so the text's own indent
    goes. The first column holds the address when `addresses` is set, and the tag of the line's
    first mark."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.addresses = False

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.state &= ~QStyle.StateFlag.State_HasFocus  # the selected band marks the current row
        widget = option.widget
        (widget.style() if widget else QApplication.style()).drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget
        )
        room = QRectF(opt.rect).adjusted(PAD, 0, -PAD, 0)
        side = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        font = theme.mono()
        marks: Sequence[Mark] = index.data(MARKS) or ()
        painter.save()
        painter.setClipRect(room)
        if index.column() == PC and marks:
            self._tag(painter, room, marks[0])
        elif index.column() == PC:
            if self.addresses:
                painter.setFont(font)
                painter.setPen(theme.text(muted=True))
                painter.drawText(room, side, text)
        else:
            quiet = theme.code("label")
            ink = theme.edit("dead") if index.data(DEAD) else theme.code(index.data(KIND))
            parts = [(text.lstrip(), ink, bool(index.data(LINK)))]
            if label := index.data(LABEL):
                parts.append((ARROW + label, quiet, False))
            if (count := index.data(COUNT)) is not None:
                parts.append((f"{TIMES}{count}", theme.text(muted=True), False))
            if note := index.data(NOTE):
                parts.append((HASH + note, quiet, False))
            parts += [
                (BACK + mark.label, theme.mark(mark.kind), False) for mark in marks if mark.label
            ]
            for words, colour, underline in parts:
                font.setUnderline(underline)
                painter.setFont(font)
                painter.setPen(colour)
                painter.drawText(room, side, words)
                room.setLeft(room.left() + QFontMetricsF(font).horizontalAdvance(words))
        painter.restore()

    @staticmethod
    def _tag(painter: QPainter, room: QRectF, mark: Mark) -> None:
        """A mark's tag, filled in its colour."""
        font = theme.mono()
        font.setBold(True)
        painter.setFont(font)
        word = mark.kind.upper()
        pill = QRectF(room.left(), room.top() + 2, tag_width(word) - PAD, room.height() - 4)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.mark(mark.kind))
        painter.drawRoundedRect(pill, 3, 3)
        painter.setPen(theme.mark("ink"))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, word)

    def sizeHint(  # noqa: N802
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(0, round(QFontMetricsF(theme.mono()).height()) + 6)


@dataclass(frozen=True)
class Kept:
    """What a view of the next build takes over from the one before: the line the cursor was on,
    the routines open and where the tree was scrolled to."""

    current: Key | None
    opened: tuple[str, ...]
    scroll: int


@dataclass(frozen=True)
class Spot:
    """What a line is, for the gestures."""

    what: What
    ref: str
    """The id of a node or an arm; the name of a routine."""
    routine: str
    edit: str = ""
    """What the edits did to it: `edited`, `new` or empty."""
    opcode: str = ""
    """A node's opcode."""
    scope: str | None = None
    """The list that holds a node as a `Place` names it (a routine, an arm, or the block of a
    then-branch or body); None when the graph is not at hand."""
    position: int = 0
    size: int = 0
    """Its position in that list, and the list's length."""
    shape: Shape | None = None
    """A block's, or for an arm its block's."""
    arms: int = 0
    """The arms of a block."""


def ask_note(parent: QWidget, what: str, text: str) -> str | None:
    """The new text of a note (blank takes it away); None for Cancel."""
    return dialogs.ask_text(parent, "note", "Note", f"A note on {what}:", text)


class Code(QTreeView):
    """The script's tree. Return activates the current line on every platform, not only where the
    style does: on macOS Qt's own Return renames. With `editing` set, the context menu and the keys
    of the gestures work."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio, model: BrainModel) -> None:
        super().__init__()
        self.workspace, self.studio, self.brain = workspace, studio, model
        self.editing = False
        self.ask_note = ask_note
        self.setStyleSheet(ROW_QSS)
        self.setModel(model)
        self.setUniformRowHeights(True)
        self.setHeaderHidden(True)
        self.setTreePosition(TEXT)
        self.setIndentation(INDENT)
        self.setMouseTracking(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        head = self.header()
        head.setStretchLastSection(True)
        head.setSectionResizeMode(PC, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(TEXT, QHeaderView.ResizeMode.Stretch)
        self.delegate = Lines(self)
        self.setItemDelegate(self.delegate)
        model.dead = self._dead
        for keys, handler in (
            ("Alt+Up", lambda: self._shift(-1)),
            ("Alt+Down", lambda: self._shift(1)),
            ("Delete", self._delete),
            ("Backspace", self._delete),  # the Mac's delete key
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(handler)

    # ---- where the cursor is ----------------------------------------------------------- #

    def row(self) -> int | None:
        index = self.currentIndex()
        return int(index.internalId()) if index.isValid() else None

    def selected(self) -> list[int]:
        """The rows selected, in the view's order."""
        return sorted(int(index.internalId()) for index in self.selectionModel().selectedRows(TEXT))

    def picked(self) -> list[int]:
        """The rows selected, a folded one with everything under it."""
        view = self.brain.view
        if view is None:
            return []
        rows: set[int] = set()
        for row in self.selected():
            folded = view.children[row] and not self.isExpanded(self.brain.index_of(row))
            rows.update(view.span(row) if folded else (row,))
        return sorted(rows)

    def reveal(self, row: int) -> None:
        """Selects line `row`, opening its routine and folding the others, except those that hold
        a mark of Follow the game."""
        view, model = self.brain.view, self.brain
        if view is None:
            return
        top = view.top_of(row)
        kept = {top, *(view.top_of(mark_row) for mark_row in model.marks)}
        for mark_row in view.top:
            if mark_row not in kept and self.isExpanded(model.index_of(mark_row)):
                self.collapse(model.index_of(mark_row))
        for mark_row in (*view.ancestors(row), top):
            self.expand(model.index_of(mark_row))
        index = model.index_of(row, TEXT)
        self.setCurrentIndex(index)
        self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def keep(self) -> Kept:
        """What to take over to the view of the next build."""
        view = self.brain.view
        if view is None:
            return Kept(None, (), 0)
        here = self.row()
        opened = tuple(
            name
            for name, row in view.routine_row.items()
            if self.isExpanded(self.brain.index_of(row))
        )
        return Kept(
            None if here is None else key_of(view, here), opened, self.verticalScrollBar().value()
        )

    def restore(self, kept: Kept) -> None:
        """After `BrainModel.set_view` of the next build: the same routines open, the cursor on
        the same line (a routine's, when its line is gone) and the tree where it was."""
        view, model = self.brain.view, self.brain
        if view is None:
            return
        for name in kept.opened:
            if (row := view.routine_row.get(name)) is not None:
                self.expand(model.index_of(row))
        if (row := row_of(view, kept.current)) is not None:
            self.setCurrentIndex(model.index_of(row, TEXT))
        self.verticalScrollBar().setValue(kept.scroll)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.activated.emit(self.currentIndex())
            return
        super().keyPressEvent(event)

    def drawRow(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        """A row of edited or new code under a tint, with a bar at the edge of the tree."""
        if kind := index.data(EDIT):
            band = QRect(0, option.rect.top(), self.viewport().width(), option.rect.height())
            ink = theme.edit(kind)
            painter.save()
            painter.setOpacity(TINT)
            painter.fillRect(band, ink)
            painter.setOpacity(1.0)
            painter.fillRect(QRect(0, band.top(), BAR, band.height()), ink)
            painter.restore()
        super().drawRow(painter, option, index)

    # ---- what a line is ---------------------------------------------------------------- #

    def _graph(self, routine: str) -> RoutineGraph | None:
        view = self.brain.view
        return (
            None
            if view is None
            else self.workspace.brain_routine_graph(view.row, routine, view.header)
        )

    def _dead(self, routine: str) -> Collection[str]:
        routine_graph = self._graph(routine)
        return () if routine_graph is None else dead_ids(routine_graph)

    def spot(self, row: int) -> Spot | None:
        """What line `row` is; None for a line of a list, a header or data."""
        view, model = self.brain.view, self.brain
        if view is None or (routine := view.routine_at(row)) is None:
            return None
        node, edit = view.node_at(row), model.edit_kind(row)
        if node is None:
            return (
                Spot("routine", routine, routine, edit)
                if view.routine_row[routine] == row
                else None
            )
        routine_graph = self._graph(routine)
        if routine_graph is None:
            return Spot("node", node, routine, edit)
        if node in routine_graph.scopes:  # an arm: its block is the scope's owner
            owner = routine_graph.nodes.get(routine_graph.scopes[node].owner or "")
            shape = owner.opcode.shape if isinstance(owner, Stmt) else None
            return Spot("arm", node, routine, edit, shape=shape)
        stmt = routine_graph.nodes.get(node)
        if not isinstance(stmt, Stmt):
            return Spot("node", node, routine, edit)
        scope = routine_graph.scopes[stmt.scope]
        into = stmt.scope == head_key(scope.owner or "")
        ref = routine if stmt.scope == ROOT else (scope.owner or "") if into else stmt.scope
        arms = sum(
            1
            for key, scope in routine_graph.scopes.items()
            if scope.owner == node and key != head_key(node)
        )
        position = scope.body.index(node) if node in scope.body else 0
        shape = stmt.opcode.shape if stmt.block else None
        return Spot(
            "node",
            node,
            routine,
            edit,
            stmt.opcode.name,
            ref,
            position,
            len(scope.body),
            shape,
            arms,
        )

    # ---- gestures ---------------------------------------------------------------------- #

    def run(self, label: str, make: Callable[[], brain_edit.Gesture]) -> None:
        """The gesture `make` builds, as one undo step. A gesture the constructor refuses, or the
        workspace does, says why in the message and changes nothing."""
        try:
            gesture = make()
        except EditError as error:
            self.workspace.message = f"{label}: {error}"
            self.studio.changed()
            return
        self.studio.act(gesture.label, lambda: self.workspace.edit_brain(gesture))()

    def _single(self) -> Spot | None:
        """The line the cursor is on, when gestures are on and it is the only one selected."""
        view, row = self.brain.view, self.row()
        if (
            not self.editing
            or view is None
            or row is None
            or not self.workspace.brain_editable(view.row)
        ):
            return None
        return self.spot(row) if len(self.selected()) <= 1 else None

    def _shift(self, steps: int) -> None:
        spot = self._single()
        if spot is not None and spot.what == "node":
            move = brain_edit.earlier if steps < 0 else brain_edit.later
            self.run("Move up" if steps < 0 else "Move down", lambda: move(spot.ref))

    def _delete(self) -> None:
        spot = self._single()
        if spot is not None and spot.what == "node":
            self.run("Delete", lambda: brain_edit.delete(spot.ref))

    def _outer(self) -> list[Spot]:
        """The outermost nodes selected, when nothing else is selected: what Wrap takes."""
        view = self.brain.view
        if view is None:
            return []
        rows = set(self.selected())
        out = []
        for row in sorted(rows):
            if rows.isdisjoint(view.ancestors(row)):
                spot = self.spot(row)
                if spot is None or spot.what != "node":
                    return []
                out.append(spot)
        return out

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        """The menu of the line under the pointer, or of the cursor's line for the Menu key."""
        key = event.reason() == QContextMenuEvent.Reason.Keyboard
        index = (self.currentIndex() if key else self.indexAt(event.pos())).siblingAtColumn(TEXT)
        if not index.isValid():
            return
        if not self.selectionModel().isSelected(index):
            self.setCurrentIndex(index)
        global_point = (
            self.viewport().mapToGlobal(self.visualRect(index).center())
            if key
            else event.globalPos()
        )
        if (menu := self.menu()) is not None:
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            menu.popup(global_point)

    def menu(self) -> QMenu | None:
        """The gestures on the line the cursor is on, or on the lines selected; None when there is
        no brain file to edit, or nothing to do there."""
        view, row = self.brain.view, self.row()
        if (
            not self.editing
            or view is None
            or row is None
            or not self.workspace.brain_editable(view.row)
        ):
            return None
        if len(self.selected()) > 1:
            spots = self._outer()
            if not spots:
                return None
            menu = self._menu()
            self._wrap(menu, spots)
            return menu
        spot = self.spot(row)
        if spot is None:
            return None
        menu = self._menu()
        {"node": self._node, "arm": self._arm, "routine": self._routine}[spot.what](menu, spot)
        return menu

    def _menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        return menu

    def _item(
        self, menu: QMenu, text: str, tip: str, callback: Callable[[], object], enabled: bool = True
    ) -> None:
        act = menu.addAction(text)
        act.setToolTip(tip)
        act.setEnabled(enabled)
        act.triggered.connect(lambda _=False: callback())

    def _add(
        self,
        menu: QMenu,
        text: str,
        make: Callable[[], brain_edit.Gesture],
        tip: str,
        enabled: bool = True,
    ) -> None:
        self._item(menu, text, tip, lambda: self.run(text, make), enabled)

    def _palette(
        self,
        menu: QMenu,
        title: str,
        pick: Callable[[brain_edit.PaletteEntry], brain_edit.Gesture],
        keep: Callable[[brain_edit.PaletteEntry], bool] = lambda entry: True,
    ) -> QMenu:
        """A submenu of the palette: a submenu a group, a long one split by theme."""
        sub = self._sub(menu, title)
        groups = {
            group: got
            for group, entries in brain_edit.PALETTE.items()
            if (got := [entry for entry in entries if keep(entry)])
        }
        sub.setEnabled(bool(groups))
        for group, got in groups.items():
            into = self._sub(sub, group)
            long = len(got) > TIER
            for theme_ in dict.fromkeys(entry.theme for entry in got) if long else [""]:
                target_menu = self._sub(into, theme_) if long else into
                for entry in (x for x in got if x.theme == theme_ or not long):
                    self._add(target_menu, entry.title, partial(pick, entry), entry.meaning)
        return sub

    def _sub(self, menu: QMenu, title: str) -> QMenu:
        sub = menu.addMenu(title)
        sub.setToolTipsVisible(True)
        return sub

    def _insert(self, menu: QMenu, title: str, place: brain_edit.Place) -> None:
        pairs = self.workspace.brain_pairs()
        self._palette(menu, title, lambda entry: brain_edit.insert_entry(place, entry, pairs))

    def _node(self, menu: QMenu, spot: Spot) -> None:
        ref = spot.ref
        self._insert(menu, "Insert before", brain_edit.Place.before(ref))
        self._insert(menu, "Insert after", brain_edit.Place.after(ref))
        if spot.scope:
            self._insert(menu, "Insert at end of scope", brain_edit.Place.end(spot.scope))
        if spot.shape in (Shape.IF_ELSE, Shape.REPEAT):
            self._insert(menu, "Insert inside", brain_edit.Place.end(ref))
        menu.addSeparator()
        self._add(
            menu,
            "Delete",
            lambda: brain_edit.delete(ref),
            "Takes the line out, with all in it (Del)",
        )

        def alike(entry: brain_edit.PaletteEntry) -> bool:
            opcode = entry.entry.opcode
            return opcode.name != spot.opcode and (
                opcode.shape is spot.shape if spot.shape is not None else not opcode.coded
            )

        self._palette(
            menu, "Replace with", lambda entry: brain_edit.replace(ref, entry.opcode), alike
        )
        known = spot.scope is not None
        for text, tip, make, stop in (
            (
                "Move up",
                "Swaps it with the line above it (Alt+Up)",
                brain_edit.earlier,
                spot.position == 0,
            ),
            (
                "Move down",
                "Swaps it with the line below it (Alt+Down)",
                brain_edit.later,
                spot.position >= spot.size - 1,
            ),
        ):
            self._add(menu, text, partial(make, ref), tip, not (known and stop))
        self._wrap(menu, [spot])
        if spot.shape is Shape.IF_ELSE and not spot.arms:
            self._add(
                menu, "Add else", lambda: brain_edit.add_else(ref), "Gives the if an else branch"
            )
        elif spot.shape in (Shape.SWITCH, Shape.RANDOM, Shape.BUCKET, Shape.ZONE):
            self._add(
                menu, "Add arm", lambda: brain_edit.add_arm(ref), "Adds a branch to the block"
            )
            block = None if self.brain.view is None else self.brain.view.nodes.get(ref)
            if isinstance(block, ir.Block) and brain_edit.takes_default(block):
                self._add(
                    menu,
                    "Add default",
                    lambda: brain_edit.add_arm(ref, default=True),
                    "Adds the branch taken when no case matches",
                )
        self._words(menu, spot)

    def _wrap(self, menu: QMenu, spots: Sequence[Spot]) -> None:
        refs = [spot.ref for spot in spots]
        sub = self._palette(
            menu,
            "Wrap in",
            lambda entry: brain_edit.wrap_if(refs, entry.opcode),
            lambda entry: entry.group == "Conditions" and entry.entry.opcode.shape is Shape.IF_ELSE,
        )
        self._add(
            sub, "Pick one", lambda: brain_edit.wrap_pick(refs), "Two branches of an even draw"
        )

    def _arm(self, menu: QMenu, spot: Spot) -> None:
        ref = spot.ref
        self._insert(menu, "Insert at start of arm", brain_edit.Place.start(ref))
        self._insert(menu, "Insert at end of arm", brain_edit.Place.end(ref))
        menu.addSeparator()
        if spot.shape is Shape.IF_ELSE:
            self._add(
                menu, "Remove else", lambda: brain_edit.remove_else(ref), "Takes the else out"
            )
        else:
            self._add(
                menu, "Remove arm", lambda: brain_edit.remove_arm(ref), "Takes the branch out"
            )
        self._words(menu, spot)

    def _routine(self, menu: QMenu, spot: Spot) -> None:
        ref = spot.ref
        self._insert(menu, "Insert at start of routine", brain_edit.Place.start(ref))
        self._insert(menu, "Insert at end of routine", brain_edit.Place.end(ref))
        self._words(menu, spot)

    def _words(self, menu: QMenu, spot: Spot) -> None:
        """Back to the game's, for the line and for its routine; a note."""
        view, ref = self.brain.view, spot.ref
        menu.addSeparator()
        if view is None:
            return
        if spot.what != "routine" and spot.edit == "edited":
            self._add(
                menu,
                f"{brain_edit.BACK} {spot.what}",
                lambda: brain_edit.back_to_game(ref),
                "Drops the edits to this line, and the code and moves hanging on it",
            )
        mine = spot.routine
        kind = self.brain.edit_kind(view.routine_row[mine])
        if kind == "new":
            self._add(
                menu,
                "Remove this new routine",
                lambda: brain_edit.back_to_game(mine),
                "Takes the routine out, with all in it",
            )
        elif kind:
            self._add(
                menu,
                f"{brain_edit.BACK} routine",
                lambda: brain_edit.back_to_game(mine),
                "Drops all the edits to this routine, with the code and moves in it",
            )
        self._item(
            menu, "Note\u2026", "A note on this line, shown after it", lambda: self._note(spot)
        )
        if spot.what == "routine":
            self._item(
                menu,
                "Rename\u2026",
                "A name for the routine, shown wherever the script names it",
                lambda: self._rename(brain_names.ROUTINE, ref),
            )
        node = view.nodes.get(ref)
        var = None if node is None or isinstance(node, ir.Arm) else var_of(node.opcode, node.args)
        if var is not None:
            self._item(
                menu,
                f"Name variable {var}\u2026",
                "A name for the variable, shown wherever the script uses it",
                lambda: self._rename(brain_names.VARS, var),
            )

    def _rename(self, table: str, key: str | int) -> None:
        if (view := self.brain.view) is not None:
            brain_names.rename(self, self.workspace, self.studio, view.row, table, key)

    def _note(self, spot: Spot) -> None:
        """Asks for the note; blank takes it away, Cancel leaves it as it was."""
        text = self.brain.notes.get(spot.ref, "")
        got = self.ask_note(self, spot.ref, text)
        if got is not None:
            self.run("Note", lambda: brain_edit.set_note(spot.ref, got))
