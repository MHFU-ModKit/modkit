# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the Brain editor's user does, as changes to a brain file's edit set. No toolkit.

    brain_edit.delete(nid).edit(brain_file, row, lift)  # one gesture, one undo step named `.label`
    brain_edit.insert_entry(Place.after(nid), brain_edit.PALETTE["Moves"][0])
    brain_edit.wrap_if([a, b], "if_enraged")
    brain_edit.bar(node, program, pairs=labels).set("sub", 3)

A gesture names nodes by the ids of the program as the edits make it (`apply`): the game's,
`u<k>.<i>` in an insert, `NAME.<i>` in a new routine. EditError refuses and leaves the file as it
was. It applies the edit set once, to check the result (that program is the next gesture's view),
and never builds.

Where a node goes follows what the user sees: a scope's list is arranged as a whole (`_arrange`).
In a game scope a game node keeps its place or gets one move, and new code is one insert per run
between game nodes; in new code each game node is moved after what stands before it. A file
names game nodes by id and holds no game code.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import ClassVar

from mhfu.findings import Finding
from mhfu.stage import row_name
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import combat_edit, edit, editset, ir, parse, refs, walk
from mhfu_ai_script.brainfile import BrainFile
from mhfu_ai_script.build import Built
from mhfu_ai_script.catalogue import Pairs
from mhfu_ai_script.check import is_terminal, node_of
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.editset import Anchor, Applied, EditSet, Insert, NodeEdit
from mhfu_ai_script.opcodes import (
    BY_NAME,
    FIRST_DEEP,
    LISTS,
    Opcode,
    Operand,
    Shape,
    operands,
    slot,
)
from mhfu_ai_script.situations import Situation, Situations, needing, settled
from mhfu_ai_script.situations import data as situation_data
from mhfu_ai_script.situations import read as read_situations
from mhfu_ai_script.situations import tables as same_tables
from mhfu_port.brain import cells as port_cells
from mhfu_port.manifest import Brain

from mhfu_studio.monster import brain

__all__ = [
    "BACK",
    "PALETTE",
    "Bar",
    "Choice",
    "Control",
    "Gesture",
    "PaletteEntry",
    "Place",
    "Shares",
    "Tables",
    "add_arm",
    "add_else",
    "add_situation",
    "back_to_game",
    "bar",
    "change_situation",
    "check_operands",
    "default_node",
    "delete",
    "drop_combo",
    "drop_misfits",
    "drop_shares",
    "drop_situation",
    "earlier",
    "insert",
    "insert_code",
    "insert_entry",
    "later",
    "misfits_of",
    "move_to",
    "name_range",
    "name_var",
    "put_combo",
    "remove_arm",
    "remove_else",
    "rename_routine",
    "replace",
    "revert_insert",
    "set_note",
    "set_operands",
    "set_pair",
    "set_share",
    "stalls_of",
    "step_share",
    "takes_default",
    "take_over",
    "wrap_if",
    "wrap_pick",
]

BACK = "Back to the game's"
_PAIR_DEFAULT = (0, 1)
_BLOCK_HEADS = (Shape.IF_ELSE, Shape.REPEAT)
_WHERE = ("before", "after", "start", "end")
_NAME_LIMIT = 40


# ---- where


@dataclass(frozen=True)
class Place:
    """Where nodes go: before or after a node, or at the start or end of a scope, which is a
    routine (its name), a block's then-branch or body (the block's id) or an arm (its id)."""

    where: str
    ref: str

    def __post_init__(self) -> None:
        if self.where not in _WHERE:
            raise EditError(f"a place is before, after, start or end, not {self.where!r}")

    @classmethod
    def before(cls, ref: str) -> Place:
        return cls("before", ref)

    @classmethod
    def after(cls, ref: str) -> Place:
        return cls("after", ref)

    @classmethod
    def start(cls, ref: str) -> Place:
        return cls("start", ref)

    @classmethod
    def end(cls, ref: str) -> Place:
        return cls("end", ref)


# ---- the contract


@dataclass(frozen=True)
class Gesture:
    """One user action: `edit` changes the row's edit set, in normal form."""

    label: str
    """The undo step's name."""
    refused: ClassVar[frozenset[str]] = frozenset()
    """The findings it may not bring, beside every error."""
    tables: ClassVar[bool] = False
    """It works on the combat tables, so its program has what they put in."""

    def edit(self, brain_file: BrainFile, row: int, lift: ir.Program) -> None:
        """Change `brain_file`: the row's edit set is made when there is none, dropped when the
        change nets to nothing, and kept pruned. EditError refuses; `brain_file` is as it was
        then."""
        if lift.row != row:
            raise EditError(f"the lift is row {lift.row}'s, not row {row}'s")
        old = brain_file.edits(row)
        if old is not None and old.build.lower() != lift.sha1:
            raise EditError("the edits in the file are for another build of the game")
        edit_set = _open(old, lift)
        was = edit_set.copy()
        context = _Context(lift, edit_set, copies=self.tables)
        names = context.tagged()
        self.change(context)
        _renumber(context, names)
        _anchor_later(context)
        _tidy(edit_set)
        typed = _typed(was.cells, edit_set.cells, _changed(was.combos, edit_set.combos))
        asked = _changed(was.tables, edit_set.tables) if self.tables else ()
        _verify(lift, context.findings, edit_set, self.refused, typed, asked)
        _store(brain_file, old, edit_set)

    def change(self, context: _Context) -> None:
        raise NotImplementedError


def _open(old: EditSet | None, lift: ir.Program) -> EditSet:
    """A copy of the row's edits, in the ids of `lift`'s row."""
    if old is None:
        return EditSet.from_lift(lift)
    return old.retarget(lift.row) if old.row != lift.row else old.copy()


def _store(brain_file: BrainFile, old: EditSet | None, edit_set: EditSet) -> None:
    if old is not None and old.row != edit_set.row:
        edit_set = edit_set.retarget(old.row)
    if old is not None:
        edit_set.also = list(old.also)
    if edit_set.is_blank():
        if old is not None:
            brain_file.rows.pop(old.row, None)
        return
    brain_file.put(edit_set)


def _tidy(edit_set: EditSet) -> None:
    edit_set.prune()
    edit_set.inserts = {
        key: value
        for key, value in edit_set.inserts.items()
        if value.nodes or value.arm is not None
    }


def _key(finding: Finding) -> tuple[str, str]:
    return finding.code, finding.message


Combos = Mapping[str, tuple[str, ...]]
"""Combos of the modder's own, by name: a line for each step."""


def _changed(was: Mapping[str, object], now: Mapping[str, object]) -> set[str]:
    """What is new in `now` or not as it `was`, by name."""
    return {name for name, one in now.items() if was.get(name) != one}


def _typed(
    was: Mapping[str, ColumnEdit], now: Mapping[str, ColumnEdit], combos: Collection[str]
) -> set[str]:
    """The columns of a combat table that a share was set in, or that play one of `combos`."""
    nothing = ColumnEdit()
    return {
        key
        for key, column in now.items()
        if column.shares.items() - was.get(key, nothing).shares.items()
        or not column.shares.keys().isdisjoint(combos)
    }


def _verify(
    lift: ir.Program,
    was: Sequence[Finding],
    edit_set: EditSet,
    refused: Collection[str],
    typed: Collection[str] = (),
    asked: Collection[str] = (),
) -> None:
    """Refuse a change `apply` finds fault with: a bad operand, a lost anchor, arms that break
    their block's rules, a finding of the codes `refused`. Faults the edits had already (`was`)
    are not the gesture's, unless it set a share in that column (`typed`). Of the situations
    `asked`, both tables must play."""
    known = {_key(finding) for finding in was}
    got = _applied(lift, edit_set)
    for finding in got.findings:
        node_id = node_of(finding)
        mine = finding.code in refused
        fault = finding.level == "error" or mine
        if fault and _key(finding) not in known or mine and node_id in typed:
            text = finding.message.removeprefix(f"{node_id}: ") if node_id else finding.message
            raise EditError(text)
    if any(settled(got.program, name, edit_set.tables[name]) for name in asked):
        raise EditError("the monster only comes here when that is settled: one never plays")


_VIEW: list[tuple[ir.Program, EditSet, Applied]] = []
"""The last edit set applied, as it was, with its lift: the check of a gesture's result is the
program the next gesture starts from."""


def _applied(lift: ir.Program, edit_set: EditSet) -> Applied:
    if edit_set.is_empty():
        return Applied(lift)
    if _VIEW and _VIEW[0][0] is lift and _VIEW[0][1] == edit_set:
        return _VIEW[0][2]
    got = editset.apply(lift, edit_set)
    _VIEW[:] = [(lift, edit_set.copy(), got)]
    return got


# ---- the edit set as the user sees it


@dataclass(frozen=True)
class _Item:
    """A node in a scope's list: a game node (`obj` None) or a node of new code."""

    id: str
    obj: ir.Node | None = None


def _missing(ref: str, what: str = "node") -> EditError:
    made = "the Table page makes this code: change it there"
    return EditError(made if refs.is_made(ref) else f"no {what} {ref}")


def _list_of(program: ir.Program, index: ir.Index, ref: str) -> list[ir.Node]:
    for item in program.items:
        if isinstance(item, ir.Routine) and item.name == ref:
            return item.body
    try:
        node = index.node(ref)
    except KeyError:
        raise _missing(ref, "routine or node") from None
    if isinstance(node, ir.Arm):
        return node.body
    if isinstance(node, ir.Block):
        if node.opcode.shape in _BLOCK_HEADS:
            return node.head
        raise EditError(f"{cat.title(node)} has no then-branch; name one of its arms")
    raise EditError(f"{ref} is an instruction, with no place inside")


@dataclass(frozen=True)
class _Scope:
    """A list of nodes to arrange, found before anything changes: ids of new code shift as the
    code around changes, so a scope is held as the list itself."""

    ref: str
    own: list[ir.Node] | None
    """The list of a scope of new code; None for a game's."""
    owner: ir.Located | None = None
    """The block or arm of new code whose list it is; none for a new routine."""


_LAST: list[tuple[ir.Program, ir.Index]] = []
"""The last lift and its index: a lift does not change, and an index of em01's takes a while."""


def _native(lift: ir.Program) -> ir.Index:
    if not _LAST or _LAST[0][0] is not lift:
        _LAST[:] = [(lift, ir.Index(lift))]
    return _LAST[0][1]


def _plain(edit_set: EditSet) -> EditSet:
    """`edit_set` without what the combat tables change."""
    out = edit_set.copy()
    out.tables.clear()
    out.cells.clear()
    return out


class _Context:
    """What a gesture works on: the edit set it changes, and the program those edits made when
    the gesture began; without `copies`, before the combat tables put in theirs, so that the weights
    are the script's own. Never write to that program: it shares its nodes with the lift."""

    def __init__(self, lift: ir.Program, edit_set: EditSet, *, copies: bool) -> None:
        self.lift, self.edit_set = lift, edit_set
        self.native = _native(lift)
        self.routines = {routine.name for routine in lift.routines()}
        got = _applied(lift, edit_set)
        self.findings, self.shares = got.findings, got.shares
        self.later: list[tuple[str, str | ir.Located | None, _Scope]] = []
        """Game nodes to move after what stands before them in a scope of new code, once the ids
        of new code are known."""
        self.program = got.program
        if (edit_set.tables or edit_set.cells) and not copies:
            self.program = editset.apply(lift, _plain(edit_set)).program
        self.index = ir.Index(self.program)
        self.scopes: dict[int, str] = {}
        self.blocks: dict[str, ir.Block] = {}
        """The block of each arm, by the arm's id."""
        for routine in self.program.routines():
            self.scopes[id(routine.body)] = routine.name
            self._scan(routine.body)

    def _scan(self, nodes: Sequence[ir.Node]) -> None:
        for node in nodes:
            if isinstance(node, ir.Block):
                if node.opcode.shape in _BLOCK_HEADS:
                    self.scopes[id(node.head)] = node.id
                self._scan(node.head)
                for arm in node.arms:
                    self.scopes[id(arm.body)] = arm.id
                    self.blocks[arm.id] = node
                    self._scan(arm.body)

    def locate(self, ref: str) -> ir.Located:
        try:
            return self.index.node(ref)
        except KeyError:
            raise _missing(ref) from None

    def node(self, ref: str) -> ir.Node:
        node = self.locate(ref)
        if isinstance(node, ir.Arm):
            raise EditError(f"{ref} is an arm, not a node")
        return node

    def scope_of(self, ref: str) -> str:
        """The scope whose list holds the node `ref`."""
        self.node(ref)
        return self.scopes[id(self.index.home(ref))]

    def native_scope(self, ref: str) -> bool:
        """Whether the scope is the game's: a routine, a block or an arm it has."""
        return ref in self.routines or ref in self.native

    def table(self) -> dict[str, ir.Located]:
        """The new code of the edit set by the id `apply` gives it."""
        out: dict[str, ir.Located] = {}
        for key, ins in self.edit_set.inserts.items():
            top: list[ir.Located] = [ins.arm] if ins.arm is not None else list(ins.nodes)
            for position, x in enumerate(edit.everything(top)):
                out[f"{key}.{position}"] = x
        for name, body in self.edit_set.routines.items():
            for position, x in enumerate(edit.everything(body)):
                out[f"{name}.{position}"] = x
        return out

    def tagged(self) -> dict[int, tuple[ir.Located, str]]:
        """`table` by the `id()` of the node, which keeps it in the dict."""
        return {id(x): (x, ident) for ident, x in self.table().items()}

    def items(self, ref: str) -> list[_Item]:
        objs = self.table()
        out = []
        for node in _list_of(self.program, self.index, ref):
            obj = objs.get(node.id)
            out.append(_Item(node.id, obj if isinstance(obj, ir.Insn | ir.Block) else None))
        return out

    def inside(self, ref: str) -> set[str]:
        """The ids of a node or arm and all it holds, as the program has them."""
        return {x.id for x in edit.everything([self.locate(ref)]) if x.id}

    def below(self, ref: str) -> set[str]:
        """The same in the game's own program."""
        return {x.id for x in edit.everything([self.native.node(ref)]) if x.id}

    def code(self, ref: str) -> ir.Located:
        """The node or arm of new code with this id, as an object of the edit set."""
        return self.table()[ref]

    def home(self, ref: str) -> _Scope:
        """The scope whose list holds the node `ref`."""
        return self.scope(self.scope_of(ref))

    def scope(self, ref: str) -> _Scope:
        """The scope `ref` names: a routine, or a block's then-branch or body, or an arm."""
        _list_of(self.program, self.index, ref)
        if self.native_scope(ref):
            return _Scope(ref, None)
        return _Scope(
            ref, self.slot_list(ref), None if ref in self.edit_set.routines else self.code(ref)
        )

    def slot_list(self, ref: str) -> list[ir.Node]:
        """The list of new code a scope holds, which is a new routine's body, a new block's
        then-branch or body, or a new arm's body."""
        if ref in self.edit_set.routines:
            return self.edit_set.routines[ref]
        node = self.code(ref)
        if isinstance(node, ir.Arm):
            return node.body
        if isinstance(node, ir.Block) and node.opcode.shape in _BLOCK_HEADS:
            return node.head
        raise EditError(f"{ref} has no place inside")

    def plain(self, ref: str, movers: Collection[str]) -> list[str]:
        """The game's nodes a scope holds when `movers` are not moved: the order a move is
        measured against. Moves of what holds the scope stay, or it might not be there."""
        edit_set = self.edit_set.copy()
        for nid in movers:
            if nid in edit_set.nodes:
                edit_set.nodes[nid].move = None
        program = editset.apply(self.lift, edit_set).program
        return [
            node.id for node in _list_of(program, ir.Index(program), ref) if node.id in self.native
        ]


# ---- arranging a scope's list


def _keep(seq: Sequence[tuple[int, int]]) -> set[int]:
    """The indexes of a rising run of the ranks in `seq` that weighs most, `(rank, weight)`."""
    best = [weight for _, weight in seq]
    prev = [-1] * len(seq)
    for index, (rank, weight) in enumerate(seq):
        for earlier in range(index):
            if seq[earlier][0] < rank and best[earlier] + weight > best[index]:
                best[index], prev[index] = best[earlier] + weight, earlier
    out: set[int] = set()
    best_index = max(range(len(seq)), key=best.__getitem__, default=-1)
    while best_index >= 0:
        out.add(best_index)
        best_index = prev[best_index]
    return out


def _after(prev: str | None, scope: str) -> Anchor:
    return Anchor("after", prev) if prev is not None else Anchor("into", scope, 0)


def _arrange(
    context: _Context,
    scope: _Scope,
    old: Sequence[_Item],
    new: Sequence[_Item],
    prefer: Collection[str] = (),
) -> None:
    """Make the scope hold `new` where it held `old`. Nothing else changes in the program: ids
    of new code follow its nodes."""
    if scope.own is None:
        _arrange_native(context, scope.ref, old, new, prefer)
        return
    if [id(x) for x in scope.own] != [id(item.obj) for item in old if item.obj is not None]:
        raise EditError(f"{scope.ref}: other inserts are anchored inside this new code, by hand")
    scope.own[:] = [item.obj for item in new if item.obj is not None]
    prev: str | ir.Located | None = None
    for item in new:
        if item.obj is None:
            context.later.append((item.id, prev, scope))
        prev = item.id if item.obj is None else item.obj


def _anchor_later(context: _Context) -> None:
    """Move each game node that is in new code after what stands before it, or into the start of
    its scope: anchors the ids of new code, which are settled now."""
    if not context.later:
        return
    ids = {id(x): ident for ident, x in context.table().items()}
    for nid, prev, scope in context.later:
        if prev is None:
            ref = scope.ref if scope.owner is None else ids[id(scope.owner)]
            context.edit_set.node(nid).move = Anchor("into", ref, 0)
        else:
            context.edit_set.node(nid).move = Anchor(
                "after", prev if isinstance(prev, str) else ids[id(prev)]
            )


def _arrange_native(
    context: _Context, ref: str, old: Sequence[_Item], new: Sequence[_Item], prefer: Collection[str]
) -> None:
    """A game scope: its game nodes keep their place in the game's order or get one move each,
    and each run of new code between them is one insert after the game node before it."""
    edit_set = context.edit_set
    roots = {
        id(node): insert_key
        for insert_key, ins in edit_set.inserts.items()
        if ins.arm is None
        for node in ins.nodes
    }
    owners: list[str] = []
    for item in old:
        if item.obj is not None:
            key = roots.get(id(item.obj))
            if key is None:
                raise EditError(f"{item.id} is not part of an insert")
            if key not in owners:
                owners.append(key)
    movers = [item.id for item in (*old, *new) if item.obj is None]
    if any((node_edit := edit_set.nodes.get(mover)) and node_edit.move for mover in movers):
        natural = context.plain(ref, movers)
    else:  # nothing to take back, so the order it has is the game's
        natural = [item.id for item in old if item.obj is None]
    plain = {nid: position for position, nid in enumerate(natural)}
    games = [item.id for item in new if item.obj is None]
    ranked = [(game_index, nid) for game_index, nid in enumerate(games) if nid in plain]
    keep = {
        ranked[position][1]
        for position in _keep([(plain[nid], 1 if nid in prefer else 2) for _, nid in ranked])
    }
    for key in owners:
        del edit_set.inserts[key]
    prev: str | None = None
    run: list[ir.Node] = []
    runs: list[tuple[Anchor, list[ir.Node]]] = []
    for item in new:
        if item.obj is not None:
            run.append(item.obj)
            continue
        if run:
            runs.append((_after(prev, ref), run))
            run = []
        if item.id in keep:
            if (node_edit := edit_set.nodes.get(item.id)) and node_edit.move:
                node_edit.move = None
        else:
            edit_set.node(item.id).move = _after(prev, ref)
        prev = item.id
    if run:
        runs.append((_after(prev, ref), run))
    for anchor, objs in runs:
        key = next(
            (
                root_key
                for obj in objs
                if (root_key := roots.get(id(obj))) and root_key not in edit_set.inserts
            ),
            None,
        )
        edit_set.inserts[key or edit_set.new_key()] = Insert(anchor, objs)
    for key in owners:
        if key not in edit_set.inserts:
            edit_set.notes.pop(key, None)


def _renumber(context: _Context, before: Mapping[int, tuple[ir.Located, str]]) -> None:
    """New code is named by its place, so a change shifts ids: point every reference at the
    new id of the node it named. What was set in the tables of one that is gone goes too."""
    after = context.tagged()
    moved = {
        old: after[node_id][1]
        for node_id, (_, old) in before.items()
        if node_id in after and after[node_id][1] != old
    }
    gone = {old for node_id, (_, old) in before.items() if node_id not in after}
    editset.forget(context.edit_set, (), gone.__contains__)
    if not moved:
        return
    context.edit_set.rename(lambda ref: moved.get(ref, ref))


# ---- taking nodes out, copying game code


def _inner(roots: Collection[str], inside: Collection[str], anchor: Anchor) -> bool:
    """Whether an anchor is in the removed code; before or after a root itself is beside it."""
    return anchor.ref in inside and not (anchor.ref in roots and anchor.kind != "into")


def _kids(node: ir.Located) -> list[ir.Located]:
    """What a game node holds, one level down: a block's then-branch and arms, an arm's body."""
    match node:
        case ir.Block():
            return [*node.head, *node.arms]
        case ir.Arm():
            return list(node.body)
        case _:
            return []


def _clear(context: _Context, roots: Sequence[str]) -> None:
    """Take nodes or arms out of the program with all in them: game nodes are deleted, the edits
    and new code inside go, game nodes moved in are deleted. What is beside a root stays for its
    list to re-anchor, and so does a game node moved out of one, with its edits."""
    edit_set = context.edit_set
    inside: set[str] = set()
    for root in roots:
        inside |= context.inside(root)
    game = {x for root in roots if root in context.native for x in context.below(root)}
    tops = [root for root in roots if root in context.native]
    for root in roots:
        for x in edit.everything([context.locate(root)]):
            if x.id in context.native and x.id not in game:  # a game node moved in from elsewhere
                tops.append(x.id)
                game |= context.below(x.id)
    for key in [ref for ref, ins in edit_set.inserts.items() if _inner(roots, inside, ins.anchor)]:
        del edit_set.inserts[key]

    def sweep(node: ir.Located, escaped: bool) -> None:
        node_edit = edit_set.nodes.get(node.id)
        escaped = escaped or bool(
            node_edit and node_edit.move and not _inner(roots, inside, node_edit.move)
        )
        if not escaped:
            edit_set.nodes.pop(node.id, None)
        for kid in _kids(node):
            sweep(kid, escaped)

    for top in tops:  # a top goes, so where it was moved to is no matter, but its children may be
        edit_set.nodes[top] = NodeEdit(delete=True)
        for kid in _kids(context.native.node(top)):
            sweep(kid, False)
    edit_set.notes = {ref: note for ref, note in edit_set.notes.items() if ref not in inside}


def _fresh(nodes: Sequence[ir.Node]) -> list[ir.Node]:
    """Copies of nodes the caller made, for new code: none has an address or an origin, which a
    file keeps no text of."""
    out = edit.clone(nodes)
    for x in edit.everything(out):
        x.origin = None
    return out


# ---- insert, delete, replace, move


def _slot(context: _Context, place: Place) -> tuple[_Scope, int]:
    """The scope and the position in its list that a place is. The end of a scope is before its
    first end or goto (or block that always ends): what follows one never runs."""
    if place.where in ("before", "after"):
        context.node(place.ref)
        scope = context.scope(context.scope_of(place.ref))
        ids = [item.id for item in context.items(scope.ref)]
        return scope, ids.index(place.ref) + (place.where == "after")
    body = _list_of(context.program, context.index, place.ref)
    if place.where == "start":
        return context.scope(place.ref), 0
    return context.scope(place.ref), next(
        (position for position, node in enumerate(body) if is_terminal(node)), len(body)
    )


@dataclass(frozen=True)
class _Insert(Gesture):
    place: Place
    nodes: tuple[ir.Node, ...]

    def change(self, context: _Context) -> None:
        if not self.nodes:
            raise EditError("there is nothing to insert")
        scope, position = _slot(context, self.place)
        old = context.items(scope.ref)
        fresh = [_Item("", node) for node in _fresh(self.nodes)]
        _arrange(context, scope, old, [*old[:position], *fresh, *old[position:]])


@dataclass(frozen=True)
class _Delete(Gesture):
    ref: str

    def change(self, context: _Context) -> None:
        scope = context.home(self.ref)
        old = context.items(scope.ref)
        _clear(context, [self.ref])
        _arrange(context, scope, old, [item for item in old if item.id != self.ref])


def _defaults(
    op_def: Opcode, carry: Mapping[str, ir.Value], pairs: Pairs | None
) -> dict[str, ir.Value]:
    """Operands for `op_def`: the values of `carry` by name where it has them, else a default."""
    info = cat.entry(op_def)
    args: dict[str, ir.Value] = {}
    pair = min(pairs, default=_PAIR_DEFAULT) if pairs else _PAIR_DEFAULT

    def value(operand: Operand) -> ir.Value:
        if operand.name in carry:
            return carry[operand.name]
        if operand.name in ("main", "sub") and op_def.name == "enter":
            return pair[operand.name == "sub"]
        fmt = next(
            (
                operand_info.fmt
                for operand_info in info.operands
                if operand_info.name == operand.name
            ),
            cat.Fmt.NUM,
        )
        if fmt is cat.Fmt.SECTION:
            return 0xFFFF
        return 2 if (op_def.name, operand.name) == ("repeat", "count") else 0

    if op_def.shape is not Shape.PLAIN:
        return {operand.name: value(operand) for operand in op_def.opener}
    first = operands(op_def.args)[0] if op_def.args else None
    if first is not None:
        args[first.name] = value(first)
    for operand in operands(op_def.plain_layout(args)):
        args[operand.name] = value(operand)
    return args


def default_node(opcode: str | cat.Entry, pairs: Pairs | None = None) -> ir.Node:
    """A node of `opcode` that is valid as it stands: an if with an empty then-branch, a pick of two
    arms of 16, a switch of one case and a default, an enter of a pair the labels know."""
    op_def = opcode.opcode if isinstance(opcode, cat.Entry) else _lookup_op(opcode)
    args = _defaults(op_def, {}, pairs)
    arms: list[ir.Arm] = []
    match op_def.shape:
        case Shape.SWITCH:
            arms = [_arm(op_def, 1), ir.Arm(2, {}, [])]
        case Shape.RANDOM:
            arms = [ir.Arm(1, {"weight": cat.DRAW // 2}, []) for _ in range(2)]
        case Shape.BUCKET | Shape.ZONE:
            arms = [_arm(op_def, 1), _arm(op_def, 1)]
    return edit.build(op_def.name, args, arms=arms)


def _lookup_op(name: str) -> Opcode:
    try:
        return BY_NAME[name]
    except KeyError:
        raise EditError(f"{name} is no opcode") from None


def _arm(op_def: Opcode, sub: int, carry: Mapping[str, ir.Value] | None = None) -> ir.Arm:
    """A new arm of kind `sub`: the operands of its marker, from `carry` or 0."""
    got = carry or {}
    return ir.Arm(
        sub,
        {operand.name: got.get(operand.name, 0) for operand in operands(op_def.layout(sub))},
        [],
    )


@dataclass(frozen=True)
class _Replace(Gesture):
    ref: str
    opcode: str

    def change(self, context: _Context) -> None:
        node, op_def = context.node(self.ref), _lookup_op(self.opcode)
        if op_def is node.opcode:
            raise EditError(f"it is {cat.entry(op_def).title} already")
        if isinstance(node, ir.Insn) and op_def.coded:
            raise EditError(f"{node.opcode.name} cannot become the block {op_def.name}")
        if isinstance(node, ir.Block) and op_def.shape is not node.opcode.shape:
            raise EditError(f"{node.opcode.name} cannot become {op_def.name}: they are not alike")
        args = _defaults(op_def, node.args, None)
        arms = (
            [(arm, _arm(op_def, arm.sub, arm.args).args) for arm in node.arms]
            if isinstance(node, ir.Block)
            else []
        )
        edit.build(
            op_def.name,
            args,
            head=node.head if isinstance(node, ir.Block) else (),
            arms=[ir.Arm(arm.sub, arm_args, []) for arm, arm_args in arms],
        )
        if self.ref in context.native:
            self._swap(context, op_def, args, arms)
        else:
            self._remake(context, op_def, args, arms)

    def _swap(
        self,
        context: _Context,
        op_def: Opcode,
        args: dict[str, ir.Value],
        arms: list[tuple[ir.Arm, dict[str, ir.Value]]],
    ) -> None:
        """A game node becomes another opcode in place: the edit is its `op_def` and the operands
        the game's node does not have by name."""
        game = context.native.node(self.ref)
        assert not isinstance(game, ir.Arm)
        node_edit = context.edit_set.node(self.ref)
        node_edit.opcode = None if op_def is game.opcode else op_def.name
        node_edit.args = {key: value for key, value in args.items() if game.args.get(key) != value}
        for arm, arm_args in arms:
            if arm.id in context.native:
                kept = context.native.node(arm.id)
                context.edit_set.node(arm.id).args = {
                    key: value for key, value in arm_args.items() if kept.args.get(key) != value
                }
            else:
                context.code(arm.id).args = dict(arm_args)

    def _remake(
        self,
        context: _Context,
        op_def: Opcode,
        args: dict[str, ir.Value],
        arms: list[tuple[ir.Arm, dict[str, ir.Value]]],
    ) -> None:
        """New code becomes another opcode where it is, so what hangs on it still does."""
        obj = context.code(self.ref)
        if isinstance(obj, ir.Arm) or (isinstance(obj, ir.Block) and len(obj.arms) != len(arms)):
            raise EditError(f"{self.ref}: other inserts add arms to this new block, by hand")
        obj.opcode, obj.args = op_def, args
        if isinstance(obj, ir.Block):
            for mine, (_, arm_args) in zip(obj.arms, arms, strict=True):
                mine.args = dict(arm_args)


@dataclass(frozen=True)
class _Shift(Gesture):
    ref: str
    steps: int

    def change(self, context: _Context) -> None:
        scope = context.home(self.ref)
        old = context.items(scope.ref)
        position = [item.id for item in old].index(self.ref)
        target = position + self.steps
        if not 0 <= target < len(old):
            raise EditError("it is " + ("last" if self.steps > 0 else "first") + " already")
        new = list(old)
        new[position], new[target] = new[target], new[position]
        _arrange(context, scope, old, new, {self.ref})


@dataclass(frozen=True)
class _MoveTo(Gesture):
    ref: str
    place: Place

    def change(self, context: _Context) -> None:
        context.node(self.ref)
        src = context.home(self.ref)
        dst, position = _slot(context, self.place)
        if self.place.ref in context.inside(self.ref):
            raise EditError(f"{self.place.ref} is {self.ref} or inside it")
        old = context.items(src.ref)
        source = [item.id for item in old].index(self.ref)
        item = old[source]
        if src.ref == dst.ref:
            rest = [*old[:source], *old[source + 1 :]]
            position -= position > source
            _arrange(context, src, old, [*rest[:position], item, *rest[position:]], {self.ref})
            return
        there = context.items(dst.ref)
        _arrange(context, src, old, [*old[:source], *old[source + 1 :]])
        _arrange(context, dst, there, [*there[:position], item, *there[position:]], {self.ref})


@dataclass(frozen=True)
class _Wrap(Gesture):
    refs: tuple[str, ...]
    opcode: str
    weights: tuple[int, ...] = ()

    def change(self, context: _Context) -> None:
        if not self.refs:
            raise EditError("select the nodes to wrap")
        scope = context.home(self.refs[0])
        if any(context.scope_of(ref) != scope.ref for ref in self.refs):
            raise EditError("the nodes to wrap are not in one list")
        old = context.items(scope.ref)
        ids = [item.id for item in old]
        positions = sorted(ids.index(ref) for ref in self.refs)
        if positions != list(range(positions[0], positions[0] + len(positions))) or len(
            set(self.refs)
        ) != len(positions):
            raise EditError("the nodes to wrap must follow each other")
        shell, inner = self._shell()
        _arrange(context, inner, [], old[positions[0] : positions[-1] + 1])
        _arrange(
            context, scope, old, [*old[: positions[0]], _Item("", shell), *old[positions[-1] + 1 :]]
        )

    def _shell(self) -> tuple[ir.Block, _Scope]:
        """The new block, empty, and the scope the wrapped nodes go in."""
        if self.weights:
            if sum(self.weights) != cat.DRAW:
                raise EditError(f"weights add up to {sum(self.weights)}, not {cat.DRAW}")
            pick = edit.random([(weight, []) for weight in self.weights])
            return pick, _Scope("", pick.arms[0].body, pick.arms[0])
        node = default_node(self.opcode)
        if not isinstance(node, ir.Block) or node.opcode.shape is not Shape.IF_ELSE:
            raise EditError(f"{self.opcode} is no condition")
        return node, _Scope("", node.head, node)


# ---- arms


def _even(count: int) -> list[int]:
    """`count` weights adding up to a draw, as even as whole numbers go."""
    return [cat.DRAW // count + (index < cat.DRAW % count) for index in range(count)]


def _block(context: _Context, ref: str) -> ir.Block:
    node = context.locate(ref)
    if not isinstance(node, ir.Block):
        raise EditError(f"{ref} is no block")
    return node


def _weights(context: _Context, block: ir.Block, weights: Sequence[int]) -> None:
    for arm, weight in zip(block.arms, weights, strict=True):
        if arm.args.get("weight") != weight:
            _put(context, arm.id, {"weight": weight})


def _own_arms(context: _Context, ref: str, shown: ir.Block) -> ir.Block:
    """The block of new code `ref` is, whose arms are all it shows."""
    own = context.code(ref)
    if not isinstance(own, ir.Block) or len(own.arms) != len(shown.arms):
        raise EditError(f"{ref}: other inserts add arms to this new block, by hand")
    return own


def _fit(block: ir.Block, arms: Sequence[ir.Arm]) -> None:
    """Refuse arms the block cannot have, as building it would."""
    edit.build(block.opcode.name, block.args, head=block.head, arms=arms)


def takes_default(block: ir.Block) -> bool:
    """A switch that has no default yet."""
    return block.opcode.shape is Shape.SWITCH and all(arm.sub != 2 for arm in block.arms)


def _share(context: _Context, block: ir.Block, position: int) -> int:
    """The weight of a new branch at `position` of a pick, and the others made to give it room: half
    of the largest, or an even split where they do not add up to a draw."""
    weights = [arm.args.get("weight") for arm in block.arms]
    ints = [weight for weight in weights if isinstance(weight, int)]
    if len(ints) == len(weights) and sum(ints) == cat.DRAW and max(ints) > 1:
        top = ints.index(max(ints))
        give = ints[top] // 2
        _put(context, block.arms[top].id, {"weight": ints[top] - give})
        return give
    even = _even(len(weights) + 1)
    _weights(context, block, [*even[:position], *even[position + 1 :]])
    return even[position]


@dataclass(frozen=True)
class _AddArm(Gesture):
    block: str
    position: int | None = None
    default: bool = False

    def change(self, context: _Context) -> None:
        block = _block(context, self.block)
        arm, position = self._new(block)
        if not 0 <= position <= len(block.arms):
            raise EditError(f"{self.block} has {len(block.arms)} arms; {position} is out of range")
        if self.block in context.native and self._revive(context, block, arm):
            return
        if block.opcode.shape is Shape.RANDOM:
            arm.args["weight"] = _share(context, block, position)
        if self.block in context.native:
            anchor = (
                Anchor("after", block.arms[position - 1].id)
                if position
                else Anchor("into", block.id, 0)
            )
            context.edit_set.inserts[context.edit_set.new_key()] = Insert(anchor, [], arm)
            return
        own = _own_arms(context, self.block, block)
        arms = [*own.arms[:position], arm, *own.arms[position:]]
        _fit(own, arms)
        own.arms[:] = arms

    def _revive(self, context: _Context, block: ir.Block, arm: ir.Arm) -> bool:
        """An else or default the game has and the edits delete comes back empty. A new arm
        would be put in before the delete runs, beside the one that is going."""
        native = context.native.node(self.block)
        assert isinstance(native, ir.Block)
        for native_arm in native.arms:
            gone = context.edit_set.nodes.get(native_arm.id)
            if (
                gone
                and gone.delete
                and native_arm.sub == arm.sub
                and (block.opcode.shape is Shape.IF_ELSE or native_arm.sub == 2)
            ):
                del context.edit_set.nodes[native_arm.id]
                for kid in native_arm.body:
                    moved = context.edit_set.nodes.get(kid.id)
                    if not (moved and moved.move):  # one that was moved out stays where it is
                        context.edit_set.nodes[kid.id] = NodeEdit(delete=True)
                return True
        return False

    def _new(self, block: ir.Block) -> tuple[ir.Arm, int]:
        op_def = block.opcode
        arms = block.arms
        end = len(arms)
        match op_def.shape:
            case Shape.IF_ELSE:
                if arms:
                    raise EditError(f"{cat.title(block)} has an else already")
                return ir.Arm(1, {}, []), 0
            case Shape.SWITCH:
                dflt = next((position for position, arm in enumerate(arms) if arm.sub == 2), None)
                if self.default:
                    if not takes_default(block):
                        raise EditError(f"{cat.title(block)} has a default already")
                    return ir.Arm(2, {}, []), end
                last = [arm for arm in arms if arm.sub == 1 and arm.args]
                nxt = 0
                if last and isinstance(weight := next(iter(last[-1].args.values())), int):
                    nxt = weight + 1
                arm = _arm(
                    op_def,
                    1,
                    dict.fromkeys((operand.name for operand in operands(op_def.label)), nxt),
                )
                arm_index = (
                    self.position if self.position is not None else end if dflt is None else dflt
                )
                return arm, arm_index
            case Shape.REPEAT | Shape.PLAIN:
                raise EditError(f"{cat.title(block)} has no arms")
            case _:
                arm = _arm(op_def, 1)
                return arm, self.position if self.position is not None else end


@dataclass(frozen=True)
class _RemoveArm(Gesture):
    arm: str

    def change(self, context: _Context) -> None:
        arm = context.locate(self.arm)
        if not isinstance(arm, ir.Arm):
            raise EditError(f"{self.arm} is no arm")
        block = context.blocks[self.arm]
        ids = [x.id for x in block.arms]
        if block.opcode.shape is Shape.RANDOM and len(ids) > 1:
            position = ids.index(self.arm)
            near = block.arms[position - 1 if position else 1]
            weight, near_weight = arm.args.get("weight"), near.args.get("weight")
            if isinstance(weight, int) and isinstance(near_weight, int):
                _put(context, near.id, {"weight": near_weight + weight})
        _clear(context, [self.arm])
        key = self.arm.partition(".")[0]
        if self.arm in context.native:
            pass
        elif (
            self.arm == f"{key}.0"
            and context.edit_set.inserts.get(key)
            and context.edit_set.inserts[key].arm
        ):
            del context.edit_set.inserts[key]  # the arm an insert adds
        else:
            own = _own_arms(context, block.id, block)
            gone = context.code(self.arm)
            arms = [x for x in own.arms if x is not gone]
            _fit(own, arms)
            own.arms[:] = arms
        rest = [arm_id for arm_id in ids if arm_id != self.arm]
        for position, arm_id in enumerate(rest):
            ins = (
                context.edit_set.inserts.get(arm_id.partition(".")[0])
                if arm_id.endswith(".0")
                else None
            )
            if ins and ins.arm is not None and ins.anchor.ref == self.arm:
                ins.anchor = (
                    Anchor("after", rest[position - 1]) if position else Anchor("into", block.id, 0)
                )


# ---- operands


def _operand_list(node: ir.Located, block: ir.Block | None) -> tuple[Operand, ...]:
    match node:
        case ir.Insn():
            return operands(node.opcode.plain_layout(node.args))
        case ir.Block():
            return node.opcode.opener
        case ir.Arm():
            if block is None:
                raise EditError("an arm's operands need its block")
            return operands(block.opcode.layout(node.sub))


def check_operands(
    node: ir.Located, args: Mapping[str, ir.Value], block: ir.Block | None = None
) -> dict[str, ir.Value]:
    """The operands the node would have with `args` set, checked as `edit.modify` checks them.
    A plain opcode whose layout follows its first operand takes the new layout, 0 for what it
    lacks. `block` is an arm's block."""
    if not args:
        raise EditError("nothing to change")
    if isinstance(node, ir.Insn):
        merged = {**node.args, **args}
        names = [operand.name for operand in operands(node.opcode.plain_layout(merged))]
        final = {name: merged.get(name, 0) for name in names}
    else:
        names = [operand.name for operand in _operand_list(node, block)]
        final = {**node.args, **args}
    if extra := sorted(set(args) - set(names)):
        what = (
            node.opcode.name
            if not isinstance(node, ir.Arm) and block is None
            else (block.opcode.name if block else "an arm")
        )
        raise EditError(f"{what} takes {names}, not {extra}")
    match node:
        case ir.Insn():
            edit.build(node.opcode.name, final)
        case ir.Block():
            edit.build(node.opcode.name, final, head=node.head, arms=node.arms)
        case ir.Arm():
            assert block is not None
            edit.build(block.opcode.name, block.args, arms=[ir.Arm(node.sub, final, [])])
    return final


def _put(context: _Context, ref: str, args: Mapping[str, ir.Value]) -> None:
    """Set operands of a node or arm, the game's or new."""
    node = context.locate(ref)
    final = check_operands(
        node, args, context.blocks.get(ref) if isinstance(node, ir.Arm) else None
    )
    if ref in context.native:
        editset.set_args(context.edit_set, context.lift, ref, **final)
    else:
        context.code(ref).args = dict(final)


@dataclass(frozen=True)
class _SetOperands(Gesture):
    ref: str
    args: tuple[tuple[str, ir.Value], ...]

    def change(self, context: _Context) -> None:
        _put(context, self.ref, dict(self.args))


# ---- the combat tables


@dataclass(frozen=True)
class Tables:
    """What the combat tables' gestures work on: the script that is shown, and what its document
    has set."""

    program: ir.Program
    cells: dict[str, ColumnEdit]
    combos: dict[str, tuple[str, ...]]
    situations: Situations
    changes: Mapping[str, Sequence[combat_edit.Share]]
    """What the cells came to in `program`, by column."""
    misfits: Collection[str] = ()
    """The columns in which what is set no longer fits, and the situations that do not."""
    names: Mapping[str, str] = field(default_factory=dict)
    """What the cells call an id of `program`, where that is another name."""
    moves: port_cells.Moves = field(default_factory=dict)
    """The moves of a port's own that a combo can play."""

    def called(self, ref: str) -> str:
        """What the cells call `ref`; a branch they added goes by what it was copied from."""
        shares = (share for column in self.changes.values() for share in column)
        key = next((share.key for share in shares if share.arm == ref), ref)
        return self.names.get(key, key)

    def block(self, ref: str) -> ir.Block:
        index = ir.Index(self.program)
        node = index.node(ref) if ref in index else None
        if not isinstance(node, ir.Block):
            raise EditError("the table is not there any more")
        return node

    def draws(self, column: str, arms: Sequence[str]) -> int:
        """What the branches `arms` take: what is set, which `program` may not have yet, or else
        what it has."""
        edited = self.cells.get(self.called(column), ColumnEdit())
        names = [self.called(arm) for arm in arms]
        if all(name in edited.shares for name in names):
            return sum(edited.shares[name] for name in names)
        return combat_edit.share_of(self.block(column), arms)

    def share(
        self,
        table: str,
        column: str,
        arms: Sequence[str],
        share: int | None,
        said: str,
        instead: str = "",
    ) -> None:
        self.block(table)
        combat_edit.set_share(
            self.program, self.cells, table, column, arms, share, said, self.called, instead
        )

    def fault(self, name: str) -> str:
        """Why the combo `name` cannot be played; empty when it can."""
        _, found = port_cells.steps({name: self.combos[name]}, self.moves)
        return found[0].message if found else ""

    def situation(self, name: str) -> Situation:
        if name not in self.situations:
            raise EditError(f"no situation is called {name}")
        return self.situations[name]

    def free(self, text: str, was: str = "") -> str:
        """The name `text` is for a situation, one that has it at most `was`."""
        ((name, _),) = read_situations({text.strip(): {}}).items()
        if name != was and name in self.situations:
            raise EditError(f"a situation is called {name} already")
        return name

    def forget(self, name: str) -> None:
        """Without the situation `name`, those of its table and what is set in them."""
        for one in (lost := needing(self.situations, [name])):
            del self.situations[one]
        for key in [*self.cells]:
            if not lost.isdisjoint(refs.needs(key)):
                del self.cells[key]

    def change(self, was: str, name: str, when: str) -> None:
        """The situation `was` under another name and test, with what is set in it."""

        def other(one: str) -> str:
            return name if one == was else one

        called = partial(refs.renamed, situation=other)
        found = [*self.situations.items()]
        self.situations.clear()
        for key, one in found:
            test = when if key == was else one.when
            self.situations[other(key)] = dataclasses.replace(one.renamed(called), when=test)
        cells = {called(key): column.renamed(called) for key, column in self.cells.items()}
        self.cells.clear()
        self.cells.update(cells)

    def take_out(self, name: str) -> None:
        """Forget the combo `name`; what it took the place of (`_TakeOver`) comes back."""
        del self.combos[name]
        for key, column in list(self.cells.items()):
            self.cells[key] = rest = column.without(name)
            if not rest.shares:
                del self.cells[key]


@dataclass(frozen=True)
class Shares(Gesture):
    """A gesture on the combat tables alone, which a port's manifest takes too."""

    tables = True

    def change(self, context: _Context) -> None:
        edit_set, found = context.edit_set, misfits_of(context.findings)
        own = edit_set.cells, edit_set.combos, edit_set.tables
        self.put(Tables(context.program, *own, context.shares, found))

    def on_port(self, built: Built, brain: Brain, moves: port_cells.Moves) -> Brain:
        """The `[brain]` of a port after this, whose cells go by the donor's addresses; `built`
        is the splice that is shown, which may have older ones. EditError refuses, as `edit`
        does."""
        cells, out = (combat_edit.columns(brain.cells) for _ in range(2))
        combos, own = (combat_edit.combo_lines(brain.combo) for _ in range(2))
        had, asked = (read_situations(brain.table) for _ in range(2))

        def edits(
            cells: Mapping[str, ColumnEdit],
            combos: Combos,
            situations: Situations,
        ) -> EditSet:
            edit_set = built.edits.copy()
            edit_set.cells = {}
            edit_set.combos, _ = port_cells.steps(combos, moves)
            edit_set.tables = situations
            edit_set.cells = port_cells.placed(built.lift, edit_set, cells)
            return edit_set

        was = built.applied
        if built.edits.tables != had:  # the tables to work on are not those of that splice
            was = editset.apply(built.lift, edits(cells, combos, had))
        names = {node.id: node.origin for node in was.program.nodes() if node.origin}
        misfits = [names.get(one, one) for one in misfits_of(was.findings)]
        self.put(Tables(was.program, out, own, asked, was.shares, misfits, names, moves))
        if (cells, combos, had) == (out, own, asked):
            return brain
        fresh = _changed(had, asked)
        named = {*out} - {*cells}
        named |= {ref for name in fresh for ref in (asked[name].table, asked[name].copied)}
        if not all(map(refs.is_native, named)):
            raise EditError("a port file has no name for it: no address of the donor leads here")
        typed = _typed(cells, out, _changed(combos, own))
        here = {one for one, origin in names.items() if origin in typed} | typed
        _verify(built.lift, was.findings, edits(out, own, asked), self.refused, here, fresh)
        return dataclasses.replace(
            brain,
            cells=combat_edit.column_data(out),
            combo=combat_edit.combo_data(own),
            table=situation_data(asked),
        )

    def put(self, tables: Tables) -> None:
        raise NotImplementedError


_FITS = frozenset({combat_edit.FULL, combat_edit.GONE})
"""What a gesture that sets something in a table must not bring."""


@dataclass(frozen=True)
class _SetShare(Shares):
    table: str
    column: str
    arms: tuple[str, ...]
    share: int | None
    said: str
    step: bool = False
    """`share` is added to what it is now."""
    refused = _FITS

    def put(self, tables: Tables) -> None:
        share = self.share
        if self.step and share is not None:
            now = tables.draws(self.column, self.arms)
            share = min(max(now + share, 0), cat.DRAW)
            if share == now:
                return
        tables.share(self.table, self.column, self.arms, share, self.said)


@dataclass(frozen=True)
class _PutCombo(Shares):
    name: str
    steps: tuple[str, ...]
    was: str = ""
    """What it was called before, when it is no new one."""
    refused = _FITS

    def put(self, tables: Tables) -> None:
        name, was = self.name.strip(), self.was
        if name != was and name in tables.combos:
            raise EditError(f"a combo is called {name} already")
        made = combat_edit.combo_lines({name: list(self.steps)})
        tables.combos.pop(was, None)
        tables.combos.update(made)
        if why := tables.fault(name):
            raise EditError(why)
        same = (one for one, steps in tables.combos.items() if one != name and steps == made[name])
        if other := next(same, ""):
            raise EditError(f"the combo {other} has these steps already")
        for column in tables.cells.values():
            if was in column.shares:
                column.shares[name] = column.shares.pop(was)
            column.given = {arm: name if one == was else one for arm, one in column.given.items()}


Places = tuple[tuple[str, tuple[str, ...], str], ...]
"""Where a combo plays: a column's random, its branches that do, and the words for the column."""


@dataclass(frozen=True)
class _TakeOver(Shares):
    """A new combo in place of one the game has."""

    combo: _PutCombo
    table: str
    columns: Places
    refused = _FITS

    def put(self, tables: Tables) -> None:
        self.combo.put(tables)
        name, changes = self.combo.name.strip(), tables.changes.values()
        added = {share.arm for shares in changes for share in shares if share.key != share.arm}
        played = {column: tables.draws(column, arms) for column, arms, _ in self.columns}
        if not any(played.values()):
            raise EditError("the old one has no chance here any more that this one could take")
        for column, arms, said in self.columns:
            if not (now := played[column]):
                continue
            if own := [arm for arm in arms if arm not in added]:
                tables.share(self.table, column, own, 0, said, name)
            if new := [arm for arm in arms if arm in added]:
                tables.share(self.table, column, new, None, said)
            tables.share(self.table, column, [name], now, said)


@dataclass(frozen=True)
class _DropCombo(Shares):
    name: str
    refused = _FITS

    def put(self, tables: Tables) -> None:
        if self.name not in tables.combos:
            raise EditError(f"no combo is called {self.name}")
        tables.take_out(self.name)


@dataclass(frozen=True)
class _AddSituation(Shares):
    """A table of its own where `when` holds, which starts as what is shown."""

    name: str
    situation: Situation
    """By the ids of what is shown."""
    refused = _FITS

    def put(self, tables: Tables) -> None:
        name, one = tables.free(self.name), self.situation
        for ref in (one.table, one.copied):
            tables.block(ref)
        tables.situations.update(
            read_situations(situation_data({name: one.renamed(tables.called)}))
        )

        def copied(ref: str) -> str:
            return f"{name}/{ref}"

        found = edit.everything(same_tables(tables.program, one.copied))
        for key in {tables.called(node.id) for node in found} & {*tables.cells}:
            tables.cells[copied(key)] = tables.cells[key].renamed(copied)


@dataclass(frozen=True)
class _ChangeSituation(Shares):
    was: str
    name: str
    when: str
    refused = _FITS

    def put(self, tables: Tables) -> None:
        tables.situation(self.was)
        tables.change(self.was, tables.free(self.name, self.was), self.when)


@dataclass(frozen=True)
class _DropSituation(Shares):
    name: str

    def put(self, tables: Tables) -> None:
        tables.situation(self.name)
        tables.forget(self.name)


@dataclass(frozen=True)
class _DropShares(Shares):
    table: str | None
    columns: tuple[str, ...]

    def put(self, tables: Tables) -> None:
        if self.table is None:
            tables.cells.clear()
            tables.situations.clear()
            return
        tables.block(self.table)
        combat_edit.drop_shares(
            tables.program, tables.cells, self.table, self.columns, tables.called
        )
        mine = {tables.called(column) for column in self.columns}
        for name, one in [*tables.situations.items()]:
            if one.cuts and one.table in mine:
                tables.forget(name)


@dataclass(frozen=True)
class _DropMisfits(Shares):
    def put(self, tables: Tables) -> None:
        faulty = [name for name in tables.combos if tables.fault(name)]
        mended = [key for key, one in tables.cells.items() if one.shares.keys() & set(faulty)]
        for name in faulty:
            tables.take_out(name)
        for one in tables.misfits:
            if one in tables.situations:
                tables.forget(one)
            elif one not in mended:
                tables.cells.pop(one, None)


# ---- words


@dataclass(frozen=True)
class _Note(Gesture):
    ref: str
    text: str

    def change(self, context: _Context) -> None:
        known = (
            self.ref in context.routines
            or self.ref in context.edit_set.routines
            or self.ref in context.edit_set.inserts
            or self.ref in context.native
            or self.ref in context.index
        )
        if not known:
            raise _missing(self.ref, "node, insert or routine")
        context.edit_set.notes[self.ref] = self.text.strip()


@dataclass(frozen=True)
class _Rename(Gesture):
    routine: str
    name: str

    def change(self, context: _Context) -> None:
        edit_set, old, new = context.edit_set, self.routine, self.name.strip()
        if old in edit_set.routines:
            _rename_new(context, old, new)
            return
        if old not in context.routines:
            raise EditError(f"no routine {old}")
        if not new or new == old:
            edit_set.names.pop(old, None)
            return
        if "\n" in new or len(new) > _NAME_LIMIT:
            raise EditError(f"a name is one line of at most {_NAME_LIMIT} letters")
        taken = {
            *context.routines,
            *edit_set.routines,
            *(new_name for source, new_name in edit_set.names.items() if source != old),
        }
        if new in taken:
            raise EditError(f"a routine is called {new} already")
        edit_set.names[old] = new


@dataclass(frozen=True)
class _Name(Gesture):
    """A name of the whole file's: a variable's or a distance range's. No row's edits change."""

    table: str
    key: int
    name: str

    def edit(self, brain_file: BrainFile, row: int, lift: ir.Program) -> None:
        new = self.name.strip()
        if "\n" in new or len(new) > _NAME_LIMIT:
            raise EditError(f"a name is one line of at most {_NAME_LIMIT} letters")
        names: dict[int, str] = getattr(brain_file, self.table)
        if new:
            names[self.key] = new
        else:
            names.pop(self.key, None)


def _rename_new(context: _Context, old: str, new: str) -> None:
    """Rename a new routine, which is its name in code: labels, lists and ids follow."""
    edit_set = context.edit_set
    if not new or new in {*context.routines, *edit_set.routines}:
        raise EditError(f"{new!r} is no free name for a routine")

    def translate_ref(ref: str) -> str:
        return new if ref == old else new + ref[len(old) :] if ref.startswith(old + ".") else ref

    def relabel(args: dict[str, ir.Value]) -> None:
        for key, value in args.items():
            if isinstance(value, ir.Sym) and value.label == old:
                args[key] = ir.Sym(new)

    every = [x for body in edit_set.routines.values() for x in edit.everything(body)]
    for ins in edit_set.inserts.values():
        every += edit.everything([ins.arm] if ins.arm is not None else ins.nodes)
    for x in every:
        relabel(x.args)
    for node_edit in edit_set.nodes.values():
        relabel(node_edit.args)
    for combo, steps in edit_set.combos.items():
        for node in (nodes := combat_edit.code(steps)):
            relabel(node.args)
        edit_set.combos[combo] = combat_edit.lines(nodes)
    for list_edit in edit_set.lists.values():
        list_edit.slots = {
            slot_index: new if routine == old else routine
            for slot_index, routine in list_edit.slots.items()
        }
        list_edit.append = [new if routine == old else routine for routine in list_edit.append]
    edit_set.routines = {
        (new if name == old else name): value for name, value in edit_set.routines.items()
    }
    edit_set.rename(translate_ref)


@dataclass(frozen=True)
class _Back(Gesture):
    ref: str

    def change(self, context: _Context) -> None:
        edit_set = context.edit_set
        if self.ref in context.native:
            editset.revert_node(edit_set, context.lift, self.ref)
        elif self.ref in context.routines or self.ref in edit_set.routines:
            editset.revert_routine(edit_set, context.lift, self.ref)
        elif refs.is_made(self.ref):
            raise _missing(self.ref)
        else:
            raise EditError(f"{self.ref} is new code: delete it, or take its insert out")
        _shares_back(context, self.ref)
        _unhang(context)


def _shares_back(context: _Context, ref: str) -> None:
    """Give back the shares set in the code `ref`, on every map that has the table; for a branch
    that only made room, those of its whole column."""
    program, cells = context.program, context.edit_set.cells
    if (block := context.blocks.get(ref)) is not None:
        column = combat_edit.column_of(context.index, block).id
        shares = context.shares.get(column, ())
        if any(share.typed and share.arm == ref for share in shares):
            combat_edit.set_share(program, cells, column, column, [ref], None)
            return
        inside = [column] if any(share.arm == ref for share in shares) else []
    else:
        bodies = [routine.body for routine in program.routines() if routine.name == ref]
        if ref in context.index:
            bodies = [[context.node(ref)]]
        inside = [node.id for body in bodies for node in ir.walk(body)]
    for column in context.shares.keys() & set(inside):
        combat_edit.drop_shares(program, cells, column, [column])


def _unhang(context: _Context) -> None:
    """Drop what hangs on a node a revert took away or put somewhere else: a game node moved in
    goes back to where it was, which may be a deleted place or inside what it was moved into, and
    new code or moves anchored at it have nothing to stand on."""
    edit_set = context.edit_set
    known = {_key(finding) for finding in context.findings}
    while True:
        lost = {
            node_of(finding)
            for finding in _applied(context.lift, edit_set).findings
            if node_of(finding)
            and _key(finding) not in known
            and (
                finding.code == "DOC_ANCHOR"
                or "inside" in finding.message
                or "circle" in finding.message
            )
        }
        gone = False
        for key in lost:
            if key in edit_set.inserts:
                editset.revert_insert(edit_set, key)
                gone = True
            elif key in edit_set.nodes and edit_set.nodes[key].move:
                edit_set.nodes[key].move = None
                gone = True
        if not gone:
            return


@dataclass(frozen=True)
class _RevertInsert(Gesture):
    key: str

    def change(self, context: _Context) -> None:
        if self.key not in context.edit_set.inserts:
            raise EditError(f"no insert {self.key}")
        editset.revert_insert(context.edit_set, self.key)


# ---- constructors


def insert(place: Place, nodes: Sequence[ir.Node], label: str = "Insert") -> Gesture:
    """New nodes at a place; they are copied, so the gesture can be run again."""
    return _Insert(label, place, tuple(nodes))


def insert_entry(place: Place, entry: PaletteEntry, pairs: Pairs | None = None) -> Gesture:
    """The default node of a palette entry at a place."""
    return _Insert(f"Insert {entry.title}", place, (entry.node(pairs),))


def insert_code(place: Place, text: str) -> Gesture:
    """The code `text` says (`parse.nodes`) at a place."""
    try:
        nodes = parse.nodes(text)
    except parse.ParseError as error:
        raise EditError(str(error)) from None
    return _Insert("Insert code", place, tuple(nodes))


def delete(ref: str) -> Gesture:
    """A node with all in it; an arm goes by `remove_arm`."""
    return _Delete("Delete", ref)


def replace(ref: str, opcode: str) -> Gesture:
    """A node by one of another opcode, operands kept where the names match. A block keeps its
    arms and what they hold, and must become a block of its shape."""
    return _Replace(f"Replace with {cat.entry(_lookup_op(opcode)).title}", ref, opcode)


def earlier(ref: str) -> Gesture:
    return _Shift("Earlier", ref, -1)


def later(ref: str) -> Gesture:
    return _Shift("Later", ref, 1)


def move_to(ref: str, place: Place) -> Gesture:
    return _MoveTo("Move", ref, place)


def add_arm(block: str, position: int | None = None, *, default: bool = False) -> Gesture:
    """An arm for a block: a pick's branch (weights stay adding up to a draw), a switch's case
    before its default (`default` adds the default), a range of a bucket or zone. `position` is its
    position among the arms."""
    return _AddArm("Add default" if default else "Add arm", block, position, default)


def add_else(block: str) -> Gesture:
    return _AddArm("Add else", block)


def remove_arm(arm: str) -> Gesture:
    """An arm with all in it; a pick's weight goes to the arm beside it."""
    return _RemoveArm("Remove arm", arm)


def remove_else(arm: str) -> Gesture:
    return _RemoveArm("Remove else", arm)


def wrap_if(refs: Sequence[str], opcode: str) -> Gesture:
    """Nodes that follow each other in one list, inside an if of condition `opcode`."""
    return _Wrap(f"Wrap in {cat.entry(_lookup_op(opcode)).title}", tuple(refs), opcode)


def wrap_pick(refs: Sequence[str], weights: Sequence[int] = (16, 16)) -> Gesture:
    """The same inside a pick whose first branch holds them; the weights add up to 32."""
    return _Wrap("Wrap in Pick", tuple(refs), "random", tuple(weights))


def set_operands(ref: str, args: Mapping[str, ir.Value], label: str = "Set operands") -> Gesture:
    """Operands of a node or arm by name: a move's pair, a call's target (a list index, or the
    label of a new routine), a case's value, a branch's weight."""
    return _SetOperands(label, ref, tuple(args.items()))


def set_pair(ref: str, main: int, sub: int) -> Gesture:
    return set_operands(ref, {"main": main, "sub": sub}, "Set move")


def set_share(
    table: str, column: str, arms: Sequence[str], share: int | None, said: str = ""
) -> Shares:
    """A combo's part of a combat table's column, in draws of 32: of the branches `arms` of the
    random `column`, there and on every map that has the same table; None gives it back to the
    game. `said` names the column in messages."""
    label = "Back to the game's share" if share is None else "Set a share"
    return _SetShare(label, table, column, tuple(arms), share, said)


def step_share(table: str, column: str, arms: Sequence[str], more: int, said: str = "") -> Shares:
    """`set_share` with `more` draws than now."""
    return _SetShare("Set a share", table, column, tuple(arms), more, said, step=True)


def put_combo(name: str, steps: Sequence[str], was: str = "") -> Shares:
    """A combo of the modder's own, to be given a share: its steps as `combat_edit.code` takes
    them, a port's own moves by name. `was` is the one that it changes."""
    return _PutCombo("Change a combo" if was else "New combo", name, tuple(steps), was)


def take_over(
    name: str, steps: Sequence[str], table: str, columns: Sequence[tuple[str, Sequence[str], str]]
) -> Shares:
    """A new combo with the draws of one that the game has in `table`, which goes to 0: by the
    random of each column, the old one's branches and the words for the column."""
    label = "Change a combo"
    there = tuple((column, tuple(arms), said) for column, arms, said in columns)
    return _TakeOver(label, _PutCombo(label, name, tuple(steps)), table, there)


def drop_combo(name: str) -> Shares:
    """Without a combo of the modder's own, in every table; what it took over comes back."""
    return _DropCombo("Remove a combo", name)


def add_situation(name: str, table: str, when: str) -> Shares:
    """A copy of a combat table for where the test `when` holds (`situations`)."""
    return _AddSituation("New situation", name, Situation(table, when))


def split_column(name: str, column: str, when: str, like: str = "") -> Shares:
    """A second part of the column `column` for the distances where `when` holds, which starts as
    the column `like`, or as it is."""
    return _AddSituation("Split a column", name, Situation(column, when, like))


def join_column(name: str) -> Shares:
    """Without the split `name` and what is set in the part it made."""
    return _DropSituation("Join two columns", name)


def change_situation(was: str, name: str, when: str) -> Shares:
    """The situation `was` under another name or test, with all that is set in its table."""
    return _ChangeSituation("Change a situation", was, name, when)


def drop_situation(name: str) -> Shares:
    """Without the table of a situation, and without those made from it."""
    return _DropSituation("Remove a situation", name)


def drop_shares(table: str | None = None, columns: Sequence[str] = ()) -> Shares:
    """The game's own shares for the `columns` of a combat table, or for every table."""
    label = "Back to the game's table" if table else "Back to the game's tables"
    return _DropShares(label, table, tuple(columns))


def misfits_of(findings: Iterable[Finding]) -> dict[str, str]:
    """What is set in a combat table and has no place there: the message by column."""
    codes = (combat_edit.GONE, combat_edit.FULL)
    return {
        node_of(finding) or finding.message: finding.message
        for finding in findings
        if finding.code in codes
    }


def stalls_of(findings: Iterable[Finding]) -> frozenset[str]:
    """The nodes where the script can start again with no move played."""
    nodes = (node_of(finding) for finding in findings if finding.code == "RESTART_LOOP")
    return frozenset(filter(None, nodes))


def drop_misfits() -> Shares:
    """Without the shares that fit no more."""
    return _DropMisfits("Remove what does not fit")


def set_note(ref: str, text: str) -> Gesture:
    """A note on a node, arm, insert (`u<k>`) or routine; blank takes it away."""
    return _Note("Note", ref, text)


def name_var(var: int, name: str) -> Gesture:
    """Names script variable `var` (1 to 9) in the whole file; blank takes the name away."""
    return _Name("Name variable", "vars", var, name)


def name_range(key: int, name: str) -> Gesture:
    """Names a distance range (1 to 4, `catalogue.BEYOND` past them) in the whole file."""
    return _Name("Name distance range", "ranges", key, name)


def rename_routine(routine: str, name: str) -> Gesture:
    """A routine's display name, blank for the game's own. A new routine's name is its name in
    code, which labels, lists and ids follow."""
    return _Rename("Rename", routine, name)


def back_to_game(ref: str) -> Gesture:
    """A node or routine as the game has it: its edits, and the new code and moves anchored in
    it, are gone; a new routine goes away."""
    return _Back(BACK, ref)


def revert_insert(key: str) -> Gesture:
    """An insert, with what is anchored in it."""
    return _RevertInsert("Remove insert", key)


# ---- the palette


@dataclass(frozen=True, eq=False)
class PaletteEntry:
    """An opcode in the picker; one object per entry, compared by identity."""

    entry: cat.Entry
    group: str

    @property
    def opcode(self) -> str:
        return self.entry.name

    @property
    def title(self) -> str:
        return self.entry.title

    @property
    def meaning(self) -> str:
        return self.entry.meaning

    @property
    def theme(self) -> str:
        """What the catalogue files it under (`Hunter`, `Timer`), to sort a long group by."""
        return self.entry.group

    def node(self, pairs: Pairs | None = None) -> ir.Node:
        """A new node of it, valid as it stands."""
        return default_node(self.entry, pairs)


_GROUPS: Mapping[str, tuple[cat.Kind, ...]] = {
    "Moves": (cat.Kind.MOVE,),
    "Conditions": (cat.Kind.CONDITION,),
    "Switch": (cat.Kind.SWITCH,),
    "Pick one": (cat.Kind.PICK,),
    "Flow": (cat.Kind.CALL, cat.Kind.JUMP, cat.Kind.END, cat.Kind.REPEAT),
    "Other": (cat.Kind.TARGET, cat.Kind.VAR, cat.Kind.OPERATION),
}
PALETTE: Mapping[str, tuple[PaletteEntry, ...]] = {
    group: tuple(
        PaletteEntry(entry, group)
        for kind in kinds
        for entry in cat.entries(kind)
        if entry.opcode.code != walk.SHORT
    )
    for group, kinds in _GROUPS.items()
}
"""The catalogue's opcodes by what a picker groups them under, in opcode order; each is in one
group. New code cannot use the one opcode the game's scan steps wrongly (`walk.SHORT`)."""


# ---- the bar


@dataclass(frozen=True)
class Choice:
    value: ir.Value | tuple[int, int]
    """The operand's value; a pair for a move."""
    text: str


@dataclass(frozen=True)
class Control:
    """An operand a bar edits."""

    name: str
    label: str
    meaning: str
    value: ir.Value
    text: str
    low: int
    high: int
    choices: tuple[Choice, ...] = ()
    """What to offer; none for a plain number."""


@dataclass(frozen=True)
class Bar:
    """What the bar offers for a selected node or arm."""

    ref: str
    title: str
    controls: tuple[Control, ...]
    pairs: tuple[Choice, ...]
    """For a node with a move pair: the pairs the labels name, the current one first."""
    swaps: tuple[cat.Entry, ...]
    """Opcodes it can become with every operand kept."""

    def control(self, name: str) -> Control:
        try:
            return next(control for control in self.controls if control.name == name)
        except StopIteration:
            raise EditError(f"{self.title} has no operand {name}") from None

    def set(self, name: str, value: ir.Value) -> Gesture:
        control = self.control(name)
        return set_operands(self.ref, {name: value}, f"Set {control.label}")

    def pair(self, main: int, sub: int) -> Gesture:
        return set_pair(self.ref, main, sub)

    def swap(self, opcode: str) -> Gesture:
        if all(entry.name != opcode for entry in self.swaps):
            raise EditError(f"{self.title} cannot become {opcode} with its operands kept")
        return replace(self.ref, opcode)


def _range(operand: Operand) -> tuple[int, int]:
    bits = 8 * operand.size
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if operand.signed else (0, (1 << bits) - 1)


def _targets(
    operand: Operand,
    args: Mapping[str, ir.Value],
    program: ir.Program,
    header: str,
    names: Mapping[str, str],
    fresh: Collection[str],
) -> tuple[Choice, ...]:
    """The entries of the list an operand indexes, under the header; the new routines too."""
    found_header = next(
        found_header for found_header in program.headers() if found_header.name == header
    )
    table = args.get("table", 0)
    if operand.ref == "deep":
        field = FIRST_DEEP + table if isinstance(table, int) else -1
    else:
        field = LISTS[operand.ref] if operand.ref else -1
    entry = found_header.fields[field] if 0 <= field < len(found_header.fields) else None
    found = program.tables().get(entry) if isinstance(entry, str) else None
    out = []
    for position, slot_ref in enumerate(found.slots if found else []):
        if slot_ref is None:
            what = "empty"
        elif isinstance(slot_ref, ir.External):
            what = "outside the program"
        else:
            what = names.get(slot_ref, slot_ref)
        out.append(Choice(position, f"{position}  {what}"))
    if field >= 0 and slot(field).kind != "data" and operand.name != "stages":
        out += [Choice(ir.Sym(name), f"@{name}  new routine") for name in sorted(fresh)]
    return tuple(out)


def _control(
    node: ir.Located,
    field: cat.Field,
    operand: Operand,
    info: cat.OperandInfo,
    program: ir.Program,
    header: str,
    words: cat.Words,
    fresh: Collection[str],
) -> Control:
    choices: tuple[Choice, ...] = ()
    if operand.ref is not None:
        choices = _targets(operand, node.args, program, header, words.routines, fresh)
    elif info.words:
        choices = tuple(Choice(value, f"{value}  {word}") for value, word in info.words.items())
    elif info.fmt is cat.Fmt.VAR:
        choices = tuple(
            Choice(variable, f"{variable}  {words.var(variable)}")
            for variable in range(cat.VARS + 1)
        )
    elif info.fmt is cat.Fmt.SECTION:
        near = set(words.maps.get(field.value, ())) if isinstance(field.value, int) else set()
        areas = sorted(area for area, rows in words.maps.items() if near & set(rows))
        listed = [*areas, *([field.value] if isinstance(field.value, int) and not areas else [])]
        choices = (
            Choice(cat.ANY, words.area(cat.ANY)),
            *(Choice(area, f"{area}  {words.area(area)}") for area in listed if area != cat.ANY),
        )
    elif info.fmt is cat.Fmt.MAP:
        rows = sorted({row for map_rows in words.maps.values() for row in map_rows})
        choices = tuple(Choice(row, f"{row}  {row_name(row)}") for row in rows)
    elif info.fmt is cat.Fmt.APPLY:
        choices = (Choice(0, "apply"), Choice(1, "no-op"))
    elif info.fmt is cat.Fmt.END:
        choices = tuple(Choice(kind, info.title) for kind, info in cat.END_KIND_INFO.items())
    low, high = _range(operand)
    return Control(
        field.name, field.label, field.meaning, field.value, field.text, low, high, choices
    )


def bar(
    node: ir.Located,
    program: ir.Program,
    *,
    block: ir.Block | None = None,
    header: str | None = None,
    words: cat.Words = cat.NO_WORDS,
    fresh: Collection[str] = (),
) -> Bar:
    """The bar of a node or arm of `program` (the program the edits make, so its ids are the
    gestures'). `block` is an arm's block; `header` the one whose lists name the routines, by
    default the one most map types run; `words` the names of pairs, routines, variables and
    areas; `fresh` the names of new routines, offered as call targets."""
    shown = brain.pick_header(program, header)
    if isinstance(node, ir.Arm):
        if block is None:
            raise EditError("an arm's bar needs its block")
        fields, layout = (
            cat.arm_operands(block, node, words),
            operands(block.opcode.layout(node.sub)),
        )
        entry, title = cat.entry(block.opcode), f"{cat.title(block)} arm"
    else:
        fields, layout = cat.operands(node, words), _operand_list(node, None)
        entry, title = cat.entry(node.opcode), cat.title(node)
    controls = tuple(
        _control(node, field, operand, entry.info(field.name), program, shown, words, fresh)
        for field, operand in zip(fields, layout, strict=True)
    )
    named: tuple[Choice, ...] = ()
    main, sub = node.args.get("main"), node.args.get("sub")
    pairs = words.pairs
    if isinstance(main, int) and isinstance(sub, int):
        listed = [pair for pair in sorted(pairs) if pair != (main, sub)]
        named = tuple(Choice(pair, cat.pair_text(*pair, pairs)) for pair in [(main, sub), *listed])
    swaps: tuple[cat.Entry, ...] = ()
    if not isinstance(node, ir.Arm):
        operand = node.opcode
        swaps = tuple(
            entry
            for entry in cat.entries(cat.kind_of(node))
            if entry.opcode is not operand
            and (entry.opcode.shape, entry.opcode.args, entry.opcode.label, entry.opcode.flow)
            == (operand.shape, operand.args, operand.label, operand.flow)
        )
    return Bar(node.id, title, controls, named, swaps)
