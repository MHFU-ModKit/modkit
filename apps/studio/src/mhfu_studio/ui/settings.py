# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`shell.settings.Store` on the window's QSettings."""

from __future__ import annotations

from PySide6.QtCore import QSettings

from mhfu_studio.shell import settings


class QtStore:
    def __init__(self, qt_settings: QSettings) -> None:
        self.qt_settings = qt_settings

    def get(self, key: str) -> str | None:
        value = self.qt_settings.value(key)
        return value if isinstance(value, str) and value else None

    def put(self, key: str, value: str | None) -> None:
        if value is None:
            self.qt_settings.remove(key)
        else:
            self.qt_settings.setValue(key, value)


def install(qt_settings: QSettings) -> None:
    """The studio's settings are `qt_settings` from now on."""
    settings.use(QtStore(qt_settings))
