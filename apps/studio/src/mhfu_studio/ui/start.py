# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The start page, in the view's place while nothing is open (`Studio.on_start`): the setup
checklist, the workspace's lists to open from (`Workspace.start`) and its recent documents."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.shell import places
from mhfu_studio.shell.studio import doc_name
from mhfu_studio.shell.text import plain
from mhfu_studio.shell.workspace import Choice, Shelf
from mhfu_studio.ui import dialogs, kit, theme

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

Model = tuple[str, str, str, str, tuple[places.Found, ...], tuple[Shelf, ...], tuple[Path, ...]]
#: the column's widest, so a big window does not stretch the lines
WIDTH = 760
COLUMNS = 3
INTRO = {
    "map": "Pick an area, move what you like, and send it into the running game.",
    "monster": "Open a port, tweak its hitboxes, and send them into the running game.",
}


class Tile(QPushButton):
    """An entry: its label, and after it small its detail."""

    def __init__(
        self, label: str, detail: str, *, name: str, tip: str, on: Callable[[], object]
    ) -> None:
        super().__init__()
        kit.named(self, name).setAccessibleName(f"{label} {detail}".strip())
        kit.mark(self, "tile")
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda *_: on())
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(8)
        self.label = kit.label(label, wrap=False)
        self.detail = kit.label(detail, role="muted", wrap=False)
        for widget in (self.label, self.detail):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(widget)
        lay.insertStretch(1, 1)

    def sizeHint(self) -> QSize:  # noqa: N802
        lay = self.layout()
        return lay.sizeHint() if lay is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()


class StartPage(QScrollArea):
    """Rebuilt when what it shows changes; `sync` is cheap otherwise."""

    def __init__(self, studio: Studio) -> None:
        super().__init__()
        self.studio = studio
        kit.mark(self, "start")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        outer = QWidget()
        kit.mark(outer, "card")
        outer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(outer)
        row.setContentsMargins(24, 20, 24, 20)
        self.column = QWidget()
        self.column.setMaximumWidth(WIDTH)
        self.lay = QVBoxLayout(self.column)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(16)
        row.addWidget(self.column, 1)
        self.setWidget(outer)
        self._shown: Model | None = None
        #: the place rows' Choose buttons, by place key, for tests
        self.choose: dict[str, QPushButton] = {}
        self.tiles: list[Tile] = []
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)  # no end known: Qt animates it
        self.busy.setTextVisible(False)
        self.busy.setFixedHeight(6)
        self._park()

    def model(self) -> Model:
        """Everything the page shows, to compare between syncs."""
        studio, workspace = self.studio, self.studio.active
        opening = studio.opening.warmup.what if studio.opening is not None else ""
        back = doc_name(workspace) if workspace.shown() is not None and not opening else ""
        found = tuple(places.find(place) for place in places.PLACES)
        shelves = tuple(workspace.start())
        return (
            workspace.name,
            theme.current().name,
            back,
            opening,
            found,
            shelves,
            tuple(studio.recent()),
        )

    def sync(self) -> None:
        model = self.model()
        if model == self._shown:
            return
        self._shown = model
        name, _, back, opening, found, shelves, recent = model
        self._clear()
        self.choose, self.tiles = {}, []
        lay = self.lay
        head = kit.label(name.capitalize(), role="heading", wrap=False)
        top: list[QWidget] = [head]
        if back:
            top.append(
                kit.button(
                    f"Back to {back}",
                    tip="Leaves the start page for the document you had open",
                    on=self.studio.act("back", lambda: self.studio.show_start(False)),
                    icon="ph.arrow-left",
                    name="back",
                )
            )
        lay.addWidget(kit.row(*top, stretch=True, spacing=16))
        lay.addWidget(kit.label(INTRO.get(name, ""), role="muted"))
        if opening:
            lay.addWidget(self.busy)
            self.busy.show()  # leaving the page hid it
            lay.addWidget(kit.label(opening, role="muted"))
        lay.addWidget(self._setup(found))
        for shelf in shelves:
            lay.addWidget(self._shelf(shelf))
        if recent:
            lay.addWidget(self._recent(recent))
        lay.addStretch(1)

    def _park(self) -> None:
        """The busy bar out of the page, hidden; the page owns it, as Python's collector must not
        free a widget (it is made once)."""
        self.busy.setParent(self)
        self.busy.hide()

    def _clear(self) -> None:
        self._park()
        while (item := self.lay.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    # ---- the parts --------------------------------------------------------------------- #

    def _setup(self, found: Sequence[places.Found]) -> QWidget:
        sec = kit.Section("Setup", tip="Where the studio finds the games and PPSSPP")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(1, 1)
        for index, found_place in enumerate(found):
            place, ok = found_place.place, found_place.path is not None
            mark = QLabel()
            mark.setPixmap(theme.status_icon(ok).pixmap(16, 16))
            mark.setToolTip("Found" if ok else "Missing")
            title = kit.label(place.name, role="title", wrap=False)
            says = kit.Alert(found_place.says(), None if ok else "warning", role="muted")
            says.setToolTip(place.what)
            lines = QVBoxLayout()
            lines.setSpacing(1)
            lines.addWidget(title)
            lines.addWidget(says)
            if not ok:
                lines.addWidget(kit.label(f"{place.needs}.", role="muted"))
            elif found_place.source == "env":
                wins = f"{place.env} is set: it wins over a choice here."
                lines.addWidget(kit.label(wins, role="muted"))
            place_button = kit.button(
                "Choose…",
                tip=f"Pick it in a folder dialog; the studio remembers it. {place.what}.",
                on=lambda place=place: self._pick(place),
                name=f"choose.{place.key}",
            )
            self.choose[place.key] = place_button
            grid.addWidget(mark, 2 * index, 0, Qt.AlignmentFlag.AlignTop)
            grid.addLayout(lines, 2 * index, 1)
            grid.addWidget(place_button, 2 * index, 2, Qt.AlignmentFlag.AlignTop)
            grid.setRowMinimumHeight(2 * index + 1, 8)
        sec.body.addLayout(grid)
        return sec

    def _pick(self, place: places.Place) -> None:
        path = dialogs.ask_folder(self, place)
        if path is None:
            return
        self.studio.act(f"choose the {place.name}", lambda: self.studio.remember(place, path))()
        if places.find(place).path is None or self.studio.message.startswith("not used"):
            dialogs.warn(self, "Not used", plain(self.studio.message))

    def _shelf(self, shelf: Shelf) -> QWidget:
        sec = kit.Section(shelf.title)
        missing = [place for place in shelf.needs if places.find(place).path is None]
        if missing and shelf.choices:
            names = " and the ".join(place.name for place in missing)
            sec.body.addWidget(kit.Alert(f"Set up the {names} above first."))
        group = None
        grid: QGridLayout | None = None
        count = 0
        for choice in shelf.choices:
            if grid is None or choice.group != group:
                group, count = choice.group, 0
                if group:
                    sec.body.addWidget(kit.label(group, role="muted", wrap=False))
                grid = self._grid()
                sec.body.addLayout(grid)
            tile = self._tile(choice, "tile")
            tile.setEnabled(not missing)
            grid.addWidget(tile, count // COLUMNS, count % COLUMNS)
            count += 1
        if shelf.note:
            sec.body.addWidget(kit.label(shelf.note, role="muted"))
        if shelf.browse is not None:
            text, tip = shelf.browse
            browse_button = kit.button(
                text,
                tip=tip,
                on=self._browse,
                icon="ph.folder-open",
                name=f"browse.{kit.slug(shelf.title)}",
            )
            sec.body.addWidget(kit.row(browse_button, stretch=True))
        return sec

    def _recent(self, recent: Sequence[Path]) -> QWidget:
        sec = kit.Section("Recent", tip="What you opened or saved here last, newest first")
        grid = self._grid()
        for index, path in enumerate(recent):
            choice = Choice(
                f"{path.parent.name}/{path.name}",
                f"Opens {plain(str(path))}",
                path=path,
                detail=plain(str(path.parent.parent)),
            )
            grid.addWidget(self._tile(choice, "recent"), index // COLUMNS, index % COLUMNS)
        sec.body.addLayout(grid)
        return sec

    @staticmethod
    def _grid() -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(6)
        for col in range(COLUMNS):
            grid.setColumnStretch(col, 1)
        return grid

    def _tile(self, choice: Choice, role: str) -> Tile:
        """A tile named `role.key`, the key from the choice's id or its file's name."""
        key = kit.slug(choice.key or (choice.path.stem if choice.path else choice.label))
        taken = {tile.objectName() for tile in self.tiles}
        name, suffix = f"{role}.{key}", 1
        while name in taken:
            suffix += 1
            name = f"{role}.{key}_{suffix}"
        tile = Tile(
            choice.label, choice.detail, name=name, tip=choice.tip, on=lambda: self._choose(choice)
        )
        self.tiles.append(tile)
        return tile

    def _choose(self, choice: Choice) -> None:
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # an area takes a second
        try:
            self.studio.act(f"open {choice.label}", lambda: self.studio.choose(choice))()
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _browse(self) -> None:
        self.studio.act("open", lambda: dialogs.open_document(self.window(), self.studio))()
