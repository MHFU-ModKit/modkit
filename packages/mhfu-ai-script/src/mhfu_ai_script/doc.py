# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Plain tables of a document, read strictly: a DocError names what is wrong."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from mhfu_ai_script.edit import EditError

__all__ = ["DocError", "Plain", "items", "number", "table", "text"]

Plain = dict[str, Any]


class DocError(EditError):
    """Data that is no edit set."""


def table(what: str, data: Any, allowed: Iterable[str] | None = None) -> Plain:
    """`data` as a table; with `allowed`, its keys must be among them."""
    if not isinstance(data, Mapping) or not all(isinstance(key, str) for key in data):
        raise DocError(f"{what} is no table")
    if allowed is not None and (extra := sorted(set(data) - set(allowed))):
        raise DocError(f"{what} has no {extra[0]}")
    return dict(data)


def items(what: str, value: Any) -> list[Any]:
    """`value` as a list."""
    if not isinstance(value, list):
        raise DocError(f"{what} is no list")
    return value


def number(what: str, value: Any) -> int:
    """`value` as a whole number."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DocError(f"{what} is no number")
    return value


def text(what: str, value: Any) -> str:
    """`value` as text."""
    if not isinstance(value, str):
        raise DocError(f"{what} is no text")
    return value
