# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A big monster's move table, read from its overlay: the action tick's (main, sub) pairs, the
handler each pair runs, and the animation ids the handler hands ACTION_EXECUTOR.

    from mhfu.em.moveset import Moveset
    ms = Moveset(game.species_overlay(75))
    ms.tick, ms.tick_entry      # the Switch on ENTITY.MAIN_STATE and its function, or None
    ms.mains[1]                 # Main(main, dispatcher, switch): its switch on SUB_STATE
    ms.pairs[1, 4]              # Pair(main, sub, case, handler, args)
    ms.animations(ms.pairs[1, 4])   # Animations(ids, computed)

A handler is the behaviour channel's code; what it passes the executor is the animation
channel. `Walker` interprets a function path by path; `animations` and `mhfu.em.chain` run it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, NamedTuple

import rabbitizer
from rabbitizer import InstrId, Instruction

from .. import addresses
from ..memory import Unmapped
from ..mips import (
    CALL_CLOBBERS,
    EQUALITY_BRANCHES,
    EXTEND_WIDTHS,
    IMMEDIATE_OPS,
    REGISTER_OPS,
    SHIFT_OPS,
    SIGN,
    SIGN_BRANCHES,
    WORD_MASK,
    ZERO_BRANCHES,
    Call,
    Code,
    Fpr,
    Gpr,
    Register,
    Switch,
    float_of,
    sign_extend,
    signed,
    word_of,
)
from ..overlay import Overlay
from . import vectors
from .replay import Replay

__all__ = [
    "Cell",
    "Decide",
    "End",
    "Facts",
    "Main",
    "Moveset",
    "Pair",
    "Place",
    "Pointed",
    "Site",
    "Walker",
    "action_switch",
    "cell_value",
    "known",
    "loads",
    "pair_facts",
    "seed_of",
]

CASE_SETUP = 4
"""Instructions from a case label to the call it makes."""
TICK_SETUP = 8
"""The same for a case of the action tick, in either game."""
ARGS = ("a1", "a2", "a3", "t0")
"""The registers a dispatcher case passes literals in; main 3 of em75 takes a variant in t0."""


def loads(ins: Instruction | None, offset: int) -> bool:
    """`ins` is a load from `offset` off some base register."""
    return ins is not None and ins.doesLoad() and ins.getProcessedImmediate() == offset


@dataclass(frozen=True)
class Main:
    """One case of the action tick: the function it calls and that function's sub switch."""

    main: int
    dispatcher: int
    switch: Switch | None
    """The switch on SUB_STATE; None where the dispatcher branches without a table."""


@dataclass(frozen=True)
class Pair:
    """A (main, sub) the tick can dispatch."""

    main: int
    sub: int
    case: int
    """The dispatcher's case label."""
    handler: int | None
    """The overlay function the case calls; None when the case runs inline."""
    args: Mapping[str, int] = field(default_factory=dict)
    """Literals the case passes, by register name (a1-a3, t0)."""


@dataclass(frozen=True)
class Animations:
    """The animation ids a handler passes ACTION_EXECUTOR."""

    ids: tuple[int, ...]
    computed: bool
    """Some executor call takes an id that is not a literal on its path."""


class Moveset:
    """The move table of one em overlay."""

    def __init__(self, ovl: Overlay, code: Code | None = None) -> None:
        self.ovl = ovl
        self.code = code or Code(ovl, ovl.text)

    @cached_property
    def _calls(self) -> dict[int, Call]:
        return {call.site: call for call in self.code.calls}

    def case_call(self, label: int) -> Call | None:
        """The first linking call within CASE_SETUP instructions of a case label."""
        for word_index in range(CASE_SETUP):
            call = self._calls.get(label + 4 * word_index)
            if call is not None and call.link:
                return call
        return None

    def switch_in(self, function_start: int, offset: int | None = None) -> Switch | None:
        """The switch in the function holding `function_start`: the one on a load from `offset` if
        there is one, else the first."""
        where = self.code.function(function_start)
        found = sorted(
            (switch for switch in self.code.switches.values() if switch.jump_address in where),
            key=_jr,
        )
        keyed = [switch for switch in found if offset is not None and loads(switch.operand, offset)]
        return (keyed or found)[0] if found else None

    @cached_property
    def tick(self) -> Switch | None:
        """The action tick's switch on MAIN_STATE."""
        return action_switch(self.code, addresses.ENTITY.MAIN_STATE, addresses.ENTITY.SUB_STATE)

    @property
    def tick_entry(self) -> int | None:
        """The function holding the tick's switch."""
        return None if self.tick is None else self.code.function(self.tick.jump_address).start

    def _mains(self, tick: Switch) -> dict[int, Main]:
        out = {}
        for main_action, label in enumerate(tick.targets):
            call = self.case_call(label)
            if call is None or call.target is None:
                continue
            sub = (
                self.switch_in(call.target, addresses.ENTITY.SUB_STATE)
                if call.target in self.code.text
                else None
            )
            out[main_action + tick.first] = Main(main_action + tick.first, call.target, sub)
        return out

    @cached_property
    def mains(self) -> dict[int, Main]:
        return {} if self.tick is None else self._mains(self.tick)

    @cached_property
    def pairs(self) -> dict[tuple[int, int], Pair]:
        out = {}
        for main_state in self.mains.values():
            if main_state.switch is None:
                continue
            for sub_action, label in enumerate(main_state.switch.targets):
                sub = sub_action + main_state.switch.first
                call = self.case_call(label)
                handler = (
                    call.target if call is not None and call.target in self.code.text else None
                )
                args = {}
                if call is not None:
                    for name in ARGS:
                        value = self.code.constant(call.site, getattr(Gpr, name))
                        if value is not None:
                            args[name] = signed(value)
                out[main_state.main, sub] = Pair(main_state.main, sub, label, handler, args)
        return out

    def animations(self, pair: Pair) -> Animations:
        """Every path through the pair's handler and the functions it calls, with the pair's
        own MAIN_STATE, SUB_STATE and case arguments; the species byte forks."""
        if pair.handler is None:
            return Animations((), False)
        sites = self._anim_walker.run(pair.handler, seed_of(pair.args), pair_facts(pair))
        ids = {site.args[0] for site in sites if site.args[0] is not None}
        return Animations(tuple(sorted(ids)), any(site.args[0] is None for site in sites))

    @cached_property
    def _anim_walker(self) -> Walker:
        return Walker(self.code, {addresses.ACTION_EXECUTOR: "anim"}, depth=1, guards=False)


def _jr(switch: Switch) -> int:
    return switch.jump_address


def action_switch(code: Code, main: int, sub: int) -> Switch | None:
    """The switch on the entity byte `main` whose cases call the most switches on `sub`.

    Its operand can be unknown (a branch-likely reloads the byte on one path), so then a
    function that loads `main` anywhere qualifies."""
    callees = {call.site: call.target for call in code.calls if call.target is not None}

    def on_main(switch: Switch) -> bool:
        if switch.operand is not None:
            return loads(switch.operand, main)
        where = code.function(switch.jump_address)
        return any(loads(instruction, main) for instruction in code.span(where))

    def on_sub(label: int) -> bool:
        sites = (label + 4 * word_index for word_index in range(TICK_SETUP))
        target = next((callees[site] for site in sites if site in callees), None)
        if target is None or target not in code.text:
            return False
        where = code.function(target)
        return any(
            switch.jump_address in where and loads(switch.operand, sub)
            for switch in code.switches.values()
        )

    return max(
        filter(on_main, sorted(code.switches.values(), key=_jr)),
        key=lambda switch: sum(map(on_sub, switch.targets)),
        default=None,
    )


def seed_of(args: Mapping[str, int]) -> dict[Register, Value]:
    """A case's literal arguments as a walker seed."""
    return {getattr(Gpr, name): value & WORD_MASK for name, value in args.items()}


def pair_facts(pair: Pair) -> dict[Cell, Known]:
    """The pair's own MAIN_STATE and SUB_STATE: a handler shared by several subs reads them."""
    return known({addresses.ENTITY.MAIN_STATE: pair.main, addresses.ENTITY.SUB_STATE: pair.sub})


# --- the walker ---


@dataclass(frozen=True)
class Tag:
    """A value the walker knows by origin, not by number."""

    kind: str
    """entity, place (an address inside the entity), vtable, method (a vtable slot), cell (a load
    from the entity), result, global (a pointer the walker was told of)."""
    source: int | None = None
    """The slot, the place's or cell's offset, the callee a result came from, or the global's
    address."""
    frame: float | None = None
    """For a clip predicate's result, the frame it tested."""
    size: int = 0
    """For a cell, the load's width in bytes."""
    site: int | None = None
    """For a result, the call it came from, so two calls of one function stay apart."""


Value = int | Tag
ENTITY = Tag("entity")


class Place(int):
    """An address inside the entity, as its offset: how `Decide` is told of one."""


Pointers = Mapping[int, Mapping[int, int]]
"""Global pointers by the address they sit at: the words a load off the pointer reads, by offset."""
VTABLE = Tag("vtable")
_UNKNOWN = Tag("unknown")
Cell = tuple[int, int]
"""An entity cell: (offset, width in bytes)."""
Known = int | frozenset[int]
"""What a path knows of a cell: its value, or values it is not."""
Facts = Mapping[Cell, Known]


class _Learned(int):
    """A cell's value a branch showed, after the loads that did not know it."""


_FRAMED = frozenset([addresses.CLIP_CURSOR_CROSSES, addresses.CLIP_CURSOR_REACHED])
_WIDTH: dict[rabbitizer.Enum, int] = {
    InstrId.cpu_lb: 1,
    InstrId.cpu_lbu: 1,
    InstrId.cpu_sb: 1,
    InstrId.cpu_lh: 2,
    InstrId.cpu_lhu: 2,
    InstrId.cpu_sh: 2,
    InstrId.cpu_lw: 4,
    InstrId.cpu_sw: 4,
}


def known(cells: Mapping[int, int]) -> dict[Cell, Known]:
    """Byte cells with a fixed value, as facts."""
    return {(off, 1): value & 0xFF for off, value in cells.items()}


@dataclass(frozen=True)
class Site:
    """A watched call one path reaches."""

    site: int
    kind: str
    args: tuple[int | None, ...]
    """The walker's `args` registers (a1, a2, a3 by default) when literal on that path."""
    guards: tuple[str, ...] = ()
    via: tuple[int, ...] = ()
    """The functions the walk descended into to reach it, outermost first."""
    facts: frozenset[tuple[Cell, Known]] = frozenset()
    """What the path knows of entity cells at the call."""


_KEYS: dict[Register, int] = {
    register: number
    for number, register in enumerate(
        register
        for registers in (Gpr, Fpr)
        for register in vars(registers).values()
        if isinstance(register, Register)
    )
}
"""A register's key in `_Env`: hashing the register itself takes a call each time."""
_ZERO, _A0, _V0, _FV0, _FA0 = (
    _KEYS[register] for register in (Gpr.zero, Gpr.a0, Gpr.v0, Fpr.fv0, Fpr.fa0)
)
_HI, _LO = len(_KEYS), len(_KEYS) + 1
"""The keys of the two registers a product or a quotient goes to."""
_VECTOR = _LO + 1
"""The key of the vector unit's register 0; the others' follow."""
_CLOBBERS = frozenset(_KEYS[register] for register in CALL_CLOBBERS)
Decide = Callable[[int, int | None, tuple[int | None, ...]], int | float | None]
"""What a caller of `Walker.run` decides: see there."""
_Load = Callable[[int], int | None]
"""The word of the entity's float cell at an offset; None where it is not known."""
_Keep = Callable[[int, float | None], None]
"""Writes that cell; None: not known now."""
_Hold = Callable[[Cell, int | None], None]
"""Takes an integer store to the entity; None: a value that is not known."""
_Env = dict[int, Value]
"""What a path's registers hold, by their `_KEYS`; what a switch's operand loaded, by the address
of the jump."""
_SP = _KEYS[Gpr.sp]
_PASSED = tuple(_KEYS[register] for register in (Gpr.a0, Gpr.a1, Gpr.a2, Gpr.a3, Fpr.fa0, Gpr.sp))
_STACK = 0x7FFF0000
"""Where the stack of a run with `persist` starts: its cells are facts at their addresses, far from
an entity's offsets."""
"""What a descended-into callee is seeded with."""


class Pointed(NamedTuple):
    """An argument of a call in memory: the word `offset` bytes from where `register` points."""

    register: Register
    offset: int


@dataclass(frozen=True)
class End:
    """What one path of a walk leaves where it stops."""

    facts: Mapping[Cell, Known]
    result: int | None
    """$v0 where the path returns it and it is known."""


@dataclass(frozen=True)
class _Fork:
    """A conditional branch as the walker sees it."""

    outcome: bool | None = None
    """Taken or not, when the operands are known."""
    taken: tuple[str, ...] = ()
    fell: tuple[str, ...] = ()
    cell: Cell | None = None
    """The cell compared with `value`: taken learns it equal when `equal`, else unequal."""
    value: int = 0
    equal: bool = True


@dataclass
class _Path:
    pc: int
    env: _Env
    facts: dict[Cell, Known]
    guards: tuple[str, ...] = ()
    visited: set[int] = field(default_factory=set)
    steps: int = 0
    fcc: bool | None = None
    """The last float compare's result, when both its operands were known."""

    def fork(self, pc: int, guards: tuple[str, ...] = ()) -> _Path:
        return _Path(
            pc,
            dict(self.env),
            dict(self.facts),
            self.guards + guards,
            set(self.visited),
            self.steps,
            self.fcc,
        )

    def learn(self, cell: Cell, value: int, equal: bool) -> None:
        if equal:
            self.facts[cell] = _Learned(value)
        else:
            old = self.facts.get(cell)
            self.facts[cell] = (old if isinstance(old, frozenset) else frozenset()) | {value}


class _Step(NamedTuple):
    """An instruction, decoded once for a walker."""

    ins: Instruction
    delayed: bool
    """It has a delay slot: a jump or branch, which the walk itself carries out."""
    act: Callable[[_Path], None] | None
    """What it does to a path; None: nothing."""


_COMPARE: dict[rabbitizer.Enum, Callable[[float, float], bool]] = {
    InstrId.cpu_c_lt_s: lambda x, y: x < y,
    InstrId.cpu_c_le_s: lambda x, y: x <= y,
    InstrId.cpu_c_eq_s: lambda x, y: x == y,
}
"""The float compares a walk with `cells` carries out."""
_FCC: dict[rabbitizer.Enum, bool] = {
    InstrId.cpu_bc1t: True,
    InstrId.cpu_bc1tl: True,
    InstrId.cpu_bc1f: False,
    InstrId.cpu_bc1fl: False,
}
"""Branches on the last float compare: True when they branch on it holding."""
_FLOAT: dict[rabbitizer.Enum, Callable[[float, float], float]] = {
    InstrId.cpu_add_s: lambda x, y: x + y,
    InstrId.cpu_sub_s: lambda x, y: x - y,
    InstrId.cpu_mul_s: lambda x, y: x * y,
    InstrId.cpu_div_s: lambda x, y: x / y,
}
"""Single-precision arithmetic the walker carries out; a divide by zero is unknown."""


Rotation = Callable[[float, float, float], tuple[float, float]]
"""What turning x and z by an angle makes of them."""


class Walker:
    """A bounded path walk of one function that interprets what it can.

    It knows literals, the entity pointer (a0 on entry), its vtable and methods, loads from the
    entity and what calls return. A path learns entity cells from its stores and branches and
    keeps them across calls: a callee is taken not to change a cell its caller tested. A
    branch or switch on a value it cannot evaluate forks; with `guards`, a fork on a named
    subject records a guard on each side.

    It descends into calls to `follow` (default: any overlay function; a function's start
    stands for all of it) up to `depth` nested calls, a tail call not counting as one. It
    records every call to a `watch` target or a `methods` vtable slot, tail calls included,
    with the values of `args` there (registers, or the words they point to, `Pointed`), and the
    value of a `probes` instruction's register as it runs (a Site of kind "probe"). It reads
    constant-pool floats and does single-precision arithmetic on them; a call to a `returns` target
    leaves that float in $f0, one to a `rotations` target turns the vector on the stack that a0
    points to by $f12. A float register is held as its bits, so `args` can name one
    (`Fpr.fa0`). With `cells` (see `run`) it also reads and writes the entity's float cells and
    decides a branch on a float compare of two values it knows. With `pointers` a load of a word at
    a listed address is that pointer, and a word loaded off it is the one listed (an unlisted one is
    unknown). A pc runs at most once per path, but for a loop on values it knows where it `counts`
    those; `max_paths` path ends and `max_steps` per path bound
    a walk, and `truncated` names the functions that hit one.
    """

    def __init__(
        self,
        code: Code,
        watch: Mapping[int, str],
        *,
        methods: Mapping[int, str] | None = None,
        follow: Collection[int] | None = None,
        depth: int = 1,
        facts: Facts | None = None,
        pointers: Pointers | None = None,
        names: Mapping[int, str] | None = None,
        args: tuple[Register | Pointed, ...] = (Gpr.a1, Gpr.a2, Gpr.a3),
        probes: Mapping[int, Register] | None = None,
        returns: Mapping[int, float] | None = None,
        rotations: Mapping[int, Rotation] | None = None,
        asks: Collection[int] | None = None,
        guards: bool = True,
        counts: bool = False,
        max_paths: int = 4000,
        max_steps: int = 700,
    ) -> None:
        self.code, self.watch = code, dict(watch)
        self.methods = dict(methods or {})
        self.follow = follow
        self.depth, self.facts, self.names = depth, dict(facts or {}), dict(names or {})
        self.pointers = {address: dict(words) for address, words in (pointers or {}).items()}
        self.args = tuple(
            (_KEYS[arg.register], arg.offset) if isinstance(arg, Pointed) else (_KEYS[arg], None)
            for arg in args
        )
        self.probes = {address: _KEYS[register] for address, register in (probes or {}).items()}
        self.returns = {target: word_of(value) for target, value in (returns or {}).items()}
        self.rotations = dict(rotations or {})
        self.asks = asks
        self._found: list[tuple[dict[Site, None], tuple[int, ...]]] = []
        self.guards, self.max_paths, self.max_steps = guards, max_paths, max_steps
        self.counts = counts
        self.truncated: set[int] = set()
        self._steps: dict[int, _Step] = {}
        self._memo: dict[tuple[object, ...], tuple[Site, ...]] = {}
        self._replay = Replay[tuple[Site, ...]]()
        self._decide: Decide | None = None
        self._load: _Load | None = None
        """None, as `_keep`: a walk without `cells`."""
        self._keep: _Keep | None = None
        self._hold: _Hold | None = None
        self._ended: list[End] | None = None
        """Where `ends` collects."""
        self._back: _Path | None = None
        """Where the function walked last returned, when it does on one path."""
        self._operands = {
            switch.operand.vram: switch.jump_address
            for switch in code.switches.values()
            if switch.operand
        }
        self._tables = {
            switch.table + 4 * case_number: target
            for switch in code.switches.values()
            for case_number, target in enumerate(switch.targets)
        }

    def run(
        self,
        function_start: int,
        seed: Mapping[Register, Value] | None = None,
        facts: Facts | None = None,
        decide: Decide | None = None,
        cells: MutableMapping[int, float] | None = None,
        persist: MutableMapping[Cell, int] | None = None,
    ) -> list[Site]:
        """Every watched call some path from `function_start` reaches, once per distinct Site.

        `decide(pc, target, args)` answers for the caller: the $v0 a call at `pc` to `target`
        leaves (`args`: the walker's argument registers there, a `Place` for an address in the
        entity; a float answers $f0 instead) or
        the outcome of a branch at `pc` the walk cannot decide (1 taken, 0 not; no target, `args`
        empty). None leaves it to the walk, which forks. With `asks`, `decide` is not asked of a
        call to a known target that is not one of them. A run with `decide` is held until
        `forget`: one given the same asks `decide` the same and repeats no step for as long as
        the answers and the cells it reads are the same.

        `cells` are the entity's float cells by offset: a load from the entity reads one it
        holds, a store writes it (an unknown value removes it), and `decide` may change them
        between calls. They are shared by every path and callee, in the order they are walked, so
        they are exact for a walk `decide` keeps on one path. They also let a branch on a float
        compare of two known values decide itself, and `decide` hear of a tail call, its answer
        unused.

        `persist` takes every store of a byte, half or word to the entity, in the order the walk
        meets them, `decide` called between: a value by its cell, the cells a store covers in part
        or with an unknown value dropped. Given back as `facts`, it carries them to the next run."""
        env: _Env = {} if persist is None else {_SP: _STACK}
        env.update({_KEYS[register]: value for register, value in (seed or {}).items()})
        given = {**self.facts, **(facts or {})}

        def walk(answer: Decide | None, *outside: Any) -> tuple[Site, ...]:
            before = self._decide, self._load, self._keep, self._hold
            rest = iter(outside)
            self._decide = answer
            self._load, self._keep = (None, None) if cells is None else (next(rest), next(rest))
            self._hold = None if persist is None else next(rest)
            try:
                return self._run(function_start, env, dict(given), 0, ())
            finally:
                self._decide, self._load, self._keep, self._hold = before

        access = () if cells is None else _access(cells)
        held = () if persist is None else (_holding(persist),)
        if decide is None:
            return list(walk(None, *access, *held))
        key = (
            function_start,
            frozenset(env.items()),
            frozenset(given.items()),
            not access,
            not held,
        )
        return list(self._replay.run(key, walk, decide, *access, *held))

    def ends(
        self,
        function_start: int,
        seed: Mapping[Register, Value] | None = None,
        facts: Facts | None = None,
        decide: Decide | None = None,
    ) -> list[End]:
        """What each path from `function_start` leaves, one cut at a loop or a bound included;
        stores through pointer arguments land in its facts. `seed` and `decide` as for `run`,
        but nothing is held: `decide` is always asked."""
        env: _Env = {_SP: _STACK}
        env.update({_KEYS[register]: value for register, value in (seed or {}).items()})
        before = self._decide, self._hold, self._ended
        self._decide, self._hold, self._ended = decide, lambda cell, value: None, []
        try:
            self._run(function_start, env, {**self.facts, **(facts or {})}, 0, ())
            return self._ended
        finally:
            self._decide, self._hold, self._ended = before

    def _end(self, walk_path: _Path, via: tuple[int, ...], returned: bool) -> None:
        if self._ended is not None and not via:
            value = _resolved(walk_path.facts, walk_path.env.get(_V0)) if returned else None
            result = value if isinstance(value, int) else None
            self._ended.append(End(walk_path.facts, result))

    def forget(self) -> None:
        """Drop the runs with `decide` it holds."""
        self._replay.forget()

    def _run(
        self,
        function_start: int,
        seed: _Env,
        facts: dict[Cell, Known],
        depth: int,
        via: tuple[int, ...],
    ) -> tuple[Site, ...]:
        start = _Path(function_start, {_ZERO: 0, _A0: ENTITY, **seed}, facts)
        if self._decide is not None or self._load is not None or self._hold is not None:
            return self._walk(start, depth, via)
        key = (function_start, frozenset(seed.items()), frozenset(facts.items()), depth, via)
        if key not in self._memo:
            self._memo[key] = self._walk(start, depth, via)
        return self._memo[key]

    def _walk(self, start: _Path, depth: int, via: tuple[int, ...]) -> tuple[Site, ...]:
        code, function_start = self.code, start.pc
        out: dict[Site, None] = {}
        self._found.append((out, via))
        states: dict[int, set[tuple[object, ...]]] = {}
        """By pc, the states of paths there while others waited: only those can meet them, since a
        path forked off later holds the pc in `visited`."""
        work, ends = [start], 0
        self._back = None
        back: list[_Path | None] = []
        while work:
            if ends >= self.max_paths:
                self.truncated.add(function_start)
                break
            walk_path = work.pop()
            while True:
                if (
                    walk_path.pc not in code.text
                    or walk_path.pc in walk_path.visited
                    or walk_path.steps > self.max_steps
                ):
                    if walk_path.steps > self.max_steps:
                        self.truncated.add(function_start)
                    self._end(walk_path, via, returned=False)
                    ends += 1
                    break
                if work or walk_path.pc in states:
                    state = (
                        frozenset(walk_path.env.items()),
                        frozenset(walk_path.facts.items()),
                        walk_path.guards if self.guards else (),
                        walk_path.fcc,
                    )
                    met = states.setdefault(walk_path.pc, set())
                    if state in met:
                        ends += 1
                        break
                    met.add(state)
                walk_path.visited.add(walk_path.pc)
                walk_path.steps += 1
                ins, delayed, act = self._steps.get(walk_path.pc) or self._decode(walk_path.pc)
                if not delayed:
                    if act is not None:
                        act(walk_path)
                    walk_path.pc += 4
                    continue
                slot = walk_path.pc + 4
                if ins.isBranch():
                    self._branch(ins, slot, walk_path, work)
                    continue
                if ins.isReturn():
                    self._exec(slot, walk_path)
                    self._end(walk_path, via, returned=True)
                    back.append(walk_path)
                    ends += 1
                    break
                switch = code.switch(walk_path.pc)
                if switch is not None:
                    if self._switch(switch, ins, slot, walk_path, work):
                        continue
                    ends += 1
                    break
                jump = ins.getInstrIndexAsVram() if ins.isJumpWithAddress() else None
                if (
                    jump is not None
                    and ins.uniqueId == InstrId.cpu_j
                    and jump in code.function(walk_path.pc)
                ):
                    self._exec(slot, walk_path)
                    walk_path.pc = jump
                    continue
                target: Value | None = walk_path.env.get(_KEYS[ins.rs]) if jump is None else jump
                self._exec(slot, walk_path)
                for site in self._call(target, walk_path, depth, via, ins.doesLink()):
                    out.setdefault(site)
                if not ins.doesLink():
                    self._end(walk_path, via, returned=False)
                    back.append(self._back)
                    if self._load is not None:  # a tail call is a call: `decide` hears of it
                        self._tell(target, walk_path)
                    ends += 1
                    break
                self._after_call(target, walk_path)
                walk_path.pc += 8
        self._found.pop()
        self._back = back[0] if len(back) == ends == 1 else None
        return tuple(out)

    def _branch(self, ins: Instruction, slot: int, walk_path: _Path, work: list[_Path]) -> None:
        """Step `walk_path` past a branch, queueing the other side of a fork."""
        target = ins.getBranchVramGeneric()
        if ins.isUnconditionalBranch():
            self._exec(slot, walk_path)
            walk_path.pc = target
            return
        fork = self._cond(ins, walk_path)
        if self.counts and fork.outcome and target in walk_path.visited:
            walk_path.visited.clear()
        if fork.outcome is None and self._decide is not None:
            said = self._decide(walk_path.pc, None, ())
            fork = fork if said is None else _Fork(bool(said))
        likely = ins.isBranchLikely()
        if fork.outcome is not None:
            # a decided branch back into code this path ran is a counted loop: leave it
            jumps = fork.outcome and target not in walk_path.visited
            if jumps or not likely:
                self._exec(slot, walk_path)
            walk_path.pc = target if jumps else walk_path.pc + 8
            return
        taken = walk_path.fork(target, fork.taken)
        if fork.cell is not None:
            taken.learn(fork.cell, fork.value, fork.equal)
            walk_path.learn(fork.cell, fork.value, not fork.equal)
        self._exec(slot, taken)
        work.append(taken)
        if not likely:
            self._exec(slot, walk_path)
        walk_path.guards += fork.fell
        walk_path.pc += 8

    def _switch(
        self,
        switch: Switch,
        ins: Instruction,
        slot: int,
        walk_path: _Path,
        work: list[_Path],
    ) -> bool:
        """Follow a jump table: to its case when the index is known, else fork every case.
        True when `walk_path` goes on."""
        dest = walk_path.env.get(_KEYS[ins.rs])
        raw = walk_path.env.get(switch.jump_address)
        self._exec(slot, walk_path)
        if isinstance(raw, int) and 0 <= raw - switch.first < len(switch.targets):
            dest = switch.targets[raw - switch.first]
        if isinstance(dest, int) and dest in self.code.text:
            walk_path.pc = dest
            return True
        by_label: dict[int, list[int]] = {}
        for case_number, label in enumerate(switch.targets):
            by_label.setdefault(label, []).append(case_number + switch.first)
        name = self._describe(raw)
        cell = _cell(raw)
        for label, values in by_label.items():
            guards: tuple[str, ...] = ()
            if name is not None and self.guards:
                one = len(values) == 1
                guards = (f"{name}=={values[0]}" if one else f"{name} in {set(values)}",)
            case = walk_path.fork(label, guards)
            if cell is not None and len(values) == 1:
                case.learn(cell, values[0], True)
            work.append(case)
        return False

    def _call(
        self, target: Value | None, walk_path: _Path, depth: int, via: tuple[int, ...], link: bool
    ) -> Sequence[Site]:
        """The watched calls a call reaches; a tail call continues at the same depth."""
        self._back, kind = None, None
        if isinstance(target, int):
            kind = self.watch.get(target)
        elif isinstance(target, Tag) and target.kind == "method" and target.source is not None:
            kind = self.methods.get(target.source)
        site = walk_path.pc
        if kind is not None:
            args = self._arguments(walk_path)
            return [
                Site(site, kind, args, walk_path.guards, via, frozenset(walk_path.facts.items()))
            ]
        deeper = depth + link
        if not isinstance(target, int) or deeper > self.depth or target not in self.code.text:
            return []
        if target in via or (
            self.follow is not None and self.code.function(target).start not in self.follow
        ):
            return []
        seed: _Env = {
            register: walk_path.env[register] for register in _PASSED if register in walk_path.env
        }
        found = self._run(target, seed, dict(walk_path.facts), deeper, (*via, target))
        if not walk_path.guards:
            return found
        return [
            Site(
                site.site,
                site.kind,
                site.args,
                walk_path.guards + site.guards,
                site.via,
                site.facts,
            )
            for site in found
        ]

    def _tell(self, target: Value | None, walk_path: _Path) -> int | float | None:
        """What `decide` says of the call at `walk_path.pc`; None without one."""
        known_target = target if isinstance(target, int) else None
        if self._decide is None or (
            known_target is not None and self.asks is not None and known_target not in self.asks
        ):
            return None
        args = list(self._arguments(walk_path))
        for index, (register, offset) in enumerate(self.args):
            place = _inside(walk_path.env.get(register))
            if offset is None and place is not None:
                args[index] = Place(place)
        return self._decide(walk_path.pc, known_target, tuple(args))

    def _arguments(self, walk_path: _Path) -> tuple[int | None, ...]:
        """What `args` hold at the call `walk_path` is at, where known."""
        found: list[int | None] = []
        for register, offset in self.args:
            value = walk_path.env.get(register)
            if offset is not None and isinstance(value, int):
                value = cell_value(walk_path.facts, value + offset, 4)
            found.append(value if isinstance(value, int) else None)
        return tuple(found)

    def _after_call(self, target: Value | None, walk_path: _Path) -> None:
        frame = None
        if target in _FRAMED:
            bits = walk_path.env.get(_FA0)
            frame = round(float_of(bits), 2) if isinstance(bits, int) else None
        rotated = isinstance(target, int) and self._rotate(target, walk_path)
        said = None if rotated else self._tell(target, walk_path)
        back = self._back if self._decide else None
        for register in [held for held in walk_path.env if held in _CLOBBERS]:
            del walk_path.env[register]
        if back is not None:
            walk_path.facts = back.facts
            for register in (_V0, _FV0):
                if isinstance(value := back.env.get(register), int):
                    walk_path.env[register] = value
        result = said if isinstance(said, int) else walk_path.env.get(_V0)
        walk_path.env[_V0] = (
            result
            if result is not None
            else Tag(
                "result", target if isinstance(target, int) else None, frame, site=walk_path.pc
            )
        )
        if isinstance(said, float):
            walk_path.env[_FV0] = word_of(said)
        elif isinstance(target, int) and target in self.returns:
            walk_path.env[_FV0] = self.returns[target]

    def _rotate(self, target: int, walk_path: _Path) -> bool:
        """Carry out a `rotations` call; False: it is none, or of no vector on the stack."""
        rotation, start = self.rotations.get(target), walk_path.env.get(_A0)
        if rotation is None or not isinstance(start, int):
            return False
        cells = start, start + 8
        x, z = (self._word(walk_path, cell, 4) for cell in cells)
        angle = walk_path.env.get(_FA0)
        now: tuple[int | None, ...] = (None, None)
        if x is not None and z is not None and isinstance(angle, int):
            now = tuple(map(word_of, rotation(float_of(x), float_of(z), float_of(angle))))
        for cell, value in zip(cells, now, strict=True):
            _put(walk_path.facts, cell, 4, value)
        return True

    # --- conditions ---

    def _cond(self, ins: Instruction, walk_path: _Path) -> _Fork:
        unique_id = ins.uniqueId
        if unique_id in _FCC:
            return (
                _Fork()
                if self._load is None or walk_path.fcc is None
                else _Fork(walk_path.fcc == _FCC[unique_id])
            )
        if unique_id in EQUALITY_BRANCHES:
            x = walk_path.env.get(_KEYS[ins.rs])
            y = 0 if unique_id in ZERO_BRANCHES else walk_path.env.get(_KEYS[ins.rt])
            equality = EQUALITY_BRANCHES[unique_id]
            if isinstance(x, int) and isinstance(y, int):
                return _Fork((x == y) == equality)
            subject, lit = (x, y) if isinstance(x, Tag) else (y, x)
            if not isinstance(lit, int):
                return _Fork()
            cell = _cell(subject)
            if cell is not None and lit in _excluded(walk_path.facts.get(cell)):
                return _Fork(not equality)
            name = self._describe(subject) if self.guards else None
            yes_guards: tuple[str, ...] = ()
            no_guards: tuple[str, ...] = ()
            if name is None:
                pass
            elif isinstance(subject, Tag) and subject.kind == "result" and lit in (0, 1):
                yes_guards, no_guards = (
                    ((f"!{name}",), (name,)) if lit == 0 else ((name,), (f"!{name}",))
                )
            else:
                yes_guards, no_guards = (f"{name}=={signed(lit)}",), (f"{name}!={signed(lit)}",)
            taken, fell = (yes_guards, no_guards) if equality else (no_guards, yes_guards)
            return _Fork(None, taken, fell, cell, lit & WORD_MASK, equality)
        if unique_id in SIGN_BRANCHES:
            x = walk_path.env.get(_KEYS[ins.rs])
            operation, when, otherwise = SIGN_BRANCHES[unique_id]
            if isinstance(x, int):
                return _Fork(operation(signed(x)))
            name = self._describe(x) if self.guards else None
            if name is None:
                return _Fork()
            return _Fork(None, (name + when,), (name + otherwise,))
        return _Fork()

    def _describe(self, value: Value | None) -> str | None:
        """A guard's subject: an entity cell or a call's result."""
        if not isinstance(value, Tag) or value.source is None:
            return None
        if value.kind == "cell":
            return _FIELD_NAMES.get(value.source, f"+0x{value.source:X}")
        if value.kind == "result":
            name = self.names.get(value.source)
            if name is None:
                return f"0x{value.source:08X}()"
            frame = "?" if value.frame is None else f"{value.frame:g}"
            return name.format(frame=frame, site=value.site)
        return None

    # --- data flow ---

    def _exec(self, address: int, walk_path: _Path) -> None:
        """Run the delay slot at `address`."""
        if address in self.code.text:
            act = (self._steps.get(address) or self._decode(address)).act
            if act is not None:
                act(walk_path)

    def _decode(self, address: int) -> _Step:
        ins = self.code.instruction_at(address)
        act: Callable[[_Path], None] | None = None
        if ins.getOpcodeName().startswith(_VECTOR_OPS):
            act = self._vector(ins)
        elif ins.doesStore():
            act = self._storing(ins)
        elif ins.uniqueId in _COMPARE:
            act = self._comparing(ins)
        elif ins.uniqueId in _WIDE:
            act = _multiplying(ins)
        elif not ins.isNop():
            act = self._computing(ins)
        if address in self.probes and not ins.isNop():
            act = self._probing(address, act)
        step = self._steps[address] = _Step(ins, ins.hasDelaySlot(), act)
        return step

    def _probing(
        self, address: int, act: Callable[[_Path], None] | None
    ) -> Callable[[_Path], None]:
        register = self.probes[address]

        def probe(walk_path: _Path) -> None:
            held = walk_path.env.get(register)
            out, via = self._found[-1]
            args = (held if isinstance(held, int) else None,)
            out.setdefault(Site(address, "probe", args, walk_path.guards, via))
            if act is not None:
                act(walk_path)

        return probe

    def _storing(self, ins: Instruction) -> Callable[[_Path], None] | None:
        base, offset = _KEYS[ins.rs], ins.getProcessedImmediate()
        if ins.uniqueId == InstrId.cpu_swc1:
            source = _KEYS[ins.ft]

            def store_float(walk_path: _Path) -> None:
                self._put_float(walk_path, base, offset, walk_path.env.get(source))

            return store_float
        if ins.uniqueId not in _WIDTH:
            return None
        source, width = _KEYS[ins.rt], _WIDTH[ins.uniqueId]

        def store(walk_path: _Path) -> None:
            value, start = walk_path.env.get(source), walk_path.env.get(base)
            place = _inside(start)
            if place is None:
                if isinstance(start, int) and self._hold is not None:
                    _put(walk_path.facts, start + offset, width, value)
                return
            at = place + offset
            self._put_word(walk_path, at, width, value)
            if width == 4 and self._load is not None and self._load(at) is not None:
                assert self._keep is not None
                self._keep(at, float_of(value) if isinstance(value, int) else None)

        return store

    def _put_word(self, walk_path: _Path, at: int, width: int, value: Value | None) -> None:
        got = _put(walk_path.facts, at, width, value)
        if self._hold is not None:
            self._hold((at, width), got)

    def _put_float(self, walk_path: _Path, base: int, offset: int, bits: Value | None) -> None:
        start = walk_path.env.get(base)
        place = _inside(start)
        if self._keep is not None and self._load is not None and place is not None:
            at = place + offset
            if isinstance(walk_path.facts.get((at, 4)), int) and self._load(at) is None:
                self._put_word(walk_path, at, 4, bits)  # an integer worked out as a float
            else:
                self._keep(at, float_of(bits) if isinstance(bits, int) else None)
        elif isinstance(start, int) and self._hold is not None:
            _put(walk_path.facts, start + offset, 4, bits)

    def _vector(self, ins: Instruction) -> Callable[[_Path], None]:
        moved = vectors.transfer(ins)
        if moved is None:
            act = vectors.operation(ins, _VECTOR)
            return lambda walk_path: act(walk_path.env)
        base, first = _KEYS[ins.rs], moved.offset
        words = [(_VECTOR + lane, first + 4 * at) for at, lane in enumerate(moved.registers)]

        def load(walk_path: _Path) -> None:
            start = walk_path.env.get(base)
            place = _inside(start)
            for register, offset in words:
                held = None
                if place is not None:
                    held = self._entity_word(walk_path, place + offset)
                elif isinstance(start, int):
                    held = self._word(walk_path, start + offset & WORD_MASK, 4)
                walk_path.env[register] = _UNKNOWN if held is None else held

        def store(walk_path: _Path) -> None:
            for register, offset in words:
                self._put_float(walk_path, base, offset, walk_path.env.get(register))

        return load if moved.loads else store

    def _entity_word(self, walk_path: _Path, at: int) -> int | None:
        """The bits of the word at `at` in the entity: a float cell, or one the path stored."""
        if self._load is not None and (held := self._load(at)) is not None:
            return held
        return word if isinstance(word := walk_path.facts.get((at, 4)), int) else None

    def _word(self, walk_path: _Path, address: int, size: int, extends: bool = False) -> int | None:
        """What the path stored at `address`, else what the code's memory holds there."""
        fact = cell_value(walk_path.facts, address, size)
        try:
            raw = (
                self.code.mem.read(address, size) if fact is None else fact.to_bytes(size, "little")
            )
        except Unmapped:
            return None
        return int.from_bytes(raw, "little", signed=extends) & WORD_MASK

    def _comparing(self, ins: Instruction) -> Callable[[_Path], None]:
        holds, left, right = _COMPARE[ins.uniqueId], _KEYS[ins.fs], _KEYS[ins.ft]

        def compare(walk_path: _Path) -> None:
            if self._load is not None:
                x, y = walk_path.env.get(left), walk_path.env.get(right)
                walk_path.fcc = (
                    holds(float_of(x), float_of(y))
                    if isinstance(x, int) and isinstance(y, int)
                    else None
                )

        return compare

    def _computing(self, ins: Instruction) -> Callable[[_Path], None]:
        """Its value into the register it writes; a second one it writes is unknown."""
        compute = self._loading(ins) if ins.doesLoad() else _computation(ins)
        written = [_KEYS[register] for register in _dests(ins)]
        operand = [self._operands[ins.vram]] if ins.vram in self._operands else []
        cleared, into = (*written, *operand), (*written[:1], *operand)

        def act(walk_path: _Path) -> None:
            value, env = compute(walk_path), walk_path.env
            for key in cleared:
                env.pop(key, None)
            if value is not None:
                for key in into:
                    env[key] = value

        return act

    def _loading(self, ins: Instruction) -> Callable[[_Path], Value | None]:
        unique_id, base_register = ins.uniqueId, _KEYS[ins.rs]
        offset, width = ins.getProcessedImmediate(), _WIDTH.get(ins.uniqueId, 0)
        is_word, is_float = unique_id == InstrId.cpu_lw, unique_id == InstrId.cpu_lwc1
        extends = unique_id in (InstrId.cpu_lb, InstrId.cpu_lh)
        cell, method = Tag("cell", offset, size=width), Tag("method", offset)

        def of_entity(walk_path: _Path, at: int) -> Value:
            if is_word and at == 0:
                return VTABLE
            if is_float or is_word:
                if (word := self._entity_word(walk_path, at)) is not None:
                    return word
            fact = cell_value(walk_path.facts, at, width)
            if fact is not None:
                return sign_extend(fact, width) & WORD_MASK if extends else fact
            return cell if at == offset else Tag("cell", at, size=width)

        def of_address(walk_path: _Path, address: int) -> Value | None:
            if is_word and address in self.pointers:
                return Tag("global", address)
            if is_word and address in self._tables:
                return self._tables[address]
            if self._hold is None and not is_float:
                return None
            return self._word(walk_path, address, width or 4, extends)

        def load(walk_path: _Path) -> Value | None:
            base = walk_path.env.get(base_register)
            if isinstance(base, int):
                return of_address(walk_path, (base + offset) & WORD_MASK)
            if (place := _inside(base)) is not None:
                return of_entity(walk_path, place + offset)
            if base is None or not is_word:
                return None
            if base.kind == "global":
                return self.pointers.get(base.source or 0, {}).get(offset)
            return method if base == VTABLE else None

        return load


def _access(cells: MutableMapping[int, float]) -> tuple[_Load, _Keep]:

    def load(offset: int) -> int | None:
        return None if (value := cells.get(offset)) is None else word_of(value)

    def keep(offset: int, value: float | None) -> None:
        if value is None:
            cells.pop(offset, None)
        else:
            cells[offset] = value

    return load, keep


def _holding(persist: MutableMapping[Cell, int]) -> _Hold:

    def hold(cell: Cell, value: int | None) -> None:
        offset, end = cell[0], cell[0] + cell[1]
        for held in [held for held in persist if held[0] < end and offset < held[0] + held[1]]:
            del persist[held]
        if value is not None:
            persist[cell] = value

    return hold


def _cell(value: Value | None) -> Cell | None:
    if isinstance(value, Tag) and value.kind == "cell" and value.source is not None and value.size:
        return (value.source, value.size)
    return None


def _resolved(facts: Facts, value: Value | None) -> Value | None:
    """`value`, or what a branch showed its cell to be since it was loaded."""
    if (source := _cell(value)) and isinstance(learned := facts.get(source), _Learned):
        return learned
    return value


def _put(facts: dict[Cell, Known], offset: int, width: int, value: Value | None) -> int | None:
    """Store `value` in a cell of `facts`, dropping the cells it covers in part: what it holds."""
    end = offset + width
    value = _resolved(facts, value)
    for cell in [fact for fact in facts if fact[0] < end and offset < fact[0] + fact[1]]:
        del facts[cell]
    if not isinstance(value, int):
        return None
    facts[offset, width] = got = value & (1 << 8 * width) - 1
    return got


def cell_value(facts: Facts, offset: int, width: int) -> int | None:
    """The value of a cell: a fact, part of a wider one or put together from narrower ones."""
    fact = facts.get((offset, width))
    if fact is not None or not width:
        return fact if isinstance(fact, int) else None
    for size in (2 * width, 4):
        first = offset & -size
        if size <= 4 and isinstance(wide := facts.get((first, size)), int):
            return wide >> 8 * (offset - first) & (1 << 8 * width) - 1
    half = width // 2
    if not half:
        return None
    low, high = cell_value(facts, offset, half), cell_value(facts, offset + half, half)
    return None if low is None or high is None else low | high << 8 * half


def _excluded(fact: Known | None) -> frozenset[int]:
    return fact if isinstance(fact, frozenset) else frozenset()


def _unary(
    register: Register, operation: Callable[[int], int | None], tagged: bool = False
) -> Callable[[_Path], Value | None]:
    """`operation` on what `register` holds; a value known by origin stays itself if `tagged`."""
    source = _KEYS[register]

    def compute(walk_path: _Path) -> Value | None:
        x = walk_path.env.get(source)
        if isinstance(x, int):
            return operation(x)
        return x if tagged else None

    return compute


def _inside(value: Value | None) -> int | None:
    """The offset `value` points at inside the entity; None where it is no address there."""
    if value == ENTITY:
        return 0
    return value.source if isinstance(value, Tag) and value.kind == "place" else None


def _shifted(register: Register, offset: int) -> Callable[[_Path], Value | None]:
    """An `addiu`: a sum, or an address inside the entity from another."""
    source = _KEYS[register]

    def compute(walk_path: _Path) -> Value | None:
        x = walk_path.env.get(source)
        if isinstance(x, int):
            return x + offset & WORD_MASK
        place = _inside(x)
        return None if place is None else Tag("place", place + offset) if place + offset else ENTITY

    return compute


def _binary(
    left: Register, right: Register, operation: Callable[[int, int], int | None]
) -> Callable[[_Path], Value | None]:
    first, second = _KEYS[left], _KEYS[right]

    def compute(walk_path: _Path) -> Value | None:
        x, y = walk_path.env.get(first), walk_path.env.get(second)
        return operation(x, y) if isinstance(x, int) and isinstance(y, int) else None

    return compute


def _sum(
    left: Register, right: Register, operation: Callable[[int, int], int]
) -> Callable[[_Path], Value | None]:
    """An `addu` or `or`: with a zero, a move of the other operand, whatever it is."""
    first, second = _KEYS[left], _KEYS[right]

    def compute(walk_path: _Path) -> Value | None:
        x, y = walk_path.env.get(first), walk_path.env.get(second)
        if x == 0 or y == 0:
            return y if x == 0 else x
        if isinstance(x, int) and isinstance(y, int):
            return operation(x, y) & WORD_MASK
        return None

    return compute


def _moving(ins: Instruction) -> Callable[[_Path], Value | None]:
    """A move on the condition of a register: unknown where the condition is."""
    source, kept, tested = _KEYS[ins.rs], _KEYS[ins.rd], _KEYS[ins.rt]
    on_zero = ins.uniqueId == InstrId.cpu_movz

    def move(walk_path: _Path) -> Value | None:
        condition = walk_path.env.get(tested)
        if not isinstance(condition, int):
            return None
        return walk_path.env.get(source if (condition == 0) == on_zero else kept)

    return move


def _computation(ins: Instruction) -> Callable[[_Path], Value | None]:
    """What an instruction that is no load computes; None where the walker does not know."""
    unique_id = ins.uniqueId
    if unique_id == InstrId.cpu_lui:
        upper = (ins.getProcessedImmediate() << 16) & WORD_MASK
        return lambda _: upper
    if unique_id in IMMEDIATE_OPS:
        immediate, operation = ins.getProcessedImmediate(), IMMEDIATE_OPS[unique_id]
        if unique_id == InstrId.cpu_addiu:
            return _shifted(ins.rs, immediate)
        narrows = unique_id == InstrId.cpu_andi and immediate in (0xFF, 0xFFFF)
        return _unary(ins.rs, lambda x: operation(x, immediate), tagged=narrows)
    if unique_id in (InstrId.cpu_addu, InstrId.cpu_or):
        return _sum(ins.rs, ins.rt, REGISTER_OPS[unique_id])
    if unique_id in REGISTER_OPS:
        combine = REGISTER_OPS[unique_id]
        return _binary(ins.rs, ins.rt, lambda x, y: combine(x, y) & WORD_MASK)
    if unique_id in SHIFT_OPS:
        amount, shift = ins.sa, SHIFT_OPS[unique_id]
        return _unary(ins.rt, lambda x: shift(x, amount) & WORD_MASK)
    if unique_id in EXTEND_WIDTHS:
        width = EXTEND_WIDTHS[unique_id]
        return _unary(ins.rt, lambda x: sign_extend(x, width) & WORD_MASK, tagged=True)
    if unique_id == InstrId.r4000allegrex_ext:
        size, position = ins.getRaw() >> 11 & 0x1F, ins.sa
        return _unary(ins.rs, lambda x: x >> position & (2 << size) - 1)
    if unique_id == InstrId.r4000allegrex_ins:
        place = ins.sa
        kept = ~((2 << (ins.getRaw() >> 11 & 0x1F)) - (1 << place))
        return _binary(ins.rt, ins.rs, lambda x, y: x & kept | y << place & ~kept & WORD_MASK)
    if unique_id in (InstrId.cpu_mfhi, InstrId.cpu_mflo):
        half = _HI if unique_id == InstrId.cpu_mfhi else _LO
        return lambda walk_path: walk_path.env.get(half)
    if unique_id in (InstrId.cpu_movz, InstrId.cpu_movn):
        return _moving(ins)
    if unique_id in (InstrId.cpu_negu, InstrId.cpu_neg):
        return _unary(ins.rt, lambda x: -x & WORD_MASK)
    if unique_id in _MINMAX:
        pick = _MINMAX[unique_id]
        return _binary(ins.rs, ins.rt, lambda x, y: pick(signed(x), signed(y)) & WORD_MASK)
    if unique_id == InstrId.cpu_move:
        return _unary(ins.rs, lambda x: x, tagged=True)
    if unique_id == InstrId.cpu_mtc1:
        return _unary(ins.rt, lambda x: x)
    if unique_id == InstrId.cpu_mfc1:
        return _unary(ins.fs, lambda x: x)
    if unique_id == InstrId.cpu_mov_s:
        return _unary(ins.fs, lambda x: x, tagged=True)
    if unique_id in _FLOAT:
        return _binary(ins.fs, ins.ft, _float_operation(_FLOAT[unique_id]))
    if unique_id == InstrId.cpu_neg_s:
        return _unary(ins.fs, lambda x: x ^ SIGN)
    if unique_id == InstrId.cpu_cvt_s_w:
        return _unary(ins.fs, lambda x: word_of(float(signed(x))))
    if unique_id == InstrId.cpu_trunc_w_s:
        return _unary(ins.fs, _truncated)
    return lambda _: None


def _multiplying(ins: Instruction) -> Callable[[_Path], None]:
    """Its two result words into HI and LO."""
    compute, left, right = _WIDE[ins.uniqueId], _KEYS[ins.rs], _KEYS[ins.rt]

    def act(walk_path: _Path) -> None:
        x, y, env = walk_path.env.get(left), walk_path.env.get(right), walk_path.env
        out = compute(x, y) if isinstance(x, int) and isinstance(y, int) else None
        for key, value in zip((_HI, _LO), out or (None, None), strict=True):
            env.pop(key, None)
            if value is not None:
                env[key] = value & WORD_MASK

    return act


def _float_operation(
    operation: Callable[[float, float], float],
) -> Callable[[int, int], int | None]:
    def on_bits(x: int, y: int) -> int | None:
        try:
            return word_of(operation(float_of(x), float_of(y)))
        except ArithmeticError:
            return None

    return on_bits


def _truncated(bits: int) -> int | None:
    try:
        return int(float_of(bits)) & WORD_MASK
    except (ValueError, OverflowError):
        return None


_VECTOR_OPS = ("v", "lv", "sv", "mtv")
"""How the names of the vector unit's instructions start, but for a move out of it."""


def _dests(ins: Instruction) -> list[Register]:
    """The registers `ins` writes, the main one first."""
    out = []
    gpr = ins.getDestinationGpr()
    if gpr is not None and gpr != Gpr.zero:
        out.append(gpr)
    if ins.modifiesFd():
        out.append(ins.fd)
    if ins.modifiesFt():
        out.append(ins.ft)
    if ins.modifiesFs():
        out.append(ins.fs)
    return out


_MINMAX: dict[rabbitizer.Enum, Callable[[int, int], int]] = {
    InstrId.r4000allegrex_max: max,
    InstrId.r4000allegrex_min: min,
}
_WIDE: dict[rabbitizer.Enum, Callable[[int, int], tuple[int, int] | None]] = {
    InstrId.cpu_mult: lambda x, y: divmod(signed(x) * signed(y), 1 << 32),
    InstrId.cpu_multu: lambda x, y: divmod(x * y, 1 << 32),
    InstrId.cpu_divu: lambda x, y: (x % y, x // y) if y else None,
}
"""HI and LO, by the instruction that writes them."""
_FIELD_NAMES: dict[int, str] = {
    int(offset): name.lower() for name, offset in addresses.ENTITY.fields.items()
}
"""Guard subjects by entity offset: the ENTITY field starting there."""
