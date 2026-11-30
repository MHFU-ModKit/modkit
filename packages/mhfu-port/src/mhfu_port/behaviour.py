# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's behaviour graph: blocks on a canvas, wired into paths, compiled to the rule table.

A path starts at an event or state block no other block feeds, or at a block a move lists in
`during`, walks `next` and plays the moves a reached block lists in `play`; one that ends at an
effect block with neither `next` nor `play` plays nothing and only applies its effects. One path
is one `Rule`: the no-play paths first, then the playing ones, each group in canvas order, higher
first. That is the order the brain runs them in. `KINDS` is the schema of a block; the loader,
the compiler and the studio all read it.

This module sits under `manifest`: the names the manifest and the graph share are defined here.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from mhfu import addresses, hitzone

if TYPE_CHECKING:
    from .manifest import Manifest

__all__ = [
    "BOARD_SIGNALS",
    "BOARD_VARS",
    "Behaviour",
    "Block",
    "COLUMN",
    "EVENTS",
    "Event",
    "ID",
    "IDLE_MAIN",
    "KINDS",
    "Kind",
    "LEFT",
    "MAIN_STATES",
    "ManifestError",
    "MoveNode",
    "NAMES",
    "PARTS",
    "PART_EVENTS",
    "Param",
    "ParamType",
    "Path",
    "REPEATS",
    "ROW",
    "Role",
    "Rule",
    "SEAM_CONDS",
    "SEAM_EFFECTS",
    "SEAM_RULES",
    "SIDES",
    "Trigger",
    "UNLIMITED_DIST",
    "compile",
    "drop_move",
    "event_of",
    "loose",
    "migrate",
    "names",
    "need",
    "new_id",
    "params",
    "part_labels",
    "paths",
    "refused",
    "rename_move",
    "signals",
    "sources",
    "summary",
    "toml",
    "trigger_key",
    "triggers",
    "uses",
    "validate",
    "vars",
]


class ManifestError(ValueError):
    """A manifest that does not load: bad TOML, an unknown key, a wrong type or a bad value."""


def need(ok: bool, where: str, why: str) -> None:
    if not ok:
        raise ManifestError(f"{where}: {why}")


def toml(key: str) -> dict[str, str]:
    """Field metadata: the TOML key the field is stored under; empty for none."""
    return {"toml": key}


Event = str
EVENTS: tuple[Event, ...] = addresses.MONSTER_EVENT_KIND.names
"""A monster event's name, as the framework takes it in a rule's `on`."""
PART_EVENTS: tuple[Event, ...] = ("flinch", "part_broken")
"""The events a rule's `part` narrows."""
MAIN_STATES = range(8)
"""A big monster's behaviour main states."""
IDLE_MAIN = 0
"""The main state the base monster idles in."""
PARTS = range(hitzone.PART_MASK + 1)
SEAM_RULES: int = addresses.EM_CFG.RULES.count or 0
"""Rules the framework's native brain seam holds."""
SEAM_CONDS: int = addresses.EM_RULE.CONDS.count or 0
SEAM_EFFECTS: int = addresses.EM_RULE.EFFECTS.count or 0
"""Conditions and effects one rule holds."""
BOARD_VARS: int = addresses.EM_BOARD.VARS.count or 0
BOARD_SIGNALS: int = addresses.EM_BOARD.SIGNALS.count or 0
"""Counters and flags, and signals, one monster's board holds."""
SIDES = ("front", "left", "right", "behind")
"""The target's sectors of the monster's facing; bit k of a side mask is `SIDES[k]`."""
S16 = (-0x8000, 0x7FFF)
"""A counter's range."""
UNLIMITED_DIST = 1.0e9

Role = Literal["event", "state", "condition", "modifier", "effect"]
ParamType = Literal["int", "float", "choice", "part", "mains", "var", "signal", "sides"]
NAMES: tuple[ParamType, ...] = ("var", "signal")
"""The param types that hold a name (`ID`): a counter or flag, and a signal."""


@dataclass(frozen=True)
class Param:
    """One value a block takes, written flat beside its `kind`."""

    name: str
    type: ParamType
    """`part` is a body part index; `mains` a non-empty list of main states; `var` and `signal`
    a name (`ID`) and `sides` a non-empty list from `choices`."""
    title: str
    default: object = None
    """None: required unless `optional`."""
    optional: bool = False
    """May be left out: None, unlimited or any."""
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()
    tip: str = ""


Words = Callable[[Mapping[str, Any]], str]
"""A kind's wording of its values: its params with their defaults, a `part` as its label."""


@dataclass(frozen=True)
class Kind:
    """One kind of block."""

    name: str
    role: Role
    title: str
    params: tuple[Param, ...] = ()
    tip: str = ""
    summary: Words | None = None
    """The values in a line or two, for a compact node; None: `summary` words them generically."""
    trigger_param: str = ""
    """An event kind's param whose value tells its rules apart: each value is a trigger of its
    own (a signal's name). Empty: the kind is one trigger."""


_ON_PREFIX = "on_"
_EVENT_WORDS: dict[Event, tuple[str, str, str]] = {
    "noticed": ("On notice", "The monster notices the hunter", "sees the hunter"),
    "combat_entered": ("On combat start", "The monster enters combat", "enters combat"),
    "combat_left": ("On combat end", "The monster leaves combat", "leaves combat"),
    "flinch": (
        "On flinch",
        "The monster flinches; its move replaces the base monster's flinch",
        "",
    ),
    "part_broken": ("On part break", "A part of the monster breaks", ""),
    "tail_cut": ("On tail cut", "The monster's tail is cut off", "tail cut off"),
    "enraged": ("On enraged", "The monster becomes enraged", "becomes enraged"),
    "calmed": ("On calmed", "The monster calms down", "calms down"),
}
_PART = Param(
    "part", "part", "Of part", optional=True, tip="Only a flinch or break of this part; else any"
)
ANY_PART = "any part"


def _format_number(value: object) -> str:
    """A number without a needless `.0`."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _plural(count: object, word: str) -> str:
    return f"{_format_number(count)} {word}{'' if count == 1 else 's'}"


def _span(low: object, high: object) -> str:
    if high is not None:
        return f"{_format_number(low)} \u2013 {_format_number(high)}"
    return "any distance" if not low else f"from {_format_number(low)}"


def _share(low: object, high: object) -> str:
    if high is not None:
        return f"{_format_number(low)} \u2013 {_format_number(high)} %"
    return f"{_format_number(low)} % or more" if low else "any HP"


_TESTS = {"at least": "var_at_least", "below": "var_below", "exactly": "var_equal"}
"""A counter test -> its condition op."""
_BROKEN = {"broken": "broken", "not broken": "not_broken"}
_RAGE = {"enraged": "enraged", "calm": "calm"}
"""A choice -> its condition op."""
_FLAG = {"set": 1, "clear": 0}
"""A flag state -> its value."""
_NAME_TIP = "A lowercase name: letters, digits and _"


def _event(name: Event) -> Kind:
    words = name.replace("_", " ")
    title, tip, says = _EVENT_WORDS.get(name, (f"On {words}", f"The monster event {words}", words))
    part = name in PART_EVENTS
    return Kind(
        _ON_PREFIX + name,
        "event",
        title,
        (_PART,) if part else (),
        tip,
        (lambda values: str(values["part"])) if part else (lambda _: says),
    )


KINDS: dict[str, Kind] = {
    kind.name: kind
    for kind in (
        *map(_event, EVENTS),
        Kind(
            "on_signal",
            "event",
            "On signal",
            (
                Param(
                    "name", "signal", "Signal", tip=_NAME_TIP + "; a mod raises it with port:fire"
                ),
            ),
            "A mod raises this signal",
            summary=lambda values: str(values["name"]),
            trigger_param="name",
        ),
        Kind(
            "any_time",
            "state",
            "Any time",
            (),
            "Fires every AI frame in any main state of the base monster, while no own move plays",
            summary=lambda _: "between moves",
        ),
        Kind(
            "idle",
            "state",
            "Idle",
            (),
            "Fires every AI frame the base monster idles, while no own move plays",
            summary=lambda _: "between moves",
        ),
        Kind(
            "host_state",
            "state",
            "Base monster in state",
            (
                Param(
                    "mains",
                    "mains",
                    "Main states",
                    tip="Any of these main states of the base monster",
                ),
            ),
            "Fires while the base monster is in one of these main states",
            summary=lambda values: "states " + ", ".join(map(str, values["mains"])),
        ),
        Kind(
            "played_for",
            "condition",
            "Played for at least",
            (
                Param(
                    "frames",
                    "int",
                    "Frames",
                    low=1,
                    tip="AI frames the move or main state must have stood",
                ),
            ),
            "The move it follows, or the main state, has stood this long",
            summary=lambda values: f"{_plural(values['frames'], 'frame')} or more",
        ),
        Kind(
            "distance",
            "condition",
            "Hunter distance",
            (
                Param("lo", "float", "Nearest", 0.0, low=0, tip="The nearest the target may be"),
                Param(
                    "hi",
                    "float",
                    "Farthest",
                    optional=True,
                    low=0,
                    tip="The farthest the target may be; else any distance",
                ),
            ),
            "The monster's target is this far from it, in world units",
            summary=lambda values: _span(values["lo"], values.get("hi")),
        ),
        Kind(
            "hunter_moving",
            "condition",
            "Hunter moving",
            (
                Param(
                    "way",
                    "choice",
                    "Way",
                    choices=("away", "closer"),
                    tip="Away from the monster, or closer to it",
                ),
            ),
            "The monster's target is moving away from it or closer to it",
            summary=lambda values: f"moving {values['way']}",
        ),
        Kind(
            "cooldown",
            "modifier",
            "Then wait",
            (Param("frames", "int", "Frames", low=1, tip="AI frames before it may fire again"),),
            "After it fired, the path waits before it may fire again",
            summary=lambda values: _plural(values["frames"], "frame"),
        ),
        Kind(
            "limit",
            "modifier",
            "At most",
            (Param("times", "int", "Times", low=1, tip="How often it may fire"),),
            "The path fires at most this often; without it, every time",
            summary=lambda values: _plural(values["times"], "time"),
        ),
        Kind(
            "force",
            "modifier",
            "Right away",
            (),
            'An own move asked during the monster\'s notice waits for combat, so the "!" and'
            " the howl play out; this plays it at once",
            summary=lambda _: "plays at once",
        ),
        Kind(
            "mode",
            "modifier",
            "Enter in mode",
            (
                Param(
                    "mode",
                    "int",
                    "Mode",
                    low=0,
                    high=0xFF,
                    tip="The mode a pair move's action is entered with; an own move has none",
                ),
            ),
            "The mode the base monster's action is entered with",
            summary=lambda values: f"mode {values['mode']}",
        ),
        Kind(
            "monster_hp",
            "condition",
            "Monster HP",
            (
                Param(
                    "lo",
                    "int",
                    "At least %",
                    0,
                    low=0,
                    high=100,
                    tip="Its HP share is this or more",
                ),
                Param(
                    "hi",
                    "int",
                    "Below %",
                    optional=True,
                    low=0,
                    high=100,
                    tip="Its HP share is under this; else any",
                ),
            ),
            "The monster's HP, as a share of its maximum",
            summary=lambda values: _share(values["lo"], values.get("hi")),
        ),
        Kind(
            "part_broken",
            "condition",
            "Part broken",
            (
                Param("part", "part", "Part", tip="The body part"),
                Param(
                    "state",
                    "choice",
                    "State",
                    "broken",
                    choices=tuple(_BROKEN),
                    tip="Whether the part has broken on this monster",
                ),
            ),
            "A body part has, or has not, broken on this monster",
            summary=lambda values: f"{values['part']} {values['state']}",
        ),
        Kind(
            "rage",
            "condition",
            "Rage",
            (
                Param(
                    "state",
                    "choice",
                    "State",
                    "enraged",
                    choices=tuple(_RAGE),
                    tip="Whether the monster is enraged",
                ),
            ),
            "The monster is enraged or calm",
            summary=lambda values: str(values["state"]),
        ),
        Kind(
            "hunter_side",
            "condition",
            "Hunter side",
            (
                Param(
                    "sides",
                    "sides",
                    "Sides",
                    choices=SIDES,
                    tip="Any of these sides of the monster; its left is its own",
                ),
            ),
            "The monster's target is on one of these sides of it",
            summary=lambda values: ", ".join(values["sides"]),
        ),
        Kind(
            "chance",
            "condition",
            "Chance",
            (Param("percent", "int", "Percent", low=1, high=100, tip="How often it holds"),),
            "Holds this often; rolled last, once every other block holds",
            summary=lambda values: f"{_format_number(values['percent'])} %",
        ),
        Kind(
            "counter_is",
            "condition",
            "Counter is",
            (
                Param("counter", "var", "Counter", tip=_NAME_TIP),
                Param(
                    "test",
                    "choice",
                    "Test",
                    "at least",
                    choices=tuple(_TESTS),
                    tip="How the counter compares with the value",
                ),
                Param("value", "int", "Value", 1, low=S16[0], high=S16[1], tip="The number"),
            ),
            "A counter the rules and mods share, against a number; it starts at 0",
            summary=lambda values: f"{values['counter']} {values['test']} {values['value']}",
        ),
        Kind(
            "flag_is",
            "condition",
            "Flag is",
            (
                Param("flag", "var", "Flag", tip=_NAME_TIP),
                Param("state", "choice", "State", "set", choices=tuple(_FLAG), tip="Set or clear"),
            ),
            "A flag the rules and mods share is set; it starts clear",
            summary=lambda values: f"{values['flag']} is {values['state']}",
        ),
        Kind(
            "counter_add",
            "effect",
            "Add to counter",
            (
                Param("counter", "var", "Counter", tip=_NAME_TIP),
                Param(
                    "by", "int", "By", 1, low=S16[0], high=S16[1], tip="Added; negative takes away"
                ),
            ),
            "When the path fires, adds to a counter; it stops at the 16-bit limits",
            summary=lambda values: f"{values['counter']} {values['by']:+}",
        ),
        Kind(
            "counter_set",
            "effect",
            "Set counter",
            (
                Param("counter", "var", "Counter", tip=_NAME_TIP),
                Param("to", "int", "To", 0, low=S16[0], high=S16[1], tip="The new value"),
            ),
            "When the path fires, sets a counter",
            summary=lambda values: f"{values['counter']} to {values['to']}",
        ),
        Kind(
            "flag_set",
            "effect",
            "Set flag",
            (
                Param("flag", "var", "Flag", tip=_NAME_TIP),
                Param("state", "choice", "State", "set", choices=tuple(_FLAG), tip="Set or clear"),
            ),
            "When the path fires, sets or clears a flag",
            summary=lambda values: f"{values['flag']} to {values['state']}",
        ),
        Kind(
            "enrage",
            "effect",
            "Enrage",
            (),
            "When the path fires, the monster becomes enraged, roar and all; none while it is",
            summary=lambda _: "starts the rage",
        ),
        Kind(
            "calm",
            "effect",
            "Calm down",
            (),
            "When the path fires, an enraged monster calms down; none while it is calm",
            summary=lambda _: "ends the rage",
        ),
    )
}
"""The schema of a block, by kind name."""


@dataclass
class Block:
    """A node on the canvas. `params` sit flat beside `kind` in the TOML."""

    kind: str
    position: tuple[float, float] = field(metadata=toml("at"))
    """Canvas x, y."""
    params: dict[str, Any] = field(default_factory=dict, metadata={"flat": True})
    next: list[str] = field(default_factory=list)
    """Block ids fed next."""
    play: list[str] = field(default_factory=list)
    """Moves played when a path gets here."""
    label: str = ""


@dataclass
class MoveNode:
    """A move on the canvas."""

    position: tuple[float, float] = field(metadata=toml("at"))
    """Canvas x, y."""
    during: list[str] = field(default_factory=list)
    """Block ids fed while the move plays."""


@dataclass
class Behaviour:
    """The graph: blocks by id and the moves wired into it."""

    blocks: dict[str, Block] = field(default_factory=dict)
    moves: dict[str, MoveNode] = field(default_factory=dict)
    natural_rage: bool = True
    """False: the monster's own anger never enrages it; only an Enrage effect or a mod does."""


Operation = tuple[str, int, int]
"""A condition or effect: its op name (`addresses.EM_COND` / `EM_EFFECT`), arg and value."""


@dataclass
class Rule:
    """A trigger the native seam evaluates every frame: when the live pair is `from_move`'s or in
    `from_main` and has stood `min_frames` (or own move `from_move` has played that long), the
    target (what the monster aims at: its AI target, the player without one) is within `dist`
    and receding or closing as asked, and every one of `conds` holds,
    play `play`, a pair or an own move, and apply `effects`; then wait `cooldown` frames, at most
    `count` times (None: unlimited). A pair rule waits while an own move plays. With no `play`
    the rule only applies its effects and the scan goes on.

    With `event` (key `on`), the rule fires on that monster event instead (`part`: only the
    flinch or break of that part), or on Lua signal `signal` (a board index), under the same
    distance, cooldown and count; `on = "flinch"` plays its move in place of the host's flinch.
    An own move asked while the monster's notice runs waits for combat (else it cuts off the "!"
    and the roar) unless `force`. An op's arg is a part, a side mask or a board var index."""

    play: str | None
    event: Event | None = field(default=None, metadata=toml("on"))
    part: int | None = None
    from_move: str | None = field(default=None, metadata=toml("from"))
    from_main: list[int] = field(default_factory=list)
    min_frames: int = 0
    dist: tuple[float, float] = (0.0, UNLIMITED_DIST)
    receding: bool = False
    closing: bool = False
    mode: int = 0
    cooldown: int = 0
    count: int | None = None
    force: bool = False
    conds: list[Operation] = field(default_factory=list)
    effects: list[Operation] = field(default_factory=list)
    signal: int | None = None
    label: str = ""


@dataclass(frozen=True)
class Path:
    """A walk through the graph that plays a move, or ends at an effect block."""

    blocks: tuple[str, ...]
    """Block ids in order; never empty."""
    play: str | None
    """None: it ends at an effect block and plays nothing."""
    during: str | None
    """The move whose while-playing port feeds `blocks[0]`; None: `blocks[0]` is an event or
    state block with no input."""


# the schema in use

ID = re.compile(r"[a-z][a-z0-9_]*")
"""A block id."""


def event_of(kind: str) -> Event | None:
    """The monster event an event block fires on; None for any other kind, a signal block's too."""
    event = kind.removeprefix(_ON_PREFIX)
    return event if KINDS[kind].role == "event" and event in EVENTS else None


def new_id(graph: Behaviour) -> str:
    """The lowest free block id, `b1`, `b2`, ..."""
    return next(f"b{number}" for number in itertools.count(1) if f"b{number}" not in graph.blocks)


def params(block: Block) -> dict[str, Any]:
    """`block`'s params with its kind's defaults filled in."""
    out = {
        param.name: param.default for param in KINDS[block.kind].params if param.default is not None
    }
    return out | block.params


def part_labels(port_manifest: Manifest) -> dict[int, str]:
    """Every part index with its label: the manifest's first name for it, else `part k`; the
    named ones first."""
    named: dict[int, str] = {}
    for name, part in port_manifest.parts.items():
        named.setdefault(part.index, name)
    return {**named, **{part: f"part {part}" for part in PARTS if part not in named}}


def summary(port_manifest: Manifest, block: Block) -> str:
    """`block`'s values in a line or two, as its kind words them."""
    kind = KINDS[block.kind]
    values = params(block)
    labels = part_labels(port_manifest)
    for param in kind.params:
        if param.type == "part":
            part = values.get(param.name)
            values[param.name] = ANY_PART if part is None else labels.get(part, f"part {part}")
    words = kind.summary or _generic(kind)
    return words(values)


def _generic(kind: Kind) -> Words:
    """`title value` for each value a block has, for a kind that words none."""
    return lambda values: ", ".join(
        f"{param.title.lower()} {_format_number(values[param.name])}"
        for param in kind.params
        if values.get(param.name) is not None
    )


# validation


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: object) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def _check_value(param: Param, value: object, where: str) -> None:
    number = _number(value)
    if param.type == "int":
        need(_int(value), where, f"expected an integer, got {value!r}")
    elif param.type == "float":
        need(number is not None, where, f"expected a number, got {value!r}")
    elif param.type == "choice":
        want = ", ".join(map(repr, param.choices))
        need(value in param.choices, where, f"expected one of {want}, got {value!r}")
    elif param.type == "part":
        need(_int(value) and value in PARTS, where, f"{value!r} is not a part")
    elif param.type in NAMES:
        ok = isinstance(value, str) and ID.fullmatch(value) is not None
        need(ok, where, f"{value!r} is not a name: a lowercase letter, then letters, digits, _")
    elif param.type == "sides":
        ok = (
            isinstance(value, list)
            and bool(value)
            and all(choice in param.choices for choice in value)
        )
        need(ok, where, f"{value!r} is not a list of sides, from " + ", ".join(param.choices))
    else:
        ok = (
            isinstance(value, list)
            and bool(value)
            and all(_int(state) and state in MAIN_STATES for state in value)
        )
        need(ok, where, f"{value!r} is not a list of main states, 0..{MAIN_STATES[-1]}")
    if number is not None:
        need(param.low is None or number >= param.low, where, f"{number} is under {param.low}")
        need(param.high is None or number <= param.high, where, f"{number} is over {param.high}")


def _check_params(kind: Kind, params: dict[str, Any], where: str) -> None:
    known = {param.name for param in kind.params}
    unknown = [name for name in params if name not in known]
    need(not unknown, where, f"unknown param(s) {', '.join(unknown)} for kind {kind.name}")
    for param in kind.params:
        if param.name in params:
            _check_value(param, params[param.name], f"{where}.{param.name}")
        else:
            need(param.optional or param.default is not None, f"{where}.{param.name}", "missing")


def _check_at(position: object, where: str) -> None:
    ok = (
        isinstance(position, tuple | list)
        and len(position) == 2
        and all(_number(value) is not None for value in position)
    )
    need(ok, where, f"expected 2 numbers, got {position!r}")


def _check_names(names: list[str], known: Collection[str], where: str, what: str) -> None:
    for name in names:
        need(name in known, where, f"{name!r} is not in {what}")
    need(len(set(names)) == len(names), where, "names one twice")


def _cycle(blocks: dict[str, Block]) -> str | None:
    """A block on a cycle through `next`, else None."""
    state: dict[str, bool] = {}  # True: on the walk; False: done

    def visit(block_id: str) -> str | None:
        if block_id in state:
            return block_id if state[block_id] else None
        state[block_id] = True
        found = next(
            (
                found_cycle
                for next_id in blocks[block_id].next
                if (found_cycle := visit(next_id)) is not None
            ),
            None,
        )
        state[block_id] = False
        return found

    return next(
        (found_cycle for block_id in blocks if (found_cycle := visit(block_id)) is not None), None
    )


def validate(port_manifest: Manifest) -> None:
    """The graph's own rules: known kinds, params that match them, names that exist, no cycle.
    Paths are checked by `compile`."""
    graph = port_manifest.behaviour
    for block_id, blk in graph.blocks.items():
        where = f"behaviour.blocks.{block_id}"
        need(
            ID.fullmatch(block_id) is not None,
            where,
            "id is a lowercase letter, then letters, digits, _",
        )
        need(blk.kind in KINDS, where, f"kind {blk.kind!r} is not one of " + ", ".join(KINDS))
        _check_params(KINDS[blk.kind], blk.params, where)
        _check_at(blk.position, where + ".at")
        _check_names(blk.next, graph.blocks, where + ".next", "blocks")
        _check_names(blk.play, port_manifest.moves, where + ".play", "moves")
    for name, node in graph.moves.items():
        where = f"behaviour.moves.{name}"
        need(name in port_manifest.moves, where, "is not in moves")
        _check_at(node.position, where + ".at")
        _check_names(node.during, graph.blocks, where + ".during", "blocks")
    cyclic = _cycle(graph.blocks)
    need(cyclic is None, f"behaviour.blocks.{cyclic}", "next leads back to the block")


# paths


def sources(port_manifest: Manifest) -> list[tuple[str, str | None]]:
    """Where paths start, as (block, move): each event or state block nothing feeds, with no
    move, and each block a move's while-playing port feeds, with that move."""
    graph = port_manifest.behaviour
    fed = {block_id for blk in graph.blocks.values() for block_id in blk.next}
    listed = {block_id for node in graph.moves.values() for block_id in node.during}
    out: list[tuple[str, str | None]] = [
        (block_id, None)
        for block_id, blk in graph.blocks.items()
        if KINDS[blk.kind].role in ("event", "state") and block_id not in fed | listed
    ]
    return out + [
        (block_id, name) for name, node in graph.moves.items() for block_id in node.during
    ]


def paths(port_manifest: Manifest) -> list[Path]:
    """Every complete path in the order the brain runs them: those that play nothing, then the
    rest, each in canvas order."""
    graph = port_manifest.behaviour
    out: list[Path] = []

    def walk(trail: tuple[str, ...], during: str | None) -> None:
        blk = graph.blocks[trail[-1]]
        out.extend(Path(trail, move, during) for move in blk.play)
        if KINDS[blk.kind].role == "effect" and not blk.play and not blk.next:
            out.append(Path(trail, None, during))
        for next_id in blk.next:
            if next_id not in trail:  # a cycle is `validate`'s to refuse
                walk((*trail, next_id), during)

    for block_id, during in sources(port_manifest):
        walk((block_id,), during)
    return sorted(out, key=lambda path: _priority(port_manifest, path))


DURING = "during:"
"""The key prefix of a trigger that is a playing move."""
Section = Literal["event", "state", "move"]


@dataclass(frozen=True)
class Trigger:
    """What starts rules: an event kind (one trigger per value of its `trigger_param`), a state
    kind, or a move playing. `rules` are its paths with their places in `paths(m)`, from 1."""

    key: str
    section: Section
    kind: str = ""
    """The root block's kind; empty for a move."""
    name: str = ""
    """The `trigger_param` value of an event kind, or the move."""
    rules: tuple[tuple[int, Path], ...] = ()

    @property
    def ranks(self) -> tuple[int, ...]:
        return tuple(rank for rank, _ in self.rules)


def trigger_key(port_manifest: Manifest, path: Path) -> str:
    """The key of the trigger `path` belongs to: its move's, else its root block's kind."""
    if path.during:
        return DURING + path.during
    blk = port_manifest.behaviour.blocks[path.blocks[0]]
    kind = KINDS[blk.kind]
    return f"{kind.name}:{params(blk).get(kind.trigger_param)}" if kind.trigger_param else kind.name


def triggers(port_manifest: Manifest) -> list[Trigger]:
    """Every trigger, in the order to list them: each event kind (a kind with `trigger_param`:
    each value in use, else one empty), each state kind, then each move with a while-playing
    port, the one whose rules come first first. A trigger with no rules is there, empty."""
    held: dict[str, list[tuple[int, Path]]] = {}
    for rank, path in enumerate(paths(port_manifest), 1):
        held.setdefault(trigger_key(port_manifest, path), []).append((rank, path))
    out: list[Trigger] = []
    for section in ("event", "state"):
        for kind in (candidate for candidate in KINDS.values() if candidate.role == section):
            if not kind.trigger_param:
                out.append(
                    Trigger(kind.name, section, kind.name, "", tuple(held.get(kind.name, ())))
                )
                continue
            named = sorted(key.partition(":")[2] for key in held if key.startswith(f"{kind.name}:"))
            out += [
                Trigger(
                    f"{kind.name}:{name}",
                    section,
                    kind.name,
                    name,
                    tuple(held[f"{kind.name}:{name}"]),
                )
                for name in named
            ] or [Trigger(kind.name, section, kind.name)]
    first = {key: entries[0][0] for key, entries in held.items()}
    moving = sorted(
        (name for name, node in port_manifest.behaviour.moves.items() if node.during),
        key=lambda name: (first.get(DURING + name, math.inf), name),
    )
    return out + [
        Trigger(DURING + name, "move", "", name, tuple(held.get(DURING + name, ())))
        for name in moving
    ]


def _priority(port_manifest: Manifest, path: Path) -> tuple[Any, ...]:
    """No-play paths first, then higher on the canvas: each block's `(y, x)` in order, then the
    played move's."""
    graph = port_manifest.behaviour

    def row(position: tuple[float, float]) -> tuple[float, float]:
        return position[1], position[0]

    node = graph.moves.get(path.play) if path.play is not None else None
    move = row(node.position) if node is not None else (math.inf, math.inf)
    return (
        path.play is not None,
        tuple(row(graph.blocks[block_id].position) for block_id in path.blocks),
        move,
        path.blocks,
        path.play or "",
        path.during or "",
    )


def loose(port_manifest: Manifest) -> list[str]:
    """Block ids on no complete path: an unfinished wiring."""
    used = {block_id for path in paths(port_manifest) for block_id in path.blocks}
    return [block_id for block_id in port_manifest.behaviour.blocks if block_id not in used]


# compiling


def _dist(params: dict[str, Any]) -> dict[str, Any]:
    high = UNLIMITED_DIST if params.get("hi") is None else float(params["hi"])
    return {"dist": (float(params["lo"]), high)}


_APPLY: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "any_time": lambda _: {"from_main": list(MAIN_STATES)},
    "idle": lambda _: {"from_main": [IDLE_MAIN]},
    "host_state": lambda params: {"from_main": list(params["mains"])},
    "played_for": lambda params: {"min_frames": params["frames"]},
    "distance": _dist,
    "hunter_moving": lambda params: {
        "receding": params["way"] == "away",
        "closing": params["way"] == "closer",
    },
    "cooldown": lambda params: {"cooldown": params["frames"]},
    "limit": lambda params: {"count": params["times"]},
    "force": lambda _: {"force": True},
    "mode": lambda params: {"mode": params["mode"]},
}
"""A block kind's fields of the `Rule`; an event block sets `event` and `part` itself."""


def _health(params: dict[str, Any], _: dict[str, int]) -> list[Operation]:
    low, high = params["lo"], params.get("hi")
    if high is not None and low >= high:
        raise ManifestError("hp needs lo < hi")
    return ([("hp_at_least", 0, low)] if low else []) + (
        [] if high is None else [("hp_below", 0, high)]
    )


def _sides(params: dict[str, Any], _: dict[str, int]) -> list[Operation]:
    return [("side", sum(1 << SIDES.index(side) for side in set(params["sides"])), 0)]


_CONDS: dict[str, Callable[[dict[str, Any], dict[str, int]], list[Operation]]] = {
    "monster_hp": _health,
    "part_broken": lambda params, _: [(_BROKEN[params["state"]], params["part"], 0)],
    "rage": lambda params, _: [(_RAGE[params["state"]], 0, 0)],
    "hunter_side": _sides,
    "chance": lambda params, _: [("chance", 0, params["percent"])],
    "counter_is": lambda params, variables: [
        (_TESTS[params["test"]], variables[params["counter"]], params["value"])
    ],
    "flag_is": lambda params, variables: [
        ("var_at_least" if _FLAG[params["state"]] else "var_below", variables[params["flag"]], 1)
    ],
}
_EFFECTS: dict[str, Callable[[dict[str, Any], dict[str, int]], list[Operation]]] = {
    "counter_add": lambda params, variables: [
        ("var_add", variables[params["counter"]], params["by"])
    ],
    "counter_set": lambda params, variables: [
        ("var_set", variables[params["counter"]], params["to"])
    ],
    "flag_set": lambda params, variables: [
        ("var_set", variables[params["flag"]], _FLAG[params["state"]])
    ],
    "enrage": lambda _, _unused: [("enrage", 0, 0)],
    "calm": lambda _, _unused: [("calm", 0, 0)],
}
"""A block kind's ops, given its params and the vars' indices; each may repeat on a path."""
REPEATS = frozenset(_CONDS) | frozenset(_EFFECTS)
_SIGNAL = "on_signal"


def names(port_manifest: Manifest, type_: str) -> list[str]:
    """Every name a `type_` param (`var` or `signal`) of any block holds, sorted: a block of no
    known kind or with no such value adds none. The one place names are collected."""
    found: set[str] = set()
    for blk in port_manifest.behaviour.blocks.values():
        if (kind := KINDS.get(blk.kind)) is None:
            continue
        held = params(blk)
        found |= {
            held[param.name]
            for param in kind.params
            if param.type == type_ and isinstance(held.get(param.name), str)
        }
    return sorted(found)


def _indices(port_manifest: Manifest, type_: str) -> dict[str, int]:
    return {name: index for index, name in enumerate(names(port_manifest, type_))}


def vars(port_manifest: Manifest) -> dict[str, int]:
    """Every counter and flag the graph names -> its index on the monster's board, by name."""
    return _indices(port_manifest, "var")


def signals(port_manifest: Manifest) -> dict[str, int]:
    """Every signal the graph waits for -> its index on the monster's board, by name."""
    return _indices(port_manifest, "signal")


def _ops(
    blocks: list[Block], table: dict[str, Any], variables: dict[str, int], where: str
) -> list[Operation]:
    out: list[Operation] = []
    for blk in blocks:
        if blk.kind in table:
            try:
                out += table[blk.kind](params(blk), variables)
            except ManifestError as error:
                raise ManifestError(f"{where}: {error}") from None
    return out


def _rule(port_manifest: Manifest, path: Path) -> Rule:
    where = (
        "behaviour path "
        + " > ".join(path.blocks)
        + (f" plays {path.play}" if path.play is not None else " plays nothing")
    )
    blocks = [port_manifest.behaviour.blocks[block_id] for block_id in path.blocks]
    kinds = [blk.kind for blk in blocks]
    for kind in kinds:
        need(
            kind in REPEATS or kinds.count(kind) == 1,
            where,
            f"has two {KINDS[kind].title!r} blocks",
        )
    for role in ("event", "state"):
        need(
            [KINDS[kind].role for kind in kinds].count(role) <= 1,
            where,
            f"has more than one {role} block",
        )
    kwargs: dict[str, Any] = {"play": path.play, "from_move": path.during}
    for blk in blocks:
        if blk.kind == _SIGNAL:
            kwargs["signal"] = signals(port_manifest)[params(blk)["name"]]
        elif (event := event_of(blk.kind)) is not None:
            kwargs |= {"event": event, "part": blk.params.get("part")}
        elif blk.kind not in REPEATS:
            kwargs |= _APPLY[blk.kind](params(blk))
    variables = vars(port_manifest)
    kwargs |= {
        "conds": _ops(blocks, _CONDS, variables, where),
        "effects": _ops(blocks, _EFFECTS, variables, where),
    }
    if labels := [blk.label for blk in blocks if blk.label]:
        kwargs["label"] = "; ".join(labels)
    rule = Rule(**kwargs)
    low, high = rule.dist
    need(0 <= low < high, where, "dist needs 0 <= lo < hi")
    need(
        len(rule.conds) <= SEAM_CONDS,
        where,
        f"{len(rule.conds)} conditions, a rule holds {SEAM_CONDS}",
    )
    need(
        len(rule.effects) <= SEAM_EFFECTS,
        where,
        f"{len(rule.effects)} effects, a rule holds {SEAM_EFFECTS}",
    )
    if rule.play is None:
        need(bool(rule.effects), where, "plays nothing and has no effect block")
        need(not (rule.force or rule.mode), where, "force and mode go with a move to play")
    else:
        need(rule.from_move != rule.play, where, "from and play are the same move")
        if port_manifest.moves[rule.play].own:
            need(rule.mode == 0, where, "mode is a pair's: an own move enters its carrier")
        else:
            need(
                rule.event != "flinch",
                where,
                "on = flinch plays an own move, in place of the reaction",
            )
    return rule


def refused(port_manifest: Manifest) -> dict[str, str]:
    """Block id -> why, for every block on a path `compile` refuses (the first reason a block
    has); the cap on the paths is `compile`'s alone."""
    out: dict[str, str] = {}
    for path in paths(port_manifest):
        try:
            _rule(port_manifest, path)
        except ManifestError as error:
            why = str(error).partition(": ")[2]
            for block_id in path.blocks:
                out.setdefault(block_id, why)
    return out


def compile(port_manifest: Manifest) -> list[Rule]:
    """One rule per path, in priority order; `ManifestError` for a bad path."""
    rules = [_rule(port_manifest, path) for path in paths(port_manifest)]
    need(len(rules) <= SEAM_RULES, "behaviour", f"{len(rules)} paths, the seam holds {SEAM_RULES}")
    for what, found, cap in (
        ("counters and flags", vars(port_manifest), BOARD_VARS),
        ("signals", signals(port_manifest), BOARD_SIGNALS),
    ):
        need(len(found) <= cap, "behaviour", f"{len(found)} {what}, the board holds {cap}")
    return rules


# editing


def uses(port_manifest: Manifest, move: str) -> list[str]:
    """Where the graph names `move`, for a refusal."""
    out = [
        f"block {block_id} plays it"
        for block_id, blk in port_manifest.behaviour.blocks.items()
        if move in blk.play
    ]
    node = port_manifest.behaviour.moves.get(move)
    return out + ([f"while {move} plays"] if node is not None and node.during else [])


def rename_move(port_manifest: Manifest, old: str, new: str) -> None:
    """Rename `old` in the play lists and the moves table; the manifest's moves are the
    caller's."""
    need(
        new == old or new not in port_manifest.behaviour.moves,
        f"behaviour.moves.{new}",
        "already exists",
    )
    for blk in port_manifest.behaviour.blocks.values():
        blk.play = [new if name == old else name for name in blk.play]
    port_manifest.behaviour.moves = {
        new if name == old else name: node for name, node in port_manifest.behaviour.moves.items()
    }


def drop_move(port_manifest: Manifest, move: str) -> None:
    """Remove `move`'s node and its entries in the play lists."""
    for blk in port_manifest.behaviour.blocks.values():
        blk.play = [name for name in blk.play if name != move]
    port_manifest.behaviour.moves.pop(move, None)


# schema 1

ROW, COLUMN, LEFT = 200, 280, 400
"""The canvas grid `migrate` lays chains on: a rule a row, a block a column from `LEFT`. The
studio draws a block 241 wide and up to 224 high (`counter_is`) and a move 355 by 77: a column
leaves a gap, a row under a `counter_is` does not. A move that a rule starts from sits left of
`LEFT`, at x = 0."""


_SINCE_V1 = frozenset({"conds", "effects", "signal"})
"""The `Rule` fields a schema 1 rule does not have."""


def _legacy(raw: dict[str, Any], where: str) -> Rule:
    fields = (
        schema_field
        for schema_field in dataclasses.fields(Rule)
        if schema_field.name not in _SINCE_V1
    )
    names = {
        schema_field.metadata.get("toml", schema_field.name): schema_field.name
        for schema_field in fields
    }
    unknown = sorted(set(raw) - set(names))
    need(not unknown, where, f"unknown key(s) {', '.join(unknown)}")
    need("play" in raw, where, "play: missing")
    kwargs = {names[key]: value for key, value in raw.items()}
    if "dist" in kwargs:
        kwargs["dist"] = tuple(kwargs["dist"])
    return Rule(**kwargs)


def _chain(rule: Rule, where: str) -> list[tuple[str, dict[str, Any]]]:
    """The blocks a schema 1 rule becomes, in order."""
    need(bool(rule.from_move or rule.from_main or rule.event), where, "needs from, from_main or on")
    need(rule.event in (None, *EVENTS), where, "on is one of " + ", ".join(map(repr, EVENTS)))
    need(rule.part is None or rule.event in PART_EVENTS, where, "part goes with a flinch or break")
    need(not (rule.receding and rule.closing), where, "cannot be receding and closing")
    low, high = rule.dist
    chain: list[tuple[str, dict[str, Any]]] = []
    if rule.from_main:
        chain.append(("host_state", {"mains": list(rule.from_main)}))
    if rule.event:
        chain.append((_ON_PREFIX + rule.event, {} if rule.part is None else {"part": rule.part}))
    if rule.min_frames:
        chain.append(("played_for", {"frames": rule.min_frames}))
    if rule.dist != Rule("").dist:
        chain.append(
            (
                "distance",
                ({"lo": low} if low else {}) | ({"hi": high} if high != UNLIMITED_DIST else {}),
            )
        )
    if rule.receding or rule.closing:
        chain.append(("hunter_moving", {"way": "away" if rule.receding else "closer"}))
    if rule.mode:
        chain.append(("mode", {"mode": rule.mode}))
    if rule.force:
        chain.append(("force", {}))
    if rule.cooldown:
        chain.append(("cooldown", {"frames": rule.cooldown}))
    if rule.count is not None:
        chain.append(("limit", {"times": rule.count}))
    need(bool(chain), where, f"from {rule.from_move!r} alone has no block to carry it")
    return chain


def migrate(rules: list[dict[str, Any]]) -> Behaviour:
    """The graph a schema 1 `[[rule]]` list becomes: one chain a row, in rule order."""
    graph = Behaviour()
    from_row: dict[str, int] = {}
    play_row: dict[str, int] = {}
    width = 0
    for row, raw in enumerate(rules):
        where = f"rule[{row}]"
        rule = _legacy(raw, where)
        play: str = raw["play"]  # `_legacy` saw it
        chain = _chain(rule, where)
        ids = []
        for col, (kind, params) in enumerate(chain):
            ids.append(new_id(graph))
            graph.blocks[ids[-1]] = Block(
                kind, (float(LEFT + col * COLUMN), float(row * ROW)), params
            )
        for here, there in itertools.pairwise(ids):
            graph.blocks[here].next.append(there)
        graph.blocks[ids[0]].label = rule.label
        graph.blocks[ids[-1]].play.append(play)
        if rule.from_move is not None:
            from_row.setdefault(rule.from_move, row)
            graph.moves.setdefault(rule.from_move, MoveNode((0.0, 0.0))).during.append(ids[0])
        play_row.setdefault(play, row)
        graph.moves.setdefault(play, MoveNode((0.0, 0.0)))
        width = max(width, len(chain))
    for name, node in graph.moves.items():
        if name in from_row:
            node.position = (0.0, float(from_row[name] * ROW))
        else:
            node.position = (float(LEFT + width * COLUMN), float(play_row[name] * ROW))
    return graph
