# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The outline beside the Behaviour canvas: every trigger of the port, with how many rules it
starts and where they stand in the order the brain checks them. Picking one scopes the canvas.

The triggers are the package's (`mhfu_port.behaviour.triggers`); this module words them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from mhfu_port.behaviour import KINDS, Path, Trigger
from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from mhfu_studio.monster.behaviour import ALL
from mhfu_studio.ui import theme

SECTIONS = {"event": "When", "state": "Between moves", "move": "While a move plays"}
DASH = "—"
RANGE = "–"
SEP = " › "
DOT = "·"
TIMES = "×"
ARROW = " → "
MOST = 8
"""The most rules a move's tip names."""
ROW_H, COUNT_W, SPAN_W, PAD_X, FIRED_W = 24, 24, 66, 8, 46
WIDTH = 224
#: the item roles: what the delegate draws, the key a row stands for, and how often the game
#: fired its rules ("" when not watching)
CELL = Qt.ItemDataRole.UserRole + 1
KEY = Qt.ItemDataRole.UserRole
FIRED = Qt.ItemDataRole.UserRole + 2


def times(count: int) -> str:
    """How often the game fired a rule, `7×`."""
    return f"{count}{TIMES}"


ZERO = times(0)


def total(trigger: Trigger, fires: Mapping[int, int]) -> int:
    """How often the game fired the rules of `trigger`."""
    return sum(fires.get(rank, 0) for rank, _ in trigger.rules)


def span(trigger: Trigger) -> str:
    """`#first` or `#first–#last`: where a trigger's rules stand among all of them."""
    if not trigger.rules:
        return ""
    low, high = min(trigger.ranks), max(trigger.ranks)
    return f"#{low}" if low == high else f"#{low}{RANGE}#{high}"


def short(kind: str) -> str:
    """A kind's title as the outline says it: the section already says "When" and "Between
    moves", and the base monster is the only one a state belongs to."""
    title = KINDS[kind].title.removeprefix("On ").removeprefix("Base monster ")
    return title[:1].upper() + title[1:]


def title(trigger: Trigger) -> str:
    """The outline's row for `trigger`."""
    if trigger.section == "move":
        return trigger.name
    return f"{short(trigger.kind)} · {trigger.name}" if trigger.name else short(trigger.kind)


def plays_tip(name: str, played_by: Sequence[tuple[int, str]], then: Sequence[str]) -> str:
    """A move's tip: the rules that play it, each a rank and its trigger, and what it hands to."""
    head = f"{name} {DOT} " + (
        f"played by {len(played_by)} rule{'' if len(played_by) == 1 else 's'}"
        if played_by
        else "no rule plays it"
    )
    more = [f"and {len(played_by) - MOST} more"] if len(played_by) > MOST else []
    lines = [f"#{rank} {DOT} {who}" for rank, who in played_by[:MOST]]
    return "\n".join([head, *lines, *more, *([f"then {ARROW.join(then)}"] if then else [])])


def says_all(total: int) -> str:
    """The header over All's rows."""
    return f"All rules {DASH} {total} in the order they are checked"


def label(trigger: Trigger) -> str:
    """`trigger` in a frame's title: its row, a move's worded as the while-playing port it is."""
    return f"while {trigger.name}" if trigger.section == "move" else title(trigger)


def tip(trigger: Trigger) -> str:
    if trigger.section == "move":
        return f"The rules that start from the while-playing port of {trigger.name}"
    return KINDS[trigger.kind].tip


def says(trigger: Trigger, total: int) -> str:
    """The header over a scoped canvas: `All › Part break — 4 rules, #first–#last of n`."""
    name = f"While {trigger.name} plays" if trigger.section == "move" else title(trigger)
    count = len(trigger.rules)
    tail = (
        f"{count} rule{'' if count == 1 else 's'}, {span(trigger)} of {total}"
        if count
        else "no rules"
    )
    return f"All{SEP}{name} {DASH} {tail}"


def holds(
    triggers: Sequence[Trigger], opens: Mapping[str, Sequence[Path]], key: str, block: str
) -> bool:
    """Whether trigger `key` has a rule, with a move or not, that runs through `block`."""
    trigger = next((trigger for trigger in triggers if trigger.key == key), None)
    rules = [rule_path for _, rule_path in trigger.rules] if trigger is not None else []
    return any(block in rule_path.blocks for rule_path in [*rules, *opens.get(key, [])])


def owner(
    triggers: Sequence[Trigger], opens: Mapping[str, Sequence[Path]], block: str
) -> str | None:
    """The key of the first trigger one of whose rules runs through `block`; None: it is on no
    rule."""
    return next(
        (trigger.key for trigger in triggers if holds(triggers, opens, trigger.key, block)), None
    )


class _Row(QStyledItemDelegate):
    """A row: its title left, its rule count and rank range right. The stylesheet draws the
    hover and selection fill across the whole row."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, count, ranks, kind = index.data(CELL)
        opt.text = ""
        widget = option.widget
        (widget.style() if widget else QApplication.style()).drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget
        )
        quiet = theme.text(muted=True)
        font = QFont(opt.font)
        room = QRectF(opt.rect).adjusted(PAD_X, 0, -PAD_X, 0)
        if kind == "head":
            font.setBold(True)
            font.setPointSizeF(font.pointSizeF() * 0.85)
            painter.setFont(font)
            painter.setPen(quiet)
            painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, text.upper())
            return
        right = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        painter.setFont(font)
        painter.setPen(quiet)
        painter.drawText(room, right, ranks)
        room.setRight(room.right() - SPAN_W)
        painter.drawText(room, right, count)
        room.setRight(room.right() - COUNT_W)
        if fired := index.data(FIRED):
            painter.setPen(theme.text() if fired != ZERO else quiet)
            painter.drawText(room, right, fired)
            room.setRight(room.right() - FIRED_W)
        if kind == "all":
            font.setBold(True)
            painter.setFont(font)
        painter.setPen(quiet if kind == "none" else theme.text())
        shown = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, room.width())
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, shown)

    def sizeHint(  # noqa: N802
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(0, ROW_H)


class Outline(QListWidget):
    """The triggers as a list under "All rules"; `picked` carries a row's key."""

    picked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setToolTip(
            "What starts a rule: pick one to see only its rules, in the order they are checked."
            " Greyed: nothing starts from it."
        )
        self.setFixedWidth(WIDTH)
        self.setItemDelegate(_Row(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self._now = ALL
        self._fired: Mapping[str, str] = {}
        self.currentItemChanged.connect(self._changed)

    def set_triggers(self, triggers: Sequence[Trigger], total: int, now: str) -> None:
        """The rows for `triggers` and `total` rules, `now` picked, no `picked` for any of it."""
        self._now = now
        self.blockSignals(True)
        self.clear()
        self._add(ALL, (f"All rules ({total})", "", "", "all"), "Every rule, as stored")
        section = ""
        for trigger in triggers:
            if trigger.section != section:
                section = trigger.section
                head = QListWidgetItem()
                head.setData(CELL, (SECTIONS[section], "", "", "head"))
                head.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.addItem(head)
            count = str(len(trigger.rules)) if trigger.rules else DASH
            self._add(
                trigger.key,
                (title(trigger), count, span(trigger), "row" if trigger.rules else "none"),
                tip(trigger),
            )
        self.setCurrentItem(self.item_of(now))
        self.blockSignals(False)
        self.set_fired(self._fired)

    def set_fired(self, fired: Mapping[str, str]) -> None:
        """What each row says of how often the game fired its rules, by key (none: not
        watching); the rows keep their place, and the outline widens for the extra column."""
        self._fired = fired
        for index in range(self.count()):
            item = self.item(index)
            if item is not None and item.data(KEY) is not None:
                item.setData(FIRED, fired.get(str(item.data(KEY)), ""))
        self.setFixedWidth(WIDTH + FIRED_W if fired else WIDTH)
        self.viewport().update()

    def _add(self, key: str, cell: tuple[str, str, str, str], tip_: str) -> None:
        item = QListWidgetItem()
        item.setData(CELL, cell)
        item.setData(KEY, key)
        item.setToolTip(tip_)
        self.addItem(item)

    def item_of(self, key: str) -> QListWidgetItem:
        """The row for `key`; the first row, All, if none."""
        found = (self.item(index) for index in range(self.count()))
        return next(
            (item for item in found if item is not None and item.data(KEY) == key), self.item(0)
        )

    def _changed(self, item: QListWidgetItem | None, _old: QListWidgetItem | None = None) -> None:
        key = item.data(KEY) if item is not None else None
        if isinstance(key, str) and key != self._now:
            self._now = key
            self.picked.emit(key)
