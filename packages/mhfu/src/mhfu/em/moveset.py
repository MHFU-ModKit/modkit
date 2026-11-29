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

import struct
from collections.abc import Callable, Collection, Mapping, MutableMapping
from dataclasses import dataclass, field
from functools import cached_property

import rabbitizer
from rabbitizer import InstrId, Instruction

from .. import addresses
from ..memory import Unmapped
from ..mips import CALL_CLOBBERS, Call, Code, Fpr, Gpr, Register, Switch
from ..overlay import Overlay

CASE_SETUP = 4
"""Instructions from a case label to the call it makes."""
ARGS = ("a1", "a2", "a3", "t0")
"""The registers a dispatcher case passes literals in; main 3 of em75 takes a variant in t0."""
_MASK = 0xFFFFFFFF


def _signed(value: int) -> int:
    return value - (1 << 32) if value & 0x80000000 else value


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
        """The switch on MAIN_STATE whose cases reach the most switches on SUB_STATE.

        Its operand can be unknown (a branch-likely reloads MAIN_STATE on one path), so a
        function that loads MAIN_STATE anywhere qualifies."""
        best, most = None, -1
        for switch in sorted(self.code.switches.values(), key=_jr):
            if not loads(switch.operand, addresses.ENTITY.MAIN_STATE) and not (
                switch.operand is None
                and any(
                    loads(instruction, addresses.ENTITY.MAIN_STATE)
                    for instruction in self.code.span(self.code.function(switch.jump_address))
                )
            ):
                continue
            fanout = sum(
                1 for main_state in self._mains(switch).values() if main_state.switch is not None
            )
            if fanout > most:
                best, most = switch, fanout
        return best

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
                            args[name] = _signed(value)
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


def seed_of(args: Mapping[str, int]) -> dict[Register, Value]:
    """A case's literal arguments as a walker seed."""
    return {getattr(Gpr, name): value & _MASK for name, value in args.items()}


def pair_facts(pair: Pair) -> dict[Cell, Known]:
    """The pair's own MAIN_STATE and SUB_STATE: a handler shared by several subs reads them."""
    return known({addresses.ENTITY.MAIN_STATE: pair.main, addresses.ENTITY.SUB_STATE: pair.sub})


# --- the walker ---


@dataclass(frozen=True)
class Tag:
    """A value the walker knows by origin, not by number."""

    kind: str
    """entity, vtable, method (a vtable slot), cell (a load from the entity), result, global (a
    pointer the walker was told of)."""
    source: int | None = None
    """The slot, the cell's offset, the callee a result came from, or the global's address."""
    frame: float | None = None
    """For a clip predicate's result, the frame it tested."""
    size: int = 0
    """For a cell, the load's width in bytes."""
    site: int | None = None
    """For a result, the call it came from, so two calls of one function stay apart."""


Value = int | Tag
ENTITY = Tag("entity")
Pointers = Mapping[int, Mapping[int, int]]
"""Global pointers by the address they sit at: the words a load off the pointer reads, by offset."""
VTABLE = Tag("vtable")
Cell = tuple[int, int]
"""An entity cell: (offset, width in bytes)."""
Known = int | frozenset[int]
"""What a path knows of a cell: its value, or values it is not."""
Facts = Mapping[Cell, Known]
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


@dataclass(frozen=True)
class _Operand:
    """Where the walker keeps the value a switch's operand loaded."""

    jump_address: int


Decide = Callable[[int, int | None, tuple[int | None, ...]], int | float | None]
"""What a caller of `Walker.run` decides: see there."""
_Env = dict["Register | _Operand", Value]
_PASSED = (Gpr.a0, Gpr.a1, Gpr.a2, Gpr.a3, Fpr.fa0)
"""What a descended-into callee is seeded with."""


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
    visited: frozenset[int] = frozenset()
    steps: int = 0
    fcc: bool | None = None
    """The last float compare's result, when both its operands were known."""

    def fork(self, pc: int, guards: tuple[str, ...] = ()) -> _Path:
        return _Path(
            pc,
            dict(self.env),
            dict(self.facts),
            self.guards + guards,
            self.visited,
            self.steps,
            self.fcc,
        )

    def learn(self, cell: Cell, value: int, equal: bool) -> None:
        if equal:
            self.facts[cell] = value
        else:
            old = self.facts.get(cell)
            self.facts[cell] = (old if isinstance(old, frozenset) else frozenset()) | {value}


def _bits(value: int) -> float:
    return float(struct.unpack("<f", struct.pack("<I", value & _MASK))[0])


def _float_bits(value: float) -> int:
    """`value` rounded to single precision, as the word a float register holds."""
    return int(struct.unpack("<I", struct.pack("<f", value))[0])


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
    with the values of `args` there, and the value of a `probes` instruction's register as it
    runs (a Site of kind "probe"). It reads constant-pool floats and does single-precision
    arithmetic on them; a call to a `returns` target leaves that float in $f0. A float register
    is held as its bits, so `args` can name one (`Fpr.fa0`). With `cells` (see `run`) it also
    reads and writes the entity's float cells and decides a branch on a float compare of two
    values it knows. With `pointers` a load of a word at a listed address is that pointer, and a
    word loaded off it is the one listed (an unlisted one is unknown). A pc runs at most once per
    path; `max_paths` path ends and `max_steps` per path bound a walk, and `truncated` names the
    functions that hit one.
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
        args: tuple[Register, ...] = (Gpr.a1, Gpr.a2, Gpr.a3),
        probes: Mapping[int, Register] | None = None,
        returns: Mapping[int, float] | None = None,
        guards: bool = True,
        max_paths: int = 4000,
        max_steps: int = 700,
    ) -> None:
        self.code, self.watch = code, dict(watch)
        self.methods = dict(methods or {})
        self.follow = follow
        self.depth, self.facts, self.names = depth, dict(facts or {}), dict(names or {})
        self.pointers = {address: dict(words) for address, words in (pointers or {}).items()}
        self.args, self.probes = args, dict(probes or {})
        self.returns = {target: _float_bits(value) for target, value in (returns or {}).items()}
        self._found: list[tuple[dict[Site, None], tuple[int, ...]]] = []
        self.guards, self.max_paths, self.max_steps = guards, max_paths, max_steps
        self.truncated: set[int] = set()
        self._memo: dict[tuple[object, ...], tuple[Site, ...]] = {}
        self._decide: Decide | None = None
        self._cells: MutableMapping[int, float] | None = None
        self._persist = False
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
        persist: bool = False,
    ) -> list[Site]:
        """Every watched call some path from `function_start` reaches, once per distinct Site.

        `decide(pc, target, args)` answers for the caller: the $v0 a call at `pc` to `target`
        leaves (`args`: the walker's argument registers there; a float answers $f0 instead) or
        the outcome of a branch at `pc` the walk cannot decide (1 taken, 0 not; no target, `args`
        empty). None leaves it to the walk, which forks. A run with `decide`, `cells` or
        `persist` is not memoised.

        `cells` are the entity's float cells by offset: a load from the entity reads one it
        holds, a store writes it (an unknown value removes it), and `decide` may change them
        between calls. They are shared by every path and callee, in the order they are walked, so
        they are exact for a walk `decide` keeps on one path. They also let a branch on a float
        compare of two known values decide itself, and `decide` hear of a tail call, its answer
        unused.

        With `persist`, every store of a byte, half or word to the entity is also a Site of kind
        "store", `args` (offset, width, value): what a caller that carries cells from one run to
        the next (as `facts`) reads off it; the value is None where it is not known."""
        env: _Env = {register: value for register, value in (seed or {}).items()}
        before, self._decide = self._decide, decide
        held, self._cells = self._cells, cells
        kept, self._persist = self._persist, persist
        try:
            return list(self._run(function_start, env, {**self.facts, **(facts or {})}, 0, ()))
        finally:
            self._decide, self._cells, self._persist = before, held, kept

    def _run(
        self,
        function_start: int,
        seed: _Env,
        facts: dict[Cell, Known],
        depth: int,
        via: tuple[int, ...],
    ) -> tuple[Site, ...]:
        key = (function_start, frozenset(seed.items()), frozenset(facts.items()), depth, via)
        if self._decide is not None or self._cells is not None or self._persist:
            return self._walk(_Path(function_start, {Gpr.a0: ENTITY, **seed}, facts), depth, via)
        if key not in self._memo:
            start = _Path(function_start, {Gpr.a0: ENTITY, **seed}, facts)
            self._memo[key] = self._walk(start, depth, via)
        return self._memo[key]

    def _walk(self, start: _Path, depth: int, via: tuple[int, ...]) -> tuple[Site, ...]:
        code, function_start = self.code, start.pc
        out: dict[Site, None] = {}
        self._found.append((out, via))
        states: set[tuple[object, ...]] = set()
        work, ends = [start], 0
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
                    ends += 1
                    break
                state = (
                    walk_path.pc,
                    frozenset(walk_path.env.items()),
                    frozenset(walk_path.facts.items()),
                    walk_path.guards if self.guards else (),
                    walk_path.fcc,
                )
                if state in states:
                    ends += 1
                    break
                states.add(state)
                walk_path.visited, walk_path.steps = (
                    walk_path.visited | {walk_path.pc},
                    walk_path.steps + 1,
                )
                ins = code.instruction_at(walk_path.pc)
                if not ins.hasDelaySlot():
                    self._exec(ins, walk_path)
                    walk_path.pc += 4
                    continue
                slot = (
                    code.instruction_at(walk_path.pc + 4) if walk_path.pc + 4 in code.text else None
                )
                if ins.isBranch():
                    self._branch(ins, slot, walk_path, work)
                    continue
                if ins.isReturn():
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
                target: Value | None = walk_path.env.get(ins.rs) if jump is None else jump
                self._exec(slot, walk_path)
                for site in self._call(target, walk_path, depth, via, ins.doesLink()):
                    out.setdefault(site)
                if not ins.doesLink():
                    if self._cells is not None:  # a tail call is a call: `decide` hears of it
                        self._tell(target, walk_path)
                    ends += 1
                    break
                self._after_call(target, walk_path)
                walk_path.pc += 8
        self._found.pop()
        return tuple(out)

    def _branch(
        self, ins: Instruction, slot: Instruction | None, walk_path: _Path, work: list[_Path]
    ) -> None:
        """Step `walk_path` past a branch, queueing the other side of a fork."""
        target = ins.getBranchVramGeneric()
        if ins.isUnconditionalBranch():
            self._exec(slot, walk_path)
            walk_path.pc = target
            return
        fork = self._cond(ins, walk_path)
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
        slot: Instruction | None,
        walk_path: _Path,
        work: list[_Path],
    ) -> bool:
        """Follow a jump table: to its case when the index is known, else fork every case.
        True when `walk_path` goes on."""
        dest = walk_path.env.get(ins.rs)
        raw = walk_path.env.get(_Operand(switch.jump_address))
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
    ) -> list[Site]:
        """The watched calls a call reaches; a tail call continues at the same depth."""
        kind = None
        if isinstance(target, int):
            kind = self.watch.get(target)
        elif isinstance(target, Tag) and target.kind == "method" and target.source is not None:
            kind = self.methods.get(target.source)
        site = walk_path.pc
        if kind is not None:
            args = tuple(
                value if isinstance(value := walk_path.env.get(register), int) else None
                for register in self.args
            )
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
        if self._decide is None:
            return None
        args = tuple(
            value if isinstance(value := walk_path.env.get(register), int) else None
            for register in self.args
        )
        return self._decide(walk_path.pc, target if isinstance(target, int) else None, args)

    def _after_call(self, target: Value | None, walk_path: _Path) -> None:
        frame = None
        if target in _FRAMED:
            bits = walk_path.env.get(Fpr.fa0)
            frame = round(_bits(bits), 2) if isinstance(bits, int) else None
        said = self._tell(target, walk_path)
        for register in CALL_CLOBBERS:
            walk_path.env.pop(register, None)
        result = said if isinstance(said, int) else None
        walk_path.env[Gpr.v0] = (
            result
            if result is not None
            else Tag(
                "result", target if isinstance(target, int) else None, frame, site=walk_path.pc
            )
        )
        if isinstance(said, float):
            walk_path.env[Fpr.fv0] = _float_bits(said)
        elif isinstance(target, int) and target in self.returns:
            walk_path.env[Fpr.fv0] = self.returns[target]

    # --- conditions ---

    def _cond(self, ins: Instruction, walk_path: _Path) -> _Fork:
        unique_id = ins.uniqueId
        if unique_id in _FCC:
            return (
                _Fork()
                if self._cells is None or walk_path.fcc is None
                else _Fork(walk_path.fcc == _FCC[unique_id])
            )
        if unique_id in _TWO:
            x = _value(walk_path.env, ins.rs)
            y = (
                0
                if unique_id in (InstrId.cpu_beqz, InstrId.cpu_bnez)
                else _value(walk_path.env, ins.rt)
            )
            equality = _TWO[unique_id]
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
                yes_guards, no_guards = (f"{name}=={_signed(lit)}",), (f"{name}!={_signed(lit)}",)
            taken, fell = (yes_guards, no_guards) if equality else (no_guards, yes_guards)
            return _Fork(None, taken, fell, cell, lit & _MASK, equality)
        if unique_id in _ONE:
            x = _value(walk_path.env, ins.rs)
            operation, when, otherwise = _ONE[unique_id]
            if isinstance(x, int):
                return _Fork(operation(_signed(x)))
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

    def _exec(self, ins: Instruction | None, walk_path: _Path) -> None:
        """Interpret one non-control instruction into the path."""
        if ins is None or ins.isNop():
            return
        if ins.vram in self.probes:
            probe_value = _value(walk_path.env, self.probes[ins.vram])
            out, via = self._found[-1]
            out.setdefault(
                Site(
                    ins.vram,
                    "probe",
                    (probe_value if isinstance(probe_value, int) else None,),
                    walk_path.guards,
                    via,
                )
            )
        unique_id = ins.uniqueId
        if ins.doesStore():
            self._store(ins, unique_id, walk_path)
            return
        if unique_id in _COMPARE and self._cells is not None:
            x, y = walk_path.env.get(ins.fs), walk_path.env.get(ins.ft)
            if isinstance(x, int) and isinstance(y, int):
                walk_path.fcc = _COMPARE[unique_id](_bits(x), _bits(y))
            else:
                walk_path.fcc = None
            return
        value = self._eval(ins, unique_id, walk_path)
        if ins.vram in self._operands:
            key = _Operand(self._operands[ins.vram])
            walk_path.env.pop(key, None)
            if value is not None:
                walk_path.env[key] = value
        dests = _dests(ins)
        for destination in dests:
            walk_path.env.pop(destination, None)
        if value is not None and dests:
            walk_path.env[dests[0]] = value

    def _store(self, ins: Instruction, unique_id: rabbitizer.Enum, walk_path: _Path) -> None:
        if _value(walk_path.env, ins.rs) != ENTITY:
            return
        off = ins.getProcessedImmediate()
        if unique_id == InstrId.cpu_swc1:
            bits = walk_path.env.get(ins.ft)
            if self._cells is not None and isinstance(bits, int):
                self._cells[off] = _bits(bits)
            elif self._cells is not None:
                self._cells.pop(off, None)
            return
        if unique_id not in _WIDTH:
            return
        width = _WIDTH[unique_id]
        for cell in [
            fact for fact in walk_path.facts if fact[0] < off + width and off < fact[0] + fact[1]
        ]:
            del walk_path.facts[cell]
        value = _value(walk_path.env, ins.rt)
        if isinstance(value, int):
            walk_path.facts[off, width] = value & ((1 << 8 * width) - 1)
        if self._persist:
            out, via = self._found[-1]
            got = value & ((1 << 8 * width) - 1) if isinstance(value, int) else None
            out.setdefault(Site(ins.vram, "store", (off, width, got), walk_path.guards, via))
        if self._cells is not None and width == 4 and off in self._cells:
            if isinstance(value, int):
                self._cells[off] = _bits(value)
            else:
                del self._cells[off]

    def _eval(self, ins: Instruction, unique_id: rabbitizer.Enum, walk_path: _Path) -> Value | None:
        env = walk_path.env
        if ins.doesLoad():
            base = _value(env, ins.rs)
            off = ins.getProcessedImmediate()
            if base == ENTITY:
                if unique_id == InstrId.cpu_lw and off == 0:
                    return VTABLE
                if unique_id == InstrId.cpu_lwc1 and self._cells is not None and off in self._cells:
                    return _float_bits(self._cells[off])
                if unique_id == InstrId.cpu_lwc1 and isinstance(
                    word := walk_path.facts.get((off, 4)), int
                ):
                    return word  # the bits of a word the path stored
                width = _WIDTH.get(unique_id, 0)
                fact = walk_path.facts.get((off, width))
                if isinstance(fact, int):
                    signed = unique_id in (InstrId.cpu_lb, InstrId.cpu_lh)
                    return _extend(fact, width) & _MASK if signed else fact
                return Tag("cell", off, size=width)
            if base == VTABLE and unique_id == InstrId.cpu_lw:
                return Tag("method", off)
            if isinstance(base, Tag) and base.kind == "global" and unique_id == InstrId.cpu_lw:
                return self.pointers.get(base.source or 0, {}).get(off)
            if isinstance(base, int) and unique_id == InstrId.cpu_lw:
                address = (base + off) & _MASK
                return (
                    Tag("global", address)
                    if address in self.pointers
                    else self._tables.get(address)
                )
            if isinstance(base, int) and unique_id == InstrId.cpu_lwc1:
                try:
                    return self.code.mem.u32((base + off) & _MASK)
                except Unmapped:
                    return None
            return None
        if unique_id == InstrId.cpu_lui:
            return (ins.getProcessedImmediate() << 16) & _MASK
        if unique_id in _IMM:
            x = _value(env, ins.rs)
            imm = ins.getProcessedImmediate()
            if unique_id == InstrId.cpu_andi and isinstance(x, Tag) and imm in (0xFF, 0xFFFF):
                return x
            return _IMM[unique_id](x, imm) if isinstance(x, int) else None
        if unique_id in _REG:
            x, y = _value(env, ins.rs), _value(env, ins.rt)
            if unique_id in (InstrId.cpu_addu, InstrId.cpu_or) and (x == 0 or y == 0):
                return y if x == 0 else x
            return (
                _REG[unique_id](x, y) & _MASK if isinstance(x, int) and isinstance(y, int) else None
            )
        if unique_id in _SHIFT:
            x = _value(env, ins.rt)
            return _SHIFT[unique_id](x, ins.sa) & _MASK if isinstance(x, int) else None
        if unique_id in _EXTEND:
            x = _value(env, ins.rt)
            return _extend(x, _EXTEND[unique_id]) & _MASK if isinstance(x, int) else x
        if unique_id in (InstrId.cpu_negu, InstrId.cpu_neg):
            x = _value(env, ins.rt)
            return -x & _MASK if isinstance(x, int) else None
        if unique_id in _MINMAX:
            x, y = _value(env, ins.rs), _value(env, ins.rt)
            if isinstance(x, int) and isinstance(y, int):
                return _MINMAX[unique_id](_signed(x & _MASK), _signed(y & _MASK)) & _MASK
            return None
        if unique_id == InstrId.cpu_move:
            return _value(env, ins.rs)
        if unique_id == InstrId.cpu_mtc1:
            x = _value(env, ins.rt)
            return x if isinstance(x, int) else None
        if unique_id == InstrId.cpu_mfc1:
            x = env.get(ins.fs)
            return x if isinstance(x, int) else None
        if unique_id == InstrId.cpu_mov_s:
            return env.get(ins.fs)
        if unique_id in _FLOAT:
            x, y = env.get(ins.fs), env.get(ins.ft)
            if isinstance(x, int) and isinstance(y, int):
                try:
                    return _float_bits(_FLOAT[unique_id](_bits(x), _bits(y)))
                except ArithmeticError:
                    return None
            return None
        if unique_id == InstrId.cpu_cvt_s_w:
            x = env.get(ins.fs)
            return _float_bits(float(_signed(x & _MASK))) if isinstance(x, int) else None
        if unique_id == InstrId.cpu_trunc_w_s:
            x = env.get(ins.fs)
            try:
                return int(_bits(x)) & _MASK if isinstance(x, int) else None
            except (ValueError, OverflowError):
                return None
        return None


def _cell(value: Value | None) -> Cell | None:
    if isinstance(value, Tag) and value.kind == "cell" and value.source is not None and value.size:
        return (value.source, value.size)
    return None


def _excluded(fact: Known | None) -> frozenset[int]:
    return fact if isinstance(fact, frozenset) else frozenset()


def _value(env: _Env, reg: Register) -> Value | None:
    return 0 if reg == Gpr.zero else env.get(reg)


def _extend(x: int, width: int) -> int:
    bits = 8 * width
    x &= (1 << bits) - 1
    return x - (1 << bits) if x >> (bits - 1) else x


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


def _slt(x: int, y: int) -> int:
    return int(_signed(x & _MASK) < _signed(y & _MASK))


def _sltu(x: int, y: int) -> int:
    return int((x & _MASK) < (y & _MASK))


_Op2 = Callable[[int, int], int]
_IMM: dict[rabbitizer.Enum, _Op2] = {
    InstrId.cpu_addiu: lambda x, immediate: (x + immediate) & _MASK,
    InstrId.cpu_addi: lambda x, immediate: (x + immediate) & _MASK,
    InstrId.cpu_andi: lambda x, immediate: x & immediate,
    InstrId.cpu_ori: lambda x, immediate: x | immediate,
    InstrId.cpu_xori: lambda x, immediate: x ^ immediate,
    InstrId.cpu_slti: _slt,
    InstrId.cpu_sltiu: _sltu,
}
_REG: dict[rabbitizer.Enum, _Op2] = {
    InstrId.cpu_addu: lambda x, y: x + y,
    InstrId.cpu_add: lambda x, y: x + y,
    InstrId.cpu_subu: lambda x, y: x - y,
    InstrId.cpu_sub: lambda x, y: x - y,
    InstrId.cpu_and: lambda x, y: x & y,
    InstrId.cpu_or: lambda x, y: x | y,
    InstrId.cpu_xor: lambda x, y: x ^ y,
    InstrId.cpu_nor: lambda x, y: ~(x | y),
    InstrId.cpu_slt: _slt,
    InstrId.cpu_sltu: _sltu,
}
_SHIFT: dict[rabbitizer.Enum, _Op2] = {
    InstrId.cpu_sll: lambda x, amount: x << amount,
    InstrId.cpu_srl: lambda x, amount: (x & _MASK) >> amount,
    InstrId.cpu_sra: lambda x, amount: _signed(x & _MASK) >> amount,
}
_MINMAX: dict[rabbitizer.Enum, Callable[[int, int], int]] = {
    InstrId.r4000allegrex_max: max,
    InstrId.r4000allegrex_min: min,
}
_EXTEND: dict[rabbitizer.Enum, int] = {InstrId.r4000allegrex_seb: 1, InstrId.r4000allegrex_seh: 2}
_TWO: dict[rabbitizer.Enum, bool] = {
    InstrId.cpu_beq: True,
    InstrId.cpu_beql: True,
    InstrId.cpu_beqz: True,
    InstrId.cpu_bne: False,
    InstrId.cpu_bnel: False,
    InstrId.cpu_bnez: False,
}
"""Branches on (in)equality of rs and rt: True when they branch on equal."""
_ONE: dict[rabbitizer.Enum, tuple[Callable[[int], bool], str, str]] = {
    InstrId.cpu_blez: (lambda x: x <= 0, "<=0", ">0"),
    InstrId.cpu_blezl: (lambda x: x <= 0, "<=0", ">0"),
    InstrId.cpu_bgtz: (lambda x: x > 0, ">0", "<=0"),
    InstrId.cpu_bgtzl: (lambda x: x > 0, ">0", "<=0"),
    InstrId.cpu_bltz: (lambda x: x < 0, "<0", ">=0"),
    InstrId.cpu_bltzl: (lambda x: x < 0, "<0", ">=0"),
    InstrId.cpu_bgez: (lambda x: x >= 0, ">=0", "<0"),
    InstrId.cpu_bgezl: (lambda x: x >= 0, ">=0", "<0"),
}
"""Branches comparing rs with zero: (outcome, guard if taken, guard if not)."""
_FIELD_NAMES: dict[int, str] = {
    int(offset): name.lower() for name, offset in addresses.ENTITY.fields.items()
}
"""Guard subjects by entity offset: the ENTITY field starting there."""
