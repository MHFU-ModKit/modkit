# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The driver for pytest-qt: synchronous, on the GUI thread, and no modal ever blocks it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from ui_driver.protocol import METHODS, DriverError, Reply, reply_of
from ui_driver.qt import tree
from ui_driver.qt.backend import QtApp, QtBackend
from ui_driver.qt.pump import LocalPump
from ui_driver.server import Dispatcher, Transcript

WATCH_MS = 20
"""How often the watchdog looks for a modal while an action runs."""


class ModalOpened(Exception):
    """An action opened a modal dialog; the watchdog rejected it so the test goes on."""

    def __init__(self, title: str, reply: Reply | None) -> None:
        super().__init__(f"a modal opened: {title}")
        self.title = title
        self.reply = reply


def title_of(dialog: QWidget) -> str:
    """A dialog's title as shown, else (a macOS message box has none) its text."""
    title = tree.title_of(dialog)
    if title:
        return title
    if isinstance(dialog, QMessageBox):
        return dialog.text()
    return dialog.objectName() or type(dialog).__name__


class LocalDriver:
    """Driver requests against `app`'s windows, run in place; shots go to `shots`."""

    def __init__(self, app: QtApp, shots: Path, transcript: Path | None = None) -> None:
        self.backend = QtBackend(app, shots).start()
        log = Transcript(transcript) if transcript is not None else None
        self.dispatcher = Dispatcher(self.backend, LocalPump(), log)
        self._ids = 0
        self._rejected: list[str] = []
        self._watchdog = QTimer()
        self._watchdog.setInterval(WATCH_MS)
        self._watchdog.timeout.connect(self._reject)

    def close(self) -> None:
        """Stops the watchdog and the backend."""
        self._watchdog.stop()
        self.backend.close()

    def __enter__(self) -> LocalDriver:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def raw(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """The reply message; an action that opens a modal raises `ModalOpened`."""
        self._ids += 1
        message = {"jsonrpc": "2.0", "id": self._ids, "method": method, "params": params or {}}
        before = QApplication.activeModalWidget()
        self._rejected.clear()
        watch = method in METHODS and METHODS[method].action and before is None
        if watch:
            self._watchdog.start()
        try:
            reply = self.dispatcher.dispatch(message)
            if watch:
                self._reject()  # a modal shown without a loop of its own (`open`, `show`)
        finally:
            self._watchdog.stop()
        if self._rejected:
            try:
                got = reply_of(reply)
            except DriverError:
                got = None
            raise ModalOpened(self._rejected[0], got)
        return reply

    def call(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> Reply:
        """The reply; an error reply raises `DriverError`."""
        return reply_of(self.raw(method, {**(params or {}), **more}))

    def _reject(self) -> None:
        modal = QApplication.activeModalWidget()
        if modal is None:
            return
        self._rejected.append(title_of(modal))
        if isinstance(modal, QDialog):
            modal.done(int(QDialog.DialogCode.Rejected))
        else:
            modal.close()
