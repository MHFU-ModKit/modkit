# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Areas panel: every map and its areas in walking order; a click loads an area alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mhfu.stage import STAGE_NAMES, stage_id, stage_title
from mhfu_map_edit.atlas import MapRow, Section
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit, theme

from .common import Gate, fit

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio
    from mhfu_studio.ui.theme import Theme

    from ..workspace import MapWorkspace

DATA = Qt.ItemDataRole.UserRole
TREE_TIP = (
    "The game's maps and the areas the player walks through in each, entry area first. Click"
    " an area to load it; the loaded one is bold, with a pin."
)


def row_text(row: MapRow) -> str:
    return f"{row.name}  ({len(row.sections)} area{'' if len(row.sections) == 1 else 's'})"


def section_text(section: Section) -> tuple[str, str]:
    """The area's name and, small beside it, its id."""
    return STAGE_NAMES.get(section.stage, "Area"), stage_id(section.stage)


def section_tip(section: Section, row: str) -> str:
    if not section.present:
        return f"{stage_id(section.stage)} is an empty stub the game never loads"
    where = "the entry area" if section.is_entry else f"area {section.slot}"
    return (
        f"{stage_title(section.stage)}: {where} of {row}, {section.size:,} bytes. Click to load it."
    )


class BrowserPanel(kit.Panel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(scroll=False)
        self.workspace, self.studio = workspace, studio
        self.error = kit.Alert(level="error")
        self.tree = QTreeWidget()
        self.tree.setToolTip(TREE_TIP)
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        head = self.tree.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemActivated.connect(self._clicked)
        self.here = kit.Section(
            "This area", tip="Where its exits lead and where the player arrives from"
        )
        self.title = kit.label(role="title")
        self.exits = kit.Items(
            tip="Where each exit of this area leads. Click one to load that area, the way the"
            " player would walk through it.",
        )
        self.exits.picked.connect(self._exit)
        self.arrivals = kit.label(role="muted")
        for widget in (self.title, self.exits, self.arrivals):
            self.here.body.addWidget(widget)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.error)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.here)
        self.gate = Gate(page, "")
        self.body.addWidget(self.gate)
        self._items: dict[tuple[int, int], QTreeWidgetItem] = {}
        self._shown: tuple[int, int] | None = None
        self._arrived: dict[int, str] = {}
        self._theme: Theme | None = None

    def _build(self) -> None:
        atlas = self.workspace.atlas
        if atlas is None or self._items:
            return
        for row in atlas.live_rows():
            top = QTreeWidgetItem([row_text(row)])
            top.setToolTip(0, f"{row.name}: click to show or hide its areas")
            for section in row.sections:
                item = QTreeWidgetItem(list(section_text(section)))
                tip = section_tip(section, row.name)
                for col in (0, 1):
                    item.setToolTip(col, tip)
                if section.present:
                    item.setData(0, DATA, (row.index, section.stage))
                else:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                top.addChild(item)
                self._items[(row.index, section.stage)] = item
            self.tree.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)

    def _clicked(self, item: QTreeWidgetItem) -> None:
        got = item.data(0, DATA)
        if got is None:
            item.setExpanded(not item.isExpanded())
            return
        row, stage = got
        self.studio.act(
            f"load {stage_id(stage)}", lambda: self.workspace.load_stage(stage, row=row)
        )()

    def _exit(self, stage: object) -> None:
        if isinstance(stage, int):
            self.studio.act(f"load {stage_id(stage)}", lambda: self.workspace.load_stage(stage))()

    def sync(self) -> None:
        workspace = self.workspace
        if not self.gate.check(workspace, section=False):
            return
        self._build()
        self.error.setText(plain(workspace.load_error))
        self.error.setVisible(bool(workspace.load_error))
        scene = workspace.scene
        now = (
            (workspace.row, scene.stage)
            if scene is not None and workspace.row is not None
            else None
        )
        if now != self._shown or theme.current() is not self._theme:
            self._mark(now)
        self.here.setVisible(scene is not None)
        if scene is None:
            return
        self.title.setText(stage_title(scene.stage))
        self.exits.setVisible(bool(scene.exits))
        rebuilt = self.exits.set_items(
            [
                kit.Item(
                    f"Exit {stage_exit.index} \u2192 {stage_title(stage_exit.exit.target)}",
                    stage_exit.exit.target,
                    f"Walking into exit {stage_exit.index} takes the player there. Click to load "
                    "it.",
                )
                for stage_exit in scene.exits
            ]
        )
        if rebuilt:
            fit(self.exits)
        self.arrivals.setText(self._arrivals(scene.stage))

    def _mark(self, now: tuple[int, int] | None) -> None:
        """The loaded area bold with a pin, and in view; the last one plain again."""
        if theme.current() is not self._theme:
            self._theme = theme.current()
            muted = theme.level("info")  # the muted text colour
            for item in self._items.values():
                item.setForeground(1, muted)
        pin = theme.icon("ph.map-pin-fill", accent=True)
        for key in (self._shown, now):
            tree_item = self._items.get(key) if key is not None else None
            if tree_item is not None:
                font = tree_item.font(0)
                font.setBold(key == now)
                tree_item.setFont(0, font)
                tree_item.setIcon(0, pin if key == now else QIcon())
        self._shown = now
        tree_item = self._items.get(now) if now is not None else None
        top = tree_item.parent() if tree_item is not None else None
        if tree_item is not None and top is not None:
            top.setExpanded(True)
            # after the layout settles: a dock just shown has no height yet
            QTimer.singleShot(0, self.tree, lambda: self.tree.scrollToItem(tree_item))

    def _arrivals(self, stage: int) -> str:
        """Where the player arrives from, read once per stage."""
        if stage not in self._arrived and self.workspace.atlas is not None:
            names = [
                stage_title(stage)
                for stage in sorted({stage for stage, _ in self.workspace.atlas.arrivals(stage)})
            ]
            self._arrived[stage] = (
                f"The player arrives here from {', '.join(names)}."
                if names
                else "No other area of its map leads here."
            )
        if self.workspace.scene is not None and not self.workspace.scene.exits:
            return "It has no exits. " + self._arrived.get(stage, "")
        return self._arrived.get(stage, "")
