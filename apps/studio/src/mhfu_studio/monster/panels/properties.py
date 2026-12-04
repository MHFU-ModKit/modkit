# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The property bar under the Behaviour canvas: the selected node's kind, one editor per param
and its note, in one row. The canvas draws a node compact; what it holds is edited here.

A control tells the user's edit and never `set_value`'s; the owner applies it and shows the node
again, which also puts a refused edit back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from mhfu_port.behaviour import ID, NAMES, Param
from PySide6.QtCore import QObject, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QSpinBox,
    QToolButton,
    QWidget,
)

from mhfu_studio.ui import kit

Option = tuple[str, object]
NUMBERS = ("int", "float")
#: a multi-select over the options
PICKS = ("mains", "sides")
NONE = "none"
#: where a number field with no bound ends
_FAR = 10**9
HEIGHT = 40


class ParamControl(QObject):
    """One parameter's control, or the note when `param` is None; `edited` is the user's edit."""

    edited = Signal()

    def __init__(self, param: Param | None, options: Sequence[Option] = ()) -> None:
        super().__init__()
        self.optional = param is not None and param.optional
        self._names = param is not None and param.type in NAMES
        #: a name combo's committed text; what its edit box shows may be ahead of it
        self._held = ""
        self._vals: list[object] = []
        self._opts: list[Option] = []
        self._built = False
        self.ctl = kit.named(self._make(param), kit.slug(param.name) if param else "note")
        if param is not None:
            self.ctl.setToolTip(param.tip)
        self.set_options(options)

    def _make(self, param: Param | None) -> QWidget:
        if param is None:
            line = QLineEdit()
            line.setPlaceholderText("note")
            line.setMinimumWidth(160)
            line.editingFinished.connect(self._changed)
            return line
        if param.type in NUMBERS:
            return self._number(param)
        if param.type in PICKS:
            button = QToolButton()
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setMinimumWidth(120)
            menu = QMenu(button)
            menu.triggered.connect(self._changed)  # a click, not a `setChecked`
            button.setMenu(menu)
            return button
        combo = QComboBox()
        combo.setMinimumWidth(120)
        if param.type in NAMES:
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.setCompleter(cast(Any, None))  # no inline completion: a name may start another
            combo.currentIndexChanged.connect(self._commit)
            edit = combo.lineEdit()
            if edit is not None:
                edit.editingFinished.connect(self._commit)
        elif param.type in ("choice", "part"):
            combo.currentIndexChanged.connect(self._changed)
        else:
            raise ValueError(f"parameter {param.name!r}: unknown type {param.type!r}")
        return combo

    def _number(self, param: Param) -> QWidget:
        low = -_FAR if param.low is None else param.low
        high = _FAR if param.high is None else param.high
        box: QSpinBox | QDoubleSpinBox
        if param.type == "int":
            box = QSpinBox()
            box.setRange(int(low) - param.optional, int(high))
        else:
            box = QDoubleSpinBox()
            step = 0.1 if high - low >= 1 else 0.01
            box.setDecimals(3)
            box.setSingleStep(step)
            box.setRange(low - step * param.optional, high)
        if param.optional:
            box.setSpecialValueText(NONE)  # the least value shows as "none"
        box.setKeyboardTracking(False)  # one change per edit, not per keystroke
        box.setMinimumWidth(80)
        box.valueChanged.connect(self._changed)
        return box

    # -- the value -- #

    def get_value(self) -> object:
        ctl = self.ctl
        if isinstance(ctl, QLineEdit):
            return ctl.text()
        if isinstance(ctl, QSpinBox | QDoubleSpinBox):
            if self.optional and ctl.value() == ctl.minimum():
                return None
            return int(ctl.value()) if isinstance(ctl, QSpinBox) else float(ctl.value())
        if isinstance(ctl, QComboBox):
            if self._names:
                return ctl.currentText()
            return (
                self._vals[ctl.currentIndex()]
                if 0 <= ctl.currentIndex() < len(self._vals)
                else None
            )
        return tuple(
            option_value
            for (_, option_value), action in zip(self._opts, self._actions(), strict=True)
            if action.isChecked()
        )

    def set_value(self, value: object) -> None:
        ctl = self.ctl
        with QSignalBlocker(ctl):
            if isinstance(ctl, QLineEdit):
                ctl.setText("" if value is None else str(value))
            elif isinstance(ctl, QSpinBox | QDoubleSpinBox):
                ctl.setValue(cast(Any, ctl.minimum() if value is None else value))
            elif isinstance(ctl, QComboBox) and self._names:
                text = "" if value is None else str(value)
                ctl.setCurrentIndex(ctl.findText(text))  # -1 clears the edit box
                if ctl.currentText() != text:  # a name the options lack still shows
                    ctl.setEditText(text)
                self._held = text
            elif isinstance(ctl, QComboBox):
                if value not in self._vals:  # a value the options lack still shows
                    self._vals.append(value)
                    ctl.addItem(str(value))
                ctl.setCurrentIndex(self._vals.index(value))
            else:
                picked = list(cast(Any, value or ()))
                for (_, option_value), action in zip(self._opts, self._actions(), strict=True):
                    action.setChecked(option_value in picked)
                self._summary()

    def same(self, value: object) -> bool:
        """Whether the control already shows `value` (numbers to the box's own rounding)."""
        have = self.get_value()
        if isinstance(have, float) and isinstance(value, int | float):
            return abs(have - value) < 5e-4
        if isinstance(self.ctl, QToolButton):
            return set(cast(Any, have)) == set(cast(Any, value or ()))
        return have == value

    def set_options(self, options: Sequence[Option]) -> None:
        """Replaces a combo's or a multi-select's entries, keeping what is picked."""
        ctl = self.ctl
        if not isinstance(ctl, QComboBox | QToolButton):
            return
        built = self._built
        if built and list(options) == self._opts:
            return
        keep = (self._held if self._names else self.get_value()) if built else None
        self._built, self._opts = True, list(options)
        if isinstance(ctl, QComboBox) and self._names:
            with QSignalBlocker(ctl):
                ctl.clear()
                ctl.addItems([str(option_value) for _, option_value in self._opts])
        elif isinstance(ctl, QComboBox):
            none = self.optional and all(option_value is not None for _, option_value in self._opts)
            self._vals = ([None] if none else []) + [option_value for _, option_value in self._opts]
            with QSignalBlocker(ctl):
                ctl.clear()
                ctl.addItems([NONE] * none + [label for label, _ in self._opts])
        else:
            menu = ctl.menu()
            menu.clear()
            for label, _ in self._opts:
                menu.addAction(label).setCheckable(True)
        if built:
            self.set_value(keep)
        elif isinstance(ctl, QToolButton):
            self._summary()

    def _actions(self) -> list[Any]:
        return list(cast(QToolButton, self.ctl).menu().actions())

    def _summary(self) -> None:
        names = [
            label
            for (label, _), action in zip(self._opts, self._actions(), strict=True)
            if action.isChecked()
        ]
        text = ", ".join(names) if 0 < len(names) <= 2 else f"{len(names)} picked"
        cast(QToolButton, self.ctl).setText(text if names else (NONE if self.optional else "-"))

    def _commit(self, *_: object) -> None:
        """A name combo's pick or typed text: a name that is not one is put back, unheard."""
        text = cast(QComboBox, self.ctl).currentText().strip()
        if text == self._held:
            return
        if ID.fullmatch(text) is None:
            self.set_value(self._held)
            return
        self.set_value(text)
        self._changed()

    def _changed(self, *_: object) -> None:
        if isinstance(self.ctl, QToolButton):
            self._summary()
        self.edited.emit()


@dataclass(frozen=True)
class Plays:
    """The picker for the move a rule plays: `block` plays `current` (None: none yet) and may be
    given any of `moves`; `none` words the entry that means no move."""

    block: str
    current: str | None
    moves: tuple[str, ...]
    none: str = "nothing"


@dataclass(frozen=True)
class Play:
    """A Play in game button for `move`; `off` is why it cannot play now, if it cannot."""

    move: str
    off: str = ""


@dataclass(frozen=True)
class Detail:
    """What the bar shows of one node: its kind, params with their `values` and `options` (a
    combo's or a multi-select's (label, value) list, else the param's `choices`), a `plays`
    picker, its note and a Play in game button. A node with no params and no `note` shows only
    its title and tip."""

    id: str
    title: str
    tip: str = ""
    params: tuple[Param, ...] = ()
    values: Mapping[str, object] = field(default_factory=dict)
    options: Mapping[str, Sequence[Option]] = field(default_factory=dict)
    label: str = ""
    note: bool = True
    note_tip: str = "A note on this block, kept in the port manifest"
    plays: Plays | None = None
    play: Play | None = None


class PropertyBar(QWidget):
    """One row of editors for one node; empty for none."""

    param_changed = Signal(str, str, object)
    label_changed = Signal(str, str)
    #: the block, the move it played (None: none yet), the move it plays now (None: none)
    plays_changed = Signal(str, object, object)
    play_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(HEIGHT)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(2, 0, 2, 0)
        self._lay.setSpacing(8)
        self._shape: tuple[object, ...] | None = None
        self._plays = Plays("", None, ())
        self._id = ""
        #: the note as the document holds it: an edit that leaves it so says nothing
        self._label = ""
        self.controls: dict[str, ParamControl] = {}
        self.note: ParamControl | None = None
        self.plays: ParamControl | None = None
        self.play: QPushButton | None = None
        self._owned: list[QWidget] = []

    def show_detail(self, detail: Detail | None) -> None:
        """The editors of `detail`; the same node again only brings their values up to date, so a
        refused edit goes back and an accepted one shows as the document holds it."""
        if detail is None:
            self._clear()
            return
        shape = (
            detail.id,
            detail.title,
            detail.note,
            tuple((param.name, param.type) for param in detail.params),
            None if detail.plays is None else detail.plays.moves,
            detail.play,
        )
        if shape != self._shape:
            self._clear()
            self._build(detail)
            self._shape = shape
        self._id, self._label = detail.id, detail.label
        for param in detail.params:
            control = self.controls[param.name]
            control.set_options(self._options(detail, param))
            want = detail.values.get(param.name)
            if (want is not None or control.optional) and not control.same(want):
                control.set_value(want)
        if self.note is not None and not self.note.same(detail.label):
            self.note.set_value(detail.label)
        if self.plays is not None and detail.plays is not None:
            self._plays = detail.plays
            if not self.plays.same(detail.plays.current):
                self.plays.set_value(detail.plays.current)

    @staticmethod
    def _options(detail: Detail, param: Param) -> list[Option]:
        got = detail.options.get(param.name)
        return list(got) if got is not None else [(choice, choice) for choice in param.choices]

    def _noted(self, text: str) -> None:
        if text != self._label:
            self.label_changed.emit(self._id, text)

    def _clear(self) -> None:
        for widget in self._owned:
            self._lay.removeWidget(widget)
            widget.deleteLater()
        for control in [
            *self.controls.values(),
            *([self.note] if self.note else []),
            *([self.plays] if self.plays else []),
        ]:
            control.deleteLater()
        self._owned, self.controls, self.note, self._shape = [], {}, None, None
        self.plays, self.play = None, None

    def _add(self, widget: QWidget, stretch: int = 0) -> None:
        self._lay.addWidget(widget, stretch)
        self._owned.append(widget)

    def _build(self, detail: Detail) -> None:
        self._id = detail.id
        title = kit.label(detail.title, role="title", wrap=False)
        title.setToolTip(detail.tip)
        self._add(title)
        if detail.plays is not None:
            self._build_plays(detail.plays)
        for param in detail.params:
            self._add(kit.label(param.title, role="muted", wrap=False))
            control = ParamControl(param, self._options(detail, param))
            control.edited.connect(
                lambda control=control, name=param.name: self.param_changed.emit(
                    self._id, name, control.get_value()
                )
            )
            self.controls[param.name] = control
            self._add(control.ctl)
        if detail.note:
            self._add(kit.label("Note", role="muted", wrap=False))
            note = self.note = ParamControl(None)
            note.ctl.setToolTip(detail.note_tip)
            note.edited.connect(lambda: self._noted(str(note.get_value())))
            self._add(note.ctl, 1)
        else:
            self._add(kit.label(detail.tip.split("\n")[0], role="muted", wrap=False), 1)
        if detail.play is not None:
            move = detail.play.move
            off = detail.play.off
            self.play = kit.button(
                "Play",
                tip=f"Play in game: {off}"
                if off
                else f"Plays {move} in the running game, as Play in game does in Moves",
                on=lambda: self.play_requested.emit(move),
                icon="ph.play",
                name="play",
            )
            self.play.setEnabled(not off)
            self._add(self.play)

    def _build_plays(self, plays: Plays) -> None:
        self._plays = plays
        self._add(kit.label("Plays", role="muted", wrap=False))
        param = Param(
            "plays",
            "choice",
            "Plays",
            choices=plays.moves,
            tip="The move this rule plays when it fires; nothing leaves the rule unfinished,"
            " and an unfinished rule does not run",
        )
        options: list[Option] = [(plays.none, None), *((move, move) for move in plays.moves)]
        control = self.plays = ParamControl(param, options)
        control.edited.connect(
            lambda: self.plays_changed.emit(
                self._plays.block, self._plays.current, control.get_value()
            )
        )
        self._add(control.ctl)
