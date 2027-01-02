# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What an edit calls a piece of code: the id of a node (`75:09D5501A`, `u1.3`, `mine.2`), with the
situations in front whose copy of it is meant (`hurt/75:09D5501A`, `situations`)."""

from __future__ import annotations

import re
from collections.abc import Callable

__all__ = ["base", "inside", "is_made", "is_name", "is_native", "renamed"]

_NATIVE = re.compile(r"\d+:[0-9A-F]{8}")
_ID = re.compile(r"([^/]+/)*(\d+:[0-9A-F]{8}.*|\w+(\.\d+)+)")


def is_name(ref: str) -> bool:
    """Whether it is no id, but what somebody called a combo or a situation."""
    return not _ID.fullmatch(ref)


def is_native(ref: str) -> bool:
    """Whether it names code by its address in the game, which no other edit moves."""
    return bool(_NATIVE.fullmatch(base(ref)))


def is_made(ref: str) -> bool:
    """Whether it is code that a combat table put in: a situation's copy, or a combo's steps."""
    return "/" in ref


def inside(ref: str) -> tuple[list[str], str]:
    """The situations an id is in, the outermost first, and the id it has outside of them."""
    name, slash, rest = ref.partition("/")
    if not slash or not is_name(name):
        return [], ref
    names, own = inside(rest)
    return [name, *names], own


def base(ref: str) -> str:
    """The id without the situations it is in."""
    return inside(ref)[1]


def renamed(ref: str, name: Callable[[str], str]) -> str:
    """The id with what `name` makes of the one it has outside of its situations."""
    names, own = inside(ref)
    return "/".join((*names, name(own)))
