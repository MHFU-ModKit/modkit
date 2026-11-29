# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the Brain tab's graph pane and outline show of the native AI script, laid out. No toolkit:
the pane draws these specs and the outline lists these rows.

    proj = Projection(built.applied, edited, words)           # `mhfu.em.script.graph`
    scene(proj.routine("base_0"), ROOT)                       # one scope: a routine or an arm
    plan(routine_graph, key).place(sizes)                     # the second pass, with drawn sizes
    outline(proj.overview(), "h0", names=bf_names)            # the outline, by meaning

A scope is a column of statements top to bottom, the routine's own or an arm's. A block whose arms
fit (`collapse` nodes or fewer) is drawn in line: its arms are framed columns to the right of
the column, each under the block, and its join sits below them in the column again. A bigger
block is one compact node that opens as the scopes of its arms. The layout is never stored: the
same program gives the same scene. `place` takes the sizes the pane drew the nodes at (the
Behaviour tab's two passes); `scene` takes the estimate. Link edges are badges, not wires.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property

from mhfu.em.script import catalogue as cat
from mhfu.em.script import source
from mhfu.em.script.check import Finding
from mhfu.em.script.graph import (
    ENTRY,
    ROOT,
    Caller,
    Crumb,
    Edge,
    EdgeKind,
    Entry,
    Join,
    ListSlot,
    ListView,
    Overview,
    RoutineGraph,
    Stmt,
    head_key,
)

from mhfu_studio.monster.node_size import FRAME_BOTTOM, FRAME_PAD, FRAME_TOP, NODE_W, SUMMARY_LINES

Point = tuple[float, float]
Size = tuple[float, float]

COLLAPSE = 12
"""Nodes a block may hold and still be drawn in line."""
IN, OUT = "in", "out"
"""A node's input, and its one output when it has no ports; a block's ports are `p<i>`."""
LEVELS = ("error", "warning", "info")
"""A finding's levels, worst first."""
UNLISTED = "Linked only"
"""The outline's section for routines no list names, which are reached by links alone."""
DEEP = "deep"

# the estimate of a node's size stands in until the pane has drawn it
TITLE_H, LINE_H = 38.0, 14.0
SUMMARY_COLS = 24
JOIN_HEIGHT = 30.0
NODE_GAP, COLUMN_GAP, ARM_DROP = 26.0, 46.0, 24.0
"""The room between a column's nodes, between two columns, and from a block down to its arms'
frames (the arms' wires run in the middle of it)."""
EDGE = 14.0
"""How far a loop's wire stands off its node."""


def named(routine: str, labels: Mapping[str, str]) -> str:
    """A routine as the user knows it: `Charge combo (call_3)`, or its name where it has none."""
    return _called(routine, labels.get(routine, ""))


def _called(routine: str, label: str) -> str:
    return f"{label} ({routine})" if label else routine


# ---- specs


@dataclass(frozen=True)
class PortSpec:
    """One output of a block: where one of its cases leads."""

    key: str
    """Its name on the node, `p<i>`; a catalogue name may repeat (two branches of 8/32)."""
    name: str
    """The catalogue's: then, else, case 2, otherwise, 8/32."""
    share: int | None
    """A pick's steps of the draw, of `cat.DRAW`."""
    weight: int | None
    scope: str | None
    """The scope its body is; None for a case the block has no arm for."""
    arm: str
    """The arm's id; empty for the head and an implicit case."""
    size: int
    falls: bool
    """Control goes on to the join from here."""
    edited: bool


@dataclass(frozen=True)
class Open:
    """A way into a compact block: the scope of one of its ports."""

    scope: str
    name: str
    size: int


@dataclass(frozen=True)
class LinkBadge:
    """Where a call, goto or walk leads, as a badge on its node."""

    kind: str
    role: str
    list: str
    index: int | None
    target: str | None
    """The routine; None for an empty slot or one outside the program."""
    text: str
    headers: tuple[str, ...]


@dataclass(frozen=True)
class Box:
    """One node as the pane draws it. Its wires start at `ports` (a block) or `out`, and end at
    `in`."""

    id: str
    kind: str
    """The role the pane tints it by: a catalogue kind in lower case, or entry, join."""
    title: str
    summary: str
    position: Point
    size: Size
    ports: tuple[PortSpec, ...] = ()
    inputs: tuple[str, ...] = (IN,)
    exit: bool = False
    """Control leaves it through `out`."""
    badge: str = ""
    links: tuple[LinkBadge, ...] = ()
    compact: bool = False
    """A block drawn as one node, `opens` its scopes."""
    opens: tuple[Open, ...] = ()
    nodes: int = 1
    """The statements it stands for."""
    edited: bool = False
    new: bool = False
    inner: bool = False
    """Something under it is edited (a compact block shows it)."""
    dead: bool = False
    falls_off: bool = False
    terminal: bool = False
    confidence: cat.Confidence = cat.Confidence.HIGH
    """A compact block: the lowest of what it holds."""
    findings: int = 0
    """A compact block: counting what it holds."""
    level: str | None = None
    """The worst of its findings."""
    tip: str = ""

    @property
    def outputs(self) -> tuple[str, ...]:
        return (*(port.key for port in self.ports), *((OUT,) if self.exit else ()))

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (*self.position, *self.size)


@dataclass(frozen=True)
class Frame:
    """An arm's frame: its title, the nodes in it (nested arms' too) and where it is."""

    id: str
    """The arm's scope."""
    title: str
    nodes: tuple[str, ...]
    role: str
    position: Point
    size: Size
    depth: int
    edited: bool

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (*self.position, *self.size)


@dataclass(frozen=True)
class Wire:
    """A flow edge as a polyline from the anchor of `src_port` to the anchor of `dst_port`."""

    kind: EdgeKind
    src: str
    src_port: str
    dst: str
    dst_port: str
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Scene:
    """One scope, drawn."""

    routine: str
    scope: str
    crumbs: tuple[Crumb, ...]
    nodes: tuple[Box, ...]
    """In flow order."""
    frames: tuple[Frame, ...]
    """Outermost first."""
    wires: tuple[Wire, ...]
    size: Size
    plan: Plan = field(compare=False, repr=False)

    def box(self, nid: str) -> Box:
        return self._by_id[nid]

    @cached_property
    def _by_id(self) -> dict[str, Box]:
        return {box.id: box for box in self.nodes}

    def placed(self, sizes: Mapping[str, Size]) -> Scene:
        """The same scene laid out again at the sizes the pane drew its nodes at."""
        return self.plan.place(sizes)


# ---- what a scope shows


def _stmt(routine_graph: RoutineGraph, nid: str) -> Stmt:
    node = routine_graph.nodes[nid]
    if not isinstance(node, Stmt):
        raise KeyError(nid)
    return node


def _shown(
    routine_graph: RoutineGraph, key: str, collapse: int
) -> tuple[tuple[str, ...], frozenset[str]]:
    """The nodes a scope draws, in flow order, and the blocks it draws compact (which have no
    join of their own: the node is the whole block)."""
    ids: list[str] = [ENTRY] if key == ROOT else []
    compact: set[str] = set()

    def visit(key: str) -> None:
        for sid in routine_graph.scopes[key].body:
            stmt = _stmt(routine_graph, sid)
            ids.append(sid)
            if not stmt.block:
                continue
            if stmt.size > collapse:
                compact.add(sid)
                continue
            for port in stmt.ports:
                if port.scope is not None:
                    visit(port.scope)
            if stmt.join is not None:
                ids.append(stmt.join)

    visit(key)
    return tuple(ids), frozenset(compact)


def _under(routine_graph: RoutineGraph, stmt: Stmt) -> Iterator[Stmt]:
    """The statements inside a block, at any depth."""
    for port in stmt.ports:
        if port.scope is None:
            continue
        for sid in routine_graph.scopes[port.scope].body:
            inner = _stmt(routine_graph, sid)
            yield inner
            yield from _under(routine_graph, inner)


def _owners(routine_graph: RoutineGraph) -> dict[str, str]:
    """The block each arm id belongs to."""
    return {
        port.arm: node.id
        for node in routine_graph.nodes.values()
        if isinstance(node, Stmt)
        for port in node.ports
        if port.arm
    }


def _tally(routine_graph: RoutineGraph, findings: Sequence[Finding]) -> dict[str, list[Finding]]:
    """The findings of this routine by the node they are about: an arm's by its block's, a
    routine's own by the entry."""
    owner = _owners(routine_graph)
    out: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        if finding.node is None:
            if finding.item == routine_graph.name:
                out[ENTRY].append(finding)
            continue
        nid = owner.get(finding.node, finding.node)
        if nid in routine_graph.nodes and (
            finding.item is None or finding.item == routine_graph.name
        ):
            out[nid].append(finding)
    return out


def _worst(found: Sequence[Finding]) -> str | None:
    return min((finding.level for finding in found), key=_rank, default=None)


def _rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else len(LEVELS)


def estimate(summary: str) -> Size:
    """The size of a node with this summary as the pane draws it: a title and up to two lines."""
    lines = min(SUMMARY_LINES, math.ceil(len(summary) / SUMMARY_COLS)) if summary else 0
    return NODE_W, TITLE_H + LINE_H * lines


def _brief(title: str, summary: str) -> str:
    """A node's summary without its title, which the node shows above it."""
    if summary == title:
        return ""
    return summary.removeprefix(f"{title}: ")


def _badge(links: Sequence[LinkBadge], labels: Mapping[str, str]) -> str:
    """A node's links on its title bar: `→ call_3, Charge combo +2`."""
    targets = [(labels.get(link.target) or link.target) if link.target else "?" for link in links]
    return (
        "→ " + ", ".join(targets[:2]) + (f" +{len(targets) - 2}" if len(targets) > 2 else "")
        if targets
        else ""
    )


def _links(
    routine_graph: RoutineGraph, nid: str, labels: Mapping[str, str]
) -> tuple[LinkBadge, ...]:
    out = []
    for edge in routine_graph.out(nid):
        if edge.kind is not EdgeKind.LINK or edge.link is None:
            continue
        link = edge.link
        way = f"{link.kind} {link.role}".strip()
        location = f"{link.list}[{link.index}]" if link.index is not None else link.list
        text = (
            f"{way} to {named(link.target, labels)}"
            if link.target
            else f"{way} to {location}: nothing"
        )
        out.append(
            LinkBadge(link.kind, link.role, link.list, link.index, link.target, text, link.headers)
        )
    return tuple(out)


def _ports(stmt: Stmt) -> tuple[PortSpec, ...]:
    return tuple(
        PortSpec(
            f"p{index}",
            port.name,
            port.share,
            port.weight,
            port.scope,
            port.arm,
            port.size,
            port.falls,
            port.edited,
        )
        for index, port in enumerate(stmt.ports)
    )


def _tip(meaning: str, conf: cat.Confidence, found: Sequence[Finding]) -> str:
    lines = [meaning]
    if conf is not cat.Confidence.HIGH:
        lines.append(f"{conf.label} confidence in what this means")
    lines += [f"{finding.level}: {finding.text}" for finding in found]
    return "\n".join(lines)


class _Boxes:
    """A scope's nodes, as `plan` makes them; geometry is `place`'s."""

    def __init__(
        self,
        routine_graph: RoutineGraph,
        key: str,
        collapse: int,
        findings: Sequence[Finding],
        labels: Mapping[str, str],
    ) -> None:
        self.routine_graph, self.key, self.collapse, self.labels = (
            routine_graph,
            key,
            collapse,
            labels,
        )
        self.found = _tally(routine_graph, findings)
        self.ids, self.compact = _shown(routine_graph, key, collapse)

    def boxes(self) -> list[Box]:
        return [self.box(nid) for nid in self.ids]

    def box(self, nid: str) -> Box:
        node = self.routine_graph.nodes[nid]
        if isinstance(node, Entry):
            return self.entry(node)
        if isinstance(node, Join):
            return self.join(node)
        return self.stmt(_stmt(self.routine_graph, nid))

    def entry(self, entry_node: Entry) -> Box:
        found = self.found.get(ENTRY, [])
        summary = "empty" if entry_node.falls_off else f"{self.routine_graph.size} nodes"
        return Box(
            ENTRY,
            "entry",
            named(self.routine_graph.name, self.labels),
            summary,
            (0.0, 0.0),
            estimate(summary),
            exit=not entry_node.falls_off,
            inputs=(),
            nodes=0,
            edited=self.routine_graph.edited,
            dead=entry_node.dead,
            falls_off=entry_node.falls_off,
            findings=len(found),
            level=_worst(found),
            tip=_tip("where the routine starts", cat.Confidence.HIGH, found),
        )

    def join(self, join_node: Join) -> Box:
        owner = _stmt(self.routine_graph, join_node.owner)
        summary = f"after {owner.title}"
        return Box(
            join_node.id,
            "join",
            "Join",
            summary,
            (0.0, 0.0),
            (NODE_W, JOIN_HEIGHT),
            exit=True,
            nodes=0,
            dead=join_node.dead,
            falls_off=join_node.falls_off,
            tip="where the cases of the block meet",
        )

    def stmt(self, stmt: Stmt) -> Box:
        compact = stmt.id in self.compact
        inside = list(_under(self.routine_graph, stmt)) if compact else []
        found = [*self.found.get(stmt.id, [])]
        for x in inside:
            found += self.found.get(x.id, [])
        conf = min([stmt.confidence, *(x.confidence for x in inside)])
        links = _links(self.routine_graph, stmt.id, self.labels)
        summary = self.summary(stmt) if compact else _brief(stmt.title, stmt.summary)
        ports = () if compact else _ports(stmt)
        exits = not stmt.terminal and (compact or stmt.join is None)
        return Box(
            stmt.id,
            stmt.kind.name.lower(),
            stmt.title,
            summary,
            (0.0, 0.0),
            estimate(summary),
            ports=ports,
            exit=exits,
            badge=_badge(links, self.labels),
            links=links,
            compact=compact,
            opens=tuple(
                Open(port.scope, port.name, port.size)
                for port in stmt.ports
                if port.scope and compact
            ),
            nodes=stmt.size,
            edited=stmt.edited,
            new=stmt.new,
            inner=stmt.inner_edits or any(x.edited for x in inside),
            dead=stmt.dead,
            falls_off=stmt.falls_off,
            terminal=stmt.terminal,
            confidence=conf,
            findings=len(found),
            level=_worst(found),
            tip=_tip(cat.entry(stmt.opcode).meaning, conf, found),
        )

    @staticmethod
    def summary(stmt: Stmt) -> str:
        """`random · 4 branches · 37 nodes`: what is inside, as one line."""
        parts = [x for x in [_brief(stmt.title, stmt.summary)] if x]
        if len(stmt.ports) > 1:
            parts.append(f"{len(stmt.ports)} branches")
        return " · ".join([*parts, f"{stmt.size} nodes"])


@dataclass(frozen=True)
class Plan:
    """A scope's nodes before they are placed, as the Behaviour tab's `rows.Plan` is."""

    routine_graph: RoutineGraph
    scope: str
    collapse: int
    crumbs: tuple[Crumb, ...]
    boxes: tuple[Box, ...]
    """At the origin, at the estimated size."""
    compact: frozenset[str]

    def place(self, sizes: Mapping[str, Size] | None = None) -> Scene:
        """Positions from the drawn `sizes` (the estimate for a node not in them)."""
        return _place(self, sizes or {})


def plan(
    routine_graph: RoutineGraph,
    scope: str = ROOT,
    collapse: int = COLLAPSE,
    findings: Sequence[Finding] = (),
    labels: Mapping[str, str] | None = None,
) -> Plan:
    """The scope `scope` of a routine's graph: its nodes, the blocks over `collapse` nodes
    compact. `findings` count on the node they name, `labels` are the user's names for routines.
    KeyError for a scope the routine has not."""
    names = labels or {}
    builder = _Boxes(routine_graph, scope, collapse, findings, names)
    crumbs = routine_graph.crumbs(scope)
    crumbs = (replace(crumbs[0], label=named(routine_graph.name, names)), *crumbs[1:])
    return Plan(routine_graph, scope, collapse, crumbs, tuple(builder.boxes()), builder.compact)


def scene(
    routine_graph: RoutineGraph,
    scope: str = ROOT,
    collapse: int = COLLAPSE,
    findings: Sequence[Finding] = (),
    labels: Mapping[str, str] | None = None,
) -> Scene:
    """`plan` placed at the estimated sizes."""
    return plan(routine_graph, scope, collapse, findings, labels).place()


# ---- layout


class _Layout:
    def __init__(self, plan: Plan, sizes: Mapping[str, Size]) -> None:
        self.plan, self.routine_graph = plan, plan.routine_graph
        self.boxes = {box.id: box for box in plan.boxes}
        self.sizes = {box.id: sizes.get(box.id, box.size) for box in plan.boxes}
        self.positions: dict[str, Point] = {}
        self.frames: list[Frame] = []

    def column(self, key: str, x: float, y: float) -> tuple[Size, list[str]]:
        """The statements of a scope as a column from (x, y): its extent, the ids placed."""
        body = self.routine_graph.scopes[key].body
        placed: list[str] = []
        stack = [*([ENTRY] if key == ROOT else []), *body]
        joins = [join_node for sid in body if (join_node := self.join_of(sid)) is not None]
        spine = max((self.sizes[stmt_id][0] for stmt_id in (*stack, *joins)), default=0.0)
        right, cursor = x + spine, y
        for sid in stack:
            width, height = self.sizes[sid]
            self.positions[sid] = (x, cursor)
            placed.append(sid)
            end = cursor + height
            if (
                sid != ENTRY
                and (stmt := _stmt(self.routine_graph, sid)).block
                and sid not in self.plan.compact
            ):
                end, right = self.arms(stmt, x, spine, end, right, placed)
            cursor = end + NODE_GAP
        return (right - x, max(cursor - NODE_GAP - y, 0.0)), placed

    def join_of(self, sid: str) -> str | None:
        node = self.routine_graph.nodes[sid]
        return node.join if isinstance(node, Stmt) and sid not in self.plan.compact else None

    def arms(
        self, stmt: Stmt, x: float, spine: float, end: float, right: float, placed: list[str]
    ) -> tuple[float, float]:
        """The arms of an in-line block in frames to the right of the column, then its join below
        them: the bottom of the block and the right edge of the column."""
        left, bottom = x + spine + COLUMN_GAP, end
        for port in stmt.ports:
            key = port.scope
            if key is None or not self.routine_graph.scopes[key].body:
                continue
            top = end + ARM_DROP
            (width, height), inner = self.column(key, left + FRAME_PAD, top + FRAME_TOP)
            size = (width + 2 * FRAME_PAD, FRAME_TOP + height + FRAME_BOTTOM)
            depth = self.routine_graph.scopes[key].depth
            role = self.boxes[stmt.id].kind
            self.frames.append(
                Frame(key, port.name, tuple(inner), role, (left, top), size, depth, port.edited)
            )
            placed += inner
            bottom = max(bottom, top + size[1])
            right = max(right, left + size[0])
            left += size[0] + COLUMN_GAP
        if stmt.join is not None:
            self.positions[stmt.join] = (x, bottom + NODE_GAP)
            placed.append(stmt.join)
            bottom += NODE_GAP + self.sizes[stmt.join][1]
        return bottom, right


def _place(plan: Plan, sizes: Mapping[str, Size]) -> Scene:
    lay = _Layout(plan, sizes)
    (width, height), _ = lay.column(plan.scope, 0.0, 0.0)
    boxes = tuple(
        replace(box, position=lay.positions[box.id], size=lay.sizes[box.id]) for box in plan.boxes
    )
    frames = tuple(sorted(lay.frames, key=lambda frame: frame.depth))
    placed = {box.id: box for box in boxes}
    wires = tuple(_wires(plan, placed, {frame.id: frame for frame in frames}))
    return Scene(
        plan.routine_graph.name,
        plan.scope,
        plan.crumbs,
        boxes,
        frames,
        wires,
        (width, height),
        plan,
    )


# ---- wires


def _bottom(box: Box, key: str) -> Point:
    """Where an output leaves a node: along its bottom edge, in the order of its outputs."""
    outs = box.outputs
    x, y = box.position
    width, height = box.size
    return x + width * (outs.index(key) + 1) / (len(outs) + 1), y + height


def _top(box: Box) -> Point:
    return box.position[0] + box.size[0] / 2, box.position[1]


def _down(start: Point, end: Point, mid: float) -> tuple[Point, ...]:
    """Down from `start`, across at height `mid`, down to `end`; straight where they line up."""
    if abs(start[0] - end[0]) < 0.5:
        return (start, end)
    return (start, (start[0], mid), (end[0], mid), end)


def _wires(plan: Plan, boxes: Mapping[str, Box], frames: Mapping[str, Frame]) -> Iterator[Wire]:
    routine_graph = plan.routine_graph
    for edge in routine_graph.edges:
        if edge.kind is EdgeKind.LINK:
            continue
        src, dst = _src(routine_graph, edge, plan.compact), edge.dst
        if src is None or dst is None or src not in boxes or dst not in boxes:
            continue
        source_box, target_box = boxes[src], boxes[dst]
        key = f"p{edge.port}" if edge.port is not None else OUT
        if key not in source_box.outputs:
            continue
        yield Wire(
            edge.kind,
            src,
            key,
            dst,
            IN,
            _route(routine_graph, edge, source_box, key, target_box, frames),
        )


def _src(routine_graph: RoutineGraph, edge: Edge, compact: frozenset[str]) -> str | None:
    """The node a wire starts at: a compact block stands for its join, and keeps none of what
    runs inside it."""
    node = routine_graph.nodes[edge.src]
    if isinstance(node, Join) and node.owner in compact:
        return node.owner
    if edge.kind is EdgeKind.PORT and edge.src in compact:
        return None
    return edge.src


def _route(
    routine_graph: RoutineGraph,
    edge: Edge,
    source_box: Box,
    key: str,
    target_box: Box,
    frames: Mapping[str, Frame],
) -> tuple[Point, ...]:
    start_point, end_point = _bottom(source_box, key), _top(target_box)
    match edge.kind:
        case EdgeKind.PORT if target_box.kind == "join":
            return _down(start_point, end_point, end_point[1] - NODE_GAP / 2)
        case EdgeKind.PORT:
            return _down(start_point, end_point, start_point[1] + ARM_DROP / 2)
        case EdgeKind.JOIN:
            return _down(start_point, end_point, end_point[1] - NODE_GAP / 2)
        case EdgeKind.LOOP:
            return _loop(
                routine_graph, edge, source_box, target_box, start_point, end_point, frames
            )
        case _:
            return _down(start_point, end_point, (start_point[1] + end_point[1]) / 2)


def _loop(
    routine_graph: RoutineGraph,
    edge: Edge,
    source_box: Box,
    target_box: Box,
    start_point: Point,
    end_point: Point,
    frames: Mapping[str, Frame],
) -> tuple[Point, ...]:
    """Back up to a repeat: out of the end of its body, round the right of the body's frame, in
    over the repeat; a body with nothing in it loops on the node."""
    above = end_point[1] - EDGE
    frame = frames.get(head_key(target_box.id))
    if frame is None:
        right = target_box.position[0] + target_box.size[0] + EDGE
        return (
            start_point,
            (start_point[0], start_point[1] + EDGE),
            (right, start_point[1] + EDGE),
            (right, above),
            (end_point[0], above),
            end_point,
        )
    side = frame.position[0] + frame.size[0] + COLUMN_GAP / 2
    low = start_point[1] + EDGE
    return (
        start_point,
        (start_point[0], low),
        (side, low),
        (side, above),
        (end_point[0], above),
        end_point,
    )


# ---- selection


def scope_of(routine_graph: RoutineGraph, nid: str) -> str | None:
    """The scope that holds a node, for show node: a statement's, a join's, the entry's; an arm
    or a head is a scope of its own. None for an id the routine has not."""
    if nid in routine_graph.scopes:
        return nid
    node = routine_graph.nodes.get(nid)
    return None if node is None else ROOT if isinstance(node, Entry) else node.scope


def scope_for(
    routine_graph: RoutineGraph, nid: str, current: str = ROOT, collapse: int = COLLAPSE
) -> str | None:
    """The scope to show to show a node: `current` where it draws the node already (in line in a
    block that fits), else the node's own scope."""
    if current in routine_graph.scopes and nid in _shown(routine_graph, current, collapse)[0]:
        return current
    return scope_of(routine_graph, nid)


def sibling(routine_graph: RoutineGraph, nid: str, step: int = 1) -> str | None:
    """The statement `step` places down the column of a statement, a negative step up it; None
    past either end. The entry's next is the routine's first statement."""
    if nid == ENTRY:
        body = routine_graph.scopes[ROOT].body
        return body[0] if step > 0 and body else None
    stmt = _stmt(routine_graph, nid)
    body = routine_graph.scopes[stmt.scope].body
    position = body.index(nid) + step
    return body[position] if 0 <= position < len(body) else None


# ---- the outline


@dataclass(frozen=True)
class OutlineRow:
    """A routine in the outline."""

    routine: str
    label: str
    """The user's name for it, empty for none."""
    nodes: int
    edited: bool
    new: bool
    findings: int
    level: str | None
    """The worst of its findings."""
    entry: str
    """What the game starts it as, `Top` or `On notice`; empty for none."""
    confidence: cat.Confidence | None
    """How sure the notes are of that."""
    shared: bool
    """Several headers run it: an edit here changes all their map types."""
    variants: tuple[int, ...]
    where: tuple[str, ...]
    """The list slots that name it: `base 0`."""
    callers: tuple[Caller, ...]
    """The routines that lead to it under this header, by sites; each is a link."""
    hint: str = ""
    """What it does at a glance (`catalogue.hint`)."""

    @property
    def reached_from(self) -> int:
        return len(self.callers)

    @property
    def text(self) -> str:
        return _called(self.routine, self.label)


@dataclass(frozen=True)
class OutlineList:
    """A header list as the outline shows it: the lists that name one table are one."""

    table: str
    fields: tuple[int, ...]
    names: tuple[str, ...]
    label: str
    """Short: `base`, `deep0-2`."""
    title: str
    confidence: cat.Confidence
    meaning: str
    slots: tuple[ListSlot, ...]


@dataclass(frozen=True)
class OutlineGroup:
    name: str
    """One of `catalogue.GROUPS`, or `UNLISTED`."""
    lists: tuple[OutlineList, ...]
    rows: tuple[OutlineRow, ...]
    """Each routine once, in slot order."""


@dataclass(frozen=True)
class Outline:
    header: str
    variants: tuple[int, ...]
    groups: tuple[OutlineGroup, ...]

    def rows(self, routine: str) -> list[OutlineRow]:
        """Where the outline lists a routine: once per group that holds it."""
        return [row for group in self.groups for row in group.rows if row.routine == routine]


def _merged(views: Sequence[ListView]) -> list[OutlineList]:
    """The lists of a group, the ones that name one table as one."""
    by_table: dict[str, list[ListView]] = {}
    for list_view in views:
        by_table.setdefault(list_view.table, []).append(list_view)
    out = []
    for table, table_views in by_table.items():
        infos = [list_view.info for list_view in table_views]
        names = tuple(info.name for info in infos)
        deep = all(name.startswith(DEEP) and name[len(DEEP) :].isdigit() for name in names)
        if len(table_views) == 1:
            label, title = names[0], infos[0].title
        elif deep:
            span = source.ranges(int(name[len(DEEP) :]) for name in names)
            label, title = f"{DEEP}{span}", f"Deep calls {span}"
        else:
            label, title = "/".join(names), " / ".join(info.title for info in infos)
        weakest = min(info.confidence for info in infos)
        out.append(
            OutlineList(
                table,
                tuple(list_view.field for list_view in table_views),
                names,
                label,
                title,
                weakest,
                infos[0].meaning,
                table_views[0].slots,
            )
        )
    return out


def _where(lists: Sequence[OutlineList], routine: str) -> tuple[str, ...]:
    return tuple(
        f"{listing.label} {slot.index}"
        for listing in lists
        for slot in listing.slots
        if slot.name == routine
    )


def outline(
    overview: Overview,
    header: str,
    names: Mapping[str, str] | None = None,
    findings: Sequence[Finding] = (),
) -> Outline:
    """The routines one header runs, in the groups the catalogue gives its lists, and the ones
    only links reach last. `names` are the user's labels for routines; `findings` count on the
    routine they are in. KeyError for a header the overview has not."""
    labels = names or {}
    if not any(head.name == header for head in overview.headers):
        raise KeyError(header)
    header_view = overview.header(header)
    found: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        if finding.item is not None:
            found[finding.item].append(finding)
    sites: dict[str, Counter[str]] = defaultdict(Counter)
    for call in header_view.calls:
        if call.src != call.dst:
            sites[call.dst][call.src] += call.count
    points: dict[str, list[cat.EntryPoint]] = defaultdict(list)
    for entry_point in header_view.entry_points:
        if entry_point.routine is not None:
            points[entry_point.routine].append(entry_point.point)

    def row(name: str, lists: Sequence[OutlineList]) -> OutlineRow:
        info = overview.routines[name]
        got = found.get(name, [])
        name_points = points.get(name, [])
        return OutlineRow(
            name,
            labels.get(name, ""),
            info.nodes,
            info.edited,
            info.new,
            len(got),
            _worst(got),
            ", ".join(info.title for info in name_points),
            min((info.confidence for info in name_points), default=None),
            info.shared,
            info.variants,
            _where(lists, name),
            tuple(Caller(src, count) for src, count in sites[name].items()),
            info.hint,
        )

    groups = []
    for group in header_view.groups:
        lists = _merged(group.lists)
        groups.append(
            OutlineGroup(
                group.name,
                tuple(lists),
                tuple(row(routine_name, lists) for routine_name in group.routines),
            )
        )
    if header_view.unlisted:
        groups.append(
            OutlineGroup(
                UNLISTED, (), tuple(row(routine_name, ()) for routine_name in header_view.unlisted)
            )
        )
    return Outline(header, header_view.variants, tuple(groups))
