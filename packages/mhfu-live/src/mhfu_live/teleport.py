# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Putting the player on the floor of the stage on screen: a write, not a walk or a load."""

from __future__ import annotations

from mhfu.stage import Floor, map_manager
from mhfu.structs import Player

from mhfu_live.session import Session

__all__ = ["OffFloor", "Vec3", "floor", "loaded_player", "teleport"]

Vec3 = tuple[float, float, float]


class OffFloor(ValueError):
    """No floor of the player's stage under the point."""


def floor(session: Session) -> Floor:
    """The walkable floor of the stage on screen, read with the CPU stopped (one frame)."""
    with session.client.paused():
        return Floor.read(session.mem, map_manager(session.mem).stage)


def loaded_player(session: Session) -> Player:
    """The player entity; RuntimeError while the game loads or sits on a menu."""
    player = session.game.player
    if not player.loaded:
        raise RuntimeError("no player entity: the game is loading or on a menu")
    return player


def teleport(session: Session, x: float, z: float, near: float | None = None) -> Vec3:
    """Put the player at (x, z) on the floor (the highest there, or the one nearest `near`).

    Within the stage on screen only: crossing to another section is a load, not a write.
    """
    player = loaded_player(session)
    y = floor(session).height(x, z, near)
    if y is None:
        raise OffFloor(f"no floor of this stage under ({x:.0f}, {z:.0f})")
    player.position = (x, y, z)
    return x, y, z
