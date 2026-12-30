# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A random's pick: which branch a draw takes, and what a random inside a branch can reach.

`random` reads the draw (the entity's counter, low five bits) and does not advance it, so a
`random` that is the first node of a branch of a `random` reads the draw its parent read, and only
the values its parent's branch took can reach it. `nested` is the one place that says which
randoms those are and what they can see. All that is computed on the chance of a draw is here
(`Spread`).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Iterable, Sequence
from fractions import Fraction
from typing import ClassVar

from mhfu_ai_script.ir import Block, Node

__all__ = [
    "DRAW",
    "FRESH",
    "Exits",
    "Spread",
    "basis",
    "join",
    "mass",
    "mix",
    "nested",
    "normal",
    "reaches",
    "renew",
    "scaled",
    "share",
    "spans",
    "split",
    "step",
    "take",
    "weights",
    "whole",
]

DRAW = 32
"""Values of a pick's draw; a branch's weight is a share of it."""


def weights(block: Block) -> list[int] | None:
    """The weight of each arm, None unless every arm has a number."""
    arm_weights = [arm.args.get("weight") for arm in block.arms]
    return (
        [weight for weight in arm_weights if isinstance(weight, int)]
        if all(isinstance(weight, int) for weight in arm_weights)
        else None
    )


def take(weights: Sequence[int], roll: int) -> int:
    """The branch a draw of `roll` takes: a 0 is skipped, a 255 takes the rest, the others take
    their weight in turn and the last branch gets what is left."""
    total = 0
    for index, weight in enumerate(weights):
        if weight == 0:
            continue
        total += weight
        if weight == 0xFF or roll < total:
            return index
    return len(weights) - 1


class Spread:
    """The chance of each value of the draw, `parts[roll] / scale`. A sum below 1 is the chance
    of getting here at all. There is one object per value (`make`), so comparing and hashing
    them, which the reader does all the time, costs nothing."""

    __slots__ = ("parts", "scale")
    _made: ClassVar[dict[tuple[tuple[int, ...], int], Spread]] = {}
    parts: tuple[int, ...]
    scale: int

    @classmethod
    def make(cls, parts: Sequence[int], scale: int) -> Spread:
        common = math.gcd(scale, *parts)
        key = tuple(part // common for part in parts), scale // common
        found = cls._made.get(key)
        if found is None:
            found = cls._made[key] = cls()
            found.parts, found.scale = key
        return found

    def __lt__(self, other: Spread) -> bool:
        return (self.parts, self.scale) < (other.parts, other.scale)

    def __repr__(self) -> str:
        return f"Spread({self.parts}, {self.scale})"


FRESH = Spread.make((1,) * DRAW, DRAW)
"""The draw where nothing has read one since the last yield."""
Exits = tuple[tuple[str, Spread], ...]
"""One way a body can be left: by end kind, `goto`, or `""` for running on, the draw that
leaves so. Which test goes which way is one `Exits`; another answer is another."""


@functools.cache
def split(weights: tuple[int, ...], spread: Spread) -> tuple[Spread, ...]:
    """What of the draw each branch takes."""
    parts = [[0] * DRAW for _ in weights]
    for roll, part in enumerate(spread.parts):
        parts[take(weights, roll)][roll] = part
    return tuple(Spread.make(found, spread.scale) for found in parts)


@functools.cache
def step(spread: Spread) -> Spread:
    """The draw after a step of the counter."""
    return Spread.make(spread.parts[-1:] + spread.parts[:-1], spread.scale)


def renew(spread: Spread) -> Spread:
    """A new draw, as likely to get here."""
    return Spread.make((sum(spread.parts),) * DRAW, spread.scale * DRAW)


def mass(spread: Spread) -> Fraction:
    return Fraction(sum(spread.parts), spread.scale)


def reaches(spread: Spread) -> bool:
    """Whether any run gets here with this draw."""
    return any(spread.parts)


def whole(spread: Spread) -> bool:
    """Whether every run does."""
    return sum(spread.parts) == spread.scale


@functools.cache
def scaled(spread: Spread, reaching: Spread) -> Spread:
    """`spread`, as likely again as to get to `reaching`."""
    likely = sum(reaching.parts)
    return Spread.make([part * likely for part in spread.parts], spread.scale * reaching.scale)


@functools.cache
def normal(spread: Spread) -> Spread:
    """The draw of those that get here."""
    return Spread.make(spread.parts, sum(spread.parts))


@functools.cache
def mix(first: Spread, second: Spread) -> Spread:
    """The draw where two ways that exclude each other meet."""
    scale = math.lcm(first.scale, second.scale)
    ours, theirs = scale // first.scale, scale // second.scale
    pairs = zip(first.parts, second.parts, strict=True)
    return Spread.make([one * ours + other * theirs for one, other in pairs], scale)


def join(*exits: Exits) -> Exits:
    """The ways a body is left, mixed by kind."""
    found: dict[str, Spread] = {}
    for one in exits:
        for kind, spread in one:
            found[kind] = mix(found[kind], spread) if kind in found else spread
    return tuple(sorted(found.items()))


def basis(alternatives: Iterable[Exits]) -> frozenset[Exits]:
    """A few of `alternatives` that the others are sums and differences of, kind by kind. All
    that is done on a draw is linear, so what these agree on, all of them do."""
    found = set(alternatives)
    if len(found) < 2:
        return frozenset(found)
    rows: dict[tuple[str, ...], list[tuple[int, list[int]]]] = {}
    kept = []
    for exits in sorted(found):
        scale = math.lcm(*(spread.scale for _, spread in exits))
        row = [part * (scale // spread.scale) for _, spread in exits for part in spread.parts]
        pivots = rows.setdefault(tuple(kind for kind, _ in exits), [])
        for at, pivot in pivots:
            if row[at]:
                row = [
                    one * pivot[at] - other * row[at] for one, other in zip(row, pivot, strict=True)
                ]
        if any(row):
            common = math.gcd(*row)
            row = [one // common for one in row]
            pivots.append((next(at for at, one in enumerate(row) if one), row))
            kept.append(exits)
    return frozenset(kept)


def share(parts: Sequence[Spread], wholes: Sequence[Spread]) -> tuple[Fraction, bool]:
    """The chance of `parts`, each out of its whole, and whether all of them agree on it; else
    it is that of all of them taken as equally likely."""
    pairs = [(mass(part), mass(whole)) for part, whole in zip(parts, wholes, strict=True)]
    found = {part / whole for part, whole in pairs if whole}
    if len(found) == 1:
        return found.pop(), True
    total = sum((whole for _, whole in pairs), Fraction(0))
    return (sum((part for part, _ in pairs), Fraction(0)) / total if total else Fraction(0)), (
        not found
    )


def spans(weights: Sequence[int], low: int = 0, high: int = DRAW) -> list[range]:
    """The draws in `low..hi` that each branch takes; empty for a branch none of them reaches."""
    rolls: list[list[int]] = [[] for _ in weights]
    for roll in range(low, high):
        rolls[take(weights, roll)].append(roll)
    return [range(found[0], found[-1] + 1) if found else range(0) for found in rolls]


def nested(nodes: Sequence[Node], sees: range | None = None) -> dict[int, range]:
    """Each `random` that is the first node of a branch of a `random`, by `id()`, with the draws
    that can reach it: its branch's, within its parent's. `sees` is the first node's, when
    `nodes` is such a branch. A branch that no draw reaches has none of them in it."""
    out: dict[int, range] = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, Block):
            continue
        mine = sees if index == 0 and node.opcode.name == "random" else None
        if mine is not None:
            out[id(node)] = mine
        arm_weights = weights(node) if node.opcode.name == "random" else None
        within = mine or range(DRAW)
        got = (
            spans(arm_weights, within.start, within.stop)
            if arm_weights
            else [range(0)] * len(node.arms)
        )
        out |= nested(node.head)
        for arm, span in zip(node.arms, got, strict=True):
            out |= nested(arm.body, span or None)
    return out
