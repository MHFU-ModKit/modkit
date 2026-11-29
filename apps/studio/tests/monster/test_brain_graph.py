# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's graph model: scenes and their layout, selection, the outline, the Code pane's
rows of an edited program."""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu_ai_script import build, edit, ir
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script.check import Finding
from mhfu_ai_script.editset import Anchor, EditSet, Insert, set_args
from mhfu_ai_script.graph import (
    ENTRY,
    ROOT,
    EdgeKind,
    Projection,
    RoutineGraph,
    edited_ids,
    head_key,
    join_id,
)
from mhfu_ai_script.opcodes import FIRST_DEEP, LISTS
from mhfu_studio.monster import brain, brain_graph
from mhfu_studio.monster.brain_graph import IN, OUT, Scene

from .conftest import program

Rect = tuple[float, float, float, float]


def enter(main: int = 0, sub: int = 1) -> ir.Insn:
    return edit.insn("enter", main, sub, 0)


def end(kind: int = 0) -> ir.Insn:
    return edit.insn("end", kind)


def toy(
    routines: dict[str, list[ir.Node]], lists: dict[str, list[str | None]] | None = None
) -> ir.Program:
    """Routines by name with ids `node<k>` and addresses on every node; `lists` fills the header's
    lists by name (`deep0` too), by default the base list holding the first routine."""
    lists = lists or {"base": [next(iter(routines))]}
    items: list[ir.Item] = [ir.Routine(name, body) for name, body in routines.items()]
    fields: list[ir.Entry] = [None] * FIRST_DEEP
    for name, slots in lists.items():
        slot = LISTS[name] if name in LISTS else FIRST_DEEP + int(name.removeprefix("deep"))
        fields += [None] * (slot + 1 - len(fields))
        fields[slot] = f"{name}_l"
        items.append(ir.Table(f"{name}_l", list(slots)))
    items.append(ir.Header("h0", fields, tuple(range(17))))
    brain_program = ir.Program(75, 0x1000, items)
    for index, node in enumerate(brain_program.nodes()):
        node.id, node.pc = f"n{index}", 0x1000 + 4 * index
    return brain_program


def first(brain_program: ir.Program) -> ir.Routine:
    return brain_program.routines()[0]


def graph(brain_program: ir.Program) -> RoutineGraph:
    return Projection(brain_program).routine(first(brain_program).name)


def block(node: ir.Node) -> ir.Block:
    assert isinstance(node, ir.Block)
    return node


def fit(count: int) -> ir.Block:
    """An if with `count` moves in it: the block is one node more."""
    return edit.if_("if_latch", then=[enter(1, index) for index in range(count)])


def nested() -> list[ir.Node]:
    """An if with an if and a move in it and an else, a pick with an empty branch, an end."""
    inner = edit.if_("if_enraged", then=[enter(0, 1)], else_=[enter(0, 2)])
    outer = edit.if_("if_latch", then=[inner, enter(2, 2)], else_=[enter(0, 3)])
    pick = edit.random([(8, [enter(1, 1)]), (8, [enter(1, 2), enter(1, 3)]), (8, [])])
    return [outer, pick, end()]


# ---- geometry


def inter(this_rect: Rect, other_rect: Rect, eps: float = 0.01) -> bool:
    return (
        this_rect[0] < other_rect[0] + other_rect[2] - eps
        and other_rect[0] < this_rect[0] + this_rect[2] - eps
        and this_rect[1] < other_rect[1] + other_rect[3] - eps
        and other_rect[1] < this_rect[1] + this_rect[3] - eps
    )


def within(inner: Rect, outer: Rect, eps: float = 0.01) -> bool:
    return (
        inner[0] >= outer[0] - eps
        and inner[1] >= outer[1] - eps
        and inner[0] + inner[2] <= outer[0] + outer[2] + eps
        and inner[1] + inner[3] <= outer[1] + outer[3] + eps
    )


def runs_through(start_point: brain_graph.Point, end_point: brain_graph.Point, rect: Rect) -> bool:
    segment = (
        min(start_point[0], end_point[0]),
        min(start_point[1], end_point[1]),
        abs(start_point[0] - end_point[0]),
        abs(start_point[1] - end_point[1]),
    )
    return inter(segment, rect, -0.5)


def problems(scene: Scene) -> list[str]:
    """What is wrong with a scene's geometry: nodes that overlap, frames that do not hold their
    nodes or meet another's, wires that are not square or run through a node."""
    out = []
    box_by_id = {box.id: box for box in scene.nodes}
    for first_box, second_box in itertools.combinations(scene.nodes, 2):
        if inter(first_box.rect, second_box.rect):
            out.append(f"nodes {first_box.id} {second_box.id} overlap")
    for frame in scene.frames:
        out += [
            f"{node_id} is out of {frame.id}"
            for node_id in frame.nodes
            if not within(box_by_id[node_id].rect, frame.rect)
        ]
        over = [
            box.id
            for box in scene.nodes
            if box.id not in frame.nodes and inter(box.rect, frame.rect)
        ]
        out += [f"{node_id} is over {frame.id}" for node_id in over]
    for frame, other_frame in itertools.combinations(scene.frames, 2):
        small, big = (
            (frame, other_frame)
            if len(frame.nodes) <= len(other_frame.nodes)
            else (other_frame, frame)
        )
        if set(frame.nodes) & set(other_frame.nodes):
            if not within(small.rect, big.rect):
                out.append(f"frame {small.id} sticks out of {big.id}")
        elif inter(frame.rect, other_frame.rect):
            out.append(f"frames {frame.id} {other_frame.id} overlap")
    for wire in scene.wires:
        first_box, second_box = box_by_id[wire.src], box_by_id[wire.dst]
        if abs(wire.points[0][1] - (first_box.position[1] + first_box.size[1])) > 0.01:
            out.append(f"wire {wire.src} {wire.dst} starts off its node")
        if (
            wire.kind is not EdgeKind.LOOP
            and abs(wire.points[-1][1] - second_box.position[1]) > 0.01
        ):
            out.append(f"wire {wire.src} {wire.dst} ends off its node")
        for start_point, end_point in itertools.pairwise(wire.points):
            if start_point[0] != end_point[0] and start_point[1] != end_point[1]:
                out.append(f"wire {wire.src} {wire.dst} is not square")
            through = [
                box.id
                for box in scene.nodes
                if box.id not in (wire.src, wire.dst)
                and runs_through(start_point, end_point, box.rect)
            ]
            out += [f"wire {wire.src} {wire.dst} runs through {node_id}" for node_id in through]
    return out


def test_a_scope_is_a_column_with_arms_to_its_right() -> None:
    brain_program = toy({"base_0": nested()})
    scene = brain_graph.scene(graph(brain_program))
    assert problems(scene) == []
    outer, pick, close = (node.id for node in first(brain_program).body)
    box_by_id = {box.id: box for box in scene.nodes}
    spine = [ENTRY, outer, join_id(outer), pick, join_id(pick), close]
    assert [node_id for node_id in box_by_id if node_id in spine] == spine
    assert (
        len({box_by_id[node_id].position[0] for node_id in spine}) == 1
    )  # one column, top to bottom
    y_values = [box_by_id[node_id].position[1] for node_id in spine]
    assert y_values == sorted(y_values) and len(set(y_values)) == len(y_values)
    frames = {frame.id: frame for frame in scene.frames}
    then = frames[head_key(outer)]
    assert (
        then.title == "then"
        and then.position[0] > box_by_id[outer].position[0] + box_by_id[outer].size[0]
    )
    assert (
        then.position[1] > box_by_id[outer].position[1] + box_by_id[outer].size[1]
    )  # under the block
    assert (
        box_by_id[join_id(outer)].position[1] >= then.position[1] + then.size[1]
    )  # its join under them
    assert [frame.title for frame in scene.frames if frame.depth == 1] == [
        "then",
        "else",
        "8/32",
        "8/32",
    ]
    inner = frames[head_key(block(block(first(brain_program).body[0]).head[0]).id)]
    assert inner.depth == 2 and within(inner.rect, then.rect) and set(inner.nodes) < set(then.nodes)
    assert (
        scene.size[1] >= box_by_id[close].position[1] + box_by_id[close].size[1]
        and scene.size[0] >= then.position[0] + then.size[0]
    )


def test_the_layout_is_the_same_every_time() -> None:
    first_scene = brain_graph.scene(graph(toy({"base_0": nested()})))
    second_scene = brain_graph.scene(graph(toy({"base_0": nested()})))
    assert first_scene == second_scene


def test_ports_and_wires() -> None:
    brain_program = toy({"base_0": nested()})
    scene = brain_graph.scene(graph(brain_program))
    outer, pick, close = (node.id for node in first(brain_program).body)
    box_by_id = {box.id: box for box in scene.nodes}
    assert box_by_id[ENTRY].inputs == () and box_by_id[ENTRY].outputs == (OUT,)
    assert box_by_id[outer].inputs == (IN,) and box_by_id[outer].outputs == ("p0", "p1")
    assert [(port.name, port.scope is not None) for port in box_by_id[outer].ports] == [
        ("then", True),
        ("else", True),
    ]
    ports = box_by_id[pick].ports
    assert [port.name for port in ports] == ["8/32"] * 4  # a name may repeat, a key does not
    assert [port.key for port in ports] == ["p0", "p1", "p2", "p3"] and {
        port.share for port in ports
    } == {8}
    assert [port.size for port in ports] == [1, 2, 0, 0]
    assert box_by_id[join_id(pick)].outputs == (OUT,)
    assert box_by_id[close].outputs == () and box_by_id[close].terminal
    wires = {(wire.src, wire.src_port, wire.dst, wire.dst_port) for wire in scene.wires}
    assert (ENTRY, OUT, outer, IN) in wires and (join_id(outer), OUT, pick, IN) in wires
    assert (pick, "p3", join_id(pick), IN) in wires  # an empty branch goes straight to the join
    assert {wire.kind for wire in scene.wires} == {EdgeKind.NEXT, EdgeKind.PORT, EdgeKind.JOIN}


def test_a_summary_does_not_repeat_the_title() -> None:
    brain_program = toy(
        {"base_0": [edit.insn("target_last_aware"), edit.insn("set_target", 2, 0, 0), enter(3, 4)]}
    )
    got = {
        box.id: (box.title, box.summary)
        for box in brain_graph.scene(graph(brain_program)).nodes
        if box.id != ENTRY
    }
    assert list(got.values()) == [
        ("Target last aware hunter", ""),
        ("Set target", "Kind 2 (walk stop), A 0, B 0"),
        ("Move", "Move (3, 4)"),
    ]


# ---- collapse


@pytest.mark.parametrize(
    ("count", "collapse", "compact"),
    [(11, 12, False), (12, 12, True), (12, 13, False), (3, 2, True), (0, 0, True)],
)
def test_a_block_over_the_threshold_is_one_node(count: int, collapse: int, compact: bool) -> None:
    target_block = fit(count)
    brain_program = toy({"base_0": [target_block, end()]})
    routine_graph = graph(brain_program)
    assert routine_graph.nodes[target_block.id].size == count + 1  # type: ignore[union-attr]
    scene = brain_graph.scene(routine_graph, ROOT, collapse)
    assert problems(scene) == []
    assert scene.box(target_block.id).compact is compact
    assert (join_id(target_block.id) in {x.id for x in scene.nodes}) is not compact
    assert (scene.frames == ()) is (compact or count == 0)
    if not compact:
        return
    box = scene.box(target_block.id)
    assert box.summary.endswith(f"2 branches · {count + 1} nodes") and box.ports == ()
    assert box.exit and box.outputs == (OUT,) and box.nodes == count + 1
    assert [(opening.scope, opening.name, opening.size) for opening in box.opens] == [
        (head_key(target_block.id), "then", count)
    ]
    # the wire out of the block is the join's: to what follows, the end
    assert {(wire.src, wire.dst) for wire in scene.wires} == {
        (ENTRY, target_block.id),
        (target_block.id, f"n{count + 1}"),
    }
    assert not any("#join" in wire.src + wire.dst for wire in scene.wires)


def test_a_compact_block_opens_as_the_scopes_of_its_ports() -> None:
    target_block = edit.if_(
        "if_latch", then=[enter(1, index) for index in range(20)], else_=[enter(2, 0)]
    )
    brain_program = toy({"base_0": [target_block, end()]})
    routine_graph = graph(brain_program)
    assert [
        (opening.scope, opening.name, opening.size)
        for opening in brain_graph.scene(routine_graph).box(target_block.id).opens
    ] == [
        (head_key(target_block.id), "then", 20),
        (target_block.arms[0].id, "else", 1),
    ]
    inside = brain_graph.scene(routine_graph, head_key(target_block.id))
    assert [crumb.label for crumb in inside.crumbs] == ["base_0", "Latch set", "then"]
    assert (
        len(inside.nodes) == 20
        and inside.frames == ()
        and ENTRY not in {x.id for x in inside.nodes}
    )
    assert problems(inside) == [] and [wire.kind for wire in inside.wires] == [EdgeKind.NEXT] * 19


def test_a_compact_block_carries_what_is_inside() -> None:
    low = edit.insn("refresh_pursuit")
    target_block = edit.if_(
        "if_latch", then=[enter(), low, *[enter(1, index) for index in range(14)]]
    )
    brain_program = toy({"base_0": [target_block, end()]})
    edit.modify(brain_program, block(first(brain_program).body[0]).head[0].id, sub=5)
    found = [
        Finding("warning", "W", "w", block(first(brain_program).body[0]).head[1].id, "base_0"),
        Finding(
            "error", "E", "elsewhere", block(first(brain_program).body[0]).head[1].id, "base_1"
        ),
    ]
    routine_graph = graph(brain_program)
    scene = brain_graph.scene(routine_graph, ROOT, findings=found)
    box = scene.box(target_block.id)
    assert box.compact and box.inner and box.findings == 1 and box.level == "warning"
    assert not box.edited and box.confidence == cat.Confidence.LOW
    open_ = brain_graph.scene(routine_graph, ROOT, collapse=99, findings=found)
    assert not open_.box(target_block.id).compact and open_.box(target_block.id).findings == 0
    assert open_.box(low.id).findings == 1 and open_.box(low.id).confidence == cat.Confidence.LOW


# ---- the nodes' flags and badges


def test_findings_count_on_their_nodes() -> None:
    brain_program = toy({"base_0": nested()})
    outer, _, close = first(brain_program).body
    arm = block(outer).arms[0]
    found = [
        Finding("warning", "A", "a", outer.id, "base_0"),
        Finding("error", "B", "b", arm.id, "base_0"),  # an arm: its block's
        Finding("info", "C", "c", None, "base_0"),  # the routine's: the entry's
        Finding("error", "D", "d", close.id, "base_9"),  # another routine's
        Finding("error", "F", "f", "nope", "base_0"),
    ]
    box_by_id = {
        box.id: box for box in brain_graph.scene(graph(brain_program), findings=found).nodes
    }
    assert (box_by_id[outer.id].findings, box_by_id[outer.id].level) == (2, "error")
    assert (box_by_id[ENTRY].findings, box_by_id[ENTRY].level) == (1, "info")
    assert (box_by_id[close.id].findings, box_by_id[close.id].level) == (0, None)
    assert "error: b" in box_by_id[outer.id].tip and "warning: a" in box_by_id[outer.id].tip


def test_edited_and_dead_nodes_are_flagged() -> None:
    head, tail, after = enter(0, 1), end(), enter(9, 9)
    brain_program = toy({"base_0": [head, tail, after]})
    edit.modify(brain_program, head.id, sub=4)
    scene = brain_graph.scene(graph(brain_program))
    box_by_id = {box.id: box for box in scene.nodes}
    assert box_by_id[head.id].edited and not box_by_id[head.id].new and box_by_id[ENTRY].edited
    assert box_by_id[after.id].dead and not box_by_id[tail.id].dead and box_by_id[tail.id].terminal
    assert not any(wire.dst == after.id for wire in scene.wires)  # nothing leads to dead code
    plain = brain_graph.scene(graph(toy({"base_0": [enter(), end()]})))
    assert not any(box.edited or box.new or box.dead for box in plain.nodes)
    fresh = enter(5, 5)
    edit.insert(brain_program, tail.id, [fresh])
    assert brain_graph.scene(graph(brain_program)).box(fresh.id).new


def test_links_are_badges_with_names() -> None:
    call, jump = edit.insn("call", 0), edit.insn("goto", 1)
    brain_program = toy(
        {
            "base_0": [call, edit.insn("call", 1), jump],
            "call_0": [end(1)],
            "base_1": [end()],
        },
        {"base": ["base_0", "base_1"], "call": ["call_0", None]},
    )
    routine_graph = graph(brain_program)
    scene = brain_graph.scene(routine_graph, labels={"call_0": "Roar", "base_1": "Chase"})
    box_by_id = {box.id: box for box in scene.nodes}
    (link,) = box_by_id[call.id].links
    assert (link.kind, link.list, link.index, link.target) == ("call", "call", 0, "call_0")
    assert link.text == "call to Roar (call_0)" and box_by_id[call.id].badge == "→ Roar"
    assert box_by_id[jump.id].links[0].text == "goto to Chase (base_1)"
    empty = next(box for box in scene.nodes if box.links and box.links[0].target is None)
    assert empty.links[0].text == "call to call[1]: nothing" and empty.badge == "→ ?"
    assert not any(wire.kind is EdgeKind.LINK for wire in scene.wires)
    assert (
        box_by_id[ENTRY].title == "base_0"
        and brain_graph.scene(routine_graph).crumbs[0].label == "base_0"
    )
    top = brain_graph.scene(routine_graph, labels={"base_0": "Top loop"})
    assert top.box(ENTRY).title == top.crumbs[0].label == "Top loop (base_0)"


# ---- two passes, loops


def test_measured_sizes_place_the_nodes_again() -> None:
    first_pass = brain_graph.scene(graph(toy({"base_0": nested()})))
    sizes = {
        box.id: (box.size[0] + 40 * (index % 3), box.size[1] + 30 * (index % 2))
        for index, box in enumerate(first_pass.nodes)
    }
    second = first_pass.placed(sizes)
    assert problems(second) == [] and second.nodes != first_pass.nodes
    assert {box.id: box.size for box in second.nodes} == sizes
    assert second.size[0] > first_pass.size[0] and second.size[1] > first_pass.size[1]
    assert brain_graph.plan(first_pass.plan.routine_graph).place(sizes) == second
    some = first_pass.placed({ENTRY: (400.0, 90.0)})  # a node not drawn yet keeps the estimate
    assert (
        some.box(ENTRY).size == (400.0, 90.0) and some.box("n1").size == first_pass.box("n1").size
    )
    assert problems(some) == []


def test_a_repeat_loops_back() -> None:
    body, empty = edit.repeat(3, [enter(1, 1), enter(1, 2)]), edit.repeat(2, [])
    brain_program = toy({"base_0": [body, empty, enter(), end()]})
    scene = brain_graph.scene(graph(brain_program))
    assert problems(scene) == []
    box_by_id = {box.id: box for box in scene.nodes}
    assert box_by_id[body.id].outputs == ("p0", OUT) and join_id(body.id) not in box_by_id
    loops = {
        (wire.src, wire.src_port, wire.dst) for wire in scene.wires if wire.kind is EdgeKind.LOOP
    }
    assert loops == {("n2", OUT, body.id), (empty.id, "p0", empty.id)}
    assert any(
        wire.src == body.id and wire.src_port == OUT and wire.dst == empty.id
        for wire in scene.wires
    )


# ---- selection


def test_the_scope_that_holds_a_node() -> None:
    brain_program = toy({"base_0": nested()})
    outer, pick, close = first(brain_program).body
    inner = block(block(outer).head[0])
    leaf = inner.head[0]
    routine_graph = graph(brain_program)
    assert (
        brain_graph.scope_of(routine_graph, ENTRY)
        == brain_graph.scope_of(routine_graph, close.id)
        == brain_graph.scope_of(routine_graph, outer.id)
        == ROOT
    )
    assert brain_graph.scope_of(routine_graph, join_id(outer.id)) == ROOT
    assert brain_graph.scope_of(routine_graph, inner.id) == head_key(outer.id)
    assert brain_graph.scope_of(routine_graph, join_id(inner.id)) == head_key(outer.id)
    assert brain_graph.scope_of(routine_graph, leaf.id) == head_key(inner.id)
    arm = block(outer).arms[0].id
    assert brain_graph.scope_of(routine_graph, arm) == arm and brain_graph.scope_of(
        routine_graph, head_key(inner.id)
    ) == head_key(inner.id)
    assert brain_graph.scope_of(routine_graph, "nope") is None
    # a scene that draws the node already is where to look; a compact block hides what it holds
    assert brain_graph.scope_for(routine_graph, leaf.id, ROOT) == ROOT
    assert brain_graph.scope_for(routine_graph, leaf.id, ROOT, collapse=2) == head_key(inner.id)
    assert brain_graph.scope_for(routine_graph, leaf.id, head_key(outer.id)) == head_key(outer.id)
    assert brain_graph.scope_for(routine_graph, close.id, head_key(outer.id)) == ROOT
    assert brain_graph.scope_for(routine_graph, "nope") is None


def test_siblings() -> None:
    brain_program = toy({"base_0": nested()})
    outer, pick, close = first(brain_program).body
    routine_graph = graph(brain_program)
    assert (
        brain_graph.sibling(routine_graph, ENTRY) == outer.id
        and brain_graph.sibling(routine_graph, ENTRY, -1) is None
    )
    assert [brain_graph.sibling(routine_graph, outer.id, step) for step in (1, 2, 3, -1)] == [
        pick.id,
        close.id,
        None,
        None,
    ]
    assert (
        brain_graph.sibling(routine_graph, close.id) is None
        and brain_graph.sibling(routine_graph, close.id, -2) == outer.id
    )
    moves = block(outer).head
    assert (
        brain_graph.sibling(routine_graph, moves[0].id) == moves[1].id
        and brain_graph.sibling(routine_graph, moves[1].id) is None
    )
    assert brain_graph.sibling(routine_graph, moves[1].id, -1) == moves[0].id


def test_breadcrumbs() -> None:
    brain_program = toy({"base_0": nested()})
    outer, pick, _ = first(brain_program).body
    inner = block(outer).head[0]
    routine_graph = graph(brain_program)
    assert [
        (crumb.label, crumb.scope, crumb.node) for crumb in brain_graph.scene(routine_graph).crumbs
    ] == [("base_0", ROOT, None)]
    deep = brain_graph.scene(routine_graph, head_key(inner.id), labels={"base_0": "Top"}).crumbs
    assert [(crumb.label, crumb.scope, crumb.node) for crumb in deep] == [
        ("Top (base_0)", ROOT, None),
        ("Latch set", ROOT, outer.id),
        ("then", head_key(outer.id), None),
        ("Enraged", head_key(outer.id), inner.id),
        ("then", head_key(inner.id), None),
    ]
    arm = block(pick).arms[1].id
    assert [
        (crumb.label, crumb.scope) for crumb in brain_graph.scene(routine_graph, arm).crumbs
    ] == [
        ("base_0", ROOT),
        ("Pick one", ROOT),
        ("8/32", arm),
    ]
    with pytest.raises(KeyError):
        brain_graph.scene(routine_graph, "nope")


# ---- the outline


def test_the_outline_groups_a_header() -> None:
    overview = Projection(program()).overview()
    out = brain_graph.outline(overview, "h0")
    assert (out.header, out.variants) == ("h0", (0, 1, 2, 3))
    assert [group.name for group in out.groups] == ["Decisions", "Events", "Calls", "Data"]
    box_by_id = {group.name: group for group in out.groups}
    assert [row.routine for row in box_by_id["Decisions"].rows] == ["r_a", "r_b"]
    assert [row.routine for row in box_by_id["Events"].rows] == ["r_i"] and box_by_id[
        "Data"
    ].rows == ()
    assert [(x.table, x.names, x.label) for x in box_by_id["Decisions"].lists] == [
        ("h0_base_l", ("base",), "base")
    ]
    assert (
        box_by_id["Events"].lists[0].label == "int_0x10"
        and box_by_id["Events"].lists[0].title == "On sensed"
    )
    assert [(slot.index, slot.name, slot.kind) for slot in box_by_id["Calls"].lists[0].slots] == [
        (0, "r_c", "routine"),
        (1, None, "empty"),
    ]
    with pytest.raises(KeyError):
        brain_graph.outline(overview, "h9")


def test_outline_rows_say_what_a_routine_is() -> None:
    brain_program = program()
    found = [
        Finding("warning", "W", "w", "n0", "r_a"),
        Finding("error", "E", "e", None, "r_a"),
        Finding("info", "I", "i", None, "r_b"),
    ]
    overview = Projection(brain_program, edited={"n1"}).overview()
    out = brain_graph.outline(overview, "h0", {"r_a": "Hub", "r_c": "Wait"}, found)
    first_row, second_row = out.groups[0].rows
    assert (first_row.routine, first_row.label, first_row.text, first_row.nodes) == (
        "r_a",
        "Hub",
        "Hub (r_a)",
        5,
    )
    assert (second_row.label, second_row.text) == ("", "r_b")
    assert (first_row.findings, first_row.level, second_row.findings, second_row.level) == (
        2,
        "error",
        1,
        "info",
    )
    assert (first_row.edited, second_row.edited, first_row.new) == (True, False, False)
    assert (first_row.entry, first_row.confidence, second_row.entry, second_row.confidence) == (
        "Top",
        cat.Confidence.HIGH,
        "",
        None,
    )
    assert (
        first_row.shared
        and first_row.variants == (0, 1, 2, 3, 4, 5, 6, 8)
        and not second_row.shared
    )
    assert (first_row.where, second_row.where) == (("base 0",), ("base 1",))
    (wait,) = out.groups[2].rows
    assert wait.text == "Wait (r_c)" and wait.shared and wait.where == ("call 0",)
    assert [(crumb.routine, crumb.sites) for crumb in wait.callers] == [
        ("r_a", 1)
    ] and wait.reached_from == 1
    assert [(crumb.routine, crumb.sites) for crumb in second_row.callers] == [
        ("r_a", 1)
    ] and first_row.reached_from == 0
    assert out.rows("r_a") == [first_row] and out.rows("nope") == []
    # the same routines as another header runs them: its goto leads elsewhere
    other = brain_graph.outline(overview, "h1")
    assert [row.routine for row in other.groups[0].rows] == ["r_a", "r_d"]
    assert [(crumb.routine, crumb.sites) for crumb in other.rows("r_d")[0].callers] == [("r_a", 1)]


def test_lists_that_name_one_table_are_one() -> None:
    routines: dict[str, list[ir.Node]] = {
        "base_0": [end()],
        "deep0_1": [end(2)],
        "deep0_2": [end(2)],
        "spin": [end(1)],
    }
    lists: dict[str, list[str | None]] = {
        "base": ["base_0"],
        "deep0": [None, "deep0_1", "deep0_2"],
        "deep3": [None, "spin"],
    }
    brain_program = toy(routines, lists)
    fields = brain_program.headers()[0].fields
    fields[FIRST_DEEP + 1] = fields[FIRST_DEEP + 2] = fields[FIRST_DEEP]  # three fields, one table
    deep = next(
        group
        for group in brain_graph.outline(Projection(brain_program).overview(), "h0").groups
        if group.name == "Deep calls"
    )
    assert [(x.table, x.fields, x.label, x.title) for x in deep.lists] == [
        ("deep0_l", (FIRST_DEEP, FIRST_DEEP + 1, FIRST_DEEP + 2), "deep0-2", "Deep calls 0-2"),
        ("deep3_l", (FIRST_DEEP + 3,), "deep3", "Deep calls 3"),
    ]
    assert deep.lists[0].names == ("deep0", "deep1", "deep2")
    assert [row.routine for row in deep.rows] == ["deep0_1", "deep0_2", "spin"]
    assert deep.rows[0].where == ("deep0-2 1",) and deep.rows[2].where == ("deep3 1",)


def test_routines_only_links_reach_have_a_group_of_their_own() -> None:
    brain_program = toy({"base_0": [edit.insn("call", ir.Sym("spin")), end()], "spin": [end(1)]})
    out = brain_graph.outline(Projection(brain_program).overview(), "h0")
    assert [(group.name, [row.routine for row in group.rows]) for group in out.groups[-1:]] == [
        (brain_graph.UNLISTED, ["spin"])
    ]
    assert out.groups[-1].lists == ()


# ---- the real game


@pytest.fixture(scope="module")
def game(mhfu_data: Path) -> Extracted:
    return Extracted.find(mhfu_data)


@pytest.fixture(scope="module")
def lift75(game: Extracted) -> ir.Program:
    return brain.decode(game, 75)


@pytest.fixture(scope="module")
def lift01(game: Extracted) -> ir.Program:
    return brain.decode(game, 1)


def every_scope(brain_program: ir.Program, collapse: int = brain_graph.COLLAPSE) -> list[str]:
    """The problems of every scope of every routine."""
    proj = Projection(brain_program)
    out = []
    for routine in brain_program.routines():
        routine_graph = proj.routine(routine.name)
        for key in routine_graph.scopes:
            out += [
                f"{routine.name} {key}: {x}"
                for x in problems(brain_graph.scene(routine_graph, key, collapse))
            ]
    return out


def test_every_scope_of_em75_lays_out_clean(lift75: ir.Program) -> None:
    assert every_scope(lift75) == []
    assert every_scope(lift75, 3) == []
    assert every_scope(lift75, 10_000) == []


def test_every_scope_of_em01_lays_out_clean(lift01: ir.Program) -> None:
    assert every_scope(lift01) == []


def test_em75_scopes_fit_a_view(lift75: ir.Program) -> None:
    proj = Projection(lift75)
    shown = sorted(
        len(brain_graph.scene(routine_graph, scope).nodes)
        for routine in lift75.routines()
        for routine_graph in [proj.routine(routine.name)]
        for scope in routine_graph.scopes
    )
    assert shown[-1] < 50 and shown[len(shown) // 2] <= 6
    root = brain_graph.scene(proj.routine("call_3"))
    assert [box.compact for box in root.nodes].count(True) >= 1 and len(root.nodes) < 15
    whole = brain_graph.scene(proj.routine("call_3"), collapse=10_000)
    assert len(whole.nodes) > len(root.nodes) and not any(box.compact for box in whole.nodes)


def test_the_em75_outline(lift75: ir.Program) -> None:
    out = brain_graph.outline(Projection(lift75).overview(), "h0", {"base_0": "Top loop"})
    names = ["Decisions", "Events", "Calls", "Deep calls", "Routes", "Loops", "Data"]
    assert [group.name for group in out.groups] == names
    box_by_id = {group.name: group for group in out.groups}
    deep = box_by_id["Deep calls"]
    merged = deep.lists[0]
    assert (merged.table, merged.fields, merged.label) == ("deep0_l", (15, 16, 17), "deep0-2")
    assert len({x.table for x in deep.lists}) == len(deep.lists) == 7
    top = box_by_id["Decisions"].rows[0]
    assert (top.routine, top.text, top.entry, top.where) == (
        "base_0",
        "Top loop (base_0)",
        "Top",
        ("base 0",),
    )
    events = {row.routine: row.entry for row in box_by_id["Events"].rows}
    assert events["int_0x20_0"] == "On notice" and events["int_0x08_0"] == "On enrage"
    notice = next(row for row in box_by_id["Events"].rows if row.routine == "int_0x20_0")
    assert notice.confidence == cat.Confidence.HIGH and not notice.shared
    assert [len(group.rows) for group in out.groups] == [11, 6, 24, 48, 5, 1, 0]
    assert brain_graph.UNLISTED not in box_by_id


def test_an_edit_shows_in_the_graph_and_the_outline(lift75: ir.Program) -> None:
    base = lift75.item("base_0")
    assert isinstance(base, ir.Routine)
    hub = next(
        node
        for node in ir.walk(base.body)
        if isinstance(node, ir.Insn) and node.opcode.name == "enter"
    )
    edit_set = EditSet.from_lift(lift75)
    set_args(edit_set, lift75, hub.id, main=3, sub=0)
    edit_set.inserts["u1"] = Insert(
        Anchor("after", hub.id), [edit.if_("if_enraged", then=[enter(3, 0)])]
    )
    built = build.Built.from_lift(lift75, edit_set)
    assert built.ok
    new = {node.id for node in built.program.nodes() if node.id.startswith("u1.")}
    proj = Projection(built.applied, edited=edited_ids(built.applied))
    routine_graph = proj.routine("base_0")
    root = brain_graph.scene(routine_graph, ROOT, findings=built.findings)
    assert root.box(ENTRY).edited and any(box.inner for box in root.nodes)
    scene = brain_graph.scene(
        routine_graph, brain_graph.scope_of(routine_graph, hub.id) or "", findings=built.findings
    )
    assert scene.box(hub.id).edited and not scene.box(hub.id).new
    assert {box.id for box in scene.nodes if box.new} == new and {
        box.id for box in scene.nodes if box.edited
    } == {
        hub.id,
        *new,
    }
    out = brain_graph.outline(proj.overview(), "h0", findings=built.findings)
    assert {row.routine for group in out.groups for row in group.rows if row.edited} == {"base_0"}
    assert every_scope(built.program) == []


def best(func: Callable[[], object], repeats: int = 5) -> float:
    """The fastest of `repeats` runs, in ms."""
    times = []
    for _ in range(repeats):
        start_time = time.perf_counter()
        func()
        times.append(time.perf_counter() - start_time)
    return min(times) * 1000


@pytest.mark.parametrize("fixture", ["lift75", "lift01"])
def test_timings(fixture: str, request: pytest.FixtureRequest) -> None:
    lift: ir.Program = request.getfixturevalue(fixture)
    header = brain.default_header(lift)
    proj = Projection(lift)
    big = max(lift.routines(), key=lambda routine: sum(1 for _ in ir.walk(routine.body))).name
    routine_graph = proj.routine(big)
    one = best(lambda: brain_graph.scene(routine_graph, ROOT))
    every = best(
        lambda: [brain_graph.scene(routine_graph, scope) for scope in routine_graph.scopes], 3
    )
    overview_graph = proj.overview()
    rows = best(lambda: brain_graph.outline(overview_graph, header))
    overview = best(lambda: Projection(lift).overview(), 3)
    print(
        f"\n{fixture}: scene of {big} {one:.1f} ms, its {len(routine_graph.scopes)} scopes "
        f"{every:.0f} ms; "
        f"outline {rows:.1f} ms (the overview itself {overview:.0f} ms)"
    )
    assert one < 100 and rows < 100
