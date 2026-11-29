# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a workspace draws over the viewport picture, without a toolkit.

Coordinates are the view's points (origin top left). A colour is an `Ink` role, which the
theme resolves, or an RGBA a document chose (a hitbox's own colour, say).
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from typing import Any, Protocol


class Ink(enum.Enum):
    AXIS_X = "axis_x"
    AXIS_Y = "axis_y"
    AXIS_Z = "axis_z"
    #: the gizmo's view-facing ring and uniform handle
    AXIS_VIEW = "axis_view"
    #: a handle under the pointer or being dragged
    HOT = "hot"
    SELECTION = "selection"
    HOVER = "hover"
    #: the rubber band of a box select
    BOX = "box"
    #: text over the picture (labels, the HUD)
    TEXT = "text"
    SHADOW = "shadow"
    WARNING = "warning"
    ERROR = "error"
    #: a behaviour effect block: a violet apart from the axes
    EFFECT = "effect"


RGBA = tuple[float, float, float, float]
Color = Ink | RGBA
Point = tuple[float, float]


class Overlay(Protocol):
    #: the view in points, for projecting
    size: tuple[int, int]

    def line(self, start: Point, end: Point, color: Color, width: float = 1.0) -> None: ...

    def polyline(
        self, pts: Sequence[Point], color: Color, width: float = 1.0, closed: bool = False
    ) -> None: ...

    def polygon(self, pts: Sequence[Point], fill: Color) -> None: ...

    def rect(
        self, first: Point, second: Point, color: Color | None = None, fill: Color | None = None
    ) -> None: ...

    def circle(
        self,
        center: Point,
        radius: float,
        color: Color | None = None,
        fill: Color | None = None,
        width: float = 1.0,
    ) -> None: ...

    def text(
        self,
        point: Point,
        text: str,
        color: Color = Ink.TEXT,
        size: float = 11.0,
        shadow: bool = True,
    ) -> None:
        """`point` is the top left of the first line; `text` may hold several lines."""
        ...


class Recorder:
    """An `Overlay` that keeps every call as `(method, args...)`, for tests."""

    def __init__(self, size: tuple[int, int] = (640, 480)) -> None:
        self.size = size
        self.calls: list[tuple[Any, ...]] = []

    def line(self, start: Point, end: Point, color: Color, width: float = 1.0) -> None:
        self.calls.append(("line", start, end, color, width))

    def polyline(
        self, pts: Sequence[Point], color: Color, width: float = 1.0, closed: bool = False
    ) -> None:
        self.calls.append(("polyline", list(pts), color, width, closed))

    def polygon(self, pts: Sequence[Point], fill: Color) -> None:
        self.calls.append(("polygon", list(pts), fill))

    def rect(
        self, first: Point, second: Point, color: Color | None = None, fill: Color | None = None
    ) -> None:
        self.calls.append(("rect", first, second, color, fill))

    def circle(
        self,
        center: Point,
        radius: float,
        color: Color | None = None,
        fill: Color | None = None,
        width: float = 1.0,
    ) -> None:
        self.calls.append(("circle", center, radius, color, fill, width))

    def text(
        self,
        point: Point,
        text: str,
        color: Color = Ink.TEXT,
        size: float = 11.0,
        shadow: bool = True,
    ) -> None:
        self.calls.append(("text", point, text, color, size, shadow))

    def texts(self) -> list[str]:
        return [call[2] for call in self.calls if call[0] == "text"]

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]
