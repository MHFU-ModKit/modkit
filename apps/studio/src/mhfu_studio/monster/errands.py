# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What goes to the game with a port's own moves worked out (Play in game, Send, Push, Export):
off the GUI thread, one at a time. No toolkit.

Working the moves out takes a minute or two and keeps caches that are one thread's
(`mhfu_port.brain.own.expand`): `POOL`'s, so nothing else in the studio may derive.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from ppsspp_debug import DebuggerError

from mhfu_studio.shell.workers import Task, Workers

Made = TypeVar("Made")

POOL = "derive"
"""The one thread that derives, for the splice of the Brain tab too."""
REFUSED = (LookupError, OSError, ValueError, DebuggerError)
"""What a build or a game refuses with: a message, not a failure of the studio."""


@dataclass(frozen=True)
class Errand(Generic[Made]):
    """`make` and `send` run on the worker, so they take what they need of the document with
    them; `sent` runs on the GUI thread."""

    #: in words, for the status line and the buttons that wait: "sending the hitboxes"
    what: str
    #: how its message starts when it is refused
    failed: str
    #: works out what goes to the game; nothing leaves the studio
    make: Callable[[], Made]
    #: takes it there; what came of it, for the status line
    send: Callable[[Made], str]
    sent: Callable[[], None] = lambda: None


class Errands:
    """The errand under way, if any."""

    def __init__(self) -> None:
        self._now: tuple[Errand[Any], Task[str], threading.Event] | None = None

    @property
    def busy(self) -> str | None:
        """Why the next one has to wait."""
        return None if self._now is None else f"busy: {self._now[0].what}"

    def start(self, workers: Workers, errand: Errand[Any]) -> None:
        assert self._now is None, self.busy
        dropped = threading.Event()

        def run() -> str:
            made = errand.make()
            return "" if dropped.is_set() else errand.send(made)

        self._now = (errand, workers.submit(POOL, errand.what, run), dropped)

    def done(self) -> bool:
        """`take` has something."""
        return self._now is not None and self._now[1].done()

    def take(self) -> str:
        """What came of the errand that is `done`, or why it was refused."""
        assert self._now is not None
        errand, task, _ = self._now
        self._now = None
        try:
            said = task.result()
        except REFUSED as error:
            return f"{errand.failed}: {error}"
        errand.sent()
        return said

    def drop(self) -> str | None:
        """Nobody waits for it any more: what is being worked out goes nowhere. Its `what`."""
        if self._now is None:
            return None
        errand, task, dropped = self._now
        self._now = None
        dropped.set()
        task.cancel()
        return errand.what
