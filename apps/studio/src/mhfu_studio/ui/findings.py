# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The shell's Findings dock: what the checks found in the active workspace's document. A line
says where and what; its colour is the level, its tooltip the level, the code and what to do.

A click reveals the finding's target, and the panel holding its `focus` control lands on it
(`take`): the dock comes forward, scrolls to the control and gives it the keyboard."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol

from mhfu.findings import LEVELS, Finding
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

PLURAL = {"error": "errors", "warning": "warnings", "info": "info"}
OPEN_HINT = (
    "Findings are what the checks spot in a document: a missing file, a clash, a value out of"
    " range. Open a map document or a port manifest to see its findings here."
)


def line(finding: Finding) -> str:
    return plain(f"{finding.where}: {finding.message}" if finding.where else finding.message)


#: points kept clear above and below a control scrolled to
MARGIN = 24


class Landing(Protocol):
    #: the control a revealed finding names, until its panel lands on it
    landing: str


def tip(finding: Finding) -> str:
    head = f"{finding.level}: {finding.code}"
    if finding.focus:
        return f"{head}\nClick to go to what fixes it"
    show = "\nClick to show it" if finding.target is not None else ""
    return f"{head}\n{finding.fix}{show}" if finding.fix else head + show


def take(landing: Landing, controls: Mapping[str, QWidget]) -> None:
    """Lands on the control `landing.landing` names when it is one of `controls`, once."""
    widget = controls.get(landing.landing)
    if widget is not None:
        landing.landing = ""
        land(widget)


def land(widget: QWidget) -> None:
    """Opens a `kit.More` around `widget`, then scrolls its panel to it and gives it the keyboard,
    once the layout the panel's sync changed has settled."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, kit.More):
            parent.set_open(True)
        parent = parent.parentWidget()
    QTimer.singleShot(0, widget, lambda: _land(widget))


def _land(widget: QWidget) -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
    section, parent = None, widget.parentWidget()
    while parent is not None and not isinstance(parent, QScrollArea):
        if section is None and isinstance(parent, kit.Section | kit.More):
            section = parent
        parent = parent.parentWidget()
    inner = None if parent is None else parent.widget()
    if parent is not None and inner is not None:
        if section is not None:  # its title at the top, then as little more as `widget` needs
            parent.verticalScrollBar().setValue(section.mapTo(inner, QPoint(0, 0)).y())
        parent.ensureWidgetVisible(widget, 0, MARGIN)
    if isinstance(widget, QAbstractItemView) and widget.currentIndex().isValid():
        widget.scrollTo(widget.currentIndex())
    keys = [widget, *(child for child in widget.findChildren(QWidget) if child.isVisibleTo(widget))]
    got = next((child for child in keys if child.focusPolicy() & Qt.FocusPolicy.TabFocus), None)
    if got is not None:
        got.setFocus(Qt.FocusReason.OtherFocusReason)


class FindingsPanel(kit.Panel):
    def __init__(self, studio: Studio, ask_open: Callable[[], object]) -> None:
        super().__init__(scroll=False)
        self.studio = studio
        check = kit.button(
            "Check",
            tip="Runs every check on the document now, without waiting for the next pass",
            on=studio.act("check", studio.findings.stale),
            icon="ph.check-circle",
            name="check",
        )
        self.auto = kit.check(
            "Re-check while editing",
            tip="Checks the document again every few seconds while you edit. Turn it off if a"
            " large document feels slow; Check still runs them on demand.",
            on=self._auto,
            checked=studio.findings.auto,
            name="auto",
        )
        self.pills = {level: kit.pill(level) for level in LEVELS}
        self.list = kit.Items(
            tip="What the checks found. Click one that names a place to jump to it.",
            empty="Nothing to report.",
            name="problems_list",
        )
        self.list.picked.connect(self._reveal)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(kit.row(check, self.auto, *self.pills.values(), stretch=True, spacing=12))
        lay.addWidget(self.list)
        self.empty = kit.Empty(
            "No document open",
            OPEN_HINT,
            (
                "open",
                "Open…",
                "Choose a document; the workspace that reads it comes up with it",
                ask_open,
            ),
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(page)
        self.stack.addWidget(self.empty)
        self.page = page
        self.body.addWidget(self.stack)

    def _auto(self, enabled: bool) -> None:
        self.studio.act(
            "re-check while editing", lambda: setattr(self.studio.findings, "auto", enabled)
        )()

    def _reveal(self, finding: Finding) -> None:
        self.studio.act(
            "show finding", lambda: self.studio.active.reveal(finding.target, finding.focus)
        )()

    def sync(self) -> None:
        doc = self.studio.active.document
        if doc is None:
            self.stack.setCurrentWidget(self.empty)
            return
        self.stack.setCurrentWidget(self.page)
        found = self.studio.findings.get(doc)
        for level, pill in self.pills.items():
            count = sum(finding.level == level for finding in found)
            pill.setText(f"{count} {level if count == 1 else PLURAL[level]}")
            pill.setVisible(count > 0)
        if self.auto.isChecked() != self.studio.findings.auto:
            self.auto.blockSignals(True)
            self.auto.setChecked(self.studio.findings.auto)
            self.auto.blockSignals(False)
        self.list.set_items(
            [
                kit.Item(
                    line(finding),
                    finding if finding.target is not None else None,
                    tip(finding),
                    finding.level,
                )
                for finding in found
            ]
        )
