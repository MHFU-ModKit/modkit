# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a combat table of its own is for: the situation's name and the test that leads to it. It
changes nothing itself: `saved` says what was asked for."""

from __future__ import annotations

from typing import NamedTuple

from mhfu_ai_script.catalogue import VARS
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.ui import kit


class Number(NamedTuple):
    """A number of a test: what it is, where it starts and what it can be."""

    text: str
    start: int
    low: int
    high: int


class Condition(NamedTuple):
    """A test to pick."""

    opcode: str
    text: str
    values: tuple[Number, ...] = ()


# where the hunter is is no situation but makes a table's columns (`combat.WHERE`)
CONDITIONS = (
    Condition("if_enraged", "it is enraged"),
    Condition("switch_hp", "its HP is low", (Number("below this many percent", 30, 1, 100),)),
    Condition("if_quest_flag", "the quest has its flag set"),
    Condition(
        "if_var",
        "a script variable has a value",
        (Number("variable", 1, 1, VARS), Number("is", 0, 0, 255)),
    ),
)
TIRED = Condition("if_gauge_a_low", "it is tired")
"""For a port whose fatigue the framework runs, which is what moves the gauge."""
NUMBERS = 2


class _Said(NamedTuple):
    about: str
    save: str


NEW = _Said(
    "A copy of this table plays while the test holds; then change its chances. Where two hold, the"
    " older one plays.",
    "Add situation",
)
OLD = _Said("The copy and what is set in it stay.", "Keep changes")


class SituationEditor(QWidget):
    """`start` opens it; `saved(name, when)` and `left()` close nothing: who listens hides it, or
    says with `refuse` why not."""

    saved = Signal(str, str)
    left = Signal()

    def __init__(self) -> None:
        super().__init__()
        kit.named(self, "situation_editor")
        self._conditions: tuple[Condition, ...] = CONDITIONS
        self.about = kit.label("", role="muted")
        self.name = kit.text_field(
            name="situation_name", tip="What the situation is called in the list"
        )
        self.when = kit.choice(
            [], name="situation_when", tip="When the copy plays", on=lambda _: self._pick()
        )
        self.labels = [kit.label("", role="muted", wrap=False) for _ in range(NUMBERS)]
        self.numbers = [
            kit.integer(name=f"situation_number_{at}", tip="A number of the test")
            for at in range(1, NUMBERS + 1)
        ]
        self.save = kit.button(
            NEW.save, tip="Keeps the name and the test", on=self._save, name="save_situation"
        )
        self.cancel = kit.button(
            "Cancel", tip="Changes nothing", on=self.left.emit, name="cancel_situation"
        )
        self.why = kit.Alert("", "warning")
        fields = [part for pair in zip(self.labels, self.numbers, strict=True) for part in pair]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.about)
        lay.addWidget(kit.row(self.name, self.save, self.cancel, grow=self.name))
        lay.addWidget(kit.row(self.when, *fields, stretch=True))
        lay.addWidget(self.why)
        lay.addStretch(1)

    def start(self, name: str, when: str = "", *, tired: bool) -> None:
        """Shows the one called `name` with its test `when`, without one a new one; `tired` says
        that the monster's fatigue runs."""
        opcode_name, *numbers = when.split() or [CONDITIONS[0].opcode]
        self._conditions = (*CONDITIONS, TIRED) if tired else CONDITIONS
        known = {one.opcode: len(one.values) for one in self._conditions}
        if known.get(opcode_name) != len(numbers) and when:  # one that a file brought
            opcode_name, numbers = when, []
            self._conditions = (*self._conditions, Condition(when, when))
        items = [(one.opcode, f"while {one.text}") for one in self._conditions]
        kit.refill(self.when, items, opcode_name)
        self._pick()
        for number, value in zip(self.numbers, numbers, strict=False):
            number.setValue(int(value, 0))
        said = OLD if when else NEW
        self.about.setText(said.about)
        self.save.setText(said.save)
        self.name.setText(name)
        self.refuse("")
        self.name.setFocus()
        self.name.selectAll()

    def refuse(self, why: str) -> None:
        self.why.setText(why)
        self.why.setVisible(bool(why))

    def _pick(self) -> None:
        values = self._conditions[self.when.currentIndex()].values
        for at, (label, number) in enumerate(zip(self.labels, self.numbers, strict=True)):
            there = at < len(values)
            label.setVisible(there)
            number.setVisible(there)
            if there:
                label.setText(values[at].text)
                number.setRange(values[at].low, values[at].high)
                number.setValue(values[at].start)

    def _save(self) -> None:
        one = self._conditions[self.when.currentIndex()]
        numbers = [str(number.value()) for number, _ in zip(self.numbers, one.values, strict=False)]
        self.saved.emit(self.name.text().strip(), " ".join((one.opcode, *numbers)))
