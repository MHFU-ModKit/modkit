# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which of a species row's script variables a modder can use, and who else keeps each one.

    s = vars.survey(prog, game.species_overlay(75))     # {1: Var(1, ENGINE, ...), 2: Var(2, FREE,
    ...), ...} vars.free(s)                           # [2]

`set_var`, `reset_var`, `if_var` and `if_var3_zero` name a variable, 1 to 9 (`catalogue.VARS`).
Variables 1 to 4 are bytes of the monster (`BYTE`); 5 to 9 call species code and keep nothing
(`CODE`). Of the bytes, the engine owns what `ENGINE` says it does, for every species; a mere
zeroing is a reset, not ownership. A variable is, in order: ENGINE, SPECIES (the species overlay
stores to its byte or calls a helper that does, `HELPERS`), SCRIPT (the script names it), else
FREE: safe to keep a value in.

The species scan reads the overlay's code only: stores (`sb`, `sh`, `sw`) at exactly a variable's
offset, through any base register, and `jal` to a helper. The engine's own code has other structs
with a field at the same offset, so it is never scanned. Without an overlay the survey sees the
script and the engine only.
"""

from __future__ import annotations

import zlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from mhfu import addresses, mips
from mhfu.addresses import Address
from mhfu.overlay import Overlay
from rabbitizer import InstrId

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import ir
from mhfu_ai_script.opcodes import Opcode

__all__ = [
    "BYTE",
    "CODE",
    "ENGINE",
    "HELPERS",
    "MEANING",
    "Fact",
    "Helper",
    "Kind",
    "Sites",
    "Var",
    "free",
    "scan",
    "survey",
    "var_of",
]


class Kind(StrEnum):
    FREE = "free"
    SCRIPT = "script"
    ENGINE = "engine"
    SPECIES = "species"
    CODE = "code"


MEANING: Mapping[Kind, str] = {
    Kind.FREE: "free: nothing keeps a value in it, safe to use",
    Kind.SCRIPT: "script: this script keeps a value in it, safe only as the script does",
    Kind.ENGINE: "engine: the engine writes it every frame, not safe",
    Kind.SPECIES: "species: the species' own code stores to it, not safe",
    Kind.CODE: "code: species code answers it and no byte keeps a value, not safe",
}
"""What each kind says to a modder, for every place that shows one."""

BYTE: Mapping[int, int] = {
    1: addresses.ENTITY.SCRIPT_VAR_1,
    2: addresses.ENTITY.SCRIPT_VAR_2,
    3: addresses.ENTITY.SCRIPT_VAR_3,
    4: addresses.ENTITY.SCRIPT_VAR_4,
}
"""The variables that are a byte of the entity, with its offset."""
CODE: Mapping[int, tuple[int, int]] = {
    5: (0x94, 0x98),
    6: (0x9C, 0xA0),
    7: (0xA4, 0xA8),
    8: (0xCC, 0xD0),
    9: (0xD4, 0xD8),
}
"""The species vtable slots `set_var` and `if_var` call for the variables without a byte."""


@dataclass(frozen=True)
class Fact:
    """One thing the engine does to a variable."""

    text: str
    owns: bool = False
    """The engine keeps the variable itself; false for a mere reset."""
    opcode: str | None = None
    """An AI-script op that has this effect, counted in the script."""


_STEP = f"{addresses.MONSTER_STEP.name} (every species)"
_SPAWN = Fact(f"{addresses.MONSTER_SPAWN_INIT.name} zeroes it at spawn")
ENGINE: Mapping[int, tuple[Fact, ...]] = {
    1: (Fact(f"{_STEP} counts it down every frame while +0x4C4 is 0", owns=True), _SPAWN),
    2: (
        _SPAWN,
        Fact(f"{addresses.MAIN6_ENTRY_CLEAR.name} zeroes it on entering main 6"),
        Fact(f"{addresses.CLEAR_COUNTERS.name} zeroes it", opcode="clear_counters"),
    ),
    3: (
        Fact(
            f"{_STEP} zeroes it every frame while {addresses.ENTITY.COMBAT_MODE.name} is 1,"
            " else counts it down",
            owns=True,
        ),
        _SPAWN,
    ),
}
"""What the engine does to each variable (checked statically over every species vtable)."""


@dataclass(frozen=True)
class Helper:
    """A game_task function that writes a variable when a species calls it."""

    var: int
    function: Address
    text: str


HELPERS = (
    Helper(1, addresses.SET_SCRIPT_VAR_1, "sets it to 2"),
    Helper(2, addresses.GAUGE_A_LATCH, "sets it to 1 when gauge A runs out"),
)
"""The shared writers; an overlay that calls one owns the variable's value in that species."""

_STORES = frozenset([InstrId.cpu_sb, InstrId.cpu_sh, InstrId.cpu_sw])
_SCANNED: dict[tuple[int, int, int], Sites] = {}


@dataclass(frozen=True)
class Sites:
    """What an overlay's code does to the variables."""

    stores: Mapping[int, int]
    """Stores at a variable's offset, by variable."""
    calls: Mapping[int, int]
    """`jal`s to each helper, by its address."""


@dataclass(frozen=True)
class Var:
    number: int
    kind: Kind
    uses: int
    """Script nodes that name it."""
    why: tuple[str, ...]
    """Who else writes it, one short line each."""

    @property
    def reasons(self) -> tuple[str, ...]:
        """What to tell a modder of the kind: how much the script names it, then `why`."""
        count = self.uses
        if count == 0:
            named = "no script node names it"
        else:
            named = "1 script node names it" if count == 1 else f"{count} script nodes name it"
        return (named, *self.why)


def var_of(opcode: Opcode, args: Mapping[str, ir.Value]) -> int | None:
    """The script variable 1 to 9 a node of `opcode` with `args` sets or tests; None for none."""
    if opcode.name == "if_var3_zero":
        return 3
    value = next(
        (
            args.get(operand.name)
            for operand in cat.entry(opcode).operands
            if operand.fmt is cat.Fmt.VAR
        ),
        None,
    )
    return value if isinstance(value, int) and 1 <= value <= cat.VARS else None


def scan(overlay: Overlay) -> Sites:
    """The overlay's stores to a variable's byte and calls of a helper; kept per overlay content,
    as the scan decodes all of its code."""
    key = (overlay.load, len(overlay.file), zlib.crc32(overlay.file))
    if key not in _SCANNED:
        by_offset = {offset: var_number for var_number, offset in BYTE.items()}
        fns = {helper.function for helper in HELPERS}
        stores: Counter[int] = Counter()
        calls: Counter[int] = Counter()
        for ins in mips.instructions(overlay, overlay.text.start, overlay.text.stop):
            if ins.uniqueId in _STORES:
                if (var_number := by_offset.get(ins.getProcessedImmediate())) is not None:
                    stores[var_number] += 1
            elif ins.uniqueId == InstrId.cpu_jal and ins.getInstrIndexAsVram() in fns:
                calls[ins.getInstrIndexAsVram()] += 1
        _SCANNED[key] = Sites(dict(stores), dict(calls))
    return _SCANNED[key]


def survey(program: ir.Program, overlay: Overlay | None = None) -> dict[int, Var]:
    """Every variable, 1 to `catalogue.VARS`, as `program` and the engine use it and, with `overlay`
    (the species overlay that serves the row), as its code does."""
    ops = {fact.opcode for facts in ENGINE.values() for fact in facts if fact.opcode}
    named: Counter[int] = Counter()
    counted: Counter[str] = Counter()
    for node in program.nodes():
        if isinstance(node, ir.Insn | ir.Block):
            if (var_number := var_of(node.opcode, node.args)) is not None:
                named[var_number] += 1
            if node.opcode.name in ops:
                counted[node.opcode.name] += 1
    sites = None if overlay is None else scan(overlay)
    return {
        var_number: _var(var_number, named[var_number], sites, counted)
        for var_number in range(1, cat.VARS + 1)
    }


def _var(var_number: int, uses: int, sites: Sites | None, counted: Mapping[str, int]) -> Var:
    if var_number not in BYTE:
        set_, test = CODE[var_number]
        return Var(
            var_number,
            Kind.CODE,
            uses,
            (f"no byte: set_var calls vtable +0x{set_:X}, if_var +0x{test:X}",),
        )
    facts = ENGINE.get(var_number, ())
    why = [
        fact.text + _in_script(counted[fact.opcode]) if fact.opcode else fact.text for fact in facts
    ]
    stores = 0 if sites is None else sites.stores.get(var_number, 0)
    called = (
        []
        if sites is None
        else [
            (helper, sites.calls.get(helper.function, 0))
            for helper in HELPERS
            if helper.var == var_number
        ]
    )
    if stores:
        why.append(
            f"{stores} store{'' if stores == 1 else 's'} in the species overlay hit its byte"
        )
    for helper, call_count in called:
        if call_count:
            plural = "" if call_count == 1 else "s"
            why.append(
                f"{call_count} call{plural} to {helper.function.name} in the species overlay: it "
                f"{helper.text}"
            )
    if any(fact.owns for fact in facts):
        kind = Kind.ENGINE
    elif stores or any(call_count for _, call_count in called):
        kind = Kind.SPECIES
    else:
        kind = Kind.SCRIPT if uses else Kind.FREE
    if sites is None and kind in (Kind.FREE, Kind.SCRIPT):
        why.append("the species overlay is not scanned")
    return Var(var_number, kind, uses, tuple(why))


def _in_script(count: int) -> str:
    return f" ({count} in this script)" if count else ""


def free(variables: Mapping[int, Var]) -> list[int]:
    """The variables a script may keep a value in, ascending."""
    return sorted(variable.number for variable in variables.values() if variable.kind is Kind.FREE)
