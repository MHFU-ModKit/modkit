# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The tree marks the nodes a user addresses by name: `control`, from `tree.is_control`."""

from collections.abc import Iterator
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDockWidget,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTabBar,
    QWidget,
)
from ui_driver.outline import walk
from ui_driver.qt.tree import Refs, Walk, is_control


@pytest.fixture
def window(qtbot: Any) -> Iterator[QMainWindow]:
    """A main window with a named button, a read-only log, a menu bar and two tabbed docks."""
    main = QMainWindow()
    main.setObjectName("main")
    body = QWidget()
    body.setObjectName("body")
    main.setCentralWidget(body)
    button = QPushButton("Go", body)
    button.setObjectName("go")
    log = QPlainTextEdit(body)
    log.setObjectName("log")
    log.setReadOnly(True)
    main.menuBar().addMenu("File")
    docks = []
    for name in ("one", "two"):
        dock = QDockWidget(name, main)
        dock.setObjectName(name)
        dock.setWidget(QWidget())
        main.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        docks.append(dock)
    main.tabifyDockWidget(docks[0], docks[1])
    qtbot.addWidget(main)
    main.resize(500, 400)
    main.show()
    qtbot.waitExposed(main)
    yield main


def classes(window: QMainWindow) -> dict[str, bool]:
    """Each visible node's class (and path) of the window's tree and whether it is a control."""
    walked = Walk(Refs())
    root = next(node for node in walked.roots if node.obj is window)
    tree = walked.json(root, all_nodes=False, depth=None)
    return {f"{node['class']} {node['path']}": bool(node.get("control")) for node in walk([tree])}


def test_a_named_button_is_a_control_and_what_needs_no_name_is_not(window: QMainWindow) -> None:
    got = classes(window)
    assert got["QPushButton main/body/go"] is True
    assert got["QPlainTextEdit main/body/log"] is False  # read-only text
    assert not any(marked for key, marked in got.items() if key.startswith("QMenuBar"))
    tab_bars = [marked for key, marked in got.items() if key.startswith("QTabBar")]
    assert tab_bars == [False]  # the docks' tab bar is Qt's


def test_a_part_of_a_control_is_none(window: QMainWindow) -> None:
    log = window.findChild(QPlainTextEdit)
    assert log is not None
    log.setReadOnly(False)
    assert is_control(log) and not is_control(log.viewport())
    assert not is_control(window.findChild(QTabBar))  # type: ignore[arg-type]
