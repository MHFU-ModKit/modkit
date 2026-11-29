# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Behaviour tab over the synthetic port: what the canvas shows, and each gesture of it
through the real view."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu_port import behaviour as model
from mhfu_port.behaviour import KINDS, Block, Kind, MoveNode, Rule
from mhfu_port.manifest import Move
from mhfu_studio.monster import behaviour
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.panels.behaviour import ROLES, WARN, BehaviourPanel
from mhfu_studio.monster.panels.node_graph import DIM, FADED, GraphView, LinkSpec
from mhfu_studio.monster.panels.properties import PropertyBar
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Dock
from mhfu_studio.ui import kit, theme
from mhfu_studio.ui.testing import FakeWorkspace
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDockWidget, QToolButton

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
STAMP, FLINCH, STEP = (
    behaviour.move_id("stamp"),
    behaviour.move_id("flinch_head"),
    behaviour.move_id("stamp_2"),
)


def graph(manifest: Any) -> None:
    """b1 plays stamp while charge plays; b2 and b3 are spare; every move sits in its column."""
    for name in ("stamp", "stamp_2", "flinch_head"):
        manifest.moves[name] = Move(clip="walk")
    behaviour = manifest.behaviour
    behaviour.blocks["b1"] = Block("played_for", (260.0, 0.0), {"frames": 20}, play=["stamp"])
    behaviour.blocks["b2"] = Block("on_noticed", (260.0, 160.0))
    behaviour.blocks["b3"] = Block("distance", (260.0, 300.0), {"lo": 0.0})
    behaviour.moves["charge"] = MoveNode((0.0, 0.0), ["b1"])
    for index, name in enumerate(("stamp", "stamp_2", "flinch_head")):
        behaviour.moves[name] = MoveNode((780.0, 160.0 * index))


@pytest.fixture
def canvas_workspace(workspace: MonsterWorkspace) -> MonsterWorkspace:
    assert workspace.doc is not None
    workspace.doc.edit(graph)
    workspace.all_view = behaviour.CANVAS  # these tests are of the canvas as stored
    workspace.sync()
    return workspace


def make(qtbot: Any, workspace: MonsterWorkspace) -> BehaviourPanel:
    """Shown, and synced on every change as the window would."""
    studio = Studio([workspace])
    panel = BehaviourPanel(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(1000, 560)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    qtbot.wait(20)
    return panel


@pytest.fixture
def panel(qtbot: Any, canvas_workspace: MonsterWorkspace) -> BehaviourPanel:
    return make(qtbot, canvas_workspace)


def doc(workspace: MonsterWorkspace) -> PortDocument:
    assert workspace.doc is not None
    return workspace.doc


def pipes(view: GraphView) -> set[LinkSpec]:
    return set(view._pipes())


def drawn(panel: BehaviourPanel) -> tuple[set[str], set[LinkSpec]]:
    """What the canvas holds: node ids and wires."""
    return set(panel.view._shown), pipes(panel.view)


def stored(workspace: MonsterWorkspace) -> tuple[set[str], set[LinkSpec]]:
    manifest = doc(workspace).manifest
    return (
        {*manifest.behaviour.blocks, *map(behaviour.move_id, manifest.moves)},
        {LinkSpec(*wire) for wire in behaviour.wires(manifest)},
    )


def in_step(panel: BehaviourPanel, workspace: MonsterWorkspace) -> bool:
    return drawn(panel) == stored(workspace)


def view_point(view: GraphView, scene: QPointF) -> QPoint:
    return view.viewer.mapFromScene(scene)


def port_at(view: GraphView, node: str, port: str) -> QPoint:
    shown_node = view._shown[node]
    item = shown_node.outs[port] if port in shown_node.outs else shown_node.ins[port]
    return view_point(view, item.mapToScene(item.boundingRect().center()))


def title_at(view: GraphView, node: str) -> QPoint:
    item = view._shown[node].view
    return view_point(view, item.mapToScene(QPointF(item.boundingRect().width() / 2, 8)))


def drag(view: GraphView, start: QPoint, end: QPoint) -> None:
    viewport = view.viewer.viewport()
    QTest.mousePress(viewport, LEFT, NONE, start)
    for index in range(1, 6):
        QTest.mouseMove(viewport, start + (end - start) * (index / 5))
    QTest.mouseRelease(viewport, LEFT, NONE, end)


def wire(
    qtbot: Any, panel: BehaviourPanel, src: str, src_port: str, dst: str, dst_port: str
) -> None:
    drag(panel.view, port_at(panel.view, src, src_port), port_at(panel.view, dst, dst_port))
    qtbot.wait(30)


def select(qtbot: Any, panel: BehaviourPanel, node: str) -> PropertyBar:
    """The bar with `node` clicked, as the user would."""
    QTest.mouseClick(panel.view.viewer.viewport(), LEFT, NONE, title_at(panel.view, node))
    qtbot.wait(30)
    return panel.bar


def control(panel: BehaviourPanel, name: str) -> Any:
    """The widget of the bar's editor for param `name`, or for the note."""
    return (panel.bar.note if name == "note" else panel.bar.controls[name]).ctl  # type: ignore[union-attr]


def summary(panel: BehaviourPanel, node: str) -> str:
    return str(panel.view._shown[node].view.summary)


def rank(*places: int) -> str:
    """The badge of the paths at `places`."""
    return " ".join(f"#{index}" for index in places)


def badge(panel: BehaviourPanel, node: str) -> str:
    return str(panel.view._shown[node].view.badge)


# ---- what it shows --------------------------------------------------------------------------- #


def test_the_dock_is_registered_in_the_centre() -> None:
    [dock] = [
        dock_spec for dock_spec in MonsterWorkspace().docks() if dock_spec.label == "Behaviour"
    ]
    assert dock.area == "centre"


class Hosted(FakeWorkspace):
    """A fake workspace carrying the monster workspace's own Behaviour tab, and a strip that
    is never tabbed under it, as the Timeline is."""

    def __init__(self, own: MonsterWorkspace) -> None:
        super().__init__("monster")
        self.own = own

    def docks(self) -> tuple[Dock, ...]:
        [spec] = [dock for dock in self.own.docks() if dock.label == "Behaviour"]
        strip = Dock("Strip", "bottom", lambda _: kit.Panel(), "A panel never tabbed", alone=True)
        return (*super().docks(), spec, strip)


def test_the_window_opens_the_dock(
    make_window: Callable[..., Any], qtbot: Any, port_doc: PortDocument
) -> None:
    own = MonsterWorkspace()
    own.doc = port_doc
    host = Hosted(own)
    window = make_window(host)
    panel, strip = window.findChild(BehaviourPanel), window.findChild(QDockWidget, "monster/Strip")
    assert panel is not None and strip is not None and not panel.isVisible()
    assert [window.tabs.tabText(index) for index in range(window.tabs.count())] == [
        "3D view",
        "Behaviour",
    ]
    assert kit.missing_tips(panel) == [] and strip.isVisible()
    host.focus = "Behaviour"  # what the Moves dock's button asks for
    window.studio.changed()
    window.sync()
    qtbot.wait(20)
    assert panel.isVisible() and window.centre.currentWidget() is panel and not strip.isVisible()
    assert panel.height() > window.height() // 2


def open_hosted(
    make_window: Callable[..., Any], qtbot: Any, port_doc: PortDocument
) -> tuple[MonsterWorkspace, BehaviourPanel]:
    """The dock in a real `Window`, which syncs a turn after a change, over the `graph` port."""
    own = MonsterWorkspace()
    own.doc = port_doc
    port_doc.edit(graph)
    host = Hosted(own)
    window = make_window(host)
    host.focus = "Behaviour"
    window.studio.changed()
    window.sync()
    qtbot.wait(60)
    panel = window.findChild(BehaviourPanel)
    assert panel is not None and panel.isVisible()
    return own, panel


def applies(panel: BehaviourPanel, node: str, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every summary of `node` the view is told to draw, in order."""
    seen: list[str] = []
    real = panel.view._apply

    def apply(nodes: Any, *rest: Any) -> None:
        seen.extend(graph_node.summary for graph_node in nodes if graph_node.id == node)
        real(nodes, *rest)

    monkeypatch.setattr(panel.view, "_apply", apply)
    return seen


def sets(panel: BehaviourPanel, name: str, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every value the bar's editor for `name` is told to show, in order."""
    seen: list[Any] = []
    control = panel.bar.controls[name]
    real = control.set_value

    def put(value: object) -> None:
        seen.append(value)
        real(value)

    monkeypatch.setattr(control, "set_value", put)
    return seen


def test_an_accepted_edit_applies_once_in_the_window(
    make_window: Callable[..., Any],
    qtbot: Any,
    port_doc: PortDocument,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own, panel = open_hosted(make_window, qtbot, port_doc)
    own.all_view = behaviour.CANVAS
    panel.sync()
    select(qtbot, panel, "b1")
    seen, shown = applies(panel, "b1", monkeypatch), sets(panel, "frames", monkeypatch)
    control(panel, "frames").setValue(45)
    qtbot.wait(80)
    assert doc(own).manifest.behaviour.blocks["b1"].params == {"frames": 45}
    assert seen == ["45 frames or more"] and panel.bar.controls["frames"].get_value() == 45
    assert shown == [], "the bar already shows what the user typed"


def test_a_refused_edit_reverts_once_in_the_window(
    make_window: Callable[..., Any],
    qtbot: Any,
    port_doc: PortDocument,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blk = Block("host_state", (0.0, 0.0), {"mains": [0]})
    port_doc.edit(lambda port_manifest: port_manifest.behaviour.blocks.__setitem__("b4", blk))
    own, panel = open_hosted(make_window, qtbot, port_doc)
    own.all_view = behaviour.CANVAS
    panel.sync()
    panel.view.select(["b4"])  # it sits under a move: no click would find it
    panel.sync()
    before = doc(own).manifest
    seen, shown = applies(panel, "b4", monkeypatch), sets(panel, "mains", monkeypatch)
    control(panel, "mains").menu().actions()[0].trigger()  # unticks the only main state
    qtbot.wait(80)
    assert doc(own).manifest is before and "main states" in own.message
    assert seen == [] and shown == [[0]], "the canvas is left alone and the bar goes back once"


def test_a_block_made_in_the_window_is_selected(
    make_window: Callable[..., Any], qtbot: Any, port_doc: PortDocument
) -> None:
    own, panel = open_hosted(make_window, qtbot, port_doc)
    own.all_view = behaviour.CANVAS
    panel.sync()
    create(qtbot, panel, KINDS["on_noticed"].title, QPoint(300, 120))
    assert "b4" in doc(own).manifest.behaviour.blocks and panel.view.selected() == ["b4"]


def test_empty(qtbot: Any) -> None:
    panel = make(qtbot, MonsterWorkspace())
    assert panel.pages.currentWidget() is panel.no_scene


def test_every_block_and_move_is_a_node(
    panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    assert in_step(panel, canvas_workspace) and len(panel.view._shown) == 3 + 4
    assert panel.title.text() == f"3 blocks · 1 of {model.SEAM_RULES} paths · 2 loose"
    shown_nodes = panel.view._shown
    assert (shown_nodes["b1"].view.name, shown_nodes[STAMP].view.name) == (
        KINDS["played_for"].title,
        "stamp",
    )
    assert list(shown_nodes["b1"].ins) == ["in"] and list(shown_nodes["b1"].outs) == ["out"]
    assert list(shown_nodes[STAMP].ins) == ["play"] and list(shown_nodes[STAMP].outs) == [
        "while playing",
        "then",
    ]
    assert "plays walk" in shown_nodes[behaviour.move_id("charge")].view.toolTip()
    assert shown_nodes["b1"].view.toolTip() == KINDS["played_for"].tip
    assert kit.missing_tips(panel) == []


def test_a_block_without_a_path_is_dimmed_and_a_path_has_its_place(panel: BehaviourPanel) -> None:
    shown_nodes = panel.view._shown
    assert [badge(panel, name) for name in ("b1", "b2", "b3")] == [rank(1), "", ""]
    assert shown_nodes["b1"].view.opacity() == 1.0 and shown_nodes["b2"].view.opacity() < 1.0


def test_a_refused_path_carries_the_reason(
    panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    def bad(manifest: Any) -> None:
        manifest.behaviour.blocks["b2"].next = ["b4"]
        manifest.behaviour.blocks["b4"] = Block(
            "cooldown", (400.0, 160.0), {"frames": 5}, next=["b5"]
        )
        manifest.behaviour.blocks["b5"] = Block(
            "cooldown", (600.0, 160.0), {"frames": 9}, play=["stamp_2"]
        )

    doc(canvas_workspace).edit(bad)
    canvas_workspace.sync()
    panel.sync()
    assert badge(panel, "b5") == f"{rank(2)} {WARN}" and badge(panel, "b2") == WARN
    tip = panel.view._shown["b4"].view.toolTip()
    assert tip.startswith(KINDS["cooldown"].tip) and "two 'Then wait' blocks" in tip
    assert WARN not in badge(panel, "b1")


def test_the_zinogre_opens(
    qtbot: Any, canvas_workspace: MonsterWorkspace, zinogre_toml: Path, synthetic_pac: bytes
) -> None:
    from mhfu_studio.monster.core.scene import Scene

    zin = PortDocument.open(zinogre_toml)
    canvas_workspace.load(
        Scene.from_bytes(synthetic_pac, "z", path=zinogre_toml.with_suffix(".bin")), zin
    )
    canvas_workspace.all_view = behaviour.CANVAS  # a loaded document starts in order
    panel = make(qtbot, canvas_workspace)
    manifest = zin.manifest
    assert len(manifest.behaviour.blocks) == 17 and len(panel.view._shown) == 17 + len(
        manifest.moves
    )
    plays = sorted(
        badge(panel, block_id) for block_id in manifest.behaviour.blocks if badge(panel, block_id)
    )
    assert plays == sorted(f"#{index}" for index in range(1, 11))
    for place, path in enumerate(
        behaviour.read(manifest).paths, 1
    ):  # a path that plays nothing has its place too
        assert badge(panel, path.blocks[-1]) == rank(place)
    assert [badge(panel, index) for index in ("b15", "b17")] == [rank(index) for index in (1, 2)]
    assert badge(panel, "b4") == rank(3) and badge(panel, "b6") == rank(4)
    assert badge(panel, "b36") == rank(10) and panel.rage.isChecked()
    assert options(panel, "b15", "flag") == ["in_combat"]
    assert all(
        panel.view._shown[block_id].view.opacity() == 1.0 for block_id in manifest.behaviour.blocks
    )
    assert in_step(panel, canvas_workspace)
    wrote = {
        block_id: panel.view._shown[block_id].view.xy_pos for block_id in manifest.behaviour.blocks
    }
    assert wrote["b12"] == [float(model.LEFT), 4.0 * model.ROW]
    assert summary(panel, "b18") == "head" and summary(panel, "b2") == "250 \u2013 1000"
    select(qtbot, panel, "b18")
    assert panel.bar.note is not None and panel.bar.note.get_value().startswith("horns break")
    assert panel.bar.controls["part"].get_value() == 0
    select(qtbot, panel, "b2")
    assert panel.bar.controls["hi"].get_value() == 1000.0


def test_a_new_name_leaves_the_other_node_sizes_on_the_zinogre(
    qtbot: Any, canvas_workspace: MonsterWorkspace, zinogre_toml: Path, synthetic_pac: bytes
) -> None:
    from mhfu_studio.monster.core.scene import Scene

    zin = PortDocument.open(zinogre_toml)
    canvas_workspace.load(
        Scene.from_bytes(synthetic_pac, "z", path=zinogre_toml.with_suffix(".bin")), zin
    )
    panel = make(qtbot, canvas_workspace)
    sizes = {
        block_id: (shown_node.view.width, shown_node.view.height)
        for block_id, shown_node in panel.view._shown.items()
    }
    flag = next(
        block_id
        for block_id, block in zin.manifest.behaviour.blocks.items()
        if "flag" in block.params
    )
    type_name(qtbot, panel, flag, "flag", "brand_new")
    assert zin.manifest.behaviour.blocks[flag].params["flag"] == "brand_new"
    now = {
        block_id: (shown_node.view.width, shown_node.view.height)
        for block_id, shown_node in panel.view._shown.items()
    }
    assert {index: value for index, value in now.items() if index != flag} == {
        index: value for index, value in sizes.items() if index != flag
    }
    assert summary(panel, flag).startswith("brand_new")


def test_spread_out_is_one_step(panel: BehaviourPanel, canvas_workspace: MonsterWorkspace) -> None:
    before = doc(canvas_workspace).manifest
    panel.spread.click()
    assert doc(canvas_workspace).manifest.behaviour.blocks["b2"].position == (
        390.0,
        272.0,
    ) and in_step(panel, canvas_workspace)
    assert panel.view._shown["b2"].view.xy_pos == [390.0, 272.0]
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == before


def test_no_two_nodes_of_the_zinogre_overlap(
    qtbot: Any, canvas_workspace: MonsterWorkspace, zinogre_toml: Path, synthetic_pac: bytes
) -> None:
    from mhfu_studio.monster.core.scene import Scene

    zin = PortDocument.open(zinogre_toml)
    canvas_workspace.load(
        Scene.from_bytes(synthetic_pac, "z", path=zinogre_toml.with_suffix(".bin")), zin
    )
    panel = make(qtbot, canvas_workspace)
    rects = {
        block_id: QRectF(*node.view.xy_pos, node.view.width, node.view.height)
        for block_id, node in panel.view._shown.items()
    }
    clash = [
        (first, second)
        for first, second in itertools.combinations(rects, 2)
        if rects[first].intersects(rects[second])
    ]
    assert clash == []


def test_part_and_main_options(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b4", Block("on_flinch", (0.0, 0.0))
        )
    )
    panel.sync()
    select(qtbot, panel, "b4")
    ctl = control(panel, "part")
    labels = [ctl.itemText(index) for index in range(ctl.count())]
    assert (
        labels[:3] == ["any", "head", "part 0"] and panel.bar.controls["part"].get_value() is None
    )
    assert len(labels) == len(model.PARTS) + 1 and "part 1" not in labels
    assert summary(panel, "b4") == "any part"


# ---- gestures -------------------------------------------------------------------------------- #


def test_the_palette_offers_every_kind(panel: BehaviourPanel) -> None:
    menu = panel.view.viewer.context_menus()["graph"]
    offered = {action.text() for sub in menu.actions() for action in sub.menu().actions()}
    assert offered == {kind.title for kind in KINDS.values()}
    titles = [action.text() for action in menu.actions()]
    assert titles[:4] == ["Events", "State", "Conditions", "Modifiers"]
    assert titles[4:] in ([], ["Effects"])


def create(qtbot: Any, panel: BehaviourPanel, title: str, where: QPoint) -> None:
    viewport = panel.view.viewer.viewport()
    QTest.mouseMove(viewport, where)
    QTest.mousePress(viewport, Qt.MouseButton.RightButton, NONE, where)
    QTest.mouseRelease(viewport, Qt.MouseButton.RightButton, NONE, where)
    menu = panel.view.viewer.context_menus()["graph"]
    [act] = [
        action
        for sub in menu.actions()
        for action in sub.menu().actions()
        if action.text() == title
    ]
    act.trigger()
    qtbot.wait(30)


def test_the_users_example_through_the_canvas(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    """On part break (head) -> play flinch_head."""
    before = doc(canvas_workspace).manifest
    create(qtbot, panel, KINDS["on_part_broken"].title, QPoint(300, 480))
    assert "b4" in doc(canvas_workspace).manifest.behaviour.blocks and panel.view.selected() == [
        "b4"
    ]
    combo = control(panel, "part")  # the new block is selected, so the bar holds its editors
    combo.setCurrentIndex(combo.findText("head"))
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b4"].params == {"part": 1}
    wire(qtbot, panel, "b4", "out", FLINCH, "play")
    manifest = doc(canvas_workspace).manifest
    assert manifest.behaviour.blocks["b4"].play == ["flinch_head"]
    assert Rule("flinch_head", event="part_broken", part=1) in model.compile(manifest)
    assert badge(panel, "b4") == rank(2) and in_step(panel, canvas_workspace)
    for _ in range(3):  # the wire, the part, the block
        doc(canvas_workspace).undo()
        canvas_workspace.refresh()
        panel.sync()
        assert in_step(panel, canvas_workspace)
    assert doc(canvas_workspace).manifest == before
    for _ in range(3):
        doc(canvas_workspace).redo()
        canvas_workspace.refresh()
        panel.sync()
        assert in_step(panel, canvas_workspace)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b4"].play == ["flinch_head"]


def test_a_refused_link_goes_back(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    wire(qtbot, panel, STAMP, "then", "b3", "in")  # a move's then hands to a move
    assert doc(canvas_workspace).manifest is before and "cannot feed" in canvas_workspace.message
    assert in_step(panel, canvas_workspace)
    wire(qtbot, panel, "b3", "out", "b3", "in")
    assert doc(canvas_workspace).manifest is before and in_step(panel, canvas_workspace)


def test_a_link_between_blocks_and_into_a_move(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    wire(qtbot, panel, "b2", "out", "b3", "in")
    wire(qtbot, panel, "b3", "out", STEP, "play")
    wire(qtbot, panel, STAMP, "while playing", "b2", "in")
    behaviour = doc(canvas_workspace).manifest.behaviour
    assert behaviour.blocks["b2"].next == ["b3"] and behaviour.blocks["b3"].play == ["stamp_2"]
    assert behaviour.moves["stamp"].during == ["b2"] and in_step(panel, canvas_workspace)
    assert badge(panel, "b3") == rank(2)  # b2 sits lower than b1: the path ranks after it
    doc(canvas_workspace).undo()
    doc(canvas_workspace).undo()
    doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert (
        in_step(panel, canvas_workspace)
        and doc(canvas_workspace).manifest.behaviour.blocks["b2"].next == []
    )


def test_then_hands_over_and_replaces(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    wire(qtbot, panel, STAMP, "then", STEP, "play")
    assert doc(canvas_workspace).manifest.moves["stamp"].after == "stamp_2" and in_step(
        panel, canvas_workspace
    )
    wire(qtbot, panel, STAMP, "then", FLINCH, "play")
    assert doc(canvas_workspace).manifest.moves["stamp"].after == "flinch_head" and in_step(
        panel, canvas_workspace
    )
    assert [
        pipe for pipe in pipes(panel.view) if pipe.src == STAMP and pipe.src_port == "then"
    ] == [LinkSpec(STAMP, "then", FLINCH, "play")]


def pick_up(panel: BehaviourPanel, wire: LinkSpec) -> QPoint:
    """A point on wire `wire` a quarter of its way from its input end (its path starts there): the
    end nearer the click is the one picked up."""
    return view_point(panel.view, panel.view._pipes()[wire].path().pointAtPercent(0.25))


def test_a_reroute_is_one_undo_step(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    drag(
        panel.view,
        pick_up(panel, LinkSpec("b1", "out", STAMP, "play")),
        port_at(panel.view, STEP, "play"),
    )
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b1"].play == ["stamp_2"], (
        "unlinked, then linked"
    )
    assert in_step(panel, canvas_workspace)
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == before, "both in one step"
    canvas_workspace.refresh()
    panel.sync()
    assert in_step(panel, canvas_workspace)


def test_a_refused_reroute_puts_the_wire_back(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    during = LinkSpec(behaviour.move_id("charge"), "while playing", "b1", "in")
    drag(panel.view, pick_up(panel, during), port_at(panel.view, STEP, "play"))
    qtbot.wait(30)
    assert (
        doc(canvas_workspace).manifest is before
        and "cannot feed" in canvas_workspace.message
        and in_step(panel, canvas_workspace)
    )


def test_delete_takes_a_block_and_its_links(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    wire(qtbot, panel, "b2", "out", "b3", "in")
    wire(qtbot, panel, "b3", "out", FLINCH, "play")
    full = doc(canvas_workspace).manifest
    panel.view.select(["b3"])
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(30)
    behaviour = doc(canvas_workspace).manifest.behaviour
    assert "b3" not in behaviour.blocks and behaviour.blocks["b2"].next == []
    assert in_step(panel, canvas_workspace)
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == full


def test_a_move_node_is_not_deleted(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    panel.view.select([STAMP])
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(30)
    assert (
        doc(canvas_workspace).manifest is before
        and "Moves dock" in canvas_workspace.message
        and in_step(panel, canvas_workspace)
    )


def test_cutting_a_wire_unlinks_it(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    wire(qtbot, panel, STAMP, "then", STEP, "play")
    pipe = panel.view._pipes()[LinkSpec(STAMP, "then", STEP, "play")]
    pipe.setSelected(True)
    QTest.keyClick(panel.view, Qt.Key.Key_Delete)
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.moves["stamp"].after is None and in_step(
        panel, canvas_workspace
    )


def test_params_and_notes(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    select(qtbot, panel, "b1")
    control(panel, "frames").setValue(45)
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b1"].params == {"frames": 45}
    assert summary(panel, "b1") == "45 frames or more"
    select(qtbot, panel, "b3")
    far = control(panel, "hi")
    far.setValue(900)
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b3"].params == {"lo": 0.0, "hi": 900.0}
    assert summary(panel, "b3") == "0 \u2013 900"
    far.setValue(far.minimum())  # "none"
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b3"].params == {"lo": 0.0}
    assert summary(panel, "b3") == "any distance"
    select(qtbot, panel, "b1")
    note = control(panel, "note")
    note.setText("the first")
    note.editingFinished.emit()
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b1"].label == "the first"
    assert "Note: the first" in panel.view._shown["b1"].view.toolTip()
    for _ in range(4):
        doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert doc(canvas_workspace).manifest == before and in_step(panel, canvas_workspace)
    assert panel.bar.controls["frames"].get_value() == 20
    assert panel.bar.note is not None and panel.bar.note.get_value() == ""


def test_each_bar_edit_is_one_undo_step(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    select(qtbot, panel, "b1")
    for value in (30, 40):
        control(panel, "frames").setValue(value)
        qtbot.wait(30)
    blocks = doc(canvas_workspace).manifest.behaviour.blocks
    assert blocks["b1"].params == {"frames": 40}
    doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert blocks["b1"] is not doc(canvas_workspace).manifest.behaviour.blocks["b1"]
    assert doc(canvas_workspace).manifest.behaviour.blocks["b1"].params == {"frames": 30}
    assert (
        panel.bar.controls["frames"].get_value() == 30
        and summary(panel, "b1") == "30 frames or more"
    )


def test_a_refused_value_goes_back(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    mains = behaviour.Gesture(doc(canvas_workspace))
    mains.run(lambda edits: behaviour.add_block(edits, "host_state", (0, 0)))
    canvas_workspace.edit("", mains.commit)
    panel.sync()
    select(qtbot, panel, "b4")
    picks = control(panel, "mains").menu().actions()
    assert [action.isChecked() for action in picks][:2] == [True, False]
    picks[0].trigger()  # unticks the only main state
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b4"].params == {"mains": [0]}
    assert "main states" in canvas_workspace.message and panel.bar.controls[
        "mains"
    ].get_value() == (0,)


def test_the_bar_is_empty_for_no_block_and_for_several(qtbot: Any, panel: BehaviourPanel) -> None:
    assert panel.bar.controls == {} and panel.bar.note is None
    select(qtbot, panel, "b1")
    assert list(panel.bar.controls) == ["frames"] and panel.bar.note is not None
    panel.view.select(["b1", "b3"])
    panel.sync()
    assert panel.bar.controls == {} and panel.bar.note is None
    panel.view.select(["b1"])
    panel.sync()
    assert list(panel.bar.controls) == ["frames"]
    QTest.mouseClick(
        panel.view.viewer.viewport(), LEFT, NONE, view_point(panel.view, QPointF(-300, -300))
    )
    qtbot.wait(30)
    assert panel.bar.controls == {}


def test_a_move_shows_its_name_and_edits_its_note(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    bar = select(qtbot, panel, STAMP)
    assert bar.controls == {} and bar.note is not None
    assert [widget.text() for widget in bar.findChildren(type(panel.title))][:2] == [
        "stamp",
        "Note",
    ]
    note = control(panel, "note")
    note.setText("the stamp")
    note.editingFinished.emit()
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.moves["stamp"].label == "the stamp"
    assert "Note: the stamp" in panel.view._shown[STAMP].view.toolTip()
    doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert doc(canvas_workspace).manifest.moves["stamp"].label == "" and bar.note.get_value() == ""


def test_every_bar_editor_has_its_tip(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    every = behaviour.Gesture(doc(canvas_workspace))
    for kind in KINDS:
        every.run(lambda edits, kind=kind: behaviour.add_block(edits, kind, (0.0, 0.0)))
    canvas_workspace.edit("", every.commit)
    panel.sync()
    blocks = doc(canvas_workspace).manifest.behaviour.blocks
    for block_id, blk in blocks.items():
        panel.view.select([block_id])
        panel.sync()
        assert list(panel.bar.controls) == [param.name for param in KINDS[blk.kind].params]
        for param in KINDS[blk.kind].params:
            assert control(panel, param.name).toolTip() == param.tip, (blk.kind, param.name)
        assert panel.bar.note is not None and panel.bar.note.ctl.toolTip()
        assert kit.missing_tips(panel.bar) == [], blk.kind


def test_a_drag_moves_a_node_and_a_group_drag_is_one_step(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    title = title_at(panel.view, "b2")
    drag(panel.view, title, title + QPoint(40, 25))
    qtbot.wait(30)
    x, y = doc(canvas_workspace).manifest.behaviour.blocks["b2"].position
    assert x > 260.0 and y > 160.0
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == before
    canvas_workspace.refresh()
    panel.sync()
    panel.view.select(["b2", "b3"])
    title = title_at(panel.view, "b2")
    drag(panel.view, title, title + QPoint(30, 0))
    qtbot.wait(30)
    blocks = doc(canvas_workspace).manifest.behaviour.blocks
    assert blocks["b2"].position[0] > 260.0 and blocks["b3"].position[0] > 260.0
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == before, "two nodes moved, one step"


def test_the_first_drag_of_a_move_writes_its_node(
    qtbot: Any, canvas_workspace: MonsterWorkspace, panel: BehaviourPanel
) -> None:
    doc(canvas_workspace).edit(lambda port_manifest: port_manifest.behaviour.moves.pop("stamp_2"))
    canvas_workspace.sync()
    panel.sync()
    here = panel.view._shown[STEP].view.xy_pos
    assert here == list(behaviour.spots(doc(canvas_workspace).manifest)["stamp_2"])
    title = title_at(panel.view, STEP)
    drag(panel.view, title, title + QPoint(0, 60))
    qtbot.wait(30)
    node = doc(canvas_workspace).manifest.behaviour.moves["stamp_2"]
    assert node.position[1] > here[1] and node.during == []


# ---- following the rest of the studio -------------------------------------------------------- #


def test_picking_a_move_node_selects_the_move(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    title = title_at(panel.view, STAMP)
    QTest.mouseClick(panel.view.viewer.viewport(), LEFT, NONE, title)
    qtbot.wait(30)
    assert canvas_workspace.move == "stamp" and panel.view.selected() == [STAMP]
    QTest.mouseClick(panel.view.viewer.viewport(), LEFT, NONE, title_at(panel.view, "b2"))
    qtbot.wait(30)
    assert canvas_workspace.move == "stamp", "a block picks no move"


def test_a_move_selected_elsewhere_is_selected_here(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    panel.view.select(["b3"])
    canvas_workspace.select_move("flinch_head")
    panel.sync()
    assert panel.view.selected() == [FLINCH]


def test_a_finding_on_a_block_picks_and_frames_it(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    canvas_workspace.reveal(("block", "b3"), "behaviour")
    assert canvas_workspace.take_focus() == "Behaviour"
    canvas_workspace.reveal(("block", "b3"), "behaviour")
    panel.sync()
    assert panel.view.selected() == ["b3"]
    centre = panel.view.viewer.mapToScene(panel.view.viewer.viewport().rect().center())
    node = panel.view._shown["b3"].view
    assert (
        abs(centre.x() - node.scenePos().x()) < 400 and abs(centre.y() - node.scenePos().y()) < 150
    )
    canvas_workspace.reveal(("block", "b99"), "behaviour")
    assert canvas_workspace.take_block() is None


def test_the_canvas_takes_the_theme(qtbot: Any, panel: BehaviourPanel) -> None:
    scene = panel.view.viewer.scene()
    try:
        theme.apply(theme.theme("Moss", False))
        panel.sync()
        light = scene.background_color
        theme.apply(theme.theme("Ember", True))
        panel.sync()
        assert scene.background_color != light
        want = theme.color(theme.current().view)
        assert tuple(scene.background_color) == (want.red(), want.green(), want.blue())
    finally:
        theme.apply(theme.theme("Ember", True))


def test_renaming_a_move_keeps_the_graph(
    panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    canvas_workspace.select_move("stamp")
    canvas_workspace.rename_move("stomp")
    panel.sync()
    assert doc(canvas_workspace).manifest.behaviour.blocks["b1"].play == ["stomp"]
    assert in_step(panel, canvas_workspace) and badge(panel, "b1") == rank(1)


# ---- effects, names, sides and paths that play nothing -------------------------------------- #


def test_a_path_that_plays_nothing_ranks_first_wherever_it_sits(
    panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    def add(manifest: Any) -> None:
        blocks = manifest.behaviour.blocks
        blocks["b4"] = Block("on_enraged", (260.0, 500.0), next=["b5"])
        blocks["b5"] = Block("counter_add", (540.0, 500.0), {"counter": "hits"})

    doc(canvas_workspace).edit(add)
    canvas_workspace.sync()
    panel.sync()
    assert [badge(panel, name) for name in ("b1", "b2", "b3", "b5")] == [rank(2), "", "", rank(1)]
    assert panel.title.text() == f"5 blocks · 2 of {model.SEAM_RULES} paths · 2 loose"
    assert panel.view._shown["b5"].view.opacity() == 1.0
    assert "play nothing run before" in panel.hint.text()


@pytest.mark.parametrize(
    ("family", "dark"), [("Ember", True), ("Ember", False), ("Moss", True), ("Moss", False)]
)
def test_the_effect_role_has_a_colour_of_its_own(qtbot: Any, family: str, dark: bool) -> None:
    try:
        theme.apply(theme.theme(family, dark))
        seen = {role: theme.color(ink).getRgbF()[:3] for role, ink in ROLES.items()}
    finally:
        theme.apply(theme.theme("Ember", True))
    assert set(seen) == {"event", "state", "condition", "modifier", "effect", "move"}
    for role, rgb in seen.items():
        if role != "effect":
            gap = max(abs(drawn - right) for drawn, right in zip(rgb, seen["effect"], strict=True))
            assert gap > 0.2, role


def test_an_effect_block_wears_the_effect_colour(
    new_kinds: tuple[Kind, ...], panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b4", Block("t_count", (0.0, 400.0), {"counter": "hits"})
        )
    )
    try:
        for dark in (True, False):
            theme.apply(theme.theme("Ember", dark))
            panel.sync()
            edge = theme.color(Ink.EFFECT)
            have = panel.view._shown["b4"].view.border_color
            assert tuple(have[:3]) == (edge.red(), edge.green(), edge.blue())
    finally:
        theme.apply(theme.theme("Ember", True))


def bar_on(panel: BehaviourPanel, node: str) -> PropertyBar:
    """The bar showing `node`, selected from the code: it may sit off the screen."""
    panel.view.select([node])
    panel.sync()
    return panel.bar


def options(panel: BehaviourPanel, node: str, name: str) -> list[str]:
    ctl = bar_on(panel, node).controls[name].ctl
    return [ctl.itemText(index) for index in range(ctl.count())]


def type_name(qtbot: Any, panel: BehaviourPanel, node: str, name: str, text: str) -> None:
    ctl = bar_on(panel, node).controls[name].ctl
    ctl.setEditText(text)
    ctl.lineEdit().editingFinished.emit()
    qtbot.wait(30)


def test_counters_and_flags_through_the_canvas(
    qtbot: Any,
    new_kinds: tuple[Kind, ...],
    panel: BehaviourPanel,
    canvas_workspace: MonsterWorkspace,
) -> None:
    count, flag = new_kinds[0], new_kinds[1]
    create(qtbot, panel, count.title, QPoint(300, 480))
    assert doc(canvas_workspace).manifest.behaviour.blocks["b4"].params == {
        "counter": "counter1",
        "by": 1,
    }
    create(qtbot, panel, flag.title, QPoint(60, 480))
    assert doc(canvas_workspace).manifest.behaviour.blocks["b5"].params == {"flag": "flag1"}
    assert options(panel, "b4", "counter") == options(panel, "b5", "flag") == ["counter1", "flag1"]
    type_name(qtbot, panel, "b5", "flag", "armor_hits")
    assert doc(canvas_workspace).manifest.behaviour.blocks["b5"].params == {"flag": "armor_hits"}
    assert options(panel, "b4", "counter") == ["armor_hits", "counter1"]
    assert bar_on(panel, "b5").controls["flag"].get_value() == "armor_hits"
    assert in_step(panel, canvas_workspace)
    doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest.behaviour.blocks["b5"].params == {"flag": "flag1"}
    doc(canvas_workspace).redo()
    canvas_workspace.refresh()
    panel.sync()
    assert options(panel, "b5", "flag") == ["armor_hits", "counter1"]
    kept = doc(canvas_workspace).manifest
    type_name(qtbot, panel, "b5", "flag", "Bad Name")
    assert doc(canvas_workspace).manifest is kept
    assert bar_on(panel, "b5").controls["flag"].get_value() == "armor_hits"


def test_signals_and_sides_through_the_canvas(
    qtbot: Any,
    new_kinds: tuple[Kind, ...],
    panel: BehaviourPanel,
    canvas_workspace: MonsterWorkspace,
) -> None:
    signal, side = new_kinds[2], new_kinds[3]
    create(qtbot, panel, signal.title, QPoint(300, 480))
    create(qtbot, panel, side.title, QPoint(60, 480))
    blocks = doc(canvas_workspace).manifest.behaviour.blocks
    assert blocks["b4"].params == {"name": "signal1"} and blocks["b5"].params == {
        "sides": ["front"]
    }
    type_name(qtbot, panel, "b4", "name", "rage")
    assert doc(canvas_workspace).manifest.behaviour.blocks["b4"].params == {"name": "rage"}
    create(qtbot, panel, signal.title, QPoint(500, 480))
    assert doc(canvas_workspace).manifest.behaviour.blocks["b6"].params == {"name": "signal1"}
    assert options(panel, "b4", "name") == ["rage", "signal1"]
    sides = bar_on(panel, "b5").controls["sides"].ctl
    picks = sides.menu().actions()
    assert [action.text() for action in picks] == list(new_kinds[3].params[0].choices)
    assert sides.text() == "front"
    picks[3].trigger()
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b5"].params == {
        "sides": ["front", "behind"]
    }
    assert sides.text() == "front, behind" and in_step(panel, canvas_workspace)
    picks[0].trigger()
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest.behaviour.blocks["b5"].params == {"sides": ["behind"]}
    kept = doc(canvas_workspace).manifest
    picks[3].trigger()  # none left
    qtbot.wait(30)
    assert doc(canvas_workspace).manifest is kept and "side" in canvas_workspace.message
    assert bar_on(panel, "b5").controls["sides"].get_value() == ("behind",)


def put(qtbot: Any, panel: BehaviourPanel, node: str, name: str, value: Any) -> None:
    """Sets a node's parameter through its widget, as a hand would."""
    ctl = bar_on(panel, node).controls[name].ctl
    if isinstance(ctl, QToolButton):
        [act] = [action for action in ctl.menu().actions() if action.text() == value]
        act.trigger()
    elif isinstance(ctl, QComboBox) and ctl.isEditable():
        type_name(qtbot, panel, node, name, value)
        return
    elif isinstance(ctl, QComboBox):
        ctl.setCurrentIndex(ctl.findText(value))
    else:
        ctl.setValue(value)
    qtbot.wait(30)


#: (kind, param, what is put in the widget, what the manifest then holds)
EDITS = [
    ("counter_is", "counter", "hits_taken", "hits_taken"),
    ("counter_is", "test", "below", "below"),
    ("counter_is", "value", 7, 7),
    ("flag_is", "flag", "armor", "armor"),
    ("flag_is", "state", "clear", "clear"),
    ("counter_add", "by", -3, -3),
    ("counter_set", "to", 9, 9),
    ("flag_set", "state", "clear", "clear"),
    ("monster_hp", "lo", 10, 10),
    ("monster_hp", "hi", 50, 50),
    ("part_broken", "part", "head", 1),
    ("part_broken", "state", "not broken", "not broken"),
    ("rage", "state", "calm", "calm"),
    ("hunter_side", "sides", "left", ["front", "left"]),
    ("chance", "percent", 50, 50),
    ("on_signal", "name", "roar", "roar"),
]


def test_every_real_kind_draws_and_edits(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    ids: dict[str, str] = {}
    for node_id, kind in enumerate(KINDS):
        ids[kind] = model.new_id(doc(canvas_workspace).manifest.behaviour)
        behaviour.add_block(
            doc(canvas_workspace), kind, (300.0 + 20 * node_id, 900.0 + 60 * node_id)
        )
    canvas_workspace.sync()
    panel.sync()
    assert in_step(panel, canvas_workspace)
    blocks = doc(canvas_workspace).manifest.behaviour.blocks
    for kind, block_id in ids.items():
        held = model.params(blocks[block_id])
        for param in KINDS[kind].params:
            shown = bar_on(panel, block_id).controls[param.name].get_value()
            want = held.get(param.name)
            assert shown == (tuple(want) if isinstance(want, list) else want), (kind, param.name)
    drawn = doc(canvas_workspace).manifest
    for kind, name, put_, stored in EDITS:
        put(qtbot, panel, ids[kind], name, put_)
        assert doc(canvas_workspace).manifest.behaviour.blocks[ids[kind]].params[name] == stored, (
            kind,
            name,
        )
        assert in_step(panel, canvas_workspace)
    for _ in EDITS:
        doc(canvas_workspace).undo()
    assert doc(canvas_workspace).manifest == drawn


def test_natural_rage_starts_on(panel: BehaviourPanel) -> None:
    assert panel.rage.isChecked() and behaviour.natural_rage(panel.workspace.manifest)


def test_natural_rage_stays_out_of_the_header(panel: BehaviourPanel) -> None:
    """With Watch and Fire in it the header makes the window 1586 px wide: wider than a laptop."""
    assert panel.rage.parent() is not panel.fit.parent()


def test_natural_rage_is_one_undo_step(
    panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    before = doc(canvas_workspace).manifest
    panel.rage.click()
    assert (
        doc(canvas_workspace).manifest.behaviour.natural_rage is False
        and not panel.rage.isChecked()
    )
    assert "off" in canvas_workspace.message
    doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert doc(canvas_workspace).manifest == before and panel.rage.isChecked()
    panel.rage.click()
    panel.rage.click()
    assert doc(canvas_workspace).manifest.behaviour.natural_rage is True


# ---- focus ----------------------------------------------------------------------------------- #


def rules(manifest: Any) -> None:
    """stamp is played by b1 (while charge) and b4, then hands to stamp_2; b5 plays flinch_head."""
    manifest.moves["stamp"] = Move(clip="walk", after="stamp_2")
    manifest.behaviour.blocks["b4"] = Block("on_flinch", (260.0, 460.0), play=["stamp"])
    manifest.behaviour.blocks["b5"] = Block(
        "on_part_broken", (260.0, 600.0), {"part": 1}, play=["flinch_head"]
    )


def bright(panel: BehaviourPanel) -> set[str]:
    return {
        block_id
        for block_id, shown_node in panel.view._shown.items()
        if shown_node.view.opacity() == 1.0
    }


def wire_ops(panel: BehaviourPanel) -> dict[LinkSpec, float]:
    return {wire: pipe.opacity() for wire, pipe in panel.view._pipes().items()}


def test_a_selected_node_dims_what_is_not_on_its_rules(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(rules)
    canvas_workspace.refresh()
    panel.sync()
    assert bright(panel) == {"b1", "b4", "b5", STAMP, STEP, FLINCH, behaviour.move_id("charge")}
    select(qtbot, panel, "b4")
    assert bright(panel) == {"b4", STAMP, STEP}
    assert panel.view._shown["b1"].view.opacity() == DIM
    ops = wire_ops(panel)
    assert ops[LinkSpec("b4", "out", STAMP, "play")] == 1.0
    assert ops[LinkSpec(STAMP, "then", STEP, "play")] == 1.0
    assert ops[LinkSpec("b1", "out", STAMP, "play")] == FADED
    assert ops[LinkSpec(behaviour.move_id("charge"), "while playing", "b1", "in")] == FADED
    assert ops[LinkSpec("b5", "out", FLINCH, "play")] == FADED


def test_a_selected_move_lights_every_rule_that_plays_it(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(rules)
    canvas_workspace.refresh()
    panel.sync()
    select(qtbot, panel, STAMP)
    assert bright(panel) == {"b1", "b4", STAMP, STEP, behaviour.move_id("charge")}
    assert {wire for wire, opacity in wire_ops(panel).items() if opacity == FADED} == {
        LinkSpec("b5", "out", FLINCH, "play")
    }


def test_clearing_the_selection_undims(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(rules)
    canvas_workspace.refresh()
    panel.sync()
    before, kept = (bright(panel), wire_ops(panel)), doc(canvas_workspace).manifest
    select(qtbot, panel, "b4")
    assert bright(panel) != before[0]
    panel.view.viewer.scene().clearSelection()
    qtbot.wait(40)
    assert doc(canvas_workspace).manifest is kept, "a selection writes nothing"
    assert (bright(panel), wire_ops(panel)) == before and set(before[1].values()) == {1.0}


def test_a_node_on_no_rule_stays_bright_alone(qtbot: Any, panel: BehaviourPanel) -> None:
    select(qtbot, panel, "b2")
    assert bright(panel) == {"b2"}


def test_several_selected_nodes_light_the_rules_through_any_of_them(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(rules)
    canvas_workspace.refresh()
    panel.sync()
    select(qtbot, panel, "b4")
    QTest.mouseClick(
        panel.view.viewer.viewport(),
        LEFT,
        Qt.KeyboardModifier.ControlModifier,
        title_at(panel.view, "b5"),
    )
    qtbot.wait(40)
    assert bright(panel) == {"b4", "b5", STAMP, STEP, FLINCH}


def test_the_focus_follows_an_edit_and_an_undo(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    doc(canvas_workspace).edit(rules)
    canvas_workspace.refresh()
    panel.sync()
    select(qtbot, panel, "b4")
    doc(canvas_workspace).edit(
        lambda port_manifest: setattr(port_manifest.behaviour.blocks["b4"], "play", ["flinch_head"])
    )
    canvas_workspace.refresh()
    panel.sync()
    assert panel.view.selected() == ["b4"] and bright(panel) == {"b4", FLINCH}
    doc(canvas_workspace).undo()
    canvas_workspace.refresh()
    panel.sync()
    assert bright(panel) == {"b4", STAMP, STEP}


def test_the_rows_do_not_dim(
    qtbot: Any, panel: BehaviourPanel, canvas_workspace: MonsterWorkspace
) -> None:
    canvas_workspace.all_view = behaviour.ORDER
    panel.sync()
    first = next(block_id for block_id in panel.view._shown if block_id == "b1")
    QTest.mouseClick(panel.view.viewer.viewport(), LEFT, NONE, title_at(panel.view, first))
    qtbot.wait(40)
    assert panel.view.selected() == [first]
    assert all(shown_node.view.opacity() >= 0.8 for shown_node in panel.view._shown.values())
