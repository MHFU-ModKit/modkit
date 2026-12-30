# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The names a scenario may use: one table each for expression names, statistics, step actions,
event sources and check kinds, and what each view offers. Nothing here imports another scenario
module.
"""

from __future__ import annotations

import keyword
from dataclasses import dataclass
from typing import Final

from ppsspp_debug import BUTTONS

from mhfu import addresses
from mhfu.structs import (
    SPECIES_IDS,
    BigMonster,
    EmMoves,
    FrameworkStatus,
    Game,
    MoveState,
    Player,
    Quest,
)
from mhfu.views import Value, View

__all__ = [
    "ACTIONS",
    "BUTTONS",
    "CHECK_KINDS",
    "EXPRESSION_NAMES",
    "FAULT_LINES",
    "FRAMEWORK_VIEWS",
    "FUNCTIONS",
    "MAX_WRITE_SOURCES",
    "MONSTER_VIEW",
    "READ_FUNCTIONS",
    "SOURCE_KINDS",
    "STATS",
    "SUMMON_DISTANCE",
    "SUITES",
    "VIEWS",
    "ActionSpec",
    "address_keys",
    "attributes",
    "is_fault",
    "is_label",
    "species_names",
    "writable",
]

SUITES: Final = ("smoke",)
"""The suites a file may name; every file is in `full`."""
STATS: Final = ("first", "last", "delta", "min", "max", "mean", "changes", "n")
"""What a `value` metric reports."""
CHECK_KINDS: Final = ("always", "never", "eventually", "holds", "at_end", "count")
SOURCE_KINDS: Final = ("log", "executes", "writes", "monster_events", "hits", "changes")
"""The event sources of a count."""
MAX_WRITE_SOURCES: Final = 2
"""A `writes` source slows the whole game while armed."""
FAULT_LINES: Final = (
    "compile FAILED",
    "run FAILED",
    "setup FAILED",
    "hit tables FAILED",
    "exec entry not original",
    " err: ",
    "the game's own file is loaded",
)
"""What `is_fault` looks for: a mod, or a port's hit tables or model, that is not in the game, and
an event's Lua handler that fails."""
SUMMON_DISTANCE: Final = 600.0
"""The rig's default summon distance."""
READ_FUNCTIONS: Final = ("u8", "u16", "u32", "s16", "s32", "f32")
FUNCTIONS: Final = ("dist", "abs", "min", "max", *READ_FUNCTIONS)

VIEWS: Final[dict[str, type[View]]] = {
    "player": Player,
    "game": Game,
    "quest": Quest,
    "framework": FrameworkStatus,
    "moves": MoveState,
    "own": EmMoves,
}
"""Expression names bound to a view; a `[[monster]]` label is a BigMonster."""
FRAMEWORK_VIEWS: Final = ("framework", "moves", "own")
"""The views that are the framework's blocks: there are none with `prx = "none"`."""
EXPRESSION_NAMES: Final = ("t", "metric", *VIEWS)


@dataclass(frozen=True)
class ActionSpec:
    """A step's `rig` action: its positional argument count and which one names a monster."""

    least: int
    most: int
    monster_at: int | None = None


ACTIONS: Final = {
    "teleport": ActionSpec(2, 3),
    "summon": ActionSpec(0, 1, monster_at=0),
    "hold": ActionSpec(0, 1, monster_at=0),
    "aim": ActionSpec(1, 2, monster_at=1),
    "goto": ActionSpec(1, 1),
    "speed": ActionSpec(0, 1),
    "rewrite_mod": ActionSpec(2, 2),
    "push_brain": ActionSpec(1, 1),
}
"""Each `rig` step action: a `Rig` method (`goto` takes a point name of the player's `map`;
`rewrite_mod` the staged mod's file name and a replacement path under the root; `push_brain` a
brain file under the root)."""


def attributes(view: type[View]) -> frozenset[str]:
    """The fields and properties a view offers an expression: not its plumbing."""
    return frozenset(
        name
        for name in dir(view)
        if not name.startswith("_")
        and name not in dir(View)
        and isinstance(getattr(view, name, None), Value | property)
    )


def writable(view: type[View]) -> frozenset[str]:
    """The fields of a view a step may write: its values and its properties with a setter."""
    return frozenset(
        name
        for name in attributes(view)
        if isinstance(attribute := getattr(view, name), Value)
        or (isinstance(attribute, property) and attribute.fset is not None)
    )


def address_keys() -> frozenset[str]:
    """The `addresses.toml` keys `u8(...)` and friends read."""
    return frozenset(addresses.table().addresses)


def species_names() -> frozenset[str]:
    """The names a `[[monster]]` species may take."""
    return frozenset(SPECIES_IDS.values())


def is_fault(line: str) -> bool:
    """`line` of framework.log makes a run an `error` (guard G4), or its start fail."""
    return any(marker in line for marker in FAULT_LINES)


def is_label(text: str) -> bool:
    """Whether `text` can name a monster in an expression."""
    return (
        text.isidentifier()
        and text.isascii()
        and not text.startswith("_")
        and not keyword.iskeyword(text)
        and text not in (*EXPRESSION_NAMES, *FUNCTIONS)
    )


MONSTER_VIEW: Final = BigMonster
"""What a label's expression and write targets are checked against."""
