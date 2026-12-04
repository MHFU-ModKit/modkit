# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a sequence is made of on screen: the chips of its steps (Moves), the clip picker that
ranks what fits after a step (Moves), and the bar of its steps above the transport (Timeline)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from mhfu_port import continuity
from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QHelpEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from mhfu_studio.monster.sequences import ORDER_BY, PickRow, Step
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

BAR_HEIGHT = 20.0
#: the least width of a step on the bar, and the gap between two
MIN_STEP, GAP = 14.0, 2.0
PAIR_TIP = "rides the base monster's pair: its place in the sequence is edited in Actions"
PICKER_ROWS = 8


def frames_text(frames: int | None) -> str:
    return "" if frames is None else f"{frames}f"


def step_tip(step: Step) -> str:
    lines = [step.name, f"plays {step.clip}" if step.clip else "plays no clip", step.label]
    return "\n".join([x for x in lines if x] + ([] if step.own else [PAIR_TIP]))


class StepChips(QScrollArea):
    """One chip per step, clip name and frames; the picked one lit. A click picks a step."""

    picked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._key: object = None
        self.chips: kit.Segmented | None = None

    def show_steps(self, steps: Sequence[Step], picked: str | None) -> None:
        key = tuple(steps)
        if not steps:
            return
        if key != self._key:
            self._key = key
            self.chips = kit.Segmented(
                [
                    (
                        step.name,
                        " ".join(filter(None, [step.clip or step.name, frames_text(step.frames)])),
                    )
                    for step in steps
                ],
                tip="The steps of this sequence, in the order they play: click one to pick it",
                on=self.picked.emit,
                tips={step.name: step_tip(step) for step in steps},
                name="chips",
            )
            self.setWidget(self.chips)
            self.setFixedHeight(
                self.chips.sizeHint().height() + self.horizontalScrollBar().sizeHint().height() + 4
            )
        if self.chips is not None and picked is not None:
            self.chips.set(picked)


class ClipPicker(QWidget):
    """The manifest's clips as the next step, best fit first: a row picked is `picked(name)`."""

    picked = Signal(str)
    cancelled = Signal()
    COLUMNS = ("Clip", "Shows", "Frames", "Fit", "Used in")

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace = workspace
        self.after: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.title = kit.label(role="caps", wrap=False)
        self.order = kit.Segmented(
            list(ORDER_BY),
            tip="Fits after: the clips whose first pose continues where the clip before ends,"
            " best first. Neighbours: the clips numbered next to it in the original.",
            on=lambda value: studio.act(
                "order clips", lambda: setattr(workspace, "pick_by", value)
            )(),
            current=workspace.pick_by,
            name="fit_order",
        )
        self.cancel = kit.button(
            "Cancel",
            tip="Closes the list without changing the sequence",
            on=self.cancelled.emit,
            icon="ph.x",
            name="cancel",
        )
        self.note = kit.label(role="muted")
        self.table = kit.Table(
            list(self.COLUMNS),
            tip="Click a clip to use it. Fit is the mean angle between the two poses where the"
            " clips meet: the lower, the smoother the join. Used in names the moves playing it.",
            name="clips_table",
        )
        self.table.picked.connect(lambda name: self.picked.emit(str(name)))
        for widget in (
            kit.row(self.title, self.order, self.cancel, stretch=True),
            self.note,
            self.table,
        ):
            lay.addWidget(widget)

    def show_after(self, after: str | None, title: str) -> None:
        """Ranks the clips as a step after clip `after` (None: unranked)."""
        self.after = after
        self.title.setText(title)
        self.refresh()

    def refresh(self) -> None:
        rows = self.workspace.pick_rows(self.after)
        kit.put(self.order, self.workspace.pick_by)
        rated = any(row.fit is not None for row in rows)
        self.note.setText(
            "" if rated else self.workspace.ends_note or "No clip before this one to rank by"
        )
        self.note.setVisible(not rated)
        self.table.set_rows(
            [self._cells(row) for row in rows],
            [row.name for row in rows],
            tips=[f"{row.name}\n{row.label}".strip() for row in rows],
        )
        self.table.fit(PICKER_ROWS)

    @staticmethod
    def _cells(row: PickRow) -> tuple[str, ...]:
        fit = "·" if row.fit is None else f"{row.fit:.0f}° {continuity.word(row.fit)}"
        return row.name, row.label, frames_text(row.frames), fit, ", ".join(row.used)


class SequenceBar(QWidget):
    """The picked move's sequence as one bar, each step as long as its clip; the picked step lit.
    A click picks a step."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        self.steps: list[Step] = []
        self.picked: str | None = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(int(BAR_HEIGHT))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(
            "The steps of the picked move's sequence, as long as their clips: click one"
        )

    def show_steps(self, steps: list[Step], picked: str | None) -> None:
        if (steps, picked) != (self.steps, self.picked):
            self.steps, self.picked = list(steps), picked
            self.update()

    def segments(self) -> list[tuple[Step, float, float]]:
        """Each step with its left and right edge on the bar."""
        weights = [float(step.frames or 1) for step in self.steps]
        room = max(self.width() - GAP * (len(weights) - 1), 1.0)
        out, x = [], 0.0
        for step, weight in zip(self.steps, weights, strict=True):
            span = max(room * weight / sum(weights), MIN_STEP)
            out.append((step, x, x + span))
            x += span + GAP
        return out

    def step_at(self, x: float) -> Step | None:
        return next((step for step, left, right in self.segments() if left <= x <= right), None)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for step, left, right in self.segments():
            lit = step.name == self.picked
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color(Ink.HOT) if lit else theme.color(theme.current().view))
            painter.drawRoundedRect(QRectF(left, 0, right - left, BAR_HEIGHT), 3, 3)
            painter.setPen(theme.color(theme.current().view) if lit else theme.color(Ink.TEXT))
            text = painter.fontMetrics().elidedText(
                step.name, Qt.TextElideMode.ElideRight, int(right - left - 8)
            )
            painter.drawText(
                QRectF(left + 4, 0, right - left - 8, BAR_HEIGHT),
                Qt.AlignmentFlag.AlignVCenter,
                text,
            )
        painter.end()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            step = self.step_at(event.x())
            if step is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), step_tip(step), self)
            return True
        return super().event(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        step = self.step_at(event.position().x())
        if event.button() == Qt.MouseButton.LeftButton and step is not None:
            self.studio.act("pick step", lambda: self.workspace.select_move(step.name))()
