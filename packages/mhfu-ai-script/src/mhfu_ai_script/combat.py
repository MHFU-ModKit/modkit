# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A monster's fight as combat sheets (`combat_model`), computed from a program.

    combat.read(program)                  # for the program's first header

A sheet is a block that branches on where the hunter is, with a pick in its columns (a pick
outside such a block is a sheet of one column). What stands outside a sheet and picks nothing is a
special case. Calls are followed as the game runs them: one that saves no return
(`budget.call_saves`) comes back to an outer caller, and what stands behind it is dead."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import NamedTuple

from mhfu_ai_script import draw, ir
from mhfu_ai_script.combat_model import (
    QUIET,
    Answer,
    Cell,
    Column,
    Combat,
    Combo,
    Row,
    Sheet,
    Special,
    Steps,
    Way,
    Weight,
)
from mhfu_ai_script.combat_steps import (
    BEHIND_CALL,
    BEHIND_END,
    CALLS,
    Bodies,
    Context,
    Frame,
    Path,
    Walked,
    end_kind,
    is_leaving,
    is_pick,
)
from mhfu_ai_script.draw import Spread
from mhfu_ai_script.opcodes import Flow, Shape, slot

__all__ = ["BEHIND_CALL", "BEHIND_END", "CALLS", "PASSED", "read"]

WHERE = frozenset(
    {
        "switch_range",
        "switch_dist",
        "if_dist_flat",
        "if_dist_3d",
        "if_hunter_zone",
        "if_target_in_arc",
        "if_off_facing",
        "switch_yaw",
    }
)
"""The tests that ask where the hunter is: they make a sheet's columns."""
PASSED = ("end", "quiet", "call", "impossible")
"""Why a node may be in no sheet and no special case: an `end`, a `QUIET` instruction outside a
combo, a call that leads into sheets, a branch that cannot be taken where it stands."""


def read(program: ir.Program, header: ir.Header | None = None) -> Combat:
    """The combat sheets of `program` as `header` (by default the first) runs it."""
    headers = program.headers()
    if header is None:
        if not headers:
            raise ValueError("the program has no header")
        header = headers[0]
    return _Reader(program, header).read()


def _after(
    walked: Walked, follow: tuple[str, ...], ends: Mapping[str, tuple[str, ...]]
) -> dict[str, tuple[str, ...]]:
    """What runs next, for the ways the body can be left."""
    left = walked.left
    found = {"": follow} if "" in left else {}
    found |= {kind: ids for kind, ids in ends.items() if kind in left}
    return {kind: ids for kind, ids in found.items() if ids}


def _exit(walked: Walked, tail: str = "") -> str:
    """How a combo leaves its routine by itself: `""` when it can run on, then into `tail`."""
    left = walked.left
    return tail if "" in left else "/".join(sorted(left))


_Arm = tuple[Steps, Weight, str]
"""A column's arm: what it does, its weight and how it leaves."""


class _Sheet(NamedTuple):
    columns: list[Column]
    bodies: list[tuple[int, list[ir.Node], Context]]
    """The columns whose body has its own sheets, with it."""
    rows: list[Row]


@dataclass
class _Ways:
    """The ways into one sheet or special case, each with the draws that arrive by it."""

    ways: list[Way] = field(default_factory=list)
    draws: list[dict[Spread, None]] = field(default_factory=list)

    def add(self, way: Way, draws: Sequence[Spread]) -> bool:
        """Add a way or widen the one that is there; whether anything is new."""
        for index, other in enumerate(self.ways):
            if _same(way, other):
                if self.draws[index].keys() >= set(draws) and (way.certain or not other.certain):
                    return False
                self.draws[index] |= dict.fromkeys(draws)
                self.ways[index] = replace(other, certain=other.certain and way.certain)
                return True
        self.ways.append(way)
        self.draws.append(dict.fromkeys(draws))
        return True

    def arrive(self, context: Context, after: Mapping[str, tuple[str, ...]]) -> bool:
        """Add the way of each path of `context`; whether anything is new."""
        ways = [
            (Way(context.start, path.answers, after, certain=context.certain), path.draws)
            for path in context.paths
        ]
        return any([self.add(way, draws) for way, draws in ways])

    def common(self, among: Sequence[int]) -> tuple[Spread, ...]:
        """The draws of the ways `among` if they all agree, else a fresh one where some way
        brings it, else the first way's."""
        found = [self.draws[index] for index in among]
        if not found:
            return (draw.FRESH,)
        fresh = {draw.FRESH: None}
        if any(draws.keys() != found[0].keys() for draws in found) and fresh in found:
            return (draw.FRESH,)
        return tuple(found[0])


@dataclass
class _Found:
    """A sheet being read."""

    block: ir.Block
    stack: tuple[str, ...]
    context: Context
    reached: _Ways = field(default_factory=_Ways)
    below: dict[int, dict[str, None]] = field(default_factory=dict)


@dataclass
class _Case:
    """A special case being read."""

    kind: str
    stack: tuple[str, ...]
    context: Context
    nodes: Sequence[ir.Node]
    why: str = ""
    reached: _Ways = field(default_factory=_Ways)


def _same(way: Way, other: Way) -> bool:
    """Whether two ways are one, by the tests they ask as well as what they answer."""
    nodes = [answer.node for answer in way.answers]
    return way == other and nodes == [answer.node for answer in other.answers]


class _Reader(Bodies):
    def __init__(self, program: ir.Program, header: ir.Header) -> None:
        super().__init__(program, header)
        self.sheets: dict[str, _Found] = {}
        self.cases: dict[str, _Case] = {}
        self.passed: dict[str, dict[str, None]] = {reason: {} for reason in PASSED}

    def read(self) -> Combat:
        for first_pass in (True, False):
            for number, table in enumerate(self.header.fields):
                name = slot(number).name
                if not isinstance(table, str) or slot(number).kind == "data":
                    continue
                if first_pass and (name in ("call", "ret") or name.startswith("deep")):
                    continue
                for routine in dict.fromkeys(self.tables[table].slots):
                    if not isinstance(routine, str) or routine not in self.routines:
                        continue
                    if first_pass or routine not in self.visited:
                        self.visited.add(routine)
                        body = self.routines[routine].body
                        context = Context(routine, frame=self.entry_frame(name, first_pass))
                        self.visit(routine, body, context, (routine,), (), {})
        return self.result()

    def entry_frame(self, list_name: str, started: bool) -> Frame:
        """The frame of a routine the game starts, else of one only a call reaches."""
        if started:
            return Frame()
        if list_name == "call":
            return Frame(1, frozenset({0}))
        return Frame(2, frozenset({0, 1})) if list_name.startswith("deep") else Frame()

    def result(self) -> Combat:
        sheets: list[Sheet] = []
        specials: list[Special] = []
        others: list[Sheet | Special] = []
        for block, found in list(self.sheets.items()):
            made = self.made(block, found)
            own, foreign = self.split(made.ways)
            if own:
                sheets.append(replace(made, ways=own))
            if foreign:
                others.append(replace(made, ways=foreign))
        for first, case in list(self.cases.items()):
            context = case.context.bringing(case.reached.common(self.own(case.reached.ways)))
            steps = self.steps(case.nodes, case.stack, context).steps
            special = Special(case.stack[-1], (), case.kind, steps, case.why, id=first)
            own, foreign = self.split(case.reached.ways)
            if own:
                specials.append(replace(special, ways=own))
            if foreign:
                others.append(replace(special, ways=foreign))
        reach = self.program.reach()
        unreached = {
            routine.name: tuple(node.id for node in ir.walk(routine.body))
            for routine in self.routines.values()
            if self.header.name not in reach[routine.name]
        }
        return Combat(
            self.program.row,
            self.header.name,
            tuple(sheets),
            tuple(specials),
            tuple(others),
            unreached,
            {reason: tuple(nodes) for reason, nodes in self.passed.items()},
        )

    def made(self, block: str, found: _Found) -> Sheet:
        """The sheet with the numbers of the draw its ways share, and each way's own where they
        are others."""
        base = found.reached.common(self.own(found.reached.ways))

        def at(draws: Sequence[Spread]) -> _Sheet:
            return self.found(found.block, found.stack, found.context.bringing(draws))

        sheet = at(base)
        said = [(row.combo.steps, row.cells) for row in sheet.rows]
        ways = []
        for way, draws in zip(found.reached.ways, found.reached.draws, strict=True):
            if set(draws) != set(base):
                rows = at(tuple(draws)).rows
                if [(row.combo.steps, row.cells) for row in rows] != said:
                    way = replace(way, rows=tuple(rows))
            ways.append(way)
        columns = tuple(
            replace(column, below=tuple(found.below.get(index, ())))
            for index, column in enumerate(sheet.columns)
        )
        return Sheet(found.stack[-1], tuple(ways), columns, tuple(sheet.rows), id=block)

    def foreign_way(self, way: Way) -> bool:
        """Whether another species alone takes the way."""
        return any((answer.node, answer.arm) in self.foreign for answer in way.answers)

    def own(self, ways: Sequence[Way]) -> list[int]:
        """Where this species' ways stand among `ways`; all of them when it has none."""
        found = [index for index, way in enumerate(ways) if not self.foreign_way(way)]
        return found or list(range(len(ways)))

    def split(self, ways: Sequence[Way]) -> tuple[tuple[Way, ...], tuple[Way, ...]]:
        """This species' ways and the others'."""
        own = tuple(way for way in ways if not self.foreign_way(way))
        return own, tuple(way for way in ways if self.foreign_way(way))

    def aside(
        self,
        stack: tuple[str, ...],
        context: Context,
        block: ir.Block,
        answer: Answer,
        body: Sequence[ir.Node],
    ) -> None:
        if _significant(body) and (inside := context.knowing(block, answer)):
            self.case("steps", stack, inside, body, {})

    def pass_over(self, node: ir.Node) -> None:
        """Note a node that shapes nothing; ValueError for one that does."""
        if isinstance(node, ir.Insn) and node.opcode.flow is Flow.END:
            reason = "end"
        elif isinstance(node, ir.Insn) and node.opcode.name in QUIET:
            reason = "quiet"
        elif isinstance(node, ir.Insn) and node.opcode.name in CALLS:
            reason = "call"
        else:
            raise ValueError(f"{node.opcode.name} {node.id} would be dropped")
        self.passed[reason][node.id] = None

    def drop(self, nodes: Sequence[ir.Node]) -> None:
        """Note a branch that cannot be taken where it stands."""
        self.passed["impossible"] |= {node.id: None for node in ir.walk(nodes)}

    def columned(self, block: ir.Block) -> bool:
        """Whether some column of a test of where the hunter is has a pick of its own."""
        for _, body in self.branches(block):
            rest = _significant(body)
            if len(rest) != 1 or not isinstance(rest[0], ir.Block):
                continue
            if is_pick(rest[0]) or (rest[0].opcode.name in WHERE and self.columned(rest[0])):
                return True
        return False

    # sheets

    def choices(
        self,
        pick: ir.Block,
        stack: tuple[str, ...],
        context: Context,
        tail: str,
        draws: Sequence[Spread],
        wholes: Sequence[Spread],
        within: tuple[str, ...] = (),
    ) -> Iterator[_Arm]:
        """A pick's arms for `draws`, each a part of one of `wholes`. An arm that is only a
        random reads this draw, so that one's arms take its place."""
        parts, certain = self.parts(pick, draws)
        for part in parts:
            inner = part.body[0] if len(part.body) == 1 else None
            flat = pick.opcode.name == "random" and isinstance(inner, ir.Block)
            reached = any(map(draw.reaches, part.parts))
            if flat and reached and inner.opcode.name == "random":  # type: ignore[union-attr]
                assert isinstance(inner, ir.Block)
                outer = (*within, part.arm.id)
                yield from self.choices(inner, stack, context, tail, part.parts, wholes, outer)
                continue
            walked = self.steps(part.body, stack, context, part.inside)
            share, agreed = draw.share(part.parts, wholes)
            made = Weight(part.weight, share, certain and agreed, node=part.arm.id, within=within)
            yield walked.steps, made, _exit(walked, tail)

    def columns(
        self,
        body: list[ir.Node],
        where: tuple[Answer, ...],
        stack: tuple[str, ...],
        context: Context,
    ) -> Iterator[tuple[Column, list[_Arm], list[ir.Node], Context]]:
        """The leaf columns of a body: with its arms, or with the body when it has sheets of its
        own."""
        cut = next((at for at, node in enumerate(body) if is_leaving(node)), len(body))
        head = body[: cut + 1]
        rest = _significant(head)
        single = rest[0] if len(rest) == 1 and isinstance(rest[0], ir.Block) else None
        nested = single is not None and single.opcode.name in WHERE and self.has(rest)
        if single is not None and (is_pick(single) or nested):
            for node in head:
                if node is not single:
                    self.pass_over(node)
            if body[cut + 1 :]:
                self.dead(stack, context, body[cut + 1 :], BEHIND_END)
            before = head[: head.index(single)]
            inside = context.along(self.follow(before, stack, context))
            if is_pick(single):
                ends = (end_kind(node) for node in head[cut:] if node.opcode.name == "end")
                draws = inside.draws
                arms = list(self.choices(single, stack, inside, next(ends, ""), draws, draws))
                yield Column(where, single.id), arms, [], inside
            else:
                for answer, inner in self.branches(single):
                    if known := inside.knowing(single, answer):
                        yield from self.columns(inner, (*where, answer), stack, known)
                    else:
                        self.drop(inner)
        elif self.has(rest):
            yield Column(where, elsewhere=True), [], body, context
        else:
            walked = self.steps(body, stack, context)
            whole = Weight(draw.DRAW, Fraction(1))
            yield Column(where), [(walked.steps, whole, _exit(walked))], [], context

    def found(self, block: ir.Block, stack: tuple[str, ...], context: Context) -> _Sheet:
        columns: list[Column] = []
        bodies: list[tuple[int, list[ir.Node], Context]] = []
        combos: dict[tuple[object, ...], Combo] = {}
        cells: dict[tuple[object, ...], dict[int, list[tuple[Weight, str]]]] = {}
        leaves = self.columns([block], (), stack, context)
        for index, (column, arms, body, inside) in enumerate(leaves):
            columns.append(column)
            if column.elsewhere:
                bodies.append((index, body, inside))
            for steps, weight, left in arms:
                combo = Combo(steps)
                key = combo.row_key(left)
                combos.setdefault(key, combo)
                cells.setdefault(key, {}).setdefault(index, []).append((weight, left))
        rows = []
        for key, combo in combos.items():
            made = {
                index: Cell(tuple(weight for weight, _ in arms), tuple(left for _, left in arms))
                for index, arms in cells[key].items()
            }
            index, cell = next(iter(made.items()))
            first = cell.weights[0].node or f"column{index}"
            rows.append(Row(combo, made, id=f"{block.id}:{first}"))
        return _Sheet(columns, bodies, rows)

    # the walk

    def sweep(
        self, nodes: Sequence[ir.Node], context: Context, stack: tuple[str, ...]
    ) -> list[tuple[ir.Node, Context, bool]]:
        """The nodes of a body that run, with what is known at each and whether it runs on."""
        out = []
        for node in nodes:
            paths = self.follow([node], stack, context)
            out.append((node, context, bool(paths)))
            if not paths:
                break
            context = context.along(paths)
        return out

    def visit(
        self,
        routine: str,
        nodes: list[ir.Node],
        context: Context,
        stack: tuple[str, ...],
        follow: tuple[str, ...],
        ends: Mapping[str, tuple[str, ...]],
    ) -> tuple[str, ...]:
        """Read a body back to front, so that each sheet knows what runs after it; the ids of
        what runs first."""
        swept = self.sweep(nodes, context, stack)
        if rest := nodes[len(swept) :]:
            left = swept[-1][0]
            why = BEHIND_CALL if left.opcode.name in CALLS else BEHIND_END
            self.dead(stack, swept[-1][1].bringing((draw.FRESH,)), rest, why)
        run: list[tuple[ir.Node, Context]] = []

        def flush() -> None:
            nonlocal follow
            if run:
                run.reverse()
                body = [node for node, _ in run]
                first = run[0][1]
                run.clear()
                after = _after(self.steps(body, stack, first), follow, ends)
                follow = (self.case("steps", stack, first, body, after),)

        for node, here, runs_on in reversed(swept):
            if isinstance(node, ir.Insn):
                if node.opcode.flow is Flow.END:
                    self.pass_over(node)
                    follow = ends.get(end_kind(node), ())
                    continue
                if node.opcode.name in QUIET and not run:
                    self.pass_over(node)
                    continue
            if not runs_on:
                follow = ()
            called = self.callee(node)
            if called is not None and called not in stack and self.deep(called):
                flush()
                self.pass_over(node)
                self.visited.add(called)
                name = node.opcode.name
                saves, frame = here.frame.call(name)
                lost = here.frame.lost(name)
                returns = ends if lost else {**ends, CALLS[name]: follow}
                certain = here.certain and (saves or lost)
                inside = here._replace(frame=frame, certain=certain)
                body = self.routines[called].body
                follow = self.visit(called, body, inside, (*stack, called), follow, returns)
                continue
            if not isinstance(node, ir.Block) or not self.has([node]):
                run.append((node, here))
                continue
            flush()
            if is_pick(node) or (node.opcode.name in WHERE and self.columned(node)):
                self.sheet(node, here, stack, follow, ends)
                follow = (node.id,)
                continue
            if node.opcode.shape is Shape.REPEAT:
                again = Answer("repeat", -1, tuple(node.args.items()), node=node.id)
                inside = here.along(
                    tuple(
                        Path(
                            (*path.answers, again),
                            path.facts,
                            self.loop_draws(node, stack, here.along((path,))),
                        )
                        for path in here.paths
                    )
                )
                follow = self.visit(routine, node.head, inside, stack, follow, ends)
                continue
            firsts: list[str] = []
            for answer, body in self.branches(node):
                if narrowed := here.knowing(node, answer):
                    firsts += self.visit(routine, body, narrowed, stack, follow, ends)
                else:
                    self.drop(body)
            follow = tuple(dict.fromkeys(firsts))
        flush()
        return follow

    def sheet(
        self,
        block: ir.Block,
        context: Context,
        stack: tuple[str, ...],
        follow: tuple[str, ...],
        ends: Mapping[str, tuple[str, ...]],
    ) -> None:
        found = self.sheets.get(block.id)
        if found is None:
            found = self.sheets[block.id] = _Found(block, stack, context)
        after = _after(self.steps([block], stack, context), follow, ends)
        if not found.reached.arrive(context, after):
            return
        sheet = self.found(block, stack, context)
        for index, body, inside in sheet.bodies:
            firsts = self.visit(stack[-1], body, inside, stack, follow, ends)
            found.below.setdefault(index, {}).update(dict.fromkeys(firsts))

    def case(
        self,
        kind: str,
        stack: tuple[str, ...],
        context: Context,
        nodes: Sequence[ir.Node],
        after: Mapping[str, tuple[str, ...]],
        why: str = "",
    ) -> str:
        first = nodes[0].id
        if first not in self.cases:
            self.cases[first] = _Case(kind, stack, context, nodes, why)
            self.steps(nodes, stack, context)
        self.cases[first].reached.arrive(context, after)
        return first

    def dead(
        self, stack: tuple[str, ...], context: Context, nodes: Sequence[ir.Node], why: str
    ) -> None:
        self.case("dead", stack, context, nodes, {}, why)


def _significant(body: Sequence[ir.Node]) -> list[ir.Node]:
    """A body without its ends and its quiet instructions."""
    return [
        node
        for node in body
        if not (
            isinstance(node, ir.Insn)
            and (node.opcode.flow is Flow.END or node.opcode.name in QUIET)
        )
    ]
