# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the driver asks of the app it drives, beside its widgets."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class App(Protocol):
    """One running app; the studio and the HUD each implement it."""

    def busy(self) -> list[str]:
        """Why the app is not idle yet; empty when it is."""

    def failures(self) -> int:
        """Exceptions the app caught and carried on from since it started."""

    def state(self) -> Mapping[str, object]:
        """The summary the `state` method returns: workspace, document, status line."""

    def reset(self) -> None:
        """Back to the app as it started: a fresh window with the session's settings."""
