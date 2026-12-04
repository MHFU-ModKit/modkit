# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Quest boards: opening one, reading the cards, taking a quest by name and leaving on it.

The card being browsed is plain text in RAM (`s.game.quest_card`), rewritten on every page step,
so a quest is picked by a string match. The elder and the hall counters drive the same widget:
talk, rank menu, quest list, card, "a contract fee, still want it?" (cross is yes), then back to
free roam.

No cell says a contract is signed. With one active the elder asks to cancel it instead of
offering the board, and a board-less talk is retried; the proof of a contract is the
departure prompt, which is why `take` retries the whole chain when departing fails.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Literal

from mhfu import addresses
from mhfu.structs import Screen
from ppsspp_debug import Button

from mhfu_live import boot, dialog, hall, village
from mhfu_live.menus import QUEST_RANK_MENU
from mhfu_live.session import Session

__all__ = [
    "Card",
    "LockedRankError",
    "Log",
    "NoContractError",
    "RANKS",
    "Taken",
    "UNTIL",
    "accept",
    "go_on_quest",
    "in_quest_list",
    "list_quests",
    "open_board",
    "page",
    "select",
    "take",
]

Board = Literal["elder", "hall"]
UNTIL = ("village", "board", "accepted", "quest")
"""The steps `go_on_quest` can stop after."""
Log = Callable[[str], None]

RANKS = QUEST_RANK_MENU.rows
QUEST_LIST = frozenset({addresses.SCENE_QUEST_LIST, addresses.SCENE_QUEST_LIST_ALT})
ADVANCE_PRESSES = 40  # a first visit to a hall counter talks for 24 pages before its board
ADVANCE_WINDOW = 0.9
RANK_PRESSES = 12  # a locked rank ignores cross, leaving the rank menu up through these
PAGE_WINDOW = 0.3
CONTRACT_WINDOW = 2.0


class LockedRankError(RuntimeError):
    """The rank or counter is not unlocked on this save."""


class NoContractError(RuntimeError):
    """The board chain ran but no quest ended up under contract."""


@dataclass(frozen=True)
class Card:
    """One quest card; `index` is its place in the rank's list."""

    index: int
    name: str
    objective: str
    fail_condition: str
    description: str
    monsters: tuple[str, ...]
    client: str


@dataclass(frozen=True)
class Taken:
    card: Card
    area: int | None  # AREA_INDEX landed in; None when not departed


def read_card(session: Session) -> Card:
    card = session.game.quest_card
    return Card(
        session.game.quest_index,
        card.name,
        card.objective,
        card.fail_condition,
        card.description,
        tuple(card.monsters),
        card.client,
    )


def in_quest_list(session: Session) -> bool:
    return session.game.scene in QUEST_LIST


def advance_until(
    session: Session, scenes: Collection[int], what: str, attempts: int = ADVANCE_PRESSES
) -> int:
    """Press cross through a conversation until one of `scenes` is up, and return it.

    Raises TimeoutError once control comes back for good: the talk ended without it.
    """
    want = frozenset(scenes)

    def scroll_up() -> int:
        return dialog.one_of(session, want)

    for _ in range(attempts):
        if scene := scroll_up():
            return scene
        if dialog.settled_control(session):  # control flickers back between pages
            break
        session.press("cross", 5)
        try:
            return session.wait(scroll_up, ADVANCE_WINDOW, what)
        except TimeoutError:
            pass
    if scene := scroll_up():
        return scene
    scene = session.game.scene
    raise TimeoutError(f"never reached {what}; the scene is {dialog.scene_name(scene)}")


def open_board(
    session: Session,
    rank: int | str = 0,
    *,
    board: Board = "elder",
    counter: str = "counter_low",
    tries: int = 3,
) -> None:
    """Talk to the elder or a hall counter (in the hall) and end on the quest list at `rank`.

    A talk that ends without the rank menu is retried: the elder cancelling an active contract
    (cross accepts), or a counter's first-visit tutorial. A counter that ends the same way twice
    in a row is locked, and a rank that ignores cross is locked (its stars are grey).
    """
    want = QUEST_RANK_MENU.index(rank)
    ended: str | None = None
    for _ in range(tries):
        dialog.dismiss(session)
        if board == "hall":
            if not hall.talk_to_counter(session, counter):
                continue
        elif village.talk_to(session, village.ELDER) is None:
            continue
        try:
            advance_until(session, {addresses.SCENE_QUEST_RANK}, "the quest-rank menu")
        except TimeoutError:
            line = session.game.text()
            if board == "hall" and line == ended:
                raise LockedRankError(f"the hall's {counter} is locked; it said {line!r}") from None
            ended = line
            continue
        QUEST_RANK_MENU.goto(session, want)
        try:
            advance_until(session, QUEST_LIST, "the quest list", attempts=RANK_PRESSES)
        except TimeoutError:
            if session.game.scene == addresses.SCENE_QUEST_RANK:
                raise LockedRankError(
                    f"rank {RANKS[want]} ignores cross; locked on this save"
                ) from None
            raise
        return
    raise TimeoutError(
        f"no quest board from the {counter if board == 'hall' else board} in {tries} tries"
    )


def page(session: Session, direction: Button = "right", timeout: float = 4.0) -> int:
    """Step the list once and return the new index; the list debounces like every menu."""
    start = session.game.quest_index
    session.press_until(
        lambda: session.game.quest_index != start,
        f"the quest list to move {direction}",
        direction,
        frames=2,
        attempts=max(1, round(timeout / PAGE_WINDOW)),
        window=PAGE_WINDOW,
    )
    return session.game.quest_index


def _lap(
    session: Session, limit: int, stop: Callable[[Card], bool] = lambda card: False
) -> list[Card]:
    """Cards from the current one round the list back to it, or up to the first `stop` card.

    A list that never moves holds one quest.
    """
    cards = [read_card(session)]
    for press in range(limit):
        if stop(cards[-1]):
            break
        try:
            index = page(session)
        except TimeoutError:
            if press:
                raise
            break
        if index == cards[0].index:
            break
        cards.append(read_card(session))
    return cards


def list_quests(session: Session, limit: int = 60) -> list[Card]:
    """Every quest of the open rank, in list order; the total is not in memory, so this laps."""
    return sorted(_lap(session, limit), key=lambda card: card.index)


def select(session: Session, name: str, limit: int = 60, names_only: bool = False) -> Card | None:
    """Page to the quest matching `name`, a case-insensitive substring; None if none does.

    The rank is read whole first, so the pick does not depend on where the cursor starts: the
    first name match in list order, else the first quest whose objective, description or
    monsters mention it (people know the monster; quest names often do not say it), unless
    `names_only`.
    """
    want = name.casefold()
    cards = list_quests(session, limit)
    named = [card for card in cards if want in card.name.casefold()]
    mentioned = [
        card
        for card in cards
        if not names_only
        and want in " ".join([card.objective, card.description, *card.monsters]).casefold()
    ]
    picks = named or mentioned
    if not picks:
        return None
    for _ in range(limit):
        if session.game.quest_index == picks[0].index:
            return read_card(session)
        page(session)
    raise TimeoutError(f"lost {picks[0].name!r} paging back to it")


def under_contract(session: Session) -> bool:
    """True in the village while a quest is under contract."""
    return session.game.screen_state == Screen.CONTRACT


def accept(session: Session, timeout: float = 25.0) -> str:
    """Take the quest on the card and press through to free roam; returns its name.

    Cross through the fee question is yes. Stops only on settled control, since a circle on the
    question during a page break would decline the quest.
    """
    name = session.game.quest_card.name
    session.press_until(
        lambda: dialog.settled_control(session),
        "free roam after accepting",
        frames=4,
        attempts=max(1, round(timeout / ADVANCE_WINDOW)),
        window=ADVANCE_WINDOW,
    )
    return name


def depart(session: Session, board: Board = "elder", attempts: int = 6) -> int:
    """Leave on the quest under contract from the village exit or the hall's back door."""
    if board == "hall":
        return hall.depart(session, attempts=attempts)
    return village.depart(session, attempts=attempts)


def take(
    session: Session,
    rank: int | str,
    name: str,
    *,
    board: Board = "elder",
    counter: str = "counter_low",
    leave: bool = True,
    attempts: int = 3,
    log: Log | None = None,
) -> Taken:
    """Open the board, take the quest matching `name`, and (with `leave`) depart on it.

    In the village a signed quest turns SCREEN_STATE to CONTRACT, so a lost acceptance runs the
    chain again at once. The hall has no such signal known: there a departure that never
    happens is the tell, and early departures get fewer tries so a failure is cheap. With
    `board="hall"` the player must be in the hall.
    """
    say = log or (lambda _: None)
    failure: Exception | None = None
    for attempt in range(attempts):
        final = attempt == attempts - 1
        open_board(session, rank, board=board, counter=counter)
        say(f"{board} board, rank {RANKS[QUEST_RANK_MENU.index(rank)]}")
        card = select(session, name)
        if card is None:
            raise LookupError(
                f"no quest matching {name!r} at rank {RANKS[QUEST_RANK_MENU.index(rank)]}"
            )
        say(f"selected {card.name!r}: {card.objective}")
        try:
            accept(session)
            if board == "elder":
                session.wait(
                    lambda: under_contract(session), CONTRACT_WINDOW, "the quest under contract"
                )
            say(f"accepted {card.name!r}")
            if not leave:
                return Taken(card, None)
            return Taken(card, depart(session, board, attempts=6 if final else 2))
        except TimeoutError as error:
            failure = error
            say(f"no contract took (attempt {attempt + 1}/{attempts}): {error}")
    raise NoContractError(
        f"could not get {name!r} under contract in {attempts} attempts"
    ) from failure


def go_on_quest(
    session: Session,
    *,
    until: str = "quest",
    board: Board = "elder",
    counter: str = "counter_low",
    rank: int | str = 0,
    quest: str | None = None,
    language: str = "english",
    log: Log | None = None,
) -> Taken | None:
    """Boot into the village and carry on up to the step `until` (UNTIL); what `take` returned.

    None before a quest is taken ("village", "board", where the board is open at `rank`).
    """
    say = log or (lambda _: None)
    boot.to_village(session, language)
    say("village")
    if until == "village":
        return None
    if board == "hall":
        if not hall.in_hall(session) and not hall.enter(session):
            raise RuntimeError("could not get into the gathering hall")
        say("gathering hall")
    if until == "board":
        open_board(session, rank, board=board, counter=counter)
        say(f"{board} board, rank {RANKS[QUEST_RANK_MENU.index(rank)]}")
        return None
    if not quest:
        raise ValueError(f"until {until!r} needs a quest name")
    taken = take(
        session, rank, quest, board=board, counter=counter, leave=until == "quest", log=log
    )
    if taken.area is not None:
        say(f"in the quest, area index {taken.area}")
    return taken
