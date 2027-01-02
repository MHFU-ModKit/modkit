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

from mhfu import addresses
from mhfu.findings import Level
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import combat_edit, combat_model, combat_text, combat_words, draw, ir, source
from mhfu_ai_script.refs import asked, bare, inside
from mhfu_port.brain import cells as port_cells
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
from mhfu_studio.monster.panels.combo_editor import ComboEditor, Playable
from mhfu_studio.monster.panels.distance_editor import DistanceEditor, room
from mhfu_studio.monster.panels.move_preview import MovePopup, on_screen
from mhfu_studio.monster.panels.share_table import ShareCell, ShareTable, percent_of
from mhfu_studio.monster.panels.situation_editor import SituationEditor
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
NEW_COMBO = "A combo of your own: save it, then type how often it comes"
TAKES_OVER = "This becomes a combo of your own, with the chances the old one has in this table"
EVERYWHERE = "A combo of your own: a change counts in every table that plays it"


class _Picked(NamedTuple):
    """What the detail is about: its steps, its ways in, per column the weights, its node."""

    combo: combat_model.Combo
    ways: tuple[combat_model.Way, ...]
    weights: tuple[tuple[str, tuple[combat_model.Weight, ...]], ...]
    node: str
    routine: str


class _Edited(NamedTuple):
    """The combo that is being changed: its name when it has one, else what it takes over."""

    was: str = ""
    table: str = ""
    columns: brain_edit.Places = ()
    played: tuple[str, ...] = ()
    """What those branches played when the steps were read, as source text."""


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
        #: the combos of the modder's own, and the one that row is
        self._combos: brain_edit.Combos = {}
        self._name = ""
        self._edited = _Edited()
        self._reworked = ""
        """The situation that the editor changes; empty for a new one."""
        #: the column that is being split
        self._splits = ""
        #: what the calls do that the script's combos make, by their lines
        self._calls: dict[str, combat_model.Combo] = {}
        self._table: combat_text.SheetTable | None = None
        #: the rows shown, with those of their combos that no column here plays
        self._rows: list[combat_text.SheetRow] = []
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
        self.new_combo = kit.button(
            "New combo",
            tip="Makes a combo of your own, for the tables of this monster",
            on=self._start_new,
            name="new_combo",
        )
        self.new_situation = kit.button(
            "New situation",
            tip="Makes a copy of this table for when a test holds, such as enraged or low HP",
            on=self._start_situation,
            name="new_situation",
        )
        self.change_situation = kit.button(
            "Change situation",
            tip="Another name or test for the situation of this table",
            on=self._rework_situation,
            name="change_situation",
        )
        self.drop_situation = kit.button(
            "Remove situation",
            tip="Takes this copy away with what is set in it; the table it is from plays again",
            on=self._remove_situation,
            name="drop_situation",
        )
        self.split_column = kit.button(
            "Split column",
            tip="Makes two parts of the column picked, for a nearer and a farther hunter",
            on=self._start_split,
            name="split_column",
        )
        self.join_column = kit.button(
            "Join parts",
            tip="Makes the column picked one again with the part it was split from",
            on=self._join,
            name="join_column",
        )
        self.about_cell = kit.row(self.cell, self.split_column, self.join_column, grow=self.cell)
        self.editing = kit.row(
            self.new_combo,
            self.new_situation,
            self.change_situation,
            self.drop_situation,
            self.undo_table,
            self.undo_all,
            stretch=True,
        )
        self.hint = kit.label(HINT, role="muted")
        self.notes = kit.label("", role="muted", selectable=True)
        top = QWidget()
        lay = QVBoxLayout(top)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        for widget in (self.about, self.title, self.coming):
            lay.addWidget(widget)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.about_cell)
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
        self.change_combo = kit.button(
            "Edit steps",
            tip="Changes what the combo does; one of the game's becomes your own",
            on=self._start_change,
            name="change_combo",
        )
        side = QWidget()
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(0, 0, 0, 0)
        side_lay.setSpacing(6)
        side_lay.addWidget(self.moves, 1)
        side_lay.addWidget(self.change_combo)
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
        self.editor = ComboEditor()
        self.editor.saved.connect(self._save_combo)
        self.editor.removed.connect(self._remove_combo)
        self.editor.left.connect(self._stop)
        self.editor.moves.itemEntered.connect(lambda item: self._play(item.data(KEY).pair))
        self.editor.moves.viewport().installEventFilter(self)
        right.addWidget(self.editor)
        self.situation = SituationEditor()
        self.situation.saved.connect(self._save_situation)
        self.situation.left.connect(self._stop)
        right.addWidget(self.situation)
        self.distance = DistanceEditor()
        self.distance.saved.connect(self._save_split)
        self.distance.left.connect(self._stop)
        right.addWidget(self.distance)
        right.setSizes([420, 220, 260, 140, 140])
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
        self.editor.hide()
        self.situation.hide()
        self.distance.hide()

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
        combos = workspace.table_combos(row, port=self._port)
        new = sheets is not self._sheets or words is not self._words
        # what was typed stays until the script it makes is read, and nothing moves below the keys
        waits = reading or self.table.typing() or (not self._port and workspace.brain_pending(row))
        if shown != self._shown or (new and not waits):
            if shown != self._shown:
                self._stop()
            self._shown, self._sheets, self._words = shown, sheets, words
            self._counts, self._combos = counts, combos
            self._list()
            new = counted = False
        elif (counted and not waits) or (
            self._port and combos != self._combos and not self.table.typing()
        ):  # a combo takes its chances at once: a splice may be a minute away
            self._counts, self._combos = counts, combos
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
        self._stop()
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
            for sheet, title in zip(group.sheets, names, strict=True):
                name = combat_text.named_label(" / ".join(inside(sheet.id)[0]), title)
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
        # a table of one column has the id of the test around it once that is split
        same = (one for key, one in keys.items() if bare(key) == bare(self._sheet or ""))
        item = keys.get(self._sheet or "") or next(same, None) or next(iter(keys.values()), None)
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
        if key != self._sheet:
            self._stop()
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
            self._rows = []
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
        notes = [*self._stalling(sheet), *self._table.notes, *self._elsewhere(sheet, names)]
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))
        self.table.numbers_from = 1
        self.table.set_headers(["", *self._table.heads])
        self._fill(0)

    def _fill(self, index: int) -> None:
        """The rows of one part of the sheet."""
        if self._table is None:
            return
        rows = self._rows = [*self._table.parts[index].rows, *self._unused(index)]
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

    def _unused(self, index: int) -> Iterator[combat_text.SheetRow]:
        """A row for each combo of the modder's own that no column here plays."""
        assert self._table is not None
        there = {row.name for row in self._table.parts[index].rows}
        for name, steps in self._combos.items():
            if name in there:
                continue
            try:
                combo = combat_text.combo_of(self._entered(steps))
            except ValueError:  # the bar above the table says what is wrong with it
                continue
            label = combat_text.named_label(name, combat_text.headline(combo, self._words))
            cells = (combat_text.SheetCell("-", "none"),) * len(self._table.heads)
            row = combat_model.Row(combo, {}, id=f"combo {name}")
            yield combat_text.SheetRow(label, cells, row, name)

    def _entered(self, steps: Sequence[str]) -> list[str]:
        """The steps of a combo, a port's own moves as the lines that enter them."""
        moves = self.workspace.table_moves(port=self._port)
        return [line for step in steps for line in moves.get(step, (step,))]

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
        same += [at for at, row in enumerate(self._rows) if row.name and row.name == self._name]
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

    def _stalling(self, sheet: combat_model.Sheet) -> list[str]:
        """The columns in which the monster can be left with nothing to play."""
        assert self._row is not None and self._table is not None
        stalls = self.workspace.table_stalls(self._row, port=self._port)
        heads = zip(sheet.columns, self._table.heads, strict=True)
        found = [head for column, head in heads if column.pick in stalls]
        if not found:
            return []
        return [
            f"{', '.join(found)}: every combo here can play nothing, and the monster then stands"
            " still for about two seconds"
        ]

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
        self.about_cell.setVisible(self._model is not None)
        self.editing.setVisible(takes)
        self.hint.setVisible(takes)
        self.new_combo.setVisible(takes)
        self.new_situation.setVisible(takes)
        for button in (self.change_situation, self.drop_situation):
            button.setVisible(takes and bool(self._situations()))
        self.undo_table.setVisible(takes)
        self.undo_all.setVisible(takes)
        self.undo_table.setEnabled(
            self._model is not None
            and (bool(self._shares(self._model)) or any(map(self._split_of, self._model.columns)))
        )
        sheets = (
            []
            if self._sheets is None
            else [sheet.id for group in self._sheets.groups for sheet in group.sheets]
        )
        copies = any(inside(one)[0] for one in sheets)
        self.undo_all.setEnabled(copies or self._sheets is not None and bool(self._sheets.changes))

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
        self._column_tools()
        row, column = self.table.currentRow(), self.table.currentColumn()
        stand = self.table.cell(row, column)
        parts = []
        if stand is not None and self._table is not None:
            held = self._rows[row].row.cells.get(column - 1)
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
        has no branch there takes a copy of the first that plays it in another column, or the
        modder's own combo."""
        if self._table is None or self._model is None:
            return None
        cells = self._rows[row].row.cells
        held = cells.get(column - 1)
        every = [one.node for at in sorted(cells) for one in cells[at].weights]
        copied = every[:1] or [self._rows[row].name]
        arms = copied if held is None else [one.node for one in held.weights]
        return self._model.id, self._model.columns[column - 1].pick, arms, self._said(column - 1)

    def _said(self, column: int) -> str:
        assert self._table is not None
        return f"{self.title.text()} > {self._table.heads[column]}"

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
        if not self._takes(gesture):
            self._fill(max(self.coming.currentIndex(), 0))
            self._tell(self.workspace.message)

    def _takes(self, gesture: brain_edit.Shares) -> bool:
        species_row, port = self._row, self._port
        if species_row is None:
            return False
        done: list[bool] = []
        self.studio.act(
            gesture.label,
            lambda: done.append(self.workspace.edit_tables(gesture, species_row, port=port)),
        )()
        if done == [True]:
            self.asked.emit()
        return done == [True]

    # ---- a combo of the modder's own ------------------------------------------------------ #

    def _start_new(self) -> None:
        self._start(_Edited(), (), NEW_COMBO)

    def _start_change(self) -> None:
        """Opens the steps of the combo picked; one of the game's is taken over, in the columns
        that take changes."""
        at = self.table.currentRow()
        if self._sheets is None or self._model is None or not 0 <= at < len(self._rows):
            return
        row = self._rows[at]
        if row.name in self._combos:
            self._start(_Edited(was=row.name), self._combos[row.name], EVERYWHERE)
            return
        cells = sorted(row.row.cells.items())
        locked = [self._locks[column] for column, _ in cells if self._locks[column]]
        columns = tuple(
            (self._model.columns[column].pick, tuple(one.node for one in cell.weights), said)
            for column, cell in cells
            if not self._locks[column]
            for said in [self._said(column)]
        )
        arms = [arm for _, nodes, _ in columns for arm in nodes]
        try:
            if not arms:
                raise ValueError(locked[0])
            was = {share.arm: share.was for share in self._shares(self._model)}
            steps = combat_edit.steps_of(self._sheets.program, arms, row.row.combo, was)
            steps = port_cells.named(steps, self.workspace.table_moves(port=self._port))
        except ValueError as error:
            self._tell(f"These steps cannot be changed here: {error}")
            return
        about = f"{TAKES_OVER}; not where {locked[0]}" if locked else TAKES_OVER
        edited = _Edited(table=self._model.id, columns=columns, played=self._played(columns))
        self._start(edited, steps, about)

    def _played(self, columns: brain_edit.Places) -> tuple[str, ...]:
        """What the branches in `columns` play in the script that is shown; one it has not plays
        nothing."""
        assert self._sheets is not None
        index = ir.Index(self._sheets.program)
        arms = [index.node(arm) for _, nodes, _ in columns for arm in nodes if arm in index]
        bodies = [arm.body for arm in arms if isinstance(arm, ir.Arm)]
        return tuple(line.text for body in bodies for line in source.render_nodes(body))

    def _start(self, edited: _Edited, steps: Sequence[str], about: str) -> None:
        assert self._sheets is not None
        self._edited = edited
        sheets = [sheet for group in self._sheets.groups for sheet in group.sheets]
        every = tuple(step for sheet in sheets for row in sheet.rows for step in row.combo.steps)
        calls = combat_edit.calls_of(self._sheets.program, every)
        self._calls = {
            line: combat_model.Combo((one.call,))
            for one in calls.values()
            for line in combat_edit.lines([one.node])
        }
        free = (f"my combo {number}" for number in range(1, len(self._combos) + 2))
        name = edited.was or next(one for one in free if one not in self._combos)
        kept = bool(edited.was)
        self.editor.start(name, steps, self._playable(), self._say_step, about=about, kept=kept)
        self._stop()
        self.detail.hide()
        self.editor.show()

    def _stop(self) -> None:
        self.editor.hide()
        self.situation.hide()
        self.distance.hide()
        self.preview.drop()
        self.detail.setVisible(self._picked is not None)

    def _save_combo(self, name: str, steps: tuple[str, ...]) -> None:
        edited = self._edited
        if self._played(edited.columns) != edited.played:
            self.editor.refuse("The script has changed since: open the steps again")
            return
        if edited.columns:
            gesture = brain_edit.take_over(name, steps, edited.table, edited.columns)
        else:
            gesture = brain_edit.put_combo(name, steps, edited.was)
        before = self._line, self._branch_ids, self._name
        self._line, self._branch_ids, self._name = None, frozenset(), name.strip()
        if self._takes(gesture):
            self._stop()
        else:
            self._line, self._branch_ids, self._name = before
            self.editor.refuse(self.workspace.message)

    def _remove_combo(self) -> None:
        if self._takes(brain_edit.drop_combo(self._edited.was)):
            self._stop()
        else:
            self.editor.refuse(self.workspace.message)

    # ---- a table of its own for a situation ----------------------------------------------- #

    def _situations(self) -> list[str]:
        """The situations that the table shown is for, the outermost first."""
        return [] if self._model is None else inside(self._model.id)[0]

    def _start_situation(self) -> None:
        taken = self.workspace.table_situations(self._row or 0, port=self._port)
        free = (f"situation {number}" for number in range(1, len(taken) + 2))
        self._ask_situation(next(one for one in free if one not in taken))

    def _rework_situation(self) -> None:
        taken = self.workspace.table_situations(self._row or 0, port=self._port)
        name = self._situations()[0]
        if name in taken:
            self._ask_situation(name, taken[name].when)

    def _ask_situation(self, name: str, when: str = "") -> None:
        manifest = self.workspace.manifest if self._port else None
        tired = manifest is not None and manifest.brain is not None and manifest.brain.fatigue
        self._stop()
        self._reworked = name if when else ""
        self.situation.start(name, when, tired=tired)
        self.detail.hide()
        self.situation.show()

    def _save_situation(self, name: str, when: str) -> None:
        if self._model is None:
            return
        before, table, was = self._sheet, self._model.id, self._reworked
        self._sheet = f"{name}/{table.removeprefix(f'{was}/') if was else table}"
        if was:
            gesture = brain_edit.change_situation(was, name, when)
        else:
            gesture = brain_edit.add_situation(name, table, when)
        if self._takes(gesture):
            self._stop()
        else:
            self._sheet = before
            self.situation.refuse(self.workspace.message)

    def _remove_situation(self) -> None:
        before = self._sheet
        if (names := self._situations()) and before is not None:
            self._sheet = before.removeprefix(f"{names[0]}/")
            if not self._takes(brain_edit.drop_situation(names[0])):
                self._sheet = before

    # ---- distances of its own ------------------------------------------------------------- #

    @staticmethod
    def _split_of(column: combat_model.Column) -> str:
        """The split that `column` is a part of, the last one made; empty when it is whole."""
        return next(filter(None, (asked(one.node) for one in reversed(column.where))), "")

    def _room(self, column: combat_model.Column) -> range:
        """Where `column` can be split."""
        if not column.pick or column.elsewhere:
            return range(0)
        return room(*combat_words.reach(column.where, self._words))

    def _picked_column(self) -> combat_model.Column | None:
        at = self.table.currentColumn() - 1
        if self._model is None or self._closed or not 0 <= at < len(self._model.columns):
            return None
        return self._model.columns[at]

    def _column_tools(self) -> None:
        """What the column picked can be made into."""
        column = self._picked_column()
        self.split_column.setVisible(self._model is not None and not self._closed)
        self.split_column.setEnabled(column is not None and bool(self._room(column)))
        self.join_column.setVisible(column is not None and bool(self._split_of(column)))

    def _start_split(self) -> None:
        if (column := self._picked_column()) is None:
            return
        assert self._model is not None and self._table is not None
        self._splits = column.pick
        pairs = zip(self._model.columns, self._table.heads, strict=True)
        heads = {one.pick: head for one, head in pairs if one.pick and not one.elsewhere}
        head = heads.pop(column.pick)
        self._stop()
        self.distance.start(head, self._room(column), [*heads.items()])
        self.detail.hide()
        self.distance.show()

    def _save_split(self, when: str, like: str) -> None:
        taken = self.workspace.table_situations(self._row or 0, port=self._port)
        free = (f"split {number}" for number in range(1, len(taken) + 2))
        name = next(one for one in free if one not in taken)
        if self._takes(brain_edit.split_column(name, self._splits, when, like)):
            self._stop()
        else:
            self.distance.refuse(self.workspace.message)

    def _join(self) -> None:
        if (column := self._picked_column()) is not None:
            self._edit(brain_edit.join_column(self._split_of(column)))

    def _playable(self) -> list[Playable]:
        """The moves a combo can play: a port's own by name, then the pairs that have a name or
        that the script plays."""
        assert self._sheets is not None
        own = (addresses.OWN_MOVE_MAIN, addresses.OWN_COMBO_MAIN)
        out = []
        for name in sorted(self.workspace.table_moves(port=self._port)):
            (*_, pair) = moves_of(combat_text.combo_of(self._entered([name])).steps)
            out.append(Playable(name, name, pair))
        pairs = set(self._words.pairs)
        for node in self._sheets.program.nodes():
            if isinstance(node, ir.Insn) and node.opcode.name == "enter":
                main, sub = node.args["main"], node.args["sub"]
                if isinstance(main, int) and isinstance(sub, int):
                    pairs.add((main, sub))
        for main, sub in sorted(pairs):
            if main not in own:
                out.append(Playable(f"{main},{sub}", self._pair_text(main, sub), (main, sub)))
        return out

    def _pair_text(self, main: int, sub: int) -> str:
        name = " > ".join(combat_words.move_names(main, sub, self._words))
        pair = f"move {main}-{sub}"
        return name if name == pair else f"{name} ({pair})"

    def _say_step(self, step: str) -> str:
        """A step of a combo in words."""
        if step in self.workspace.table_moves(port=self._port):
            return step
        try:
            combo = combat_text.combo_of(self._entered([step]))
        except ValueError:
            return step
        said = combat_text.headline(self._calls.get(step, combo), self._words)
        return said or next(iter(combat_text.detail(combo, self._words)), step)

    def _double(self, item: QTableWidgetItem) -> None:
        if not item.flags() & Qt.ItemFlag.ItemIsEditable:
            self._show()

    # ---- the row picked ----------------------------------------------------------------- #

    def _row_picked(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        self.preview.drop()
        self._picked = None if not selected else self._pick(selected[0].row())
        self.detail.setVisible(self._picked is not None and self.editor.isHidden())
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
            text = self._pair_text(main, sub)
            items.append(kit.Item(text, (main, sub), cat.pair_text(main, sub)))
        self.moves.set_items(items)
        self.change_combo.setVisible(self._table is not None and not self._closed)
        self.show_button.setEnabled(not self._port and bool(picked.node))
        self.show_button.setToolTip(PORT_ONLY if self._port else SHOW_TIP)

    def _pick(self, index: int) -> _Picked | None:
        """What row `index` of the table stands for."""
        assert self._sheets is not None
        cell = self.table.item(index, 0)
        assert cell is not None
        data = cell.data(KEY)
        self._line, self._branch_ids, self._name = data, frozenset(), ""
        if self._table is None:
            case = self._cases[index]
            node = case.steps[0].node if case.steps else case.id
            combo = combat_model.Combo(case.steps)
            return _Picked(combo, case.ways, (), node, case.routine)
        row, self._name = self._rows[index].row, self._rows[index].name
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
