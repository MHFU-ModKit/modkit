# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The rects a frame draws that a click or the driver can address, in one list.

A layout marks a region while it renders; its click handler and `hud --agent`'s tree read the
same list, so what is drawn, what is clicked and what the driver names cannot drift apart.
Names are `<panel>/<kind>[.<key>]`; the window puts the tab in front (`live/roster/monster.1`).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import pygame

NAME = re.compile(r"^[a-z_]+/[a-z_]+(\.[A-Za-z0-9_-]+)?$")
ROLES = ("panel", "row", "marker", "switch", "page", "label")
"""panel: a framed area; row: a list entry; marker: a spot on a map; switch: a toggle; page: an
overlay; label: a readout."""


@dataclass(frozen=True)
class Region:
    """One addressable rect: where it is, what it is and what it shows."""

    name: str
    rect: pygame.Rect
    role: str
    label: str
    clickable: bool = False
    state: Mapping[str, Any] = field(default_factory=dict)

    @property
    def panel(self) -> str:
        """The first part of the name."""
        return self.name.split("/", 1)[0]

    @property
    def kind(self) -> str:
        """The name after its panel."""
        return self.name.split("/", 1)[1]


class Regions:
    """The regions of the last frame, later marks on top of earlier ones."""

    def __init__(self) -> None:
        self._items: list[Region] = []

    def clear(self) -> None:
        """Starts a frame."""
        self._items = []

    def mark(
        self,
        name: str,
        rect: pygame.Rect,
        role: str,
        label: str,
        *,
        clickable: bool = False,
        **state: Any,
    ) -> Region:
        """Adds a region; ValueError for a name or role the scheme does not know."""
        if not NAME.match(name):
            raise ValueError(f"region name {name!r} is not <panel>/<kind>[.<key>]")
        if role not in ROLES:
            raise ValueError(f"region role {role!r} is none of {ROLES}")
        region = Region(name, pygame.Rect(rect), role, label, clickable, state)
        self._items.append(region)
        return region

    def at(self, point: tuple[float, float], *, clickable: bool = True) -> Region | None:
        """The topmost region under `point`; with `clickable` only one that takes a click."""
        for region in reversed(self._items):
            if region.rect.collidepoint(point) and (region.clickable or not clickable):
                return region
        return None

    def landing(self, region: Region) -> tuple[int, int] | None:
        """A point in `region` where a click lands on it (the centre if it can), else None:
        another clickable region covers all of it."""
        rect = region.rect
        step = max(1, min(rect.w, rect.h) // 4)
        points = [
            rect.center,
            *(
                (x, y)
                for y in range(rect.top, rect.bottom, step)
                for x in range(rect.left, rect.right, step)
            ),
        ]
        return next((point for point in points if self.at(point) is region), None)

    def get(self, name: str) -> Region | None:
        """The region called `name`, else None."""
        return next((region for region in self._items if region.name == name), None)

    def __iter__(self) -> Iterator[Region]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)
