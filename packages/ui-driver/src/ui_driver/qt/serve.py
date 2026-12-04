# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A Qt app served on its session directory's socket, or to a client in the same process."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QApplication

from ui_driver.qt.backend import QtApp, QtBackend
from ui_driver.qt.pump import GuiPump
from ui_driver.server import Dispatcher, Transcript
from ui_driver.transport import Served, Session


class Driven:
    """The dispatcher over `app` for clients on other threads: make it on the GUI thread, then
    hand `handle` to a socket (`serve`) or call it from a thread (in memory)."""

    def __init__(self, app: QtApp, session: Session) -> None:
        self.session = session
        self.backend = QtBackend(app, session.shots).start()
        self.pump = GuiPump()
        self.dispatcher = Dispatcher(self.backend, self.pump, Transcript(session.transcript))
        QApplication.instance().aboutToQuit.connect(self.pump.stop)  # type: ignore[union-attr]

    @property
    def handle(self) -> Callable[[str], str]:
        return self.dispatcher.handle

    def close(self) -> None:
        """Stops the backend and the GUI pump."""
        self.pump.stop()
        self.backend.close()


def serve(app: QtApp, root: Path, name: str) -> tuple[Driven, Served]:
    """`app` served on session directory `root` (made private, `ready.json` written last);
    close the `Served` after the event loop ends, then the `Driven`."""
    session = Session(root).create()
    driven = Driven(app, session)
    return driven, Served(session, driven.handle).start(name)
