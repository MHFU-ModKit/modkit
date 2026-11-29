# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A random's pick: which branch a draw takes, and what a random inside a branch can reach.

`random` reads the draw (the entity's counter, low five bits) and does not advance it, so a
`random` that is the first node of a branch of a `random` reads the draw its parent read, and only
the values its parent's branch took can reach it. `nested` is the one place that says which
randoms those are and what they can see.
"""

from __future__ import annotations

from collections.abc import Sequence

from mhfu_ai_script.ir import Block, Node

__all__ = ["DRAW", "nested", "spans", "take", "weights"]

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


def spans(weights: Sequence[int], low: int = 0, high: int = DRAW) -> list[range]:
    """The draws in `low..hi` that each branch takes; empty for a branch none of them reaches."""
    out = [range(0)] * len(weights)
    for roll in range(low, high):
        index = take(weights, roll)
        out[index] = range(out[index].start if out[index] else roll, roll + 1)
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
