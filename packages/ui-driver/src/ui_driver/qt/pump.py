# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How the dispatcher reaches Qt's GUI thread: a queued call from another thread, or a direct
call on it that waits by running the event loop."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import TypeVar

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtTest import QTest

from ui_driver.protocol import DriverError
from ui_driver.server import Gone

Result = TypeVar("Result")
CHECK = 0.05
"""Seconds between two looks at whether the app closed while a queued call waits."""


class GuiPump(QObject):
    """Runs calls on the GUI thread it was made on; queued calls run inside nested event loops
    too, so a modal dialog never blocks the driver."""

    _queued = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._thread = QThread.currentThread()
        self._gone = threading.Event()
        self._queued.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def stop(self) -> None:
        """The app's loop has ended: calls waiting now, and later ones, raise `Gone`."""
        self._gone.set()

    def _run(self, job: tuple[Callable[[], object], Future[object]]) -> None:
        call, future = job
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(call())
        except BaseException as error:  # handed to the waiting thread
            future.set_exception(error)

    def run(self, call: Callable[[], Result], timeout: float) -> Result:
        """`call()` on the GUI thread, waited for up to `timeout` seconds."""
        if QThread.currentThread() is self._thread:
            return call()
        if self._gone.is_set():
            raise Gone()
        future: Future[Result] = Future()
        self._queued.emit((call, future))
        end = time.monotonic() + timeout
        while True:
            try:
                return future.result(CHECK)
            except FutureTimeout:
                if self._gone.is_set():
                    future.cancel()
                    raise Gone() from None
                if time.monotonic() >= end:
                    future.cancel()
                    raise DriverError(
                        "timeout",
                        f"the app did not answer in {timeout:g} s: its GUI thread is busy",
                    ) from None

    def pause(self, seconds: float) -> None:
        """Waits; on the GUI thread its event loop runs meanwhile."""
        if QThread.currentThread() is self._thread:
            QTest.qWait(round(seconds * 1000))
        else:
            time.sleep(seconds)


class LocalPump:
    """For a driver on the GUI thread itself (pytest-qt): calls run in place and a pause runs
    the event loop."""

    def run(self, call: Callable[[], Result], timeout: float) -> Result:
        """`call()` in place."""
        return call()

    def pause(self, seconds: float) -> None:
        """Runs the event loop for `seconds`."""
        QTest.qWait(max(1, round(seconds * 1000)))
