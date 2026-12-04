# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The next-steps line over the view: the workspace's `next_steps`, each ticked once done."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from mhfu_studio.shell import settings
from mhfu_studio.shell.workspace import Step
from mhfu_studio.ui import about, kit

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio
    from mhfu_studio.shell.workspace import Workspace

TICK = "\u2713"
HIDE_TIP = "Hides these steps for this workspace; View > Next steps brings them back"


def hidden(workspace: Workspace) -> bool:
    return settings.store.get(f"steps/{workspace.name}") == "hidden"


def hide(workspace: Workspace, hidden_now: bool = True) -> None:
    settings.store.put(f"steps/{workspace.name}", "hidden" if hidden_now else None)


def text(number: int, step: Step) -> str:
    """`2 Move it (W)`, a done one ticked."""
    key = f" ({about.native(step.key)})" if step.key and not step.done else ""
    return f"{TICK if step.done else number} {step.text}{key}"


class Steps(QWidget):
    """Shown while the view shows a document and its workspace has steps, unless hidden."""

    def __init__(self, studio: Studio) -> None:
        super().__init__()
        self.setObjectName("steps")
        self.studio = studio
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(8, 0, 4, 4)
        self.lay.setSpacing(10)
        self.lay.addWidget(kit.label("Next steps", role="caps", wrap=False))
        self.row = QWidget()
        self.row.setMinimumWidth(1)  # a narrow view clips the line, not the panels beside it
        self.items = QHBoxLayout(self.row)
        self.items.setContentsMargins(0, 0, 0, 0)
        self.items.setSpacing(14)
        self.lay.addWidget(self.row)
        self.lay.addStretch(1)
        self.close_button = kit.icon_button("ph.x", tip=HIDE_TIP, on=self._hide, name="hide_steps")
        self.lay.addWidget(self.close_button)
        self._shown: tuple[Step, ...] | None = None
        self.labels: list[QLabel] = []

    def _hide(self) -> None:
        self.studio.act("hide next steps", lambda: hide(self.studio.active))()

    def steps(self, on_start: bool) -> tuple[Step, ...]:
        workspace = self.studio.active
        return () if on_start or hidden(workspace) else tuple(workspace.next_steps())

    def sync(self, on_start: bool) -> None:
        steps = self.steps(on_start)
        self.setVisible(bool(steps))
        if steps == self._shown:
            return
        self._shown = steps
        while (item := self.items.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        nxt = next((index for index, step in enumerate(steps) if not step.done), None)
        self.labels = []
        for index, step in enumerate(steps):
            role: kit.LabelRole = "muted" if step.done else "next" if index == nxt else "body"
            label = kit.label(text(index + 1, step), role=role, wrap=False)
            label.setToolTip(
                f"Done: {step.text}" if step.done else "Next" if index == nxt else "Later"
            )
            self.items.addWidget(label)
            label.show()  # now, not a loop turn later: `_fit` measures it
            self.labels.append(label)
        self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """Done steps shrink to their tick, the first first, until the line fits."""
        shown = self._shown or ()
        for index, (label, step) in enumerate(zip(self.labels, shown, strict=True)):
            label.setText(text(index + 1, step))
        for label, step in zip(self.labels, shown, strict=True):
            if self.sizeHint().width() <= self.width():
                break
            if step.done:
                label.setText(TICK)
