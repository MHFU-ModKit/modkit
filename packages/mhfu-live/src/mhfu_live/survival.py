# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Keeping a scripted run alive: the quest clock, the player's HP, calm big monsters, and no
small ones.

These are debugger writes, not play: a guarded run shows that a route exists, not that a hunter
survives it. Calming beats healing, because a big monster knocks the player down and drags him
and a tumbled walk makes no progress at any HP. A species sight radius of 1 delays a new notice
(another sense still raises AWARENESS) and a zero ENGAGE drops the aggro already there. Small
monsters shove a hunter standing still, so a test culls them.
"""

from __future__ import annotations

import math
import struct
import threading
from collections.abc import Callable, Collection, Iterable
from types import TracebackType

from mhfu import addresses
from mhfu.structs import NO_SIGHT, Entity
from ppsspp_debug import DebuggerError, Disconnected

from mhfu_live.session import Session

__all__ = [
    "BIG_MONSTER_VTABLES",
    "FULL_TIMER",
    "Guard",
    "big_monsters",
    "calm",
    "cull",
    "hold_timer",
    "is_big",
    "top_up_hp",
    "top_up_sharpness",
]

FULL_TIMER = 90000  # quest frames at 30 Hz, 50 minutes, what a new quest starts with
BIG_MONSTER_VTABLES = frozenset({addresses.TIGREX_VTABLE})


def big_monsters(session: Session, vtables: Collection[int] = BIG_MONSTER_VTABLES) -> list[Entity]:
    """Registry entities whose class is one of `vtables`."""
    return [entity for entity in session.game.monsters().values() if entity.vtable in vtables]


def is_big(entity: Entity, targets: Collection[int]) -> bool:
    """A quest target's species (`Quest.target_species`) or a known big-monster class."""
    return entity.species in targets or entity.vtable in BIG_MONSTER_VTABLES


def cull(session: Session) -> int:
    """Zero the HP of every living small monster in the player's section; how many."""
    targets, area = session.game.quest.target_species - {0}, session.game.area_index
    small = [entity for entity in session.game.monsters().values() if not is_big(entity, targets)]
    found = [entity for entity in small if entity.section == area and entity.health > 0]
    for entity in found:
        entity.health = 0
    return len(found)


def hold_timer(session: Session, frames: int = FULL_TIMER) -> None:
    """Set the quest clock; both cells, or the second one runs on."""
    session.game.quest.timer = frames
    session.game.quest_timer_mirror = frames


def top_up_sharpness(session: Session) -> None:
    """Set the weapon's current sharpness to its ceiling."""
    mem = session.mem
    mem.write(addresses.SHARPNESS, struct.pack("<H", mem.u16(addresses.SHARPNESS_MAX)))


def top_up_hp(session: Session, health: int = 100) -> None:
    player = session.game.player
    player.hp_cap = health
    player.health = health


def calm(session: Session, monsters: Iterable[Entity]) -> None:
    """Blind each monster's species and zero each monster's ENGAGE."""
    monsters = list(monsters)
    for species in {monster.species for monster in monsters}:
        session.game.species(species).sight_radii = NO_SIGHT
    for monster in monsters:
        monster.engage = 0.0


class Guard:
    """Holds the clock, the player's HP, calm big monsters and culled small ones from a thread.

        with survival.Guard(s) as guard:
            ...
        print(guard.report())

    `health=None` leaves HP alone, the honest setting when the question is whether a hunter
    survives.
    The writes are blind: reading first only delays the one write that must not be late.
    Without the thread, `once` makes one pass at a moment of the caller's (a lockstep run's
    frame-seam stops).
    """

    def __init__(
        self,
        session: Session,
        *,
        health: int | None = 100,
        timer: bool = True,
        calm_monsters: bool = True,
        cull_small: bool = False,
        tick: float = 0.5,
        rescan: float = 4.0,
        timer_every: float = 15.0,
        timer_frames: int = FULL_TIMER,
        sharpness: bool = False,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.session = session
        self.health = health
        self.timer = timer
        self.calm_monsters = calm_monsters
        self.cull_small = cull_small
        self.tick = tick
        self.rescan = rescan
        self.timer_every = timer_every
        self.timer_frames = timer_frames
        self.sharpness = sharpness
        self.log = log or (lambda _: None)
        self.monsters: list[Entity] = []
        self.hp_writes = 0
        self.culled = 0
        self._next_timer = self._next_rescan = -math.inf
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Guard:
        self._next_timer = self._next_rescan = -math.inf
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="mhfu-guard", daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def once(self, now: float) -> None:
        """One pass of the writes at `now`, seconds on the caller's clock, which spaces the
        clock hold and the monster rescan."""
        if self.timer and now >= self._next_timer:
            hold_timer(self.session, self.timer_frames)
            self._next_timer = now + self.timer_every
        if self.calm_monsters and now >= self._next_rescan:
            found = big_monsters(self.session)
            if [monster.base for monster in found] != [monster.base for monster in self.monsters]:
                self.log(f"guard: big monsters {[hex(monster.base) for monster in found]}")
                self.monsters = found
            self._next_rescan = now + self.rescan
        if self.calm_monsters:
            calm(self.session, self.monsters)
        if self.cull_small:
            self.culled += cull(self.session)
        if self.sharpness:
            top_up_sharpness(self.session)
        if self.health is not None:
            top_up_hp(self.session, self.health)
            self.hp_writes += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.once(self.session.now())
            except Disconnected:
                return
            except (DebuggerError, TimeoutError) as error:
                self.log(f"guard: {error}")
            self._stop.wait(self.tick)

    def report(self) -> str:
        held = []
        if self.health is not None:
            held.append(f"hp pinned at {self.health} ({self.hp_writes} writes)")
        if self.timer:
            held.append("clock held")
        if self.sharpness:
            held.append("sharpness held")
        if self.calm_monsters:
            held.append(f"{len(self.monsters)} big monster(s) calmed")
        if self.cull_small:
            held.append(f"{self.culled} small monster(s) culled")
        return "guard: " + (", ".join(held) or "nothing held")
