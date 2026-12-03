# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import time
from collections import Counter

import mhfu_ai_script as script
import pytest
from mhfu.files import EM_SPECIES
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import edit, ir, lift
from mhfu_ai_script.check import is_terminal
from mhfu_ai_script.editset import Anchor, EditSet, Insert, apply
from mhfu_ai_script.graph import (
    ENTRY,
    LINKS,
    ROOT,
    EdgeKind,
    Entry,
    Join,
    Projection,
    RoutineGraph,
    Stmt,
    edited_ids,
    head_key,
    join_id,
)
from mhfu_ai_script.opcodes import FIRST_DEEP, LISTS, OPCODES, Flow, Shape
from mhfu_ai_script.testing import PROGRAM_BASE as BASE
from mhfu_ai_script.testing import enraged_after_hub, native, opcode_nodes

NEXT, PORT, JOIN, LOOP, LINK = (
    EdgeKind.NEXT,
    EdgeKind.PORT,
    EdgeKind.JOIN,
    EdgeKind.LOOP,
    EdgeKind.LINK,
)


def enter(main=0, sub=1):
    return edit.insn("enter", main, sub, 0)


def end(kind=0):
    return edit.insn("end", kind)


def nop():
    return edit.insn("nop")


def build(routines, headers=None, data=()):
    """A native program of routines by name; `headers` maps a header's name to its lists by
    slot name, by default the base list holding the first routine."""
    headers = headers or {"h0": {"base": [next(iter(routines))]}}
    items = [ir.Routine(name, body) for name, body in routines.items()]
    items += [ir.Data(name, b"\x00\x00", {name: 0}) for name in data]
    for position, (name, lists) in enumerate(headers.items()):
        fields = [None] * FIRST_DEEP
        for listing, entries in lists.items():
            address = (
                LISTS[listing]
                if listing in LISTS
                else FIRST_DEEP + int(listing.removeprefix("deep"))
            )
            fields += [None] * (address + 1 - len(fields))
            fields[address] = f"{name}_{listing}_l"
            items.append(ir.Table(f"{name}_{listing}_l", list(entries)))
        types = range(0, 9) if position == 0 else range(9, 17)
        items.append(ir.Header(name, fields, tuple(types)))
    return native(ir.Program(1, BASE, items))


def graph_of(routines, name=None, **kwargs):
    return Projection(build(routines, **kwargs)).routine(name or next(iter(routines)))


def edges(graph, kind=None):
    return {
        (edge.kind, edge.src, edge.dst, edge.port)
        for edge in graph.edges
        if kind is None or edge.kind is kind
    }


def rebuild(graph, key=ROOT):
    """The tree a graph stands for, from its nodes, ports and scopes alone."""
    out = []
    for nid in graph.scopes[key].body:
        node = graph.nodes[nid]
        assert isinstance(node, Stmt)
        if not node.block:
            out.append(ir.Insn(node.opcode, dict(node.args), node.id, node.pc, node.origin))
            continue
        head, arms = [], []
        for port in node.ports:
            if port.scope is None:
                continue
            body = rebuild(graph, port.scope)
            if port.head:
                head = body
            else:
                arms.append(ir.Arm(port.sub, dict(port.args), body, port.arm, port.pc, port.origin))
        out.append(
            ir.Block(
                node.opcode, dict(node.args), head, arms, node.id, node.pc, node.close, node.origin
            )
        )
    return out


# ---- blocks


def test_if():
    first_node, second_node, tail = enter(0, 1), enter(0, 2), end()
    top = edit.if_("if_latch", then=[first_node], else_=[second_node])
    graph = graph_of({"base_0": [top, tail]})
    stmt = graph.nodes[top.id]
    assert [port.name for port in stmt.ports] == ["then", "else"]
    assert [port.head for port in stmt.ports] == [True, False]
    assert stmt.join == join_id(top.id) and isinstance(graph.nodes[stmt.join], Join)
    assert edges(graph) == {
        (NEXT, ENTRY, top.id, None),
        (PORT, top.id, first_node.id, 0),
        (PORT, top.id, second_node.id, 1),
        (JOIN, first_node.id, stmt.join, None),
        (JOIN, second_node.id, stmt.join, None),
        (NEXT, stmt.join, tail.id, None),
    }
    assert graph.scopes[head_key(top.id)].body == (first_node.id,)
    assert graph.scopes[top.arms[0].id].body == (second_node.id,)
    assert graph.scopes[ROOT].nodes == (ENTRY, top.id, stmt.join, tail.id)
    assert list(graph.nodes) == [ENTRY, top.id, first_node.id, second_node.id, stmt.join, tail.id]
    assert (stmt.size, graph.size, graph.scopes[head_key(top.id)].size) == (3, 4, 1)


def test_if_no_else():
    first_node = enter()
    top = edit.if_("if_latch", then=[first_node])
    graph = graph_of({"base_0": [top, end()]})
    stmt = graph.nodes[top.id]
    assert [(port.name, port.scope, port.falls) for port in stmt.ports] == [
        ("then", head_key(top.id), True),
        ("else", None, True),
    ]
    assert stmt.ports[1].arm == "" and stmt.ports[1].sub is None
    assert (PORT, top.id, stmt.join, 1) in edges(graph)


def test_if_empty_then():
    top = edit.if_("if_latch", then=[], else_=[enter()])
    graph = graph_of({"base_0": [top, end()]})
    stmt = graph.nodes[top.id]
    assert (PORT, top.id, stmt.join, 0) in edges(graph)
    assert graph.scopes[head_key(top.id)].body == ()


def test_terminal_arm():
    first_node, second_node = end(1), enter()
    top = edit.if_("if_latch", then=[first_node], else_=[second_node])
    graph = graph_of({"base_0": [top, nop()]})
    stmt = graph.nodes[top.id]
    assert [port.falls for port in stmt.ports] == [False, True]
    assert not stmt.terminal and stmt.join is not None
    assert graph.out(first_node.id) == ()
    assert [edge.kind for edge in graph.out(second_node.id)] == [JOIN]
    assert graph.nodes[first_node.id].terminal and graph.nodes[first_node.id].end.name == "return"


def test_block_that_ends():
    first_node, second_node, after = end(0), end(1), nop()
    top = edit.if_("if_latch", then=[first_node], else_=[second_node])
    graph = graph_of({"base_0": [top, after]})
    stmt = graph.nodes[top.id]
    assert stmt.terminal and stmt.join is None and join_id(top.id) not in graph.nodes
    assert graph.out(top.id) == tuple(edge for edge in graph.edges if edge.src == top.id)
    assert {edge.kind for edge in graph.out(top.id)} == {PORT}
    nxt = graph.nodes[after.id]
    assert nxt.dead and not nxt.falls_off
    assert not [edge for edge in graph.edges if edge.dst == after.id]


def test_dead_after_end():
    top, dead = end(), nop()
    graph = graph_of({"base_0": [top, dead]})
    assert graph.nodes[dead.id].dead and not graph.nodes[top.id].dead
    assert graph.out(top.id) == () and not graph.nodes[dead.id].falls_off
    assert [node.id for node in graph.nodes.values() if node.dead] == [dead.id]


def test_dead_inside():
    first_node = end()
    inner = edit.if_("if_latch", then=[nop()], else_=[nop()])
    graph = graph_of({"base_0": [first_node, inner]})
    assert all(node.dead for node in graph.nodes.values() if node.id not in (ENTRY, first_node.id))
    assert not [edge for edge in graph.edges if edge.dst == inner.id]
    assert [edge.kind for edge in graph.edges if edge.src == inner.id] == [PORT, PORT]


def test_switch():
    x, y, z = enter(2, 0), enter(2, 1), enter(2, 2)
    switch_node = edit.switch("switch_hp", cases=[(30, [x]), (60, [y])], default=[z])
    graph = graph_of({"base_0": [switch_node, end()]})
    stmt = graph.nodes[switch_node.id]
    assert [port.name for port in stmt.ports] == ["HP below 30 %", "HP below 60 %", "otherwise"]
    assert [port.name for port in stmt.ports] == list(cat.ports(switch_node).arms)
    assert [(port.arm, port.sub) for port in stmt.ports] == [
        (arm.id, arm.sub) for arm in switch_node.arms
    ]
    assert all(
        program.args == arm.args for program, arm in zip(stmt.ports, switch_node.arms, strict=True)
    )
    assert not any(port.scope is None for port in stmt.ports)
    got = {(edge.kind, edge.port) for edge in graph.out(switch_node.id)}
    assert got == {(PORT, 0), (PORT, 1), (PORT, 2)}
    assert {edge.src for edge in graph.edges if edge.kind is JOIN} == {x.id, y.id, z.id}


def test_switch_no_default():
    x = enter(2, 0)
    switch_node = edit.switch("switch_hp", cases=[(30, [x])])
    graph = graph_of({"base_0": [switch_node, end()]})
    stmt = graph.nodes[switch_node.id]
    assert [port.name for port in stmt.ports] == ["HP below 30 %", "otherwise"]
    assert stmt.ports[1].scope is None and stmt.ports[1].falls
    assert (PORT, switch_node.id, stmt.join, 1) in edges(graph)


def test_switch_all_end():
    switch_node = edit.switch("switch_hp", cases=[(30, [end()])], default=[end(1)])
    graph = graph_of({"base_0": [switch_node]})
    assert graph.nodes[switch_node.id].terminal and graph.nodes[switch_node.id].join is None
    assert not any(isinstance(node, Join) for node in graph.nodes.values())
    sw2 = edit.switch("switch_hp", cases=[(30, [end()])])  # no default: a case may not match
    second_graph = graph_of({"base_0": [sw2]})
    assert not second_graph.nodes[sw2.id].terminal
    assert second_graph.nodes[second_graph.nodes[sw2.id].join].falls_off


def test_pick():
    first_node, second_node, third_node = enter(1, 0), enter(1, 1), enter(1, 2)
    pick = edit.random([(16, [first_node]), (8, [second_node]), (8, [third_node])])
    graph = graph_of({"base_0": [pick, end()]})
    stmt = graph.nodes[pick.id]
    assert [port.name for port in stmt.ports] == ["16/32", "8/32", "8/32"]
    assert [(port.weight, port.share) for port in stmt.ports] == [(16, 16), (8, 8), (8, 8)]
    assert stmt.chance is None and stmt.title == "Pick one"
    assert [port.scope for port in stmt.ports] == [arm.id for arm in pick.arms]


def test_chance():
    first_node = enter(1, 0)
    pick = edit.random([(8, [first_node])])
    graph = graph_of({"base_0": [pick, end()]})
    stmt = graph.nodes[pick.id]
    assert stmt.title == "Chance 8/32" and stmt.chance == cat.Chance(0, 8)
    assert [port.name for port in stmt.ports] == ["8/32", "otherwise"]
    assert [port.share for port in stmt.ports] == [8, 24]
    assert (PORT, pick.id, stmt.join, 1) in edges(graph)


def test_repeat():
    first_node, second_node = enter(0, 1), nop()
    rep = edit.repeat(3, [first_node, second_node])
    nxt = end()
    graph = graph_of({"base_0": [rep, nxt]})
    stmt = graph.nodes[rep.id]
    assert stmt.ports[0].name == "body" and stmt.join is None
    assert edges(graph) == {
        (NEXT, ENTRY, rep.id, None),
        (PORT, rep.id, first_node.id, 0),
        (NEXT, first_node.id, second_node.id, None),
        (LOOP, second_node.id, rep.id, None),
        (NEXT, rep.id, nxt.id, None),
    }
    assert graph.port(next(edge for edge in graph.edges if edge.kind is PORT)) is stmt.ports[0]


def test_repeat_empty_and_ending():
    empty = edit.repeat(2, [])
    graph = graph_of({"base_0": [empty, end()]})
    assert (LOOP, empty.id, empty.id, 0) in edges(graph)
    stop = edit.repeat(2, [end()])
    second_graph = graph_of({"base_0": [stop, nop()]})
    assert second_graph.nodes[stop.id].terminal
    assert not [
        edge for edge in second_graph.edges if edge.kind in (LOOP, NEXT) and edge.src == stop.id
    ]
    assert second_graph.nodes[second_graph.scopes[ROOT].body[1]].dead


def test_move_resumes():
    first_node, second_node = enter(0, 1), nop()
    graph = graph_of({"base_0": [first_node, second_node, end()]})
    assert graph.nodes[first_node.id].yields and graph.nodes[first_node.id].kind is cat.Kind.MOVE
    assert (NEXT, first_node.id, second_node.id, None) in edges(graph)
    assert not graph.nodes[second_node.id].yields
    walk_node = edit.insn("walk", 0, 1, 0, 0, 0)
    assert graph_of({"base_0": [walk_node, end()]}).nodes[walk_node.id].yields


def test_end_kinds():
    stop, back = end(0), end(1)
    graph = graph_of({"base_0": [edit.if_("if_latch", then=[stop], else_=[back])]})
    assert graph.nodes[stop.id].end == cat.end_kind(0) and graph.nodes[back.id].end.name == "return"
    assert graph.nodes[stop.id].end.title == "Restart" and graph.nodes[stop.id].terminal
    assert graph_of({"base_0": [nop(), end()]}).nodes["n1"].end.code == 0


def test_falls_off():
    last = nop()
    graph = graph_of({"base_0": [enter(), last]})
    assert graph.nodes[last.id].falls_off and not graph.nodes["n0"].falls_off
    second_graph = graph_of({"base_0": []})
    assert second_graph.nodes[ENTRY].falls_off and edges(second_graph) == set()
    inner = edit.if_("if_latch", then=[enter()], else_=[enter()])
    third_graph = graph_of({"base_0": [nop(), inner]})
    goto_node = third_graph.nodes[inner.id].join
    assert third_graph.nodes[goto_node].falls_off and not third_graph.nodes[inner.id].falls_off


def test_nested():
    deep = enter(0, 3)
    switch_node = edit.switch("switch_hp", cases=[(30, [deep]), (60, [nop()])], default=[nop()])
    top = edit.if_("if_latch", then=[nop()], else_=[switch_node, nop()])
    graph = graph_of({"base_0": [top, end()]})
    case0 = switch_node.arms[0].id
    assert [crumb.label for crumb in graph.crumbs(case0)] == [
        "base_0",
        graph.nodes[top.id].title,
        "else",
        graph.nodes[switch_node.id].title,
        "HP below 30 %",
    ]
    assert [crumb.scope for crumb in graph.crumbs(case0)] == [
        ROOT,
        ROOT,
        top.arms[0].id,
        top.arms[0].id,
        case0,
    ]
    assert [third_node.node for third_node in graph.crumbs(case0)] == [
        None,
        top.id,
        None,
        switch_node.id,
        None,
    ]
    assert (
        graph.crumbs(ROOT) == (graph.crumbs(ROOT)[0],) and graph.crumbs(ROOT)[0].label == "base_0"
    )
    stmt = graph.scopes[case0]
    assert (stmt.parent, stmt.owner, stmt.port, stmt.depth) == (
        top.arms[0].id,
        switch_node.id,
        0,
        2,
    )
    assert graph.nodes[deep.id].depth == 2 and graph.nodes[deep.id].scope == case0
    assert graph.nodes[top.id].size == 7 and graph.scopes[top.arms[0].id].size == 5
    after = graph.scopes[top.arms[0].id].body[1]  # the nop that follows the switch
    assert (NEXT, graph.nodes[switch_node.id].join, after, None) in edges(graph)
    assert (JOIN, after, graph.nodes[top.id].join, None) in edges(graph)


def test_no_id():
    program = ir.Program(1, BASE, [ir.Routine("base_0", [nop()])])
    with pytest.raises(ValueError, match="no id"):
        Projection(program).routine("base_0")
    with pytest.raises(KeyError):
        Projection(build({"base_0": [end()]})).routine("nothing")


# ---- links


def link_edges(graph):
    return [(edge.src, edge.link) for edge in graph.edges if edge.kind is LINK]


def test_links():
    call_node, call_ret_node, call_deep_node = (
        edit.insn("call", 0),
        edit.insn("call_ret", 0),
        edit.insn("call_deep", 0, 1),
    )
    goto_node = edit.insn("goto", 1)
    goto_base_node = edit.insn("goto_base")
    walk_node = edit.insn("walk", 0, 2, 0, 1, 2)
    arm = edit.insn("route_arm", 1, 3, 0, 0)
    run, spot = edit.insn("route_run"), edit.insn("call_spot", 5, 10)
    body = [
        call_node,
        call_ret_node,
        call_deep_node,
        walk_node,
        arm,
        run,
        spot,
        goto_node,
        goto_base_node,
        end(),
    ]
    lists = {
        "base": ["base_0", "base_1"],
        "call": ["call_0"],
        "ret": ["ret_0"],
        "deep0": [None, "deep_1"],
        "walk": ["stages_a", "step_0", "arrive_0"],
        "stages": ["stages_a", "stages_a"],
        "loop": ["loop_0", None, "loop_1"],
        "node": ["node_0"],
    }
    names = ["call_0", "ret_0", "deep_1", "step_0", "arrive_0", "loop_0", "loop_1", "node_0"]
    routines = {"base_0": body, "base_1": [end()], **{name: [end(1)] for name in names}}
    prog = build(routines, {"h0": lists}, data=["stages_a"])
    graph = Projection(prog).routine("base_0")
    got = {
        (
            edge.src,
            edge.link.kind,
            edge.link.role,
            edge.link.list,
            edge.link.index,
            edge.link.target,
        )
        for edge in graph.edges
        if edge.kind is LINK
    }
    assert got == {
        (call_node.id, "call", "", "call", 0, "call_0"),
        (call_ret_node.id, "call_ret", "", "ret", 0, "ret_0"),
        (call_deep_node.id, "call_deep", "", "deep0", 1, "deep_1"),
        (walk_node.id, "walk", "step", "walk", 1, "step_0"),
        (walk_node.id, "walk", "arrive", "walk", 2, "arrive_0"),
        (arm.id, "route", "body", "loop", 0, "loop_0"),
        (run.id, "route", "", "loop", None, "loop_0"),
        (run.id, "route", "", "loop", None, "loop_1"),
        (spot.id, "call_spot", "", "node", None, "node_0"),
        (goto_node.id, "goto", "", "base", 1, "base_1"),
        (goto_base_node.id, "goto", "", "base", 0, "base_0"),
    }
    assert {key for _, key, *_ in got} <= set(LINKS)
    assert all(edge.dst is None and edge.port is None for edge in graph.edges if edge.kind is LINK)
    assert all(edge.link.headers == ("h0",) for edge in graph.edges if edge.kind is LINK)


def test_links_unresolved():
    call_node = edit.insn("call", 3)
    far = edit.insn("call", 9)
    lists = {"base": ["base_0"], "call": ["call_a", None, None, None]}
    graph = graph_of({"base_0": [call_node, far, end()], "call_a": [end(1)]}, headers={"h0": lists})
    assert [(source, link.index, link.target) for source, link in link_edges(graph)] == [
        (call_node.id, 3, None),
        (far.id, 9, None),
    ]
    spot = edit.insn("call_spot", 5, 10)
    second_graph = graph_of({"base_0": [spot, end()]})
    assert [link.target for _, link in link_edges(second_graph)] == [None]


def test_links_by_header():
    call_node = edit.insn("call", 0)
    routines = {"base_0": [call_node, end()], "a": [end(1)], "b": [end(1)], "base_1": [end()]}
    headers = {
        "h0": {"base": ["base_0"], "call": ["a"]},
        "h1": {"base": ["base_0"], "call": ["b"]},
        "h2": {"base": ["base_1"], "call": ["a"]},
    }
    prog = build(routines, headers)
    proj = Projection(prog)
    graph = proj.routine("base_0")
    assert graph.headers == ("h0", "h1")
    assert sorted((link.target, link.headers) for _, link in link_edges(graph)) == [
        ("a", ("h0",)),
        ("b", ("h1",)),
    ]
    only = proj.routine("base_0", header="h1")
    assert only.headers == ("h1",) and [
        (link.target, link.headers) for _, link in link_edges(only)
    ] == [("b", ("h1",))]
    assert proj.routine("base_0", "h1") is only and proj.routine("base_0") is graph
    with pytest.raises(KeyError):
        proj.routine("base_0", header="h9")
    # a routine no header runs links through all of them
    prog2 = build({**routines, "lost": [edit.insn("call", 0), end()]}, headers)
    lost = Projection(prog2).routine("lost")
    assert lost.headers == ("h0", "h1", "h2")
    assert sorted(link.target for _, link in link_edges(lost)) == ["a", "b"]
    assert next(link.headers for _, link in link_edges(lost) if link.target == "a") == ("h0", "h2")


# ---- marks


def test_marks():
    first_node, second_node = enter(0, 1), enter(0, 2)
    top = edit.if_("if_latch", then=[first_node], else_=[second_node])
    prog = build({"base_0": [top, end()]})
    graph = Projection(prog).routine("base_0")
    assert not any(
        node.edited or node.new for node in graph.nodes.values() if isinstance(node, Stmt)
    )
    assert not graph.edited and not any(scope.edited for scope in graph.scopes.values())
    graph = Projection(prog, edited={first_node.id, top.arms[0].id}).routine("base_0")
    assert {node.id for node in graph.nodes.values() if isinstance(node, Stmt) and node.edited} == {
        first_node.id
    }
    assert graph.nodes[top.id].inner_edits and not graph.nodes[top.id].edited
    assert not graph.nodes[first_node.id].new
    assert [port.edited for port in graph.nodes[top.id].ports] == [False, True]
    assert (
        graph.edited
        and graph.scopes[head_key(top.id)].edited
        and graph.scopes[top.arms[0].id].edited
    )
    assert graph.scopes[ROOT].edited
    # no native address: new code, or a native node an edit changed
    second_node.pc, second_node.origin = None, second_node.id
    insn_node = nop()
    insn_node.id = "u1.0"
    prog.item("base_0").body.append(insn_node)
    graph = Projection(prog).routine("base_0")
    assert {x.id for x in graph.nodes.values() if isinstance(x, Stmt) and x.edited} == {
        second_node.id,
        insn_node.id,
    }
    assert {x.id for x in graph.nodes.values() if isinstance(x, Stmt) and x.new} == {insn_node.id}


def test_pairs():
    first_node = enter(0, 1)
    prog = build({"base_0": [first_node, end()]})
    named = Projection(prog, words=cat.Words({(0, 1): "Idle"})).routine("base_0")
    assert named.nodes[first_node.id].summary == "Move (0, 1) Idle"
    assert Projection(prog).routine("base_0").nodes[first_node.id].summary == "Move (0, 1)"


def test_a_call_says_where_it_leads():
    call_node = edit.insn("call", 0)
    prog = build(
        {"base_0": [call_node, end()], "call_0": [end(1)]},
        {"h0": {"base": ["base_0"], "call": ["call_0"]}},
    )
    assert Projection(prog).routine("base_0").nodes[call_node.id].summary == "Call call_0"
    words = cat.Words(routines={"call_0": "Pick an attack"})
    assert (
        Projection(prog, words=words).routine("base_0").nodes[call_node.id].summary
        == "Call Pick an attack"
    )


def test_hints():
    prog = build({"base_0": [enter(3, 0), enter(1, 2), end()], "call_0": [end(1)]})
    overview = Projection(prog).overview()
    assert overview.routines["base_0"].hint == "plays (3, 0), (1, 2)"
    assert overview.routines["call_0"].hint == "does nothing"


# ---- overview


def small():
    routines = {
        "base_0": [edit.insn("call", 0), edit.insn("call", 0), edit.insn("goto", 1), end()],
        "base_1": [edit.insn("call", 1), end()],
        "call_0": [end(1)],
        "call_1": [end(1)],
        "ev": [edit.insn("call", 1), end(0xFC)],
        "lone": [end(0)],
    }
    headers = {
        "h0": {"base": ["base_0", "base_1"], "call": ["call_0", "call_1"], "int_0x20": ["ev"]},
        "h1": {"base": ["base_0", "base_1"], "call": ["call_0", "call_1"]},
    }
    return build(routines, headers)


def test_overview():
    overview = Projection(small()).overview()
    assert [header.name for header in overview.headers] == ["h0", "h1"]
    first_header, second_header = overview.header("h0"), overview.header("h1")
    assert first_header.variants == tuple(range(9)) and second_header.variants == tuple(
        range(9, 17)
    )
    top = {
        entry_point.point.title: entry_point.routine for entry_point in first_header.entry_points
    }
    assert top["Top"] == "base_0" and top["On notice"] == "ev" and top["On enrage"] is None
    assert {
        entry_point.point.title: entry_point.routine for entry_point in second_header.entry_points
    }["On notice"] is None
    assert [entry_point.point.title for entry_point in first_header.entry_points] == [
        entry_point.title for entry_point in cat.ENTRY_POINTS
    ]
    assert [graph.name for graph in first_header.groups] == ["Decisions", "Events", "Calls"]
    assert [graph.routines for graph in first_header.groups] == [
        ("base_0", "base_1"),
        ("ev",),
        ("call_0", "call_1"),
    ]
    assert [graph.name for graph in second_header.groups] == ["Decisions", "Calls"]
    assert first_header.groups[0].lists[0].info == cat.list_info("base")
    assert [
        (stmt.index, stmt.name, stmt.kind) for stmt in first_header.groups[1].lists[0].slots
    ] == [(0, "ev", "routine")]
    assert first_header.routines == (
        "base_0",
        "base_1",
        "call_0",
        "call_1",
        "ev",
    ) and second_header.routines == (
        "base_0",
        "base_1",
        "call_0",
        "call_1",
    )
    assert first_header.unlisted == () and overview.routines["lone"].headers == ()
    calls = {
        (call_edge.src, call_edge.dst, call_edge.kind): call_edge.count
        for call_edge in first_header.calls
    }
    assert calls == {
        ("base_0", "call_0", "call"): 2,
        ("base_0", "base_1", "goto"): 1,
        ("base_1", "call_1", "call"): 1,
        ("ev", "call_1", "call"): 1,
    }
    assert {(call_edge.src, call_edge.dst) for call_edge in second_header.calls} == {
        ("base_0", "call_0"),
        ("base_0", "base_1"),
        ("base_1", "call_1"),
    }
    info = overview.routines
    assert [(caller.routine, caller.sites) for caller in info["call_0"].callers] == [("base_0", 2)]
    assert sorted((caller.routine, caller.sites) for caller in info["call_1"].callers) == [
        ("base_1", 1),
        ("ev", 1),
    ]
    assert info["call_1"].reached_from == 2 and info["base_0"].reached_from == 0
    assert info["base_0"].entries == ("Top",) and info["ev"].entries == ("On notice",)
    assert info["call_1"].entries == ()
    assert info["base_0"].headers == ("h0", "h1") and info["base_0"].shared
    assert info["ev"].headers == ("h0",) and not info["ev"].shared
    assert info["base_0"].variants == tuple(range(17)) and info["ev"].variants == tuple(range(9))
    assert info["call_0"].nodes == 1 and info["base_0"].nodes == 4
    assert not any(routine_info.edited or routine_info.new for routine_info in info.values())


def test_list_slot_kinds():
    program = build(
        {"base_0": [end(0)]},
        {"h0": {"base": ["base_0", None, ir.External(0x10), "blob"]}},
        data=("blob",),
    )
    group = Projection(program).overview().header("h0").groups[0]
    assert [(slot.index, slot.name, slot.kind) for slot in group.lists[0].slots] == [
        (0, "base_0", "routine"),
        (1, None, "empty"),
        (2, None, "extern"),
        (3, "blob", "data"),
    ]
    assert group.routines == ("base_0",)  # data and empty slots are no routine


def test_nodes_carry_their_source():
    top = edit.if_("if_latch", then=[nop()], else_=[nop()])
    program = build({"base_0": [top, nop(), end(0)], "empty": []}, {"h0": {"base": ["base_0"]}})
    graph = Projection(program).routine("base_0")
    block = program.item("base_0").body[0]
    stmt = graph.nodes[block.id]
    assert (stmt.pc, stmt.origin, stmt.close) == (block.pc, block.origin, block.close)
    assert stmt.close is not None and stmt.pc is not None
    assert [(port.pc, port.origin, port.arm) for port in stmt.ports[1:]] == [
        (block.arms[0].pc, block.arms[0].origin, block.arms[0].id)
    ]
    assert (stmt.ports[0].pc, stmt.ports[0].origin, stmt.ports[0].arm) == (None, None, "")
    join = graph.nodes[join_id(block.id)]
    assert (join.owner, join.scope, join.depth, join.dead, join.falls_off) == (
        block.id,
        "",
        0,
        False,
        False,
    )
    assert graph.nodes[ENTRY].falls_off is False
    assert Projection(program).routine("empty").nodes[ENTRY].falls_off is True


def test_stmt_and_port_fields():
    pick = edit.random([(8, [nop()]), (24, [nop(), nop()])])
    pick.origin, pick.arms[1].origin = "o1", "o2"
    plain = nop()
    program = build({"base_0": [pick, plain, end(0)]})
    graph = Projection(program).routine("base_0")
    stmt, plain_stmt = graph.nodes[pick.id], graph.nodes[plain.id]
    assert (stmt.origin, stmt.size, stmt.chance) == ("o1", 4, cat.chance(pick))
    assert [(port.weight, port.share, port.size, port.origin) for port in stmt.ports] == [
        (8, 8, 1, None),
        (24, 24, 2, "o2"),
    ]
    assert (plain_stmt.ports, plain_stmt.chance, plain_stmt.origin) == ((), None, None)
    assert graph.nodes[ENTRY].routine == "base_0" and graph.nodes[ENTRY].falls_off is False
    assert Projection(build({"empty": []})).routine("empty").nodes[ENTRY].routine == "empty"


def test_implicit_port_fields():
    top = edit.if_("if_latch", then=[nop()])
    program = build({"base_0": [top, end(0)]})
    stmt = Projection(program).routine("base_0").nodes[top.id]
    port = stmt.ports[1]
    assert (port.name, port.scope, port.head, port.arm, port.sub) == ("else", None, False, "", None)
    assert (port.args, port.weight, port.share, port.size) == ({}, None, None, 0)
    assert (port.falls, port.pc, port.origin, port.edited) == (True, None, None, False)


def test_overview_fields():
    program = build(
        {"base_0": [edit.insn("call", 0), end(0)], "call_0": [end(1)]},
        {"h0": {"base": ["base_0"], "call": ["call_0"]}},
    )
    overview = Projection(program).overview()
    assert overview.row == program.row
    view = overview.header("h0").groups[0].lists[0]
    assert (view.field, view.table) == (LISTS["base"], "h0_base_l")
    assert overview.routines["base_0"].hint == "Call call[0]"
    assert overview.routines["base_0"].entries == ("Top",)
    assert overview.routines["call_0"].entries == ()


def test_projection_of_an_applied_set():
    program = build({"base_0": [nop(), end(0)]})
    edit_set = EditSet.from_lift(program)
    edit_set.inserts["u1"] = Insert(Anchor("after", program.item("base_0").body[0].id), [nop()])
    applied = apply(program, edit_set)
    proj = Projection(applied)
    assert proj.program is applied.program and proj.touched == frozenset(applied.touched)
    assert proj.routine("base_0").edited and Projection(applied.program).touched == frozenset()


def test_unknown_scope_has_no_crumbs():
    program = build({"base_0": [end(0)]})
    graph = Projection(program).routine("base_0")
    with pytest.raises(KeyError, match="nowhere"):
        graph.crumbs("nowhere")


def test_overview_marks():
    prog = small()
    edited_node = prog.item("call_0").body[0]
    edited_node.pc = None
    overview = Projection(prog).overview()
    assert [
        routine_name
        for routine_name, routine_info in overview.routines.items()
        if routine_info.edited
    ] == ["call_0"]
    prog.routines()[1].address = None
    overview = Projection(prog).overview()
    assert [
        routine_name for routine_name, routine_info in overview.routines.items() if routine_info.new
    ] == ["base_1"]
    overview = Projection(prog, edited={prog.item("base_0").body[0].id}).overview()
    assert sorted(
        routine_name
        for routine_name, routine_info in overview.routines.items()
        if routine_info.edited
    ) == ["base_0", "call_0"]


# ---- every opcode


def test_every_opcode():
    nodes = [node for opcode in OPCODES.values() for node in opcode_nodes(opcode, filled=True)]
    for position, node in enumerate(x for x in ir.walk(nodes)):
        node.id = f"s{position}"
    prog = ir.Program(1, BASE, [ir.Routine("all", nodes)])
    graph = Projection(prog).routine("all")
    assert {node.opcode.name for node in graph.nodes.values() if isinstance(node, Stmt)} == {
        operand.name for operand in OPCODES.values()
    }
    assert rebuild(graph) == nodes
    for node in graph.nodes.values():
        if isinstance(node, Stmt):
            assert node.title and node.summary and "{" not in node.summary
            assert node.kind is cat.kind_of(node.opcode) and node.confidence in cat.Confidence
            assert (node.end is not None) == (node.opcode.flow is Flow.END)


# ---- the game


@pytest.fixture(scope="module")
def progs(game):
    """Every species row of every overlay, lifted."""
    out: dict[int, ir.Program] = {}
    for species in EM_SPECIES:
        out.update(lift.lift_all(script.Scripts(game, species)))
    return out


def expected(nodes, live, stmts, joins):
    """The statements control reaches, and the joins it ends in, from the tree alone."""
    ended = not live
    for node in nodes:
        if not ended:
            stmts.add(node.id)
        if isinstance(node, ir.Block):
            expected(node.head, not ended, stmts, joins)
            for arm in node.arms:
                expected(arm.body, not ended, stmts, joins)
            ports = node.head or node.arms or node.opcode.shape is Shape.IF_ELSE
            if (
                not ended
                and not is_terminal(node)
                and node.opcode.shape is not Shape.REPEAT
                and ports
            ):
                joins.add(join_id(node.id))
        ended = ended or is_terminal(node)


def reached(graph: RoutineGraph) -> set[str]:
    seen, todo = set(), [ENTRY]
    while todo:
        node_id = todo.pop()
        if node_id not in seen:
            seen.add(node_id)
            todo += [edge.dst for edge in graph.out(node_id) if edge.dst is not None]
    return seen


def check_graph(graph: RoutineGraph, routine: ir.Routine):
    assert rebuild(graph) == routine.body, (routine.name, "tree")
    assert list(graph.nodes)[0] == ENTRY and isinstance(graph.nodes[ENTRY], Entry)
    stmts, joins = set(), set()
    expected(routine.body, True, stmts, joins)
    assert reached(graph) == {ENTRY, *stmts, *joins}, (routine.name, "reach")
    live = {node.id for node in graph.nodes.values() if not node.dead}
    assert live == {ENTRY, *stmts, *joins}, (routine.name, "dead")
    assert {node.id for node in graph.nodes.values() if isinstance(node, Join)} >= joins
    for edge in graph.edges:
        assert (edge.dst is None) == (edge.kind is LINK) and edge.src in graph.nodes
        assert edge.dst is None or edge.dst in graph.nodes
    for node in graph.nodes.values():
        if isinstance(node, Stmt) and node.block:
            for index in range(len(node.ports)):
                ours = [
                    edge
                    for edge in graph.out(node.id)
                    if edge.port == index and edge.kind in (PORT, LOOP)
                ]
                assert len(ours) == 1, (routine.name, node.id, index)
            assert node.size == 1 + sum(port.size for port in node.ports)
        onward = [
            edge
            for edge in graph.out(node.id)
            if edge.kind in (NEXT, JOIN, LOOP) and edge.port is None
        ]
        if node.dead or (isinstance(node, Stmt) and node.block and node.join):
            continue
        if isinstance(node, Stmt) and node.terminal:
            assert not onward, (routine.name, node.id)
        else:
            assert len(onward) == 1 - node.falls_off, (routine.name, node.id)
    assert (
        graph.size
        == sum(isinstance(node, Stmt) for node in graph.nodes.values())
        == graph.scopes[ROOT].size
    )
    flow = [x for scope in graph.scopes.values() for x in scope.nodes]
    assert sorted(flow) == sorted(graph.nodes)


def test_game_lossless(progs):
    assert len(progs) == 42
    count = 0
    for program in progs.values():
        proj = Projection(program)
        assert {header.name for header in program.headers()} == {
            header.name for header in proj.overview().headers
        }
        for routine in program.routines():
            check_graph(proj.routine(routine.name), routine)
            count += 1
    assert count > 4000


def test_game_ports(progs):
    for program in progs.values():
        proj = Projection(program)
        for routine in program.routines():
            graph = proj.routine(routine.name)
            for second_node in ir.walk(routine.body):
                if not isinstance(second_node, ir.Block):
                    continue
                stmt = graph.nodes[second_node.id]
                assert isinstance(stmt, Stmt)
                spec = cat.ports(second_node)
                have = [port for port in stmt.ports if port.scope is not None]
                want = ([spec.head] if spec.head else []) + list(spec.arms)
                assert [port.name for port in have] == want
                assert [port.arm for port in have if not port.head] == [
                    arm.id for arm in second_node.arms
                ]
                assert stmt.title == cat.title(second_node) and stmt.chance == cat.chance(
                    second_node
                )
                extra = [port for port in stmt.ports if port.scope is None]
                if second_node.opcode.shape is Shape.IF_ELSE and not second_node.arms:
                    assert [port.name for port in extra] == ["else"]
                elif second_node.opcode.shape is Shape.SWITCH and not any(
                    arm.sub == 2 for arm in second_node.arms
                ):
                    assert [port.name for port in extra] == ["otherwise"]
                else:
                    assert not extra
                if second_node.opcode.shape is Shape.RANDOM:
                    assert sum(port.share for port in stmt.ports) == cat.DRAW
                    assert [port.weight for port in stmt.ports] == [
                        arm.args["weight"] for arm in second_node.arms
                    ]


def test_game_ops(progs):
    used, seen = set(), set()
    kinds: Counter[str] = Counter()
    for program in progs.values():
        proj = Projection(program)
        used |= {
            node.opcode.name for node in program.nodes() if isinstance(node, ir.Insn | ir.Block)
        }
        for routine in program.routines():
            graph = proj.routine(routine.name)
            for node in graph.nodes.values():
                if isinstance(node, Stmt):
                    seen.add(node.opcode.name)
                    assert node.title and node.summary and "{" not in node.summary
            kinds.update(edge.link.kind for edge in graph.edges if edge.link)
    assert used == seen and len(used) > 100
    assert set(kinds) <= set(LINKS) and set(LINKS) - set(kinds) <= {"call_spot"}
    assert kinds["call_deep"] > kinds["call"] > 0


def test_game_em75(progs):
    program = progs[75]
    overview = Projection(program).overview()
    assert [header.name for header in overview.headers] == ["h0"] and overview.headers[
        0
    ].variants == tuple(range(17))
    header = overview.headers[0]
    points = [
        (entry_point.point.title, entry_point.routine, entry_point.point.confidence.label)
        for entry_point in header.entry_points
    ]
    assert points == [
        ("Top", "base_0", "high"),
        ("On reset", "int_0x80_0", "medium"),
        ("On roaming", "int_0x40_0", "low"),
        ("On notice", "int_0x20_0", "high"),
        ("On sensed", "int_0x10_0", "low"),
        ("On enrage", "int_0x08_0", "high"),
        ("On other notice", None, "medium"),
        ("On repositioning", "int_0x02_0", "low"),
    ]
    assert [(graph.name, len(graph.routines)) for graph in header.groups] == [
        ("Decisions", 11),
        ("Events", 6),
        ("Calls", 24),
        ("Deep calls", 48),
        ("Routes", 5),
        ("Loops", 1),
        ("Data", 0),
    ]
    assert [graph.name for graph in header.groups] == [
        graph for graph in cat.GROUPS if graph in {x.name for x in header.groups}
    ]
    assert len(header.routines) == len(program.routines()) == 95 and header.unlisted == ()
    info = overview.routines
    assert [(caller.routine, caller.sites) for caller in info["call_3"].callers] == [("base_3", 1)]
    assert [(caller.routine, caller.sites) for caller in info["deep0_2"].callers] == [("call_0", 2)]
    assert info["base_3"].reached_from == 1 and info["base_0"].entries == ("Top",)
    assert info["int_0x20_0"].entries == ("On notice",) and info["int_0x20_0"].reached_from == 0
    calls = {
        (call_edge.src, call_edge.dst, call_edge.kind): call_edge.count
        for call_edge in header.calls
    }
    assert calls[("base_0", "call_7", "call")] == 1 and calls[("base_0", "base_1", "goto")] == 1
    assert calls[("base_2", "base_3", "goto")] >= 1
    assert all(
        not routine_info.shared and routine_info.headers == ("h0",)
        for routine_info in info.values()
    )
    assert info["call_3"].nodes == 174 == Projection(program).routine("call_3").size


def test_game_calls(progs):
    """The overview's call counts, from the instructions' own list refs."""
    for row in (75, 82, 1):
        program = progs[row]
        proj = Projection(program)
        overview = proj.overview()
        tables = program.tables()
        names = {routine.name for routine in program.routines()}
        reach = program.reach()
        for header in program.headers():
            want: Counter[tuple[str, str, str]] = Counter()
            for routine in program.routines():
                if header.name not in reach[routine.name]:
                    continue
                for node in ir.walk(routine.body):
                    if not isinstance(node, ir.Insn) or node.opcode.name in (
                        "route_run",
                        "call_spot",
                    ):
                        continue
                    if node.opcode.flow not in (Flow.GOTO, Flow.CALL):
                        continue
                    for ref in ir.refs(node):
                        dst = program.entry(header, ref, tables)
                        if dst in names and ref.kind in ("goto", "call", "walk"):
                            kind = "goto" if node.opcode.flow is Flow.GOTO else node.opcode.name
                            want[(routine.name, dst, kind)] += 1
            have = {
                (third_node.src, third_node.dst, third_node.kind): third_node.count
                for third_node in overview.header(header.name).calls
                if third_node.kind not in ("route",)
            }
            assert have == dict(want), (row, header.name)


def test_game_shared(progs):
    program = progs[1]
    overview = Projection(program).overview()
    assert len(overview.headers) == 7
    shared = {
        routine_name
        for routine_name, routine_info in overview.routines.items()
        if routine_info.shared
    }
    assert shared and len(shared) < len(overview.routines)
    reach = program.reach()
    assert shared == {
        routine_name for routine_name, headers_reached in reach.items() if len(headers_reached) > 1
    }
    some = next(routine_info for routine_info in overview.routines.values() if routine_info.shared)
    types = {
        variant
        for name in some.headers
        for header in program.headers()
        if header.name == name
        for variant in header.variants
    }
    assert some.variants == tuple(sorted(types))
    # a link resolves by the headers that run the routine
    proj = Projection(program)
    graph = proj.routine(some.name)
    assert graph.headers == some.headers
    for edge in graph.edges:
        if edge.link and edge.link.target:
            assert set(edge.link.headers) <= set(some.headers)


def test_game_marks(progs):
    program = progs[75]
    hub, edit_set = enraged_after_hub(program, main=0, sub=1, gate=0)
    got = apply(program, edit_set)
    assert got.ok and got.touched == ("base_0",)
    want = {hub.id} | {node.id for node in got.program.nodes() if node.id.startswith("u1.")}
    assert len(want) == 3
    assert edited_ids(got) == want
    proj = Projection(got)
    flagged, new = set(), set()
    for routine in got.program.routines():
        graph = proj.routine(routine.name)
        flagged |= {
            node.id for node in graph.nodes.values() if isinstance(node, Stmt) and node.edited
        }
        new |= {node.id for node in graph.nodes.values() if isinstance(node, Stmt) and node.new}
        assert graph.edited == (routine.name == "base_0")
    assert flagged == want and new == want - {hub.id}
    top = proj.routine("base_0")
    block = next(
        node for node in top.nodes.values() if isinstance(node, Stmt) and node.block and node.new
    )
    assert block.id.startswith("u1.") and block.inner_edits
    assert block.scope == top.nodes[hub.id].scope and top.nodes[hub.id].edited
    assert top.nodes[hub.id].edited and not top.nodes[hub.id].new
    overview = proj.overview()
    assert [
        routine_name
        for routine_name, routine_info in overview.routines.items()
        if routine_info.edited
    ] == ["base_0"]
    assert not any(routine_info.new for routine_info in overview.routines.values())
    assert rebuild(top) == got.program.item("base_0").body
    # a delete leaves no node to mark: the routine is still edited
    dele = EditSet.from_lift(program)
    gone = next(
        (routine.name, node)
        for routine in program.routines()
        if routine.name != "base_0"
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Insn) and node.opcode.flow is Flow.NEXT
    )
    dele.node(gone[1].id).delete = True
    cut = apply(program, dele)
    name = gone[0]
    assert cut.touched == (name,) and edited_ids(cut) == frozenset()
    proj = Projection(cut)
    assert proj.routine(name).edited and not proj.routine("base_0").edited
    assert not any(
        node.edited for node in proj.routine(name).nodes.values() if isinstance(node, Stmt)
    )
    assert [
        routine_name
        for routine_name, routine_info in proj.overview().routines.items()
        if routine_info.edited
    ] == [name]
    # the lift with the edit set's ids: the node the set changes
    assert edited_ids(edit_set) == {hub.id}
    plain = Projection(program, edited=edited_ids(edit_set))
    edited_node_ids = {
        node.id
        for node in plain.routine("base_0").nodes.values()
        if isinstance(node, Stmt) and node.edited
    }
    assert edited_node_ids == {hub.id}
    assert not any(
        routine_info.edited
        for routine_info in plain.overview().routines.values()
        if routine_info.name != "base_0"
    )
    assert plain.overview().routines["base_0"].edited
    assert not any(
        node.new for node in plain.routine("base_0").nodes.values() if isinstance(node, Stmt)
    )
    # the same program with nothing edited has no marks at all
    clean = Projection(apply(program, EditSet.from_lift(program)))
    assert not any(routine_info.edited for routine_info in clean.overview().routines.values())


def test_game_timing(progs):
    program = progs[75]
    start = time.perf_counter()
    proj = Projection(program)
    proj.routine("call_3")
    one = time.perf_counter() - start
    big = progs[1]
    start = time.perf_counter()
    whole = Projection(big)
    for routine in big.routines():
        whole.routine(routine.name)
    graphs = time.perf_counter() - start
    start = time.perf_counter()
    whole.overview()
    over = time.perf_counter() - start
    nodes = sum(1 for node in big.nodes() if isinstance(node, ir.Insn | ir.Block))
    print(
        f"graph: em75 call_3 alone {one * 1000:.0f} ms (with reach); em01 {len(big.routines())} "
        f"routines, {nodes} nodes: graphs {graphs * 1000:.0f} ms, overview {over * 1000:.0f} ms"
    )
    assert one < 0.5 and graphs < 10 and over < 2
