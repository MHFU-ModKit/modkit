# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A script's bytes run as the game runs them, for tests: the moves it enters and the addresses
it passes. The caller answers each test by its address and gives the draws.

It reads bytes, not a tree, so that it can check what is built from one. Calls keep the three
return slots `budget`'s docstring names, and walks and routes are not followed. The draw counter
is carried as the chance of each of its values, so that `outcomes` and `travel` give the exact
chance of every way a script can run."""

from __future__ import annotations

import heapq
from collections.abc import Callable, Hashable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from typing import NamedTuple

from mhfu_ai_script import asm, ir, walk
from mhfu_ai_script.disasm import BadScript, Insn, Reader, fetch, markers
from mhfu_ai_script.opcodes import BY_NAME, END_KINDS, Flow, Shape, slot

__all__ = [
    "LIMIT",
    "Counter",
    "Run",
    "Scans",
    "add",
    "entries",
    "outcomes",
    "run",
    "travel",
    "uniform",
]

LIMIT = 400
"""Instructions a run takes before it is given up."""
_CALLS = {"call": 0, "call_deep": 1, "call_ret": 2}
_RETURNS = {"return": 0, "return2": 1, "return_ret": 2}
_ROUNDS = 32
"""Times `travel` goes on from one place."""
Counter = dict[int, Fraction]
"""The chance of each value of the draw counter; their sum is the chance of being here. In
`run` a value is the counter; in the others it is its known low bits below one bit that says how
many they are, the rest alike likely."""


@dataclass
class Run:
    """What one run of the script did."""

    moves: list[tuple[int, int]] = field(default_factory=list)
    path: list[int] = field(default_factory=list)
    """The address of every instruction, in order."""
    picks: list[tuple[int, int]] = field(default_factory=list)
    """Each pick made: its opener and the branch it took."""
    ops: list[tuple[str, dict[str, int]]] = field(default_factory=list)
    """Every other instruction that does something: its name and operands."""
    left: str = ""
    """How it ended: an end kind, a goto, `off the end`, `stop` or `limit`."""
    stalled: set[int] = field(default_factory=set)
    """Blocks whose end the game's scan does not find, taken from `disasm.markers`."""

    @property
    def seen(self) -> set[int]:
        return set(self.path)


def entries(program: ir.Program, header: ir.Header, image: asm.Image) -> dict[tuple[int, int], int]:
    """Where each list entry of `header` that names a routine lies in `image`."""
    tables = program.tables()
    routines = {routine.name for routine in program.routines()}
    return {
        (number, index): image.items[name][0]
        for number, table in enumerate(header.fields)
        if isinstance(table, str) and slot(number).kind != "data"
        for index, name in enumerate(tables[table].slots)
        if isinstance(name, str) and name in routines
    }


@dataclass
class Scans:
    """What one image's runs found, kept for the next ones."""

    instructions: dict[int, Insn] = field(default_factory=dict)
    blocks: dict[int, list[int] | None] = field(default_factory=dict)


def _fetched(read: Reader, pc: int, scans: Scans) -> Insn:
    found = scans.instructions.get(pc)
    if found is None:
        found = scans.instructions[pc] = fetch(read, pc)
    return found


def _markers(read: Reader, pc: int, done: Run) -> list[int] | None:
    """The block's markers as the game finds them; None where the bytes run out."""
    scan = walk.scan(read, pc)
    if scan.stop is None:
        return scan.markers
    if scan.stop != "stall":
        return None
    found = markers(read, pc)
    opener = BY_NAME["switch_enemy_var"].code
    if not any(read(at) == opener and read(at + 1) == 0 for at in range(pc, found[-1])):
        return None
    done.stalled.add(pc)
    return found


def _taken(weights: list[int], roll: int) -> int:
    """The branch of a pick that `roll` takes."""
    for index, weight in enumerate(weights):
        if weight and (weight == 0xFF or roll < weight):
            return index
        roll -= weight
    return len(weights) - 1


def uniform(mass: Fraction = Fraction(1)) -> Counter:
    """A draw nothing is known of."""
    return dict.fromkeys(range(32, 64), mass / 32)


def _stepped(value: int) -> int:
    """A value of `uniform` after a step of the counter."""
    known = 1 << (value.bit_length() - 1)
    return known | (value + 1) & (known - 1)


class _State(NamedTuple):
    pc: int
    returns: tuple[tuple[int, int] | None, ...] = (None, None, None)
    """Where each return slot leads and the repeats open there."""
    depth: int = 0
    loops: tuple[tuple[int, int, int], ...] = ()
    """The open repeats: where each closes, where its body starts, rounds still to play."""


class _Next(NamedTuple):
    state: _State
    counter: Counter
    event: tuple[object, ...] = ()


@dataclass
class _Machine:
    read: Reader
    lists: Mapping[tuple[int, int], int]
    answer: Callable[[int, int], int]
    renew: Callable[[Counter], Counter]
    """The counter after a yield."""
    independent: bool
    """Whether the counter is a distribution (`Counter`) and not one value."""
    stop: int
    scans: Scans
    stalls: Run = field(default_factory=Run)

    def step(self, state: _State, counter: Counter) -> str | list[_Next]:
        """What follows one instruction: how the run is left, or where it goes on."""
        pc = state.pc
        if pc == self.stop and all(back is None for back in state.returns):
            return "stop"
        try:
            insn = _fetched(self.read, pc, self.scans)
        except BadScript:
            return "off the end"
        name, role, after = insn.opcode.name, insn.role, pc + insn.length
        ahead = state._replace(pc=after)
        if name == "enter":
            event: tuple[object, ...] = ("move", insn.args["main"], insn.args["sub"])
            return [_Next(ahead, self.renew(counter), event)]
        if name in ("rng_step", "rng_step2"):
            step = _stepped if self.independent else lambda value: value + 1
            return [_Next(ahead, {step(value): chance for value, chance in counter.items()})]
        if insn.opcode.flow is Flow.END:
            return self._end(state, counter, END_KINDS[insn.args["kind"]])
        if insn.opcode.flow is Flow.GOTO:
            return "goto"
        if name in _CALLS:
            return self._call(state, counter, insn, after)
        if role == "close" and state.loops and state.loops[-1][0] == pc:
            close, start, rounds = state.loops[-1]
            if rounds:
                again = (*state.loops[:-1], (close, start, rounds - 1))
                return [_Next(state._replace(pc=start, loops=again), counter)]
            return [_Next(ahead._replace(loops=state.loops[:-1]), counter)]
        if role is None or role == "close":
            event = ("op", name, dict(insn.args)) if role is None else ()
            return [_Next(ahead, counter, () if name in ("nop", "nop2") else event)]
        return self._block(state, counter, insn, after)

    def _end(self, state: _State, counter: Counter, kind: str) -> str | list[_Next]:
        index = _RETURNS.get(kind)
        back = None if index is None else state.returns[index]
        if index is None or back is None:
            return kind
        returns = (*state.returns[:index], None, *state.returns[index + 1 :])
        depth = {0: 0, 1: 1}.get(index, state.depth)
        return [_Next(_State(back[0], returns, depth, state.loops[: back[1]]), counter)]

    def _call(self, state: _State, counter: Counter, insn: Insn, after: int) -> str | list[_Next]:
        ref = insn.refs[0]
        target = self.lists.get((ref.field, ref.index))
        if target is None:
            # an empty slot gives the interpreter no script, which ends its run
            return "goto"
        index = _CALLS[insn.opcode.name]
        returns = state.returns
        if index == 2 or state.depth == index:
            saved = (after, len(state.loops))
            returns = (*returns[:index], saved, *returns[index + 1 :])
        depth = index + 1 if index < 2 else state.depth
        return [_Next(_State(target, returns, depth, state.loops), counter)]

    def _block(self, state: _State, counter: Counter, insn: Insn, after: int) -> str | list[_Next]:
        pc, role, shape = state.pc, insn.role, insn.opcode.shape
        if pc not in self.scans.blocks:
            self.scans.blocks[pc] = _markers(self.read, pc, self.stalls)
        found = self.scans.blocks[pc]
        if not found:
            return "off the end"
        past = found[-1] + 2
        if role == "mid":
            return [_Next(state._replace(pc=past), counter)]
        if shape is Shape.REPEAT:
            loop = (found[-1], after, max(insn.args["count"] - 1, 0))
            return [_Next(state._replace(pc=after, loops=(*state.loops, loop)), counter)]
        arms = found[:-1]

        def inside(way: int) -> _State:
            body = arms[way] + _fetched(self.read, arms[way], self.scans).length
            return state._replace(pc=body if way < len(arms) else past)

        if shape is Shape.RANDOM:
            weights = [_fetched(self.read, at, self.scans).args["weight"] for at in arms]
            return self._pick(counter, weights, min(insn.args.get("shift", 0), 11), pc, inside)
        way = self.answer(pc, len(arms))
        if shape is Shape.IF_ELSE:
            if way == -1:
                return [_Next(state._replace(pc=after), counter)]
            way = 0
        if way >= len(arms):
            return [_Next(state._replace(pc=past), counter)]
        return [_Next(inside(way), counter)]

    def _pick(
        self,
        counter: Counter,
        weights: list[int],
        shift: int,
        pc: int,
        inside: Callable[[int], _State],
    ) -> list[_Next]:
        parts: dict[int, Counter] = {}
        read = shift + 5
        for value, chance in counter.items():
            known = value.bit_length() - 1
            more = max(read - known, 0) if shift and self.independent else 0
            for high in range(1 << more):
                # the bits read and not yet known go in below the one that says how many are
                found = (1 << read | high << known | value - (1 << known)) if more else value
                part = parts.setdefault(_taken(weights, (found >> shift) % 32), {})
                part[found] = part.get(found, Fraction(0)) + chance / (1 << more)
        return [_Next(inside(way), part, ("pick", pc, way)) for way, part in sorted(parts.items())]


def _note(done: Run, event: tuple[object, ...]) -> None:
    match event:
        case ("move", main, sub):
            done.moves.append((main, sub))  # type: ignore[arg-type]
        case ("op", name, args):
            done.ops.append((name, args))  # type: ignore[arg-type]
        case ("pick", pc, way):
            done.picks.append((pc, way))  # type: ignore[arg-type]


def _runs(
    machine: _Machine, state: _State, counter: Counter, limit: int
) -> Iterator[tuple[Run, Fraction]]:
    """Every way the script runs from `state`, with its chance."""
    todo = [(state, counter, Run(), limit)]
    while todo:
        state, counter, done, rest = todo.pop()
        while True:
            done.path.append(state.pc)
            found = machine.step(state, counter) if rest else "limit"
            rest -= 1
            if isinstance(found, str) or not found:
                done.left = found if isinstance(found, str) else "off the end"
                done.stalled = machine.stalls.stalled
                yield done, sum(counter.values(), Fraction(0))
                break
            for other in found[1:]:
                copy = Run(list(done.moves), list(done.path), list(done.picks), list(done.ops))
                _note(copy, other.event)
                todo.append((other.state, other.counter, copy, rest))
            state, counter, event = found[0]
            _note(done, event)


def run(
    read: Reader,
    lists: Mapping[tuple[int, int], int],
    pc: int,
    *,
    answer: Callable[[int, int], int],
    draws: Callable[[int], int],
    first: int,
    stop: int = -1,
    depth: int = 0,
    limit: int = LIMIT,
    scans: Scans | None = None,
) -> Run:
    """Run from `pc` until `stop` is reached with no call open, or the routine is left. A `pc` in
    a called routine needs the `depth` its calls gave: 1 after `call`, 2 after `call_deep`.
    `answer(pc, arms)` is the way a test takes (an if's yes is -1, `arms` or more is none of them).
    `first` is the draw counter at the start, `draws(n)` what it holds after the n-th yield."""
    yields = 0

    def renew(_: Counter) -> Counter:
        nonlocal yields
        yields += 1
        return {draws(yields): Fraction(1)}

    scans = Scans() if scans is None else scans
    machine = _Machine(read, lists, answer, renew, False, stop, scans)
    ((done, _),) = _runs(machine, _State(pc, depth=depth), {first: Fraction(1)}, limit)
    return done


def _exact(
    read: Reader,
    lists: Mapping[tuple[int, int], int],
    answer: Callable[[int, int], int],
    stop: int,
    scans: Scans | None,
) -> _Machine:
    def renew(counter: Counter) -> Counter:
        return uniform(sum(counter.values(), Fraction(0)))

    return _Machine(read, lists, answer, renew, True, stop, Scans() if scans is None else scans)


def outcomes(
    read: Reader,
    lists: Mapping[tuple[int, int], int],
    pc: int,
    *,
    answer: Callable[[int, int], int],
    counter: Counter,
    stop: int = -1,
    depth: int = 0,
    limit: int = LIMIT,
    scans: Scans | None = None,
) -> Iterator[tuple[Run, Fraction]]:
    """Every way `run` can go for a draw counter distributed as `counter`, each with its chance;
    the draw after a yield is any of them."""
    machine = _exact(read, lists, answer, stop, scans)
    return _runs(machine, _State(pc, depth=depth), counter, limit)


def travel(
    read: Reader,
    lists: Mapping[tuple[int, int], int],
    pc: int,
    *,
    answer: Callable[[int, int], int],
    visit: Callable[[Hashable, int, tuple[int, ...], Counter], Hashable],
    counter: Counter | None = None,
    scans: Scans | None = None,
    limit: int = 20000,
) -> None:
    """Every way the script can run from `pc`, ways that meet taken together: `visit(tag, pc,
    returns, counter)` is told each place with the addresses its open calls return to, and gives
    the tag to go on with (the start's is None), or False to go no further."""
    machine = _exact(read, lists, answer, -1, scans)
    start = dict(counter) if counter else uniform()
    waiting: dict[tuple[_State, Hashable], Counter] = {(_State(pc), None): start}
    order: list[tuple[tuple[int, ...], int, tuple[_State, Hashable]]] = [
        (_place(_State(pc)), 0, (_State(pc), None))
    ]
    seen: dict[tuple[_State, Hashable], int] = {}
    for number in range(1, limit):
        if not order:
            break
        key = heapq.heappop(order)[2]
        state, tag = key
        counter = waiting.pop(key)
        seen[key] = seen.get(key, 0) + 1
        # only a call that never comes back brings the same place round and round
        if seen[key] > _ROUNDS:
            continue
        returns = tuple(back[0] for back in state.returns if back)
        tag = visit(tag, state.pc, returns, counter)
        steps = [] if tag is False else machine.step(state, counter)
        for step in steps if isinstance(steps, list) else ():
            found = (step.state, tag)
            if found not in waiting:
                heapq.heappush(order, (_place(step.state), number, found))
            add(waiting.setdefault(found, {}), step.counter)


def _place(state: _State) -> tuple[int, ...]:
    """Where a state stands in the order the script runs."""
    return (*sorted(back[0] for back in state.returns if back), state.pc)


def add(into: Counter, more: Counter) -> None:
    """Count the draws of `more` to `into`."""
    for value, chance in more.items():
        into[value] = into.get(value, Fraction(0)) + chance
