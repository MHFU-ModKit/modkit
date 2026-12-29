# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A move's travel curve and code turn as the game holds them, so that what a port's moves module
writes and what `mhfu_live.moves` puts in the game agree. Both go by the move's clock: the clip
frames since its start, and `STEP` for each AI frame the clip stood there blending in. Travel is
cumulative (x, z) every `STEP` in 16-bit samples of `1 / SCALE` world units (struct TRAVEL_SAMPLE),
and as `steer.travel` in that module, 8 hex digits a sample (x, then z). The code turn is the
donor's entity-yaw curve: cumulative YAW units every `STEP`, a signed 16 bits each
(`steer.code_turn`, 4 hex digits a value).

    hex_of([(0, 0), (-2.5, 40)])   # "00000000fff60000..." for the module
    samples([(0, 0), (-2.5, 40)])  # [(0, 0), (-10, 160)] for the game
    turns_hex([0, 3000, -2])       # "00000bb8fffe" for the module
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, get_args

from . import addresses

__all__ = [
    "ALONG",
    "Along",
    "Hold",
    "Lunge",
    "LungePath",
    "NEAR_FRAMES",
    "Near",
    "MOST",
    "MOST_EXTRAS",
    "MOST_SPEEDS",
    "MOST_TURNS",
    "Point",
    "REACH",
    "SCALE",
    "SIGHTS",
    "STEP",
    "Sight",
    "hex_of",
    "parse",
    "parse_turns",
    "path_of",
    "point_at",
    "sample",
    "samples",
    "turn_values",
    "turns_hex",
]

SCALE = int(addresses.STEER_TRAVEL_SCALE)
"""Sample units to a world unit."""
STEP = int(addresses.STEER_KEY_STEP)
"""Clip frames between two samples, and what an AI frame the clip stands still counts."""
MOST = int(addresses.STEER_SAMPLES)
"""Samples one move holds."""
REACH = 0x8000 / SCALE
"""A sample's x and z are within -REACH and REACH (exclusive) world units."""
MOST_TURNS = int(addresses.STEER_TURNS)
"""Code-turn values one move holds."""
MOST_EXTRAS = int(addresses.STEER_EXTRAS)
"""Turns one move holds beside its first."""
MOST_SPEEDS = int(addresses.STEER_SPEEDS)
"""Clip speeds one move holds."""
MOST_SLIDES = int(addresses.STEER_SLIDES)
"""Slides one move holds."""

Point = tuple[float, float]
Hold = Literal["turns", "stands", "only"]
"""Whether a turn goes on while its clip stands at its start blending in: as in its window, not, or
then alone (`STEER_PARAMS.HOLD`, in this order)."""

Along = Literal["start", "facing", "target", "target_z", "faced"]
"""The frame a move's travel is in (`STEER_SPEC.ALONG`): the monster's own as its clip
starts, its own as it turns, or with z along the bearing to the target then; `target_z` keeps only
the world z of that and of the lunge; `faced` is its own before the AI frame's turns, which come
after the travel."""
ALONG: tuple[Along, ...] = get_args(Along)
Sight = Literal["start", "kept", "now", "ahead"]
"""The bearing a lunge goes along (`STEER_LUNGE.SIGHT`): to its target as its clip starts or at
`Lunge.at`, as the clip before it in the chain started, or anew each AI frame; or `ahead`, the
monster's own facing as its clip starts or at `Lunge.at`."""
SIGHTS: tuple[Sight, ...] = get_args(Sight)
"""Each by its number."""


def sample(value: float) -> int:
    """`value` world units as a sample's 16 bits; ValueError past `REACH`."""
    quantized = round(value * SCALE)
    if not -0x8000 <= quantized < 0x8000:
        raise ValueError(f"{value} is past the +-{REACH} a travel sample holds")
    return quantized


def samples(path: Iterable[Point]) -> list[tuple[int, int]]:
    """Each (x, z) of `path` as the game's sample; ValueError past `MOST` or `REACH`."""
    out = [(sample(x), sample(z)) for x, z in path]
    if len(out) > MOST:
        raise ValueError(f"{len(out)} travel samples, a move holds {MOST}")
    return out


def path_of(held: Iterable[tuple[int, int]]) -> tuple[Point, ...]:
    """World units from the game's samples."""
    return tuple((x / SCALE, z / SCALE) for x, z in held)


def turn_values(values: Iterable[int]) -> list[int]:
    """`values`, a code turn's YAW units, as the game holds them; ValueError past `MOST_TURNS` or a
    signed 16 bits."""
    out = list(values)
    if len(out) > MOST_TURNS:
        raise ValueError(f"{len(out)} code-turn values, a move holds {MOST_TURNS}")
    for value in out:
        if not -0x8000 <= value < 0x8000:
            raise ValueError(f"{value} is past the +-32768 YAW units a code-turn value holds")
    return out


def turns_hex(values: Iterable[int]) -> str:
    """A code turn as a moves module's `steer.code_turn`."""
    return "".join(f"{value & 0xFFFF:04x}" for value in turn_values(values))


def parse_turns(text: str) -> tuple[int, ...]:
    """A `steer.code_turn` string's values."""
    if len(text) % 4 or not all(char in "0123456789abcdefABCDEF" for char in text):
        raise ValueError("code_turn is 4 hex digits a value")
    words = [int(text[index : index + 4], 16) for index in range(0, len(text), 4)]
    return tuple(word - 0x10000 if word >= 0x8000 else word for word in words)


def hex_of(path: Iterable[Point]) -> str:
    """`path` as a moves module's `steer.travel`."""
    return "".join(f"{x & 0xFFFF:04x}{z & 0xFFFF:04x}" for x, z in samples(path))


def parse(text: str) -> tuple[Point, ...]:
    """A `steer.travel` string's path."""
    if len(text) % 8 or not all(char in "0123456789abcdefABCDEF" for char in text):
        raise ValueError("travel is 8 hex digits a sample")
    words = [int(text[index : index + 4], 16) for index in range(0, len(text), 4)]
    held = [word - 0x10000 if word >= 0x8000 else word for word in words]
    return path_of(zip(held[0::2], held[1::2], strict=True))


def point_at(path: Sequence[Point], clip_frame: float, start: float = 0) -> Point:
    """The curve at `clip_frame` of a clip that never stood: straight lines between samples `STEP`
    frames apart from `start`, held before the first and after the last; (0, 0) for an empty
    path."""
    if not path:
        return 0.0, 0.0
    position = (clip_frame - start) / STEP
    if position <= 0:
        return path[0]
    if position >= len(path) - 1:
        return path[-1]
    index = int(position)
    fraction = position - index
    (x_start, z_start), (x_end, z_end) = path[index], path[index + 1]
    return x_start + (x_end - x_start) * fraction, z_start + (z_end - z_start) * fraction


@dataclass(frozen=True)
class LungePath:
    """Over the clip frames `window` (lo, hi] a monster travels
    `base + range * min((d - near) / span, 1)` units along the bearing to its target, nothing
    while the target's distance `d` as the clip starts is under `near`; `near`, `span`, `base`
    and `range` are scaled by the monster's size."""

    window: tuple[float, float]
    near: float
    span: float
    base: float
    range: float
    sight: Sight = "start"
    at: float = 0.0
    """Clip frame `d` and the bearing are taken at, as the cursor comes to it; 0: as the clip
    starts."""


@dataclass(frozen=True)
class Lunge(LungePath):
    """`mhfu_steer_lunge_t`: one at whole clip frames."""

    window: tuple[int, int]
    at: int = 0

    def pack(self) -> bytes:
        """struct STEER_LUNGE."""
        fields = addresses.STEER_LUNGE
        assert fields.size
        out = bytearray(fields.size)
        struct.pack_into("<HH", out, fields.LO, *self.window)
        struct.pack_into("<ffff", out, fields.NEAR, self.near, self.span, self.base, self.range)
        struct.pack_into("<HH", out, fields.SIGHT, SIGHTS.index(self.sight), self.at)
        return bytes(out)

    @classmethod
    def unpack(cls, raw: bytes) -> Lunge | None:
        """struct STEER_LUNGE; None where it has no window (its HI is 0)."""
        fields = addresses.STEER_LUNGE
        low, high = struct.unpack_from("<HH", raw, fields.LO)
        near, span, base, rng = struct.unpack_from("<ffff", raw, fields.NEAR)
        sight, at = struct.unpack_from("<HH", raw, fields.SIGHT)
        return cls((low, high), near, span, base, rng, SIGHTS[sight], at) if high else None


NEAR_FRAMES: int = addresses.MOVE.NEAR_FRAMES.count or 0
"""The clip frames a move can end early at (`Near`)."""


@dataclass(frozen=True)
class Near:
    """MOVE.NEAR: the move ends as its clip comes to one of `frames`, in a loop each time round, if
    the target is nearer than `distance`, which is scaled by the monster's size."""

    frames: tuple[int, ...] = ()
    distance: int = 0
    ends: bool = False
    """That ends the pair the move belongs to: what follows it does not play."""
    once: bool = False
    """It is enough that the target was near once while the move played."""
    past: bool = False
    """Or that the monster has gone further than the target was as the clip started."""
    lets_pass: int = 0
    """How many of `frames` it goes on past once the target is near."""
    covers: bool = False
    """It ends at any frame instead, from `frames[0]` on where there is one, once the monster has
    gone `distance`, which may be negative, further than the target was at that frame, without
    one as the clip started."""
    keeps: bool = False
    """With `covers`: that was as the move before it read it, not as this clip started."""

    def pack_into(self, out: bytearray) -> None:
        """Its fields of a struct MOVE."""
        fields = addresses.MOVE
        how = self.ends | self.once << 1 | self.past << 2 | self.covers << 3
        how |= (self.keeps if self.covers else self.lets_pass) << 4
        struct.pack_into("<B", out, fields.NEAR_HOW, how)
        struct.pack_into(f"<{len(self.frames)}H", out, fields.NEAR_FRAMES, *self.frames)
        struct.pack_into("<H", out, fields.NEAR, self.distance & 0xFFFF)

    @classmethod
    def unpack(cls, raw: bytes) -> Near | None:
        """Those of a struct MOVE; None where it holds none."""
        fields = addresses.MOVE
        held = struct.unpack_from(f"<{fields.NEAR_FRAMES.count}H", raw, fields.NEAR_FRAMES)
        frames = tuple(frame for frame in held if frame)
        how = raw[fields.NEAR_HOW]
        (distance,) = struct.unpack_from("<H", raw, fields.NEAR)
        ends, once, past, covers = (bool(how & 1 << bit) for bit in range(4))
        if covers:
            distance -= (distance & 0x8000) << 1
            return cls(frames, distance, ends, covers=True, keeps=bool(how >> 4))
        return cls(frames, distance, ends, once, past, how >> 4) if frames else None
