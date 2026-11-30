# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Fast travel between Pokke's interiors: triangle at any interior exit zone (house, farm,
kitchen, both halls, training school) opens a destination list; square walks out instead.

The six rows are always there in a fixed order (`menus.TRAVEL_MENU`). Where the player is, or
the door next to it, is greyed, and cross on a greyed row does nothing, like a locked quest rank:
`travel_to` raises DestinationUnavailable for it. The interiors have no section id, so arrival
is the player's position jumping to another room's frame.
"""

from __future__ import annotations

from collections.abc import Callable

from mhfu import addresses

from mhfu_live import navigation as nav
from mhfu_live.menus import TRAVEL_MENU
from mhfu_live.session import Session

__all__ = ["DESTINATIONS", "DestinationUnavailable", "travel_from_zone", "travel_to"]

DESTINATIONS = TRAVEL_MENU.rows
MENU_WINDOW = 1.5  # seconds for the list to open or close after a press
CURSOR_WINDOW = 0.45
JUMP = 600.0  # a position change this large means another room


class DestinationUnavailable(RuntimeError):
    """The row is greyed: the player is there already, or next door."""


def menu_is_open(session: Session) -> bool:
    """Fast check; the scene is a pool value, so a False may be wrong (see cursor_responds)."""
    return bool(session.game.scene == addresses.SCENE_TRAVEL_MENU)


def cursor_responds(session: Session) -> bool:
    """Press down and see whether the destination cursor moves; costs a cursor step.

    The authoritative test: an exit zone's prompt is an unknown scene too, so "no control"
    cannot tell the menu from the doorway.
    """
    row = session.game.travel_cursor
    if row >= len(DESTINATIONS):
        return False
    session.press("down", 3)
    try:
        session.wait(lambda: session.game.travel_cursor != row, CURSOR_WINDOW, "the travel cursor")
    except TimeoutError:
        return False
    return session.game.travel_cursor < len(DESTINATIONS)


def is_open(session: Session) -> bool:
    return menu_is_open(session) or cursor_responds(session)


def open_menu(session: Session, tries: int = 4) -> bool:
    """Press triangle until the list is up; the player must stand in an exit zone."""
    for _ in range(tries):
        if is_open(session):
            return True
        session.press("triangle", 6)
        try:
            session.wait(lambda: menu_is_open(session), MENU_WINDOW, "the travel menu")
        except TimeoutError:
            pass
    return is_open(session)


def close_menu(session: Session, tries: int = 3) -> bool:
    for _ in range(tries):
        if not is_open(session):
            return True
        session.press("circle", 5)
        try:
            session.wait(lambda: not menu_is_open(session), MENU_WINDOW, "the travel menu to close")
        except TimeoutError:
            pass
    return not menu_is_open(session)


def travel_to(session: Session, dest: str | int, timeout: float = 60.0, confirms: int = 3) -> bool:
    """Open the list at the exit zone the player stands in and go to `dest`, a row name or index.

    True once the player has landed in another room; False if no jump came within `timeout`.
    """
    if not open_menu(session):
        raise RuntimeError("triangle opened no travel menu; is the player in an exit zone?")
    before = nav.where(session)
    for _ in range(confirms):
        TRAVEL_MENU.goto(session, dest)  # again after cursor_responds stepped it
        session.press("cross", 5)
        try:
            session.wait(lambda: not menu_is_open(session), MENU_WINDOW, "the travel menu to close")
        except TimeoutError:
            continue
        if not cursor_responds(session):
            break
    else:
        close_menu(session)
        raise DestinationUnavailable(f"{dest!r} is greyed out from here")
    # the player lands on the destination's exit zone, where "has control" reads False
    player = session.game.player
    try:
        session.wait(
            lambda: player.loaded and nav.distance(before, nav.where(session)) > JUMP,
            timeout,
            "arrival",
            poll=0.6,
        )
    except TimeoutError:
        return False
    return session.holds(lambda: player.loaded, 1.2, poll=0.3)


def travel_from_zone(
    session: Session,
    dest: str | int,
    stand: Callable[[], bool],
    unreached: Exception,
    attempts: int = 3,
) -> bool:
    """`travel_to` after `stand()` puts the player on an exit zone, retried if it stops short.

    Raises `unreached` when no attempt gets there; DestinationUnavailable is never retried.
    """
    last: Exception = unreached
    for _ in range(attempts):
        if not stand():
            continue
        try:
            return travel_to(session, dest)
        except DestinationUnavailable:
            raise
        except (RuntimeError, TimeoutError) as error:  # stopped short of the zone; come at it again
            last = error
    raise last
