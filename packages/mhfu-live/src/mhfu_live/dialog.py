# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What is on screen: the scene, whether the player can move, and backing out of menus.

SCREEN_STATE cannot tell the village from the boot logos (both 0), so screens are told apart by
the scene object at SCENE_OBJECT. Menus and prompt zones are pool allocations whose values move
between visits, so free roam is an allow-list and any other scene counts as a modal. The line
being said is `s.game.text()`.
"""

from __future__ import annotations

from mhfu import addresses
from ppsspp_debug import Button

from mhfu_live.session import POLL, Session

__all__ = [
    "FREE",
    "WALKING",
    "dismiss",
    "has_control",
    "in_prompt_zone",
    "modal_is_up",
    "one_of",
    "press_until_scene",
    "prompt_showing",
    "scene_name",
    "settled_control",
    "wait_for_scene",
]

WALKING: frozenset[int] = addresses.FREE_ROAM_SCENES
"""Free roam with nothing on screen."""

FREE = WALKING | {addresses.SCENE_PROMPT, addresses.SCENE_PROMPT_ALT}
"""Free roam, counting the square-prompt zones the player can walk out of."""

MODAL = frozenset(
    {
        addresses.SCENE_LANGUAGE_MENU,
        addresses.SCENE_MAIN_MENU,
        addresses.SCENE_CHAR_SELECT,
        addresses.SCENE_DIALOG,
        addresses.SCENE_MESSAGE_BOX,
        addresses.SCENE_YES_NO,
        addresses.SCENE_SAVE_CONFIRM,
        addresses.SCENE_PAUSE_MENU,
        addresses.SCENE_NPC_MENU,
        addresses.SCENE_SHOP_MENU,
        addresses.SCENE_FELYNE_MENU,
        addresses.SCENE_SHOP_SELL,
        addresses.SCENE_FARM_UPGRADES,
        addresses.SCENE_QUEST_RANK,
        addresses.SCENE_QUEST_LIST,
        addresses.SCENE_QUEST_LIST_ALT,
        addresses.SCENE_TRAVEL_MENU,
        addresses.SCENE_ITEM_BOX_MENU,
        addresses.SCENE_ITEM_BOX_MENU_HALL,
    }
)
"""Known menus; not complete and cannot be, since each NPC's option list has its own scene."""

_NAMES = {
    int(address): address.name.removeprefix("SCENE_").lower()
    for address in addresses.table().addresses.values()
    if address.name.startswith("SCENE_") and address != addresses.SCENE_OBJECT
}


def scene_name(scene: int) -> str:
    """The scene's name from addresses.toml, such as "dialog", or its value if it has none."""
    return _NAMES.get(scene, f"unknown 0x{scene:08X}")


def has_control(session: Session) -> bool:
    """True while the player can move; an unknown scene counts as a menu.

    A prompt zone's scene is unknown too, so this reads False while standing in one: ask
    `modal_is_up` whether a press opened something.
    """
    return session.game.scene in FREE


def settled_control(session: Session, hold: float = 0.4) -> bool:
    """True once the player has had control for `hold` seconds.

    The scene drops back to free roam for a frame between two pages of a conversation, so a
    single `has_control` read says the talk is over while it is not.
    """
    return session.holds(lambda: has_control(session), hold)


def prompt_showing(session: Session) -> bool:
    """True while anything is on screen: a prompt zone, a speech box, a menu."""
    return session.game.scene not in WALKING


def in_prompt_zone(session: Session, samples: int = 12) -> bool:
    """True while the player stands in a square-prompt zone: walkable, but with an unknown scene.

    A zone flips between values every few frames while a menu holds one, and neither is a known
    menu. An unknown menu that alternates between two values of its own reads as a zone.
    """
    seen = []
    for sample in range(samples):
        if sample:
            session.sleep(POLL)
        seen.append(session.game.scene)
    distinct = set(seen)
    if distinct & MODAL or distinct <= WALKING:
        return False
    return len(distinct) >= 2


def modal_is_up(session: Session) -> bool:
    """True only for a real menu or speech box, not for a prompt zone."""
    return not has_control(session) and not in_prompt_zone(session)


def one_of(session: Session, scenes: frozenset[int]) -> int:
    """The scene if it is one of `scenes`, else 0."""
    scene = session.game.scene
    return scene if scene in scenes else 0


def _names(scenes: frozenset[int]) -> str:
    return " or ".join(sorted(scene_name(x) for x in scenes))


def wait_for_scene(session: Session, *scenes: int, timeout: float = 10.0) -> int:
    """Wait until the scene is one of `scenes`, and return it."""
    want = frozenset(scenes)
    try:
        return session.wait(lambda: one_of(session, want), timeout, f"scene {_names(want)}")
    except TimeoutError as error:
        raise TimeoutError(f"{error}; the scene is {scene_name(session.game.scene)}") from None


def press_until_scene(
    session: Session,
    *scenes: int,
    button: Button = "cross",
    frames: int = 5,
    attempts: int = 12,
    window: float = 0.9,
) -> int:
    """Press `button` until the scene is one of `scenes`, and return it."""
    want = frozenset(scenes)
    what = f"scene {_names(want)}"
    try:
        return session.press_until(
            lambda: one_of(session, want),
            what,
            button,
            frames=frames,
            attempts=attempts,
            window=window,
        )
    except TimeoutError as error:
        raise TimeoutError(f"{error}; the scene is {scene_name(session.game.scene)}") from None


def dismiss(
    session: Session, timeout: float = 12.0, *, hold: float = 0.5, skip_in_zone: bool = True
) -> bool:
    """Press circle until the player has had control for `hold` seconds; False on timeout.

    In a prompt zone circle is not a cancel (at the hall door it joins the online hall), and
    the player has control there anyway, so with `skip_in_zone` a zone returns at once.
    """
    if skip_in_zone and in_prompt_zone(session):
        return True
    deadline = session.now() + timeout
    while session.now() < deadline:
        if settled_control(session, hold):
            return True
        session.press("circle", 4)
        try:
            session.wait(lambda: has_control(session), 0.6, "control")
        except TimeoutError:
            pass
    return has_control(session)
