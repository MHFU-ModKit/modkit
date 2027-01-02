# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A random's pick: which branch a draw takes, and what a random inside a branch can reach.

`random` reads the draw (the entity's counter, low five bits) and does not advance it, so a
`random` that is the first node of a branch of a `random` reads the draw its parent read, and only
the values its parent's branch took can reach it: `nested` says which randoms those are and what
they can see. All that is computed on the chance of a draw is here (`Spread`).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Iterable, Sequence
from fractions import Fraction
from typing import ClassVar

from mhfu_ai_script.ir import Block, Node

__all__ = [
    "ARMS",
    "DRAW",
    "FRESH",
    "Exits",
    "Spread",
    "band",
    "basis",
    "clashes",
    "doubted",
    "inner",
    "join",
    "layout",
    "leaves",
    "nested",
    "normal",
    "reaches",
    "renew",
    "scaled",
    "share",
    "shares",
    "spans",
    "split",
    "step",
    "take",
    "weights",
    "whole",
]

DRAW = 32
"""Values of a pick's draw; a branch's weight is a share of it."""
ARMS = 13
"""Branches a random can have."""
_WIDTH = DRAW.bit_length() - 1
# a mask's low bits are the shifts of the picks that narrowed the draw
_DOUBT = 1 << 16
"""The chances of the values are not certain."""
_ODDS = 1 << 17
"""The chance of getting here is not certain, which matters where other draws mix in."""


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
    of getting here at all. `mask` holds what is known to make it doubtful. There is one object
    per value (`make`), so comparing and hashing them, which the reader does all the time, costs
    nothing."""

    __slots__ = ("mask", "parts", "scale")
    _made: ClassVar[dict[tuple[tuple[int, ...], int, int], Spread]] = {}
    parts: tuple[int, ...]
    scale: int
    mask: int

    @classmethod
    def make(cls, parts: Sequence[int], scale: int, mask: int = 0) -> Spread:
        """The one Spread of these parts in lowest terms."""
        common = math.gcd(scale, *parts)
        key = tuple(part // common for part in parts), scale // common, mask
        found = cls._made.get(key)
        if found is None:
            found = cls._made[key] = cls()
            found.parts, found.scale, found.mask = key
        return found

    def __lt__(self, other: Spread) -> bool:
        return (self.parts, self.scale, self.mask) < (other.parts, other.scale, other.mask)

    def __repr__(self) -> str:
        return f"Spread({self.parts}, {self.scale}, {self.mask:#x})"


FRESH = Spread.make((1,) * DRAW, DRAW)
"""The draw where nothing has read one since the last yield."""
Exits = tuple[tuple[str, Spread], ...]
"""One way a body can be left: by end kind, `goto`, or `""` for running on, the draw that
leaves so. Which test goes which way is one `Exits`; another answer is another."""


@functools.cache
def split(weights: tuple[int, ...], spread: Spread, shift: int = 0) -> tuple[Spread, ...]:
    """What of the draw each branch takes. A `shift` pick reads higher bits of the counter,
    taken as unknown: every value takes a branch alike."""
    taken = [[0] * DRAW for _ in weights]
    for roll in range(DRAW):
        taken[take(weights, roll)][roll] = 1
    out = []
    for rolls in taken:
        if shift:
            parts = [part * sum(rolls) for part in spread.parts]
            scale = spread.scale * DRAW
        else:
            parts = [part * one for part, one in zip(spread.parts, rolls, strict=True)]
            scale = spread.scale
        narrowed = 0 < sum(parts) * spread.scale < sum(spread.parts) * scale
        out.append(Spread.make(parts, scale, spread.mask | (narrowed << shift)))
    return tuple(out)


def clashes(spread: Spread, shift: int) -> bool:
    """Whether a pick of this `shift` cannot be given the chances of `spread`: they are not
    certain, or a pick that read some of the same bits narrowed them."""
    held = (other for other in range(_DOUBT.bit_length() - 1) if spread.mask >> other & 1)
    return bool(spread.mask & _DOUBT) or any(
        (other or shift) and abs(other - shift) < _WIDTH for other in held
    )


def doubted(spread: Spread) -> Spread:
    """The draw where it is not known whether the run goes on."""
    uneven = len(set(spread.parts)) > 1
    return Spread.make(spread.parts, spread.scale, spread.mask | (_DOUBT if uneven else _ODDS))


@functools.cache
def step(spread: Spread) -> Spread:
    """The draw after a step of the counter."""
    return Spread.make(spread.parts[-1:] + spread.parts[:-1], spread.scale, spread.mask)


def renew(spread: Spread) -> Spread:
    """A new draw, as likely to get here."""
    odds = _ODDS if spread.mask & (_DOUBT | _ODDS) else 0
    return Spread.make((sum(spread.parts),) * DRAW, spread.scale * DRAW, odds)


def _mass(spread: Spread) -> Fraction:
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
    parts = [part * likely for part in spread.parts]
    return Spread.make(parts, spread.scale * reaching.scale, spread.mask)


@functools.cache
def normal(spread: Spread) -> Spread:
    """The draw of those that get here."""
    return Spread.make(spread.parts, sum(spread.parts), spread.mask)


@functools.cache
def _mix(first: Spread, second: Spread) -> Spread:
    """The draw where two ways that exclude each other meet."""
    scale = math.lcm(first.scale, second.scale)
    ours, theirs = scale // first.scale, scale // second.scale
    pairs = zip(first.parts, second.parts, strict=True)
    mask = first.mask | second.mask
    if (
        mask & _ODDS
        and reaches(first)
        and reaches(second)
        and normal(first).parts != normal(second).parts
    ):
        mask |= _DOUBT
    return Spread.make([one * ours + other * theirs for one, other in pairs], scale, mask)


def join(*exits: Exits) -> Exits:
    """The ways a body is left, mixed by kind."""
    found: dict[str, Spread] = {}
    for one in exits:
        for kind, spread in one:
            found[kind] = _mix(found[kind], spread) if kind in found else spread
    return tuple(sorted(found.items()))


def basis(alternatives: Iterable[Exits]) -> frozenset[Exits]:
    """A few of `alternatives` that the others are sums and differences of, kind by kind. All
    that is done on a draw is linear, so what these agree on, all of them do."""
    found = set(alternatives)
    if len(found) < 2:
        return frozenset(found)
    rows: dict[tuple[tuple[str, int], ...], list[tuple[int, list[int]]]] = {}
    kept = []
    for exits in sorted(found):
        scale = math.lcm(*(spread.scale for _, spread in exits))
        row = [part * (scale // spread.scale) for _, spread in exits for part in spread.parts]
        pivots = rows.setdefault(tuple((kind, spread.mask) for kind, spread in exits), [])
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
    # draws that differ only in their marks are one
    alike = {
        (whole.parts, whole.scale): (_mass(part), _mass(whole))
        for part, whole in zip(parts, wholes, strict=True)
    }
    pairs = list(alike.values())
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


def shares(
    weights: Sequence[int], whole: int = 0, total: int = DRAW
) -> tuple[list[int], list[int]]:
    """`total` draws for `weights`, which add up to `whole` (by default what they do) or less: each
    `w * total / whole` by largest remainder, a non-zero one at least 1 while there is room; and
    the positions that were raised to 1."""
    whole = whole or sum(weights) or 1
    exact = [weight * total for weight in weights]
    out = [scaled_weight // whole for scaled_weight in exact]
    spare = max(0, min(total, (sum(exact) + whole // 2) // whole) - sum(out))
    for index in sorted(
        range(len(out)), key=lambda position: (-(exact[position] % whole), position)
    )[:spare]:
        out[index] += 1
    raised = [index for index, weight in enumerate(weights) if weight and not out[index]]
    if sum(map(bool, weights)) > total:
        return out, []
    for index in raised:
        out[index] = 1
    while sum(out) > total:
        out[out.index(max(out))] -= 1
    return out, raised


def inner(body: Sequence[Node]) -> Block | None:
    """The random that is all a branch of a random runs: it reads the branch's own draw, so its
    branches stand for that one. None when a weight of it is a label."""
    only = body[0] if len(body) == 1 else None
    if isinstance(only, Block) and only.opcode.name == "random" and weights(only) is not None:
        return only
    return None


def leaves(block: Block, low: int = 0, high: int = DRAW) -> dict[str, int]:
    """The draws of `low..high` that each branch takes, by the arm's id; a branch that is a
    random itself (`inner`) gives way to its own."""
    out: dict[str, int] = {}
    for arm, span in zip(block.arms, spans(weights(block) or [], low, high), strict=True):
        within = inner(arm.body) if block.opcode.name == "random" else None
        if within is not None:
            out |= leaves(within, span.start, span.stop)
        else:
            out[arm.id] = len(span)
    return out


def band(parts: Sequence[int], low: int) -> list[int]:
    """The weights of a random that only the draws from `low` on reach, as many as `parts` adds
    up to, so that each branch takes its part: the draws below go to the first branch and those
    above to the last, and never arrive."""
    out = list(parts)
    out[0] += low
    out[-1] += DRAW - low - sum(parts)
    return out


def layout(groups: Sequence[Sequence[int]]) -> list[tuple[int, list[int]]]:
    """The weights of an outer random and of the inner one in each of its branches, which all
    read one draw, so that they take it as one random over all `groups` does."""
    out = []
    low = 0
    for group in groups:
        out.append((sum(group), band(group, low)))
        low += sum(group)
    return out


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
