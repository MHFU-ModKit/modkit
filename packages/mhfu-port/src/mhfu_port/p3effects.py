# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What an MHP3rd effect shows and leaves behind time after time: the emitters of the effect
package, entry `PACKAGE` of a model PAC.

from mhfu_port import p3effects

p3effects.trail(package, [0])   # the emitter that makes the trail of a projectile with effect 0
p3effects.colour(package, [0], 1)   # what its mesh 1 is multiplied by as it flies
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

__all__ = ["COMMON", "Emitter", "OWN", "PACKAGE", "colour", "emitters", "trail"]

PACKAGE = 7
COMMON, OWN = 0, 6
"""`Emitter.model`: the one every quest has, and the monster's."""

_RECORD = struct.Struct("<6h4x3f")
"""Species, effect, order, first frame, interval, count (0: endless), and the size."""
_RECORD_STEP = 0x50
_PART = struct.Struct("<HBxI4xI")
"""Life, model, how it moves, flags."""
_PART_AT, _SIZE_AT = 0x40, 0x60
_SECTIONS = struct.Struct("<9I")
_SECTIONS_AT = 0x10
_RIDES = (0, 1)
"""The ways to move that keep a particle on its emitter."""
_FACES = 3
_BLEND = 0xF000
_GLOWS = {0x2000: 1, 0x4000: 2}
"""How often each blend that adds takes the alpha."""
_ENDS = (-1.0, -2.0)
"""What stands for the frame after a track's last key; the second starts it over."""
_ALPHA, _COLOR, _MESH, _, _, _SIZE, _, _ = range(8)
"""The tracks of a part."""
_STOPS, _LOOPS = 0xFFFFFFFF, 0xFFFFFFFE
"""`_ENDS` in a track of whole numbers."""
_STAYS = 1000
"""The life of what shows for as long as its projectile flies, at least."""


@dataclass(frozen=True)
class Emitter:
    """One part of an effect; frames are the game's, 30 a second as in MHFU."""

    order: int
    every: int
    count: int
    """0: endless."""
    life: int
    model: int
    mesh: int
    start: float
    end: float
    """Its size, times the mesh's own, at first and at last."""
    alpha: int
    """The most it shows with."""
    color: tuple[int, int, int]
    """Red, green and blue at first."""
    glows: bool
    rides: bool
    faces: bool
    """The camera, not the way its emitter goes."""
    meshes: tuple[int, ...] = ()
    """All it shows in turn, `mesh` first."""
    lasting: tuple[int, int, int] = (255, 255, 255)
    """Its colour in the long run: a loop's mean, else its last."""


def _keys(track: bytes, values: int) -> list[tuple[float, ...]]:
    """Each key's frame and `values` floats."""
    out: list[tuple[float, ...]] = []
    for at in range(0, len(track) - 4 * values, 4 * (1 + values)):
        key = struct.unpack_from(f"<{1 + values}f", track, at)
        if key[0] in _ENDS:
            break
        out.append(key)
    return out


def _value(keys: Sequence[tuple[float, ...]], frame: float) -> float:
    """The mean of the values at `frame`."""
    held = [(key[0], sum(key[1:]) / len(key[1:])) for key in keys]
    for (left, low), (right, high) in zip(held, held[1:], strict=False):
        if left <= frame < right:
            return low + (high - low) * (frame - left) / (right - left)
    return held[-1][1]


def _words(track: bytes) -> tuple[list[tuple[int, int]], bool]:
    """Each key's frame and word, and whether the track starts over."""
    out: list[tuple[int, int]] = []
    for frame, word in struct.iter_unpack("<2I", track[: len(track) // 8 * 8]):
        if frame in (_STOPS, _LOOPS):
            return out, frame == _LOOPS
        out.append((frame, word))
    return out, False


def _color(word: int) -> tuple[int, int, int]:
    red, green, blue, _ = word.to_bytes(4, "little")
    return red, green, blue


def _lasting(keys: Sequence[tuple[int, int]], loops: bool) -> tuple[int, int, int]:
    span = keys[-1][0] - keys[0][0]
    if not loops or not span:
        return _color(keys[-1][1])
    total = [0.0, 0.0, 0.0]
    for (left, low), (right, high) in pairwise(keys):
        both = zip(_color(low), _color(high), strict=True)
        total = [
            so_far + sum(pair) / 2 * (right - left)
            for so_far, pair in zip(total, both, strict=True)
        ]
    red, green, blue = (round(channel / span) for channel in total)
    return red, green, blue


def emitters(package: bytes, effect: int) -> Iterator[Emitter]:
    """The parts of an effect that show a mesh, in the file's order; none where the package has no
    such effect."""
    if len(package) < 8 or effect >= struct.unpack_from("<I", package)[0]:
        return
    (at,) = struct.unpack_from("<I", package, 8 + 4 * effect)
    (count,) = struct.unpack_from("<I", package, at)
    offsets = struct.unpack_from(f"<{count}I", package, at + 4)
    for index, offset in enumerate(offsets[1:]):
        record = at + 4 + 4 * count + 8 + _RECORD_STEP * index
        _, _, order, _, every, endless, *grown = _RECORD.unpack_from(package, record)
        part = at + offset
        life, model, moves, flags = _PART.unpack_from(package, part + _PART_AT)
        size = sum(grown) * sum(struct.unpack_from("<3f", package, part + _SIZE_AT)) / 9
        first, *lengths = _SECTIONS.unpack_from(package, part + _SECTIONS_AT)
        begin, tracks = part + _PART_AT + first, []
        for length in lengths:
            tracks.append(package[begin : begin + length])
            begin += length
        (colors, loops), (meshes, _) = _words(tracks[_COLOR]), _words(tracks[_MESH])
        if not colors or not meshes:
            continue
        alphas = _keys(tracks[_ALPHA], 1) or [(0.0, 255.0)]
        sizes = _keys(tracks[_SIZE], 3) or [(0.0, 1.0)]
        shown = [value for frame, value in alphas if frame <= life]
        strength = _GLOWS.get(flags & _BLEND)
        most = max([*shown, _value(alphas, life)]) * (strength or 1)
        yield Emitter(
            order=order,
            every=every,
            count=endless,
            life=life,
            model=model,
            mesh=meshes[0][1],
            start=size * _value(sizes, 0),
            end=size * _value(sizes, life),
            alpha=min(255, max(0, round(most))),
            color=_color(colors[0][1]),
            glows=strength is not None,
            rides=moves in _RIDES,
            faces=bool(flags & _FACES),
            meshes=tuple(shown_mesh for _, shown_mesh in meshes),
            lasting=_lasting(colors, loops),
        )


def colour(package: bytes, effects: Iterable[int], mesh: int) -> tuple[int, int, int] | None:
    """What the monster's own `mesh` is multiplied by where one of `effects` shows it for as long as
    its projectile flies; the original may pulse."""
    for effect in effects:
        for each in emitters(package, effect):
            if each.life >= _STAYS and each.model == OWN and mesh in each.meshes:
                return each.lasting
    return None


def trail(package: bytes, effects: Iterable[int]) -> Emitter | None:
    """The first emitter, by its order, of the first of `effects` that has one that never stops;
    what the game's other shared models hold is not known."""
    for effect in effects:
        endless = [
            each
            for each in emitters(package, effect)
            if not each.count
            and 0 < each.every <= 0xFF
            and (each.model == OWN or (each.model == COMMON and each.faces))
        ]
        if endless:
            return min(endless, key=lambda each: each.order)
    return None
