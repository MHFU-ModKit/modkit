# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's first page: the script's program as combat sheets, whose chances are typed.

The sheets on the left; the one picked as a table, its rows combos and its columns where the
hunter is, and under it the row picked. What a sheet says comes from `combat_text`, what can be set
in it from `combat_edit`; a change is a gesture of `brain_edit`, and the table shows what the script
made of it is read as."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple

from mhfu.findings import Level
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import combat_edit, combat_model, combat_text, combat_words, draw, ir
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QHeaderView,
    QPlainTextEdit,
    QSplitter,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster import brain_edit, species
from mhfu_studio.monster.panels.move_preview import MovePopup, on_screen
from mhfu_studio.monster.panels.share_table import ShareCell, ShareTable, percent_of
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.brain_game import Counted
    from mhfu_studio.monster.document import PortDocument
    from mhfu_studio.monster.workspace import CombatSheets, MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

LIST_WIDTH = 240
KEY = Qt.ItemDataRole.UserRole
SHOW_TIP = "Opens the Script page at the first line of what is picked"
PORT_ONLY = "This is the port's own brain: the Script page shows the base monster's"
HINT = (
    "Type a percentage; the cells you did not set share the rest as the game had them. + and - are"
    " one step of 32, Delete gives the cell back to the game"
)
SECOND_WAY = "on this way the draw was used before, so its odds follow the first way's"
CLOSED = "open this monster itself to change it"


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


def _branches_of(row: combat_model.Row) -> frozenset[str]:
    return frozenset(one.node for cell in row.cells.values() for one in cell.weights)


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
        #: the port whose own brain was asked for, and whether that is what shows
        self._wanted: PortDocument | None = None
        self._port = False
        #: whose sheets show and how they can be changed, and those with their words
        self._shown: tuple[int, str, bool, str] | None = None
        self._sheets: CombatSheets | None = None
        self._words: cat.Words = cat.NO_WORDS
        #: the sheet picked by id, or a group's special cases by its title; the row by id
        self._sheet: str | None = None
        self._line: object = None
        #: the branches of that row, which find it again once it has another id
        self._branch_ids: frozenset[str] = frozenset()
        self._table: combat_text.SheetTable | None = None
        self._model: combat_model.Sheet | None = None
        #: why each of its columns cannot be set, and why none of this script can
        self._locks: list[str] = []
        self._closed = ""
        self._cases: list[combat_model.Special] = []
        self._picked: _Picked | None = None
        #: how often each branch was drawn, when a count is of these sheets
        self._counts: Counted | None = None
        self._build()

    @property
    def port(self) -> bool:
        """The port's own brain is what shows."""
        return self._port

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
        self.misfits = kit.Alert("", "warning")
        self.drop_misfits = kit.button(
            "Remove",
            tip="Takes away what was set but fits no more; the rest stays",
            on=lambda: self._edit(brain_edit.drop_misfits()),
            name="drop_misfits",
        )
        self.misfit_bar = kit.row(self.misfits, self.drop_misfits, grow=self.misfits)

        self.sheets = kit.named(QTreeWidget(), "sheets")
        self.sheets.setToolTip(
            "The places where the script decides, by what starts them; fights first"
        )
        self.sheets.setHeaderHidden(True)
        self.sheets.setColumnCount(2)
        self.sheets.header().setStretchLastSection(False)
        self.sheets.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.sheets.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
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
        self.table = ShareTable(
            name="combos",
            tip="What the monster does (rows) by where the hunter is (columns), with the chance."
            " Pick a row for its detail; double-click its name to see it in the script",
        )
        self.table.itemSelectionChanged.connect(self._row_picked)
        self.table.currentCellChanged.connect(lambda *_: self._say_cell())
        self.table.itemDoubleClicked.connect(self._double)
        self.table.typed.connect(self._typed)
        self.table.stepped.connect(self._stepped)
        self.table.told.connect(self._tell)
        self.cell = kit.Elided("", None)
        self.cell.setToolTip("The cell picked: its draws of 32, and why it cannot be set")
        self.undo_table = kit.button(
            "Table back to the game's",
            tip="Takes away everything set in this table",
            on=self._undo_table,
            name="undo_table",
        )
        self.undo_all = kit.button(
            "All tables back",
            tip="Takes away everything set in every table of this monster",
            on=lambda: self._edit(brain_edit.drop_shares()),
            name="undo_all",
        )
        self.editing = kit.row(self.cell, self.undo_table, self.undo_all, grow=self.cell)
        self.hint = kit.label(HINT, role="muted")
        self.notes = kit.label("", role="muted", selectable=True)
        top = QWidget()
        lay = QVBoxLayout(top)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        for widget in (self.about, self.title, self.coming):
            lay.addWidget(widget)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.editing)
        lay.addWidget(self.hint)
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
        lay.addWidget(self.misfit_bar)
        lay.addWidget(self.pages, 1)
        self.bar.hide()
        self.failed.hide()
        self.misfit_bar.hide()
        self.detail.hide()

    # ---- what is shown ----------------------------------------------------------------- #

    def refresh(self, row: int, header: str) -> bool:
        """Shows the sheets of species row `row` as `header` runs them; True while something is
        still on its way."""
        if (row, header) != (self._row, self._header):
            if row != self._row:
                self._wanted, self._sheet = None, None
            self._row, self._header = row, header
        workspace = self.workspace
        own = workspace.splices(row)
        if own and self.stale():
            workspace.splice_port()
        spliced = workspace.port_brain() if own else None
        splicing = own and workspace.splicing()
        wanted = self._wants() and own and (splicing or spliced is not None)
        self._wanted = workspace.doc if wanted else None
        errors = () if spliced is None else spliced.errors
        self._port = wanted and workspace.port_shown() is not None and not errors
        self._closed = "" if self._port or workspace.brain_editable(row) else CLOSED
        self._say_whose(row, own, splicing)
        self.failed.setText("\n".join(errors))
        self.failed.setVisible(wanted and bool(errors))
        misfits = workspace.table_misfits(row, port=self._port)
        self.misfits.setText("\n".join(("This no longer fits and is not sent:", *misfits)))
        self.misfit_bar.setVisible(bool(misfits))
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
        counts = workspace.table_counts(row, port=self._port)
        counted = counts is not self._counts
        reading = splicing or workspace.brain_combat_pending()
        shown = (row, header, self._port, self._closed)
        new = sheets is not self._sheets or words is not self._words
        # what was typed stays until the script it makes is read, and nothing moves below the keys
        waits = reading or self.table.typing() or (not self._port and workspace.brain_pending(row))
        if shown != self._shown or (new and not waits):
            self._shown, self._sheets, self._words, self._counts = shown, sheets, words, counts
            self._list()
            new = counted = False
        elif counted and not waits:
            self._counts = counts
            self._fill(max(self.coming.currentIndex(), 0))
            counted = False
        self.pages.show_page(True)
        return reading or new or counted

    def _wants(self) -> bool:
        """The port's brain was asked for, of the manifest that is open."""
        return self._wanted is not None and self._wanted is self.workspace.doc

    def stale(self) -> bool:
        """What was made of the port's brain is of a manifest that changed since."""
        workspace = self.workspace
        return self._wants() and not workspace.splicing() and workspace.port_brain() is None

    def _say_whose(self, row: int, own: bool, splicing: bool) -> None:
        """With a port open: whose brain shows, and the way to the other one."""
        base = self.workspace.doc is not None and row == self.workspace.host_species
        self.bar.setVisible(base)
        if not base:
            return
        name = species.short(row)
        if self._port:
            said = "This is the port's brain"
        else:
            said = f"This is the {name}'s own brain"
        self.whose.setText(f"{said}; splicing the port's\u2026" if splicing else said)
        self.switch.setVisible(own)
        self.switch.setEnabled(not splicing)
        self.switch.setText(f"Show the {name}'s own" if self._port else "Show the port's")

    def _toggle(self) -> None:
        self._wanted = None if self._port else self.workspace.doc
        if self._wants():
            self.studio.act("splice the port's brain", self.workspace.splice_port)()
        self.asked.emit()

    def _forget(self) -> None:
        self._sheets = self._shown = None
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
                if count := self._typed_cells(sheet):
                    child.setText(1, str(count))
                    child.setForeground(1, theme.accent())
                    child.setToolTip(1, "How many of its cells you set")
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
        self._model = sheet
        self._tools()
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
        changes = self._sheets.changes
        self._table = combat_text.sheet_table(sheet, common, names, words, changes)
        self._cases = []
        self._locks = combat_edit.locks(ir.Index(self._sheets.program), sheet)
        parts = self._table.parts
        kit.refill(
            self.coming,
            [(str(index), part.coming_from) for index, part in enumerate(parts)],
            "0",
        )
        self.coming.setVisible(len(parts) > 1)
        notes = [*self._table.notes, *self._elsewhere(sheet, names)]
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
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
            [[self._stand(row, at, index) for at, _ in enumerate(row.cells)] for row in rows],
            [
                [column for column, cell in enumerate(row.cells, 1) if cell.kind != "share"]
                for row in rows
            ],
            [_branches_of(row.row) for row in rows],
        )

    def _put(
        self,
        rows: list[list[str]],
        ids: list[str],
        cells: Sequence[Sequence[ShareCell]] = (),
        muted: Sequence[Sequence[int]] | None = None,
        branches: Sequence[frozenset[str]] = (),
    ) -> None:
        column = max(self.table.currentColumn(), 0)
        self.table.blockSignals(True)
        self.table.closed = self._closed
        self.table.set_rows(rows, ids, muted=muted)
        self.table.set_cells(cells)
        self.table.clearSelection()
        same = [at for at, nodes in enumerate(branches) if nodes & self._branch_ids]
        at = ids.index(str(self._line)) if self._line in ids else next(iter(same), -1)
        self.table.setCurrentCell(at, column if at >= 0 else -1)
        self.table.blockSignals(False)
        self._row_picked()
        self._say_cell()

    # ---- what is set in it --------------------------------------------------------------- #

    def _shares(self, sheet: combat_model.Sheet) -> list[combat_edit.Share]:
        """The branches of the columns of `sheet` that were changed."""
        assert self._sheets is not None
        changes = self._sheets.changes
        return [share for column in sheet.columns for share in changes.get(column.pick, ())]

    def _typed_cells(self, sheet: combat_model.Sheet) -> int:
        """How many cells of `sheet` are set."""
        typed = {share.arm for share in self._shares(sheet) if share.typed}
        cells = [cell for row in sheet.rows for cell in row.cells.values()]
        return sum(any(one.node in typed for one in cell.weights) for cell in cells)

    def _elsewhere(self, sheet: combat_model.Sheet, names: Mapping[str, str]) -> list[str]:
        """Where else what is set in `sheet` counts."""
        assert self._sheets is not None
        program, notes = self._sheets.program, []
        picks = {column.pick for column in sheet.columns if column.pick}
        maps = combat_edit.on_other_maps(program, sheet.id)
        if maps:
            count = len(maps)
            notes.append(f"the same table runs on {count} more kinds of map: a change counts there")
        nodes = {node.id: node.origin for node in program.nodes()} if self._port else {}
        origins = {nodes[pick] for pick in picks if nodes.get(pick)}
        told = picks.union(*({found.get(pick, pick) for pick in picks} for found in maps))
        # the splice may paste a choice of the donor more than once, and a cell goes by the donor's
        twins = {one for one, origin in nodes.items() if origin in origins} - told
        if twins:
            sheets = [one for group in self._sheets.groups for one in group.sheets]
            where = [
                names[one.id] for one in sheets if twins & {column.pick for column in one.columns}
            ]
            said = f" ({'; '.join(where)})" if where else ""
            notes.append(f"the donor's choices here stand in other tables too{said}")
        return notes

    def _undo_table(self) -> None:
        if self._model is not None:
            picks = [column.pick for column in self._model.columns if column.pick]
            self._edit(brain_edit.drop_shares(self._model.id, picks))

    def _tools(self) -> None:
        """The line and the buttons under the table, for a table that takes changes."""
        takes = self._model is not None and not self._closed
        self.editing.setVisible(self._model is not None)
        self.hint.setVisible(takes)
        self.undo_table.setVisible(takes)
        self.undo_all.setVisible(takes)
        self.undo_table.setEnabled(self._model is not None and bool(self._shares(self._model)))
        self.undo_all.setEnabled(self._sheets is not None and bool(self._sheets.changes))

    def _stand(self, row: combat_text.SheetRow, at: int, part: int) -> ShareCell:
        """How the cell of `row` in column `at` stands, in part `part` of the table."""
        assert self._sheets is not None and self._model is not None
        cell, held = row.cells[at], row.row.cells.get(at)
        shares = self._sheets.changes.get(self._model.columns[at].pick, ())
        nodes = [] if held is None else [one.node for one in held.weights]
        mine = [share for share in shares if share.arm in nodes]
        added = bool(mine) and all(share.key != share.arm for share in mine)
        was = f"was {cell.was}" if cell.was else ""
        taken = sum(share.now for share in shares if share.typed and share not in mine)
        return ShareCell(
            "set" if cell.typed else "moved" if cell.was else "own",
            "new here" if added else was,
            SECOND_WAY if part else self._locks[at],
            draw.DRAW - taken,
            self._drawn(self._model.columns[at].pick, nodes),
        )

    def _drawn(self, pick: str, arms: Sequence[str]) -> str:
        """How often the count saw one of `arms` drawn, of the draws of its column."""
        counts = self._counts
        if counts is None or not arms or any(arm not in counts.taken for arm in arms):
            return ""
        return f"{sum(counts.taken[arm] for arm in arms)} of {counts.nodes.get(pick, 0)}"

    def _say_cell(self) -> None:
        """The cell picked, in draws, and why it cannot be set."""
        row, column = self.table.currentRow(), self.table.currentColumn()
        stand = self.table.cell(row, column)
        parts = []
        if stand is not None and self._table is not None:
            part = self._table.parts[max(self.coming.currentIndex(), 0)]
            held = part.rows[row].row.cells.get(column - 1)
            steps = 0 if held is None else held.share * draw.DRAW
            said = f"{self._table.heads[column - 1]}: {percent_of(round(steps))}%"
            parts.append(f"{said}, {round(steps)} of {draw.DRAW} draws")
            if stand.state == "set":
                parts.append("set by you")
            if why := self._closed or stand.why:
                parts.append(f"cannot be set: {why}")
        self._tell("; ".join(parts), None)

    def _tell(self, text: str, level: Level | None = "warning") -> None:
        self.cell.setText(text)
        self.cell.set_level(level)

    def _branches(self, row: int, column: int) -> tuple[str, str, list[str], str] | None:
        """The table, the column, the branches and the words for the column of a cell. One that
        has no branch there takes a copy of the first that plays it in another column."""
        if self._table is None or self._model is None:
            return None
        cells = self._table.parts[0].rows[row].row.cells
        held = cells.get(column - 1)
        every = [one.node for at in sorted(cells) for one in cells[at].weights]
        arms = every[:1] if held is None else [one.node for one in held.weights]
        said = f"{self.title.text()} > {self._table.heads[column - 1]}"
        return self._model.id, self._model.columns[column - 1].pick, arms, said

    def _typed(self, row: int, column: int, share: int | None) -> None:
        if (found := self._branches(row, column)) is not None:
            table, pick, arms, said = found
            self._edit(brain_edit.set_share(table, pick, arms, share, said))

    def _stepped(self, row: int, column: int, more: int) -> None:
        if (found := self._branches(row, column)) is not None:
            table, pick, arms, said = found
            self._edit(brain_edit.step_share(table, pick, arms, more, said))

    def _edit(self, gesture: brain_edit.Shares) -> None:
        """One undo step; a refusal says why under the table and puts back what it shows."""
        species_row, port = self._row, self._port
        if species_row is None:
            return
        done: list[bool] = []
        self.studio.act(
            gesture.label,
            lambda: done.append(self.workspace.edit_tables(gesture, species_row, port=port)),
        )()
        if done == [True]:
            self.asked.emit()
            return
        self._fill(max(self.coming.currentIndex(), 0))
        self._tell(self.workspace.message)

    def _double(self, item: QTableWidgetItem) -> None:
        if not item.flags() & Qt.ItemFlag.ItemIsEditable:
            self._show()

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
        self._line, self._branch_ids = data, frozenset()
        if self._table is None:
            case = self._cases[index]
            node = case.steps[0].node if case.steps else case.id
            combo = combat_model.Combo(case.steps)
            return _Picked(combo, case.ways, (), node, case.routine)
        part = self._table.parts[max(self.coming.currentIndex(), 0)]
        row = next(one.row for one in part.rows if one.row.id == data)
        self._branch_ids = _branches_of(row)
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
