# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's model: a view of the AI script one header runs, and the workspace's decode."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu import files
from mhfu.em.intel import SpeciesIntel
from mhfu.files import Extracted
from mhfu.testing import overlay_image, words_text, write_game
from mhfu_ai_script import build, edit, ir, source
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.editset import EditSet, apply, set_args
from mhfu_ai_script.graph import ENTRY, Projection, Stmt, edited_ids, join_id
from mhfu_ai_script.testing import enraged_after_hub, first_enter
from mhfu_port.data import Data
from mhfu_studio.monster import brain, brain_graph, species
from mhfu_studio.monster.brain import BrainView, History
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.workspace import BRAIN, READS, MonsterWorkspace
from mhfu_studio.shell import places
from mhfu_studio.shell.studio import Studio

from .conftest import end, enter, program, world

SB_OPCODE = 0x28


def heads(view: BrainView) -> list[str]:
    return [line.text for line in view.lines if line.depth == 0]


def test_a_header_keeps_what_it_runs() -> None:
    brain_program = program()
    assert heads(brain.view(brain_program, "h0")) == [
        "row 75 at 0x00002000",
        "routine r_a",
        "routine r_b",
        "routine r_c",
        "routine r_i",
        "table h0_base_l: r_a r_b",
        "table call_l: r_c -",
        "table stages_l: d1",
        "table int_l: r_i",
        "data d0",
        "header h0 variants 0-3",
    ]
    assert heads(brain.view(brain_program, "h1")) == [
        "row 75 at 0x00002000",
        "routine r_a",
        "routine r_c",
        "routine r_d",
        "table h1_base_l: r_a r_d",
        "table call_l: r_c -",
        "header h1 variants 4-6,8",
    ]


def test_an_unknown_header() -> None:
    with pytest.raises(KeyError):
        brain.view(program(), "h9")


def kept(brain_program: ir.Program, header: str, wanted: Callable[[str], bool]) -> str:
    """The source of the whole program, cut by top-level line to the groups `wanted` names."""
    text = "\n".join(line.text for line in source.render(brain_program, header))
    return "\n".join(group for group in re.split(r"\n(?=\S)", text) if wanted(group.split("\n")[0]))


KEPT = {
    "h0": (
        "row ",
        "routine r_a",
        "routine r_b",
        "routine r_c",
        "routine r_i",
        "table h0_base_l",
        "table call_l",
        "table stages_l",
        "table int_l",
        "data d0",
        "header h0",
    ),
    "h1": (
        "row ",
        "routine r_a",
        "routine r_c",
        "routine r_d",
        "table h1_base_l",
        "table call_l",
        "header h1",
    ),
}


@pytest.mark.parametrize("name", ["h0", "h1"])
def test_the_view_is_the_kept_source_as_a_tree(name: str) -> None:
    brain_program = program()
    view = brain.view(brain_program, name)
    assert "\n".join(line.text for line in view.lines) == kept(
        brain_program, name, lambda first_line: first_line.startswith(KEPT[name])
    )
    order: list[int] = []

    def walk(row: int) -> None:
        order.append(row)
        for child in view.children[row]:
            walk(child)

    for top in view.top:
        walk(top)
    assert order == list(range(len(view.lines)))
    for row, parent in enumerate(view.parent):
        assert (
            (view.lines[parent].depth < view.lines[row].depth)
            if parent >= 0
            else view.lines[row].depth == 0
        )
        assert (row in view.children[parent]) if parent >= 0 else (row in view.top)


def test_arms_sit_beside_their_block() -> None:
    view = brain.view(program(), "h0")
    (opener,) = (index for index, line in enumerate(view.lines) if line.text.strip() == "if_latch")
    (arm,) = (index for index, line in enumerate(view.lines) if line.text.strip() == "else")
    assert (
        view.parent[arm] == view.parent[opener]
        and view.lines[arm].depth == view.lines[opener].depth
    )
    assert [view.lines[index].text.strip() for index in view.children[opener]] == [
        "enter 3 0 0",
        "call 0",
    ]


def test_row_of_is_the_node() -> None:
    brain_program, view = program(), brain.view(program(), "h0")
    nodes = [node.id for node in brain_program.nodes() if node.id in view.row_of]
    assert [view.lines[view.row_of[node]].node for node in nodes] == nodes
    assert view.row_of["n0"] < view.row_of["n1"] and "n13" not in view.row_of  # r_x's `end`


def test_the_outline_names_the_lists() -> None:
    view = brain.view(program(), "h0")
    named = {
        outline_entry.name: [
            (outline_item.index, outline_item.name) for outline_item in outline_entry.items
        ]
        for outline_entry in view.outline
    }
    assert named == {
        "base": [(0, "r_a"), (1, "r_b")],
        "call": [(0, "r_c"), (1, None)],
        "interrupt 0x10": [(0, "r_i")],
        "stages": [(0, "d1")],
    }
    base, call, interrupt, stages = view.outline
    assert [outline_entry.index for outline_entry in view.outline] == [0, 1, 3, 5]
    for item in (*base.items, call.items[0], interrupt.items[0]):
        assert item.row is not None and view.lines[item.row].text == f"routine {item.name}"
    assert call.items[1].row is None and stages.items[0].row is None  # empty; data


def test_find() -> None:
    view = brain.view(program(), "h0")
    enters = [
        index for index, line in enumerate(view.lines) if line.text.strip().startswith("enter")
    ]
    assert len(enters) == 3 and view.find("ENTER") == enters
    assert view.find("  enter 3 0 0 ") == [enters[0]]
    assert view.find("") == [] and view.find("no such text") == []
    # a 0x query is also an address; any other number is text only
    row = view.row_of["n1"]
    assert view.lines[row].pc == 0x1004
    assert view.find("0x1004") == view.find("0X1004") == [row] and view.find("1004") == []
    assert view.find("0x2000") == view.find("routine r_a")


def test_ancestors_and_targets() -> None:
    brain_program = program()
    view = brain.view(brain_program, "h0")
    inner = view.find("enter 3 0 0")[0]
    ancestors = view.ancestors(inner)
    assert [view.lines[index].text.strip() for index in ancestors] == ["routine r_a", "if_latch"]
    assert view.ancestors(ancestors[0]) == [] and view.ancestors(inner) == [
        *view.ancestors(ancestors[1]),
        ancestors[1],
    ]
    goto, call = view.find("goto")[0], view.find("call 0")[0]
    target_routine = next(routine for routine in brain_program.routines() if routine.name == "r_c")
    assert view.target_row(call) == view.row_of[target_routine.body[0].id]
    assert view.lines[view.target_row(goto) or 0].text.strip() == "enter 0 3 0"
    other = brain.view(brain_program, "h1")  # the same line leads where this header's list sends it
    assert other.lines[other.target_row(other.find("goto")[0]) or 0].text.strip() == "enter 7 7 0"
    assert view.target_row(inner) is None


def test_top_and_span() -> None:
    view = brain.view(program(), "h0")
    inner = view.find("enter 3 0 0")[0]
    top = view.find("routine r_a")[0]
    assert view.top_of(inner) == view.top_of(top) == top
    opener, arm = view.find("if_latch")[0], view.find("else")[0]
    assert list(view.span(opener)) == list(range(opener, arm))  # the arm sits beside its opener
    assert (
        list(view.span(top))[-1] == view.find("goto")[0]
        and len(view.span(view.find("table h0")[0])) == 1
    )
    assert sum(len(view.span(top_row)) for top_row in view.top) == len(
        view.lines
    )  # the top rows cover every row


def test_enters_by_row() -> None:
    view = brain.view(program(), "h0")
    assert {view.lines[row].text.strip(): pair for row, pair in view.enters.items()} == {
        "enter 3 0 0": (3, 0),
        "enter 1 4 0": (1, 4),
        "enter 0 3 0": (0, 3),
    }
    assert view.labels == {}


def test_lines_by_address_and_where_an_enter_resumes() -> None:
    brain_program = program()
    block = next(node for node in brain_program.nodes() if isinstance(node, ir.Block))
    block.close = 0x1100
    view = brain.view(brain_program, "h0")
    row = view.row_of
    assert view.rows_by_address[0x1000] == row["n0"] and view.rows_by_address[0x1004] == row["n1"]
    assert view.rows_by_address[0x100C] == row["n3"]  # an arm's marker is a line too
    assert 0x1100 not in view.rows_by_address and view.closes == {0x1100: row["n0"]}
    assert view.ends == {0x1008: row["n1"], 0x1014: row["n4"], 0x101C: row["n6"]}
    assert all(
        view.lines[end_row].text.strip().startswith("enter") for end_row in view.ends.values()
    )
    assert all(view.lines[line_row].pc == pc for pc, line_row in view.rows_by_address.items())
    assert (
        len(view.rows_by_address) == len(view.row_of) and 0x2000 not in view.rows_by_address
    )  # no routine line has one
    other = brain.view(brain_program, "h1")
    assert 0x1018 not in other.rows_by_address and set(other.ends) == {0x1008, 0x1014, 0x102C}


def test_the_headers_in_words() -> None:
    brain_program = program()
    assert [(variant.header, variant.words) for variant in brain.variants(brain_program)] == [
        ("h0", "Map types 0-3"),
        ("h1", "Map types 4-6, 8"),
    ]
    assert (
        brain.variants(brain_program)[1].variants == (4, 5, 6, 8)
        and brain.variants(brain_program)[0].address == 0x3000
    )
    assert brain.default_header(brain_program) == "h0"  # of equals, the first
    assert brain.map_words(tuple(range(17))) == "Every map type"
    assert brain.map_words((5,)) == "Map type 5" and brain.map_words(()) == "No map type"
    assert brain.map_words((0, 1, 2, 3, 4, 6)) == "Map types 0-4, 6"


def test_the_default_header_runs_most_map_types() -> None:
    brain_program = program()
    brain_program.headers()[1].variants = (0, 1, 2, 3, 4, 5)
    assert brain.default_header(brain_program) == "h1"


def test_history() -> None:
    history = History()
    assert history.current is None and not history.can_back and not history.can_forward
    assert history.back() is None and history.forward() is None
    for row in (4, 9, 9, 2):
        history.visit(row)
    assert (
        history.rows == [4, 9, 2]
        and history.current == 2
        and history.can_back
        and not history.can_forward
    )
    assert (history.back(), history.back(), history.back()) == (9, 4, None) and not history.can_back
    assert (history.forward(), history.current, history.can_forward) == (9, 9, True)
    history.visit(7)  # what was ahead is gone
    assert history.rows == [4, 9, 7] and not history.can_forward and history.forward() is None
    history.clear()
    assert history.current is None and history.rows == []


def test_the_history_is_bounded() -> None:
    history = History()
    for row in range(brain.LIMIT + 30):
        history.visit(row)
    assert (
        len(history.rows) == brain.LIMIT
        and history.rows[0] == 30
        and history.current == brain.LIMIT + 29
    )
    for _ in range(brain.LIMIT - 1):
        assert history.back() is not None
    assert history.back() is None and history.current == 30


# ---- the variables


def em_file(root: Path, species_: int, *offsets: int) -> Path:
    """`root`'s em overlay of `species_`: one `sb $zero, offset($s0)` per offset."""
    words = [SB_OPCODE << 26 | 16 << 21 | offset for offset in offsets] or [0]
    text = words_text(words)
    write_game(root, {files.em_overlay(species_): overlay_image("", text)})
    return Extracted(root).path(files.em_overlay(species_))


def test_uses_are_the_survey_and_the_ranges() -> None:
    brain_program = world()
    got = brain.uses(brain_program)
    assert got.vars == script_vars.survey(brain_program) and got.ranges == 1
    assert brain.var_of is script_vars.var_of


def test_uses_scan_the_overlay(tmp_path: Path) -> None:
    em_file(tmp_path, 75, 0x52B)
    got = brain.uses(world(), brain.em_overlay(lambda: Extracted(tmp_path), 75))
    assert got.vars[2].kind is script_vars.Kind.SPECIES and got.vars[4].kind.value == "free"


def test_the_em_overlay_is_read_once_and_may_be_missing(tmp_path: Path) -> None:
    game = Extracted(tmp_path)
    assert brain.em_overlay(lambda: game, 75) is None
    em_file(tmp_path, 75)
    first = brain.em_overlay(lambda: game, 75)
    assert first is not None and brain.em_overlay(lambda: game, 75) is first
    assert brain.em_overlay(lambda: game, 76) is None  # no overlay for the row

    def lost() -> Extracted:
        raise FileNotFoundError("no game")

    assert brain.em_overlay(lost, 75) is None


# ---- the Code pane and the Graph pane agree


def test_a_node_is_a_row_and_a_row_a_node() -> None:
    brain_program = program()
    view = brain.view(brain_program, "h0")
    for nid, row in view.row_of.items():
        assert view.node_at(row) == nid and view.row_for(nid) == row
    assert view.node_at(0) is None and view.node_at(view.routine_row["r_a"]) is None
    block = next(node for node in brain_program.nodes() if isinstance(node, ir.Block))
    assert view.row_for(join_id(block.id)) == view.row_of[block.id]  # a join is its block's
    assert view.row_for(ENTRY, "r_b") == view.routine_row["r_b"] and view.row_for(ENTRY) is None
    assert view.row_for("nope") is None and view.row_for("n13") is None  # r_x is not in the view
    assert (
        view.routine_at(view.row_of[block.id]) == "r_a"
        and view.routine_at(view.routine_row["r_c"]) == "r_c"
    )
    assert view.routine_at(view.find("table h0")[0]) is None and view.routine_at(0) is None
    assert view.lines[view.row_for(block.arms[0].id) or 0].text.strip() == "else"
    assert view.routine_row["r_a"] == view.find("routine r_a")[0]


def test_every_node_of_a_scene_is_a_row_in_its_routine() -> None:
    brain_program = program()
    view = brain.view(brain_program, "h0")
    routine_graph = Projection(brain_program).routine("r_a")
    for key in routine_graph.scopes:
        for box in brain_graph.scene(routine_graph, key).nodes:
            row = view.row_for(box.id, "r_a")
            assert row is not None and view.routine_at(row) == "r_a"
            assert (view.node_at(row) == box.id) is (box.kind not in ("entry", "join"))


# ---- the Code pane's rows of an edited program


def edited_toy() -> tuple[ir.Program, set[str]]:
    """r_a with its first enter changed and another after it."""
    brain_program = program()
    edit.modify(brain_program, "n1", sub=5)
    new = enter(7, 7)
    edit.insert(brain_program, "n1", [new], after=True)
    return brain_program, {"n1", new.id}


def test_edited_rows_are_new_code_and_the_edit_sets() -> None:
    brain_program, ids = edited_toy()
    view = brain.view(brain_program, "h0", ids)
    assert {view.lines[row].text.strip() for row in view.edited} == {
        "routine r_a",
        "enter 3 5 0",
        "enter 7 7 0",
    }
    assert view.routine_row["r_a"] in view.edited and view.row_of["n1"] in view.edited
    # a lift with the ids an edit set changes: the node has its address still
    got = brain.view(program(), "h0", {"n3"})
    assert got.edited == {got.row_of["n3"], got.routine_row["r_a"]}
    assert brain.view(program(), "h0").edited == frozenset()


def test_rows_and_graph_agree_on_edited() -> None:
    brain_program, ids = edited_toy()
    view = brain.view(brain_program, "h0", ids)
    proj = Projection(brain_program, edited=ids)
    for routine in brain_program.routines():
        if routine.name not in view.routine_row:
            continue
        routine_graph = proj.routine(routine.name)
        for node in routine_graph.nodes.values():
            if isinstance(node, Stmt):
                assert (view.row_of[node.id] in view.edited) == node.edited, node.id
        assert (view.routine_row[routine.name] in view.edited) == routine_graph.edited
    out = brain_graph.outline(proj.overview(), "h0")
    assert {
        routine.routine for group in out.groups for routine in group.rows if routine.edited
    } == {"r_a"}


def test_a_new_routine_is_edited() -> None:
    brain_program = program()
    edit.add(brain_program, ir.Routine("spin", [enter(4, 4), end(1)]))
    edit.put(brain_program, "r_b", [edit.insn("call", ir.Sym("spin"))])
    view = brain.view(brain_program, "h0")
    assert view.routine_row["spin"] in view.edited and view.routine_row["r_b"] in view.edited
    assert view.routine_row["r_c"] not in view.edited


# ---- the renderer's cache must agree with a fresh render


def same(left: brain.BrainView, right: brain.BrainView) -> bool:
    return (
        left.lines,
        left.parent,
        left.row_of,
        left.rows_by_address,
        left.closes,
        left.ends,
        left.edited,
        left.enters,
    ) == (
        right.lines,
        right.parent,
        right.row_of,
        right.rows_by_address,
        right.closes,
        right.ends,
        right.edited,
        right.enters,
    )


def swap(brain_program: ir.Program, item: ir.Item, new: ir.Item) -> ir.Program:
    """What an edit makes: a program that shares every item it leaves alone."""
    return ir.Program(
        brain_program.row,
        brain_program.base,
        [new if existing is item else existing for existing in brain_program.items],
        brain_program.end,
        brain_program.sha1,
    )


def test_a_cached_view_is_the_fresh_one() -> None:
    cache, brain_program = brain.Renderer(), program()
    first_view = brain.view(brain_program, "h0", renderer=cache)
    assert same(first_view, brain.view(brain_program, "h0"))
    assert same(brain.view(brain_program, "h0", renderer=cache), first_view)
    edited_program, ids = edited_toy()
    assert same(brain.view(edited_program, "h0", ids, cache), brain.view(edited_program, "h0", ids))
    assert same(
        brain.view(brain_program, "h0", renderer=cache), first_view
    )  # and back, as an undo does


def test_a_routine_an_edit_left_alone_is_not_drawn_again() -> None:
    cache, brain_program = brain.Renderer(), program()
    before = brain.view(brain_program, "h0", renderer=cache)
    routine_a = brain_program.item("r_a")
    assert isinstance(routine_a, ir.Routine)
    mid = enter(6, 6)
    mid.id = "n90"
    swapped = swap(
        brain_program,
        routine_a,
        ir.Routine("r_a", [routine_a.body[0], mid, *routine_a.body[1:]], address=routine_a.address),
    )
    after = brain.view(swapped, "h0", renderer=cache)
    for name in ("r_b", "r_c"):
        row_before, row_after = before.routine_row[name], after.routine_row[name]
        assert all(
            x is y
            for x, y in zip(
                before.lines[row_before : row_before + 2],
                after.lines[row_after : row_after + 2],
                strict=True,
            )
        )
    assert before.lines[1] is not after.lines[1] and same(after, brain.view(swapped, "h0"))


def test_links_are_drawn_again_when_what_they_lead_to_changed() -> None:
    cache, brain_program = brain.Renderer(), program()
    brain.view(brain_program, "h0", renderer=cache)
    # a new first node in r_c: the call that leads there leads to it now
    target_routine = brain_program.item("r_c")
    assert isinstance(target_routine, ir.Routine)
    head = ir.Insn(target_routine.body[0].opcode, dict(target_routine.body[0].args), "n90")
    swapped = swap(
        brain_program,
        target_routine,
        ir.Routine("r_c", [head, *target_routine.body[1:]], address=target_routine.address),
    )
    got = brain.view(swapped, "h0", renderer=cache)
    assert same(got, brain.view(swapped, "h0")) and got.lines[got.find("call 0")[0]].target == "n90"
    # a list slot changed: the goto leads elsewhere, though its routine is the same object
    table = swapped.item("h0_base_l")
    assert isinstance(table, ir.Table)
    z = swap(swapped, table, ir.Table(table.name, ["r_a", "r_c"], table.address))
    moved = brain.view(z, "h0", renderer=cache)
    assert same(moved, brain.view(z, "h0"))
    assert moved.lines[moved.find("goto")[0]].target == got.lines[got.find("call 0")[0]].target


def test_another_header_is_other_lines() -> None:
    cache, brain_program = brain.Renderer(), program()
    view_h0 = brain.view(brain_program, "h0", renderer=cache)
    view_h1 = brain.view(brain_program, "h1", renderer=cache)
    assert same(view_h1, brain.view(brain_program, "h1")) and same(
        brain.view(brain_program, "h0", renderer=cache), view_h0
    )


# ---- the workspace: decoding on the brain worker, caching, labels


@pytest.fixture
def brain_workspace(brain_ws: MonsterWorkspace) -> MonsterWorkspace:
    return brain_ws


def wait(call: Callable[[], Any], seconds: float = 10.0) -> Any:
    """What `call` returns once it is not None: the panel's poll, a sync at a time."""
    end_at = time.monotonic() + seconds
    while (got := call()) is None:
        assert time.monotonic() < end_at, "the worker did not finish"
        time.sleep(0.005)
    return got


def settled(brain_workspace: MonsterWorkspace, row: int) -> Any:
    """The view of `row`, or why there is none, once the worker is done."""
    return wait(lambda: brain_workspace.brain(row) or brain_workspace.brain_error(row) or None)


def test_a_decode_runs_on_the_worker(
    brain_workspace: MonsterWorkspace, decoded: list[tuple[Path, int]]
) -> None:
    assert brain_workspace.brain(75) is None  # started
    view = wait(lambda: brain_workspace.brain(75))
    assert isinstance(view, BrainView) and view.row == 75 and view.header == "h0"
    assert brain_workspace.brain(75) is view and brain_workspace.brain(75, "h0") is not None
    assert len(decoded) == 1 and brain_workspace.brain_error(75) == ""
    assert READS not in brain_workspace.workers.pools  # the survey's pool is not the brain's


def test_another_header_does_not_decode_again(
    brain_workspace: MonsterWorkspace, decoded: list[tuple[Path, int]]
) -> None:
    first = wait(lambda: brain_workspace.brain(75))
    assert [variant.header for variant in brain_workspace.brain_headers(75)] == ["h0", "h1"]
    assert brain_workspace.brain(75, "h1") is None
    second = wait(lambda: brain_workspace.brain(75, "h1"))
    assert second.header == "h1" and second is not first
    assert second.lines != first.lines and len(decoded) == 1
    assert wait(lambda: brain_workspace.brain(76)).row == 76 and len(decoded) == 2


def test_a_header_the_row_has_not_is_the_default(brain_workspace: MonsterWorkspace) -> None:
    assert wait(lambda: brain_workspace.brain(75, "h9")).header == "h0"
    assert brain_workspace.brain(75, "h9") is brain_workspace.brain(75)


def test_enter_lines_are_labelled_by_what_plays(brain_workspace: MonsterWorkspace) -> None:
    view = wait(lambda: brain_workspace.brain(75))
    by_text = {view.lines[row].text.strip(): text for row, text in view.labels.items()}
    assert by_text == {
        "enter 1 4 0": "anim 1",  # the intel's anim for the pair
        "enter 0 3 0": "anim 9",
        "enter 3 0 0": "keeps the last clip",  # a pair the intel has not
    }
    assert wait(lambda: brain_workspace.brain(75, "h1")).labels  # a view of its own is labelled too


def test_another_species_is_read_from_its_own_intel(brain_workspace: MonsterWorkspace) -> None:
    assert brain_workspace.plays(1, 4, species=75).text() == "anim 1"
    assert brain_workspace.plays(1, 4, species=75).slot == 1
    assert brain_workspace.plays(1, 4, species=7).text() == "keeps the last clip"  # no intel for it
    assert brain_workspace.plays(1, 4).text() == brain_workspace.plays(1, 4, species=None).text()


def test_the_host_plays_through_its_port(
    brain_workspace: MonsterWorkspace, port_doc: Any, synthetic_pac: bytes
) -> None:
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    assert brain_workspace.host_species == 75
    assert brain_workspace.plays(1, 4, species=75) == brain_workspace.plays(1, 4)
    assert (
        brain_workspace.plays(1, 4, species=75).move == "charge"
    )  # the port's own, not the host's anim


def test_a_sibling_row_is_labelled_from_its_overlay(brain_workspace: MonsterWorkspace) -> None:
    assert wait(lambda: brain_workspace.brain(88)).labels


def test_the_intel_is_read_on_the_worker(
    brain_workspace: MonsterWorkspace, intel75: SpeciesIntel, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []

    def find(species_id: int, root: Path | None = None, data: Any = None) -> SpeciesIntel:
        threads.append(threading.current_thread())
        return intel75

    del brain_workspace.intel_cache[75]
    monkeypatch.setattr(species, "find", find)
    assert wait(lambda: brain_workspace.brain(75)).labels
    assert threads and threading.main_thread() not in threads
    assert brain_workspace.intel_cache[75] is intel75


def test_the_rows_are_scanned_once(brain_workspace: MonsterWorkspace) -> None:
    scans: list[Path] = []

    def scan(game: Extracted) -> dict[int, int]:
        scans.append(game.root)
        return {75: 75}

    brain_workspace.scan_brain = scan
    assert brain_workspace.brain_rows() is None
    assert wait(brain_workspace.brain_rows) == {75: 75} and brain_workspace.brain_rows() == {75: 75}
    assert len(scans) == 1


def test_a_row_no_overlay_serves(
    brain_workspace: MonsterWorkspace, decoded: list[tuple[Path, int]]
) -> None:
    def none(game: Extracted, row: int) -> ir.Program:
        decoded.append((game.root, row))
        raise brain.NoScript(row)

    brain_workspace.decode_brain = none
    assert brain_workspace.brain(5) is None
    settled(brain_workspace, 5)
    assert brain_workspace.brain_error(5) == "Bullfango (em05) has no AI script the studio reads"
    assert brain_workspace.brain(5) is None and brain_workspace.brain(5, "h1") is None
    assert len(decoded) == 1  # the error is kept
    assert brain_workspace.brain_error(75) == ""  # for that row only


def test_a_decode_that_fails_says_so(brain_workspace: MonsterWorkspace) -> None:
    def bad(game: Extracted, row: int) -> ir.Program:
        raise ValueError("a routine does not end")

    brain_workspace.decode_brain = bad
    settled(brain_workspace, 75)
    assert (
        brain_workspace.brain_error(75)
        == "reading the AI script of Tigrex (em75) failed (a routine does not end)"
    )


def test_without_a_game(monkeypatch: pytest.MonkeyPatch) -> None:
    for place in places.PLACES:
        monkeypatch.delenv(place.env, raising=False)
    workspace = MonsterWorkspace()
    assert (
        workspace.brain(75) is None
        and workspace.brain_rows() is None
        and workspace.brain_headers(75) == []
    )
    assert workspace.brain_note and workspace.brain_error(75) == workspace.brain_note
    assert BRAIN not in workspace.workers.pools  # nothing was started


def test_the_worker_stops_with_the_workspace(brain_workspace: MonsterWorkspace) -> None:
    wait(lambda: brain_workspace.brain(75))
    assert BRAIN in brain_workspace.workers.pools
    brain_workspace.close()
    assert BRAIN not in brain_workspace.workers.pools


def test_a_studio_names_the_decode_until_it_is_taken(brain_workspace: MonsterWorkspace) -> None:
    gate = threading.Event()
    decode = brain_workspace.decode_brain
    brain_workspace.decode_brain = lambda game, row: decode(game, row) if gate.wait() else None
    studio = Studio([brain_workspace])
    try:
        assert brain_workspace.brain(75) is None  # started, on the studio's registry
        [running] = studio.busy()
        assert running.startswith("brain: decode Tigrex (em75) (running ")
    finally:
        gate.set()  # a worker left waiting holds the interpreter at exit
    wait(lambda: brain_workspace.brain(75))
    assert studio.busy() == []


# ---- which species the tab shows


def test_the_species_of_a_port(
    brain_workspace: MonsterWorkspace, port_doc: Any, synthetic_pac: bytes
) -> None:
    assert brain_workspace.brain_species is None
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    assert brain_workspace.brain_species == 75
    brain_workspace.browse_brain(76)
    assert brain_workspace.brain_species == 76
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    assert brain_workspace.brain_species == 75  # a new document picks again


def test_the_species_of_a_monster_pac(
    brain_workspace: MonsterWorkspace, synthetic_pac: bytes, tmp_path: Path
) -> None:
    name = f"file_{files.monster_pac(75):05d}.bin"
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "tigrex", path=tmp_path / name))
    assert brain_workspace.doc is None and brain_workspace.brain_species == 75
    brain_workspace.browse_brain(1)
    assert brain_workspace.brain_species == 1
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "mine", path=tmp_path / "mine.bin"))
    assert brain_workspace.brain_species is None
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "unsaved"))
    assert brain_workspace.brain_species is None


# ---- the game


@pytest.fixture(scope="module")
def served(shipped: Extracted) -> dict[int, int]:
    return brain.rows(shipped)


def test_every_overlay_serves_its_own_row(served: dict[int, int]) -> None:
    assert all(served[species_id] == species_id for species_id in files.EM_SPECIES)
    assert {served[species_row] for species_row in (75, 76, 88)} == {
        75
    }  # em75 serves its siblings' rows
    assert all(0 < row < files.SPECIES_ROWS for row in served)


def test_em75_has_one_header_and_its_enters(shipped: Extracted) -> None:
    brain_program = brain.decode(shipped, 75)
    (only,) = brain.variants(brain_program)
    assert only.words == "Every map type" and only.address is not None
    view = brain.view(brain_program, only.header)
    assert view.header == "h0" and len(view.lines) > 1000
    assert view.find("enter 3 0 0") and len(view.enters) > 100


def test_a_sibling_row_decodes_from_its_overlay(shipped: Extracted) -> None:
    brain_program = brain.decode(shipped, 76)
    assert (
        brain_program.row == 76
        and brain.view(brain_program, brain.default_header(brain_program)).lines
    )
    with pytest.raises(brain.NoScript):
        brain.decode(shipped, 5)


def test_a_workspace_labels_the_real_em75(
    shipped: Extracted, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    workspace = MonsterWorkspace(Data(shipped, shipped))
    try:
        view = wait(lambda: workspace.brain(75), 120)
        assert workspace.intel_of(75) is not None, workspace.intel_errors
        assert view.labels and set(view.labels) <= set(view.enters)
        assert any(text.startswith("anim ") for text in view.labels.values())
    finally:
        workspace.close()


@pytest.fixture(scope="module")
def lift75(shipped: Extracted) -> ir.Program:
    return brain.decode(shipped, 75)


@pytest.fixture(scope="module")
def lift01(shipped: Extracted) -> ir.Program:
    return brain.decode(shipped, 1)


def test_the_view_of_an_applied_edit(lift75: ir.Program) -> None:
    hub, edit_set = enraged_after_hub(lift75)
    built = build.Built.from_lift(lift75, edit_set)
    assert built.ok
    ids = edited_ids(built.applied)
    cache = brain.Renderer()
    view = brain.view(built.program, "h0", ids, cache)
    assert same(view, brain.view(built.program, "h0", ids))
    new = {node.id for node in built.program.nodes() if node.id.startswith("u1.")}
    assert len(new) == 2 and ids == new | {hub.id}
    assert {view.node_at(row) for row in view.edited} == {
        None,
        hub.id,
        *new,
    }  # None: the routine's line
    assert view.routine_row["base_0"] in view.edited and len(view.edited) == 4
    assert not brain.view(lift75, "h0").edited
    assert same(brain.view(lift75, "h0", renderer=cache), brain.view(lift75, "h0"))  # undone


@pytest.mark.parametrize("fixture", ["lift75", "lift01"])
def test_a_view_after_one_edit_is_cheap(fixture: str, request: pytest.FixtureRequest) -> None:
    lift: ir.Program = request.getfixturevalue(fixture)
    header = brain.default_header(lift)
    hub = first_enter(lift, None)
    edit_set = EditSet.from_lift(lift)
    set_args(edit_set, lift, hub.id, sub=0)
    got = apply(lift, edit_set)
    ids = edited_ids(got)
    cache = brain.Renderer()
    brain.view(lift, header, renderer=cache)

    def best(func: Callable[[], object]) -> float:
        times = []
        for _ in range(3):
            start_time = time.perf_counter()
            func()
            times.append(time.perf_counter() - start_time)
        return min(times) * 1000

    cold = best(lambda: brain.view(got.program, header, ids))
    warm = best(lambda: brain.view(got.program, header, ids, cache))
    lines = len(brain.view(got.program, header, ids, cache).lines)
    print(f"\n{fixture}: view of {lines} lines {cold:.0f} ms, after one edit {warm:.0f} ms")
    assert same(brain.view(got.program, header, ids, cache), brain.view(got.program, header, ids))
    assert warm < cold and warm < 150
