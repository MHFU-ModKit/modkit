# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A plain app to drive in tests: one window with a control of every kind, a question, a slow
job and a slot that raises."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TypeVar

from PySide6.QtCore import QEventLoop, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTreeView,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from ui_driver.qt.tree import Item

NODES = {"left": QRect(10, 10, 60, 30), "right": QRect(120, 10, 60, 30)}
"""The canvas's items, in scene units (the scene is shown at scale 1 from its top left)."""


Control = TypeVar("Control", bound=QWidget)


def _named(widget: Control, name: str, tip: str = "") -> Control:
    widget.setObjectName(name)
    widget.setToolTip(tip)
    return widget


class PlainWindow(QMainWindow):
    """Every control kind the driver knows, each named, and what each did in `log`."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("plain")
        self.setWindowTitle("Plain")
        self.log: list[str] = []
        self.answers: list[str] = []
        #: monotonic time a job started with Slow ends; busy until then
        self.slow_until = 0.0
        body = QWidget()
        lay = QVBoxLayout(body)
        panel = _named(QWidget(), "panel")
        panel_lay = QVBoxLayout(panel)
        self.apply = _named(QPushButton("Apply"), "apply", "Applies")
        self.apply.clicked.connect(lambda: self.log.append("apply"))
        self.off = _named(QPushButton("Off"), "off", "Never on")
        self.off.setEnabled(False)
        self.gone = _named(QPushButton("Gone"), "gone", "Never shown")
        self.gone.hide()
        self.ask = _named(QPushButton("Ask"), "ask", "Asks a question")
        self.ask.clicked.connect(self._ask)
        self.slow = _named(QPushButton("Slow"), "slow", "Busy for 0.3 s")
        self.slow.clicked.connect(self._slow)
        self.fail = _named(QPushButton("Fail"), "fail", "Raises")
        self.fail.clicked.connect(self._fail)
        self.later = _named(QPushButton("Later"), "later", "Logs on a timer")
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(150)
        self.delay.timeout.connect(lambda: self.log.append("late"))
        self.later.clicked.connect(self.delay.start)
        self.twin_one = _named(QPushButton("Twin"), "twin", "One of two")
        self.twin_two = _named(QPushButton("Twin"), "twin", "One of two")
        self.check = _named(QCheckBox("Snap"), "snap", "Snaps")
        self.field = _named(QLineEdit(), "note", "A note")
        self.field.returnPressed.connect(lambda: self.log.append(f"note {self.field.text()}"))
        self.number = _named(QSpinBox(), "count", "A count")
        self.number.setRange(0, 50)
        self.choice = _named(QComboBox(), "kind", "A kind")
        self.choice.addItems(["alpha", "beta", "gamma"])
        self.rows = _named(QListWidget(), "rows", "Rows")
        self.rows.addItems([f"row {number}" for number in range(5)])
        self.rows.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.rows.customContextMenuRequested.connect(self._row_menu)
        self.rows.itemDoubleClicked.connect(lambda item: self.log.append(f"open {item.text()}"))
        self.grid = _named(QTableWidget(2, 2), "grid", "A grid")
        for row in range(2):
            for column in range(2):
                self.grid.setItem(row, column, QTableWidgetItem(f"{row}.{column}"))
        self.outline = _named(QTreeView(), "outline", "An outline")
        model = QStandardItemModel(self.outline)
        top = QStandardItem("top")
        top.appendRow(QStandardItem("inner"))
        model.appendRow(top)
        model.appendRow(QStandardItem("bottom"))
        self.outline.setModel(model)
        self.outline.expandAll()
        self.tabs = _named(QTabBar(), "tabs", "Tabs")
        for label in ("One", "Two"):
            self.tabs.addTab(label)
        self.slider = _named(QSlider(Qt.Orientation.Horizontal), "level", "A level")
        self.slider.setRange(0, 100)
        self.canvas = _named(QGraphicsView(), "canvas", "A canvas")
        self.canvas.setScene(QGraphicsScene(0, 0, 300, 60, self.canvas))
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.canvas.setFixedSize(320, 80)
        self.search = _named(QMenu(self.canvas), "search_menu")  # kept closed, as NodeGraphQt's
        found = QWidgetAction(self.search)
        found.setDefaultWidget(_named(QLineEdit(), "search", "Finds a node"))
        self.search.addAction(found)
        self.tile = _named(QPushButton(), "tile", "A button with labels on it")
        QVBoxLayout(self.tile).addWidget(QLabel("Tile label"))
        self.tile.clicked.connect(lambda: self.log.append("tile"))
        self.status = _named(QLabel("ready"), "status")
        for widget in (
            self.apply, self.off, self.gone, self.ask, self.slow, self.fail, self.later,
            self.twin_one, self.twin_two, self.check, self.field, self.number, self.choice,
            self.rows, self.grid, self.outline, self.tabs, self.slider, self.canvas, self.tile,
            self.status,
        ):  # fmt: skip
            panel_lay.addWidget(widget)
        lay.addWidget(panel)
        self.setCentralWidget(body)
        self.save = QAction("Save", self)
        self.save.setObjectName("save")
        self.save.setShortcut(QKeySequence("Ctrl+S"))
        self.save.triggered.connect(lambda: self.log.append("save"))
        file_menu = self.menuBar().addMenu("&File")
        file_menu.setObjectName("menu_file")
        file_menu.addAction(self.save)
        recent = file_menu.addMenu("Recent")
        recent.setObjectName("menu_recent")
        first = recent.addAction("first.toml")
        first.setObjectName("first")
        first.triggered.connect(lambda: self.log.append("recent first"))
        self.dialog = QDialog(self)
        self.dialog.setObjectName("notes")
        self.dialog.setWindowTitle("Notes")
        close = _named(QPushButton("Close", self.dialog), "close", "Closes")
        close.clicked.connect(self.dialog.close)
        self.resize(520, 900)

    def _ask(self) -> None:
        buttons = QMessageBox.StandardButton
        got = QMessageBox.question(self, "Sure?", "Apply it?", buttons.Yes | buttons.No)
        self.answers.append("yes" if got == buttons.Yes else "no")

    def _slow(self) -> None:
        self.slow_until = time.monotonic() + 0.3

    def _fail(self) -> None:
        raise RuntimeError("the fail button")

    def _row_menu(self, point: QPoint) -> None:
        menu = QMenu(self.rows)
        menu.setObjectName("row_menu")
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        remove = menu.addAction("Remove")
        remove.setObjectName("remove")
        remove.triggered.connect(lambda: self.log.append("remove"))
        menu.popup(self.rows.viewport().mapToGlobal(point))


class Plain:
    """`ui_driver.qt.backend.QtApp` over a `PlainWindow`; `caught` counts what a guard caught."""

    def __init__(self) -> None:
        self.window = PlainWindow()
        self.caught = 0
        self.resets = 0
        self.reset_args: list[str] = []

    def busy(self) -> list[str]:
        """The slow job while it runs."""
        return ["slow job"] if time.monotonic() < self.window.slow_until else []

    def failures(self) -> int:
        """How many slots raised."""
        return self.caught

    def state(self) -> Mapping[str, object]:
        """The status line and the log."""
        return {"message": self.window.status.text(), "log": list(self.window.log)}

    def reset(self, args: Sequence[str] = ()) -> None:
        """A new window; `args` are kept in `reset_args`."""
        self.resets += 1
        self.reset_args = list(args)
        old = self.window
        self.window = PlainWindow()
        self.window.show()
        old.close()
        old.deleteLater()

    def info(self) -> Mapping[str, object]:
        """The app's name and version."""
        return {"app": "plain", "version": "0", "gl": None}

    def role(self, widget: QWidget) -> str | None:
        """None: the toolkit's own roles."""
        return None

    def items(self, widget: QWidget) -> Sequence[Item] | None:
        """The canvas's `NODES`; None for any other widget."""
        if widget is not self.window.canvas:
            return None
        viewport = self.window.canvas.viewport()
        return [Item(name, name, rect, viewport) for name, rect in NODES.items()]


Result = TypeVar("Result")


class _Finished(QObject):
    """Tells the GUI thread that the client thread is done."""

    done = Signal()


def off_thread(script: Callable[[], Result], timeout: float = 20.0) -> Result:
    """`script()` run on a client thread while this, the GUI thread, runs its event loop, as a
    served driver's client does; what it raised is raised here."""
    box: dict[str, Any] = {}
    finished = _Finished()
    loop = QEventLoop()
    finished.done.connect(loop.quit, Qt.ConnectionType.QueuedConnection)

    def body() -> None:
        try:
            box["result"] = script()
        except BaseException as error:  # re-raised on the GUI thread
            box["error"] = error
        finally:
            finished.done.emit()

    limit = QTimer()
    limit.setSingleShot(True)
    limit.timeout.connect(loop.quit)
    threading.Thread(target=body, name="client", daemon=True).start()
    limit.start(round(timeout * 1000))
    loop.exec()  # blocks in Qt; polling with qWait starved the client, ~120 ms a request
    limit.stop()
    if "error" in box:
        raise box["error"]
    if "result" not in box:
        raise TimeoutError(f"the client still runs after {timeout:g} s")
    return box["result"]  # type: ignore[no-any-return]
