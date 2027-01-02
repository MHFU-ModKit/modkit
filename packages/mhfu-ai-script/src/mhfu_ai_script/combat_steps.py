# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A body of a script as the steps of a combo, run forwards as the game runs it: calls followed
(`budget.call_saves`), and the draws that can arrive carried through (`draw`)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from math import inf
from typing import NamedTuple

from mhfu_ai_script import draw, ir
from mhfu_ai_script.budget import CALL_SLOT, RETURN_SLOT, call_saves
from mhfu_ai_script.combat_model import (
    QUIET,
    Answer,
    Call,
    End,
    Jump,
    Loop,
    Move,
    Pick,
    StateChange,
    Step,
    Steps,
    Test,
    Weight,
)
from mhfu_ai_script.opcodes import END_KINDS, Flow, Shape

__all__ = ["BEHIND_CALL", "BEHIND_END", "CALLS", "Bodies", "Context", "Frame", "Path", "Walked"]

CALLS = {
    name: kind
    for name, saved in CALL_SLOT.items()
    for kind, slot in RETURN_SLOT.items()
    if saved == slot
}
"""The call opcodes and the `end` kind that returns from each."""
BEHIND_END = "never played: it stands behind an end"
BEHIND_CALL = "never played: the call before it does not come back here"
_STEPS_DRAW = ("rng_step", "rng_step2")
LIMITS = ("switch_hp", "switch_dist")
"""The switches whose first case above the value is taken."""
_NODES = 5_000_000
"""Nodes a program may take to read; the game's own take under half of it."""

Spread = draw.Spread
Exits = draw.Exits
Then = Mapping[Spread, frozenset[Exits]]
"""For each draw that arrives, the ways on: one per way the tests can go."""


class Frame(NamedTuple):
    """The game's call depth and the return slots saved on the way."""

    depth: int = 0
    saved: frozenset[int] = frozenset()

    def call(self, name: str) -> tuple[bool, Frame]:
        """Whether the call saves its return, and the frame inside it."""
        index = CALL_SLOT[name]
        saves, depth = call_saves(index, self.depth)
        return saves, Frame(depth, self.saved | {index} if saves else self.saved)

    def lost(self, name: str) -> bool:
        """Whether the call's return leads to an outer caller, so that nothing after it runs."""
        index = CALL_SLOT[name]
        return not call_saves(index, self.depth)[0] and index in self.saved


class Path(NamedTuple):
    """One way to where a node stands: what the game answered on it and the draws it brings."""

    answers: tuple[Answer, ...] = ()
    facts: frozenset[tuple[object, object]] = frozenset()
    """The tests answered with nothing done since, by what they ask; for one of `LIMITS`, by its
    name, what its value lies between."""
    draws: tuple[Spread, ...] = (draw.FRESH,)
    """One per way the tests it did not record can have gone."""


class Context(NamedTuple):
    """What is known where a node stands."""

    start: str
    paths: tuple[Path, ...] = (Path(),)
    """Kept apart where they bring other sets of draws."""
    frame: Frame = Frame()
    certain: bool = True

    @property
    def draws(self) -> tuple[Spread, ...]:
        """The draws of all paths."""
        return tuple(dict.fromkeys(found for path in self.paths for found in path.draws))

    def along(self, paths: tuple[Path, ...]) -> Context:
        """The context on these paths instead."""
        return self._replace(paths=paths)

    def bringing(self, draws: Iterable[Spread]) -> Context:
        """The context with these draws, on the way of its first path."""
        return self.along((self.paths[0]._replace(draws=tuple(draws)),))

    def knowing(self, block: ir.Block, answer: Answer) -> Context | None:
        """The context inside `answer`'s branch; None where no path can take it."""
        paths = tuple(filter(None, (_taking(path, block, answer) for path in self.paths)))
        return self.along(paths) if paths else None


class Walked(NamedTuple):
    """The steps of a body and how each of its ways goes on."""

    steps: Steps
    then: Then

    @property
    def onward(self) -> tuple[Spread, ...]:
        """The draws of those that run on behind the body; none when it always leaves."""
        return _onward(self.then)

    @property
    def left(self) -> set[str]:
        """The ways out of it, `""` for running on."""
        return {kind for found in self.then.values() for exits in found for kind, _ in exits}


def _onward(then: Then) -> tuple[Spread, ...]:
    found: dict[Spread, None] = {}
    for alternatives in then.values():
        for exits in alternatives:
            # sorted by kind, so running on comes first
            kind, spread = exits[0]
            if not kind:
                found[draw.normal(spread)] = None
    return tuple(found)


class Part(NamedTuple):
    """One branch of a pick and what of each arriving draw takes it."""

    arm: ir.Arm
    weight: int
    body: list[ir.Node]
    """What the game runs for the arm (`Bodies.arm_bodies`)."""
    parts: tuple[Spread, ...]

    @property
    def inside(self) -> tuple[Spread, ...]:
        """The draws the branch is walked with; a fresh one where none takes it."""
        found = (draw.normal(part) for part in self.parts if draw.reaches(part))
        return tuple(dict.fromkeys(found)) or (draw.FRESH,)


def is_pick(node: ir.Located) -> bool:
    return isinstance(node, ir.Block) and node.opcode.shape is Shape.RANDOM


def is_leaving(node: ir.Node) -> bool:
    return isinstance(node, ir.Insn) and node.opcode.flow in (Flow.END, Flow.GOTO)


def end_kind(node: ir.Node) -> str:
    return END_KINDS[int(node.args["kind"])]  # type: ignore[arg-type]


def asked(block: ir.Block) -> tuple[object, ...]:
    """What a test asks: two that ask the same are answered the same until something is done."""
    lone = block.opcode.shape is Shape.IF_ELSE  # with an else or without
    arms = () if lone else tuple(tuple(arm.args.items()) for arm in block.arms)
    return block.opcode.name, tuple(block.args.items()), arms


def _between(block: ir.Block, arm: int) -> tuple[float, float]:
    """The cases that the value lies between on the way `arm` of a switch of `LIMITS`."""
    case = block.arms[arm].args.get("case") if arm < len(block.arms) else None
    before = block.arms if case is None else block.arms[:arm]
    passed = [one.args.get("case") for one in before]
    low = max((one for one in passed if isinstance(one, int)), default=0)
    return low, case if isinstance(case, int) else inf


def _taking(path: Path, block: ir.Block, answer: Answer) -> Path | None:
    """The path with one more answer; None when what it answered already rules that out."""
    known, question, name = dict(path.facts), asked(block), block.opcode.name
    if known.setdefault(question, answer.arm) != answer.arm:
        return None
    if name in LIMITS:
        low, high = _between(block, answer.arm)
        was = known.get(name)
        if isinstance(was, tuple):
            low, high = max(low, was[0]), min(high, was[1])
        if low >= high:
            return None
        known[name] = low, high
    return path._replace(answers=(*path.answers, answer), facts=frozenset(known.items()))


def _merged(paths: Sequence[Path]) -> tuple[Path, ...]:
    """One path per set of draws, with what all of them answered."""
    found: dict[frozenset[Spread], Path] = {}
    for path in paths:
        key = frozenset(path.draws)
        other = found.get(key)
        if other is not None:
            answers = tuple(answer for answer in other.answers if answer in path.answers)
            path = Path(answers, other.facts & path.facts, path.draws)
        found[key] = path
    return tuple(found.values())


def acts(nodes: Sequence[ir.Node]) -> bool:
    """Whether something under `nodes` can change an answer: a move, a call, a state change."""
    return any(
        isinstance(node, ir.Insn) and not is_leaving(node) and node.opcode.name not in QUIET
        for node in ir.walk(nodes)
    )


def _leaving(kind: str, draws: Iterable[Spread]) -> Then:
    return {found: frozenset({((kind, found),)}) for found in draws}


def _scaled(exits: Exits, reaching: Spread) -> Exits:
    return tuple((kind, draw.scaled(spread, reaching)) for kind, spread in exits)


class Bodies(ABC):
    """The bodies of a program's routines, walked for the draws that arrive in them."""

    def __init__(self, program: ir.Program, header: ir.Header) -> None:
        self.program = program
        self.header = header
        self.tables = program.tables()
        self.routines = {routine.name: routine for routine in program.routines()}
        self.foreign: set[tuple[str, int]] = set()
        self.visited: set[str] = set()
        self._deep: dict[str, bool] = {}
        self._read = 0
        self._walked: dict[tuple[object, ...], Walked] = {}

    @abstractmethod
    def dead(
        self, stack: tuple[str, ...], context: Context, nodes: Sequence[ir.Node], why: str
    ) -> None:
        """Keep what stands behind something that never runs on."""

    @abstractmethod
    def aside(
        self,
        stack: tuple[str, ...],
        context: Context,
        block: ir.Block,
        answer: Answer,
        body: Sequence[ir.Node],
    ) -> None:
        """Keep a branch that another species takes."""

    # what a node leads to

    def target(self, node: ir.Node) -> str | None:
        """The one routine a node leads to."""
        found = [self.program.entry(self.header, ref, self.tables) for ref in ir.refs(node)]
        return found[0] if len(found) == 1 and found[0] in self.routines else None

    def callee(self, node: ir.Node) -> str | None:
        """The routine a call calls."""
        if isinstance(node, ir.Insn) and node.opcode.name in CALLS:
            return self.target(node)
        return None

    def deep(self, name: str) -> bool:
        """Whether a routine picks, itself or in what it calls."""
        if name not in self._deep:
            self._deep[name] = False
            self._deep[name] = self.has(self.routines[name].body)
        return self._deep[name]

    def has(self, nodes: Sequence[ir.Node]) -> bool:
        """Whether these nodes pick, themselves or in what they call."""
        for node in ir.walk(nodes):
            if isinstance(node, ir.Arm):
                continue
            if is_pick(node) or ((called := self.callee(node)) is not None and self.deep(called)):
                return True
        return False

    def branches(self, block: ir.Block) -> list[tuple[Answer, list[ir.Node]]]:
        """Each way through a test with its body; the else or default it lacks has none."""
        name, shape = block.opcode.name, block.opcode.shape
        opener = tuple(block.args.items())
        if shape is Shape.IF_ELSE:
            other = block.arms[0].body if block.arms else []
            return [
                (Answer(name, -1, opener, node=block.id), block.head),
                (Answer(name, 0, opener, node=block.id), other),
            ]
        count = (("arms", len(block.arms)),)
        past: int | None = None
        out = []
        for index, arm in enumerate(block.arms):
            args = opener + tuple(arm.args.items()) + count
            out.append((Answer(name, index, args, node=block.id, past=past), arm.body))
            if isinstance(case := arm.args.get("case"), int):
                past = max(case, past or 0)
        if shape is Shape.SWITCH and not any(arm.sub == 2 for arm in block.arms):
            none = Answer(name, len(block.arms), opener + count, node=block.id, past=past)
            out.append((none, []))
        if name == "switch_species":
            mine = self.own_arm(block)
            self.foreign |= {(block.id, answer.arm) for answer, _ in out if answer.arm != mine}
        return out

    def own_arm(self, block: ir.Block) -> int:
        """The arm of a species switch that the program's row takes."""
        for index, arm in enumerate(block.arms):
            if arm.args.get("case") == self.program.row:
                return index
        defaults = (index for index, arm in enumerate(block.arms) if arm.sub == 2)
        return next(defaults, len(block.arms))

    def weights(self, pick: ir.Block) -> list[int]:
        """A pick's weights as written."""
        found = draw.weights(pick)
        if found is None:
            raise ValueError(f"the pick {pick.id} has a weight that is no number")
        return found

    def arm_bodies(self, pick: ir.Block) -> tuple[list[list[ir.Node]], bool]:
        """What the game runs for each arm, and whether that is known. Its scan for the end of a
        pick takes the end of a `random_shifted` inside for it: what follows that one in the last
        arm is run after every arm. Anywhere else the scan is not followed."""
        bodies = [arm.body for arm in pick.arms]
        inner = [
            node
            for arm in pick.arms
            for node in ir.walk(arm.body)
            if isinstance(node, ir.Block) and node.opcode.name == "random_shifted"
        ]
        if not inner:
            return bodies, True
        last = bodies[-1]
        if len(inner) > 1 or inner[0] not in last:
            return bodies, False
        tail = last[last.index(inner[0]) + 1 :]
        return [*(body + tail for body in bodies[:-1]), last], True

    def follow(
        self, nodes: Sequence[ir.Node], stack: tuple[str, ...], context: Context
    ) -> tuple[Path, ...]:
        """The paths that run on behind `nodes`; a test splits them where its branches leave
        other draws."""
        paths = context.paths
        for node in nodes:
            out: list[Path] = []
            for path in paths:
                here = context.along((path,))
                split = isinstance(node, ir.Block) and not is_pick(node)
                if split and node.opcode.shape is not Shape.REPEAT:
                    assert isinstance(node, ir.Block)
                    for answer, body in self.branches(node):
                        if inside := here.knowing(node, answer):
                            out += self.follow(body, stack, inside)
                else:
                    facts = frozenset() if acts([node]) else path.facts
                    walked = self.steps([node], stack, here)
                    if walked.onward:
                        out.append(Path(path.answers, facts, walked.onward))
            paths = _merged(out)
            if not paths:
                break
        return paths

    # combos

    def steps(
        self,
        nodes: Sequence[ir.Node],
        stack: tuple[str, ...],
        context: Context,
        draws: Sequence[Spread] = (),
    ) -> Walked:
        """What a body does for each of `draws` (else the context's), calls followed, up to what
        leaves it; the rest is dead."""
        arriving = tuple(draws) or context.draws
        # nested picks and repeats ask for the same walk over and over
        key = (tuple(map(id, nodes)), stack, context, arriving)
        if (walked := self._walked.get(key)) is None:
            walked = self._walked[key] = self._walk(nodes, stack, context, arriving)
        return walked

    def _walk(
        self,
        nodes: Sequence[ir.Node],
        stack: tuple[str, ...],
        context: Context,
        arriving: tuple[Spread, ...],
    ) -> Walked:
        now: Then = {found: frozenset({(("", found),)}) for found in arriving}
        out: list[Step] = []
        running = _onward(now)
        for position, node in enumerate(nodes):
            self._read += len(running)
            if self._read > _NODES:
                raise ValueError(f"the script takes too long to read, at {node.id}")
            step, then, why = self._step(node, stack, context, running)
            out += step
            now = self._after(now, then)
            running = _onward(now)
            if not running:
                if rest := nodes[position + 1 :]:
                    self.dead(stack, context.bringing((draw.FRESH,)), rest, why)
                break
        return Walked(tuple(out), now)

    def _after(self, now: Then, then: Then) -> Then:
        """`now` with what a node makes of those that run on."""
        out: dict[Spread, frozenset[Exits]] = {}
        for arrived, alternatives in now.items():
            # the common case: all run on, so what comes of their draw is the whole answer
            if len(alternatives) == 1:
                ((kind, running), *others) = next(iter(alternatives))
                if not kind and not others and draw.whole(running):
                    out[arrived] = then[running]
                    continue
            found: set[Exits] = set()
            for exits in alternatives:
                held = dict(exits)
                if "" not in held:
                    found.add(exits)
                    continue
                running = held.pop("")
                for more in then[draw.normal(running)]:
                    found.add(draw.join(tuple(held.items()), _scaled(more, running)))
            out[arrived] = self._few(found)
        return out

    def _few(self, alternatives: set[Exits]) -> frozenset[Exits]:
        # nothing reads the draw of what leaves for good, which would only tell alike ways apart
        onward = ("", *CALLS.values())
        if any(kind not in onward for exits in alternatives for kind, _ in exits):
            alternatives = {
                tuple((kind, spread if kind in onward else draw.FRESH) for kind, spread in exits)
                for exits in alternatives
            }
        return draw.basis(alternatives)

    def _step(
        self,
        node: ir.Node,
        stack: tuple[str, ...],
        context: Context,
        draws: tuple[Spread, ...],
    ) -> tuple[list[Step], Then, str]:
        """A node's steps, what it makes of each draw, and why nothing runs behind it if so."""
        if isinstance(node, ir.Block):
            step, then = self.block_step(node, stack, context, draws)
            return [step], then, BEHIND_END
        if is_leaving(node):
            if node.opcode.flow is Flow.END:
                kind = end_kind(node)
                return [End(kind, node=node.id)], _leaving(kind, draws), BEHIND_END
            jump = Jump(self.target(node) or "", node=node.id)
            return [jump], _leaving("goto", draws), BEHIND_END
        name = node.opcode.name
        if name == "enter":
            main, sub = int(node.args["main"]), int(node.args["sub"])  # type: ignore[arg-type]
            then = {found: frozenset({(("", draw.renew(found)),)}) for found in draws}
            return [Move(main, sub, node=node.id)], then, BEHIND_END
        if name in CALLS:
            called = self.callee(node)
            if called is None:
                # a slot with no script ends the interpreter's run
                return [Jump("", node=node.id)], _leaving("goto", draws), BEHIND_END
            if called not in stack:
                return self._call(node, called, stack, context, draws)
        step = StateChange(name, tuple(node.args.items()), node=node.id)
        after = draw.step if name in _STEPS_DRAW else lambda found: found
        then = {found: frozenset({(("", after(found)),)}) for found in draws}
        return [step], then, BEHIND_END

    def _call(
        self,
        node: ir.Insn,
        called: str,
        stack: tuple[str, ...],
        context: Context,
        draws: tuple[Spread, ...],
    ) -> tuple[list[Step], Then, str]:
        name = node.opcode.name
        self.visited.add(called)
        saves, frame = context.frame.call(name)
        lost = context.frame.lost(name)
        blind = not (saves or lost)
        inner = self.steps(
            self.routines[called].body, (*stack, called), context._replace(frame=frame), draws
        )
        kind = CALLS[name]

        def returned(exits: Exits) -> Exits:
            back = tuple(("", spread) for found, spread in exits if found in ("", kind))
            other = tuple((found, spread) for found, spread in exits if found not in ("", kind))
            if lost:
                back = tuple((kind, spread) for _, spread in back)
            elif blind:
                back = tuple((found, draw.doubted(spread)) for found, spread in back)
            return draw.join(other, *[(one,) for one in back])

        then = {
            found: frozenset(map(returned, alternatives))
            for found, alternatives in inner.then.items()
        }
        out: list[Step] = [Call(called, inner.steps, saves or lost, kind, node=node.id)]
        if lost:
            out.append(End(kind))
        return out, then, BEHIND_CALL

    def block_step(
        self,
        block: ir.Block,
        stack: tuple[str, ...],
        context: Context,
        draws: tuple[Spread, ...],
    ) -> tuple[Step, Then]:
        """A block's step and what it makes of each draw."""
        if block.opcode.shape is Shape.REPEAT:
            now, inside = self._rounds(block, stack, context, draws)
            looped = self.steps(block.head, stack, context, inside)
            count = int(block.args["count"])  # type: ignore[arg-type]
            return Loop(count, looped.steps, node=block.id), now
        if is_pick(block):
            return self._picked(block, stack, context, draws)
        branches = self.branches(block)
        if block.opcode.name == "switch_species":
            mine = self.own_arm(block)
            for answer, body in branches:
                if answer.arm != mine:
                    self.aside(stack, context.bringing(draws), block, answer, body)
            branches = [(answer, body) for answer, body in branches if answer.arm == mine]
        walks = [(answer, self.steps(body, stack, context, draws)) for answer, body in branches]
        then = {
            found: self._few(set().union(*[walked.then[found] for _, walked in walks]))
            for found in draws
        }
        return Test(tuple((answer, walked.steps) for answer, walked in walks), node=block.id), then

    def _rounds(
        self,
        block: ir.Block,
        stack: tuple[str, ...],
        context: Context,
        draws: Sequence[Spread],
    ) -> tuple[Then, tuple[Spread, ...]]:
        """What a repeat makes of each draw, and every draw that arrives at its body in any of
        its rounds."""
        now: Then = {found: frozenset({(("", found),)}) for found in draws}
        inside: dict[Spread, None] = {}
        for _ in range(int(block.args["count"])):  # type: ignore[arg-type]
            running = _onward(now)
            if not running:
                break
            inside |= dict.fromkeys(running)
            now = self._after(now, self.steps(block.head, stack, context, running).then)
        return now, tuple(inside)

    def loop_draws(
        self, block: ir.Block, stack: tuple[str, ...], context: Context
    ) -> tuple[Spread, ...]:
        """The draws that arrive at a loop's body over all its rounds."""
        return self._rounds(block, stack, context, context.draws)[1]

    def parts(self, pick: ir.Block, draws: Sequence[Spread]) -> tuple[list[Part], bool]:
        """The branches of a pick for these draws, and whether their chances are certain."""
        weights = tuple(self.weights(pick))
        shifted = pick.opcode.name == "random_shifted"
        shift = int(pick.args["shift"]) if shifted else 0  # type: ignore[arg-type]
        split = [draw.split(weights, found, shift) for found in draws]
        bodies, known = self.arm_bodies(pick)
        parts = [
            Part(arm, weight, body, tuple(found[index] for found in split))
            for index, (arm, weight, body) in enumerate(
                zip(pick.arms, weights, bodies, strict=True)
            )
        ]
        # under the fifth bit a shifted draw still reads part of the plain one
        clash = any(draw.clashes(found, shift) for found in draws)
        return parts, known and not clash and not 0 < shift < 5

    def _picked(
        self,
        block: ir.Block,
        stack: tuple[str, ...],
        context: Context,
        draws: tuple[Spread, ...],
    ) -> tuple[Step, Then]:
        parts, certain = self.parts(block, draws)
        walks = [self.steps(part.body, stack, context, part.inside) for part in parts]
        shares = [draw.share(part.parts, draws) for part in parts]
        certain = certain and all(agreed for _, agreed in shares)
        then: dict[Spread, frozenset[Exits]] = {}
        for index, arrived in enumerate(draws):
            found: set[Exits] = {()}
            for part, walked in zip(parts, walks, strict=True):
                if draw.reaches(taken := part.parts[index]):
                    more = walked.then[draw.normal(taken)]
                    joined = {
                        draw.join(one, _scaled(exits, taken)) for one in found for exits in more
                    }
                    found = set(self._few(joined))
            then[arrived] = frozenset(found)
        arms = tuple(
            (Weight(part.weight, share, certain, node=part.arm.id), walked.steps)
            for part, walked, (share, _) in zip(parts, walks, shares, strict=True)
        )
        return Pick(arms, node=block.id), then
