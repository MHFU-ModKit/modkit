# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The AI script as a graph the studio draws: each routine projected without loss into nodes,
ports and edges, and the program into an overview. No layout, no toolkit.

    proj = Projection(prog)                    # or Projection(applied, edited_ids(es), words)
    g = proj.routine("call_3")                 # one routine alone; `header=` links as it sees them
    g.nodes[nid], g.out(nid), g.scopes[arm_id], g.crumbs(arm_id)
    ov = proj.overview()                       # entry points, groups, calls, who reaches whom

A routine is an `Entry`, a `Stmt` per instruction or block, and a `Join` after each block that
some way through leaves by its end. Edges: `next` to the following statement (a Move's is its
resume point), `port` from a block into the first node of each of its ports (an empty port goes
straight to the join), `join` from the last node of a port that falls through, `loop` from a
repeat's body back to the repeat, `link` from a call, goto, walk or route to the routine the
header's lists name. What ends a path is `check`'s rule: an End, a Jump or a block every way
through which ends has no `next`, and what follows is `dead`, with no edge in. An if with no else
and a switch with no default have an implicit port, which falls to the join.

Scopes nest: the routine is scope `ROOT`, a block's then or body `head_key(id)`, an arm its own
id. A scope lists its statements, so the tree is rebuilt from the nodes, ports and scopes alone;
`size` is the statements under a node, a scope or a port. A node is `edited` when it has no
native address or its id is in the edited ids; a block with such a node under it is `inner_edits`.
A graph holds copies, not the program's nodes, and its nodes are not hashable: key by id.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, replace
from enum import Enum
from functools import cached_property
from typing import NamedTuple

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import ir

# the rules check and budget already hold, so the graph cannot drift from them
from mhfu_ai_script.budget import ROUTE_LISTS
from mhfu_ai_script.check import is_terminal
from mhfu_ai_script.editset import Applied, EditSet
from mhfu_ai_script.opcodes import LISTS, Flow, Opcode, Ref, Shape, operands, slot

__all__ = [
    "ENTRY",
    "LINKS",
    "ROOT",
    "CallEdge",
    "Caller",
    "Crumb",
    "Edge",
    "EdgeKind",
    "Entry",
    "EntryRoutine",
    "Group",
    "HeaderView",
    "Join",
    "Link",
    "ListSlot",
    "ListView",
    "Overview",
    "Port",
    "Projection",
    "RoutineGraph",
    "RoutineInfo",
    "Scope",
    "Stmt",
    "edited_ids",
    "head_key",
    "join_id",
    "moved_branches",
]

ROOT = ""
"""The scope of a routine's own body."""
ENTRY = "entry"
"""The id of a routine's entry node."""
LINKS = ("goto", "call", "call_ret", "call_deep", "walk", "route", "call_spot")
"""The kinds of cross-routine link."""
_ROUTE = ("route_arm", "route_run")


def head_key(block: str) -> str:
    """The scope of a block's head: an if's then, a repeat's body."""
    return f"{block}#head"


def join_id(block: str) -> str:
    return f"{block}#join"


class EdgeKind(Enum):
    NEXT = "next"
    PORT = "port"
    JOIN = "join"
    LOOP = "loop"
    LINK = "link"


@dataclass(frozen=True)
class Link:
    """Where a link leads under some headers."""

    kind: str
    """One of `LINKS`."""
    role: str
    """The operand it is: a walk's `step` and `arrive`, a route's `body`; empty for the rest."""
    list: str
    """The header list it indexes: `base`, `call`, `ret`, `deep3`, `walk`, `loop`, `node`."""
    index: int | None
    """The slot; None where it runs every routine of the list (`route_run`, `call_spot`)."""
    target: str | None
    """The routine; None where the slot is empty, outside the program or not a routine."""
    headers: tuple[str, ...]
    """The headers under which it leads there."""


@dataclass(frozen=True)
class Edge:
    kind: EdgeKind
    src: str
    dst: str | None
    """A node of the graph; None for a link."""
    port: int | None = None
    """For a port edge, and a loop edge from an empty body: the index in the source's ports."""
    link: Link | None = None


@dataclass(frozen=True)
class Port:
    """What a block runs in one case: its head, an arm, or an implicit one."""

    name: str
    """The catalogue's: then, else, case 2, otherwise, 8/32."""
    scope: str | None
    """The scope of its body; None for an implicit port, which has none."""
    head: bool
    arm: str
    """The arm's id; empty for the head and an implicit port."""
    sub: int | None
    args: dict[str, ir.Value]
    """The arm's operands: a case's value, a branch's weight."""
    weight: int | None
    share: int | None
    """A pick's steps of the draw, of 32."""
    falls: bool
    """Whether control goes on to the join from here."""
    size: int
    pc: int | None
    origin: str | None
    edited: bool

    @classmethod
    def implicit(cls, name: str) -> Port:
        """The port of a block that has no arm for the case: it falls to the join."""
        return cls(
            name=name,
            scope=None,
            head=False,
            arm="",
            sub=None,
            args={},
            weight=None,
            share=None,
            falls=True,
            size=0,
            pc=None,
            origin=None,
            edited=False,
        )


@dataclass(frozen=True)
class Entry:
    """Where a routine starts."""

    routine: str
    id: str = ENTRY
    scope: str = ROOT
    depth: int = 0
    dead: bool = False
    falls_off: bool = False
    """The routine is empty."""


@dataclass(frozen=True)
class Join:
    """Where the ports of a block meet and control goes on."""

    id: str
    owner: str
    """The block it closes."""
    scope: str
    depth: int
    dead: bool
    falls_off: bool


@dataclass(frozen=True)
class Stmt:
    """An instruction or a block."""

    id: str
    kind: cat.Kind
    opcode: Opcode
    title: str
    summary: str
    confidence: cat.Confidence
    args: dict[str, ir.Value]
    pc: int | None
    origin: str | None
    close: int | None
    scope: str
    depth: int
    size: int
    ports: tuple[Port, ...]
    join: str | None
    end: cat.EndKind | None
    """What an `end` does."""
    chance: cat.Chance | None
    yields: bool
    """A Move or a walk saves its resume point and stops the run: `next` continues there."""
    terminal: bool
    dead: bool
    falls_off: bool
    """The routine can run off its end here."""
    edited: bool
    new: bool
    """Edited and not a native node's change: inserted or cloned code."""
    inner_edits: bool

    @property
    def block(self) -> bool:
        return self.opcode.coded


GNode = Entry | Stmt | Join


@dataclass(frozen=True)
class Scope:
    key: str
    parent: str | None
    owner: str | None
    """The block whose port it is; None for the routine."""
    port: int | None
    """The index in the owner's ports."""
    depth: int
    body: tuple[str, ...]
    """Its statements in order."""
    nodes: tuple[str, ...]
    """Its graph nodes in flow order: the entry, each statement and the join after a block."""
    size: int
    edited: bool


@dataclass(frozen=True)
class Crumb:
    label: str
    scope: str
    node: str | None = None
    """The block to select in `scope`; None for the routine and a port."""


@dataclass(frozen=True)
class RoutineGraph:
    name: str
    nodes: dict[str, GNode]
    """In flow order, parents before what is in them."""
    scopes: dict[str, Scope]
    edges: tuple[Edge, ...]
    headers: tuple[str, ...]
    """The headers its links are resolved through."""
    size: int
    edited: bool

    @cached_property
    def _out(self) -> dict[str, tuple[Edge, ...]]:
        grouped: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            grouped[edge.src].append(edge)
        return {key: tuple(edges) for key, edges in grouped.items()}

    def out(self, nid: str) -> tuple[Edge, ...]:
        """The edges that leave a node."""
        return self._out.get(nid, ())

    def port(self, edge: Edge) -> Port | None:
        """The port a port or loop edge starts at."""
        src = self.nodes[edge.src]
        return src.ports[edge.port] if isinstance(src, Stmt) and edge.port is not None else None

    def crumbs(self, key: str) -> tuple[Crumb, ...]:
        """The way into a scope: the routine, then each block and the port taken."""
        chain: list[Crumb] = []
        while key != ROOT:
            scope = self.scopes[key]
            if scope.owner is None or scope.port is None or scope.parent is None:
                raise KeyError(key)
            owner = self.nodes[scope.owner]
            if not isinstance(owner, Stmt):
                raise KeyError(key)
            chain += [
                Crumb(owner.ports[scope.port].name, key),
                Crumb(owner.title, scope.parent, owner.id),
            ]
            key = scope.parent
        return (Crumb(self.name, ROOT), *reversed(chain))


# ---- links


@dataclass(frozen=True)
class _Site:
    kind: str
    role: str
    field: int
    index: int | None


def _link_kind(opcode: Opcode) -> str:
    if opcode.name in _ROUTE:
        return "route"
    return "goto" if opcode.flow is Flow.GOTO else opcode.name


def _tagged(node: ir.Node) -> list[str]:
    """The names of the list operands that `ir.refs` gives a ref for, in its order."""
    opcode = node.opcode
    layout = opcode.args if opcode.coded else opcode.plain_layout(node.args)
    return [
        operand.name
        for operand in operands(layout)
        if operand.ref and isinstance(node.args.get(operand.name), int)
    ]


def _sites(node: ir.Node) -> tuple[_Site, ...]:
    """The routines an instruction leads to, by list and slot; data (a stage array) is no link."""
    opcode = node.opcode
    if opcode.name in ROUTE_LISTS:
        return (_Site(_link_kind(opcode), "", LISTS[ROUTE_LISTS[opcode.name]], None),)
    refs = ir.refs(node)
    if not refs:
        return ()
    names = _tagged(node)
    out = []
    for index, ref in enumerate(refs):
        if ref.kind == "stages" or slot(ref.field).kind == "data":
            continue
        role = names[index - len(opcode.fixed)] if index >= len(opcode.fixed) else ""
        out.append(
            _Site(_link_kind(opcode), "" if role == "routine" else role, ref.field, ref.index)
        )
    return tuple(out)


# ---- a routine


class _Placement(NamedTuple):
    """A list of nodes: the scope it makes and where that sits."""

    key: str
    parent: str | None
    owner: str | None
    port: int | None
    depth: int
    dead: bool
    marked: bool
    """The arm it is the body of is edited."""


class _Body(NamedTuple):
    first: str | None
    tail: str | None
    """The node control runs off the end of the list from; None where the list ends before."""
    falls: bool
    size: int
    dirty: bool


class _Build:
    def __init__(self, proj: Projection, routine: ir.Routine, seen: tuple[ir.Header, ...]) -> None:
        self.proj, self.routine, self.seen = proj, routine, seen
        self.made: dict[str, GNode] = {}
        self.order: list[str] = []
        self.scopes: dict[str, Scope] = {}
        self.edges: list[Edge] = []

    def edge(self, kind: EdgeKind, src: str, dst: str | None, port: int | None = None) -> None:
        self.edges.append(Edge(kind, src, dst, port))

    def run(self) -> RoutineGraph:
        name = self.routine.name
        self.order.append(ENTRY)
        self.made[ENTRY] = Entry(name)
        body = self.body(self.routine.body, _Placement(ROOT, None, None, None, 0, False, False))
        if body.first is None:
            self.made[ENTRY] = Entry(name, falls_off=True)
        else:
            self.edge(EdgeKind.NEXT, ENTRY, body.first)
        if body.tail is not None:
            self.made[body.tail] = replace(self.made[body.tail], falls_off=True)
        root = self.scopes[ROOT]
        self.scopes[ROOT] = replace(root, nodes=(ENTRY, *root.nodes))
        return RoutineGraph(
            name,
            {key: self.made[key] for key in self.order},
            self.scopes,
            tuple(self.edges),
            tuple(header.name for header in self.seen),
            body.size,
            body.dirty or name in self.proj.touched,
        )

    def body(self, nodes: list[ir.Node], placement: _Placement) -> _Body:
        """A list of nodes as a scope, its statements chained by `next`."""
        stmts: list[str] = []
        flow: list[str] = []
        first: str | None = None
        flowing: str | None = None
        ended, size, dirty = False, 0, placement.marked
        for node in nodes:
            exit_, got, inner = self.stmt(
                node, placement.key, placement.depth, placement.dead or ended
            )
            if first is None:
                first = node.id
            if flowing is not None:
                self.edge(EdgeKind.NEXT, flowing, node.id)
            flowing = exit_
            ended = ended or exit_ is None
            stmts.append(node.id)
            flow.append(node.id)
            if exit_ is not None and exit_ != node.id:
                flow.append(exit_)
            size += got
            dirty = dirty or inner
        self.scopes[placement.key] = Scope(
            placement.key,
            placement.parent,
            placement.owner,
            placement.port,
            placement.depth,
            tuple(stmts),
            tuple(flow),
            size,
            dirty,
        )
        return _Body(first, None if ended else flowing, not ended, size, dirty)

    def stmt(self, node: ir.Node, key: str, depth: int, dead: bool) -> tuple[str | None, int, bool]:
        """Build a statement and all under it: its exit, None where it is terminal, its size and
        whether it or anything in it is edited."""
        if not node.id:
            raise ValueError(f"{self.routine.name}: a node has no id")
        self.order.append(node.id)
        terminal = is_terminal(node)
        ports: tuple[Port, ...] = ()
        join: str | None = None
        size, inner = 1, False
        if isinstance(node, ir.Block):
            ports, join, more, inner = self.block(node, key, depth, dead, terminal)
            size += more
        edited = self.proj._flagged(node)
        self.made[node.id] = Stmt(
            id=node.id,
            kind=cat.kind_of(node),
            opcode=node.opcode,
            title=cat.title(node),
            summary=cat.summary(node, self.proj.words, self.refs(node)),
            confidence=cat.confidence(node),
            args=dict(node.args),
            pc=node.pc,
            origin=node.origin,
            close=node.close if isinstance(node, ir.Block) else None,
            scope=key,
            depth=depth,
            size=size,
            ports=ports,
            join=join,
            end=_end_of(node),
            chance=cat.chance(node) if isinstance(node, ir.Block) else None,
            yields=node.opcode.resume,
            terminal=terminal,
            dead=dead,
            falls_off=False,
            edited=edited,
            new=node.pc is None and node.origin != node.id,
            inner_edits=inner,
        )
        self.links(node)
        if join is not None:
            self.order.append(join)
            self.made[join] = Join(join, node.id, key, depth, dead, False)
        return (None if terminal else join or node.id), size, edited or inner

    def block(
        self, block: ir.Block, key: str, depth: int, dead: bool, terminal: bool
    ) -> tuple[tuple[Port, ...], str | None, int, bool]:
        """The ports of a block, each with its body a scope, and the join they meet at."""
        shape = block.opcode.shape
        loop = shape is Shape.REPEAT
        spec = cat.ports(block, self.proj.words)
        wanted: list[tuple[str, list[ir.Node] | None, int | None]] = []
        if spec.head is not None:
            wanted.append((spec.head, block.head, None))
        wanted += [
            (name, arm.body, index)
            for index, (arm, name) in enumerate(zip(block.arms, spec.arms, strict=True))
        ]
        if (shape is Shape.IF_ELSE and not block.arms) or (
            shape is Shape.SWITCH and not any(arm.sub == 2 for arm in block.arms)
        ):
            wanted.append((_implicit(block), None, None))
        join = None if terminal or loop or not wanted else join_id(block.id)
        weights = [arm.args.get("weight") for arm in block.arms] if shape is Shape.RANDOM else []
        steps = [weight for weight in weights if isinstance(weight, int)]
        shares = cat.shares(steps) if weights and len(steps) == len(weights) else ()
        ports: list[Port] = []
        size, dirty = 0, False
        for index, (name, body, arm_index) in enumerate(wanted):
            arm = block.arms[arm_index] if arm_index is not None else None
            if body is None:
                if join is not None:
                    self.edge(EdgeKind.PORT, block.id, join, index)
                ports.append(Port.implicit(name))
                continue
            skey = head_key(block.id) if arm is None else arm.id
            marked = arm is not None and self.proj._flagged(arm)
            sub = self.body(body, _Placement(skey, key, block.id, index, depth + 1, dead, marked))
            if sub.first is not None:
                self.edge(EdgeKind.PORT, block.id, sub.first, index)
            elif loop:
                self.edge(EdgeKind.LOOP, block.id, block.id, index)
            elif join is not None:
                self.edge(EdgeKind.PORT, block.id, join, index)
            if sub.tail is not None:
                if loop:
                    self.edge(EdgeKind.LOOP, sub.tail, block.id)
                elif join is not None:
                    self.edge(EdgeKind.JOIN, sub.tail, join)
            weight = weights[arm_index] if arm_index is not None and weights else None
            ports.append(
                Port(
                    name=name,
                    scope=skey,
                    head=arm is None,
                    arm="" if arm is None else arm.id,
                    sub=None if arm is None else arm.sub,
                    args={} if arm is None else dict(arm.args),
                    weight=weight if isinstance(weight, int) else None,
                    share=shares[arm_index] if arm_index is not None and shares else None,
                    falls=sub.falls,
                    size=sub.size,
                    pc=None if arm is None else arm.pc,
                    origin=None if arm is None else arm.origin,
                    edited=marked,
                )
            )
            size += sub.size
            dirty = dirty or sub.dirty
        return tuple(ports), join, size, dirty

    def refs(self, node: ir.Node) -> dict[str, str]:
        """The routine each list operand leads to, where every header seen agrees."""
        out = {}
        for site in _sites(node):
            found = {target for header in self.seen for target in self.proj._targets(header, site)}
            if (
                site.index is not None
                and len(found) == 1
                and (target := next(iter(found))) is not None
            ):
                out[site.role or "routine"] = target
        return out

    def links(self, node: ir.Node) -> None:
        for site in _sites(node):
            grouped: dict[str | None, list[str]] = {}
            for header in self.seen:
                for target in self.proj._targets(header, site):
                    grouped.setdefault(target, []).append(header.name)
            for target, names in (grouped or {None: []}).items():
                link = Link(
                    site.kind, site.role, slot(site.field).name, site.index, target, tuple(names)
                )
                self.edges.append(Edge(EdgeKind.LINK, node.id, None, None, link))


def _end_of(node: ir.Node) -> cat.EndKind | None:
    if isinstance(node, ir.Insn) and node.opcode.flow is Flow.END:
        kind = node.args.get("kind")
        return cat.end_kind(kind) if isinstance(kind, int) else None
    return None


def _implicit(block: ir.Block) -> str:
    """The name of the port a block has no arm for: an if's else, a switch's default."""
    arm = ir.Arm(1 if block.opcode.shape is Shape.IF_ELSE else 2, {}, [])
    return cat.ports(replace(block, arms=[*block.arms, arm])).arms[-1]


# ---- overview


@dataclass(frozen=True)
class Caller:
    routine: str
    sites: int


@dataclass(frozen=True)
class RoutineInfo:
    name: str
    nodes: int
    headers: tuple[str, ...]
    """The headers that run it."""
    variants: tuple[int, ...]
    """The map types of those headers: an edit here changes all of them."""
    callers: tuple[Caller, ...]
    """The other routines that lead to it, by link sites."""
    entries: tuple[str, ...]
    """The entry points the game starts it as: Top, On notice."""
    edited: bool
    new: bool
    hint: str = ""
    """What it does at a glance (`catalogue.hint`)."""

    @property
    def reached_from(self) -> int:
        return len(self.callers)

    @property
    def shared(self) -> bool:
        """Run by several headers."""
        return len(self.headers) > 1


@dataclass(frozen=True)
class CallEdge:
    src: str
    dst: str
    kind: str
    count: int


@dataclass(frozen=True)
class EntryRoutine:
    point: cat.EntryPoint
    routine: str | None
    """None where the header has no list there or the slot is empty."""


@dataclass(frozen=True)
class ListSlot:
    index: int
    name: str | None
    kind: str
    """routine, data, extern or empty."""


@dataclass(frozen=True)
class ListView:
    field: int
    table: str
    info: cat.ListInfo
    slots: tuple[ListSlot, ...]


@dataclass(frozen=True)
class Group:
    name: str
    """One of `catalogue.GROUPS`."""
    lists: tuple[ListView, ...]
    routines: tuple[str, ...]
    """Each once, in slot order."""


@dataclass(frozen=True)
class HeaderView:
    name: str
    variants: tuple[int, ...]
    entry_points: tuple[EntryRoutine, ...]
    groups: tuple[Group, ...]
    routines: tuple[str, ...]
    """Everything the header runs."""
    unlisted: tuple[str, ...]
    """Run through links only: in none of its lists."""
    calls: tuple[CallEdge, ...]


@dataclass(frozen=True)
class Overview:
    row: int
    headers: tuple[HeaderView, ...]
    routines: dict[str, RoutineInfo]

    def header(self, name: str) -> HeaderView:
        return next(header for header in self.headers if header.name == name)


def edited_ids(source: EditSet | Applied) -> frozenset[str]:
    """The ids an edit changes: the native nodes an edit set edits, or in an applied program the
    new code of the routines it touched."""
    if isinstance(source, EditSet):
        return frozenset(
            node_id for node_id, node_edit in source.nodes.items() if not node_edit.is_empty()
        )
    touched = set(source.touched)
    return frozenset(
        x.id
        for routine in source.program.routines()
        if routine.name in touched
        for x in ir.walk(routine.body)
        if x.pc is None and x.id
    )


def moved_branches(applied: Applied) -> set[str]:
    """The branches that the shares of a combat table gave other draws, but for those they added."""
    shares = (share for column in applied.shares.values() for share in column)
    return {share.arm for share in shares if share.arm == share.key and share.now != share.was}


class Projection:
    """A program's graphs, one routine at a time. Build another after an edit: it holds what the
    program had."""

    def __init__(
        self,
        source: ir.Program | Applied,
        edited: Collection[str] = (),
        words: cat.Words = cat.NO_WORDS,
    ) -> None:
        self.program = source.program if isinstance(source, Applied) else source
        self.touched = frozenset(source.touched) if isinstance(source, Applied) else frozenset()
        self.edited = frozenset(edited)
        self.words = words
        self.routines = {routine.name: routine for routine in self.program.routines()}
        self.headers = {header.name: header for header in self.program.headers()}
        self.tables = self.program.tables()
        self._graphs: dict[tuple[str, str | None], RoutineGraph] = {}
        self._names: dict[tuple[str, int, int | None], tuple[str | None, ...]] = {}
        self._overview: Overview | None = None

    @cached_property
    def reach(self) -> dict[str, tuple[str, ...]]:
        return self.program.reach()

    def routine(self, name: str, header: str | None = None) -> RoutineGraph:
        """The graph of a routine; its links are resolved through `header`, by default through
        every header that runs it (all of them where none does). KeyError for an unknown name."""
        key = (name, header)
        if key not in self._graphs:
            routine = self.routines[name]
            seen: tuple[ir.Header, ...] = ()
            if header is not None:
                seen = (self.headers[header],)
            else:
                run = self.reach.get(name, ())
                seen = tuple(self.headers[header_name] for header_name in run) or tuple(
                    self.headers.values()
                )
            self._graphs[key] = _Build(self, routine, seen).run()
        return self._graphs[key]

    def _targets(self, header: ir.Header, site: _Site) -> tuple[str | None, ...]:
        """The routines a link site leads to under one header; None for a slot with nothing."""
        key = (header.name, site.field, site.index)
        if key not in self._names:
            if site.index is None:
                target = header.fields[site.field] if site.field < len(header.fields) else None
                slots = (
                    self.tables[target].slots
                    if isinstance(target, str) and target in self.tables
                    else []
                )
                names = [x for x in slots if isinstance(x, str) and x in self.routines]
                self._names[key] = tuple(dict.fromkeys(names)) or (None,)
            else:
                found = self.program.entry(header, Ref("goto", site.field, site.index), self.tables)
                self._names[key] = (found if found in self.routines else None,)
        return self._names[key]

    def _flagged(self, x: ir.Located) -> bool:
        return x.pc is None or x.id in self.edited

    def overview(self) -> Overview:
        if self._overview is None:
            self._overview = self._build_overview()
        return self._overview

    def _build_overview(self) -> Overview:
        program, reach = self.program, self.reach
        sites = {
            routine.name: [
                (node.id, index, site)
                for node in ir.walk(routine.body)
                if isinstance(node, ir.Insn | ir.Block)
                for index, site in enumerate(_sites(node))
            ]
            for routine in program.routines()
        }
        callers: dict[str, Counter[str]] = defaultdict(Counter)
        counted: set[tuple[str, str, int, str]] = set()
        views = []
        for header in program.headers():
            names = tuple(
                routine.name for routine in program.routines() if header.name in reach[routine.name]
            )
            calls: Counter[tuple[str, str, str]] = Counter()
            for src in names:
                for nid, index, site in sites[src]:
                    for dst in self._targets(header, site):
                        if dst is None:
                            continue
                        calls[(src, dst, site.kind)] += 1
                        if dst != src and (src, nid, index, dst) not in counted:
                            counted.add((src, nid, index, dst))
                            callers[dst][src] += 1
            groups = self._groups(header)
            listed = {name for group in groups for name in group.routines}
            views.append(
                HeaderView(
                    header.name,
                    header.variants,
                    self._entry_points(header),
                    groups,
                    names,
                    tuple(name for name in names if name not in listed),
                    tuple(CallEdge(*edge_key, call) for edge_key, call in calls.items()),
                )
            )
        entries: dict[str, dict[str, None]] = defaultdict(dict)
        for view in views:
            for entry in view.entry_points:
                if entry.routine is not None:
                    entries[entry.routine][entry.point.title] = None
        infos = {}
        for routine in program.routines():
            nodes, edited = 0, routine.name in self.touched
            for x in ir.walk(routine.body):
                nodes += isinstance(x, ir.Insn | ir.Block)
                edited = edited or self._flagged(x)
            header_names = reach[routine.name]
            infos[routine.name] = RoutineInfo(
                routine.name,
                nodes,
                header_names,
                tuple(
                    sorted(
                        {
                            variant
                            for header_name in header_names
                            for variant in self.headers[header_name].variants
                        }
                    )
                ),
                tuple(Caller(src, call) for src, call in callers[routine.name].items()),
                tuple(entries[routine.name]),
                edited,
                routine.address is None,
                cat.hint(routine, self.words),
            )
        return Overview(program.row, tuple(views), infos)

    def _entry_points(self, header: ir.Header) -> tuple[EntryRoutine, ...]:
        out = []
        for entry_point in cat.ENTRY_POINTS:
            name = self.program.entry(
                header, Ref("goto", LISTS[entry_point.list_name], entry_point.index), self.tables
            )
            out.append(EntryRoutine(entry_point, name if name in self.routines else None))
        return tuple(out)

    def _groups(self, header: ir.Header) -> tuple[Group, ...]:
        grouped: dict[str, list[ListView]] = {}
        for field_index, table_name in enumerate(header.fields):
            if not isinstance(table_name, str) or table_name not in self.tables:
                continue
            info = cat.list_info(field_index)
            slots = tuple(
                self._slot(index, entry)
                for index, entry in enumerate(self.tables[table_name].slots)
            )
            grouped.setdefault(info.group, []).append(
                ListView(field_index, table_name, info, slots)
            )
        return tuple(
            Group(
                group,
                tuple(grouped[group]),
                tuple(
                    dict.fromkeys(
                        slot_info.name
                        for view in grouped[group]
                        for slot_info in view.slots
                        if slot_info.name is not None and slot_info.kind == "routine"
                    )
                ),
            )
            for group in cat.GROUPS
            if group in grouped
        )

    def _slot(self, index: int, entry: ir.Entry) -> ListSlot:
        match entry:
            case None:
                return ListSlot(index, None, "empty")
            case ir.External():
                return ListSlot(index, None, "extern")
            case _:
                return ListSlot(index, entry, "routine" if entry in self.routines else "data")
