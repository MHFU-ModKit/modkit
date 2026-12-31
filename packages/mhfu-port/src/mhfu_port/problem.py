# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A rule a port breaks, as data: what the build's checks list and the studio shows."""

from __future__ import annotations

from dataclasses import dataclass

from .behaviour import ManifestError

__all__ = ["Problem", "Refused"]


@dataclass(frozen=True)
class Problem:
    """`code` names the rule; `path` is what broke it, keys and list indices as in the manifest."""

    code: str
    path: tuple[str | int, ...]
    text: str

    @property
    def where(self) -> str:
        """`path` as the manifest writes it: `moves.spin.attack[0]`."""
        steps = (f"[{step}]" if isinstance(step, int) else f".{step}" for step in self.path)
        return "".join(steps).removeprefix(".")

    def __str__(self) -> str:
        return f"{self.where}: {self.text}" if self.path else self.text


class Refused(ManifestError):
    """One `Problem` raised on its own."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(str(problem))
        self.problem = problem
