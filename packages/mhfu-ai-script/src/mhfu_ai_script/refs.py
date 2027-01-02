# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What an edit calls a piece of code: the id of a node (`75:09D5501A`, `u1.3`, `mine.2`), with the
situations in front whose copy of it is meant (`hurt/75:09D5501A`, `situations`). The test that a
situation puts around a block has the block's id and its name (`75:09D5501A|hurt`)."""

from __future__ import annotations

import re
from collections.abc import Callable

__all__ = [
    "TEST",
    "asked",
    "bare",
    "base",
    "inside",
    "is_made",
    "is_name",
    "is_native",
    "needs",
    "renamed",
]

TEST = "|"
"""Between a block's id and the situation's name in the id of the test around it."""

_NATIVE = re.compile(r"\d+:[0-9A-F]{8}")
_ID = re.compile(r"([^/]+/)*(\d+:[0-9A-F]{8}.*|\w+(\.\d+)+)")


def is_name(ref: str) -> bool:
    """Whether it is no id, but what somebody called a combo or a situation."""
    return not _ID.fullmatch(ref)


def is_native(ref: str) -> bool:
    """Whether it names code by its address in the game, which no other edit moves."""
    return bool(_NATIVE.fullmatch(base(ref)))


def is_made(ref: str) -> bool:
    """Whether it is code a combat table put in: a situation's test or copy, a combo's steps."""
    return "/" in ref or TEST in ref


def inside(ref: str) -> tuple[list[str], str]:
    """The situations an id is in, the outermost first, and the id it has outside of them."""
    name, slash, rest = ref.partition("/")
    if not slash or not is_name(name):
        return [], ref
    names, own = inside(rest)
    return [name, *names], own


def bare(ref: str) -> str:
    """The id of the block that stands where `ref` does when no test is around it."""
    return ref.partition(TEST)[0]


def asked(ref: str) -> str:
    """The situation whose test the block `ref` is; empty for any other block."""
    return ref.rpartition(TEST)[2] if TEST in ref else ""


def base(ref: str) -> str:
    """The id without the situations it is in or asks for."""
    return inside(bare(ref))[1]


def needs(ref: str) -> set[str]:
    """The situations without which there is no `ref`."""
    own, *tests = ref.split(TEST)
    return {*inside(own)[0], *tests}


def renamed(
    ref: str, name: Callable[[str], str] = str, situation: Callable[[str], str] = str
) -> str:
    """The id with what `name` makes of the one it has outside of its situations, and `situation`
    of the name of each."""
    own, *tests = ref.split(TEST)
    around, own = inside(own)
    return TEST.join(("/".join((*map(situation, around), name(own))), *map(situation, tests)))
