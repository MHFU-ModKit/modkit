# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's first page: the script's program as combat sheets, read-only.

The sheets on the left; the one picked as a table, its rows combos and its columns where the
hunter is, and under it the row picked. What a sheet says comes from `combat_text`."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, NamedTuple

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import combat_model, combat_text, combat_words, draw
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QPlainTextEdit,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster import species
from mhfu_studio.monster.panels.move_preview import MovePopup, on_screen
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import CombatSheets, MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

LIST_WIDTH = 240
KEY = Qt.ItemDataRole.UserRole
SHOW_TIP = "Opens the Script page at the first line of what is picked"
PORT_ONLY = "This is the port's own brain: the Script page shows the base monster's"


class _Picked(NamedTuple):
    """What the detail is about: its steps, its ways in, per column the weights, its node."""

    combo: combat_model.Combo
    ways: tuple[combat_model.Way, ...]
    weights: tuple[tuple[str, tuple[combat_model.Weight, ...]], ...]
    node: str
    routine: str


def moves_of(steps: combat_model.Steps) -> Iterator[tuple[int, int]]:
    """The move pairs `steps` may play, in the order written."""
    for step in steps:
        match step:
            case combat_model.Move(main, sub):
                yield main, sub
            case combat_model.Call(steps=inner) | combat_model.Loop(steps=inner):
                yield from moves_of(inner)
            case combat_model.Pick(arms):
                for _, inner in arms:
                    yield from moves_of(inner)
            case combat_model.Test(arms):
                for _, inner in arms:
                    yield from moves_of(inner)


class CombatPage(QWidget):
    """The combat sheets of the species the tab shows. `refresh` reads them from the workspace;
    `shown` carries (node, routine) of what "Show in script" was asked for, `asked` says the
    page started work that the tab has to wait for."""

    shown = Signal(str, str)
    asked = Signal()

    def __init__(self, workspace: MonsterWorkspace, studio: Studio, preview: MovePopup) -> None:
        super().__init__()
        kit.named(self, "combat")
        self.workspace, self.studio, self.preview = workspace, studio, preview
        self._row: int | None = None
        self._header: str | None = None
        #: whether the port's own brain was asked for, and is what shows
        self._wanted = False
        self._port = False
        #: the sheets and words shown
        self._sheets: CombatSheets | None = None
        self._words: cat.Words = cat.NO_WORDS
        #: the sheet picked by id, or a group's special cases by its title; the row by id
        self._sheet: str | None = None
        self._line: object = None
        self._table: combat_text.SheetTable | None = None
        self._cases: list[combat_model.Special] = []
        self._picked: _Picked | None = None
        self._build()

    def _build(self) -> None:
        self.whose = kit.label("", role="muted", wrap=False)
        self.switch = kit.button(
            "Show the port's",
            tip="Splices the port's [brain] into the base monster's script and shows that; it"
            " takes from seconds to minutes",
            on=self._toggle,
            name="port_brain",
        )
        self.bar = kit.row(self.whose, self.switch, stretch=True)
        self.failed = kit.Alert("", "error")

        self.sheets = kit.named(QTreeWidget(), "sheets")
        self.sheets.setToolTip(
            "The places where the script decides, by what starts them; fights first"
        )
        self.sheets.setHeaderHidden(True)
        self.sheets.setIndentation(12)
        self.sheets.currentItemChanged.connect(lambda item, _: self._choose(item))

        self.title = kit.label("", role="heading")
        self.about = kit.label("", role="muted")
        self.coming = kit.choice(
            [],
            tip="The ways into this sheet that bring other draws than the rest",
            on=lambda cid: self._fill(int(cid)),
            name="coming_from",
        )
        self.table = kit.Table(
            [""],
            name="combos",
            tip="What the monster does (rows) by where the hunter is (columns), with the chance."
            " Pick a row for its detail; double-click shows it in the script",
            numbers_from=1,
        )
        self.table.itemSelectionChanged.connect(self._row_picked)
        self.table.itemDoubleClicked.connect(lambda _: self._show())
        self.notes = kit.label("", role="muted", selectable=True)
        top = QWidget()
        lay = QVBoxLayout(top)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        for widget in (self.about, self.title, self.coming):
            lay.addWidget(widget)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.notes)

        self.text = kit.named(QPlainTextEdit(), "detail")
        self.text.setReadOnly(True)
        self.text.setFont(theme.mono())
        self.moves = kit.Items(
            name="moves", tip="The moves the row may play: point at one to see it"
        )
        self.moves.setMouseTracking(True)
        self.moves.itemEntered.connect(lambda item: self._play(item.data(KEY)))
        self.moves.picked.connect(self._play)
        self.moves.viewport().installEventFilter(self)
        self.show_button = kit.button("Show in script", tip=SHOW_TIP, on=self._show, name="show")
        side = QWidget()
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(0, 0, 0, 0)
        side_lay.setSpacing(6)
        side_lay.addWidget(self.moves, 1)
        side_lay.addWidget(self.show_button)
        self.detail = QSplitter(Qt.Orientation.Horizontal)
        self.detail.addWidget(self.text)
        self.detail.addWidget(side)
        self.detail.setSizes([600, 250])
        self.detail.setStretchFactor(0, 1)

        right = QSplitter(Qt.Orientation.Vertical)
        right.setChildrenCollapsible(False)
        right.addWidget(top)
        right.addWidget(self.detail)
        right.setSizes([420, 220])
        right.setStretchFactor(0, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.sheets)
        split.addWidget(kit.scroller(right))  # a short window scrolls instead of growing
        split.setSizes([LIST_WIDTH, 800])
        split.setStretchFactor(1, 1)
        self.empty = kit.Empty("", "")
        self.pages = kit.Pages(split, self.empty)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.bar)
        lay.addWidget(self.failed)
        lay.addWidget(self.pages, 1)
        self.bar.hide()
        self.failed.hide()
        self.detail.hide()

    # ---- what is shown ----------------------------------------------------------------- #

    def refresh(self, row: int, header: str) -> bool:
        """Shows the sheets of species row `row` as `header` runs them; True while something is
        still on its way."""
        if (row, header) != (self._row, self._header):
            if row != self._row:
                self._wanted, self._sheet = False, None
            self._row, self._header = row, header
        workspace = self.workspace
        own = workspace.splices(row)
        spliced = workspace.port_brain() if own else None
        splicing = own and workspace.splicing()
        self._wanted = self._wanted and own and (splicing or spliced is not None)
        errors = () if spliced is None else spliced.errors
        self._port = self._wanted and spliced is not None and not errors
        self._say_whose(row, own, splicing)
        self.failed.setText("\n".join(errors))
        self.failed.setVisible(self._wanted and bool(errors))
        sheets = workspace.brain_combat(row, header, port=self._port)
        if sheets is None:
            why = workspace.brain_combat_error(row, header, port=self._port)
            self._forget()
            self.empty.say(
                "No combat sheets" if why else "Reading the combat sheets\u2026",
                why,
            )
            self.pages.show_page(False)
            return splicing or not why
        words = workspace.port_words(row) if self._port else workspace.brain_words(row)
        if sheets is not self._sheets or words is not self._words:
            self._sheets, self._words = sheets, words
            self._list()
        self.pages.show_page(True)
        return splicing or workspace.brain_combat_pending()

    def stale(self) -> bool:
        """The port's sheets shown are of a manifest that changed since."""
        workspace = self.workspace
        return self._port and not workspace.splicing() and workspace.port_brain() is None

    def _say_whose(self, row: int, own: bool, splicing: bool) -> None:
        """With a port open: whose brain shows, and the way to the other one."""
        base = self.workspace.doc is not None and row == self.workspace.host_species
        self.bar.setVisible(base)
        if not base:
            return
        name = species.NAMES.get(row) or species.label(row)
        if self._port:
            said = "This is the port's brain"
        else:
            said = f"This is the {name}'s own brain"
        self.whose.setText(f"{said}; splicing the port's\u2026" if splicing else said)
        self.switch.setVisible(own)
        self.switch.setEnabled(not splicing)
        self.switch.setText(f"Show the {name}'s own" if self._port else "Show the port's")

    def _toggle(self) -> None:
        self._wanted = not self._port
        if self._wanted:
            self.studio.act("splice the port's brain", self.workspace.splice_port)()
        self.asked.emit()

    def _forget(self) -> None:
        self._sheets = None
        self._picked = None
        self.preview.drop()

    def _list(self) -> None:
        """Fills the list of sheets and goes back to the one picked, else the first fight's."""
        assert self._sheets is not None
        keys: dict[str, QTreeWidgetItem] = {}
        self.sheets.blockSignals(True)
        self.sheets.clear()
        for group in self._sheets.groups:
            said = combat_text.heading(group, self._words)
            top = QTreeWidgetItem([group.title])
            top.setFlags(Qt.ItemFlag.ItemIsEnabled)
            top.setToolTip(0, said)
            self.sheets.addTopLevelItem(top)
            _, names = combat_text.titles(group, self._words)
            for sheet, name in zip(group.sheets, names, strict=True):
                keys[sheet.id] = child = QTreeWidgetItem([name])
                child.setData(0, KEY, sheet.id)
                child.setToolTip(0, name)
                top.addChild(child)
            if group.specials:
                key = f"special:{group.title}"
                text = f"{combat_text.SPECIAL_CASES} ({len(group.specials)})"
                keys[key] = child = QTreeWidgetItem([text])
                child.setData(0, KEY, key)
                top.addChild(child)
            top.setExpanded(True)
        item = keys.get(self._sheet or "") or next(iter(keys.values()), None)
        if item is not None:
            self.sheets.setCurrentItem(item)
        self.sheets.blockSignals(False)
        self._choose(item)

    def _choose(self, item: QTreeWidgetItem | None) -> None:
        """Shows the sheet, or the special cases, of a list entry."""
        key = None if item is None else item.data(0, KEY)
        parent = None if item is None else item.parent()
        if self._sheets is None or item is None or parent is None or key is None:
            return
        self._sheet = key
        words = self._words
        found = self._sheets.groups
        group = found[self.sheets.indexOfTopLevelItem(parent)]
        self.about.setText(combat_text.heading(group, words))
        self.title.setText(item.text(0))
        common, _ = combat_text.titles(group, words)
        sheet = next((one for one in group.sheets if one.id == key), None)
        if sheet is None:
            self._table, self._cases = None, group.specials
            self.coming.hide()
            self.notes.hide()
            lines = [combat_text.special_line(case, common, words) for case in self._cases]
            self.table.numbers_from = 3
            self.table.set_headers(["When", "Plays", "Routine"])
            self._put([list(line) for line in lines], [case.id for case in self._cases])
            return
        names = combat_text.sheet_names(found, words)
        self._table = combat_text.sheet_table(sheet, common, names, words)
        self._cases = []
        parts = self._table.parts
        kit.refill(
            self.coming,
            [(str(index), part.coming_from) for index, part in enumerate(parts)],
            "0",
        )
        self.coming.setVisible(len(parts) > 1)
        self.notes.setText("\n".join(self._table.notes))
        self.notes.setVisible(bool(self._table.notes))
        self.table.numbers_from = 1
        self.table.set_headers(["", *self._table.heads])
        self._fill(0)

    def _fill(self, index: int) -> None:
        """The rows of one part of the sheet."""
        if self._table is None:
            return
        rows = self._table.parts[index].rows
        self._put(
            [
                [row.label, *["" if cell.kind == "none" else cell.text for cell in row.cells]]
                for row in rows
            ],
            [row.row.id for row in rows],
            [
                [column for column, cell in enumerate(row.cells, 1) if cell.kind == "zero"]
                for row in rows
            ],
        )

    def _put(
        self, rows: list[list[str]], ids: list[str], muted: list[list[int]] | None = None
    ) -> None:
        self.table.blockSignals(True)
        self.table.set_rows(rows, ids, muted=muted)
        self.table.clearSelection()
        if self._line in ids:
            self.table.selectRow(ids.index(str(self._line)))
        self.table.blockSignals(False)
        self._row_picked()

    # ---- the row picked ----------------------------------------------------------------- #

    def _row_picked(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        self.preview.drop()
        self._picked = None if not selected else self._pick(selected[0].row())
        self.detail.setVisible(self._picked is not None)
        if self._picked is None:
            return
        picked, words = self._picked, self._words
        lines = combat_text.detail(picked.combo, words)
        if picked.weights:
            lines += ["", *[self._weights(head, weights) for head, weights in picked.weights]]
        lines += ["", "Ways in:"]
        for way in picked.ways:
            doubt = "" if way.certain else f" {combat_words.UNCERTAIN}"
            lines.append(f"  {combat_text.way_source(way, words)}{doubt}")
        self.text.setPlainText("\n".join(lines))
        items = []
        for main, sub in dict.fromkeys(moves_of(picked.combo.steps)):
            name = " > ".join(combat_words.move_names(main, sub, words))
            pair = f"move {main}-{sub}"
            text = name if name == pair else f"{name} ({pair})"
            items.append(kit.Item(text, (main, sub), cat.pair_text(main, sub)))
        self.moves.set_items(items)
        self.show_button.setEnabled(not self._port)
        self.show_button.setToolTip(PORT_ONLY if self._port else SHOW_TIP)

    def _pick(self, index: int) -> _Picked | None:
        """What row `index` of the table stands for."""
        assert self._sheets is not None
        cell = self.table.item(index, 0)
        assert cell is not None
        data = cell.data(KEY)
        self._line = data
        if self._table is None:
            case = self._cases[index]
            node = case.steps[0].node if case.steps else case.id
            combo = combat_model.Combo(case.steps)
            return _Picked(combo, case.ways, (), node, case.routine)
        part = self._table.parts[max(self.coming.currentIndex(), 0)]
        row = next(one.row for one in part.rows if one.row.id == data)
        sheet = next(
            one for group in self._sheets.groups for one in group.sheets if one.id == self._sheet
        )
        weights = tuple(
            (self._table.heads[column], cell.weights) for column, cell in sorted(row.cells.items())
        )
        first = next((weight.node for _, found in weights for weight in found if weight.node), "")
        node = first or next((step.node for step in row.combo.steps if step.node), sheet.id)
        return _Picked(row.combo, sheet.ways, weights, node, sheet.routine)

    @staticmethod
    def _weights(head: str, weights: tuple[combat_model.Weight, ...]) -> str:
        return f"{head}: {' + '.join(f'{one.weight}/{draw.DRAW}' for one in weights)}"

    def _show(self) -> None:
        if self._picked is not None and not self._port:
            self.shown.emit(self._picked.node, self._picked.routine)

    def _play(self, pair: tuple[int, int]) -> None:
        if self._row is not None:
            self.preview.ask(self._row, pair, on_screen(self.moves), beside=True)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Leave:
            self.preview.drop()
        return False
