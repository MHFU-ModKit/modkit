# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A computation that calls out, kept by what it was told: run again, it makes its calls and skips
the work between them for as long as the answers are those of an earlier run.

    kept = Replay()
    kept.run(key, walk, decide, load)       # walk(decide, load), with stand-ins that record

`walk` must be a function of `key` and of what its calls answer alone; a call may act on the
caller's state, since every run makes it, in order.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Generic, TypeVar

__all__ = ["Replay"]

Found = TypeVar("Found")


@dataclass(frozen=True, slots=True)
class _Call:
    which: int
    args: tuple[Any, ...]
    then: dict[Hashable, _Call | _End] = field(default_factory=dict)
    """What the computation does next, by the answer."""


@dataclass(frozen=True, slots=True)
class _End:
    found: Any


def _exact(answer: Hashable) -> Hashable:
    """`answer` as a key: a float is no int and 0.0 not -0.0."""
    return repr(answer) if isinstance(answer, float) else answer


class Replay(Generic[Found]):
    """The runs so far, as a tree of calls for each key."""

    def __init__(self) -> None:
        self._runs: dict[Hashable, _Call | _End] = {}

    def forget(self) -> None:
        """Drop them all."""
        self._runs.clear()

    def run(
        self, key: Hashable, walk: Callable[..., Found], *outside: Callable[..., Hashable]
    ) -> Found:
        """`walk(*outside)`."""
        answers: list[Hashable] = []
        nodes, turn = self._runs, key
        while (node := nodes.get(turn)) is not None:
            if isinstance(node, _End):
                return node.found  # type: ignore[no-any-return]
            answers.append(outside[node.which](*node.args))
            nodes, turn = node.then, _exact(answers[-1])
        answers.reverse()

        def call(which: int, *args: Any) -> Hashable:
            nonlocal nodes, turn
            if answers:  # made above already
                return answers.pop()
            nodes[turn] = node = _Call(which, args)
            answer = outside[which](*args)
            nodes, turn = node.then, _exact(answer)
            return answer

        found = walk(*(partial(call, which) for which in range(len(outside))))
        nodes[turn] = _End(found)
        return found
