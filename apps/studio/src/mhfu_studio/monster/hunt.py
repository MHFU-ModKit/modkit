# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A script into the hunt under way, for Send: the memory stick is read only at a quest load. No
toolkit."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, NamedTuple

from mhfu import addresses
from mhfu.species import read_block
from mhfu.writes import Pushed, Refused
from mhfu_ai_script.build import Built
from mhfu_live import script

from mhfu_studio.monster import errands, species

if TYPE_CHECKING:
    from mhfu_live.session import Session


class Told(NamedTuple):
    """What came of `put`."""

    runs: bool
    """The hunt's monsters run the script now."""
    says: str


def number_of(row: int, port: str) -> int:
    """The species number a monster of script row `row` has; `port` names the port it is, empty
    for the game's own."""
    own = port and row == addresses.OWN_SPECIES_FAMILY
    return int(addresses.OWN_SPECIES) if own else row


def put(
    attach: Callable[[], AbstractContextManager[Session]],
    push: Callable[..., Pushed],
    built: Built,
    port: str = "",
) -> Told:
    """`built` into the running game (`script_push.push`) when a monster that should run it is
    there: the port named `port`, else the game's own, whom a port can stand in for."""
    number = number_of(built.row, port)
    who = port or species.short(built.row)
    begun = False
    try:
        with attach() as session:
            block = read_block(session.mem, number)
            there = any(one.species == number for one in script.monsters(session.mem).values())
            if not there or (block.port if block is not None else "") != port:
                return Told(False, f"no {who} in the running game")
            begun = True
            done = push(session, built.program, built.image, onto=number)
    except errands.REFUSED as error:
        if begun and not isinstance(error, Refused):
            return Told(False, f"the hunt may run a part of it until the next quest load: {error}")
        return Told(False, f"the hunt keeps its script: {error}")
    return Told(not done.mismatched, done.describe() if done.mismatched else f"{who} runs it now")


def said(gap: str | None, told: Told | None) -> str:
    """What a Send came to: `gap` is why nothing is on the memory stick, `told` None without a
    running game. ValueError when it reached neither."""
    words = "" if told is None else told.says
    runs = told is not None and told.runs
    if gap is not None:
        if not runs:
            raise ValueError("; ".join(filter(None, (gap, words))))
        return f"In the hunt: {words}, until the next quest load. {gap}"
    if runs:
        return f"On the memory stick, for every quest from now on; in the hunt {words}"
    return "On the memory stick: the next quest runs it" + (f"; {words}" if words else "")
