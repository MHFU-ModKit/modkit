# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Guarded writes into game memory: a `Plan` of `Write`s, each behind bytes the game must
already hold, applied all or nothing and read back.

Every guard of every write is read before anything is written; the first that fails refuses
the whole plan (`Refused`). Callers build the plan; this module is the one place that writes it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from mhfu.memory import Memory, Unmapped

__all__ = ["Plan", "Pushed", "Refused", "STALE", "Write", "apply", "failing"]

STALE = "the game does not hold what this plan was built against ({why})"
"""The refusal's text; `{why}` is the first failing guard. A caller passes its own."""


class Refused(ValueError):
    """Why nothing was written."""


@dataclass(frozen=True)
class Write:
    """`data` at `address`, once every guard reads back as given; no write changes a guard."""

    what: str
    address: int
    pieces: tuple[tuple[bytes, str], ...]
    """The bytes in order, each with a label for whoever renders the plan."""
    guards: tuple[tuple[int, bytes], ...] = ()

    @property
    def data(self) -> bytes:
        return b"".join(piece for piece, _ in self.pieces)


@dataclass(frozen=True)
class Plan:
    writes: tuple[Write, ...]
    notes: tuple[str, ...] = ()
    """What the plan left out, and why."""

    @property
    def size(self) -> int:
        return sum(len(write.data) for write in self.writes)


@dataclass
class Pushed:
    plan: Plan
    seconds: float
    """Guards, writes and read-back."""
    mismatched: list[str] = field(default_factory=list)
    """Writes whose read-back is not what was written."""
    where: str = ""

    def describe(self) -> str:
        writes = self.plan.writes
        head = (
            f"pushed {len(writes)} write(s), {self.plan.size} bytes, into "
            f"{self.where or 'the game'}"
            f" in {self.seconds:.2f} s"
        )
        if self.mismatched:
            return f"{head}; read back DIFFERS at {', '.join(self.mismatched)}"
        notes = "".join(f"; {note}" for note in self.plan.notes)
        return f"{head}; read back matches{notes}"


def failing(mem: Memory, writes: tuple[Write, ...]) -> str | None:
    """The first guard that does not hold, in words; None when all do."""
    seen: dict[tuple[int, int], bytes] = {}
    for write in writes:
        for address, want in write.guards:
            key = (address, len(want))
            if key not in seen:
                try:
                    seen[key] = mem.read(address, len(want))
                except Unmapped:
                    seen[key] = b""
            if seen[key] != want:
                got = seen[key].hex().upper() or "nothing"
                return (
                    f"{write.what}: 0x{address:08X} reads {got}, the plan expects "
                    f"{want.hex().upper()}"
                )
    return None


def apply(mem: Memory, plan: Plan, where: str = "", refusal: str = STALE) -> Pushed:
    """Every write of `plan`, all or nothing, then read back; `refusal.format(why=...)` on a
    guard."""
    start_time = time.monotonic()
    why = failing(mem, plan.writes)
    if why is not None:
        raise Refused(refusal.format(why=why))
    for write in plan.writes:
        mem.write(write.address, write.data)
    bad = [
        write.what
        for write in plan.writes
        if mem.read(write.address, len(write.data)) != write.data
    ]
    return Pushed(plan, time.monotonic() - start_time, bad, where)
