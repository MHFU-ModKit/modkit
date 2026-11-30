# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's monster events (`framework/include/mhfu/monster_events.h`) read from its block:
the ring the move player's step writes each AI frame, before the registry poll raises the records
to mods. Reading does not consume them.

    with Rig.attach() as rig:
        head, found = read(rig.session)                 # the ring's last records
        for ev in follow(rig.session, 30.0): print(ev)  # what happens in the next 30 s
        state(rig.session.mem, monster)                 # noticed, in combat, its notice running

The block is found through the move player's (MOVE_STATE.EVENTS), which cli_bridge.lua publishes:
a cold boot with the framework and the bridge (`mhfu move ride`).
"""

from __future__ import annotations

import struct
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from mhfu import addresses
from mhfu.memory import Memory

from mhfu_live.session import Session

__all__ = ["Event", "KINDS", "State", "follow", "read", "state"]

KINDS: tuple[str, ...] = addresses.MONSTER_EVENT_KIND.names
"""MONSTER_EVENT.KIND 1.. in order: the names Lua and a port's manifest use."""
NO_PART = 0xFF
DEAD = 5
"""ENTITY.MAIN_STATE of a dead monster."""
_RECORD = struct.Struct("<IIIBBBBH2x")


@dataclass(frozen=True)
class Event:
    kind: str
    entity: int
    frame: int
    """The monster's AI frame the change was seen in."""
    usec: int
    """The emulated clock then, cut to 32 bits."""
    pair: tuple[int, int]
    part: int | None
    data: int

    def __str__(self) -> str:
        part = "" if self.part is None else f" part {self.part}"
        main, sub = self.pair
        return (
            f"{self.kind:<15} 0x{self.entity:08X} frame {self.frame} ({main},{sub})"
            f"{part} data 0x{self.data:X}"
        )


def unpack(raw: bytes) -> Event:
    """One MONSTER_EVENT record."""
    entity, frame, usec, kind, part, main, sub, data = _RECORD.unpack_from(raw)
    name = KINDS[kind - 1] if 1 <= kind <= len(KINDS) else f"kind {kind}"
    return Event(name, entity, frame, usec, (main, sub), None if part == NO_PART else part, data)


@dataclass(frozen=True)
class State:
    """A big monster now, as `mhfu.monster_state` gives it to a mod."""

    aware: bool
    """It noticed the player: the player's ENTITY.AWARE bit."""
    combat: bool | None
    """The player's yellow eye is on for it, as the events step judged it in its last AI frame;
    None for a monster the step does not follow."""
    noticing: bool
    """Aware with COMBAT_MODE still 0: its notice runs, and a move asked now waits unless forced."""
    dead: bool
    severed: bool
    pair: tuple[int, int]
    flinched: int
    """ENTITY.FLINCH_MASK: the parts that flinched this AI frame."""
    broken: int


def state(mem: Memory, entity: int) -> State:
    """`entity`'s state; its combat from the events step's watch (MONSTER_WATCH.COMBAT)."""
    entity_bytes = mem.read(entity, addresses.ENTITY.size or 0x800)
    bit = 1 << (mem.u16(addresses.PLAYER_ENTITY + addresses.ENTITY.HUNTER_INDEX) & 7)
    main, sub = entity_bytes[addresses.ENTITY.MAIN_STATE], entity_bytes[addresses.ENTITY.SUB_STATE]
    aware, dead = bool(entity_bytes[addresses.ENTITY.AWARE] & bit), main == DEAD
    combat = None
    try:
        address = block(mem)
    except ConnectionError:
        address = 0
    watch, watch_count = addresses.MONSTER_WATCH, addresses.MONSTER_EVENTS.WATCH.count or 0
    for index in range(watch_count if address else 0):
        row = address + addresses.MONSTER_EVENTS.WATCH + index * (watch.size or 0)
        if mem.u32(row + watch.ENTITY) == entity:
            combat = bool(mem.u8(row + watch.COMBAT))
    return State(
        aware,
        combat,
        aware and not entity_bytes[addresses.ENTITY.COMBAT_MODE] and not dead,
        dead,
        bool(entity_bytes[addresses.ENTITY.SEVERED] & 1),
        (main, sub),
        entity_bytes[addresses.ENTITY.FLINCH_MASK],
        struct.unpack_from("<H", entity_bytes, addresses.ENTITY.BROKEN)[0],
    )


def block(mem: Memory) -> int:
    """The MONSTER_EVENTS block, through the move player's block cli_bridge.lua published."""
    moves = mem.u32(addresses.CLI_BRIDGE_BLOCK + addresses.CLI_BRIDGE.MOVE_STATE)
    address = mem.u32(moves + addresses.MOVE_STATE.EVENTS) if moves else 0
    if not address:
        raise ConnectionError("no monster-event block: cold boot the framework and the bridge")
    return address


def read(
    mem: Memory, since: int | None = None, address: int | None = None
) -> tuple[int, list[Event]]:
    """HEAD and the records from `since` (default: as far back as the ring holds) to it."""
    address = block(mem) if address is None else address
    head = mem.u32(address + addresses.MONSTER_EVENTS.HEAD)
    ring = addresses.MONSTER_EVENTS.RING
    capacity, size = ring.count or 0, addresses.MONSTER_EVENT.size or 0
    first = max(head - capacity, 0 if since is None else since)
    out = [
        unpack(mem.read(address + ring + (index % capacity) * size, size))
        for index in range(first, head)
    ]
    return head, out


def follow(
    session: Session, seconds: float, poll: float = 0.25, log: Callable[[Event], None] | None = None
) -> Iterator[Event]:
    """The records written in the next `seconds`, as they come."""
    address = block(session.mem)
    head, _ = read(session.mem, address=address)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(poll)
        head, found = read(session.mem, head, address)
        for event in found:
            if log:
                log(event)
            yield event
