# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The steps of a combo of the modder's own: its name, what it plays in order, and the moves to
pick from. It changes nothing itself: `saved` and `removed` say what was asked for."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import NamedTuple

from mhfu_ai_script import combat_edit
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget

from mhfu_studio.ui import kit

DATA = Qt.ItemDataRole.UserRole


class Playable(NamedTuple):
    """A move that a combo can play."""

    line: str
    """What the combo keeps it as (`combat_edit.code`, or the name of a port's own move)."""
    text: str
    pair: tuple[int, int]


class ComboEditor(QWidget):
    """`start` opens it on a combo; `saved(name, steps)`, `removed()` and `left()` close nothing:
    who listens hides it, or says with `refuse` why not."""

    saved = Signal(str, tuple)
    removed = Signal()
    left = Signal()

    def __init__(self) -> None:
        super().__init__()
        kit.named(self, "combo_editor")
        self._steps: list[str] = []
        self._moves: Sequence[Playable] = ()
        self._say: Callable[[str], str] = str
        self._build()

    def _build(self) -> None:
        self.name = kit.text_field(name="combo_name", tip="What the combo is called in the table")
        self.save = kit.button(
            "Save combo", tip="Keeps the name and the steps", on=self._save, name="save_combo"
        )
        self.cancel = kit.button(
            "Cancel", tip="Leaves the combo as it was", on=self.left.emit, name="cancel_combo"
        )
        self.remove = kit.button(
            "Remove combo",
            tip="Takes the combo out of every table; what it took over comes back",
            on=self.removed.emit,
            name="remove_combo",
        )
        self.about = kit.label("", role="muted")
        self.why = kit.Alert("", "warning")
        self.steps = kit.Items(
            name="combo_steps", tip="What the monster does, in order", empty="No steps yet"
        )
        self.steps.currentRowChanged.connect(lambda _: self._ready())
        self.earlier = kit.button(
            "Up", tip="Plays the step earlier", on=lambda: self._shift(-1), name="step_up"
        )
        self.later = kit.button(
            "Down", tip="Plays the step later", on=lambda: self._shift(1), name="step_down"
        )
        self.out = kit.button(
            "Take out", tip="Takes the step out", on=self._take_out, name="step_out"
        )
        self.wanted = kit.text_field(
            name="find_move",
            tip="Shows the moves with this in their name; Return adds the first",
            placeholder="Find a move",
        )
        self.wanted.textChanged.connect(lambda _: self._list())
        self.wanted.returnPressed.connect(self._add)
        self.moves = kit.Items(
            name="combo_moves",
            tip="The moves the combo can play: point at one to see it, double-click to add it",
            empty="No move is called that",
        )
        self.moves.setMouseTracking(True)
        self.moves.itemDoubleClicked.connect(self._add_item)
        self.add = kit.button(
            "Add move",
            tip="Adds the move picked after the step picked",
            on=self._add,
            name="add_move",
        )

        left, right = QWidget(), QWidget()
        for side, parts in (
            (left, (self.steps, kit.row(self.earlier, self.later, self.out, stretch=True))),
            (right, (self.wanted, self.moves, kit.row(self.add, stretch=True))),
        ):
            column = QVBoxLayout(side)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(6)
            for part in parts:
                column.addWidget(part)
        lists = QHBoxLayout()
        lists.setSpacing(12)
        lists.addWidget(left, 1)
        lists.addWidget(right, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(kit.row(self.name, self.save, self.cancel, self.remove, grow=self.name))
        lay.addWidget(self.about)
        lay.addWidget(self.why)
        lay.addLayout(lists, 1)

    def start(
        self,
        name: str,
        steps: Sequence[str],
        moves: Sequence[Playable],
        say: Callable[[str], str],
        *,
        about: str,
        kept: bool,
    ) -> None:
        """Shows a combo; `say` puts a step in words, `kept` says that there is one to remove."""
        self._steps, self._moves, self._say = list(steps), moves, say
        self.name.setText(name)
        self.about.setText(about)
        self.remove.setVisible(kept)
        self.wanted.clear()
        self.refuse("")
        self._draw(max(self._last() - 1, 0))
        self._list()
        self.name.setFocus()
        self.name.selectAll()

    def refuse(self, why: str) -> None:
        self.why.setText(why)
        self.why.setVisible(bool(why))

    def _draw(self, at: int) -> None:
        texts = [f"{number}. {self._say(line)}" for number, line in enumerate(self._steps, 1)]
        self.steps.set_items([kit.Item(text, at) for at, text in enumerate(texts)])
        self.steps.setCurrentRow(at)
        self._ready()

    def _ready(self) -> None:
        at, last = self._at(), self._last()
        self.earlier.setEnabled(0 < at < last)
        self.later.setEnabled(0 <= at < last - 1)
        self.out.setEnabled(at >= 0)
        self.save.setEnabled(bool(self._steps))

    def _last(self) -> int:
        """Where a move can go at the latest: in front of what ends the combo."""
        ends = (at for at, step in enumerate(self._steps) if combat_edit.is_ending(step))
        return next(ends, len(self._steps))

    def _at(self) -> int:
        return self.steps.currentRow() if self._steps else -1

    def _list(self) -> None:
        """The moves whose name has what is typed."""
        text = self.wanted.text().strip().lower()
        found = [move for move in self._moves if text in move.text.lower()]
        self.moves.set_items([kit.Item(move.text, move) for move in found])
        self.moves.setCurrentRow(0 if found else -1)
        self.add.setEnabled(bool(found))

    def _add(self) -> None:
        if (item := self.moves.currentItem()) is not None:
            self._add_item(item)

    def _add_item(self, item: QListWidgetItem) -> None:
        move = item.data(DATA)
        if isinstance(move, Playable):
            at = min(self._at() + 1, self._last())
            self._steps.insert(at, move.line)
            self._draw(at)

    def _shift(self, places: int) -> None:
        at = self._at()
        self._steps.insert(at + places, self._steps.pop(at))
        self._draw(at + places)

    def _take_out(self) -> None:
        at = self._at()
        del self._steps[at]
        self._draw(min(at, len(self._steps) - 1))

    def _save(self) -> None:
        self.saved.emit(self.name.text(), tuple(self._steps))
