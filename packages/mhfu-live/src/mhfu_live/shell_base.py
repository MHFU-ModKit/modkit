# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the shell and its command modules share: the error, the tables, the entity view."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Sequence

from mhfu import addresses
from mhfu.structs import Entity

__all__ = ["CommandError", "FREEZE_BITS", "Monster", "Poller", "SCENES", "integer", "table", "vec"]

FREEZE_BITS = 0x10100
"""ENTITY.FREEZE_GATE bits that halt the AI tick."""


class CommandError(Exception):
    """A failure shown to the user as one line."""


SCENES = {
    int(address): name
    for name, address in addresses.table().addresses.items()
    if name.startswith("SCENE_")
}


class Monster(Entity):
    """An entity as the shell reads it."""

    @property
    def frozen(self) -> bool:
        return bool(self.freeze_gate & FREEZE_BITS)


class Poller:
    """Calls `tick` every `period` seconds on a daemon thread until `stop`; the first exception
    ends it and is kept in `error`. The debugger client may be shared between threads."""

    def __init__(self, tick: Callable[[], None], period: float) -> None:
        self.tick = tick
        self.period = period
        self.error: Exception | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as error:
                self.error = error
                return
            self._stop.wait(self.period)

    def stop(self) -> None:
        """End the thread and wait for it."""
        self._stop.set()
        self._thread.join()


def table(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """`rows` as aligned columns under `headers`."""
    cells = [list(headers), *([str(cell) for cell in row] for row in rows)]
    widths = [max(len(row[column]) for row in cells) for column in range(len(headers))]
    lines = [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in cells
    ]
    lines.insert(1, "  ".join("-" * width for width in widths))
    return "\n".join(lines)


def integer(text: str) -> int:
    """An argparse type: decimal, 0x.., 0b.. or negative."""
    return int(text, 0)


def vec(vector: Sequence[float]) -> str:
    """`(x, y, z)` to one decimal."""
    return "(" + ", ".join(f"{component:.1f}" for component in vector) + ")"
