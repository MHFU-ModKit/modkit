# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Checks of a `Combat` against its program and its bytes, for tests.

`missing` finds nodes the model dropped, `wrong_passed` nodes it passed over that shape
something, `column_differences` rows that the bytes do not play as often, or not as, the sheet
says, `lost_ways` ways that do not get to their sheet and `wrong_after` what runs next
untold. The chances are exact (`machine.outcomes`); what a sheet marks as not certain is not
held to them."""

from __future__ import annotations

import itertools
import zlib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import fields, is_dataclass, replace
from fractions import Fraction
from typing import NamedTuple

from mhfu_ai_script import asm, combat, combat_model, ir, machine
from mhfu_ai_script.disasm import SENTINEL
from mhfu_ai_script.opcodes import FIRST_DEEP, Shape, slot

__all__ = [
    "Difference",
    "column_differences",
    "lost_ways",
    "missing",
    "wrong_after",
    "wrong_passed",
]

_RUNS = 50
"""Ways one column can run that are played against its rows."""
_SEEDS = range(-2, 4)
"""The answers tried for the tests a way leaves open: all first, all last, then drawn."""


def _sheets(model: combat_model.Combat) -> list[combat_model.Sheet]:
    """Each sheet once, with every way."""
    found = {sheet.id: sheet for sheet in model.sheets}
    for other in model.others:
        if isinstance(other, combat_model.Sheet):
            same = found.get(other.id)
            ways = other.ways if same is None else (*same.ways, *other.ways)
            found[other.id] = replace(other, ways=ways)
    return list(found.values())


def _specials(model: combat_model.Combat) -> list[combat_model.Special]:
    """Each special case once, with every way."""
    found = {case.id: case for case in model.specials}
    for other in model.others:
        if isinstance(other, combat_model.Special):
            same = found.get(other.id)
            ways = other.ways if same is None else (*same.ways, *other.ways)
            found[other.id] = replace(other, ways=ways)
    return list(found.values())


def _named(value: object) -> Iterable[str]:
    """Every id a model object holds."""
    if isinstance(value, str):
        return
    if is_dataclass(value) and not isinstance(value, type):
        for item in fields(value):
            held = getattr(value, item.name)
            if item.name in ("node", "id", "pick") and held.__class__ is str:
                yield held
            elif item.name == "within":
                yield from held
            else:
                yield from _named(held)
    elif isinstance(value, dict):
        for held in value.values():
            yield from _named(held)
    elif isinstance(value, tuple | list):
        for held in value:
            yield from _named(held)


def _under(
    index: ir.Index, program: ir.Program, header: ir.Header, nodes: list[ir.Node]
) -> set[str]:
    """The ids under `nodes` and in the routines they call."""
    tables = program.tables()
    routines = {routine.name: routine for routine in program.routines()}
    found: set[str] = set()
    todo = [nodes]
    seen: set[str] = set()
    while todo:
        for node in ir.walk(todo.pop()):
            found.add(node.id)
            if isinstance(node, ir.Insn) and node.opcode.name in combat.CALLS:
                for ref in ir.refs(node):
                    name = program.entry(header, ref, tables)
                    if name in routines and name not in seen:
                        seen.add(name)
                        todo.append(routines[name].body)
    return found


def _arm_body(block: ir.Block, arm: int) -> list[ir.Node]:
    if block.opcode.shape is Shape.IF_ELSE:
        return block.head if arm == -1 else block.arms[0].body if block.arms else []
    return block.arms[arm].body if arm < len(block.arms) else []


def missing(program: ir.Program, model: combat_model.Combat) -> list[str]:
    """The ids of `program` that `model` has nowhere. An arm that is merged into another's row
    is held by its `Weight.node`, so what it and its calls hold counts as there."""
    header = next(one for one in program.headers() if one.name == model.header)
    index = ir.Index(program)
    held = set(_named(model))
    held |= {
        node for nodes in [*model.passed.values(), *model.unreached.values()] for node in nodes
    }
    for sheet in _sheets(model):
        for row in sheet.rows:
            merged = [
                (column, weight) for column, cell in row.cells.items() for weight in cell.weights
            ]
            for column, weight in merged[1:]:
                if weight.node:
                    arm = index.node(weight.node)
                    assert isinstance(arm, ir.Arm)
                    held |= _under(index, program, header, arm.body)
                else:
                    last = sheet.columns[column].where[-1]
                    block = index.node(last.node)
                    assert isinstance(block, ir.Block)
                    held |= _under(index, program, header, _arm_body(block, last.arm))
            for _, weight in merged:
                for outer in weight.within:
                    arm = index.node(outer)
                    assert isinstance(arm, ir.Arm)
                    held.add(arm.body[0].id)
    # a test with a branch that cannot be taken is told by the test around it
    impossible = set(model.passed.get("impossible", ()))
    for node in program.nodes():
        if isinstance(node, ir.Block) and impossible:
            if any(one.id in impossible for one in ir.walk([node])):
                held.add(node.id)
        if isinstance(node, ir.Block) and node.id in held:
            held |= {arm.id for arm in node.arms}
    return [node.id for node in program.nodes() if node.id not in held]


def _asked_again(program: ir.Program) -> set[str]:
    """The ids under a test that asks what a test around it or before it asks."""
    tests = [
        node
        for node in program.nodes()
        if isinstance(node, ir.Block) and node.opcode.shape not in (Shape.RANDOM, Shape.REPEAT)
    ]
    times = Counter((block.opcode.name, *block.args.items()) for block in tests)
    return {
        node.id
        for block in tests
        if times[(block.opcode.name, *block.args.items())] > 1
        for node in ir.walk([block])
    }


def wrong_passed(program: ir.Program, model: combat_model.Combat) -> list[str]:
    """Passed nodes that are not what their reason says, and reasons outside the set."""
    index = ir.Index(program)
    fits: dict[str, Callable[[ir.Located], bool]] = {
        "end": lambda node: isinstance(node, ir.Insn) and node.opcode.name == "end",
        "quiet": lambda node: isinstance(node, ir.Insn) and node.opcode.name in combat_model.QUIET,
        "call": lambda node: isinstance(node, ir.Insn) and node.opcode.name in combat.CALLS,
        "impossible": lambda node: node.id in repeated,
    }
    repeated = _asked_again(program)
    return [
        f"{reason} {node}"
        for reason, nodes in model.passed.items()
        for node in nodes
        if reason not in fits or not fits[reason](index.node(node))
    ]


class Difference(NamedTuple):
    """A cell where the sheet and the machine's runs disagree."""

    sheet: str
    column: int
    what: str
    """`share`, `moves`, `ops`, `left` or `inner share`."""


class _Bytes:
    """A program laid out, to run."""

    def __init__(self, program: ir.Program, header: str) -> None:
        self.row = program.row
        self.image = asm.assemble(program)
        self.index = ir.Index(program)
        data = self.image.data
        self.read = lambda at: data[at] if 0 <= at < len(data) else SENTINEL
        self.at = {offset: node for node, (offset, _) in self.image.nodes.items()}
        found = next(one for one in program.headers() if one.name == header)
        self.lists = machine.entries(program, found, self.image)
        self.scans = machine.Scans()
        self._depths = {
            name: 2 if number >= FIRST_DEEP else 1
            for number, table in enumerate(found.fields)
            if isinstance(table, str) and (number >= FIRST_DEEP or slot(number).name == "call")
            for name in program.tables()[table].slots
            if isinstance(name, str)
        }

    def depth(self, routine: str) -> int:
        """The call depth a routine is run at."""
        return self._depths.get(routine, 0)

    def block(self, node: str) -> ir.Block:
        found = self.index.node(node)
        assert isinstance(found, ir.Block)
        return found

    def ways(self, node: str) -> list[int]:
        """The ways a test can go; for a species switch the row's alone."""
        block = self.block(node)
        if block.opcode.shape is Shape.IF_ELSE:
            return [-1, 0]
        arms = block.arms
        fits = block.opcode.shape is Shape.SWITCH and not any(arm.sub == 2 for arm in arms)
        if block.opcode.name == "switch_species":
            mine = [index for index, arm in enumerate(arms) if arm.args.get("case") == self.row]
            mine += [index for index, arm in enumerate(arms) if arm.sub == 2]
            return [mine[0] if mine else len(arms)]
        return list(range(len(arms) + fits))

    def policy(self, fixed: dict[str, int], seed: int) -> Callable[[str], int]:
        """Answers for every test: `fixed`, else by `seed`, and the same for tests that ask the
        same, so that an arm merged into another's row is answered as that one."""

        def answered(node: str) -> int:
            if node in fixed:
                return fixed[node]
            ways = self.ways(node)
            if seed < 0:
                return ways[seed + 1]
            block = self.block(node)
            asked = zlib.crc32(f"{seed}:{block.opcode.name}:{block.args}".encode())
            return ways[asked % len(ways)]

        return answered

    def arm(self, pc: int, way: int) -> str:
        """The id of the branch a pick took."""
        return self.block(self.at[pc]).arms[way].id


def _fixed(way: combat_model.Way) -> dict[str, int]:
    return {answer.node: answer.arm for answer in way.answers if answer.opcode != "repeat"}


def _policies(
    laid: _Bytes, way: combat_model.Way, others: Iterable[combat_model.Way]
) -> Iterator[Callable[[str], int]]:
    return (policy for _, policy in _seeded(laid, way, others, _SEEDS))


def _seeded(
    laid: _Bytes, way: combat_model.Way, others: Iterable[combat_model.Way], seeds: range
) -> Iterator[tuple[int, Callable[[str], int]]]:
    """Answers that take `way` and not one of `others` that answers more."""
    fixed = _fixed(way)
    fuller = [other for other in map(_fixed, others) if fixed.items() < other.items()]
    for seed in seeds:
        policy = laid.policy(fixed, seed)
        if not any(all(policy(node) == arm for node, arm in other.items()) for other in fuller):
            yield seed, policy


def _arrival(
    laid: _Bytes,
    way: combat_model.Way,
    policy: Callable[[str], int],
    goal: int,
    walls: frozenset[int] = frozenset(),
) -> list[machine.Counter]:
    """The draw as it gets from the way's start to `goal`, one per set of calls it gets by; not
    inside a call that returns to one of `walls`."""
    found: dict[tuple[int, ...], machine.Counter] = {}

    def visit(_: object, pc: int, returns: tuple[int, ...], counter: machine.Counter) -> None:
        if pc == goal and walls.isdisjoint(returns):
            machine.add(found.setdefault(returns, {}), counter)

    machine.travel(
        laid.read,
        laid.lists,
        laid.image.items[way.start][0],
        answer=lambda pc, _: policy(laid.at[pc]),
        visit=visit,
        scans=laid.scans,
    )
    return list(found.values())


class _Played(NamedTuple):
    moves: list[tuple[int, int]]
    ops: list[tuple[str, dict[str, object]]]
    inner: list[tuple[int, combat_model.Pick]]


def _play(
    steps: combat_model.Steps,
    laid: _Bytes,
    policy: Callable[[str], int],
    picks: Iterator[tuple[int, int]],
    out: _Played,
) -> str:
    """The table's own account of a combo, following the branches the bytes' picks took; how it
    left."""
    for step in steps:
        inner: combat_model.Steps | None = None
        match step:
            case combat_model.Move(main, sub):
                out.moves.append((main, sub))
            case combat_model.StateChange(opcode, args):
                if opcode not in combat_model.QUIET:
                    out.ops.append((opcode, dict(args)))
            case combat_model.Call(steps=body):
                left = _play(body, laid, policy, picks, out)
                call = laid.index.node(step.node)
                assert isinstance(call, ir.Insn)
                if left and left != combat.CALLS[call.opcode.name]:
                    return left
            case combat_model.Pick(arms):
                _, way = next(picks)
                out.inner.append((way, step))
                inner = arms[way][1]
            case combat_model.Test(arms):
                way = policy(step.node)
                inner = next(body for answer, body in arms if answer.arm == way)
            case combat_model.Loop(count, body):
                for _ in range(count):
                    if left := _play(body, laid, policy, picks, out):
                        return left
            case combat_model.End(kind):
                return kind
            case combat_model.Jump():
                return "goto"
        if inner is not None and (left := _play(inner, laid, policy, picks, out)):
            return left
    return ""


def _calls_around(model: combat_model.Combat, item: str) -> Iterator[str]:
    """The calls in combos that run `item`: what arrives by them is told in that combo."""
    todo = [step for sheet in _sheets(model) for row in sheet.rows for step in row.combo.steps]
    while todo:
        step = todo.pop()
        match step:
            case combat_model.Call(steps=inner):
                if item in combat_model.step_ids(inner):
                    yield step.node
                todo += inner
            case combat_model.Loop(steps=inner):
                todo += inner
            case combat_model.Pick(arms) | combat_model.Test(arms):
                todo += [one for _, inner in arms for one in inner]


def _taken_rows(
    laid: _Bytes,
    sheet: combat_model.Sheet,
    leaves: dict[str, tuple[int, str]],
    counter: machine.Counter,
    policy: Callable[[str], int],
) -> dict[int, Fraction]:
    """How often each row's arm is entered from the sheet's start."""
    starts = {sum(laid.image.nodes[arm]): index for arm, (index, _) in leaves.items()}
    taken: dict[int, Fraction] = {}

    def visit(_: object, pc: int, _calls: tuple[int, ...], here: machine.Counter) -> object:
        if pc not in starts:
            return None
        index = starts[pc]
        taken[index] = taken.get(index, Fraction(0)) + sum(here.values(), Fraction(0))
        return False

    machine.travel(
        laid.read,
        laid.lists,
        laid.image.nodes[sheet.id][0],
        answer=lambda pc, _: policy(laid.at[pc]),
        visit=visit,
        counter=counter,
        scans=laid.scans,
    )
    return taken


def _column(
    laid: _Bytes,
    sheet: combat_model.Sheet,
    rows: tuple[combat_model.Row, ...],
    number: int,
    counter: machine.Counter,
    policy: Callable[[str], int],
) -> set[str]:
    """What the bytes do otherwise in one column, entered with `counter`, than `rows` say."""
    column = sheet.columns[number]
    held = [row for row in rows if number in row.cells]
    weights = [weight for row in held for weight in row.cells[number].weights]
    marked = not all(weight.certain for weight in weights)
    leaves = {
        weight.node: (index, end)
        for index, row in enumerate(rows)
        if number in row.cells
        for weight, end in zip(row.cells[number].weights, row.cells[number].ends, strict=True)
    }
    fixed = {answer.node: answer.arm for answer in column.where}

    def inside(node: str) -> int:
        return fixed[node] if node in fixed else policy(node)

    wrong: set[str] = set()
    taken: dict[int, Fraction] = {}
    # one pick of the bytes is several of the table's, one per place it is called from
    inner: dict[int, tuple[combat_model.Pick, dict[int, Fraction]]] = {}
    runs = machine.outcomes(
        laid.read,
        laid.lists,
        laid.image.nodes[sheet.id][0],
        answer=lambda pc, _: inside(laid.at[pc]),
        counter=counter,
        stop=laid.image.closes[sheet.id] + 2,
        depth=laid.depth(sheet.routine),
        scans=laid.scans,
    )
    found = list(itertools.islice(runs, _RUNS + 1))
    complete = len(found) <= _RUNS
    for done, chance in found[:_RUNS]:
        # a call that is lost can go round for ever
        if done.left == "limit":
            continue
        picks = iter(done.picks)
        leaf = ""
        while leaf not in leaves and column.pick:
            leaf = laid.arm(*next(picks))
        index, end = leaves[leaf]
        taken[index] = taken.get(index, Fraction(0)) + chance
        played = _Played([], [], [])
        try:
            left = _play(rows[index].combo.steps, laid, inside, picks, played)
        except (StopIteration, IndexError):
            wrong.add("moves")
            continue
        if played.moves != done.moves:
            wrong.add("moves")
        if played.ops != done.ops:
            wrong.add("ops")
        # the arm's own tail shows only where the combo runs to its end
        if ("" if done.left == "stop" else done.left) != (left or end):
            wrong.add("left")
        for way, pick in played.inner:
            ways = inner.setdefault(id(pick), (pick, {}))[1]
            ways[way] = ways.get(way, Fraction(0)) + chance
    if not complete and column.pick:
        # too many ways to list; how often each row is taken can be had without
        taken = _taken_rows(laid, sheet, leaves, counter, inside)
    total = sum(taken.values(), Fraction(0))
    said = [row.cells[number].share if number in row.cells else 0 for row in rows]
    if not marked and any(taken.get(index, 0) != share * total for index, share in enumerate(said)):
        wrong.add("share")
    for pick, ways in inner.values() if complete else ():
        times = sum(ways.values(), Fraction(0))
        if all(weight.certain for weight, _ in pick.arms) and any(
            ways.get(way, 0) != weight.share * times for way, (weight, _) in enumerate(pick.arms)
        ):
            wrong.add("inner share")
    return wrong


def column_differences(
    program: ir.Program, model: combat_model.Combat, *, alike: int | None = None
) -> list[Difference]:
    """Run every column of every sheet by each of its ways, with the draw that way brings, and
    compare how often each row is taken, what it does and how it leaves. `alike` runs that many
    of the ways that show the same table, for a quicker look."""
    laid = _Bytes(program, model.header)
    out: dict[Difference, None] = {}
    for sheet in _sheets(model):
        goal = laid.image.nodes[sheet.id][0]
        walls = frozenset(sum(laid.image.nodes[one]) for one in _calls_around(model, sheet.id))
        under = {node.id for node in ir.walk([laid.block(sheet.id)])}
        done: dict[tuple[object, ...], set[str]] = {}
        shown: Counter[str] = Counter()
        for way in sheet.ways:
            shown[table := str(way.rows)] += 1
            if not way.certain or (alike is not None and shown[table] > alike):
                continue
            # two drawn are enough here, where every way of every column runs
            for seed, policy in _seeded(laid, way, sheet.ways, _SEEDS[:4]):
                # another way the same answers satisfy may be the one that tells an arrival
                also = [
                    other
                    for other in sheet.ways
                    if all(policy(node) == arm for node, arm in _fixed(other).items())
                ]
                tables = [way.rows or sheet.rows, *(other.rows or sheet.rows for other in also)]
                for counter in _arrival(laid, way, policy, goal, walls):
                    for number, column in enumerate(sheet.columns):
                        if column.elsewhere:
                            continue
                        found = []
                        for rows in tables:
                            # many ways bring a column the same
                            inside = tuple(item for item in _fixed(way).items() if item[0] in under)
                            key = (id(rows), number, tuple(counter.items()), seed, inside)
                            if key not in done:
                                done[key] = _column(laid, sheet, rows, number, counter, policy)
                            found.append(done[key])
                            if not found[-1]:
                                break
                        if found[-1]:
                            for what in found[0]:
                                out[Difference(sheet.id, number, what)] = None
    return list(out)


def _next(
    laid: _Bytes,
    way: combat_model.Way,
    policy: Callable[[str], int],
    target: int,
    walls: frozenset[int],
    items: set[int],
) -> set[int]:
    """What the bytes run first after `target` by this way, of `items`; nothing of what comes
    there past one of `walls`."""
    seen: set[int] = set()

    def visit(tag: object, pc: int, _: tuple[int, ...], _draw: machine.Counter) -> object:
        # None before the item, True behind it, False once told
        if tag is None:
            return False if pc in walls else True if pc == target else None
        if pc in items and pc != target:
            seen.add(pc)
            return False
        return True

    machine.travel(
        laid.read,
        laid.lists,
        laid.image.items[way.start][0],
        answer=lambda pc, _: policy(laid.at[pc]),
        visit=visit,
        scans=laid.scans,
    )
    return seen


def wrong_after(program: ir.Program, model: combat_model.Combat) -> list[str]:
    """Where what runs next by the bytes is not told."""
    laid = _Bytes(program, model.header)
    every: list[combat_model.Sheet | combat_model.Special] = [
        *_sheets(model),
        *(one for one in _specials(model) if one.kind != "dead"),
    ]
    items = {laid.image.nodes[item.id][0] for item in every}
    out = []
    for item in every:
        target = laid.image.nodes[item.id][0]
        told = {one for way in item.ways for ids in way.after.values() for one in ids}
        columns = getattr(item, "columns", ())
        inside = {one for column in columns for one in column.below}
        combos = [row.combo.steps for row in getattr(item, "rows", ())]
        for steps in [*combos, getattr(item, "steps", ())]:
            inside |= set(combat_model.step_ids(steps))
        # what runs next is not told for an item met inside another sheet's combos
        # nor the next round of a repeat, which the way's answers name
        for repeat in ir.walk(node for routine in program.routines() for node in routine.body):
            if isinstance(repeat, ir.Block) and repeat.opcode.shape is Shape.REPEAT:
                header = next(one for one in program.headers() if one.name == model.header)
                looped = _under(ir.Index(program), program, header, repeat.head)
                if item.id in looped:
                    inside |= looped
        around_ids = {
            sheet.id
            for sheet in _sheets(model)
            if sheet.id != item.id
            and any(item.id in combat_model.step_ids(row.combo.steps) for row in sheet.rows)
        }
        walls = frozenset(laid.image.nodes[one][0] for one in around_ids)
        seen: set[int] = set()
        for way in item.ways:
            for policy in _policies(laid, way, item.ways):
                seen |= _next(laid, way, policy, target, walls, items)
        found = {laid.at[pc] for pc in seen}
        out += [f"{item.id}: {one} runs next untold" for one in sorted(found - told - inside)]
    return out


def lost_ways(
    program: ir.Program, model: combat_model.Combat
) -> list[tuple[str, combat_model.Way]]:
    """The ways that, their answers given and the other tests tried, never come to their sheet."""
    laid = _Bytes(program, model.header)
    return [
        (sheet.id, way)
        for sheet in _sheets(model)
        for way in sheet.ways
        if not any(
            _arrival(laid, way, policy, laid.image.nodes[sheet.id][0])
            for policy in _policies(laid, way, ())
        )
    ]
