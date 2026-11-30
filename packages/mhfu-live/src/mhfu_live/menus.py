# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Menus steered closed-loop: read the cursor, press, wait for it to move, repeat.

Every menu debounces input, so presses sent faster than it accepts them vanish without an error
(eight taps move the main menu four rows). Counting presses therefore never works; `Menu.goto`
re-reads the cursor after each press instead.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from mhfu.structs import Game
from ppsspp_debug import Button

from mhfu_live.session import Session

__all__ = [
    "ITEM_BOX_MENU",
    "LANGUAGE_MENU",
    "NPC_MENU",
    "QUEST_RANK_MENU",
    "STUCK_PRESSES",
    "TRAVEL_MENU",
]

BOX_MENU_TOP, BOX_MENU_STEP = 32, 16  # BOX_MENU_HIGHLIGHT = TOP + STEP * row, house box only
PRESS_FRAMES = 2
STUCK_PRESSES = 8  # presses the cursor may ignore in a row before goto gives up


def _highlight_row(y: int, top: int, step: int, rows: int, what: str) -> int:
    row, rest = divmod(y - top, step)
    if rest or not 0 <= row < rows:
        raise ValueError(f"highlight at y={y} is no {what} row; is that menu open?")
    return row


@dataclass(frozen=True)
class Menu:
    """A menu whose cursor row can be read back; `rows` names them by position.

    `count` reads a live row count, for menus that vary (NPC option lists).
    """

    name: str
    rows: tuple[str, ...]
    read: Callable[[Game], int]
    count: Callable[[Game], int] | None = None
    wrap: bool = True
    up_button: Button = "up"
    down_button: Button = "down"

    def row(self, session: Session) -> int:
        return self.read(session.game)

    def row_count(self, session: Session) -> int:
        count = self.count(session.game) if self.count else len(self.rows)
        if count <= 0:
            raise ValueError(f"{self.name} reports {count} rows; is it open?")
        return count

    def index(self, target: int | str) -> int:
        if isinstance(target, int):
            return target
        try:
            return self.rows.index(target)
        except ValueError:
            raise KeyError(f"{self.name} has no row {target!r}; rows: {self.rows}") from None

    def goto(
        self, session: Session, target: int | str, timeout: float = 15.0, window: float = 0.5
    ) -> None:
        """Move the cursor to `target`, a row index or name; each press gets `window` s to land."""
        want, rows = self.index(target), self.row_count(session)
        if not 0 <= want < rows:
            raise ValueError(f"{self.name}: row {want} is outside 0..{rows - 1}")
        deadline = session.now() + timeout
        ignored = 0
        while (row := self.row(session)) != want:
            if session.now() >= deadline:
                raise TimeoutError(f"{self.name}: cursor on row {row}, not {want}, at {timeout:g}s")
            session.press(self._button(row, want, rows), PRESS_FRAMES)
            try:
                session.wait(
                    lambda: self.row(session) != row, window, f"{self.name} cursor to move"
                )
                ignored = 0
            except TimeoutError:
                ignored += 1
                if ignored >= STUCK_PRESSES:
                    raise TimeoutError(
                        f"{self.name}: cursor stuck on row {row} after {ignored} presses"
                    ) from None

    def _button(self, row: int, want: int, rows: int) -> Button:
        delta = want - row
        if self.wrap and abs(delta) > rows // 2:
            delta -= rows if delta > 0 else -rows
        return self.down_button if delta > 0 else self.up_button


LANGUAGE_MENU = Menu(
    "language menu",
    ("english", "francais", "deutsch", "espanol", "italiano"),
    lambda game: game.language_cursor,
)

QUEST_RANK_MENU = Menu(
    "quest rank menu",
    ("1_star", "2_star", "3_star", "4_star", "5_star", "6_star", "urgent"),
    lambda game: game.quest_rank_cursor,
)
"""The elder's and the hall counters' rank list; a locked rank ignores cross."""

NPC_MENU = Menu(
    "npc menu", (), lambda game: game.npc_menu.cursor, count=lambda game: game.npc_menu.row_count
)
"""Every NPC's option list; its labels are not readable, so steer it by index."""

TRAVEL_MENU = Menu(
    "travel menu",
    ("house", "farm", "kitchen", "hall_offline", "hall_online", "training_school"),
    lambda game: game.travel_cursor,
)

_BOX_ROWS = ("put_in", "take_out", "combine", "equipment", "sort", "sell")
ITEM_BOX_MENU = Menu(
    "item box menu",
    _BOX_ROWS,
    lambda game: _highlight_row(
        game.box_menu_highlight, BOX_MENU_TOP, BOX_MENU_STEP, len(_BOX_ROWS), "item box"
    ),
)
"""The house's item box, as the German UI draws it; the hall's draws its highlight elsewhere,
and the draw memory moves with the language."""
