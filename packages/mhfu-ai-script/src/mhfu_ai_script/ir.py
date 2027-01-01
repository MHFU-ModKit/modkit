# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""One species row's AI script as a program: routines as trees, the lists that name them, data,
and the headers that point at the lists.

Addresses are not part of it. A native node keeps the address it was decoded at (`pc`, `address`) so
a program can be laid out as the game has it and live addresses mapped back; a new node has none.
Everything the bytes derive is left out: a switch's, random's or bucket's `n`, the sub-codes of
numbered markers, a block's closing marker.

    Program(row, base, items)
      Routine(name, body, tail)    body: Insn | Block, a Block's arms hold more
      Table(name, slots)           a list: names, External words, None for an empty slot
      Data(name, data, labels)     bytes with named offsets
      Blob(data)                   bytes kept as they are
      Header(name, fields, variants)
    Index(prog)                    its nodes by address and by id
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from mhfu_ai_script.opcodes import Opcode, Ref, derived_count, operands, slot

__all__ = [
    "MAX_LIST",
    "Arm",
    "Blob",
    "Block",
    "Data",
    "Entry",
    "External",
    "Header",
    "Index",
    "Insn",
    "Item",
    "Located",
    "Node",
    "Program",
    "Routine",
    "Sym",
    "Table",
    "Value",
    "labels",
    "refs",
    "walk",
    "walk_tree",
]

_NEW = re.compile(r"n(\d+)")
MAX_LIST = 256
"""Entries a header list holds: its index operand is a byte."""


@dataclass(frozen=True)
class Sym:
    """A label for a list entry in new code; assembling resolves it to the entry's index."""

    label: str


@dataclass(frozen=True)
class External:
    """A word that points outside the program, into the overlay's bss or another row's data:
    assembled as it is, never relocated."""

    addr: int


Value = int | Sym
Entry = str | External | None
"""A pointer word: the name of an item in the program, an External, or None for 0."""


@dataclass
class Insn:
    opcode: Opcode
    args: dict[str, Value]
    id: str = ""
    pc: int | None = None
    """The address it was decoded at; None for a new instruction."""
    origin: str | None = None
    """The id of the node this was copied from."""

    @property
    def length(self) -> int:
        return self.opcode.length_of(self.args)


@dataclass
class Arm:
    """A marker inside a block and the nodes under it: an if's else, a switch's case or default,
    a random's branch, a bucket's or zone's case."""

    sub: int
    """The marker's kind: 1 for an else and a case, 2 for a default; 1 for the numbered kinds,
    whose sub-code is the arm's position."""
    args: dict[str, Value]
    body: list[Node]
    id: str = ""
    pc: int | None = None
    origin: str | None = None
    """The id of the node this was copied from."""


@dataclass
class Block:
    opcode: Opcode
    args: dict[str, Value]
    """The opener's operands without the derived `n`."""
    head: list[Node]
    """What runs before the first marker: an if's then-branch, a repeat's body."""
    arms: list[Arm]
    id: str = ""
    pc: int | None = None
    close: int | None = None
    """The address of the closing marker."""
    origin: str | None = None
    """The id of the node this was copied from."""

    @property
    def count(self) -> int | None:
        return derived_count(self.opcode.shape, [arm.sub for arm in self.arms])


Node = Insn | Block
Located = Insn | Block | Arm


@dataclass
class Routine:
    name: str
    body: list[Node]
    tail: bytes = b""
    """The bytes after the last instruction, up to the next item."""
    address: int | None = None


@dataclass
class Table:
    name: str
    slots: list[Entry]
    address: int | None = None


@dataclass
class Data:
    name: str
    data: bytes
    labels: dict[str, int] = field(default_factory=dict)
    """Label to offset: the targets of the list slots that name this data."""
    address: int | None = None


@dataclass
class Blob:
    data: bytes
    address: int | None = None


@dataclass
class Header:
    name: str
    fields: list[Entry]
    """One per pointer field, by header field: the table's name, an External, or None."""
    variants: tuple[int, ...] = ()
    """The map types that use this header."""
    address: int | None = None


Item = Routine | Table | Data | Blob | Header


def refs(node: Node) -> tuple[Ref, ...]:
    """The list entries a node names; an operand that is a Sym is left out."""
    return node.opcode.refs(node.args) if isinstance(node, Insn) else node.opcode.refs(node.args, 0)


def labels(node: Node) -> list[tuple[str, Sym, Ref]]:
    """The labels on an instruction's `@list` operands: the operand, the label and the Ref its
    list entry will have, at index 0."""
    if not isinstance(node, Insn) or not any(
        isinstance(value, Sym) for value in node.args.values()
    ):
        return []
    args = {name: 0 if isinstance(value, Sym) else value for name, value in node.args.items()}
    tagged = [operand.name for operand in operands(node.opcode.plain_layout(args)) if operand.ref]
    out = []
    for name, ref in zip(tagged, node.opcode.refs(args)[len(node.opcode.fixed) :], strict=True):
        if isinstance(sym := node.args[name], Sym):
            out.append((name, sym, ref))
    return out


def walk_tree(nodes: Iterable[Any]) -> Iterator[Any]:
    """Every node and arm under `nodes`, in source order: the one walk for any IR whose blocks
    carry `head` and `arms` and whose arms carry `body` (this one and `mhfu_port.brain.p3`)."""
    for node in nodes:
        yield node
        if hasattr(node, "arms"):
            yield from walk_tree(node.head)
            for arm in node.arms:
                yield arm
                yield from walk_tree(arm.body)


def walk(nodes: Iterable[Node]) -> Iterator[Located]:
    """Every node and arm under `nodes`, in source order."""
    return walk_tree(nodes)


class Index:
    """A program's nodes by address and by id, built once: an edit changes the tree, so build
    another after it."""

    def __init__(self, program: Program) -> None:
        self.program = program
        self._at: dict[int, list[Located]] = {}
        self._ending: dict[int, Node] = {}
        self._node: dict[str, Located] = {}
        self._routine: dict[str, Routine] = {}
        self._home: dict[str, list[Node]] = {}
        self._block: dict[str, Block] = {}
        self._around: dict[str, Block | None] = {}
        for routine in program.routines():
            self._add(routine, routine.body, None)

    def _add(self, routine: Routine, nodes: list[Node], around: Block | None) -> None:
        for node in nodes:
            self._see(routine, node, nodes)
            self._around[node.id] = around
            if isinstance(node, Block):
                self._add(routine, node.head, node)
                for arm in node.arms:
                    self._see(routine, arm, None)
                    if arm.id:
                        self._block[arm.id] = node
                    self._add(routine, arm.body, node)

    def _see(self, routine: Routine, node: Located, home: list[Node] | None) -> None:
        if node.pc is not None:
            self._at.setdefault(node.pc, []).append(node)
        if isinstance(node, Block) and node.close is not None:
            self._at.setdefault(node.close, []).append(node)
        if isinstance(node, Insn) and node.opcode.resume and node.pc is not None:
            self._ending.setdefault(node.pc + node.length, node)
        if node.id:
            self._node[node.id] = node
            self._routine[node.id] = routine
            if home is not None:
                self._home[node.id] = home

    def __contains__(self, nid: str) -> bool:
        return nid in self._node

    def starting_at(self, pc: int) -> tuple[Located, ...]:
        """What starts at the native address `pc`: an instruction, a block's opener or a
        marker; a block's closing marker answers with its block."""
        return tuple(self._at.get(pc, ()))

    def ending_at(self, pc: int) -> Node | None:
        """The instruction that saves `pc` as the run's resume address: an enter or a walk whose
        native end is `pc`."""
        return self._ending.get(pc)

    def node(self, nid: str) -> Located:
        """The node or arm with this id; KeyError when there is none."""
        return self._node[nid]

    def routine(self, nid: str) -> Routine:
        """The routine the node or arm with this id sits in."""
        return self._routine[nid]

    def home(self, nid: str) -> list[Node]:
        """The list a node sits in: a routine's body, a block's head or an arm's body. An arm
        has none."""
        return self._home[nid]

    def block_of(self, arm_id: str) -> Block | None:
        """The block an arm belongs to, by the arm's id; None for an id that is no arm's."""
        return self._block.get(arm_id)

    def around(self, nid: str) -> Iterator[Block]:
        """The blocks a node is in, the innermost first."""
        block = self._around[nid]
        while block is not None:
            yield block
            block = self._around[block.id]


@dataclass
class Program:
    row: int
    base: int
    """The native address of the region's first byte, which an item's `address` is measured from."""
    items: list[Item]
    """In layout order."""
    end: int = 0
    """The end of the native region, 0 for a program that was not lifted."""
    sha1: str = ""
    """The native region's SHA-1, hex."""

    def routines(self) -> list[Routine]:
        return [item for item in self.items if isinstance(item, Routine)]

    def headers(self) -> list[Header]:
        return [item for item in self.items if isinstance(item, Header)]

    def item(self, name: str) -> Routine | Table | Data | Header:
        for item in self.items:
            if not isinstance(item, Blob) and (item.name == name):
                return item
        raise KeyError(name)

    def nodes(self) -> Iterator[Located]:
        for routine in self.routines():
            yield from walk(routine.body)

    def starting_at(self, pc: int) -> tuple[Located, ...]:
        """`Index.starting_at` on a fresh index; build an `Index` to look up many."""
        return Index(self).starting_at(pc)

    def ending_at(self, pc: int) -> Node | None:
        """`Index.ending_at` on a fresh index."""
        return Index(self).ending_at(pc)

    def tables(self) -> dict[str, Table]:
        return {table.name: table for table in self.items if isinstance(table, Table)}

    def entry(
        self, header: Header, ref: Ref, tables: Mapping[str, Table] | None = None
    ) -> str | None:
        """The name in the list slot `ref` picks in `header`; None when the field has no list,
        the slot is past the list or empty, or its word is an External. Pass `tables()` when
        looking up many."""
        if ref.field >= len(header.fields):
            return None
        table = header.fields[ref.field]
        if not isinstance(table, str):
            return None
        found = (self.tables() if tables is None else tables).get(table)
        if found is None or ref.index >= len(found.slots):
            return None
        name = found.slots[ref.index]
        return name if isinstance(name, str) else None

    def reach(self) -> dict[str, tuple[str, ...]]:
        """The names of the headers that run each routine: the routines in their lists, and
        what those goto, call and walk to; a label names its routine directly."""
        named = {
            routine.name: [
                x
                for node in walk(routine.body)
                if isinstance(node, Insn | Block)
                for x in refs(node)
            ]
            for routine in self.routines()
        }
        linked = {
            routine.name: [
                sym.label
                for node in walk(routine.body)
                if isinstance(node, Insn)
                for _, sym, ref in labels(node)
                if ref.kind != "route" and sym.label in named
            ]
            for routine in self.routines()
        }
        tables = self.tables()
        out: dict[str, list[str]] = {name: [] for name in named}
        for header in self.headers():
            todo = [
                slot_name
                for field_index, table_name in enumerate(header.fields)
                if isinstance(table_name, str) and slot(field_index).kind != "data"
                for slot_name in tables[table_name].slots
                if isinstance(slot_name, str) and slot_name in named
            ]
            seen: set[str] = set()
            while todo:
                name = todo.pop()
                if name in seen:
                    continue
                seen.add(name)
                out[name].append(header.name)
                todo += linked[name]
                for ref in named[name]:
                    nxt = self.entry(header, ref, tables)
                    if ref.kind != "route" and nxt is not None and nxt in named:
                        todo.append(nxt)
        return {name: tuple(reached) for name, reached in out.items()}

    def fresh(self, extra: Iterable[Located] = ()) -> str:
        """An id no node has: `n<k>`, one past the highest in use, in the program or `extra`."""
        used = (
            int(match[1]) for node in (*self.nodes(), *extra) if (match := _NEW.fullmatch(node.id))
        )
        return f"n{max(used, default=-1) + 1}"
