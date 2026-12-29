# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's own projectile kinds: rows of the game's tables by kind, written over kinds that no
monster fires, so the game's own fly on as they were.

    module(manifest, effect_slots, game)   # what `<port>_moves.lua` carries of them

`mhfu_port.lua` picks the place of each at run time, so two ports of a quest get different ones,
and writes the cells there: all of a row is read by kind number at the moment it is used. A row
draws as one of the game's kinds does (`LOOKS`), flies, lands and hits as `PLAIN`, and takes speed,
gravity, power and reach from its `ProjectileKind`. What it does where it ends is one of the
game's kinds too (`IMPACTS`), whose code asks for the kind number again: `_stub` tells it that one.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from typing import Any, NamedTuple

from mhfu import addresses, hitbox, hitzone
from mhfu.addresses import Address
from mhfu.files import GAME_TASK, Extracted
from mhfu.memory import Image, Memory

from .manifest import Impact, Look, Manifest, ProjectileKind

__all__ = ["IMPACTS", "LOOKS", "MESHES", "PLACES", "drawn", "module", "numbers"]

PLAIN = 17
"""The game's kind an own one behaves as: gravity, ends on floor, wall and hunter."""
BURSTS = 0
"""The kind whose hit on a hunter plays the impact too, where PLAIN's only ends."""
RECORD_LIKE = 34
"""The kind whose attack record it starts from: a blow without element or status."""


class Drawn(NamedTuple):
    """How one of the game's kinds draws."""

    kind: int
    size: tuple[float, float, float]
    """What its code multiplies the mesh by."""


LOOKS: dict[Look, Drawn] = {
    "still": Drawn(PLAIN, (1.0, 1.0, 1.0)),
    "tumbling": Drawn(34, (3.0, 3.0, 3.0)),
}
IMPACTS: dict[Impact, int] = {"none": PLAIN, "snow": 34}
MESHES = 3
"""The meshes of the effect model an own kind and its impact draw at most, but for its own."""


class Place(NamedTuple):
    """What of the game's an own kind takes: a kind nothing spawns, with an attack record and a
    pointer to a volume set that nothing else uses."""

    kind: int
    record: int
    set: int


_FIRST_SET = (addresses.PROJECTILE_RECORDS - addresses.PROJECTILE_SETS) // 4
"""The records start where the sets' pointers end, and the first is unused: room for six more."""
PLACES = tuple(
    Place(kind, record, _FIRST_SET + index)
    for index, (kind, record) in enumerate(((14, 47), (29, 68)))
)
"""The kinds no monster fires that are drawn: code of the game that no table steers never shows
kind 10, and draws 20 and 35 without the shooter's model and 37 in part."""

_VOLUMES = 2 * hitzone.STRIDE
"""A place's part of the block: one sphere and the sentinel."""
_STUBS = _VOLUMES * len(PLACES)
"""Where the code starts: a burst each of IMPACTS, then a drawing each of LOOKS."""
_BURST = struct.Struct("<4I")
_DRAW = struct.Struct("<5I")
_BLOCK = _STUBS + _BURST.size * len(IMPACTS) + _DRAW.size * len(LOOKS)
_AT_NODE = 126
"""The bone of a volume at the node's own position."""
_DRAWN = (
    addresses.PROJECTILE_KIND_PARTS,
    addresses.PROJECTILE_KIND_HALF_1,
    addresses.PROJECTILE_KIND_LAST,
    addresses.PROJECTILE_KIND_HALF_3,
    addresses.PROJECTILE_KIND_HALF_4,
    addresses.PROJECTILE_KIND_MESH,
    addresses.PROJECTILE_INIT_CASES,
    addresses.PROJECTILE_SPIN_CASES,
)
_PLAYED = (
    addresses.PROJECTILE_MOTION_CASES,
    addresses.PROJECTILE_FRAME_CASES,
    addresses.PROJECTILE_LAND_CASES,
)
_STEP = {"s16": 2, "ptr": 4, "f32": 4, "vec3": 12}
_HOST_KIND = {"hit": 2, "weak": 1}


def numbers(port_manifest: Manifest) -> dict[str, int]:
    """What a move's row calls each own kind until the game runs: below zero, from -1."""
    return {name: -index for index, name in enumerate(port_manifest.projectile_kinds, 1)}


def drawn(port_manifest: Manifest) -> dict[str, tuple[float, float, float]]:
    """What the game multiplies each effect mesh of an own kind by."""
    return {
        kind.mesh: LOOKS[kind.look].size
        for kind in port_manifest.projectile_kinds.values()
        if kind.mesh is not None
    }


def _step(table: Address) -> int:
    return _STEP[table.type.partition("[")[0]]


def _jump(case: int) -> int:
    return 0x08000000 | (case >> 2 & 0x03FF_FFFF)  # noaddr: code


def _burst(number: int, case: int) -> bytes:
    """Code that makes the node ($s1) one of the game's kind `number` and goes on at its `case`."""
    set_number, store = 0x24080000 | number, 0xA228000D  # noaddr: code
    return _BURST.pack(set_number, store, _jump(case), 0)


def _draw(case: int) -> bytes:
    """Code that draws by the game's `case` without the shadow: job ($s3) 1, which only some kinds
    keep on the ground, becomes 2, for which the case draws nothing."""
    number, is_set, double, store = 0x8E620010, 0x0002102B, 0x00021040, 0xAE620010  # noaddr: code
    return _DRAW.pack(number, is_set, double, _jump(case), store)


def _record(kind: ProjectileKind, like: bytes) -> bytes:
    """Its volume set is the place's, which the runtime fills in."""
    image = Image(like, 0)
    record = hitbox.Attack(image, 0, 0)
    record.lead, record.unknown_01, record.power = 0, kind.lasts, kind.power
    record.kind = _HOST_KIND[kind.hits]
    return record.raw


def _cells(kind: ProjectileKind, game_task: Memory, effect_slots: Mapping[str, int]) -> str:
    """Its row as `table step bytes` in hex, decimal and hex: they go to table + step * the kind."""

    def like(table: Address, number: int) -> bytes:
        return game_task.read(table + _step(table) * number, _step(table))

    row = {table: like(table, LOOKS[kind.look].kind) for table in _DRAWN}
    row |= {table: like(table, PLAIN) for table in _PLAYED}
    row[addresses.PROJECTILE_HIT_CASES] = like(addresses.PROJECTILE_HIT_CASES, BURSTS)
    if kind.mesh is not None:
        row[addresses.PROJECTILE_KIND_MESH] = struct.pack("<h", effect_slots[kind.mesh])
    row[addresses.PROJECTILE_KIND_SPEED] = struct.pack("<f", kind.speed)
    row[addresses.PROJECTILE_KIND_GRAVITY] = struct.pack("<f", kind.gravity)
    row[addresses.PROJECTILE_KIND_START] = struct.pack("<3f", *(kind.offset or (0.0, 0.0, 0.0)))
    return ",".join(f"{int(table):x} {_step(table)} {data.hex()}" for table, data in row.items())


def module(
    port_manifest: Manifest, effect_slots: Mapping[str, int], game: Extracted
) -> dict[str, Any] | None:
    """The own kinds as `mhfu_port.lua` writes them; None without one."""
    if not port_manifest.projectile_kinds:
        return None
    game_task = game.overlay(GAME_TASK)
    step = addresses.ATTACK_RECORD.step
    records = int(addresses.PROJECTILE_RECORDS)
    (number,) = struct.unpack(
        "<h", game_task.read(addresses.PROJECTILE_KIND_RECORD + 2 * RECORD_LIKE, 2)
    )
    like = game_task.read(records + step * number, step)
    impacts = int(addresses.PROJECTILE_IMPACT_CASES)
    draws = int(addresses.PROJECTILE_DRAW_CASES)
    drawings = _STUBS + _BURST.size * len(IMPACTS)
    kinds = []
    for name, kind in port_manifest.projectile_kinds.items():
        sphere = hitzone.pack(_AT_NODE, 0, 1, 0, 0, kind.radius, (0.0, 0.0, 0.0))
        kinds.append(
            {
                "name": name,
                "cells": _cells(kind, game_task, effect_slots),
                "record": _record(kind, like).hex(),
                "volumes": (sphere + hitzone.SENTINEL).hex(),
                "code": [
                    [impacts, _STUBS + _BURST.size * list(IMPACTS).index(kind.impact)],
                    [draws, drawings + _DRAW.size * list(LOOKS).index(kind.look)],
                ],
            }
        )
    code = [_burst(native, game_task.u32(impacts + 4 * native)) for native in IMPACTS.values()]
    code += [_draw(game_task.u32(draws + 4 * look.kind)) for look in LOOKS.values()]
    return {
        "size": _BLOCK,
        "places": [list(place) for place in PLACES],
        "records": [records, step, int(addresses.ATTACK_RECORD.VOLUME_SET)],
        "sets": int(addresses.PROJECTILE_SETS),
        "code": [_STUBS, b"".join(code).hex()],
        "kinds": kinds,
    }
