# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A combat table whose chances are typed: percentages in, draws of 32 out.

What a cell is drawn as and takes is its `ShareCell`; the table only says what was typed."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal, NamedTuple

from mhfu_ai_script import draw
from PySide6.QtCore import (
    QAbstractItemModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QSignalBlocker,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QBrush, QFont, QFontMetrics, QKeyEvent, QPainter, QValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLineEdit,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from mhfu_studio.ui import kit, theme

CELL = Qt.ItemDataRole.UserRole + 1
PAD = 8
BAR = 3
_Index = QModelIndex | QPersistentModelIndex


class ShareCell(NamedTuple):
    """How a cell of the table stands."""

    state: Literal["own", "set", "moved"] = "own"
    """The game's own, set by the user, or moved along with one that was."""
    was: str = ""
    """What the game has, where that is another chance."""
    why: str = ""
    """Why it cannot be set; empty when it can."""
    most: int = draw.DRAW
    """The draws that what is set beside it leaves."""
    seen: str = ""
    """How often a count saw it drawn."""

    @property
    def below(self) -> str:
        """The small line under the chance."""
        return ", ".join(filter(None, (self.was, self.seen)))


def steps_of(percent: int) -> int:
    """The draws of 32 nearest to a percentage; none only for 0."""
    return max(round(percent * draw.DRAW / 100), 1) if percent else 0


def percent_of(steps: int) -> int:
    return round(steps * 100 / draw.DRAW)


class _Fits(QValidator):
    """A percentage that what is set beside it leaves room for; `told` says what would fit."""

    def __init__(self, most: int, told: Callable[[str], None], parent: QWidget) -> None:
        super().__init__(parent)
        self.most, self.told = most, told

    def validate(self, text: str, position: int) -> tuple[QValidator.State, str, int]:
        if not text:
            return QValidator.State.Acceptable, text, position
        if not (text.isascii() and text.isdigit()):
            return QValidator.State.Invalid, text, position
        if int(text) > 100 or steps_of(int(text)) > self.most:
            taken = draw.DRAW - self.most
            rest = f": the others you set here take {percent_of(taken)}%" if taken else ""
            self.told(f"At most {percent_of(self.most)}% fits{rest}")
            return QValidator.State.Invalid, text, position
        return QValidator.State.Acceptable, text, position


class _Shares(QStyledItemDelegate):
    """Draws a `ShareCell` and edits it as a percentage."""

    def __init__(self, table: ShareTable) -> None:
        super().__init__(table)
        self.table = table

    @staticmethod
    def _small(font: QFont) -> QFont:
        small = QFont(font)
        small.setPointSizeF(max(font.pointSizeF() - 2, 6.0))
        return small

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        cell = index.data(CELL)
        if not isinstance(cell, ShareCell):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, option.widget)
        painter.save()
        room, accent = QRect(opt.rect), theme.accent()
        picked = bool(opt.state & QStyle.StateFlag.State_Selected)
        ink = opt.palette.highlightedText().color() if picked else opt.palette.text().color()
        if cell.state == "set" and not picked:
            fill = theme.accent()
            fill.setAlphaF(0.22)
            painter.fillRect(room, fill)
        if cell.state == "set":
            painter.fillRect(QRect(room.left(), room.top(), BAR, room.height()), accent)
        if cell.why:
            lines = theme.text(muted=True)
            lines.setAlphaF(0.35)
            painter.fillRect(room, QBrush(lines, Qt.BrushStyle.BDiagPattern))
        if self.table.currentIndex() == index:
            painter.setPen(accent)
            painter.drawRect(room.adjusted(0, 0, -1, -1))
        font, small = QFont(opt.font), self._small(opt.font)
        font.setBold(cell.state == "set")
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        top = room.adjusted(PAD, 0, -PAD, 0)
        if cell.below:
            below = QFontMetrics(small).height()
            top.adjust(0, 2, 0, -below - 2)
            painter.setFont(small)
            painter.setPen(ink if picked else theme.text(muted=True))
            under = QRect(top.left(), top.bottom() + 1, top.width(), below)
            painter.drawText(under, int(right), cell.below)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(top, int(right), text)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:  # noqa: N802
        cell = index.data(CELL)
        if not isinstance(cell, ShareCell):
            return super().sizeHint(option, index)
        bold = QFont(option.font)
        bold.setBold(True)
        upper, lower = QFontMetrics(bold), QFontMetrics(self._small(option.font))
        text = str(index.data())
        wide = max(upper.horizontalAdvance(text), lower.horizontalAdvance(cell.below))
        high = upper.height() + (lower.height() + 4 if cell.below else 6)
        return QSize(wide + 2 * PAD + BAR, high)

    def createEditor(  # noqa: N802
        self, parent: QWidget, option: QStyleOptionViewItem, index: _Index
    ) -> QWidget:
        editor = kit.named(QLineEdit(parent), "share")
        editor.setToolTip("How often, in percent; empty for the game's own")
        editor.setAlignment(Qt.AlignmentFlag.AlignRight)
        cell = index.data(CELL)
        most = cell.most if isinstance(cell, ShareCell) else draw.DRAW
        editor.setValidator(_Fits(most, self.table.told.emit, editor))
        return editor

    def setEditorData(self, editor: QWidget, index: _Index) -> None:  # noqa: N802
        assert isinstance(editor, QLineEdit)
        text = str(index.data()).removesuffix("%")
        editor.setText(text if text.isdigit() else "")

    def setModelData(  # noqa: N802
        self, editor: QWidget, model: QAbstractItemModel, index: _Index
    ) -> None:
        assert isinstance(editor, QLineEdit)
        if editor.isModified():  # the chance it has now can be typed too, to hold it
            typed = editor.text()
            self.table.take(index.row(), index.column(), int(typed) if typed else None)


class ShareTable(kit.Table):
    """`typed(row, column, draws)` after a percentage was typed, None for the game's own;
    `stepped(row, column, more)` for one draw more or less; `told` why something is refused."""

    typed = Signal(int, int, object)
    stepped = Signal(int, int, int)
    told = Signal(str)

    def __init__(self, *, name: str, tip: str) -> None:
        super().__init__([""], name=name, tip=tip, numbers_from=1)
        self.setItemDelegate(_Shares(self))
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        #: why nothing at all can be set, for what is typed anyway
        self.closed = ""

    def set_cells(self, cells: Sequence[Sequence[ShareCell]]) -> None:
        """How the cells from the second column on stand, after `set_rows`."""
        with QSignalBlocker(self):
            for row in range(self.rowCount()):
                line = cells[row] if row < len(cells) else ()
                for column in range(self.columnCount()):
                    if (item := self.item(row, column)) is None:
                        continue
                    cell = line[column - 1] if 0 < column <= len(line) else None
                    item.setData(CELL, cell)
                    takes = cell is not None and not cell.why and not self.closed
                    editable = Qt.ItemFlag.ItemIsEditable
                    item.setFlags(item.flags() | editable if takes else item.flags() & ~editable)
        self.horizontalHeader().resizeSections()
        self.resizeRowsToContents()
        self.viewport().update()

    def typing(self) -> bool:
        """A percentage is being typed: another filling would take it away."""
        return self.state() == QAbstractItemView.State.EditingState

    def cell(self, row: int, column: int) -> ShareCell | None:
        item = self.item(row, column)
        found = None if item is None else item.data(CELL)
        return found if isinstance(found, ShareCell) else None

    def take(self, row: int, column: int, percent: int | None) -> None:
        """Shows what was typed until the table is filled again, and says it."""
        if percent is not None and (item := self.item(row, column)) is not None:
            with QSignalBlocker(self):
                item.setText(f"{percent}%")
            self._shown = None
        self.typed.emit(row, column, None if percent is None else steps_of(percent))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        row, column = self.currentRow(), self.currentColumn()
        cell, text = self.cell(row, column), event.text()
        held = event.modifiers() & ~(
            Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier
        )
        back = event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if cell is None or held or not (back or enter or text.isprintable() and text.strip()):
            super().keyPressEvent(event)
        elif why := self.closed or cell.why:
            self.told.emit(f"This cannot be set: {why}")
        elif back:
            self.typed.emit(row, column, None)
        elif enter:
            # the Return that ends an edit comes here too
            if not self.typing():
                self.edit(self.currentIndex())
        elif text in "+-":
            self.stepped.emit(row, column, 1 if text == "+" else -1)
        elif text.isdigit():
            super().keyPressEvent(event)
