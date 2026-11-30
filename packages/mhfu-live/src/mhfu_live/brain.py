# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's brain rules, read from game memory: how often each rule has fired.

`locate` finds em_vhook's config block by its `EM_CFG.CANARY` word (the block moves with the PRX
build), `read` takes the rules in one request. Slot k is `mhfu_port.behaviour.compile(manifest)[k]`;
counters restart with each quest. Read about once a second: a request stops the emulator for ms.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from mhfu import addresses
from mhfu.memory import Memory, Unmapped

__all__ = [
    "Brain",
    "CANARY",
    "CHUNK",
    "NO_PLAY",
    "RAGE_OFF",
    "RAGE_ON",
    "Reader",
    "Slot",
    "UNLIMITED",
    "WINDOW",
    "fire_signal",
    "locate",
    "read",
    "set_rage",
]

CANARY = 0x5645484B
"""`EM_CFG.CANARY`'s value: 'VEHK' (em_vhook.cpp CFG_CANARY_VAL)."""
UNLIMITED = 0xFFFFFFFF
"""`Slot.left` of a standing rule."""
NO_PLAY = 0x04
"""`EM_RULE.FLAGS` bit: the rule plays nothing and only applies its effects."""
RAGE_ON, RAGE_OFF = 1, 2
"""`EM_BOARD.RAGE`: a request for the brain's next AI frame, which clears it."""
CHUNK = 0x40000
"""Bytes per request while scanning."""
WINDOW = 0x200000
"""The scan's first window above `FRAMEWORK_PRX`, where the block sits."""


class Reader(Protocol):
    """What `locate` and `read` need of a session: its memory."""

    @property
    def mem(self) -> Memory: ...


@dataclass(frozen=True)
class Slot:
    index: int
    event: int
    """The monster event that fires it (`MONSTER_EVENT_KIND` number); 0 for none."""
    signal: int
    """The board signal that fires it; -1 for none."""
    plays: bool
    """False for a rule that only applies its effects."""
    min_frames: int
    cooldown: int
    fired: int
    left: int
    """Fires left: `UNLIMITED` for a standing rule, 0 once spent."""
    last_fire: int
    """The AI tick of the last fire."""


@dataclass(frozen=True)
class Brain:
    config_address: int
    ticks: int
    """AI ticks since the quest began."""
    slots: tuple[Slot, ...]


def _scan(mem: Memory, low: int, high: int) -> Iterator[int]:
    """Blocks with the canary in [lo, hi); the word is aligned, so no chunk splits it."""
    word = struct.pack("<I", CANARY)
    for address in range(low, high, CHUNK):
        try:
            raw = mem.read(address, min(CHUNK, high - address))
        except Unmapped:
            continue
        position = raw.find(word)
        while position >= 0:
            if (address + position) % 4 == 0:
                yield address + position - addresses.EM_CFG.CANARY
            position = raw.find(word, position + 1)


def _live(mem: Memory, entity: int) -> bool:
    """A monster in the entity registry (past slot 0)."""
    registry = addresses.ENTITY_REGISTRY
    ptrs = struct.unpack(f"<{registry.count}I", mem.read(registry, 4 * (registry.count or 0)))
    return entity != 0 and entity in ptrs[1:]


def _board() -> int | None:
    """The board's ENTITY word in the block; None for a build with no board."""
    structs = addresses.table().structs
    if "EM_BLOCK" not in structs or "EM_BOARD" not in structs:
        return None
    return int(addresses.EM_BLOCK.BOARD) + int(addresses.EM_BOARD.ENTITY)


def _owned(mem: Memory, config_address: int) -> bool:
    """The board's monster is live; true for a build with no board."""
    address = _board()
    return address is None or _live(mem, mem.u32(config_address + address))


def locate(reader: Reader) -> int | None:
    """The config block's address, or None until a wrapped monster has taken its first AI step.
    Scans the window above the PRX, then user RAM (~1 s): cache the answer."""
    mem = reader.mem
    first = int(addresses.FRAMEWORK_PRX)
    seen = False
    for low, high in (
        (first, first + WINDOW),
        (int(addresses.USER_RAM), int(addresses.USER_RAM_END)),
    ):
        for config_address in _scan(mem, low, high):
            seen = True
            if _owned(mem, config_address):
                return config_address
        if seen:  # the block is there: a scan of the rest would find no other
            return None
    return None


def read(reader: Reader, config_address: int) -> Brain:
    """The block's tick count and rules, in one request."""
    rules = addresses.EM_CFG.RULES
    rule_count, size = rules.count or 0, addresses.EM_RULE.step
    raw = reader.mem.read(config_address, int(rules) + rule_count * size)
    (ticks,) = struct.unpack_from("<I", raw, addresses.EM_CFG.AI_TICKS)
    slots = []
    for index in range(rule_count):
        slot = _decode(index, raw[int(rules) + index * size : int(rules) + (index + 1) * size])
        if slot is not None:
            slots.append(slot)
    return Brain(config_address, ticks, tuple(slots))


def _decode(index: int, record: bytes) -> Slot | None:
    """None for a slot nothing is installed in."""
    rule = addresses.EM_RULE
    left, fired, last = struct.unpack_from("<3I", record, rule.LEFT)
    event = record[rule.ON]
    signal_at = getattr(rule, "SIGNAL", None)
    signal = record[signal_at] - 1 if signal_at is not None and record[signal_at] else -1
    triggered = bool(record[rule.FROM_MASK] or record[rule.FROM_MOVE] or event or signal >= 0)
    if not (triggered or fired):
        return None
    (min_frames,) = struct.unpack_from("<I", record, rule.MIN_FRAMES)
    (cooldown,) = struct.unpack_from("<I", record, rule.COOLDOWN)
    return Slot(
        index,
        event,
        signal,
        not record[rule.FLAGS] & NO_PLAY,
        min_frames,
        cooldown,
        fired,
        left,
        last,
    )


def _board_at(config_address: int, field: int) -> int:
    return config_address + int(addresses.EM_BLOCK.BOARD) + field


def fire_signal(reader: Reader, config_address: int, index: int) -> None:
    """Raises board signal `index` (its place in `behaviour.signals`), as Lua's `em_signal` does;
    the brain clears it as it fires the rules."""
    signal_count = addresses.EM_BOARD.SIGNALS.count or 0
    if not 0 <= index < signal_count:
        raise ValueError(f"signal {index}: the board holds {signal_count}")
    reader.mem.write_u8(_board_at(config_address, int(addresses.EM_BOARD.SIGNALS)) + index, 1)


def set_rage(reader: Reader, config_address: int, enraged: bool) -> None:
    """Requests rage (calm if not `enraged`) for the brain's next AI frame, as Lua's `em_rage` does.
    A no-op while no monster is wrapped; it enrages with a roar and calms only while enraged."""
    reader.mem.write_u8(
        _board_at(config_address, int(addresses.EM_BOARD.RAGE)), RAGE_ON if enraged else RAGE_OFF
    )
