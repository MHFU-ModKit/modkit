# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Qt backend: the widget tree, input through QTest, modals, shots, and the two drivers
over one dispatcher (`serve` for a socket, `LocalDriver` for pytest-qt). Needs the `qt` extra."""

from __future__ import annotations

import importlib.util
import os

OFFSCREEN = {"QT_QPA_PLATFORM": "offscreen", "QT_QPA_OFFSCREEN_NO_GLX": "1"}
"""The environment that keeps Qt off the screen; on Linux, without GLX from `$DISPLAY`."""


def offscreen(force: bool = True) -> None:
    """Qt draws offscreen from the next QApplication on: `force` overrides the environment,
    else only an unset variable is filled."""
    for key, value in OFFSCREEN.items():
        if force:
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)


def loads(need_pytest_qt: bool = False) -> bool:
    """Whether Qt's widgets import here (CI's plain runner lacks Qt's system libraries), and
    pytest-qt is installed when `need_pytest_qt`."""
    if need_pytest_qt and importlib.util.find_spec("pytestqt") is None:
        return False
    try:
        import PySide6.QtWidgets  # noqa: F401  # the probe itself: it fails without the libraries
    except ImportError:
        return False
    return True
