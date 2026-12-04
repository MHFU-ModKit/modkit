# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from ui_driver.qt.local import LocalDriver
from ui_driver.qt.testing import Plain


@pytest.fixture
def plain(qtbot: Any) -> Iterator[Plain]:
    """The plain window, shown and active; every window is gone after the test."""
    app = Plain()
    with qtbot.waitActive(app.window):
        app.window.show()
        app.window.activateWindow()
    yield app
    for window in QApplication.topLevelWidgets():
        window.close()
        window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def driver(plain: Plain, tmp_path: Path) -> Iterator[LocalDriver]:
    with LocalDriver(plain, tmp_path / "shots") as local:
        yield local
