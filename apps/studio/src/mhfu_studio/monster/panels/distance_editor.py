# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where a column of a combat table is split in two, and what a part starts as. It changes nothing
itself: `saved` says what was asked for."""

from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.ui import kit

STEP = 100
"""What the game's own test counts distances in (`switch_dist`)."""
FARTHEST = 255 * STEP
_NEAR, _FAR = "switch_dist", "not switch_dist"


def room(low: float, high: float) -> range:
    """The distances at which a column that reaches from `low` to `high` can be split."""
    first = math.floor(low / STEP) + 1
    last = FARTHEST // STEP if math.isinf(high) else min(math.ceil(high / STEP) - 1, 255)
    return range(first * STEP, last * STEP + 1, STEP)


class DistanceEditor(QWidget):
    """`start` opens it; `saved(when, like)` and `left()` close nothing: who listens hides it, or
    says with `refuse` why not. `like` is the column a part starts as, empty for the same one."""

    saved = Signal(str, str)
    left = Signal()

    def __init__(self) -> None:
        super().__init__()
        kit.named(self, "distance_editor")
        self.about = kit.label("", role="muted")
        self.distance = kit.integer(
            name="split_distance",
            tip="Where the farther part begins, in steps of 100",
            low=STEP,
            high=FARTHEST,
            step=STEP,
            on=self._round,
        )
        self.part = kit.choice(
            [(_NEAR, "the nearer part starts as"), (_FAR, "the farther part starts as")],
            name="split_part",
            tip="Which of the two parts starts as another column; the other one stays as it is",
            on=lambda _: None,
        )
        self.like = kit.choice(
            [], name="split_like", tip="Whose chances it starts with", on=lambda _: None
        )
        self.save = kit.button(
            "Split", tip="Makes two parts of the column", on=self._save, name="save_split"
        )
        self.cancel = kit.button(
            "Cancel", tip="Leaves the column as it is", on=self.left.emit, name="cancel_split"
        )
        self.why = kit.Alert("", "warning")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.about)
        at = kit.label("at the distance", role="muted", wrap=False)
        lay.addWidget(kit.row(at, self.distance, self.part, self.like, stretch=True))
        lay.addWidget(kit.row(self.save, self.cancel, stretch=True))
        lay.addWidget(self.why)
        lay.addStretch(1)

    def start(self, head: str, where: range, others: Sequence[tuple[str, str]]) -> None:
        """Asks about the column `head`, which can be split at `where`; `others` are the columns
        a part can start as, by id."""
        self.about.setText(
            f'Splits "{head}" in two, each with chances of its own. The game measures in steps of'
            f" {STEP}; {where[0]} to {where[-1]} can be set here."
        )
        self.distance.setRange(where[0], where[-1])
        self.distance.setValue(where[min(len(where) // 2, 5)])
        self.part.setCurrentIndex(0)
        kit.refill(self.like, [("", "this column"), *others], "")
        self.refuse("")
        self.distance.setFocus()
        self.distance.selectAll()

    def refuse(self, why: str) -> None:
        self.why.setText(why)
        self.why.setVisible(bool(why))

    def _round(self, value: int) -> None:
        self.distance.setValue(round(value / STEP) * STEP)

    def _save(self) -> None:
        when = f"{self.part.currentData()} {self.distance.value() // STEP}"
        self.saved.emit(when, self.like.currentData())
