# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Changes to a combat table: how often a column plays each combo, and combos of the modder's own.

A column is a `random` and its cells are the branches, each with its part of the 32 draws. An edit
holds only the parts that are set (`ColumnEdit`); the other branches share the rest as they shared
it before. What a column has no branch for becomes one: a combo by name, or a copy of what another
column's branch plays. A branch that is a random itself (`draw.leaves`) gives way to its own.

A column takes all that is set in it or nothing: what no longer fits is a `Misfit`."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cached_property
from types import MappingProxyType
from typing import NamedTuple

from mhfu_ai_script import check, combat_model, doc, draw, edit, ir, parse, source
from mhfu_ai_script.combat_steps import end_kind, is_leaving
from mhfu_ai_script.opcodes import Shape

__all__ = [
    "FULL",
    "GONE",
    "ColumnEdit",
    "Misfit",
    "Share",
    "calls_of",
    "code",
    "combo_data",
    "combo_lines",
    "combos",
    "columns",
    "column_data",
    "column_of",
    "drop_shares",
    "is_ending",
    "is_name",
    "lines",
    "locks",
    "on_other_maps",
    "put",
    "set_share",
    "share_of",
    "steps_of",
]

GONE = "CELL_GONE"
"""The choice, or a combo that is set in it, is not there."""
FULL = "CELL_FULL"
"""The choice has no room for what is set in it."""
_SAID = "said"
_PAIR = re.compile(r"(\d+),(\d+)")
_MAP = re.compile(r"h\d+_")
"""In front of the name of a routine that only another header (map type) has."""
_ID = re.compile(r"\d+:[0-9A-F]{8}.*|\w+(\.\d+)+")
"""The id of a node, which a combo's name is not."""


@dataclass
class ColumnEdit:
    """What is set in one column."""

    shares: dict[str, int] = field(default_factory=dict)
    """Draws of 32, by the id of a branch, here or in another column, or by a combo's name."""
    said: str = ""
    """What the column is, for messages."""
    given: dict[str, str] = field(default_factory=dict)
    """By a branch that is set to nothing, the combo that plays in its place."""

    def copy(self) -> ColumnEdit:
        """One that shares nothing mutable with this one."""
        return self.renamed(str)

    def renamed(self, name: Callable[[str], str | None]) -> ColumnEdit:
        """One whose branches have the ids `name` gives them, without those it gives none."""
        names = {key: key if is_name(key) else name(key) for key in self.shares}
        return ColumnEdit(
            {new: self.shares[key] for key, new in names.items() if new is not None},
            self.said,
            {new: self.given[key] for key, new in names.items() if new and key in self.given},
        )

    def without(self, combo: str) -> ColumnEdit:
        """One that does not play `combo`, so that what it took the place of comes back."""
        out = self.renamed(lambda key: None if self.given.get(key) == combo else key)
        out.shares.pop(combo, None)
        return out


class Share(NamedTuple):
    """A branch of a changed column."""

    key: str
    """What `ColumnEdit.shares` calls it."""
    arm: str
    """Its id in the program."""
    was: int
    """Its draws without the change, and with it."""
    now: int
    typed: bool
    """Set, not moved along."""


class Misfit(edit.EditError):
    """Why a column cannot take what is set in it."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


# as data


def is_name(key: str) -> bool:
    """Whether a key of `ColumnEdit.shares` is the name of a combo."""
    return not _ID.fullmatch(key)


def _names_combo(text: str) -> bool:
    return text != _SAID and is_name(text) and bool(text.strip())


def combo_data(combos: Mapping[str, Sequence[str]]) -> doc.Plain:
    """What `combos` reads back."""
    return {name: list(lines) for name, lines in sorted(combos.items())}


def combo_lines(data: object) -> dict[str, tuple[str, ...]]:
    """The combos of a document by name, their steps not read."""
    out = {}
    for name, value in doc.table("combo", data).items():
        what = f"combo {name!r}"
        if not _names_combo(name):
            raise doc.DocError(f"{what}: that is no name for one")
        out[name] = tuple(doc.text(f"a step of {what}", line) for line in doc.items(what, value))
        if not out[name]:
            raise doc.DocError(f"{what} has no steps")
    return out


def combos(data: object) -> dict[str, tuple[str, ...]]:
    """The combos of a document: by name, a line for each step (`code`)."""
    out = combo_lines(data)
    for name, lines in out.items():
        try:
            code(lines)
        except (edit.EditError, parse.ParseError) as error:
            raise doc.DocError(f"combo {name!r}: {error}") from None
    return out


def column_data(columns: Mapping[str, ColumnEdit]) -> doc.Plain:
    """What `columns` reads back."""
    return {
        pick: ({_SAID: column.said} if column.said else {})
        | {key: column.given.get(key, share) for key, share in sorted(column.shares.items())}
        for pick, column in sorted(columns.items())
    }


def columns(data: object) -> dict[str, ColumnEdit]:
    """The changed columns of a document, by the id of the random."""
    out = {}
    for pick, value in doc.table("cells", data).items():
        what = f"cells {pick}"
        entries = doc.table(what, value)
        column = ColumnEdit(said=doc.text(f"{what} {_SAID}", entries.pop(_SAID, "")))
        for key, share in entries.items():
            if isinstance(share, str) and not is_name(key) and _names_combo(share):
                column.given[key], share = share, 0
            if not 0 <= doc.number(f"{what} {key}", share) <= draw.DRAW:
                raise doc.DocError(f"{what} {key}: {share} is not 0 to {draw.DRAW}")
            column.shares[key] = share
        out[pick] = column
    return out


def code(lines: Sequence[str]) -> list[ir.Node]:
    """A combo's code: each line a move, `main,sub`, or a plain instruction as source text."""
    if not lines:
        raise edit.EditError("it has no steps")
    out: list[ir.Node] = []
    for line in lines:
        move = _PAIR.fullmatch(line)
        made = parse.nodes(f"enter {move[1]} {move[2]} 0" if move else line)
        if len(made) != 1 or not isinstance(made[0], ir.Insn):
            raise edit.EditError(f"{line!r} is no move and no plain instruction")
        out += made
    return out


def is_ending(line: str) -> bool:
    """Whether a step of a combo ends it; a port's own move, which no `code` has, does not."""
    try:
        return is_leaving(code([line])[0])
    except (edit.EditError, parse.ParseError):
        return False


def lines(nodes: Iterable[ir.Node]) -> tuple[str, ...]:
    """What `code` reads as `nodes`; EditError for one that asks or draws."""
    out = []
    for node in nodes:
        if not isinstance(node, ir.Insn):
            raise edit.EditError("it decides on its way")
        main, sub, *rest = node.args.values() if node.opcode.name == "enter" else (None, None, 1)
        plain = not any(rest) and isinstance(main, int) and isinstance(sub, int)
        out.append(f"{main},{sub}" if plain else _text(node))
    return tuple(out)


def _text(node: ir.Node) -> str:
    return source.render_nodes([node])[0].text


class Called(NamedTuple):
    """A call of a combo, followed."""

    call: combat_model.Call
    lost: bool
    """It comes back to an outer caller, so nothing behind it runs."""
    node: ir.Insn
    """It as the step of another combo."""


def _kept(program: ir.Program, node: ir.Insn, routine: str) -> ir.Insn:
    """A call of a routine that the game has not by its name: each build gives it a new place in
    the list."""
    item = program.item(routine)
    if not isinstance(item, ir.Routine) or item.address is not None:
        return node
    *_, operand = node.args
    return replace(node, args={**node.args, operand: ir.Sym(routine)})


def calls_of(program: ir.Program, steps: combat_model.Steps) -> dict[str, Called]:
    """The calls that a combo of `program` makes, by their lines there."""
    index = ir.Index(program)

    def calls(steps: combat_model.Steps) -> Iterator[tuple[str, Called]]:
        for step, after in zip(steps, (*steps[1:], None), strict=True):
            if isinstance(step, combat_model.Call):
                yield from calls(step.steps)
                lost = isinstance(after, combat_model.End) and not after.node
                node = index.node(step.node)
                assert isinstance(node, ir.Insn)
                yield _text(node), Called(step, lost, _kept(program, node, step.routine))

    return dict(calls(steps))


def _unfolded(
    program: ir.Program, nodes: Iterable[ir.Node], calls: Mapping[str, Called]
) -> tuple[list[ir.Node], list[ir.Node]]:
    """What `nodes` do and the ending they come to, with the calls in `calls` as what they do
    where that neither asks nor draws."""
    out: list[ir.Node] = []
    for node in nodes:
        if is_leaving(node):
            return out, [node]
        found = calls.get(_text(node)) if isinstance(node, ir.Insn) else None
        if found is not None and found.call.certain:
            routine = program.item(found.call.routine)
            assert isinstance(routine, ir.Routine)
            others = {line: one for line, one in calls.items() if one is not found}
            inside, ending = _unfolded(program, routine.body, others)
            if ending and all(isinstance(one, ir.Insn) for one in inside):
                out += inside
                if found.lost or _returns(ending[0]) != found.call.returns:
                    return out, ending
                continue
        out.append(node if found is None else found.node)
    return out, []


def _returns(node: ir.Node) -> str:
    return end_kind(node) if node.opcode.name == "end" else ""


def steps_of(
    program: ir.Program,
    arms: Iterable[str],
    combo: combat_model.Combo | None = None,
    was: Mapping[str, int] = MappingProxyType({}),
) -> tuple[str, ...]:
    """The lines of the combo that the branches `arms` play, with the calls of `combo`, as the
    sheet has it, unfolded. How it ends is among them where a new branch beside them would end
    otherwise; `was` are the draws of the branches before the shares were changed, by which a new
    one ends. EditError where they are no steps."""
    calls = {} if combo is None else calls_of(program, combo.steps)
    index, found, own = ir.Index(program), [], True
    for arm_id in arms:
        arm, pick = index.node(arm_id), index.block_of(arm_id)
        assert isinstance(arm, ir.Arm) and pick is not None
        column = column_of(index, pick)
        body, ending = _unfolded(program, arm.body, calls)
        own = own and _said(ending) == _said(_own_ending(column, was))
        found.append((body, ending or _behind(index, column)))
    body, ending = found[0]
    if own:
        return lines(body)
    if not ending or len({_said(one) for _, one in found}) > 1:
        raise edit.EditError("it does not end as the combos beside it do")
    if any(isinstance(one, ir.Block) for one in ending):
        raise edit.EditError("it goes on into another table")
    return lines([*body, *ending])


def _locked(pick: ir.Block) -> str:
    """Why nothing can be set in the column `pick`; empty when it can."""
    if any(_shifted(node) for arm in pick.arms for node in ir.walk(arm.body)):
        # the game's scan for the next branch stops inside that one
        return "a combo in it draws by other bits, so it stays as it is"
    return ""


def locks(index: ir.Index, sheet: combat_model.Sheet) -> list[str]:
    """Why nothing can be set in each column of `sheet`, a table of the program of `index`; empty
    where it can."""
    out = []
    for at, column in enumerate(sheet.columns):
        if column.elsewhere:
            out.append("what happens here stands in tables of its own")
            continue
        pick = index.node(column.pick) if column.pick else None
        if not isinstance(pick, ir.Block):
            out.append("there is one combo only, and no draw")
            continue
        now = draw.leaves(pick)
        weights = [one for row in sheet.rows if at in row.cells for one in row.cells[at].weights]
        plain = all(
            one.certain and one.share == Fraction(now.get(one.node, -1), draw.DRAW)
            for one in weights
        )
        why = "" if plain else "the same draw decided something before, so its odds follow that"
        out.append(_locked(pick) or why)
    return out


def share_of(pick: ir.Block, arms: Sequence[str]) -> int:
    """The draws of 32 that those branches of `pick` take now; one it has not takes none."""
    now = draw.leaves(pick)
    return sum(now.get(arm, 0) for arm in arms)


def _share_out(pick: ir.Block, arms: Sequence[str], total: int) -> dict[str, int]:
    """`total` draws for those branches of `pick` that play one combo, as they share them now."""
    now = draw.leaves(pick)
    parts = [now.get(arm, 0) for arm in arms]
    taken, _ = draw.shares(parts if any(parts) else [1] * len(arms), total=total)
    return dict(zip(arms, taken, strict=True))


def _left(shares: Mapping[str, int]) -> int:
    """The draws that what is set leaves for the others; Misfit when it is more than there are."""
    left = draw.DRAW - sum(shares.values())
    if left < 0:
        raise Misfit(FULL, f"what is set adds up to {draw.DRAW - left} of {draw.DRAW}")
    return left


def set_share(
    program: ir.Program,
    cells: MutableMapping[str, ColumnEdit],
    table: str,
    column: str,
    arms: Sequence[str],
    share: int | None,
    said: str = "",
    called: Callable[[str], str] = str,
    instead: str = "",
) -> None:
    """Have the branches `arms` of the random `column` take `share` draws of 32 together (None:
    what the game gives them), there and where other maps run the same block `table`. `called` is
    what `cells` calls an id of `program`, `instead` the combo that plays in their place where they
    take none. KeyError for an id it has not, Misfit when more is set than there are draws."""
    index, changed = ir.Index(program), {}
    for names in ({}, *on_other_maps(program, table)):
        pick = index.node(names.get(column, column))
        if not isinstance(pick, ir.Block):
            raise KeyError(column)
        here = [names.get(arm, arm) for arm in arms]
        edited = cells.get(called(pick.id), ColumnEdit()).copy()
        edited.said = said or edited.said
        for arm in here:
            edited.shares.pop(called(arm), None)
            edited.given.pop(called(arm), None)
        if share is not None:
            parts = {called(arm): part for arm, part in _share_out(pick, here, share).items()}
            edited.shares |= parts
            edited.given |= dict.fromkeys(parts, instead) if instead else {}
            _left(edited.shares)
        changed[called(pick.id)] = edited
    for key, edited in changed.items():
        if edited.shares:
            cells[key] = edited
        else:
            cells.pop(key, None)


def drop_shares(
    program: ir.Program,
    cells: MutableMapping[str, ColumnEdit],
    table: str,
    picks: Iterable[str],
    called: Callable[[str], str] = str,
) -> None:
    """Give the columns `picks` of the block `table` back to the game, there and where other maps
    run the same block."""
    for names in ({}, *on_other_maps(program, table)):
        for pick in picks:
            cells.pop(called(names.get(pick, pick)), None)


def _asked(index: ir.Index, node: ir.Node) -> list[object]:
    """What is asked around `node`, the innermost first, and the answers that lead to it."""
    out: list[object] = []
    inside = node
    for block in index.around(node.id):
        home = index.home(inside.id)
        at = next((at for at, arm in enumerate(block.arms) if arm.body is home), None)
        answer = {} if at is None else dict(block.arms[at].args)
        answer.pop("weight", None)
        out.append((block.opcode.name, block.args, at, answer))
        inside = block
    return out


def on_other_maps(program: ir.Program, table: str) -> list[dict[str, str]]:
    """The same table, asked for by the same questions, in the routines that other maps run in
    place of this one: what each id of the block `table` is there."""
    index = ir.Index(program)
    block, here = index.node(table), index.routine(table)
    if not isinstance(block, ir.Block):
        return []
    said, asked = [line.text for line in source.render_nodes([block])], _asked(index, block)

    def equal(routine: ir.Routine) -> list[ir.Located]:
        return [
            node
            for node in ir.walk(routine.body)
            if isinstance(node, ir.Block)
            and node.opcode is block.opcode
            and _asked(index, node) == asked
            and [line.text for line in source.render_nodes([node])] == said
        ]

    at = next(at for at, node in enumerate(equal(here)) if node is block)
    name = _MAP.sub("", here.name, count=1)
    out = []
    for routine in program.routines():
        if routine is here or _MAP.sub("", routine.name, count=1) != name:
            continue
        if len(found := equal(routine)) > at:
            pairs = zip(edit.everything([block]), edit.everything([found[at]]), strict=True)
            out.append({one.id: other.id for one, other in pairs})
    return out


# as code


def _leaving(nodes: Sequence[ir.Node]) -> list[ir.Node]:
    """The `end` or `goto` a list of nodes runs into, if it has one."""
    return next(([node] for node in nodes if is_leaving(node)), [])


def _said(nodes: Sequence[ir.Node]) -> tuple[str, ...]:
    return tuple(line.text for line in source.render_nodes(nodes))


def _behind(index: ir.Index, pick: ir.Block) -> list[ir.Node]:
    """What the branches of `pick` that run on come to until something ends them, out of the
    blocks around it too; nothing where nothing does."""
    out: list[ir.Node] = []
    for node in (pick, *index.around(pick.id)):
        if node.opcode.shape is Shape.REPEAT:
            break
        home = index.home(node.id)
        for other in home[next(at for at, other in enumerate(home) if other is node) + 1 :]:
            out.append(other)
            if is_leaving(other):
                return out
    return []


def column_of(index: ir.Index, pick: ir.Block) -> ir.Block:
    """The random that `pick` is a part of (`draw.leaves`), or itself."""
    outer = next(index.around(pick.id), None)
    if outer is None or outer.opcode.name != "random":
        return pick
    part = any(draw.inner(arm.body) is pick for arm in outer.arms)
    return column_of(index, outer) if part else pick


def _own_ending(pick: ir.Block, was: Mapping[str, int] = MappingProxyType({})) -> list[ir.Node]:
    """The ending of their own that most draws of `pick` come to, or came to where `was` says so."""
    arms = {arm.id: arm for arm in edit.everything([pick]) if isinstance(arm, ir.Arm)}
    found: Counter[tuple[str, ...]] = Counter()
    endings: dict[tuple[str, ...], list[ir.Node]] = {}
    for arm_id, share in draw.leaves(pick).items():
        ending = _leaving(arms[arm_id].body)
        said = _said(ending)
        endings.setdefault(said, ending)
        found[said] += was.get(arm_id, share)
    return endings[found.most_common(1)[0][0]]


def _values(nodes: Iterable[ir.Node]) -> Iterator[ir.Value]:
    return (value for node in nodes for value in node.args.values())


class _Sources:
    """Where the code of a combo comes from that a column has no branch for."""

    def __init__(
        self, scope: ir.Index, lift: ir.Index, combos: Mapping[str, Sequence[str]]
    ) -> None:
        self.scope, self.lift, self.combos = scope, lift, combos

    @cached_property
    def _places(self) -> check.Places:
        return check.Places(self.lift.program)

    @cached_property
    def _names(self) -> set[str]:
        return edit.taken(self.lift.program) | edit.taken(self.scope.program)

    def body(self, key: str, pick: ir.Block) -> list[ir.Node]:
        """What a new branch of `pick` plays and how it ends."""
        made = self._made(key, pick)
        routine = self.scope.routine(pick.id).name
        around = [pick, *self.scope.around(pick.id)][::-1]
        if why := self._places.refused(routine, around, made):
            raise Misfit(FULL, f"the combo {key!r} cannot be here: {why}")
        return made

    def _made(self, key: str, pick: ir.Block) -> list[ir.Node]:
        if key in self.combos:
            try:
                made = code(self.combos[key])
            except (edit.EditError, parse.ParseError) as error:
                raise Misfit(GONE, f"the combo {key!r}: {error}") from None
            labels = [one.label for one in _values(made) if isinstance(one, ir.Sym)]
            if gone := next((label for label in labels if label not in self._names), ""):
                raise Misfit(GONE, f"the combo {key!r} calls {gone}, which is gone")
            return made if _leaving(made) else made + edit.clone(_own_ending(pick))
        index = self.scope if key in self.scope else self.lift
        block = index.block_of(key)
        arm = index.node(key) if key in index else None
        if block is None or not isinstance(arm, ir.Arm) or "weight" not in arm.args:
            raise Misfit(GONE, f"the combo {key} is gone")
        if draw.inner(arm.body) is not None:
            raise Misfit(GONE, f"{key} is a choice itself, no combo")
        if column_of(index, block).id == pick.id:
            raise Misfit(GONE, f"the combo {key} is taken out")
        ending = [] if _leaving(arm.body) else _behind(index, block)
        # a branch that ran on into another ending takes it along
        taken = ending if _said(ending) != _said(_behind(self.scope, pick)) else []
        if any(isinstance(one, ir.Block) for one in taken):
            raise Misfit(FULL, f"the combo {key} goes on into another table")
        return edit.clone([*arm.body, *taken])


def _shifted(node: ir.Located) -> bool:
    return isinstance(node, ir.Block) and node.opcode.name == "random_shifted"


def _part(arm: ir.Arm, now: Mapping[str, int]) -> int:
    if arm.id in now:
        return now[arm.id]
    within = draw.inner(arm.body)
    return sum(_part(one, now) for one in within.arms) if within is not None else 0


def _lay(block: ir.Block, now: Mapping[str, int], low: int = 0) -> None:
    """Write the weights, so that each branch in `now` takes its draws, from `low` on."""
    parts = [_part(arm, now) for arm in block.arms]
    for arm, part, weight in zip(block.arms, parts, draw.band(parts, low), strict=True):
        if arm.args != {"weight": weight}:
            arm.args = {"weight": weight}
            edit.renew(arm)
        within = draw.inner(arm.body)
        if within is not None and part and arm.id not in now:
            _lay(within, now, low)
        low += part


def _make_room(pick: ir.Block, more: int, now: Mapping[str, int], set_: Mapping[str, int]) -> None:
    """Take out branches that no draw takes, the last first, until `more` fit."""
    over = len(pick.arms) + more - draw.ARMS
    idle = [arm.id for arm in reversed(pick.arms) if not _part(arm, now)]
    if over > len(idle):
        raise Misfit(FULL, f"it has room for {draw.ARMS} branches, and too few of them are at 0")
    gone = sorted(idle, key=lambda arm: arm in set_)[: max(0, over)]
    pick.arms[:] = [arm for arm in pick.arms if arm.id not in gone]


def _change(
    pick: ir.Block, shares: Mapping[str, int], added: Mapping[str, list[ir.Node]]
) -> tuple[Share, ...]:
    """Give the branches of `pick` what is set, those in `added` new; `pick` is as it was when
    that does not fit."""
    was = draw.leaves(pick)
    if why := _locked(pick):
        raise Misfit(FULL, why)
    if added and _shifted(pick):
        raise Misfit(FULL, "it draws by other bits, so it takes no more combos")
    left = _left(shares)
    free = {arm: share for arm, share in was.items() if arm not in shares}
    if left and not any(free.values()):
        raise Misfit(FULL, f"no combo is left to take the other {left} of {draw.DRAW}")
    rest, _ = draw.shares(list(free.values()), total=left)
    now = dict(zip(free, rest, strict=True)) | {key: shares[key] for key in shares if key in was}
    _make_room(pick, len(added), now, shares)
    out = [Share(key, key, was[key], now[key], key in shares) for key in was]
    for key, body in added.items():
        arm = ir.Arm(1, {"weight": 0}, body)
        edit.stamp(f"{pick.id}/{key}", [arm])
        pick.arms.append(arm)
        now[arm.id] = shares[key]
        out.append(Share(key, arm.id, 0, shares[key], True))
    if added:
        edit.renew(pick)
    _lay(pick, now)
    return tuple(out)


_Bodies = dict[str, list[ir.Node]]


def _plan(key: str, column: ColumnEdit, sources: _Sources) -> tuple[ir.Block, _Bodies]:
    """The random `key` and what the branches play that it has not."""
    pick = sources.scope.node(key) if key in sources.scope else None
    if not isinstance(pick, ir.Block) or draw.weights(pick) is None or not pick.arms:
        raise Misfit(GONE, "the choice is gone")
    if (whole := column_of(sources.scope, pick)) is not pick:
        raise Misfit(GONE, f"it is a part of the choice {whole.id}")
    was = draw.leaves(pick)
    # a file keeps them in this order
    names = [name for name in sorted(column.shares) if name not in was]
    return pick, {name: sources.body(name, pick) for name in names}


def put(
    program: ir.Program,
    lift: ir.Index,
    combos: Mapping[str, Sequence[str]],
    columns: Mapping[str, ColumnEdit],
) -> tuple[dict[str, tuple[Share, ...]], dict[str, Misfit]]:
    """Change the randoms of `program`, in place: the shares of each that took its edit, and why
    the others did not, both by id. A branch that `program` has not is copied from `lift`."""
    sources = _Sources(ir.Index(program), lift, combos)
    plans: dict[str, tuple[ir.Block, _Bodies]] = {}
    done: dict[str, tuple[Share, ...]] = {}
    misfits: dict[str, Misfit] = {}
    # all copies first, so that none has the changes of another column
    for key, column in sorted(columns.items()):
        try:
            plans[key] = _plan(key, column, sources)
        except Misfit as misfit:
            misfits[key] = misfit
    for key, (pick, bodies) in plans.items():
        try:
            done[key] = _change(pick, columns[key].shares, bodies)
        except Misfit as misfit:
            misfits[key] = misfit
    left = {node.id for node in program.nodes()}
    for key in done.keys() - left:
        del done[key]
        misfits[key] = Misfit(GONE, "the combo it is in made room for another")
    return done, misfits
