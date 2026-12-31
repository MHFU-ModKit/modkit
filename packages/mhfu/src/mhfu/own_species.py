# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the engine must change for a second species number to run a family's code.

Each load of ENTITY.SPECIES is followed on its own, through branches and calls, over five values
of the number: the own one, the family, 0 (the unwritten ENTITY.FAMILY), the player and the
comrade. A load whose tests tell own from family has to read ENTITY.FAMILY; a table the number
indexes needs a row for the own number.
"""

from __future__ import annotations

import bisect
import struct
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from rabbitizer import InstrId, Instruction

from . import addresses
from .eboot import Eboot
from .files import EM_SPECIES, Extracted, em_label
from .memory import Space, Unmapped
from .mips import (
    EQUALITY_BRANCHES,
    EXTEND_WIDTHS,
    IMMEDIATE_OPS,
    REGISTER_OPS,
    SHIFT_OPS,
    SIGN_BRANCHES,
    WORD_MASK,
    ZERO_BRANCHES,
    Code,
    Gpr,
    move_source,
    sign_extend,
    signed,
)
from .overlay import Overlay

__all__ = [
    "Analysis",
    "Event",
    "Found",
    "Load",
    "MAPPED_CALLS",
    "OWNER_CALLS",
    "Table",
    "analyse",
    "classify",
    "render",
    "set_words",
]

OWN = int(addresses.OWN_SPECIES)
FAMILY = int(addresses.OWN_SPECIES_FAMILY)
PLAYER, COMRADE = 4, 0x0C
"""ENTITY.SPECIES of the two that are no monster; their ENTITY.FAMILY stays 0."""
NUMBERS = (OWN, FAMILY, 0, PLAYER, COMRADE)
_OWN, _FAMILY, _ZERO, _PLAYER, _COMRADE = range(5)
FAMILY_OVERLAY = em_label(FAMILY) if FAMILY in EM_SPECIES else ""
MODULES = ("eboot", "game_task", "game_sub", FAMILY_OVERLAY)
_SPECIES = int(addresses.ENTITY.SPECIES)
MAPPED_CALLS = frozenset(
    int(one)
    for one in (
        addresses.SIZE_ROLL_CALL,
        addresses.SIZE_SLAIN_CALL,
        addresses.SIZE_KILL_CALL,
        addresses.SIZE_CAPTURE_CALL,
    )
)
"""Calls that take the number in a1 and are handed its family by a stub (rows of hooks.toml)."""
OWNER_CALLS = frozenset({int(addresses.MODEL_EFFECT_SPAWN_CALL)})
"""Calls of a function that looks up the family's model: a stub answers by owner (hooks.toml)."""
_SETS = int(addresses.EM75_VOLUME_SETS)
_LOOKUP = int(addresses.MODEL_FILE_SLOT)
_ARGUMENTS = (Gpr.a0, Gpr.a1, Gpr.a2, Gpr.a3, Gpr.t0, Gpr.t1, Gpr.t2, Gpr.t3)
_CLOBBERED = (Gpr.at, Gpr.v0, Gpr.v1, Gpr.t4, Gpr.t5, Gpr.t6, Gpr.t7, Gpr.t8, Gpr.t9, Gpr.ra)
_SIZES = {
    InstrId.cpu_lb: (1, True),
    InstrId.cpu_lbu: (1, False),
    InstrId.cpu_lh: (2, True),
    InstrId.cpu_lhu: (2, False),
    InstrId.cpu_lw: (4, False),
}
_WIDTH = 4
"""Values a register holds at once before constants are dropped."""

Lanes = tuple[int | None, ...]


class Value(NamedTuple):
    """A word per number in NUMBERS; `tainted` when it was made from the load being followed."""

    lanes: Lanes
    tainted: bool


def _constant(word: int) -> Value:
    return Value((word & WORD_MASK,) * len(NUMBERS), False)


_NUMBER = Value(NUMBERS, True)
_UNKNOWN = Value((None,) * len(NUMBERS), True)
_ANY = Value((None,) * len(NUMBERS), False)
Values = frozenset[Value]
State = dict[object, Values]
_NOTHING: Values = frozenset()


class Event(NamedTuple):
    """One use of the followed number: `detail` is per kind."""

    kind: str
    module: str
    address: int
    detail: tuple[int | None, ...] = ()


@dataclass(frozen=True)
class Load:
    """A load of the byte at ENTITY.SPECIES."""

    module: str
    address: int


@dataclass(frozen=True, order=True)
class Table:
    """A table indexed by the number itself: the row of number 0 and the row's bytes."""

    address: int
    stride: int


@dataclass
class Found:
    """What the game's modules say a second number needs."""

    loads: list[Load] = field(default_factory=list)
    """The loads that have to read ENTITY.FAMILY."""
    tables: list[Table] = field(default_factory=list)
    faults: list[str] = field(default_factory=list)
    """Why the list cannot be used; empty on a good game."""
    undecided: list[Event] = field(default_factory=list)
    """Uses of the number whose outcome the binaries do not settle."""
    sets: list[tuple[int, int]] = field(default_factory=list)
    """The words that form the family's volume set table, see set_words."""


class Analysis:
    """The modules' code, followed from a load of the number to what uses it."""

    def __init__(self, modules: Mapping[str, Eboot | Overlay]) -> None:
        self.modules = modules
        self.memory = Space(list(modules.values()))
        self.codes = {name: Code(module, module.text) for name, module in modules.items()}
        self.starts = {name: self._starts(name) for name in modules}
        self._walks: dict[object, tuple[frozenset[Event], Values]] = {}

    # --- where functions are ---

    def _starts(self, name: str) -> list[int]:
        """Code's entries, and the functions only a data word names (virtual ones)."""
        module, code = self.modules[name], self.codes[name]
        labels = {spot for switch in code.switches.values() for spot in switch.targets}
        out = set(code.entries)
        for source in self.modules.values():
            for word in _data_words(source):
                if word in module.text and not word % 4 and word not in labels:
                    if word - 8 in module.text and code.instruction_at(word - 8).isReturn():
                        out.add(word)
        return sorted(out)

    def function(self, name: str, address: int) -> range:
        """The addresses of the function around `address`."""
        starts = self.starts[name]
        index = bisect.bisect_right(starts, address)
        stop = starts[index] if index < len(starts) else self.modules[name].text.stop
        return range(starts[index - 1], stop)

    def module_of(self, target: int, caller: str) -> str | None:
        """The module a call to `target` lands in, the caller's first."""
        for name in (caller, *self.modules):
            if target in self.modules[name].text:
                return name
        return None

    def loads(self) -> Iterator[Load]:
        """Every load of a byte at ENTITY.SPECIES off a register that is not the stack."""
        for name, code in self.codes.items():
            for ins in code:
                if (
                    ins.uniqueId in (InstrId.cpu_lb, InstrId.cpu_lbu)
                    and ins.rs != Gpr.sp
                    and ins.getProcessedImmediate() == _SPECIES
                ):
                    yield Load(name, ins.vram)

    def constants(self) -> Iterator[Load]:
        """Every instruction that loads the family's number as a constant."""
        for name, code in self.codes.items():
            for ins in code:
                if (
                    ins.uniqueId in (InstrId.cpu_addiu, InstrId.cpu_ori)
                    and ins.rs == Gpr.zero
                    and ins.getProcessedImmediate() == FAMILY
                ):
                    yield Load(name, ins.vram)

    def family_lookups(self) -> set[tuple[str, int]]:
        """The calls of MODEL_FILE_SLOT the family's number reaches as a constant."""
        return {
            (one.module, one.address)
            for constant in self.constants()
            for one in self.follow(constant)
            if one.kind == "lookup"
        }

    def callers(self, name: str, address: int) -> set[tuple[str, int]]:
        """The calls of the function around `address` in module `name`."""
        start = self.function(name, address).start
        return {
            (other, site)
            for other, code in self.codes.items()
            for site in code.callers(start)
            if self.module_of(start, other) == name
        }

    # --- following one load ---

    def follow(self, load: Load) -> frozenset[Event]:
        """Every use of the number `load` reads."""
        where = self.function(load.module, load.address)
        seeds = {load.address: frozenset({_NUMBER})}
        events, returned = self.walk(load.module, where.start, {}, seeds)
        if not events and not returned:
            events, returned = self.walk(load.module, load.address, {}, seeds)
        return events | self._returned(load.module, where.start, returned, set())

    def _returned(
        self, name: str, start: int, values: Values, seen: set[tuple[str, int]]
    ) -> frozenset[Event]:
        """What the callers of a function that returns the number do with it."""
        if not values or (name, start) in seen:
            return frozenset()
        seen.add((name, start))
        sites = [
            (other, site)
            for other, code in self.codes.items()
            for site in code.callers(start)
            if self.module_of(start, other) == name
        ]
        if not sites:
            return frozenset({Event("returned", name, start)})
        events: set[Event] = set()
        for other, site in sites:
            where = self.function(other, site)
            found, again = self.walk(other, where.start, {}, {site: values})
            events |= found | self._returned(other, where.start, again, seen)
        return frozenset(events)

    def walk(
        self, name: str, start: int, entry: State, seeds: Mapping[int, Values]
    ) -> tuple[frozenset[Event], Values]:
        """Run the function from `start`; `seeds` gives the register value made at a site."""
        key = (name, start, frozenset(entry.items()), frozenset(seeds.items()))
        if key not in self._walks:
            self._walks[key] = (frozenset(), frozenset())
            self._walks[key] = _Walk(self, name, start, seeds).run(entry)
        return self._walks[key]


class _Walk:
    def __init__(
        self, analysis: Analysis, name: str, start: int, seeds: Mapping[int, Values]
    ) -> None:
        self.analysis, self.name, self.seeds = analysis, name, seeds
        self.code = analysis.codes[name]
        self.where = analysis.function(name, start)
        self.start = start
        self.events: set[Event] = set()
        self.returned: set[Value] = set()
        self.states: dict[int, State] = {}
        self.work: list[int] = []

    def run(self, entry: State) -> tuple[frozenset[Event], Values]:
        self.push(self.start, entry)
        while self.work:
            address = self.work.pop()
            self.block(address, dict(self.states[address]))
        return frozenset(self.events), frozenset(self.returned)

    def push(self, address: int, state: State) -> None:
        if address not in self.where:
            return
        old = self.states.get(address)
        if old is None:
            self.states[address] = dict(state)
            self.work.append(address)
            return
        changed = False
        for register, values in state.items():
            union = _narrow(old.get(register, _NOTHING) | values)
            if union != old.get(register):
                old[register] = union
                changed = True
        if changed and address not in self.work:
            self.work.append(address)

    def note(self, kind: str, address: int, *detail: int | None) -> None:
        self.events.add(Event(kind, self.name, address, detail))

    # --- flow ---

    def block(self, address: int, state: State) -> None:
        while address in self.where:
            ins = self.code.instruction_at(address)
            slot = address + 4
            if ins.isBranch():
                self.branch(ins, state)
                taken = dict(state)
                if slot in self.where:
                    self.step(self.code.instruction_at(slot), taken)
                self.push(ins.getBranchVramGeneric(), taken)
                if not ins.isUnconditionalBranch():
                    self.push(address + 8, state if ins.isBranchLikely() else taken)
                return
            if ins.isJump():
                if slot in self.where:
                    self.step(self.code.instruction_at(slot), state)
                if not self.jump(ins, state):
                    return
                address += 8
            else:
                self.step(ins, state)
                address = slot
            if address in self.states:
                self.push(address, state)
                return

    def jump(self, ins: Instruction, state: State) -> bool:
        """Whether the flow goes on behind the delay slot."""
        address = ins.vram
        if ins.uniqueId == InstrId.cpu_jal:
            self.call(address, ins.getInstrIndexAsVram(), state)
        elif ins.uniqueId == InstrId.cpu_jalr:
            self.call(address, None, state)
        elif ins.uniqueId == InstrId.cpu_j:
            target = ins.getInstrIndexAsVram()
            if target in self.where:
                self.push(target, state)
                return False
            self.call(address, target, state)
            self.returned |= _tainted(state.get(Gpr.v0, _NOTHING))
            return False
        elif ins.isReturn():
            self.returned |= _tainted(state.get(Gpr.v0, _NOTHING))
            return False
        else:  # jr through a table or a register
            for value in _tainted(state.get(ins.rs, _NOTHING)):
                self.decide(address, value)
            switch = self.code.switch(address)
            for target in set(switch.targets) if switch else ():
                self.push(target, state)
            return False
        if address in self.seeds:
            state[Gpr.v0] = self.seeds[address]
        return True

    def call(self, address: int, target: int | None, state: State) -> None:
        if address in MAPPED_CALLS and _tainted(numbers := state.get(Gpr.a1, _NOTHING)):
            state[Gpr.a1] = frozenset(map(_mapped, numbers))
        if target == _LOOKUP and _tainted(state.get(Gpr.a1, _NOTHING)):
            self.note("lookup", address)
        passed: State = {
            register: values
            for register in _ARGUMENTS
            if _tainted(values := state.get(register, _NOTHING))
        }
        returned = _NOTHING
        if passed:
            module = None if target is None else self.analysis.module_of(target, self.name)
            if target is None:
                self.note("virtual", address)
            elif module is None:
                self.note("outside", address, target)
            else:
                events, returned = self.analysis.walk(module, target, passed, {})
                self.events |= events
        for register in (*_CLOBBERED, *_ARGUMENTS):
            state.pop(register, None)
        if returned:
            state[Gpr.v0] = returned

    def branch(self, ins: Instruction, state: State) -> None:
        unique_id = ins.uniqueId
        if unique_id in EQUALITY_BRANCHES:
            equal = EQUALITY_BRANCHES[unique_id]
            zero = frozenset({_constant(0)})
            right = zero if unique_id in ZERO_BRANCHES else self.get(state, ins.rt)
            self.compare(
                ins.vram, self.get(state, ins.rs), right, lambda one, two: (one == two) == equal
            )
        elif unique_id in SIGN_BRANCHES:
            taken = SIGN_BRANCHES[unique_id][0]
            self.compare(
                ins.vram,
                self.get(state, ins.rs),
                frozenset({_constant(0)}),
                lambda one, _: taken(signed(one)),
            )

    def compare(
        self, address: int, left: Values, right: Values, holds: Callable[[int, int], bool]
    ) -> None:
        if not left or not right:
            if _tainted(left or right):
                self.note("unknown", address)
            return
        for one in left:
            for two in right:
                if one.tainted or two.tainted:
                    self.decide(address, _lanes(_truth(holds), one, two))

    def decide(self, address: int, value: Value) -> None:
        """A branch or jump on `value`: every number's outcome, or unknown."""
        if value.lanes[_OWN] is None or value.lanes[_FAMILY] is None:
            self.note("unknown", address)
        else:
            self.note("test", address, *value.lanes)

    # --- one instruction ---

    def get(self, state: State, register: object) -> Values:
        if register == Gpr.zero:
            return frozenset({_constant(0)})
        return state.get(register, _NOTHING)

    def put(self, state: State, register: object, values: Iterable[Value]) -> None:
        if register == Gpr.zero or register is None:
            return
        narrowed = _narrow(frozenset(values))
        if narrowed:
            state[register] = narrowed
        else:
            state.pop(register, None)

    def step(self, ins: Instruction, state: State) -> None:
        if ins.isNop():
            return
        if ins.doesLoad():
            self.load(ins, state)
        elif ins.doesStore():
            self.store(ins, state)
        else:
            self.compute(ins, state)
        if ins.vram in self.seeds and not ins.doesLink():
            self.put(state, ins.getDestinationGpr(), self.seeds[ins.vram])

    def compute(self, ins: Instruction, state: State) -> None:
        unique_id = ins.uniqueId
        destination = ins.getDestinationGpr()
        if (source := move_source(ins)) is not None:
            self.put(state, destination, self.get(state, source))
        elif unique_id == InstrId.cpu_lui:
            self.put(state, destination, {_constant(ins.getProcessedImmediate() << 16)})
        elif unique_id in IMMEDIATE_OPS:
            operation, immediate = IMMEDIATE_OPS[unique_id], ins.getProcessedImmediate()
            self.apply(
                state, destination, [ins.rs], lambda word: operation(word, immediate & WORD_MASK)
            )
        elif unique_id in SHIFT_OPS:
            shift, amount = SHIFT_OPS[unique_id], ins.sa
            self.apply(state, destination, [ins.rt], lambda word: shift(word, amount))
        elif unique_id in EXTEND_WIDTHS:
            width = EXTEND_WIDTHS[unique_id]
            self.apply(state, destination, [ins.rt], lambda word: sign_extend(word, width))
        elif unique_id in REGISTER_OPS:
            self.apply(state, destination, [ins.rs, ins.rt], REGISTER_OPS[unique_id])
        elif unique_id in (InstrId.cpu_movz, InstrId.cpu_movn):
            wanted = unique_id == InstrId.cpu_movz
            self.compare(
                ins.vram,
                self.get(state, ins.rt),
                frozenset({_constant(0)}),
                lambda word, _: (word == 0) == wanted,
            )
            self.put(state, destination, self.get(state, destination) | self.get(state, ins.rs))
        else:
            reads = [ins.rs] if ins.readsRs() else []
            reads += [ins.rt] if ins.readsRt() else []
            if any(_tainted(self.get(state, register)) for register in reads):
                self.put(state, destination, {_UNKNOWN})
                if destination is None:
                    self.note("opaque", ins.vram)
            else:
                self.put(state, destination, ())

    def apply(
        self,
        state: State,
        destination: object,
        sources: Sequence[object],
        operation: Callable[..., int],
    ) -> None:
        operands = [self.get(state, source) for source in sources]
        if not all(operands):
            tainted = any(_tainted(values) for values in operands)
            self.put(state, destination, {_UNKNOWN} if tainted else ())
        elif len(operands) == 1:
            self.put(state, destination, {_lanes(operation, one) for one in operands[0]})
        else:
            left, right = operands
            pairs = {(first, second) for first in left for second in right}
            if _tainted(left) and _tainted(right):
                # both hold the number on the same paths; a mix of two paths is no index
                pairs = {pair for pair in pairs if pair[0].tainted == pair[1].tainted}
            self.put(state, destination, {_lanes(operation, *pair) for pair in pairs})

    def load(self, ins: Instruction, state: State) -> None:
        unique_id, destination = ins.uniqueId, ins.getDestinationGpr()
        offset = ins.getProcessedImmediate()
        if ins.rs == Gpr.sp:
            self.put(state, destination, state.get(("sp", offset), _NOTHING))
            return
        out: set[Value] = set()
        for value in _tainted(self.get(state, ins.rs)):
            if unique_id not in _SIZES:
                self.note("opaque", ins.vram)
                continue
            at = tuple(
                None if lane is None else (lane + offset) & WORD_MASK for lane in value.lanes
            )
            if at[_ZERO] is None or at[_OWN] is None:
                self.note("dynamic", ins.vram)
                out.add(_UNKNOWN)
                continue
            self.table(ins.vram, at, offset)
            out.add(self.read(at, *_SIZES[unique_id]))
        self.put(state, destination, out)

    def table(self, address: int, at: Lanes, offset: int) -> None:
        """An access at `at`; a direct table's row 0 and stride when the number is the index."""
        zero, player = at[_ZERO], at[_PLAYER]
        if zero is None or player is None:
            self.note("table", address)
            return
        stride = (player - zero) // PLAYER
        direct = stride > 0 and all(
            lane == zero + number * stride for lane, number in zip(at, NUMBERS, strict=True)
        )
        self.note("table", address, *((self.row(zero - offset, stride), stride) if direct else ()))

    def row(self, base: int, stride: int) -> int:
        """Row 0 from a base that may hold a column: the address the function forms in the row."""
        inside = [
            pair.value
            for pair in self.code.pairs
            if pair.low_address in self.where and base - stride < pair.value <= base
        ]
        return max(inside, default=base)

    def read(self, at: Lanes, size: int, sign: bool) -> Value:
        """The words at each number's address; the own number's row is the family's, once copied."""
        words: list[int | None] = []
        for index, lane in enumerate(at):
            where = at[_FAMILY] if index == _OWN else lane
            try:
                raw = None if where is None else self.analysis.memory.read(where, size)
            except Unmapped:
                raw = None
            if raw is None:
                words.append(None)
            else:
                words.append(int.from_bytes(raw, "little", signed=sign) & WORD_MASK)
        return Value(tuple(words), True)

    def store(self, ins: Instruction, state: State) -> None:
        offset = ins.getProcessedImmediate()
        stored = self.get(state, ins.rt) if ins.readsRt() else _NOTHING
        if ins.rs == Gpr.sp:
            self.put(state, ("sp", offset), stored)
        elif _tainted(stored) or _tainted(self.get(state, ins.rs)):
            self.note("store", ins.vram)


def _mapped(value: Value) -> Value:
    """The number as the stub of a MAPPED_CALLS call passes it on."""
    lanes = list(value.lanes)
    lanes[_OWN] = lanes[_FAMILY]
    return Value(tuple(lanes), value.tainted)


def _tainted(values: Iterable[Value]) -> set[Value]:
    return {value for value in values if value.tainted}


def _narrow(values: Values) -> Values:
    """Too many values become one that stands for any; a union only ever moves up."""
    if _UNKNOWN in values:
        return frozenset({_UNKNOWN})
    if _ANY not in values and len(values) <= _WIDTH:
        return values
    kept = frozenset(value for value in values if value.tainted)
    return kept | {_ANY} if len(kept) < _WIDTH else frozenset({_UNKNOWN})


def _truth(holds: Callable[[int, int], bool]) -> Callable[..., int]:
    return lambda left, right: int(holds(left, right))


def _lanes(operation: Callable[..., int], *values: Value) -> Value:
    lanes = tuple(
        None if None in row else operation(*row) & WORD_MASK
        for row in zip(*(value.lanes for value in values), strict=True)
    )
    return Value(lanes, any(value.tainted for value in values))


def _data_words(module: Eboot | Overlay) -> Iterator[int]:
    stop = module.initialised.stop if isinstance(module, Overlay) else module.end
    data = module.read(module.text.stop, (stop - module.text.stop) & ~3)
    for (word,) in struct.iter_unpack("<I", data):
        yield word


# --- the verdicts ---

UNDECIDED = ("unknown", "virtual", "outside", "returned", "opaque", "store")


def _differs(event: Event) -> bool:
    return event.kind == "test" and event.detail[_OWN] != event.detail[_FAMILY]


def classify(load: Load, events: Iterable[Event], found: Found) -> None:
    """Sorts one followed load into the list, the faults or the undecided uses."""
    events = list(events)
    if not any(map(_differs, events)):
        found.undecided += [
            Event(one.kind, one.module, one.address) for one in events if one.kind in UNDECIDED
        ]
        return
    found.loads.append(load)
    where = f"{load.module} {load.address:#010x}"
    for other in sorted({one.kind for one in events} - {"test"}):
        found.faults.append(f"{where} feeds more than tests: {other}")
    for event in events:
        if (
            event.kind == "test"
            and len({event.detail[index] for index in (_ZERO, _PLAYER, _COMRADE)}) > 1
        ):
            found.faults.append(
                f"{where}: the unwritten byte reads unlike a player at {event.address:#010x}"
            )


def _rows(events: Iterable[Event]) -> list[Table]:
    """One table per block of direct accesses: row 0 starts at the lowest base."""
    bases = sorted(
        {
            (stride, base)
            for base, stride in (one.detail for one in events if one.detail)
            if base and stride
        }
    )
    out: list[Table] = []
    for stride, base in bases:
        if out and out[-1].stride == stride and base - out[-1].address < stride:
            continue
        out.append(Table(base, stride))
    return out


class _Species:
    """Which tables hold a row for every species."""

    def __init__(self, analysis: Analysis) -> None:
        self.memory = analysis.memory
        self.formed = sorted(
            {
                pair.value
                for code in analysis.codes.values()
                for pair in code.pairs
                if code.instruction_at(pair.low_address).uniqueId == InstrId.cpu_addiu
            }
        )

    def holds(self, table: Table) -> bool:
        """No code forms the start of another table inside rows 2 to the family's.

        Row 1 is formed too where code counts species from 1.
        """
        index = bisect.bisect_left(self.formed, table.address + 2 * table.stride)
        stop = table.address + table.stride * (FAMILY + 1)
        while index < len(self.formed) and self.formed[index] < stop:
            if not (self.formed[index] - table.address) % table.stride:
                return False
            index += 1
        return True

    def needs_row(self, table: Table) -> bool:
        try:
            own = self.memory.read(table.address + OWN * table.stride, table.stride)
            family = self.memory.read(table.address + FAMILY * table.stride, table.stride)
        except Unmapped:
            return False
        return own != family and self.holds(table)


def _factory(analysis: Analysis) -> Table:
    """The word per species the factory jumps through: a switch on its argument."""
    code = analysis.codes["game_task"]
    where = analysis.function("game_task", int(addresses.EM_FACTORY))
    switch = max(
        (one for jump, one in code.switches.items() if jump in where),
        key=lambda one: len(one.targets),
    )
    return Table(switch.table - 4 * switch.first, 4)


def _lookup_faults(analysis: Analysis) -> list[str]:
    """A constant lookup of the family's model answers for whoever is loaded: OWNER_CALLS."""
    faults, calls = [], set[int]()
    for name, address in sorted(analysis.family_lookups()):
        sites = analysis.callers(name, address)
        if not sites:
            faults.append(f"{name} {address:#010x} looks the family up, no call to answer")
        calls |= {site for _, site in sites}
    faults += [f"{one:#010x} looks the family up, no stub" for one in sorted(calls - OWNER_CALLS)]
    faults += [f"{one:#010x} no longer looks the family up" for one in sorted(OWNER_CALLS - calls)]
    return faults


def analyse(game: Extracted) -> Found:
    """The loads and tables of a second species number, from the extracted game."""
    code = game.code()
    analysis = Analysis({name: code[name] for name in MODULES})
    found, direct = Found(), list[Event]()
    for load in sorted(analysis.loads(), key=lambda one: one.address):
        events = analysis.follow(load)
        classify(load, events, found)
        ins = analysis.codes[load.module].instruction_at(load.address)
        if found.loads[-1:] == [load] and ins.uniqueId != InstrId.cpu_lbu:
            found.faults.append(f"{load.module} {load.address:#010x} is not an lbu")
        direct += [one for one in events if one.kind == "table"]
    found.faults += _lookup_faults(analysis)
    species = _Species(analysis)
    found.sets = set_words(analysis)
    found.tables = sorted({*filter(species.needs_row, _rows(direct)), _factory(analysis)})
    found.undecided = sorted(set(found.undecided))
    return found


def set_words(analysis: Analysis) -> list[tuple[int, int]]:
    """(address, word) of each lui and addiu that forms the family's volume set table."""
    code = analysis.codes[FAMILY_OVERLAY]
    words = []
    for pair in code.pairs:
        if pair.value == _SETS:
            for at in (pair.lui_address, pair.low_address):
                words.append((at, struct.unpack("<I", analysis.memory.read(at, 4))[0]))
    return sorted(set(words))


def render(found: Found) -> str:
    """The C tables of own_species.cpp."""
    if found.faults:
        raise ValueError("\n".join(found.faults))
    # REUSE-IgnoreStart
    lines = [
        "/* SPDX-License-Identifier: MIT */",
        "/* SPDX-FileCopyrightText: 2026 sp00ktober */",
        "/* Rendered by `mhfu own-species` from BOOT.BIN and the overlays; do not edit. */",
        f"static_assert(MHFU_OWN_SPECIES == {OWN:#x} && MHFU_OWN_SPECIES_FAMILY == {FAMILY:#x},",
        '              "render again");',
    ]
    # REUSE-IgnoreEnd
    lines.append(f'#define OWN_FAMILY_OVERLAY "{FAMILY_OVERLAY}.ovl"')
    for module in MODULES:
        loads = [one.address for one in found.loads if one.module == module]
        label = "em" if module == FAMILY_OVERLAY else module
        if loads:
            lines.append(f"static const uint32_t k_{label}_loads[] = {{")
            lines += [f"    {address:#010x}u," for address in loads]
            lines.append("};")
    lines.append("static const own_table_t k_tables[] = {")
    lines += [f"    {{{one.address:#010x}u, {one.stride:#x}u}}," for one in found.tables]
    lines.append("};")
    lines.append("static const own_word_t k_set_words[] = {")
    lines += [f"    {{{address:#010x}u, {word:#010x}u}}," for address, word in found.sets]
    lines.append("};")
    lines.append(f"/* {len(found.undecided)} uses of the number the binaries do not settle:")
    counts = Counter((one.module, one.kind) for one in found.undecided)
    lines += [f" * {module} {kind} {count}" for (module, kind), count in sorted(counts.items())]
    lines.append(" */")
    return "\n".join(lines) + "\n"
