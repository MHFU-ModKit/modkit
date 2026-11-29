# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The trigger outline and a trigger's rows: what each row says, how the rows are laid out, and
how the scope behaves in the panel."""

from __future__ import annotations

from typing import Any

import pytest
from mhfu_port import behaviour as model
from mhfu_port.behaviour import Block, MoveNode, Path, Trigger
from mhfu_port.manifest import Move
from mhfu_studio.monster import behaviour
from mhfu_studio.monster.behaviour import ALL, CANVAS, ORDER
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.node_size import FRAME_BOTTOM, FRAME_TOP
from mhfu_studio.monster.panels import rows, triggers
from mhfu_studio.monster.panels.behaviour import (
    ORDER_HINT,
    SCOPED,
    SCOPED_HINT,
    UNPLACED,
    WARN,
    BehaviourPanel,
)
from mhfu_studio.monster.panels.node_graph import NodeSpec
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def rank_label(*places: int) -> str:
    """Places as the outline writes them, comma-separated."""
    return ", ".join(f"#{index}" for index in places)


def rule_line(place: int, trigger: str) -> str:
    """A line of a move's tip: a rule and its trigger."""
    return f"{rank_label(place)} \u00b7 {trigger}"


def rng(low: int, high: int) -> str:
    return f"#{low}\u2013#{high}"


def graph(manifest: Any) -> None:
    """Six rules: two while charge plays (ranks 1, 2), a flinch of any part (3), a flinch of
    the head (4), a notice (5) and a part break (6); stamp is played by three of them."""
    for name in ("stamp", "stamp_2", "flinch_head", "howl"):
        manifest.moves[name] = Move(clip="walk")
    behaviour = manifest.behaviour
    behaviour.blocks["b1"] = Block(
        "played_for", (260.0, 0.0), {"frames": 20}, next=["b2"], label="first"
    )
    behaviour.blocks["b2"] = Block("cooldown", (460.0, 0.0), {"frames": 30}, play=["stamp"])
    behaviour.blocks["b3"] = Block("played_for", (260.0, 100.0), {"frames": 90}, play=["stamp_2"])
    behaviour.blocks["b4"] = Block("on_flinch", (260.0, 200.0), play=["stamp"], label="any flinch")
    behaviour.blocks["b5"] = Block("on_flinch", (260.0, 300.0), {"part": 1}, play=["flinch_head"])
    behaviour.blocks["b6"] = Block("on_noticed", (260.0, 400.0), next=["b7"])
    behaviour.blocks["b7"] = Block("force", (460.0, 400.0), play=["howl"], label="at once")
    behaviour.blocks["b8"] = Block("on_part_broken", (260.0, 500.0), {"part": 1}, play=["stamp"])
    behaviour.moves["charge"] = MoveNode((0.0, 0.0), ["b1", "b3"])
    manifest.moves["charge"] = Move(clip="walk")
    for index, name in enumerate(("stamp", "stamp_2", "flinch_head", "howl")):
        behaviour.moves[name] = MoveNode((900.0, 160.0 * index))


@pytest.fixture
def trigger_workspace(workspace: MonsterWorkspace) -> MonsterWorkspace:
    assert workspace.doc is not None
    workspace.doc.edit(graph)
    workspace.sync()
    return workspace


def make(qtbot: Any, workspace: MonsterWorkspace) -> BehaviourPanel:
    studio = Studio([workspace])
    panel = BehaviourPanel(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(1100, 640)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    qtbot.wait(20)
    return panel


@pytest.fixture
def panel(qtbot: Any, trigger_workspace: MonsterWorkspace) -> BehaviourPanel:
    return make(qtbot, trigger_workspace)


def doc(workspace: MonsterWorkspace) -> PortDocument:
    assert workspace.doc is not None
    return workspace.doc


def pick(qtbot: Any, panel: BehaviourPanel, key: str) -> None:
    """A click on the outline's row for `key`."""
    out = panel.outline
    QTest.mouseClick(out.viewport(), LEFT, NONE, out.visualItemRect(out.item_of(key)).center())
    qtbot.wait(40)


def shown(panel: BehaviourPanel) -> set[str]:
    return set(panel.view._shown)


def node_position(panel: BehaviourPanel, node: str) -> list[float]:
    return list(panel.view._shown[node].view.xy_pos)


def frames(panel: BehaviourPanel) -> list[str]:
    """The frame titles top to bottom."""
    nodes = [node for node in panel.view.viewer.all_nodes() if not hasattr(node, "text_item")]
    return [node.name for node in sorted(nodes, key=lambda node: node.xy_pos[1])]


def cells(panel: BehaviourPanel) -> dict[str, tuple[str, str, str, str]]:
    """The outline's rows by key: title, count, range, kind."""
    out = panel.outline
    return {
        str(out.item(index).data(triggers.KEY)): out.item(index).data(triggers.CELL)
        for index in range(out.count())
        if out.item(index).data(triggers.KEY) is not None
    }


# ---- the outline ----------------------------------------------------------------------------- #


def test_the_outline_lists_all_then_every_trigger_with_its_count_and_range(
    panel: BehaviourPanel,
) -> None:
    rowsby = cells(panel)
    assert rowsby[ALL][0] == "All rules (6)"
    assert rowsby["during:charge"][:3] == ("charge", "2", rng(1, 2))
    assert rowsby["on_flinch"][:3] == ("Flinch", "2", rng(3, 4))
    assert rowsby["on_noticed"][:3] == ("Notice", "1", rank_label(5))
    assert rowsby["on_part_broken"][:3] == ("Part break", "1", rank_label(6))
    texts = [
        panel.outline.item(index).data(triggers.CELL) for index in range(panel.outline.count())
    ]
    heads = [call[0] for call in texts if call[3] == "head"]
    assert heads == ["When", "Between moves", "While a move plays"]


def test_a_trigger_with_no_rules_is_greyed_and_dashed(panel: BehaviourPanel) -> None:
    rowsby = cells(panel)
    empty = [
        "on_combat_entered",
        "on_combat_left",
        "on_tail_cut",
        "on_enraged",
        "on_calmed",
        "on_signal",
        "any_time",
        "idle",
        "host_state",
    ]
    for key in empty:
        assert rowsby[key][1:] == ("—", "", "none"), key
    assert [row_key for row_key, columns in rowsby.items() if columns[3] == "none"] == empty
    assert rowsby["host_state"][0] == "In state"


def test_every_row_has_a_tip(panel: BehaviourPanel) -> None:
    out = panel.outline
    for index in range(out.count()):
        item = out.item(index)
        if item.data(triggers.KEY) is not None:
            assert item.toolTip(), item.data(triggers.KEY)
    assert out.item_of("during:charge").toolTip().startswith("The rules that start from")


def test_the_outline_follows_the_document(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b9", Block("on_tail_cut", (0.0, 600.0), play=["howl"])
        )
    )
    trigger_workspace.refresh()
    panel.sync()
    rowsby = cells(panel)
    assert rowsby[ALL][0] == "All rules (7)" and rowsby["on_tail_cut"][1:3] == ("1", rank_label(7))


def test_the_words_of_a_trigger(trigger_workspace: MonsterWorkspace) -> None:
    assert trigger_workspace.manifest is not None
    trigger_by_key = {
        trigger.key: trigger for trigger in model.triggers(trigger_workspace.manifest)
    }
    assert triggers.span(trigger_by_key["on_flinch"]) == rng(3, 4) and triggers.span(
        trigger_by_key["on_noticed"]
    ) == rank_label(5)
    assert triggers.span(trigger_by_key["on_tail_cut"]) == ""
    assert triggers.title(trigger_by_key["on_part_broken"]) == "Part break"
    assert (
        triggers.says(trigger_by_key["on_part_broken"], 6)
        == f"All › Part break — 1 rule, {rank_label(6)} of 6"
    )
    assert triggers.says(trigger_by_key["during:charge"], 6) == (
        f"All › While charge plays — 2 rules, {rng(1, 2)} of 6"
    )
    assert triggers.says(trigger_by_key["on_tail_cut"], 6) == "All › Tail cut — no rules"
    assert triggers.owner(list(trigger_by_key.values()), {}, "b7") == "on_noticed"
    assert triggers.owner(list(trigger_by_key.values()), {}, "nope") is None


# ---- the rows -------------------------------------------------------------------------------- #


def spec(index: str, title: str = "x", **kwargs: Any) -> NodeSpec:
    return NodeSpec(index, title, "condition", (7.0, 7.0), ("in",), ("out",), **kwargs)


def trigger(*paths: Path, section: Any = "event", name: str = "") -> Trigger:
    held = tuple((rank, path) for rank, path in enumerate(paths, 1))
    return Trigger("t", section, "on_noticed", name, held)


BLOCKS = {
    index: spec(index, f"B{index}", badge=f"{rank_label(1)} {WARN}") for index in ("b1", "b2", "b3")
}
NOTES = {"b1": "go", "b2": "", "b3": "then"}
MOVES = {"m": spec("move:m", "m"), "n": spec("move:n", "n")}


def test_node_of_maps_a_displayed_node_back(trigger_workspace: MonsterWorkspace) -> None:
    shown = ("b1", "b1~2", "ref:b3:stamp", "ref:b3~2:stamp", "open:b3", "frame:4", "move:charge")
    assert [rows.node_of(index) for index in shown] == [
        "b1",
        "b1",
        "move:stamp",
        "move:stamp",
        "",
        "",
        "move:charge",
    ]
    assert [rows.ref_of(index) for index in shown] == [
        None,
        None,
        ("b3", "stamp"),
        ("b3", "stamp"),
        ("b3", None),
        None,
        None,
    ]
    assert trigger_workspace.manifest is not None
    assert rows.players(model.paths(trigger_workspace.manifest)) == {
        "stamp": (1, 3, 6),
        "stamp_2": (2,),
        "flinch_head": (4,),
        "howl": (5,),
    }


def test_a_rule_is_a_row_of_its_blocks_and_the_move_it_plays() -> None:
    trigger_spec = trigger(Path(("b1", "b2"), "m", None), Path(("b3",), "m", None))
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {"m": (1, 2, 9)}, tips={"m": "m's tip"})
    assert [row.title for row in plan.rows] == [f"{rank_label(1)} · go", f"{rank_label(2)} · then"]
    assert [[node.id for node in row.nodes] for row in plan.rows] == [
        ["b1", "b2", "ref:b2:m"],
        ["b3", "ref:b3:m"],
    ]
    ref = plan.rows[0].nodes[-1]
    assert (ref.title, ref.ref, ref.badge) == ("▸ m", True, "×3")
    assert ref.tip == "m's tip"
    assert {(wire.src, wire.dst) for wire in plan.links} == {
        ("b1", "b2"),
        ("b2", "ref:b2:m"),
        ("b3", "ref:b3:m"),
    }
    assert all(node.badge == WARN for node in plan.rows[0].nodes[:2]), "the rank is on the frame"


def test_a_move_played_by_one_rule_has_no_count() -> None:
    plan = rows.plan(trigger(Path(("b1",), "m", None)), BLOCKS, NOTES, MOVES, {"m": (1,)})
    ref = plan.rows[0].nodes[-1]
    assert ref.badge == "" and ref.tip == "m", "the move's name when nothing says more"


def test_a_rule_with_no_note_says_so() -> None:
    plan = rows.plan(trigger(Path(("b2",), "m", None)), BLOCKS, NOTES, MOVES, {})
    assert plan.rows[0].title == f"{rank_label(1)} · (no note)"


def test_a_rule_with_no_move_yet_ends_in_a_placeholder_after_the_others() -> None:
    open_rule = Path(("b1", "b2"), "", None)
    trigger_spec = trigger(Path(("b3",), "m", None))
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {"m": (1,)}, [open_rule])
    assert [row.rank for row in plan.rows] == [1, None]
    assert [row.id for row in plan.rows] == ["frame:1", "frame:new:b1:1"]
    last = plan.rows[1]
    assert [node.id for node in last.nodes] == ["b1", "b2", "open:b2"]
    assert last.title == "unfinished \u00b7 go" and last.path == open_rule
    end = last.nodes[-1]
    assert (end.title, end.ref) == ("\u25b8 plays\u2026", True) and end.tip
    assert ("b2", "open:b2") in {(wire.src, wire.dst) for wire in plan.links}
    assert plan.row_of("open:b2") is last and plan.row_of("frame:1") is plan.rows[0]
    assert plan.row_of("nope") is None


def test_a_rule_that_plays_nothing_by_design_ends_at_its_last_block() -> None:
    plan = rows.plan(trigger(Path(("b1", "b2"), None, None)), BLOCKS, NOTES, MOVES, {})
    assert [node.id for node in plan.rows[0].nodes] == ["b1", "b2"] and len(plan.links) == 1
    assert plan.rows[0].rank == 1


def test_a_while_trigger_starts_from_its_move_once() -> None:
    trigger_spec = trigger(
        Path(("b1",), "n", "m"), Path(("b3",), "n", "m"), section="move", name="m"
    )
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {"n": (1, 2)})
    assert plan.start is not None and plan.start.id == "move:m"
    assert [node.id for node in plan.nodes].count("move:m") == 1
    wired = {(wire.src, wire.src_port, wire.dst) for wire in plan.links if wire.src == "move:m"}
    assert wired == {("move:m", "while playing", "b1"), ("move:m", "while playing", "b3")}


def test_a_block_on_two_rules_is_drawn_twice_and_the_copy_is_faded() -> None:
    trigger_spec = trigger(Path(("b1", "b2"), "m", None), Path(("b1", "b3"), "m", None))
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {})
    ids = [node.id for row in plan.rows for node in row.nodes]
    assert ids.count("b1") == 1 and "b1~2" in ids
    copy = next(node for row in plan.rows for node in row.nodes if node.id == "b1~2")
    assert copy.dim and not next(node for node in plan.rows[0].nodes if node.id == "b1").dim


def sizes(plan: rows.Plan) -> dict[str, tuple[float, float]]:
    return {node.id: (168.0, 60.0 + 13 * (index % 2)) for index, node in enumerate(plan.nodes)}


def test_place_stacks_the_rows_in_rank_order_and_runs_them_left_to_right() -> None:
    trigger_spec = trigger(
        Path(("b1", "b2"), "m", None), Path(("b3",), "n", None), Path(("b2",), "m", None)
    )
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {})
    size = sizes(plan)
    nodes, frames = rows.place(plan, size)
    node_by_id = {node.id: node for node in nodes}
    tops = [node_by_id[row.nodes[0].id].position[1] for row in plan.rows]
    assert tops == sorted(tops) and len(set(tops)) == 3
    for row in plan.rows:
        x_values = [node_by_id[node.id].position[0] for node in row.nodes]
        assert x_values == sorted(x_values) and len(set(x_values)) == len(x_values)
        gaps = [
            x_values[index + 1] - x_values[index] - size[row.nodes[index].id][0]
            for index in range(len(x_values) - 1)
        ]
        assert gaps == [rows.GAP_X] * len(gaps)
    assert [finding.title for finding in frames] == [row.title for row in plan.rows]
    for above, below in zip(plan.rows, plan.rows[1:], strict=False):  # frames do not touch
        bottom = node_by_id[above.nodes[0].id].position[1] + max(
            size[node.id][1] for node in above.nodes
        )
        assert (
            node_by_id[below.nodes[0].id].position[1] - FRAME_TOP
            >= bottom + FRAME_BOTTOM + rows.GAP_Y - 1e-6
        )


def test_place_puts_a_move_trigger_left_of_the_rows_and_level_with_their_middle() -> None:
    trigger_spec = trigger(
        Path(("b1",), "n", "m"), Path(("b3",), "n", "m"), section="move", name="m"
    )
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {})
    size = sizes(plan)
    nodes, _ = rows.place(plan, size)
    node_by_id = {node.id: node for node in nodes}
    start = node_by_id["move:m"]
    assert start.position[0] == 0.0 and all(
        node.position[0] > start.position[0] + size["move:m"][0]
        for node in nodes
        if node is not start
    )
    first, last = node_by_id["b1"], node_by_id["b3"]
    middle = (first.position[1] + last.position[1] + size["b3"][1]) / 2
    assert abs(start.position[1] + size["move:m"][1] / 2 - middle) < 40


def test_place_leaves_the_specs_it_was_given_alone() -> None:
    trigger_spec = trigger(Path(("b1",), "m", None))
    plan = rows.plan(trigger_spec, BLOCKS, NOTES, MOVES, {})
    before = [node.position for node in plan.nodes]
    rows.place(plan, sizes(plan))
    assert [node.position for node in plan.nodes] == before


# ---- the scope in the panel ------------------------------------------------------------------ #


def to_canvas(qtbot: Any, panel: BehaviourPanel) -> None:
    """The Canvas half of the header's toggle, clicked."""
    QTest.mouseClick(panel.mode.buttons[CANVAS], LEFT, NONE)
    qtbot.wait(60)


def to_order(qtbot: Any, panel: BehaviourPanel) -> None:
    QTest.mouseClick(panel.mode.buttons[ORDER], LEFT, NONE)
    qtbot.wait(60)


def test_all_canvas_is_the_stored_canvas_unchanged(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    to_canvas(qtbot, panel)
    manifest = doc(trigger_workspace).manifest
    assert panel.workspace.scope == ALL and trigger_workspace.all_view == CANVAS
    assert shown(panel) == {*manifest.behaviour.blocks, *map(behaviour.move_id, manifest.moves)}
    assert node_position(panel, "b2") == [460.0, 0.0] and not panel.spread.isHidden()
    assert panel.title.text().startswith("8 blocks · 6 of")


def test_a_trigger_shows_only_its_rules_in_rank_order(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    assert trigger_workspace.scope == "on_flinch" and shown(panel) == {
        "b4",
        "b5",
        "ref:b4:stamp",
        "ref:b5:flinch_head",
    }
    assert frames(panel) == [f"{rank_label(3)} · any flinch", f"{rank_label(4)} · (no note)"]
    assert panel.title.text() == f"All › Flinch — 2 rules, {rng(3, 4)} of 6"
    assert panel.spread.isHidden() and panel.hint.text() == SCOPED_HINT
    assert panel.view._shown["ref:b4:stamp"].view.badge == "×3"
    assert panel.view._shown["ref:b4:stamp"].view.toolTip().splitlines() == [
        "stamp \u00b7 played by 3 rules",
        rule_line(1, "while charge"),
        rule_line(3, "Flinch"),
        rule_line(6, "Part break"),
    ]
    pick(qtbot, panel, ALL)
    assert trigger_workspace.scope == ALL and "b8" in shown(panel) and panel.spread.isHidden()


def test_a_rule_that_plays_nothing_is_a_row_without_a_move(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    def count(manifest: Any) -> None:
        blocks = manifest.behaviour.blocks
        blocks["b9"] = Block("on_tail_cut", (260.0, 600.0), next=["b10"], label="count the cuts")
        blocks["b10"] = Block("counter_add", (460.0, 600.0), {"counter": "cuts"})

    doc(trigger_workspace).edit(count)
    trigger_workspace.sync()
    panel.sync()
    pick(qtbot, panel, "on_tail_cut")
    assert shown(panel) == {"b9", "b10"}
    assert frames(panel) == [f"{rank_label(1)} · count the cuts"], (
        "a rule that plays nothing ranks first"
    )
    assert {(wire.src, wire.dst) for wire in panel.view._links} == {("b9", "b10")}
    assert panel.title.text() == f"All › Tail cut — 1 rule, {rank_label(1)} of 7"


def test_a_while_trigger_draws_its_move_once_wired_into_every_row(
    qtbot: Any, panel: BehaviourPanel
) -> None:
    pick(qtbot, panel, "during:charge")
    assert behaviour.move_id("charge") in shown(panel)
    assert {"b1", "b2", "b3", "ref:b2:stamp", "ref:b3:stamp_2"} <= shown(panel)
    wires = {(wire.src, wire.dst) for wire in panel.view._links}
    assert wires >= {
        (behaviour.move_id("charge"), "b1"),
        (behaviour.move_id("charge"), "b3"),
        ("b1", "b2"),
    }
    assert frames(panel) == [f"{rank_label(1)} · first", f"{rank_label(2)} · (no note)"]
    first = panel.view._shown["b1"].view
    start = panel.view._shown[behaviour.move_id("charge")].view
    assert start.xy_pos[0] + start.width < first.xy_pos[0]


def test_an_empty_trigger_shows_nothing_and_says_so(qtbot: Any, panel: BehaviourPanel) -> None:
    pick(qtbot, panel, "on_tail_cut")
    assert shown(panel) == set() and frames(panel) == []
    assert panel.title.text() == "All › Tail cut — no rules"


def test_a_scope_changes_fit_the_canvas(qtbot: Any, panel: BehaviourPanel) -> None:
    pick(qtbot, panel, "on_noticed")
    seen = panel.view.viewer.mapToScene(panel.view.viewer.viewport().rect()).boundingRect()
    assert all(
        seen.contains(shown_node.view.sceneBoundingRect())
        for shown_node in panel.view._shown.values()
    )
    panel.view.viewer.set_zoom(0.2)
    pick(qtbot, panel, "on_part_broken")
    seen = panel.view.viewer.mapToScene(panel.view.viewer.viewport().rect()).boundingRect()
    assert all(
        seen.contains(shown_node.view.sceneBoundingRect())
        for shown_node in panel.view._shown.values()
    )
    assert panel.view.viewer.transform().m11() > 0.5


def test_the_scope_survives_a_sync_and_a_rebuilt_panel(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    before = shown(panel)
    panel.sync()
    trigger_workspace.sync()
    panel.sync()
    assert trigger_workspace.scope == "during:charge" and shown(panel) == before
    again = make(qtbot, trigger_workspace)
    assert (
        shown(again) == before and again.outline.currentItem().data(triggers.KEY) == "during:charge"
    )


def test_a_scope_that_is_gone_falls_back_to_all(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    doc(trigger_workspace).edit(
        lambda port_manifest: setattr(port_manifest.behaviour.moves["charge"], "during", [])
    )
    trigger_workspace.refresh()
    panel.sync()
    assert trigger_workspace.scope == ALL and "b8" in shown(panel)


def test_a_finding_on_a_block_outside_the_scope_switches_to_its_trigger(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    trigger_workspace.reveal(("block", "b8"), "behaviour")
    panel.sync()
    assert trigger_workspace.scope == "on_part_broken" and "b8" in shown(panel)
    assert panel.view.selected() == ["b8"]
    assert panel.outline.currentItem().data(triggers.KEY) == "on_part_broken"
    trigger_workspace.reveal(("block", "b8"), "behaviour")
    panel.sync()
    assert trigger_workspace.scope == "on_part_broken", "a block in the scope keeps it"


def test_a_finding_on_a_loose_block_switches_to_all(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b9", Block("cooldown", (0.0, 700.0), {"frames": 5})
        )
    )
    trigger_workspace.refresh()
    panel.sync()
    pick(qtbot, panel, "on_flinch")
    trigger_workspace.reveal(("block", "b9"), "behaviour")
    panel.sync()
    assert (
        trigger_workspace.scope == ALL
        and panel.view.selected() == ["b9"]
        and trigger_workspace.all_view == CANVAS
    )


def test_a_move_picked_elsewhere_does_not_switch_the_scope(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    trigger_workspace.select_move("stamp")
    panel.sync()
    assert trigger_workspace.scope == "on_flinch"


def test_a_drag_in_a_scope_writes_nothing_and_snaps_back(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    before, here = doc(trigger_workspace).manifest, node_position(panel, "b4")
    item = panel.view._shown["b4"].view
    point = panel.view.viewer.mapFromScene(item.mapToScene(QPointF(item.width / 2, 8)))
    viewport = panel.view.viewer.viewport()
    QTest.mousePress(viewport, LEFT, NONE, point)
    for index in range(1, 6):
        QTest.mouseMove(viewport, point + QPoint(10 * index, 14 * index))
    QTest.mouseRelease(viewport, LEFT, NONE, point + QPoint(50, 70))
    qtbot.wait(60)
    assert doc(trigger_workspace).manifest is before and node_position(panel, "b4") == here


def port_at(panel: BehaviourPanel, node: str, port: str) -> QPoint:
    shown_node = panel.view._shown[node]
    item = shown_node.outs[port] if port in shown_node.outs else shown_node.ins[port]
    return panel.view.viewer.mapFromScene(item.mapToScene(item.boundingRect().center()))


def drag(panel: BehaviourPanel, start: QPoint, end: QPoint) -> None:
    viewport = panel.view.viewer.viewport()
    QTest.mousePress(viewport, LEFT, NONE, start)
    for index in range(1, 6):
        QTest.mouseMove(viewport, start + (end - start) * (index / 5))
    QTest.mouseRelease(viewport, LEFT, NONE, end)


def test_a_trigger_has_no_free_block_menu_and_all_has_it_back(
    qtbot: Any, panel: BehaviourPanel
) -> None:
    menu = panel.view.viewer.context_menus()["graph"]
    assert menu.actions() == [], "the rows of All take no free blocks either"
    to_canvas(qtbot, panel)
    assert len(menu.actions()) == 5
    pick(qtbot, panel, "on_flinch")
    assert menu.actions() == []
    pick(qtbot, panel, ALL)
    assert [action.text() for action in menu.actions()] == [
        "Events",
        "State",
        "Conditions",
        "Modifiers",
        "Effects",
    ]


def test_wiring_in_a_scope_is_refused_with_the_hint(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    before = doc(trigger_workspace).manifest
    drag(panel, port_at(panel, "b4", "out"), port_at(panel, "b5", "in"))  # a block into a block
    qtbot.wait(40)
    assert doc(trigger_workspace).manifest is before and trigger_workspace.message == SCOPED
    assert {(wire.src, wire.dst) for wire in panel.view._links} == {
        ("b4", "ref:b4:stamp"),
        ("b5", "ref:b5:flinch_head"),
    }
    trigger_workspace.message = ""
    pipe = panel.view._pipes()[next(wire for wire in panel.view._links if wire.src == "b4")]
    point = panel.view.viewer.mapFromScene(pipe.path().pointAtPercent(0.25))
    drag(panel, point, point + QPoint(0, 120))  # a wire pulled off
    qtbot.wait(40)
    assert doc(trigger_workspace).manifest is before and trigger_workspace.message == SCOPED


def test_delete_still_works_in_a_scope_and_a_reference_is_its_move(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    panel.view.select(["b4", "ref:b4:stamp"])
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(40)
    blocks = doc(trigger_workspace).manifest.behaviour.blocks
    assert "b4" not in blocks and "stamp" in doc(trigger_workspace).manifest.moves
    assert "b4" not in shown(panel)


def test_picking_a_reference_shows_the_real_move_with_its_note_in_the_bar(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: setattr(port_manifest.moves["stamp"], "label", "the stamp")
    )
    trigger_workspace.refresh()
    panel.sync()
    pick(qtbot, panel, "on_flinch")
    ref = panel.view._shown["ref:b4:stamp"].view
    QTest.mouseClick(
        panel.view.viewer.viewport(),
        LEFT,
        NONE,
        panel.view.viewer.mapFromScene(ref.mapToScene(QPointF(ref.width / 2, 8))),
    )
    qtbot.wait(60)
    assert panel.view.selected() == ["ref:b4:stamp"] and trigger_workspace.move == "stamp"
    assert panel.bar.note is not None and panel.bar.note.get_value() == "the stamp"
    panel.bar.note.ctl.setText("again")
    panel.bar.note.ctl.editingFinished.emit()
    qtbot.wait(40)
    assert doc(trigger_workspace).manifest.moves["stamp"].label == "again"


def test_a_bar_edit_in_a_scope_redraws_the_rows_and_keeps_the_scope(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    panel.view.select(["b1"])
    panel.sync()
    panel.bar.controls["frames"].ctl.setValue(45)
    qtbot.wait(60)
    assert doc(trigger_workspace).manifest.behaviour.blocks["b1"].params == {"frames": 45}
    assert (
        trigger_workspace.scope == "during:charge"
        and panel.view._shown["b1"].view.summary == "45 frames or more"
    )


def test_a_scope_writes_no_block_position(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    before = doc(trigger_workspace).manifest
    for key in ("during:charge", "on_flinch", "on_noticed", "on_part_broken", ALL):
        pick(qtbot, panel, key)
        panel.view.fit()
    assert doc(trigger_workspace).manifest is before, "looking is not an edit"


# ---- editing in a trigger's rows -------------------------------------------------------------- #


def node_pos(panel: BehaviourPanel, node: str) -> QPoint:
    item = panel.view._shown[node].view
    return panel.view.viewer.mapFromScene(item.mapToScene(QPointF(item.width / 2, 8)))


def frame_pos(panel: BehaviourPanel, frame: str) -> QPoint:
    item = panel.view._backdrops[frame].view
    return panel.view.viewer.mapFromScene(item.mapToScene(QPointF(item.width / 2, 12)))


def click(qtbot: Any, panel: BehaviourPanel, where: QPoint) -> None:
    QTest.mouseClick(panel.view.viewer.viewport(), LEFT, NONE, where)
    qtbot.wait(60)


def right_click(qtbot: Any, panel: BehaviourPanel, node: str) -> QMenu:
    """The menu a right-click on `node` offers, shown and closed again."""
    got: list[QMenu] = []
    panel.view.menu_requested.connect(lambda _, menu: got.append(menu))
    viewport, where = panel.view.viewer.viewport(), node_pos(panel, node)
    QTest.mouseMove(viewport, where + QPoint(3, 3))  # the viewer takes its place from the last move
    QTest.mouseMove(viewport, where)

    def close() -> None:
        pop = QApplication.activePopupWidget()
        while pop is not None:
            pop.close()
            pop = QApplication.activePopupWidget()

    QTimer.singleShot(150, close)
    QApplication.sendEvent(
        viewport,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, where, viewport.mapToGlobal(where)),
    )
    qtbot.wait(40)
    return got[-1]


def entry(menu: QMenu, *path: str) -> QAction:
    """The action at `path` in `menu`'s submenus."""
    for name in path[:-1]:
        [menu] = [
            action.menu()
            for action in menu.actions()
            if action.menu() is not None and action.text() == name
        ]
    [act] = [action for action in menu.actions() if action.text() == path[-1]]
    return act


def names(menu: QMenu, *path: str) -> list[str]:
    """The texts of the actions of the submenu at `path` of `menu`."""
    for name in path:
        [menu] = [
            action.menu()
            for action in menu.actions()
            if action.menu() is not None and action.text() == name
        ]
    return [action.text() for action in menu.actions()]


def blocks(workspace: MonsterWorkspace) -> dict[str, Block]:
    return doc(workspace).manifest.behaviour.blocks


def test_plus_rule_is_for_a_trigger_and_adds_a_rule_checked_last(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    assert panel.add_rule.isHidden()
    pick(qtbot, panel, "on_flinch")
    assert (
        not panel.add_rule.isHidden()
        and "checked after every other rule" in panel.add_rule.toolTip()
    )
    before = doc(trigger_workspace).manifest
    panel.add_rule.click()
    qtbot.wait(60)
    new = blocks(trigger_workspace)["b9"]
    assert (new.kind, new.params, new.play) == ("on_flinch", {}, [])
    assert new.position[1] > max(
        block.position[1] for index, block in blocks(trigger_workspace).items() if index != "b9"
    )
    assert model.paths(doc(trigger_workspace).manifest) == model.paths(before), (
        "no move yet: not a rule yet"
    )
    assert panel.view.selected() == ["b9"] and "b9" in shown(panel) and "open:b9" in shown(panel)
    assert frames(panel)[-1] == "unfinished · (no note)"
    assert list(panel.bar.controls) == ["part"] and panel.bar.note is not None
    assert panel.outline.item_of("on_flinch").data(triggers.CELL)[1] == "2", "it does not run yet"
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert doc(trigger_workspace).manifest == before and "b9" not in shown(panel)


def test_plus_rule_in_a_while_trigger_hangs_from_the_moves_port(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    panel.add_rule.click()
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b9"].kind == "played_for"
    assert doc(trigger_workspace).manifest.behaviour.moves["charge"].during == ["b1", "b3", "b9"]
    start = behaviour.move_id("charge")
    assert (start, "b9") in {(wire.src, wire.dst) for wire in panel.view._links}


def test_the_placeholder_picks_the_move_and_the_new_rule_ranks_last(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    panel.add_rule.click()
    qtbot.wait(60)
    click(qtbot, panel, node_pos(panel, "open:b9"))
    assert panel.bar.plays is not None and panel.bar.play is None and panel.bar.note is None
    ctl = panel.bar.plays.ctl
    assert [ctl.itemText(index) for index in range(ctl.count())][:2] == ["pick a move", "charge"]
    ctl.setCurrentIndex(ctl.findText("howl"))
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b9"].play == ["howl"]
    assert [rule.play for rule in model.compile(doc(trigger_workspace).manifest)][-1] == "howl"
    assert panel.view.selected() == ["ref:b9:howl"]
    assert panel.outline.item_of("on_flinch").data(triggers.CELL)[1:3] == ("3", rng(3, 7))
    assert frames(panel)[-1] == f"{rank_label(7)} · (no note)"


def test_the_plays_picker_of_a_reference_retargets_or_empties_it(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    click(qtbot, panel, node_pos(panel, "ref:b4:stamp"))
    assert panel.bar.plays is not None and panel.bar.play is not None
    assert panel.bar.plays.get_value() == "stamp"
    ctl = panel.bar.plays.ctl
    ctl.setCurrentIndex(ctl.findText("howl"))
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b4"].play == ["howl"] and panel.view.selected() == [
        "ref:b4:howl"
    ]
    assert panel.bar.plays.get_value() == "howl"
    panel.bar.plays.ctl.setCurrentIndex(0)  # nothing
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b4"].play == [] and panel.view.selected() == ["open:b4"]
    assert [finding for finding in frames(panel) if finding.startswith("unfinished")] == [
        "unfinished \u00b7 any flinch"
    ]
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert blocks(trigger_workspace)["b4"].play == ["howl"]


def test_the_insert_menu_offers_a_rules_blocks_and_puts_one_after_the_clicked(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    menu = right_click(qtbot, panel, "b1")
    after = entry(menu, "Insert after", "Conditions", "Hunter distance")
    assert names(menu, "Insert after", "Conditions")[:1] == ["Played for at least"]
    assert {action.text() for action in menu.actions()} == {"Insert after", "Delete the rule"}
    assert names(menu, "Insert after") == ["Conditions", "Modifiers", "Effects"]
    assert entry(menu, "Delete the rule") is not None
    before = doc(trigger_workspace).manifest
    after.trigger()
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert (
        block_table["b1"].next == ["b9"]
        and block_table["b9"].kind == "distance"
        and block_table["b9"].next == ["b2"]
    )
    assert panel.view.selected() == ["b9"]
    assert [path.blocks for path in model.paths(doc(trigger_workspace).manifest)][0] == (
        "b1",
        "b9",
        "b2",
    )
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert doc(trigger_workspace).manifest == before


def test_the_menu_of_the_last_block_and_of_a_reference_insert_before_the_play(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    entry(right_click(qtbot, panel, "b4"), "Insert after", "Modifiers", "At most").trigger()
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert (
        block_table["b4"].next == ["b9"]
        and block_table["b4"].play == []
        and block_table["b9"].play == ["stamp"]
    )
    menu = right_click(qtbot, panel, "ref:b9:stamp")
    assert {action.text() for action in menu.actions()} == {
        "Insert before the play",
        "Delete the play",
        "Play in game",
    }
    entry(menu, "Insert before the play", "Modifiers", "Then wait").trigger()
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert (
        block_table["b9"].next == ["b10"]
        and block_table["b10"].play == ["stamp"]
        and block_table["b9"].play == []
    )


def test_the_menu_of_the_placeholder_inserts_and_has_no_play(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    panel.add_rule.click()
    qtbot.wait(60)
    menu = right_click(qtbot, panel, "open:b9")
    assert {action.text() for action in menu.actions()} == {"Insert before the play"}
    entry(menu, "Insert before the play", "Modifiers", "At most").trigger()
    qtbot.wait(60)
    assert (
        blocks(trigger_workspace)["b9"].next == ["b10"]
        and blocks(trigger_workspace)["b10"].play == []
    )
    assert "open:b10" in shown(panel)


def three(qtbot: Any, panel: BehaviourPanel) -> None:
    """Rule 1 of while-charge made b1 -> b9 -> b2."""
    pick(qtbot, panel, "during:charge")
    entry(
        right_click(qtbot, panel, "b1"), "Insert after", "Conditions", "Hunter distance"
    ).trigger()
    qtbot.wait(60)


def test_deleting_a_block_closes_the_chain_up(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    three(qtbot, panel)
    mid = doc(trigger_workspace).manifest
    click(qtbot, panel, node_pos(panel, "b9"))
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert (
        "b9" not in block_table
        and block_table["b1"].next == ["b2"]
        and block_table["b2"].play == ["stamp"]
    )
    assert [path.blocks for path in model.paths(doc(trigger_workspace).manifest)][0] == ("b1", "b2")
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert doc(trigger_workspace).manifest == mid


def test_deleting_the_last_block_gives_its_play_back_to_the_one_before(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    three(qtbot, panel)
    click(qtbot, panel, node_pos(panel, "b2"))
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert (
        "b2" not in block_table
        and block_table["b9"].play == ["stamp"]
        and block_table["b9"].next == []
    )
    assert "ref:b9:stamp" in shown(panel)


def test_deleting_the_first_block_or_the_frame_deletes_the_rule(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    three(qtbot, panel)
    before = doc(trigger_workspace).manifest
    click(qtbot, panel, node_pos(panel, "b1"))
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    block_table = blocks(trigger_workspace)
    assert not {"b1", "b9", "b2"} & set(block_table) and doc(
        trigger_workspace
    ).manifest.behaviour.moves["charge"].during == ["b3"]
    assert frames(panel) == [f"{rank_label(2)} · (no note)"] or len(frames(panel)) == 1
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert doc(trigger_workspace).manifest == before
    click(qtbot, panel, frame_pos(panel, "frame:2"))
    assert panel.view.selected_frames() == ["frame:2"]
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    assert "b3" not in blocks(trigger_workspace) and "b1" in blocks(trigger_workspace)


def test_deleting_a_reference_takes_only_the_play(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    click(qtbot, panel, node_pos(panel, "ref:b4:stamp"))
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    assert (
        blocks(trigger_workspace)["b4"].play == []
        and "stamp" in doc(trigger_workspace).manifest.moves
    )
    assert "open:b4" in shown(panel)
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert blocks(trigger_workspace)["b4"].play == ["stamp"]


def test_the_menu_deletes_a_block_or_a_play(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    three(qtbot, panel)
    entry(right_click(qtbot, panel, "b9"), "Delete the block").trigger()
    qtbot.wait(60)
    assert "b9" not in blocks(trigger_workspace)
    entry(right_click(qtbot, panel, "ref:b2:stamp"), "Delete the play").trigger()
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b2"].play == [] and panel.view.selected() == ["open:b2"]


def test_a_frame_shows_the_rules_note_and_edits_it(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    click(qtbot, panel, frame_pos(panel, "frame:3"))
    assert panel.view.selected_frames() == ["frame:3"]
    assert panel.bar.note is not None and panel.bar.note.get_value() == "any flinch"
    title = [widget.text() for widget in panel.bar.findChildren(type(panel.title))][0]
    assert title == f"Rule {rank_label(3)}" and not panel.bar.controls
    panel.bar.note.ctl.setText("the flinch rule")
    panel.bar.note.ctl.editingFinished.emit()
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b4"].label == "the flinch rule"
    assert frames(panel)[0] == f"{rank_label(3)} · the flinch rule"
    assert panel.view.selected_frames() == ["frame:3"], "the frame stays selected"
    assert panel.bar.note.get_value() == "the flinch rule"


def test_a_block_note_is_not_the_rules_note_but_joins_it(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    entry(right_click(qtbot, panel, "b1"), "Insert after", "Modifiers", "At most").trigger()
    qtbot.wait(60)
    assert panel.bar.note is not None
    panel.bar.note.ctl.setText("limit it")
    panel.bar.note.ctl.editingFinished.emit()
    qtbot.wait(60)
    assert frames(panel)[0] == f"{rank_label(1)} · first; limit it"


# ---- order and play ------------------------------------------------------------------------- #


def drag_frame(
    qtbot: Any, panel: BehaviourPanel, frame: str, onto: str, below: bool = True
) -> None:
    """A frame's title dragged to the title of another frame, a little past it."""
    viewport, frame_point = panel.view.viewer.viewport(), frame_pos(panel, frame)
    below_point = frame_pos(panel, onto) + QPoint(0, 24 if below else -24)
    QTest.mousePress(viewport, LEFT, NONE, frame_point)
    for index in range(1, 8):
        QTest.mouseMove(viewport, frame_point + (below_point - frame_point) * (index / 7))
    QTest.mouseRelease(viewport, LEFT, NONE, below_point)
    qtbot.wait(80)


def order(workspace: MonsterWorkspace) -> list[str]:
    return [rule.play for rule in model.compile(doc(workspace).manifest)]


def test_dragging_a_frame_down_swaps_two_ranks_and_leaves_the_rest(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    before, rules = doc(trigger_workspace).manifest, model.compile(doc(trigger_workspace).manifest)
    assert order(trigger_workspace) == ["stamp", "stamp_2", "stamp", "flinch_head", "howl", "stamp"]
    drag_frame(qtbot, panel, "frame:3", "frame:4")
    after = model.compile(doc(trigger_workspace).manifest)
    assert after[2] == rules[3] and after[3] == rules[2]
    assert after[:2] == rules[:2] and after[4:] == rules[4:], "no other rule changes its place"
    assert frames(panel) == [f"{rank_label(3)} · (no note)", f"{rank_label(4)} · any flinch"]
    assert trigger_workspace.message.startswith("rule moved")
    block_table = blocks(trigger_workspace)
    assert (block_table["b4"].position[1], block_table["b5"].position[1]) == (300.0, 200.0), (
        "the places were handed round"
    )
    assert panel.view.selected_frames() == ["frame:4"], "the frame that was dragged stays picked"
    assert panel.bar.note is not None and panel.bar.note.get_value() == "any flinch"
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert (
        doc(trigger_workspace).manifest == before
        and model.compile(doc(trigger_workspace).manifest) == rules
    )


def test_dragging_a_frame_up_takes_the_place_above(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    rules = model.compile(doc(trigger_workspace).manifest)
    drag_frame(qtbot, panel, "frame:2", "frame:1", below=False)
    after = model.compile(doc(trigger_workspace).manifest)
    assert after[0] == rules[1] and after[1] == rules[0] and after[2:] == rules[2:]


def test_a_drop_in_the_same_place_changes_nothing(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    before, here = doc(trigger_workspace).manifest, panel.view.frame_rects()["frame:3"]
    viewport, frame_point = panel.view.viewer.viewport(), frame_pos(panel, "frame:3")
    QTest.mousePress(viewport, LEFT, NONE, frame_point)
    for index in range(1, 5):
        QTest.mouseMove(viewport, frame_point + QPoint(0, 3 * index))
    QTest.mouseRelease(viewport, LEFT, NONE, frame_point + QPoint(0, 12))
    qtbot.wait(80)
    assert doc(trigger_workspace).manifest is before
    assert panel.view.frame_rects()["frame:3"] == here, "the frame went back"


def test_a_drop_that_cannot_change_the_rank_is_refused_and_says_why(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: setattr(
            port_manifest.behaviour.blocks["b5"], "position", (260.0, 200.0)
        )
    )  # level with b4
    trigger_workspace.refresh()
    panel.sync()
    pick(qtbot, panel, "on_flinch")
    before = doc(trigger_workspace).manifest
    drag_frame(qtbot, panel, "frame:4", "frame:3", below=False)
    assert (
        doc(trigger_workspace).manifest is before
        and "would not change the rule's rank" in trigger_workspace.message
    )


def test_a_drop_above_a_rule_that_plays_nothing_is_refused_and_says_why(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    def count(manifest: Any) -> None:
        blocks = manifest.behaviour.blocks
        blocks["b9"] = Block("on_flinch", (260.0, 600.0), next=["b10"], label="count")
        blocks["b10"] = Block("counter_add", (460.0, 600.0), {"counter": "hits"})

    doc(trigger_workspace).edit(count)
    trigger_workspace.refresh()
    panel.sync()
    pick(qtbot, panel, "on_flinch")
    assert frames(panel)[0] == f"{rank_label(1)} · count", "a rule that plays nothing is first"
    before = doc(trigger_workspace).manifest
    drag_frame(qtbot, panel, "frame:4", "frame:1", below=False)
    assert (
        doc(trigger_workspace).manifest is before
        and "rules that play nothing go first" in trigger_workspace.message
    )


def test_a_signals_new_rule_is_an_on_signal_block_of_that_name(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b9", Block("on_signal", (260.0, 600.0), {"name": "roar"}, play=["howl"])
        )
    )
    trigger_workspace.refresh()
    panel.sync()
    pick(qtbot, panel, "on_signal:roar")
    panel.add_rule.click()
    qtbot.wait(60)
    made = blocks(trigger_workspace)["b10"]
    assert (made.kind, made.params) == ("on_signal", {"name": "roar"})


def test_a_rule_with_no_move_cannot_be_dragged(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "on_flinch")
    panel.add_rule.click()
    qtbot.wait(60)
    before = doc(trigger_workspace).manifest
    drag_frame(qtbot, panel, "frame:new:b9:1", "frame:3", below=False)
    assert doc(trigger_workspace).manifest is before and trigger_workspace.message == UNPLACED


def test_a_reorder_moves_a_rules_own_blocks_with_it_and_no_move_node(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    pick(qtbot, panel, "during:charge")
    nodes = {
        index: node.position
        for index, node in doc(trigger_workspace).manifest.behaviour.moves.items()
    }
    drag_frame(qtbot, panel, "frame:1", "frame:2")
    block_table = blocks(trigger_workspace)
    assert (block_table["b1"].position, block_table["b2"].position, block_table["b3"].position) == (
        (260.0, 100.0),
        (460.0, 100.0),
        (260.0, 0.0),
    )
    assert {
        index: block.position
        for index, block in doc(trigger_workspace).manifest.behaviour.moves.items()
    } == nodes


def test_a_reference_plays_in_the_game_from_its_menu_and_the_bar(
    qtbot: Any,
    panel: BehaviourPanel,
    trigger_workspace: MonsterWorkspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played: list[str | None] = []
    monkeypatch.setattr(
        trigger_workspace,
        "play_move_in_game",
        lambda force=False: played.append(trigger_workspace.move),
    )
    monkeypatch.setattr(trigger_workspace, "play_move_blocker", lambda name=None: None)
    pick(qtbot, panel, "on_flinch")
    menu = right_click(qtbot, panel, "ref:b4:stamp")
    assert {action.text() for action in menu.actions()} == {
        "Insert before the play",
        "Delete the play",
        "Play in game",
    }
    entry(menu, "Play in game").trigger()
    qtbot.wait(40)
    assert played == ["stamp"]
    click(qtbot, panel, node_pos(panel, "ref:b5:flinch_head"))
    assert panel.bar.play is not None
    panel.bar.play.click()
    qtbot.wait(40)
    assert played == ["stamp", "flinch_head"]


def test_the_move_a_while_trigger_starts_from_plays_in_the_game_too(
    qtbot: Any,
    panel: BehaviourPanel,
    trigger_workspace: MonsterWorkspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played: list[str | None] = []
    monkeypatch.setattr(
        trigger_workspace,
        "play_move_in_game",
        lambda force=False: played.append(trigger_workspace.move),
    )
    monkeypatch.setattr(trigger_workspace, "play_move_blocker", lambda name=None: None)
    pick(qtbot, panel, "during:charge")
    assert "Play in game" in [
        action.text() for action in right_click(qtbot, panel, behaviour.move_id("charge")).actions()
    ]
    click(qtbot, panel, node_pos(panel, behaviour.move_id("charge")))
    assert panel.bar.play is not None and panel.bar.plays is None
    panel.bar.play.click()
    qtbot.wait(40)
    assert played == ["charge"]


def test_play_is_off_with_the_reason_when_the_move_cannot_play(
    qtbot: Any,
    panel: BehaviourPanel,
    trigger_workspace: MonsterWorkspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    why = ["no game running"]
    monkeypatch.setattr(trigger_workspace, "play_move_blocker", lambda name=None: why[0] or None)
    pick(qtbot, panel, "on_flinch")
    click(qtbot, panel, node_pos(panel, "ref:b4:stamp"))
    assert panel.bar.play is not None and not panel.bar.play.isEnabled()
    assert panel.bar.play.toolTip() == "Play in game: no game running"
    act = entry(right_click(qtbot, panel, "ref:b4:stamp"), "Play in game")
    assert not act.isEnabled() and act.toolTip() == "Play in game: no game running"
    why[0] = ""
    panel.hide()
    panel.show()
    qtbot.wait(40)
    assert panel.bar.play is not None and panel.bar.play.isEnabled()
    assert "Plays stamp in the running game" in panel.bar.play.toolTip()
    assert entry(right_click(qtbot, panel, "ref:b4:stamp"), "Play in game").isEnabled()


def test_a_move_that_rides_the_base_monster_is_off_whatever_the_game_does(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: port_manifest.moves.__setitem__(
            "charge", Move(main=1, sub=4, clip="walk")
        )
    )
    trigger_workspace.refresh()
    panel.sync()
    click(qtbot, panel, node_pos(panel, "start:b1:charge"))
    assert panel.bar.play is not None and not panel.bar.play.isEnabled()
    assert "charge rides the base monster's" in panel.bar.play.toolTip()
    assert (trigger_workspace.play_move_blocker("charge") or "").startswith(
        "charge rides the base monster's"
    )
    assert trigger_workspace.play_move_blocker("nope") == "pick a move first"


# ---- All, in order --------------------------------------------------------------------------- #


def test_all_opens_in_order_and_the_toggle_is_there_only_for_all(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    assert trigger_workspace.all_view == ORDER and not panel.mode.isHidden()
    assert panel.mode.toolTip() and all(button.toolTip() for button in panel.mode.buttons.values())
    assert panel.mode.value == ORDER and panel.spread.isHidden() and panel.add_rule.isHidden()
    pick(qtbot, panel, "on_flinch")
    assert panel.mode.isHidden()
    pick(qtbot, panel, ALL)
    assert not panel.mode.isHidden() and panel.hint.text() == ORDER_HINT


def test_in_order_draws_every_rule_in_rank_order_and_names_its_trigger(
    panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    assert frames(panel) == [
        f"{rank_label(1)} \u00b7 while charge \u00b7 first",
        f"{rank_label(2)} \u00b7 while charge \u00b7 (no note)",
        f"{rank_label(3)} \u00b7 Flinch \u00b7 any flinch",
        f"{rank_label(4)} \u00b7 Flinch \u00b7 (no note)",
        f"{rank_label(5)} \u00b7 Notice \u00b7 at once",
        f"{rank_label(6)} \u00b7 Part break \u00b7 (no note)",
    ]
    assert panel.title.text() == "All rules \u2014 6 in the order they are checked"


def test_in_order_puts_a_rule_that_plays_nothing_first_without_a_reference(
    panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    def count(manifest: Any) -> None:
        blocks = manifest.behaviour.blocks
        blocks["b9"] = Block("on_tail_cut", (260.0, 600.0), next=["b10"], label="count the cuts")
        blocks["b10"] = Block("counter_add", (460.0, 600.0), {"counter": "cuts"})

    doc(trigger_workspace).edit(count)
    trigger_workspace.refresh()
    panel.sync()
    assert frames(panel)[0] == f"{rank_label(1)} \u00b7 Tail cut \u00b7 count the cuts"
    assert f"{rank_label(2)} \u00b7 while charge \u00b7 first" in frames(panel)
    assert {"b9", "b10"} <= shown(panel)
    assert {(wire.src, wire.dst) for wire in panel.view._links if wire.src == "b10"} == set()


def test_a_while_rule_starts_from_a_dashed_reference_with_the_count(
    panel: BehaviourPanel,
) -> None:
    start = panel.view._shown["start:b1:charge"].view
    assert (start.name, start.badge, start.ref) == ("while charge plays", "\u00d72", True)
    assert "start:b3:charge" in shown(panel)
    wires = {(wire.src, wire.src_port, wire.dst) for wire in panel.view._links}
    assert ("start:b1:charge", "while playing", "b1") in wires
    assert behaviour.move_id("charge") not in shown(panel), (
        "the real move is not drawn once for every row"
    )
    assert node_position(panel, "start:b1:charge")[0] < node_position(panel, "b1")[0]


def test_in_order_has_no_free_position_to_write(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    before = doc(trigger_workspace).manifest
    for key in (ALL, "on_flinch", ALL):
        pick(qtbot, panel, key)
    to_canvas(qtbot, panel)
    to_order(qtbot, panel)
    assert doc(trigger_workspace).manifest is before


def test_the_choice_belongs_to_the_document_and_outlives_a_panel(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    to_canvas(qtbot, panel)
    assert (
        trigger_workspace.all_view == CANVAS
        and "b8" in shown(panel)
        and behaviour.move_id("charge") in shown(panel)
    )
    again = make(qtbot, trigger_workspace)
    assert again.mode.value == CANVAS and shown(again) == shown(panel)
    to_order(qtbot, panel)
    assert trigger_workspace.all_view == ORDER and behaviour.move_id("charge") not in shown(panel)


def test_a_finding_on_a_block_in_a_rule_keeps_the_rows(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    trigger_workspace.reveal(("block", "b8"), "behaviour")
    panel.sync()
    assert trigger_workspace.all_view == ORDER and panel.view.selected() == ["b8"]


def test_editing_in_order_is_as_in_a_trigger(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    rules = model.compile(doc(trigger_workspace).manifest)
    entry(right_click(qtbot, panel, "b4"), "Insert after", "Modifiers", "At most").trigger()
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b4"].next == ["b9"] and blocks(trigger_workspace)[
        "b9"
    ].play == ["stamp"]
    assert trigger_workspace.all_view == ORDER and "b9" in shown(panel)
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert model.compile(doc(trigger_workspace).manifest) == rules
    click(qtbot, panel, node_pos(panel, "b4"))
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    assert "b4" not in blocks(trigger_workspace) and "b4" not in shown(panel)
    doc(trigger_workspace).undo()
    trigger_workspace.refresh()
    panel.sync()
    assert model.compile(doc(trigger_workspace).manifest) == rules
    click(qtbot, panel, node_pos(panel, "ref:b4:stamp"))
    assert panel.bar.plays is not None
    panel.bar.plays.ctl.setCurrentIndex(panel.bar.plays.ctl.findText("howl"))
    qtbot.wait(60)
    assert blocks(trigger_workspace)["b4"].play == ["howl"]
    click(qtbot, panel, frame_pos(panel, "frame:3"))
    assert panel.bar.note is not None and panel.bar.note.get_value() == "any flinch"


def test_wiring_and_dragging_are_refused_in_order_as_in_a_trigger(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    before, here = doc(trigger_workspace).manifest, node_position(panel, "b4")
    drag(panel, port_at(panel, "b4", "out"), port_at(panel, "b5", "in"))
    qtbot.wait(40)
    assert doc(trigger_workspace).manifest is before and trigger_workspace.message == SCOPED
    item = panel.view._shown["b4"].view
    point = panel.view.viewer.mapFromScene(item.mapToScene(QPointF(item.width / 2, 8)))
    drag(panel, point, point + QPoint(40, 60))
    qtbot.wait(60)
    assert doc(trigger_workspace).manifest is before and node_position(panel, "b4") == here


def test_selecting_a_start_shows_its_move_and_deleting_it_does_nothing(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    before = doc(trigger_workspace).manifest
    click(qtbot, panel, node_pos(panel, "start:b1:charge"))
    assert panel.view.selected() == ["start:b1:charge"] and trigger_workspace.move == "charge"
    assert [widget.text() for widget in panel.bar.findChildren(type(panel.title))][0] == "charge"
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(60)
    assert doc(trigger_workspace).manifest is before


def test_a_drop_among_other_triggers_rules_moves_the_rule_only_among_its_own(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    rules = model.compile(doc(trigger_workspace).manifest)
    drag_frame(qtbot, panel, "frame:3", "frame:5")  # past the flinch rule below it and the notice
    after = model.compile(doc(trigger_workspace).manifest)
    assert after[2] == rules[3] and after[3] == rules[2], "swapped with its own trigger's rule"
    assert after[:2] == rules[:2] and after[4:] == rules[4:], "no other trigger's rule moved"
    assert (
        "only among its own trigger's rules" in trigger_workspace.message
        and trigger_workspace.message.startswith("rule moved")
    )


def test_a_drop_among_its_own_rules_says_nothing_of_triggers(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    drag_frame(qtbot, panel, "frame:3", "frame:4")
    assert (
        trigger_workspace.message.startswith("rule moved")
        and "only among" not in trigger_workspace.message
    )


# ---- what a reference says ------------------------------------------------------------------- #


def tip(panel: BehaviourPanel, node: str) -> str:
    return panel.view._shown[node].view.toolTip()


def test_a_reference_lists_the_rules_that_play_the_move_and_the_sequence(
    qtbot: Any, panel: BehaviourPanel, trigger_workspace: MonsterWorkspace
) -> None:
    doc(trigger_workspace).edit(
        lambda port_manifest: setattr(port_manifest.moves["stamp"], "after", "stamp_2")
    )
    doc(trigger_workspace).edit(
        lambda port_manifest: setattr(port_manifest.moves["stamp_2"], "after", "howl")
    )
    trigger_workspace.refresh()
    panel.sync()
    assert tip(panel, "ref:b2:stamp").splitlines() == [
        "stamp \u00b7 played by 3 rules",
        rule_line(1, "while charge"),
        rule_line(3, "Flinch"),
        rule_line(6, "Part break"),
        "then stamp_2 \u2192 howl",
    ]
    assert tip(panel, "ref:b3:stamp_2").splitlines() == [
        "stamp_2 \u00b7 played by 1 rule",
        rule_line(2, "while charge"),
        "then howl",
    ]


def test_a_move_no_rule_plays_and_a_ring_are_said_plainly() -> None:
    assert triggers.plays_tip("m", [], []) == "m \u00b7 no rule plays it"
    assert triggers.plays_tip("m", [(1, "Flinch")], ["a", "b", "m"]).splitlines()[-1] == (
        "then a \u2192 b \u2192 m"
    )


def test_a_long_list_is_cut() -> None:
    plays = [(index, "Flinch") for index in range(1, 12)]
    lines = triggers.plays_tip("m", plays, []).splitlines()
    assert len(lines) == 1 + triggers.MOST + 1 and lines[-1] == f"and {11 - triggers.MOST} more"


def test_the_start_of_a_while_rule_says_who_plays_the_move_it_starts_from(
    panel: BehaviourPanel,
) -> None:
    head, *rest = tip(panel, "start:b1:charge").splitlines()
    assert head == "This rule starts from charge's while-playing port"
    assert rest[0] == "charge \u00b7 no rule plays it"
