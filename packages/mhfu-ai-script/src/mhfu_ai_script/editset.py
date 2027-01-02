# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""One species row's changes against its lifted native script, as data, and what they make of
the program.

    es = EditSet.from_lift(lift)                       # no changes yet; `build` is the lift's sha1
    set_args(es, lift, nid, sub=2)              # an operand of a native node, by its id
    es.node(nid).delete = True                  # or bypass, move, arm order
    es.inserts["u1"] = Insert(Anchor("after", nid), [edit.insn("enter", 3, 0, 0)])
    got = apply(lift, es)                       # Applied: program, findings
    img = asm.assemble(got.program)             # resolved: ready to assemble and check

An edit set never holds the brain, only what differs from the game's. Native nodes are named by
the lift's ids (`{row}:{pc:08X}`); new code is IR nodes, each insert under a key `u<k>`, and
`apply` names them `u<k>.<i>` in source order (`name.<i>` inside a new routine), so an anchor can
name a node of another insert. Applying never changes the edit set or the lift: the program
shares every routine, list and header the edits leave alone with the lift, so treat it as
read-only.

`apply` runs in a fixed order: build check, new routines, opcode swaps, operands, arm order, then
moves and inserts together, bypasses, deletes, cells (`combat_edit`), lists and forks, labels.
Moves and inserts go each after the one it is anchored in, so a game node can be moved before,
after or into new code (`u<k>.<i>`, a new routine's node), and an insert can sit beside a game node
that has moved; otherwise the moves go first, in the order of their ids, then the inserts by key. A
bad or removed anchor, or edits that cannot go together, is a Finding (`DOC_ANCHOR`,
`DOC_CONFLICT`) and leaves the rest applied; so do cells that no longer fit, a warning (`CELL_GONE`,
`CELL_FULL`). A build that is not the lift's refuses everything (`DOC_BUILD`). Names and notes are
for display and change no bytes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from mhfu.findings import Finding

from mhfu_ai_script import combat_edit, doc, edit, ir, refs, situations, source
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.combat_edit import ColumnEdit, Share
from mhfu_ai_script.doc import DocError, Plain
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.opcodes import BY_NAME, FIRST_DEEP, LISTS, Opcode, Operand, operands
from mhfu_ai_script.situations import Situations

__all__ = [
    "NOTHING",
    "Anchor",
    "Applied",
    "DocError",
    "EditSet",
    "Insert",
    "ListEdit",
    "NodeEdit",
    "apply",
    "equal",
    "is_empty",
    "list_field",
    "revert_insert",
    "revert_node",
    "revert_routine",
    "set_args",
    "set_arms",
]

NOTHING = "none"
"""A bypass that keeps no branch."""
KINDS = ("before", "after", "into")
_NATIVE = re.compile(r"(\d+):([0-9A-F]{8})")
_KEY = re.compile(r"u(\d+)")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEEP = re.compile(r"deep(\d+)")

Code = Callable[[Sequence[ir.Node]], str]
"""Writes nodes as code text, for a document that keeps them as source."""
Parse = Callable[[str], list[ir.Node]]


# ---- the model


@dataclass(frozen=True)
class Anchor:
    """Where nodes go: before or after the node `ref` (an arm: the start or end of its body),
    or into the list `ref` names (a routine, a block's head or an arm) at `position`, by default
    the end."""

    kind: str
    ref: str
    position: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise EditError(f"an anchor is before, after or into, not {self.kind!r}")
        if self.position is not None and (self.kind != "into" or self.position < 0):
            raise EditError("only into takes a position, from 0")


@dataclass
class NodeEdit:
    """What is done to one native node, block opener or arm."""

    args: dict[str, ir.Value] = field(default_factory=dict)
    """The operands that differ from the game's."""
    delete: bool = False
    bypass: str | None = None
    """Replace a block by its `then`, its `else`, the arm with this id, or by `NOTHING`."""
    move: Anchor | None = None
    arms: list[str] | None = None
    """A block's native arms, in the order wanted."""
    opcode: str | None = None
    """The mnemonic the node becomes, in place: a block keeps its arms and what is in them, an
    instruction the operands whose names the new opcode has. `args` give what it lacks; so do the
    edits of its arms, for a block whose arms take other operands."""

    def is_empty(self) -> bool:
        return not (
            self.args
            or self.delete
            or self.bypass is not None
            or self.move
            or self.arms is not None
            or self.opcode is not None
        )

    def copy(self) -> NodeEdit:
        arms = None if self.arms is None else list(self.arms)
        return NodeEdit(dict(self.args), self.delete, self.bypass, self.move, arms, self.opcode)


@dataclass
class Insert:
    """New code: `nodes`, or an `arm` of a block, whose body is the code."""

    anchor: Anchor
    nodes: list[ir.Node] = field(default_factory=list)
    arm: ir.Arm | None = None

    def copy(self) -> Insert:
        arm = None if self.arm is None else edit.copy_arm(self.arm)
        return Insert(self.anchor, edit.copy(self.nodes), arm)


@dataclass
class ListEdit:
    """Changes to one header's list: slots set, entries appended, the list forked first."""

    slots: dict[int, ir.Entry] = field(default_factory=dict)
    append: list[ir.Entry] = field(default_factory=list)
    fork: bool = False
    """Give the header its own copy of the list, so the headers that shared it keep theirs; an
    empty one where it has none."""

    def is_empty(self) -> bool:
        return not (self.slots or self.append or self.fork)

    def copy(self) -> ListEdit:
        return ListEdit(dict(self.slots), list(self.append), self.fork)


@dataclass
class EditSet:
    row: int
    build: str
    """The sha1 of the lift the edits are against; another build refuses them."""
    also: list[int] = field(default_factory=list)
    """Rows with the same region, to which the edits apply as they are."""
    nodes: dict[str, NodeEdit] = field(default_factory=dict)
    """By the id of a native node, block opener or arm."""
    inserts: dict[str, Insert] = field(default_factory=dict)
    """By key, `u<k>`."""
    routines: dict[str, list[ir.Node]] = field(default_factory=dict)
    """New routines, by name; code reaches them by label."""
    lists: dict[str, ListEdit] = field(default_factory=dict)
    """By `<header>.<list>`: `h0.call`, `h1.int_0x20`, `h0.deep2`."""
    names: dict[str, str] = field(default_factory=dict)
    """A display name for a native routine."""
    notes: dict[str, str] = field(default_factory=dict)
    """A note on a node, an insert or a routine."""
    combos: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Combos of the modder's own, by name: a line for each step."""
    cells: dict[str, ColumnEdit] = field(default_factory=dict)
    """What is set in the combat tables, by the id of a column's random."""
    tables: Situations = field(default_factory=Situations)
    """Copies of combat tables for a situation, by its name; the first is asked first."""

    @classmethod
    def from_lift(cls, lift: ir.Program) -> EditSet:
        """An edit set with no edits for `lift`."""
        return cls(lift.row, lift.sha1)

    def node(self, nid: str) -> NodeEdit:
        """The edits on a node, made when there are none."""
        return self.nodes.setdefault(nid, NodeEdit())

    def new_key(self) -> str:
        """An insert key no insert has: one past the highest."""
        used = (int(match[1]) for key in self.inserts if (match := _KEY.fullmatch(key)))
        return f"u{max(used, default=0) + 1}"

    def copy(self) -> EditSet:
        return EditSet(
            self.row,
            self.build,
            list(self.also),
            {key: value.copy() for key, value in self.nodes.items()},
            {key: value.copy() for key, value in self.inserts.items()},
            {key: edit.copy(value) for key, value in self.routines.items()},
            {key: value.copy() for key, value in self.lists.items()},
            dict(self.names),
            dict(self.notes),
            dict(self.combos),
            {key: value.copy() for key, value in self.cells.items()},
            self.tables.copy(),
        )

    def prune(self) -> EditSet:
        """Drop what changes nothing: empty edits and blank texts. In place; itself."""
        self.nodes = {key: value for key, value in self.nodes.items() if not value.is_empty()}
        self.lists = {key: value for key, value in self.lists.items() if not value.is_empty()}
        self.names = {key: value for key, value in self.names.items() if value}
        self.notes = {key: value for key, value in self.notes.items() if value}
        self.cells = {key: value for key, value in self.cells.items() if value.shares}
        return self

    def is_empty(self) -> bool:
        """Whether it builds the game's own bytes: names, notes and combos change none."""
        return not (
            any(not value.is_empty() for value in self.nodes.values())
            or self.inserts
            or self.routines
            or any(not value.is_empty() for value in self.lists.values())
            or any(value.shares for value in self.cells.values())
            or self.tables
        )

    def is_blank(self) -> bool:
        """Whether there is nothing in it to keep."""
        return self.is_empty() and not (self.names or self.notes or self.combos)

    def to_data(self, code: Code | None = None) -> Plain:
        """Plain dicts, lists, strings and ints, ready for TOML; the row is the document's key.
        New code is nodes as tables, or source text where `code` writes it."""
        return _to_data(self, code)

    @classmethod
    def from_data(cls, row: int, data: Any, parse: Parse | None = None) -> EditSet:
        """The edit set `to_data` wrote, code as tables or, with `parse`, as source text. A
        DocError names what is wrong."""
        return _from_data(row, data, parse)

    def rename(self, name: Callable[[str], str]) -> None:
        """Every node the edits name, by what `name` makes of its id; one in a situation's copy
        goes with the one it is of."""

        def ref_of(ref: str) -> str:
            return refs.renamed(ref, name)

        def anchor(old: Anchor) -> Anchor:
            return Anchor(old.kind, name(old.ref), old.position)

        for ins in self.inserts.values():
            ins.anchor = anchor(ins.anchor)
        for node_edit in self.nodes.values():
            if node_edit.move is not None:
                node_edit.move = anchor(node_edit.move)
            if node_edit.bypass is not None:
                node_edit.bypass = name(node_edit.bypass)
            if node_edit.arms is not None:
                node_edit.arms = [name(arm_id) for arm_id in node_edit.arms]
        self.nodes = {name(key): value for key, value in self.nodes.items()}
        self.notes = {name(key): value for key, value in self.notes.items()}
        self.cells = {ref_of(key): column.renamed(ref_of) for key, column in self.cells.items()}
        self.tables = Situations((key, one.renamed(ref_of)) for key, one in self.tables.items())

    def retarget(self, row: int) -> EditSet:
        """The edits as another row of the same region has them: native ids carry the row."""

        def rid(text: str) -> str:
            match = _NATIVE.fullmatch(text)
            return f"{row}:{match[2]}" if match else text

        out = self.copy()
        out.row, out.also = row, []
        out.rename(rid)
        return out


def equal(left: EditSet, right: EditSet) -> bool:
    """Whether two edit sets make the same program: the same after dropping empty edits."""
    return left.copy().prune() == right.copy().prune()


def is_empty(edit_set: EditSet) -> bool:
    return edit_set.is_empty()


# ---- gestures: the normal form


def _native(lift: ir.Program, nid: str) -> tuple[ir.Index, ir.Located]:
    index = ir.Index(lift)
    try:
        return index, index.node(nid)
    except KeyError:
        raise EditError(f"no node {nid} in row {lift.row}") from None


def set_args(es: EditSet, lift: ir.Program, nid: str, /, **args: ir.Value) -> None:
    """Set operands of a native node: a value the game has is not kept, and a node with nothing
    left to change drops out. For a node that becomes another opcode, the operands are that
    opcode's."""
    _, native_node = _native(lift, nid)
    node_edit = es.node(nid)
    for name, value in args.items():
        if native_node.args.get(name) == value:
            node_edit.args.pop(name, None)
        else:
            node_edit.args[name] = value
    if (
        isinstance(native_node, ir.Insn) and node_edit.args
    ):  # a new kind of set_target has other operands
        opcode = BY_NAME.get(node_edit.opcode or "", native_node.opcode)
        names = {
            operand.name
            for operand in operands(opcode.plain_layout({**native_node.args, **node_edit.args}))
        }
        node_edit.args = {name: value for name, value in node_edit.args.items() if name in names}
    if node_edit.is_empty():
        del es.nodes[nid]


def set_arms(edit_set: EditSet, lift: ir.Program, nid: str, order: Sequence[str]) -> None:
    """Set the order of a block's native arms; the game's own order is no edit."""
    _, block = _native(lift, nid)
    if not isinstance(block, ir.Block):
        raise EditError(f"{nid} is no block")
    node_edit = edit_set.node(nid)
    node_edit.arms = None if list(order) == [arm.id for arm in block.arms] else list(order)
    if node_edit.is_empty():
        del edit_set.nodes[nid]


def _owner(ref: str) -> str:
    """The key of the insert or the name of the new routine a new id belongs to."""
    return refs.base(ref).partition(".")[0] if "." in ref else ""


def forget(
    edit_set: EditSet, back: Collection[str], gone: Callable[[str], bool] = lambda ref: False
) -> None:
    """Drop what is set in the combat tables of code that goes `back` to the game's, and of new
    code that is `gone` in every copy. A situation goes with its table, and what is set in it."""
    off = {
        name
        for name, one in edit_set.tables.items()
        if any(ref in back or gone(ref) for ref in map(refs.base, (one.table, one.copied)))
    }
    for name in (lost := situations.needing(edit_set.tables, off)):
        del edit_set.tables[name]
    edit_set.cells = {
        pick: column.renamed(lambda key: None if gone(refs.base(key)) else key)
        for pick, column in edit_set.cells.items()
        if pick not in back and not gone(refs.base(pick)) and lost.isdisjoint(refs.needs(pick))
    }


def _drop(edit_set: EditSet, ids: set[str], names: set[str], gone: set[str]) -> None:
    """Remove every edit on `ids`, every insert and move anchored at them or at `names`, and
    what hangs on those in turn. `gone` holds inserts and new routines already removed."""

    def anchored(edit_anchor: Anchor) -> bool:
        return edit_anchor.ref in ids or edit_anchor.ref in names or _owner(edit_anchor.ref) in gone

    for nid in [node_id for node_id in edit_set.nodes if node_id in ids]:
        del edit_set.nodes[nid]
    while True:
        lost = [key for key, ins in edit_set.inserts.items() if anchored(ins.anchor)]
        moved = [
            key
            for key, node_edit in edit_set.nodes.items()
            if node_edit.move and anchored(node_edit.move)
        ]
        for key in lost:
            del edit_set.inserts[key]
            gone.add(key)
        for key in moved:
            edit_set.nodes[key].move = None
        if not (lost or moved):
            break
    forget(edit_set, ids, lambda ref: _owner(ref) in gone)
    drop = ids | names
    edit_set.notes = {
        key: note
        for key, note in edit_set.notes.items()
        if key not in drop and key not in gone and _owner(key) not in gone
    }
    edit_set.prune()


def _subtree(lift: ir.Program, nid: str) -> set[str]:
    _, native_node = _native(lift, nid)
    return {x.id for x in edit.everything([native_node]) if x.id}


def revert_insert(edit_set: EditSet, key: str) -> None:
    """Take an insert out, and the inserts and moves anchored in it."""
    edit_set.inserts.pop(key, None)
    _drop(edit_set, set(), set(), {key})


def revert_node(edit_set: EditSet, lift: ir.Program, nid: str) -> None:
    """Back to the game's for a node and all that is in it: its edits, and the inserts and moves
    anchored there."""
    _drop(edit_set, _subtree(lift, nid), set(), set())


def revert_routine(edit_set: EditSet, lift: ir.Program, name: str) -> None:
    """Back to the game's for a routine: the edits of its nodes, the inserts and moves anchored
    in it, its name and notes; for a new routine, the routine itself and what names it."""
    if name in edit_set.routines:
        del edit_set.routines[name]
        for list_edit in edit_set.lists.values():
            list_edit.slots = {
                slot_index: entry for slot_index, entry in list_edit.slots.items() if entry != name
            }
            list_edit.append = [entry for entry in list_edit.append if entry != name]
        _drop(edit_set, set(), {name}, {name})
    else:
        try:
            routine = next(routine for routine in lift.routines() if routine.name == name)
        except StopIteration:
            raise EditError(f"no routine {name} in row {lift.row}") from None
        _drop(edit_set, {x.id for x in ir.walk(routine.body) if x.id}, {name}, set())
    edit_set.names.pop(name, None)
    edit_set.prune()


# ---- as data


def _value_data(value: ir.Value) -> int | str:
    return f"@{value.label}" if isinstance(value, ir.Sym) else value


def _value(what: str, value: Any) -> ir.Value:
    if isinstance(value, str):
        if len(value) < 2 or value[0] != "@":
            raise DocError(f"{what}: {value!r} is no operand")
        return ir.Sym(value[1:])
    return doc.number(what, value)


def _args_data(args: Mapping[str, ir.Value]) -> Plain:
    return {name: _value_data(value) for name, value in args.items()}


def _args(what: str, data: Any) -> dict[str, ir.Value]:
    return {name: _value(f"{what} {name}", value) for name, value in doc.table(what, data).items()}


def _entry(what: str, value: Any) -> ir.Entry:
    text = doc.text(what, value)
    if text == "-":
        return None
    if text.startswith("extern "):
        try:
            return ir.External(int(text[7:], 0))
        except ValueError:
            raise DocError(f"{what}: {text!r} is no address") from None
    return text


def _node_data(node: ir.Node) -> Plain:
    plain: Plain = {"op": node.opcode.name}
    if node.args:
        plain["args"] = _args_data(node.args)
    if node.origin:
        plain["origin"] = node.origin
    if isinstance(node, ir.Block):
        if node.head:
            plain["head"] = [_node_data(x) for x in node.head]
        if node.arms:
            plain["arms"] = [_arm_data(arm, True) for arm in node.arms]
    return plain


def _arm_data(arm: ir.Arm, body: bool) -> Plain:
    plain: Plain = {}
    if arm.sub != 1:
        plain["sub"] = arm.sub
    if arm.args:
        plain["args"] = _args_data(arm.args)
    if arm.origin:
        plain["origin"] = arm.origin
    if body and arm.body:
        plain["body"] = [_node_data(x) for x in arm.body]
    return plain


def _node(data: Any) -> ir.Node:
    data = doc.table("a node", data, ("op", "args", "origin", "head", "arms"))
    name = doc.text("a node's op", data.get("op"))
    head = [_node(x) for x in doc.items(f"{name} head", data.get("head", []))]
    arms = [_arm(x) for x in doc.items(f"{name} arms", data.get("arms", []))]
    try:
        node = edit.build(name, _args(name, data.get("args", {})), head=head, arms=arms)
    except DocError:
        raise
    except EditError as error:
        raise DocError(str(error)) from None
    if "origin" in data:
        node.origin = doc.text(f"{name} origin", data["origin"])
    return node


def _arm(data: Any) -> ir.Arm:
    data = doc.table("an arm", data, ("sub", "args", "origin", "body"))
    body = [_node(x) for x in doc.items("an arm's body", data.get("body", []))]
    origin = doc.text("an arm's origin", data["origin"]) if "origin" in data else None
    sub = doc.number("an arm's sub", data.get("sub", 1))
    return ir.Arm(sub, _args("an arm", data.get("args", {})), body, origin=origin)


def _code_data(nodes: Sequence[ir.Node], code: Code | None) -> str | list[Plain]:
    return code(nodes) if code else [_node_data(node) for node in nodes]


def _code(what: str, value: Any, parse: Parse | None) -> list[ir.Node]:
    if isinstance(value, str):
        if parse is None:
            raise DocError(f"{what} is code text, and nothing reads it")
        return parse(value)
    return [_node(x) for x in doc.items(what, value)]


def _anchor_data(anchor: Anchor) -> Plain:
    return {anchor.kind: anchor.ref} | ({} if anchor.position is None else {"at": anchor.position})


def _anchor(what: str, data: Plain) -> Anchor:
    kinds = [kind for kind in KINDS if kind in data]
    if len(kinds) != 1:
        raise DocError(f"{what} needs one of before, after, into")
    position = doc.number(f"{what} at", data["at"]) if "at" in data else None
    try:
        return Anchor(kinds[0], doc.text(f"{what} {kinds[0]}", data[kinds[0]]), position)
    except DocError:
        raise
    except EditError as error:
        raise DocError(f"{what}: {error}") from None


def list_field(name: str) -> int | None:
    """The header field a list is called by (`call`, `deep2`); None for a name that is none."""
    if name in LISTS:
        return LISTS[name]
    match = _DEEP.fullmatch(name)
    return FIRST_DEEP + int(match[1]) if match else None


def _list_key(what: str, key: str) -> tuple[str, int]:
    header, _, name = key.partition(".")
    field_ = list_field(name)
    if not _NAME.fullmatch(header) or field_ is None:
        raise DocError(f"{what} {key!r} is no header.list")
    return header, field_


def _to_data(edit_set: EditSet, code: Code | None) -> Plain:
    out: Plain = {"build": edit_set.build}
    if edit_set.also:
        out["also"] = list(edit_set.also)
    nodes: Plain = {}
    for nid, node_edit in sorted(edit_set.nodes.items()):
        plain: Plain = {}
        if node_edit.opcode is not None:
            plain["op"] = node_edit.opcode
        if node_edit.args:
            plain["args"] = _args_data(node_edit.args)
        if node_edit.delete:
            plain["delete"] = True
        if node_edit.bypass is not None:
            plain["bypass"] = node_edit.bypass
        if node_edit.move:
            plain["move"] = _anchor_data(node_edit.move)
        if node_edit.arms is not None:
            plain["arms"] = list(node_edit.arms)
        if plain:
            nodes[nid] = plain
    inserts: Plain = {}
    for key, ins in sorted(edit_set.inserts.items(), key=lambda entry: _number(entry[0])):
        plain = _anchor_data(ins.anchor)
        if ins.arm is not None:
            plain["arm"] = _arm_data(ins.arm, False)
        plain["code"] = _code_data(ins.arm.body if ins.arm else ins.nodes, code)
        inserts[key] = plain
    lists: Plain = {}
    for key, list_edit in sorted(edit_set.lists.items()):
        plain = {}
        if list_edit.fork:
            plain["fork"] = True
        if list_edit.slots:
            plain["set"] = {
                str(slot_index): source.entry_text(entry)
                for slot_index, entry in sorted(list_edit.slots.items())
            }
        if list_edit.append:
            plain["append"] = [source.entry_text(entry) for entry in list_edit.append]
        if plain:
            lists[key] = plain
    for name, value in (
        ("node", nodes),
        ("insert", inserts),
        (
            "routine",
            {name: _code_data(body, code) for name, body in sorted(edit_set.routines.items())},
        ),
        ("list", lists),
        ("combo", combat_edit.combo_data(edit_set.combos)),
        ("cells", combat_edit.column_data(edit_set.cells)),
        ("table", situations.data(edit_set.tables)),
        ("name", dict(sorted(edit_set.names.items()))),
        ("note", dict(sorted(edit_set.notes.items()))),
    ):
        if value:
            out[name] = value
    return out


def _number(key: str) -> int:
    match = _KEY.fullmatch(key)
    return int(match[1]) if match else 1 << 31


def _from_data(row: int, data: Any, parse: Parse | None) -> EditSet:
    edits = ("node", "insert", "routine", "list", "combo", "cells", "table", "name", "note")
    parsed = doc.table("the edit set", data, ("build", "also", *edits))
    edit_set = EditSet(row, doc.text("build", parsed.get("build", "")))
    edit_set.also = [
        doc.number("also", value) for value in doc.items("also", parsed.get("also", []))
    ]
    for nid, value in doc.table("node", parsed.get("node", {})).items():
        value = doc.table(f"node {nid}", value, ("op", "args", "delete", "bypass", "move", "arms"))
        delete = value.get("delete", False)
        if not isinstance(delete, bool):
            raise DocError(f"node {nid} delete is no yes or no")
        edit_set.nodes[nid] = NodeEdit(
            _args(f"node {nid}", value.get("args", {})),
            delete,
            doc.text(f"node {nid} bypass", value["bypass"]) if "bypass" in value else None,
            _anchor(f"node {nid} move", doc.table("move", value["move"], (*KINDS, "at")))
            if "move" in value
            else None,
            [doc.text(f"node {nid} arms", x) for x in doc.items(f"node {nid} arms", value["arms"])]
            if "arms" in value
            else None,
            doc.text(f"node {nid} op", value["op"]) if "op" in value else None,
        )
    for key, value in doc.table("insert", parsed.get("insert", {})).items():
        if not _KEY.fullmatch(key):
            raise DocError(f"an insert is called u<k>, not {key!r}")
        value = doc.table(f"insert {key}", value, (*KINDS, "at", "arm", "code"))
        anchor = _anchor(
            f"insert {key}", {kind: value[kind] for kind in (*KINDS, "at") if kind in value}
        )
        body = _code(f"insert {key} code", value.get("code", []), parse)
        if "arm" in value:
            arm = _arm({**doc.table(f"insert {key} arm", value["arm"], ("sub", "args", "origin"))})
            arm.body = body
            edit_set.inserts[key] = Insert(anchor, [], arm)
        else:
            edit_set.inserts[key] = Insert(anchor, body)
    for name, value in doc.table("routine", parsed.get("routine", {})).items():
        if not _NAME.fullmatch(name):
            raise DocError(f"{name!r} is no routine name")
        edit_set.routines[name] = _code(f"routine {name}", value, parse)
    for key, value in doc.table("list", parsed.get("list", {})).items():
        _list_key("list", key)
        value = doc.table(f"list {key}", value, ("fork", "set", "append"))
        fork = value.get("fork", False)
        if not isinstance(fork, bool):
            raise DocError(f"list {key} fork is no yes or no")
        numbered: dict[int, ir.Entry] = {}
        for slot_index, entry in doc.table(f"list {key} set", value.get("set", {})).items():
            try:
                slot = int(slot_index)
            except ValueError:
                raise DocError(f"list {key} set names a slot that is no number") from None
            numbered[slot] = _entry(f"list {key} slot {slot_index}", entry)
        appended = [
            _entry(f"list {key} append", entry)
            for entry in doc.items("append", value.get("append", []))
        ]
        edit_set.lists[key] = ListEdit(numbered, appended, fork)
    for field_, table in (("name", edit_set.names), ("note", edit_set.notes)):
        for entry_name, value in doc.table(field_, parsed.get(field_, {})).items():
            table[entry_name] = doc.text(f"{field_} {entry_name}", value)
    edit_set.combos = combat_edit.combos(parsed.get("combo", {}))
    edit_set.cells = combat_edit.columns(parsed.get("cells", {}))
    edit_set.tables = situations.read(parsed.get("table", {}))
    return edit_set


# ---- apply


@dataclass
class Applied:
    program: ir.Program
    """Resolved, so it assembles as it is; unresolved where a finding says a label has no
    entry. Shares what the edits leave alone with the lift."""
    findings: list[Finding] = field(default_factory=list)
    touched: tuple[str, ...] = ()
    """The routines the program has new objects for, native ones first, then the new ones."""
    shares: dict[str, tuple[Share, ...]] = field(default_factory=dict)
    """The branches of each random that `cells` changed, by its id."""

    @property
    def ok(self) -> bool:
        return not any(finding.level == "error" for finding in self.findings)


def _natural(key: str) -> tuple[int, str]:
    return _number(key), key


def _carry(
    opcode: Opcode,
    have: Mapping[str, ir.Value],
    given: Mapping[str, ir.Value],
    sub: int | None = None,
) -> dict[str, ir.Value]:
    """The operands of a node that becomes `opcode` (or of an arm of kind `sub` of a block that
    does): those the edits give, else those it has by name. A name neither has is an error."""
    missing: list[str] = []

    def pick(operand: Operand) -> ir.Value:
        if operand.name in given:
            return given[operand.name]
        if operand.name in have:
            return have[operand.name]
        if operand.name not in missing:
            missing.append(operand.name)
        return 0

    out: dict[str, ir.Value] = {}
    if sub is not None:
        out = {operand.name: pick(operand) for operand in operands(opcode.layout(sub))}
    elif opcode.coded:
        out = {operand.name: pick(operand) for operand in opcode.opener}
    else:
        if opcode.args:
            first = operands(opcode.args)[0]
            out[first.name] = pick(first)
        for operand in operands(opcode.plain_layout(out)):
            out[operand.name] = pick(operand)
    if missing:
        raise EditError(f"{opcode.name} needs {missing} too")
    return out


class _Apply:
    def __init__(self, lift: ir.Program, edit_set: EditSet) -> None:
        self.lift, self.edit_set = lift, edit_set
        self.out: list[Finding] = []
        self.index: ir.Index
        self.names: set[str] = set()
        self.native: dict[str, ir.Routine] = {}
        self.copies: dict[str, ir.Routine] = {}
        self.fresh: list[ir.Routine] = []
        self.scope = ir.Program(lift.row, lift.base, [], lift.end, lift.sha1)
        """The routines the edits work on: copies of the native ones they touch, then the new
        ones. Edits are made here, so the lift is never written."""
        self.skip: set[str] = set()
        self.dead: set[str] = set()
        self.owned: set[str] = set()
        self.shares: dict[str, tuple[Share, ...]] = {}
        self.result = lift

    def add(
        self,
        code: str,
        text: str,
        node: str | None = None,
        item: str | None = None,
        *,
        info: bool = False,
    ) -> None:
        self.out.append(finding_at("info" if info else "error", code, text, node, item))

    def item(self, ref: str) -> str | None:
        """The routine a native id is in."""
        return self.index.routine(ref).name if ref in self.index else None

    # ---- before the edits

    def prepare(self) -> None:
        """What the edits are looked up in; not made for a set that changes nothing."""
        self.index = ir.Index(self.lift)
        self.names = edit.taken(self.lift)
        self.native = {routine.name: routine for routine in self.lift.routines()}

    def build(self) -> bool:
        edit_set, lift = self.edit_set, self.lift
        if lift.row != edit_set.row and lift.row not in edit_set.also:
            self.add("DOC_BUILD", f"the edits are for row {edit_set.row}, not row {lift.row}")
        elif edit_set.build.lower() != lift.sha1:
            self.add(
                "DOC_BUILD", f"the edits are for build {edit_set.build[:8]}, not {lift.sha1[:8]}"
            )
        else:
            if lift.row != edit_set.row:
                self.edit_set = edit_set.retarget(lift.row)
            return True
        return False

    def touch(self, name: str) -> None:
        """Work on a copy of a native routine."""
        if name in self.copies or name not in self.native:
            return
        routine = self.native[name]
        self.copies[name] = ir.Routine(name, edit.copy(routine.body), routine.tail, routine.address)
        self.scope.items.append(self.copies[name])

    def collect(self) -> None:
        """Copy the routines the edits name, and set aside edits that cannot go together."""
        edit_set = self.edit_set
        for nid, node_edit in sorted(edit_set.nodes.items()):
            if node_edit.is_empty():
                continue
            if nid not in self.index:
                self.add("DOC_ANCHOR", f"no node {nid} in this build", nid)
                self.skip.add(nid)
                continue
            if why := self.conflict(node_edit, self.index.node(nid)):
                self.add("DOC_CONFLICT", f"{nid}: {why}", nid, self.item(nid))
                self.skip.add(nid)
                continue
            self.touch(self.index.routine(nid).name)
        named = [
            node_edit.move.ref
            for node_id, node_edit in edit_set.nodes.items()
            if node_edit.move and node_id not in self.skip
        ]
        named += [ins.anchor.ref for ins in edit_set.inserts.values()]
        named += map(refs.base, edit_set.cells)
        for table in {refs.base(one.table) for one in edit_set.tables.values()}:
            named += [block.id for block in situations.tables(self.lift, table)]
        for ref in sorted(set(named)):
            if ref in self.native:
                self.touch(ref)
            elif ref in self.index:
                self.touch(self.index.routine(ref).name)
        self.sweep()

    def conflict(self, node_edit: NodeEdit, native: ir.Located) -> str | None:
        rest = bool(
            node_edit.args
            or node_edit.bypass is not None
            or node_edit.move
            or node_edit.arms is not None
            or node_edit.opcode is not None
        )
        if node_edit.delete and rest:
            return "deleted, so nothing else can be done to it"
        if node_edit.bypass is not None and (
            node_edit.args or node_edit.arms is not None or node_edit.opcode is not None
        ):
            return "bypassed, so its operands, opcode and arms are no matter"
        if (node_edit.bypass is not None or node_edit.arms is not None) and not isinstance(
            native, ir.Block
        ):
            return "bypass and arm order are for blocks"
        if node_edit.opcode is not None and isinstance(native, ir.Arm):
            return "an arm has no opcode"
        if node_edit.move and isinstance(native, ir.Arm):
            return "an arm moves by the order of its block's arms"
        if node_edit.bypass in self.edit_set.nodes and self.edit_set.nodes[node_edit.bypass].delete:
            return f"it keeps {node_edit.bypass}, which is deleted"
        return None

    def sweep(self) -> None:
        """Find what the deletes and bypasses take away, a node that moves out of it excepted:
        an anchor there is lost."""
        nodes = self.edit_set.nodes

        def edits(node_id: str) -> NodeEdit | None:
            return None if node_id in self.skip else nodes.get(node_id)

        def visit(items: Sequence[ir.Node], gone: bool) -> None:
            for node in items:
                node_edit = edits(node.id)
                here = (gone and not (node_edit and node_edit.move)) or bool(
                    node_edit and node_edit.delete
                )
                if here:
                    self.dead.add(node.id)
                keep = node_edit.bypass if node_edit and isinstance(node, ir.Block) else None
                if isinstance(node, ir.Block):
                    visit(node.head, here or (keep is not None and keep != "then"))
                    for index, arm in enumerate(node.arms):
                        kept = keep == arm.id or (keep == "else" and index == 0)
                        arm_edit = edits(arm.id)
                        out = (
                            here
                            or bool(arm_edit and arm_edit.delete)
                            or (keep is not None and not kept)
                        )
                        if out:
                            self.dead.add(arm.id)
                        visit(arm.body, out)

        for name in self.copies:
            visit(self.native[name].body, False)

    # ---- the edits

    def attempt(
        self,
        key: str,
        run: Callable[[], None],
        *refs: str,
        vanished: bool = False,
        item: str | None = None,
    ) -> bool:
        """Run an edit; an EditError is a finding, an anchor if one of `refs` is nowhere. A
        node that is gone with the block above it, if `vanished`, is no finding. `item` says the
        key names a routine or list, not a node."""
        try:
            run()
        except EditError as error:
            here = ir.Index(self.scope)
            if vanished and key not in here:
                return True
            routines = {routine.name for routine in self.scope.routines()}
            code = (
                "DOC_ANCHOR"
                if any(ref not in here and ref not in routines for ref in refs)
                else "DOC_CONFLICT"
            )
            if item is None:
                self.add(code, f"{key}: {error}", key, self.item(key))
            else:
                self.add(code, f"{key}: {error}", None, item)
            return False
        return True

    def routines(self) -> None:
        for name in sorted(self.edit_set.routines):
            if not _NAME.fullmatch(name) or _KEY.fullmatch(name) or name in self.names:
                self.add("DOC_CONFLICT", f"{name} is no name for a new routine", None, name)
                continue
            body = edit.copy(self.edit_set.routines[name])
            edit.stamp(name, body)
            routine = ir.Routine(name, body)
            if self.attempt(name, partial(edit.add, self.scope, routine), item=name):
                self.names.add(name)
                self.fresh.append(routine)

    def ops(self) -> None:
        for nid, node_edit in sorted(self.edit_set.nodes.items()):
            if node_edit.opcode is not None and nid not in self.skip:
                self.attempt(nid, partial(self.retype, nid, node_edit.opcode), nid)

    def retype(self, nid: str, name: str) -> None:
        """Make the node `nid` another opcode, in place."""
        try:
            opcode = BY_NAME[name]
        except KeyError:
            raise EditError(f"{name} is no opcode") from None
        index = ir.Index(self.scope)
        node = index.node(nid)
        if isinstance(node, ir.Arm) or opcode is node.opcode:
            return
        given = self.edit_set.nodes[nid].args
        if isinstance(node, ir.Insn):
            if opcode.coded:
                raise EditError(f"{node.opcode.name} cannot become the block {name}")
            args = _carry(opcode, node.args, given)
            edit.build(name, args)
            node.opcode, node.args = opcode, args
        else:
            if opcode.shape is not node.opcode.shape:
                raise EditError(
                    f"{node.opcode.name} cannot become {name}: the blocks are not alike"
                )
            args = _carry(opcode, node.args, given)
            carried = [
                _carry(opcode, arm.args, self.arm_edits(arm.id), arm.sub) for arm in node.arms
            ]
            edit.build(
                name,
                args,
                head=node.head,
                arms=[
                    ir.Arm(arm.sub, carried_args, [])
                    for arm, carried_args in zip(node.arms, carried, strict=True)
                ],
            )
            node.opcode, node.args = opcode, args
            for arm, carried_args in zip(node.arms, carried, strict=True):
                if carried_args != arm.args:
                    arm.args = carried_args
                    if arm.pc is not None:
                        arm.origin, arm.pc = arm.id or None, None
        if node.pc is not None:
            node.origin, node.pc = node.id or None, None

    def arm_edits(self, nid: str) -> dict[str, ir.Value]:
        node_edit = self.edit_set.nodes.get(nid)
        return {} if node_edit is None or nid in self.skip else node_edit.args

    def args(self) -> None:
        for nid, node_edit in sorted(self.edit_set.nodes.items()):
            if node_edit.args and nid not in self.skip:
                self.attempt(nid, partial(edit.modify, self.scope, nid, **node_edit.args), nid)

    def arm_order(self) -> None:
        for nid, node_edit in sorted(self.edit_set.nodes.items()):
            if node_edit.arms is not None and nid not in self.skip:
                self.attempt(nid, partial(edit.reorder_arms, self.scope, nid, node_edit.arms), nid)

    def drain(
        self,
        keys: Iterable[str],
        dep: Callable[[str], str | None],
        run: Callable[[str], bool],
        order: Callable[[str], Any] = _natural,
    ) -> None:
        """`run` the first of the keys, by `order`, whose dependency has run, and again, so what
        waited for another goes where its place in the order is; one whose dependency failed is a
        finding, and so is a cycle."""
        pending = sorted(keys, key=order)
        done: set[str] = set()
        lost: set[str] = set()
        while pending:
            for key in pending:
                dependency = dep(key)
                if dependency is None or dependency in done:
                    (done if run(key) else lost).add(key)
                elif dependency in lost:
                    lost.add(key)
                    self.add(
                        "DOC_ANCHOR", f"{key}: anchored in {dependency}, which was not placed", key
                    )
                else:
                    continue
                pending.remove(key)
                break
            else:
                for key in pending:
                    self.add("DOC_CONFLICT", f"{key}: its anchors go round in a circle", key)
                return

    def place(self) -> None:
        """The moves and the inserts, each after what it is anchored in: an insert, or a game node
        that has a move of its own. Left to themselves the moves go first, so an insert beside a
        game node that something moved beside lands next to it, the move after it."""
        moves = {
            nid: node_edit.move
            for nid, node_edit in self.edit_set.nodes.items()
            if node_edit.move and nid not in self.skip
        }
        ins = self.edit_set.inserts

        def dep(key: str) -> str | None:
            ref = (moves[key] if key in moves else ins[key].anchor).ref
            owner = _owner(ref)
            if owner in ins and owner != key:
                return owner
            return ref if ref in moves and ref != key else None

        def move(nid: str) -> bool:
            anchor = moves[nid]
            if anchor.ref in self.dead:
                self.add("DOC_ANCHOR", f"{nid}: anchored at {anchor.ref}, which is not there", nid)
                return False
            if anchor.kind == "into" and anchor.position not in (None, 0):
                self.add("DOC_CONFLICT", f"{nid}: a move goes to the start or the end", nid)
                return False
            where = (
                anchor.kind
                if anchor.kind != "into"
                else "end"
                if anchor.position is None
                else "start"
            )
            return self.attempt(
                nid, partial(edit.move, self.scope, nid, anchor.ref, where), anchor.ref
            )

        def insert(key: str) -> bool:
            insert_edit, anchor = ins[key], ins[key].anchor
            if anchor.ref in self.dead:
                self.add("DOC_ANCHOR", f"{key}: anchored at {anchor.ref}, which is not there", key)
                return False
            if insert_edit.arm is not None and insert_edit.nodes:
                self.add("DOC_CONFLICT", f"{key} is an arm and nodes both", key)
                return False
            beside = anchor.kind != "into"
            action: Callable[[], None]
            if insert_edit.arm is None:
                nodes = edit.copy(insert_edit.nodes)
                edit.stamp(key, nodes)
                if beside:
                    action = partial(
                        edit.insert, self.scope, anchor.ref, nodes, after=anchor.kind == "after"
                    )
                else:
                    action = partial(edit.put_in, self.scope, anchor.ref, nodes, anchor.position)
            else:
                arm = edit.copy_arm(insert_edit.arm)
                edit.stamp(key, [arm])
                if beside:
                    action = partial(
                        edit.insert_arm, self.scope, anchor.ref, arm, after=anchor.kind == "after"
                    )
                else:
                    action = partial(edit.add_arm, self.scope, anchor.ref, arm, anchor.position)
            return self.attempt(key, action, anchor.ref)

        self.drain(
            [*moves, *ins],
            dep,
            lambda key: move(key) if key in moves else insert(key),
            lambda key: (key not in moves, _natural(key)),
        )

    def bypass(self) -> None:
        for nid, node_edit in sorted(self.edit_set.nodes.items()):
            if node_edit.bypass is not None and nid not in self.skip:
                keep = None if node_edit.bypass == NOTHING else node_edit.bypass
                self.attempt(nid, partial(edit.unwrap, self.scope, nid, keep), nid, vanished=True)

    def delete(self) -> None:
        for nid, node_edit in sorted(self.edit_set.nodes.items()):
            if node_edit.delete and nid not in self.skip:
                gone = edit.delete_arm if isinstance(self.index.node(nid), ir.Arm) else edit.remove
                self.attempt(nid, partial(gone, self.scope, nid), nid, vanished=True)

    def cells(self) -> None:
        """The combat tables, last, so that the shares are of what the other edits left."""
        edit_set = self.edit_set
        failed = situations.put(self.scope, edit_set.tables)
        for name, misfit in failed.items():
            table = refs.base(edit_set.tables[name].table)
            self.out.append(
                finding_at("warning", misfit.code, f"{name}: {misfit}", name, self.item(table))
            )
        if not edit_set.cells:
            return
        self.shares, misfits = combat_edit.put(
            self.scope, self.index, edit_set.combos, edit_set.cells
        )
        for pick, misfit in misfits.items():
            names, native = refs.inside(pick)
            if failed.keys().isdisjoint(names):  # else its situation tells it
                text = f"{edit_set.cells[pick].said or pick}: {misfit}"
                self.out.append(finding_at("warning", misfit.code, text, pick, self.item(native)))

    # ---- lists

    def assemble(self) -> None:
        """The program: the lift's items, the routines the edits changed in their place, the new
        routines last."""
        self.copies = {
            name: routine
            for name, routine in self.copies.items()
            if routine.body != self.native[name].body
        }
        items: list[ir.Item] = [
            self.copies.get(item.name, item) if isinstance(item, ir.Routine) else item
            for item in self.lift.items
        ]
        items += self.fresh
        lift = self.lift
        self.result = ir.Program(lift.row, lift.base, items, lift.end, lift.sha1)

    def own(self, name: str) -> None:
        """Replace a list or header by a copy of its own, once, before it is written."""
        items = self.result.items
        for index, item in enumerate(items):
            match item:
                case ir.Table() if item.name == name and name not in self.owned:
                    items[index] = ir.Table(item.name, list(item.slots), item.address)
                case ir.Header() if item.name == name and name not in self.owned:
                    items[index] = ir.Header(
                        item.name, list(item.fields), item.variants, item.address
                    )
                case _:
                    continue
            self.owned.add(name)
            return

    def lists(self) -> None:
        for key, list_edit in sorted(self.edit_set.lists.items()):
            if list_edit.is_empty():
                continue
            try:
                hname, fld = _list_key("list", key)
            except DocError as error:
                self.add("DOC_ANCHOR", str(error), None, key)
                continue
            header = next(
                (header for header in self.result.headers() if header.name == hname), None
            )
            table = header.fields[fld] if header and fld < len(header.fields) else ""
            if header is None or not (isinstance(table, str) or list_edit.fork) or table == "":
                self.add("DOC_ANCHOR", f"{key}: the header has no such list", None, key)
                continue
            if list_edit.fork or not isinstance(table, str):
                self.own(hname)
                try:
                    table = edit.fork_table(self.result, hname, fld)
                except EditError as error:
                    self.add("DOC_CONFLICT", f"{key}: {error}", None, key)
                    continue
                self.owned.add(table)
            else:
                others = [
                    header.name
                    for header in self.result.headers()
                    if header.name != hname and table in header.fields
                ]
                if others:
                    text = f"{key}: {table} is also the list of {', '.join(others)}"
                    self.add("SHARED_LIST", text, None, table, info=True)
                self.own(table)
            self.write(key, table, list_edit)

    def write(self, key: str, table: str, list_edit: ListEdit) -> None:
        names = edit.taken(self.result)
        puts = [
            (slot_index, entry, True) for slot_index, entry in sorted(list_edit.slots.items())
        ] + [(0, entry, False) for entry in list_edit.append]
        for index, entry, fixed in puts:
            if isinstance(entry, str) and entry not in names:
                self.add("DOC_ANCHOR", f"{key}: nothing is named {entry}", None, table)
                continue
            position = index if fixed else len(self.result.tables()[table].slots)
            self.attempt(
                key, partial(edit.set_slot, self.result, table, position, entry), item=table
            )

    # ---- labels

    def resolve(self) -> ir.Program:
        """Swap the labels of the new code for list indexes; only the new code has any."""
        names = edit.taken(self.result)
        lost = labelled = False
        for routine in self.scope.routines():
            for node in ir.walk(routine.body):
                for value in node.args.values():
                    if isinstance(value, ir.Sym):
                        labelled = True
                        if value.label not in names:
                            self.add(
                                "DOC_ANCHOR",
                                f"nothing is named {value.label}",
                                node.id,
                                routine.name,
                            )
                            lost = True
        if lost or not labelled:
            return self.result
        try:
            return edit.resolve(self.result, share=True)
        except EditError as error:
            self.add("DOC_CONFLICT", str(error))
            return self.result

    def run(self) -> Applied:
        if not self.build() or self.edit_set.is_empty():
            return Applied(self.lift, self.out)
        self.prepare()
        self.collect()
        self.routines()
        self.ops()
        self.args()
        self.arm_order()
        self.place()
        self.bypass()
        self.delete()
        self.cells()
        self.assemble()
        self.lists()
        touched = (*self.copies, *(routine.name for routine in self.fresh))
        return Applied(self.resolve(), self.out, touched, self.shares)


def apply(lift: ir.Program, edits: EditSet) -> Applied:
    """The edits made to the lift: a program, and the findings on what could not be done. The
    edits belong to `lift`'s row, or to a row they list in `also`."""
    return _Apply(lift, edits).run()
