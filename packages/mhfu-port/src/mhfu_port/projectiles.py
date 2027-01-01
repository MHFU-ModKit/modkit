# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's own projectile kinds: records the framework flies them by (projectile.h), all as the
one kind of the game that no monster fires, so the game's own fly on as they were.

    module(manifest, effect_slots, game)   # what `<port>_moves.lua` carries of them

`mhfu_port.lua` picks the place of each at run time, so two ports of a quest get different ones, and
writes the kind's row of the game's tables, the same for all: it flies, lands and hits as `PLAIN`.
The rest is in the OWN_PROJECTILE: which of the game's kinds it is drawn and ends as (`LOOKS`,
`IMPACTS`), and all that its `ProjectileKind` says.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from mhfu import addresses, hitbox, hitzone
from mhfu.addresses import Address
from mhfu.files import GAME_TASK, Extracted
from mhfu.memory import Image, Memory

from .hit_tables import struck
from .manifest import (
    PATTERNS,
    SPLASHES,
    SWINGS,
    WHITE,
    Hits,
    Impact,
    Look,
    Manifest,
    Projectile,
    ProjectileKind,
    Splash,
    Strike,
    Trail,
    patterns,
    swings,
)

__all__ = [
    "IMPACTS",
    "LOOKS",
    "MESHES",
    "PLACES",
    "drawn",
    "flying",
    "module",
    "numbers",
    "places",
    "variant",
]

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
IMPACTS: dict[Impact, int] = {"none": PLAIN, "snow": 41}
MESHES = 3
"""The meshes of the effect model an own kind and its impact draw at most, but for its own."""


PLACES: int = addresses.OWN_PROJECTILES
"""The OWN_PROJECTILEs of a quest, all its ports together."""
RECORD = 1
"""The attack record the kind's variants start at, one the game has for each: it reads the set of
volumes that one names before the framework writes the kind's own."""

_OWN = struct.Struct(f"<4B4H5f{SWINGS}f{PATTERNS}H2f")
"""An OWN_PROJECTILE up to its splashes."""
_SPLASH = struct.Struct("<I4H")
_TRAIL = struct.Struct("<I3H6B")
_SIZE_ONE = 0x100
"""A splash's or a trail's size of 1."""
_BLENDS, _GLOWS = 1, 2
"""PROJECTILE_TRAIL.BLEND."""
_STRIKE = struct.Struct("<3H")
_AT_NODE = 126
"""The bone of a volume at the node's own position."""
_LIKE_PLAIN = (
    addresses.PROJECTILE_KIND_PARTS,
    addresses.PROJECTILE_KIND_HALF_1,
    addresses.PROJECTILE_KIND_LAST,
    addresses.PROJECTILE_KIND_HALF_3,
    addresses.PROJECTILE_KIND_HALF_4,
    addresses.PROJECTILE_KIND_MESH,
    addresses.PROJECTILE_FRAME_CASES,
)
_STEP = {"s16": 2, "ptr": 4, "f32": 4, "vec3": 12}
_HOST_KIND: dict[Hits, int] = {
    "hit": 2,
    "weak": 1,
    "wind": 6,
    "gale": 5,
    "tremor": 20,
    "quake": 19,
}
"""ATTACK_RECORD.KIND; the last four hold a hunter for 47, 72, 40 and 80 frames, measured."""


def numbers(port_manifest: Manifest) -> dict[str, int]:
    """What a move's row calls each own kind until the game runs: below zero, from -1."""
    return {name: -index for index, name in enumerate(port_manifest.projectile_kinds, 1)}


def variant(port_manifest: Manifest, shot: Projectile) -> int:
    """What the spawn of a move's projectile says beside its kind: which swing or pattern."""
    if isinstance(shot.kind, int):
        return shot.variant
    if shot.strikes:
        return 1 + SPLASHES + patterns(port_manifest, shot.kind).index(shot.strikes)
    if shot.swing:
        return 1 + SPLASHES + swings(port_manifest, shot.kind).index(shot.swing)
    return 0


def drawn(port_manifest: Manifest) -> dict[str, tuple[float, float, float]]:
    """What the game multiplies each effect mesh of an own kind by."""
    return {
        kind.mesh: LOOKS[kind.look].size
        for kind in port_manifest.projectile_kinds.values()
        if kind.mesh is not None
    }


def flying(port_manifest: Manifest) -> dict[str, bool]:
    """The effect meshes the game draws in a colour of its own as they fly, whatever their material
    says, and whether that matters: the scene's light, or how far one has faded out."""
    out = {
        projectile.mesh: True
        for move in port_manifest.moves.values()
        for projectile in move.projectiles
        if projectile.mesh is not None
    }
    for kind in port_manifest.projectile_kinds.values():
        if kind.mesh is not None and not kind.fuse:
            shaded = kind.life > 0 or kind.look == "tumbling"
            out[kind.mesh] = shaded or out.get(kind.mesh, False)
    return out


def _step(table: Address) -> int:
    return _STEP[table.type.partition("[")[0]]


def _most(swing: float, frames: int) -> float:
    """The units a frame a half wave of `frames` has at most that goes `swing` out."""
    return 2 * swing * math.sin(math.pi / (2 * frames))


def tint(port_manifest: Manifest, mesh: str | None) -> int:
    """What an effect mesh is drawn multiplied by, as the GE has it: red in the low byte; white for
    one that has its tint in itself."""
    shown = port_manifest.effect_meshes.get(mesh or "")
    if shown is None or mesh in flying(port_manifest):
        return _red_first(WHITE)
    return _red_first(shown.tint or WHITE)


def _red_first(color: str) -> int:
    return int.from_bytes(bytes.fromhex(color), "little")


def _sizes(shown: Splash | Trail, factor: float) -> tuple[int, int]:
    """Its size at first and at last; `factor`: what the build made the mesh smaller by."""
    start, end = (
        min(0xFFFF, round(size * factor * _SIZE_ONE)) for size in (shown.start, shown.end)
    )
    return start, end


def _trail(
    trail: Trail | None, effect_slots: Mapping[str, int], sizes: Mapping[str, tuple[float, ...]]
) -> bytes:
    """Its PROJECTILE_TRAIL, zeros without one."""
    if trail is None or not trail.life:
        return bytes(_TRAIL.size)
    own = isinstance(trail.mesh, str)
    return _TRAIL.pack(
        _red_first(trail.tint) | max(1, round(trail.opacity * 0xFF)) << 24,
        effect_slots[trail.mesh] if isinstance(trail.mesh, str) else trail.mesh,
        *_sizes(trail, sizes.get(str(trail.mesh), (1.0,))[0] if own else 1.0),
        trail.every,
        trail.life,
        _GLOWS if trail.glow else _BLENDS,
        not own,
        trail.rides,
        trail.faces,
    )


def _pattern(strikes: Sequence[Strike]) -> bytes:
    turn = 0x10000
    rows = [
        (strike.frame, round(strike.angle * turn / 360) % turn, round(strike.distance))
        for strike in strikes
    ]
    return b"".join(_STRIKE.pack(*row) for row in (*rows, (0xFFFF, 0, 0)))


def _mesh(kind: ProjectileKind, game_task: Memory, effect_slots: Mapping[str, int]) -> int:
    if kind.mesh is not None:
        return effect_slots[kind.mesh]
    return game_task.u16(addresses.PROJECTILE_KIND_MESH + 2 * LOOKS[kind.look].kind)


def _own(
    port_manifest: Manifest, name: str, game_task: Memory, effect_slots: Mapping[str, int]
) -> bytes:
    """Its OWN_PROJECTILE, with the patterns behind it."""
    kind, sizes = port_manifest.projectile_kinds[name], drawn(port_manifest)
    most = [_most(swing, kind.swing_frames) for swing in swings(port_manifest, name)]
    behind, starts = b"", []
    for strikes in patterns(port_manifest, name):
        starts.append(addresses.OWN_PROJECTILE.step + len(behind))
        behind += _pattern(strikes)
    hits = kind.fuse + kind.waits
    out = _OWN.pack(
        LOOKS[kind.look].kind,
        IMPACTS[kind.impact],
        kind.fuse,
        kind.turns,
        hits + kind.lasts - 1 if kind.fuse else kind.life,
        hits,
        _mesh(kind, game_task, effect_slots),
        (kind.fuse if kind.mesh else 0) if kind.fuse else kind.swing_frames,
        kind.speed,
        kind.gravity,
        *(kind.offset or (0.0, 0.0, 0.0)),
        *most,
        *[0.0] * (SWINGS - len(most)),
        *starts,
        *[0] * (PATTERNS - len(starts)),
        kind.height,
        kind.hover,
    )
    for splash in kind.splashes:
        out += _SPLASH.pack(
            tint(port_manifest, splash.mesh) | splash.frames << 24,
            effect_slots[splash.mesh],
            *_sizes(splash, sizes.get(splash.mesh, (1.0,))[0]),
            0,
        )
    out = out.ljust(addresses.OWN_PROJECTILE.TRAIL, b"\0")
    out += _trail(kind.trail, effect_slots, sizes)
    out += struct.pack("<I", tint(port_manifest, kind.mesh))
    sphere = hitzone.pack(_AT_NODE, 0, 1, 0, 0, kind.radius, (0.0, 0.0, 0.0))
    out += _record(kind, game_task) + sphere
    return out + hitzone.SENTINEL[: addresses.OWN_PROJECTILE.step - len(out)] + behind


def places(port_manifest: Manifest) -> int:
    """How many of the `PLACES` the port's kinds take."""
    step = addresses.OWN_PROJECTILE.step
    behind = [
        sum(_STRIKE.size * (len(strikes) + 1) for strikes in patterns(port_manifest, name))
        for name in port_manifest.projectile_kinds
    ]
    return sum(1 + math.ceil(size / step) for size in behind)


def _record(kind: ProjectileKind, game_task: Memory) -> bytes:
    step = addresses.ATTACK_RECORD.step
    (number,) = struct.unpack(
        "<h", game_task.read(addresses.PROJECTILE_KIND_RECORD + 2 * RECORD_LIKE, 2)
    )
    image = Image(game_task.read(addresses.PROJECTILE_RECORDS + step * number, step), 0)
    record = hitbox.Attack(image, 0, 0)
    record.lead, record.active, record.power = 0, kind.lasts, kind.power
    record.kind = _HOST_KIND[kind.hits]
    return struck(record.raw, kind.blow)


def _cells(game_task: Memory) -> str:
    """The kind's row as `address bytes` in hex."""

    def like(table: Address, number: int) -> bytes:
        return game_task.read(table + _step(table) * number, _step(table))

    row = {table: like(table, PLAIN) for table in _LIKE_PLAIN}
    row[addresses.PROJECTILE_HIT_CASES] = like(addresses.PROJECTILE_HIT_CASES, BURSTS)
    row[addresses.PROJECTILE_KIND_RECORD] = struct.pack("<h", RECORD)
    row[addresses.PROJECTILE_KIND_SPEED] = struct.pack("<f", 1.0)
    row[addresses.PROJECTILE_KIND_GRAVITY] = struct.pack("<f", 0.0)
    row[addresses.PROJECTILE_KIND_START] = struct.pack("<3f", 0.0, 0.0, 0.0)
    kind = addresses.OWN_PROJECTILE_KIND
    return ",".join(f"{table + _step(table) * kind:x} {data.hex()}" for table, data in row.items())


def module(
    port_manifest: Manifest, effect_slots: Mapping[str, int], game: Extracted
) -> dict[str, Any] | None:
    """The own kinds as `mhfu_port.lua` writes them; None without one."""
    if not port_manifest.projectile_kinds:
        return None
    game_task = game.overlay(GAME_TASK)
    return {
        "step": addresses.OWN_PROJECTILE.step,
        "cells": _cells(game_task),
        "kinds": [
            {"name": name, "own": _own(port_manifest, name, game_task, effect_slots).hex()}
            for name in port_manifest.projectile_kinds
        ],
    }
