# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The model of a monster's fight as combat sheets: per situation one sheet, its columns
distances, its rows combos of moves, its cells the chance. `combat` reads it from a program.

`node` and `id` fields point into a program and take no part in comparison, so a sheet can exist
without code."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from fractions import Fraction

from mhfu_ai_script import ir
from mhfu_ai_script.opcodes import STEPS_DRAW

__all__ = [
    "QUIET",
    "Answer",
    "Call",
    "Cell",
    "Column",
    "Combat",
    "Combo",
    "StateChange",
    "End",
    "Jump",
    "Loop",
    "Move",
    "Pick",
    "Row",
    "Sheet",
    "Special",
    "Step",
    "Steps",
    "Test",
    "Way",
    "Weight",
    "step_ids",
    "to_data",
]

QUIET = frozenset({*STEPS_DRAW, "nop", "nop2"})
"""Instructions that change no shape."""
_Args = tuple[tuple[str, ir.Value], ...]


@dataclass(frozen=True)
class Answer:
    """The way one test goes. `arm` is -1 for an if's yes, 0 for its no, else the arm's position;
    a switch with no default answers `len(arms)` when no case fits. `args` are the test's operands
    and the arm's, with `arms` their number."""

    opcode: str
    arm: int
    args: _Args = ()
    node: str = field(default="", compare=False, kw_only=True)
    past: int | None = field(default=None, compare=False, kw_only=True)
    """For a switch, the largest of the cases before this way, none of which fitted."""


@dataclass(frozen=True)
class Move:
    """A move the monster plays, by its pair."""

    main: int
    sub: int
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Weight:
    """An arm: its weight as written and the part of the draws arriving that really take it."""

    weight: int
    share: Fraction
    certain: bool = True
    """False where the share may be another in the game."""
    node: str = field(default="", compare=False, kw_only=True)
    within: tuple[str, ...] = field(default=(), compare=False, kw_only=True)
    """The outer arms of a pick that was split into this one's arms."""


@dataclass(frozen=True)
class Pick:
    """A random inside a combo: its arms and what they play."""

    arms: tuple[tuple[Weight, Steps], ...]
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Test:
    """A question whose answers go different ways."""

    arms: tuple[tuple[Answer, Steps], ...]
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Call:
    """A routine it calls, followed."""

    routine: str
    steps: Steps
    certain: bool = True
    """False where the game saves no return and nothing is known to have saved one: where the
    routine's `end` then leads is not known."""
    returns: str = "return"
    """The `end` kind that comes back from it."""
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Loop:
    """Steps done `count` times."""

    count: int
    steps: Steps
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class StateChange:
    """Any other instruction, or a call that is not followed."""

    opcode: str
    args: _Args = ()
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class End:
    """Where the routine ends."""

    kind: str
    node: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Jump:
    """A goto, `routine` empty when its list names none."""

    routine: str
    node: str = field(default="", compare=False, kw_only=True)


Step = Move | Pick | Test | Call | Loop | StateChange | End | Jump
Steps = tuple[Step, ...]


@dataclass(frozen=True)
class Combo:
    """What one arm does."""

    steps: Steps

    @property
    def key(self) -> tuple[object, ...]:
        """What it plays and where it leaves: calls inlined, without draw steps and node ids."""
        return _key(self.steps)

    def row_key(self, left: str) -> tuple[object, ...]:
        """The key of an arm that leaves as `left`, said by an `end` of its own or not."""
        key = self.key
        return (key[:-1] if key[-1:] == (("end", left),) else key), left


def _key(steps: Steps) -> tuple[object, ...]:
    out: list[object] = []
    for step in steps:
        match step:
            case Move(main, sub):
                out.append(("move", main, sub))
            case Call(steps=inner, certain=certain, returns=returns):
                if not certain:
                    out.append(("doubtful call",))
                got = _key(inner)
                out.extend(got[:-1] if got[-1:] == (("end", returns),) else got)
            case Pick(arms):
                out.append(("pick", tuple((weight, _key(inner)) for weight, inner in arms)))
            case Test(arms):
                out.append(("test", tuple((answer, _key(inner)) for answer, inner in arms)))
            case Loop(count, inner):
                out.append(("loop", count, _key(inner)))
            case StateChange(opcode, args) if opcode not in QUIET:
                out.append(("state", opcode, args))
            case End(kind):
                out.append(("end", kind))
            case Jump(routine):
                out.append(("jump", routine))
    return tuple(out)


@dataclass(frozen=True)
class Cell:
    """A row's chance in one column."""

    weights: tuple[Weight, ...]
    ends: tuple[str, ...]
    """How each weight's arm leaves the routine: an end kind, `goto`, or `""` to run on."""

    @property
    def share(self) -> Fraction:
        return sum((weight.share for weight in self.weights), Fraction(0))


@dataclass(frozen=True)
class Row:
    """The arms that play one combo. `combo` holds the first one's steps; the others are known by
    their `Weight.node`."""

    combo: Combo
    cells: Mapping[int, Cell]
    """By column; no entry where the column has no arm that plays the combo."""
    id: str = field(default="", compare=False, kw_only=True)
    """The sheet's id and the first arm's, the same for as long as the program is."""


@dataclass(frozen=True)
class Column:
    """One pick in the sheet's situation, and the answers that lead to it."""

    where: tuple[Answer, ...]
    pick: str = field(default="", compare=False)
    """The pick's block; empty for a fixed chain."""
    elsewhere: bool = False
    """Its body asks for the situation again, in sheets of its own."""
    below: tuple[str, ...] = field(default=(), compare=False)
    """For an `elsewhere` column: the sheets and special cases its body starts with."""


@dataclass(frozen=True)
class Way:
    """One way the game gets to a sheet or special case."""

    start: str
    answers: tuple[Answer, ...]
    after: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """By end kind, `""` for running on: the sheets and special cases that run next."""
    rows: tuple[Row, ...] = field(default=(), compare=False)
    """The sheet's rows for the draw this way brings, where they are not the sheet's own."""
    certain: bool = field(default=True, compare=False)
    """False behind a call whose return the game does not save."""


@dataclass(frozen=True)
class Sheet:
    """What a routine picks in one situation."""

    routine: str
    ways: tuple[Way, ...]
    columns: tuple[Column, ...]
    rows: tuple[Row, ...]
    id: str = field(default="", compare=False, kw_only=True)
    """The id of its block."""


@dataclass(frozen=True)
class Special:
    """What is no sheet: a situation with fixed steps, or steps that are never played."""

    routine: str
    ways: tuple[Way, ...]
    kind: str
    """`steps`, or `dead` for what stands behind an unconditional end."""
    steps: Steps
    why: str = ""
    """Why a `dead` one is never played."""
    id: str = field(default="", compare=False, kw_only=True)


@dataclass(frozen=True)
class Combat:
    """A species' script as sheets, for one of its headers."""

    species: int
    header: str
    sheets: tuple[Sheet, ...]
    specials: tuple[Special, ...]
    others: tuple[Sheet | Special, ...]
    """What only another species of the overlay reaches, and the ways only another one takes."""
    unreached: Mapping[str, tuple[str, ...]]
    """By routine: the node ids no list of this header reaches."""
    passed: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """By reason (`PASSED`): the node ids that shape nothing and are nowhere else; `impossible`:
    those of branches that ask again what was just answered otherwise."""


def step_ids(steps: Steps) -> Iterator[str]:
    """The ids of every node under `steps`."""
    for step in steps:
        yield step.node
        match step:
            case Call(steps=inner) | Loop(steps=inner):
                yield from step_ids(inner)
            case Pick(arms):
                for _, inner in arms:
                    yield from step_ids(inner)
            case Test(arms):
                for _, inner in arms:
                    yield from step_ids(inner)


def to_data(value: object) -> object:
    """A `Combat`, or any part of it, as plain dicts and lists, ids included."""
    if is_dataclass(value) and not isinstance(value, type):
        out = {item.name: to_data(getattr(value, item.name)) for item in fields(value)}
        if isinstance(value, Step):
            out = {"step": type(value).__name__.lower(), **out}
        if isinstance(value, Cell):
            out["share"] = float(value.share)
        return out
    if isinstance(value, Fraction):
        return float(value)
    if isinstance(value, Mapping):
        return {str(key): to_data(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [to_data(item) for item in value]
    return value
