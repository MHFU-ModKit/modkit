# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Play in game: an executor entry held on the running game's big monster by the framework's
`cli_bridge.lua`, through `mhfu_live.clips`, which restarts an idle monster's action so the
entry shows at once."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from mhfu import inject
from mhfu.memory import Memory
from mhfu.structs import Game, port_monsters
from mhfu_live import clips
from mhfu_live.clips import Played
from mhfu_live.session import Session
from mhfu_live.survival import BIG_MONSTER_VTABLES

__all__ = ["Held", "attached", "force", "release", "target"]


@dataclass(frozen=True)
class Held:
    slot: int
    """The monster's registry slot."""
    played: Played

    def says(self) -> str:
        """How many body parts play the entry, for the status line."""
        took = sum(part.taken and part.resolved for part in self.played.parts)
        how = f"{took} of {len(self.played.parts)} body parts play it"
        if not self.played.dispatched:
            how = "the monster has not taken it yet"
        return f"anim {self.played.entry} held on monster {self.slot} until Release: {how}"


@contextmanager
def attached(timeout: float = 3.0) -> Iterator[Session]:
    """The running game: `$MHFU_LANE`'s PPSSPP, else the one on this machine."""
    session = Session.attach(inject.debugger_port(), timeout=timeout, wait_for_game=False)
    try:
        yield session
    finally:
        session.close()


def target(mem: Memory, species: int | None) -> int:
    """The registry slot of the big monster to hold: the first of the port on `species`
    (`port_monsters`), else the first of a known big-monster class."""
    found = sorted(Game(mem).monsters().items())
    ports = [] if species is None else port_monsters((entity for _, entity in found), species)
    big = [entity for _, entity in found if entity.vtable in BIG_MONSTER_VTABLES]
    for wanted in (ports, big):
        slot = next((slot_index for slot_index, entry in found if entry in wanted), None)
        if slot is not None:
            return slot
    raise LookupError("no big monster in the entity registry: is a quest with it running?")


def force(session: Session, entry: int, species: int | None) -> Held:
    """Holds executor entry `entry` until `release`, and what each body part then plays."""
    slot = target(session.mem, species)
    return Held(slot, clips.play(session, entry, slot=slot, link=clips.bridge(session)))


def release(session: Session, species: int | None) -> tuple[int, bool]:
    """Ends the hold: the slot, and whether the script acked."""
    slot = target(session.mem, species)
    return slot, clips.release(session, slot, clips.bridge(session))
