# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every Qt test: no question blocks, and the GL context comes back (root conftest). Also the
game as the Behaviour tab's tests fake it."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, TypeVar

import pytest
from mhfu_live.brain import Brain
from mhfu_port import behaviour as model
from mhfu_port.behaviour import Block, MoveNode
from mhfu_port.manifest import Manifest, Move
from mhfu_studio.monster import rule_game
from mhfu_studio.monster.panels.behaviour import BehaviourPanel
from mhfu_studio.monster.panels.node_graph import GraphView
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from ..conftest import rule_slots

CFG = 0x1000


class FakeGame:
    """The game: it runs the rules of `m` as sent, fired `fired` times each; `calls` is where
    each read was told the brain was."""

    def __init__(self, manifest: Manifest) -> None:
        self.rules = model.compile(manifest)
        self.fired = [0] * len(self.rules)
        self.ticks = 100
        self.calls: list[int | None] = []
        #: a read to answer with instead of the brain, and whether the game runs other rules
        self.answer: Callable[[], rule_game.Read] | None = None
        self.other_build = False

    def __call__(
        self, attach: Callable[[], AbstractContextManager[Any]], config: int | None
    ) -> rule_game.Read:
        self.calls.append(config)
        if self.answer is not None:
            return self.answer()
        slots = rule_slots(self.rules, self.fired, 7 if self.other_build else 0)
        return rule_game.Read(CFG, Brain(CFG, self.ticks, slots))


LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


Panel = TypeVar("Panel", bound=kit.Panel)


def show_panel(
    qtbot: Any,
    workspace: MonsterWorkspace,
    cls: Callable[[MonsterWorkspace, Studio], Panel],
    size: tuple[int, int] | None = None,
    *,
    settle_ms: int = 0,
) -> Panel:
    """A `cls` panel synced on every change as the window would; shown at `size` when given."""
    studio = Studio([workspace])
    panel = cls(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    if size is not None:
        panel.resize(*size)
        panel.show()
        qtbot.waitExposed(panel)
    panel.sync()
    if settle_ms:
        qtbot.wait(settle_ms)
    return panel


def view_point(view: GraphView, scene: QPointF) -> QPoint:
    """Where scene point `scene` is in the view's viewport."""
    return view.viewer.mapFromScene(scene)


def port_at(view: GraphView, node: str, port: str) -> QPoint:
    """The centre of `node`'s port `port` in the viewport."""
    shown_node = view._shown[node]
    item = shown_node.outs[port] if port in shown_node.outs else shown_node.ins[port]
    return view_point(view, item.mapToScene(item.boundingRect().center()))


def title_at(view: GraphView, node: str) -> QPoint:
    """A point on `node`'s title bar in the viewport."""
    item = view._shown[node].view
    return view_point(view, item.mapToScene(QPointF(item.boundingRect().width() / 2, 8)))


def drag_widget(widget: QWidget, start: QPoint, end: QPoint, button: Qt.MouseButton = LEFT) -> None:
    """Press at `start`, move in five steps and release at `end`."""
    QTest.mousePress(widget, button, NONE, start)
    for index in range(1, 6):
        QTest.mouseMove(widget, start + (end - start) * (index / 5))
    QTest.mouseRelease(widget, button, NONE, end)


def drag(view: GraphView, start: QPoint, end: QPoint) -> None:
    """`drag_widget` on the view's viewport."""
    drag_widget(view.viewer.viewport(), start, end)


def rules_graph(manifest: Manifest) -> None:
    """Six rules: two while charge plays (ranks 1, 2), two flinches (3, 4), a notice (5) and a
    part break (6); stamp is played by three of them."""
    for name in ("stamp", "stamp_2", "flinch_head", "howl"):
        manifest.moves[name] = Move(clip="walk")
    graph = manifest.behaviour
    graph.blocks["b1"] = Block("played_for", (260.0, 0.0), {"frames": 20}, next=["b2"])
    graph.blocks["b2"] = Block("cooldown", (460.0, 0.0), {"frames": 30}, play=["stamp"])
    graph.blocks["b3"] = Block("played_for", (260.0, 100.0), {"frames": 90}, play=["stamp_2"])
    graph.blocks["b4"] = Block("on_flinch", (260.0, 200.0), play=["stamp"], label="any flinch")
    graph.blocks["b5"] = Block("on_flinch", (260.0, 300.0), {"part": 1}, play=["flinch_head"])
    graph.blocks["b6"] = Block("on_noticed", (260.0, 400.0), next=["b7"])
    graph.blocks["b7"] = Block("force", (460.0, 400.0), play=["howl"], label="at once")
    graph.blocks["b8"] = Block("on_part_broken", (260.0, 500.0), {"part": 1}, play=["stamp"])
    graph.moves["charge"] = MoveNode((0.0, 0.0), ["b1", "b3"])
    manifest.moves["charge"] = Move(clip="walk")
    for index, name in enumerate(("stamp", "stamp_2", "flinch_head", "howl")):
        graph.moves[name] = MoveNode((900.0, 160.0 * index))


@pytest.fixture
def graph_edit() -> Callable[[Manifest], None]:
    """The edit that draws the behaviour graph a test module is about; a module overrides it."""
    return rules_graph


@pytest.fixture
def graphed_workspace(
    workspace: MonsterWorkspace, graph_edit: Callable[[Manifest], None]
) -> MonsterWorkspace:
    """The synthetic port with `graph_edit` applied."""
    assert workspace.doc is not None
    workspace.doc.edit(graph_edit)
    workspace.sync()
    return workspace


@pytest.fixture
def running_workspace(graphed_workspace: MonsterWorkspace) -> MonsterWorkspace:
    """`graphed_workspace` with the game running."""
    graphed_workspace.game_running = lambda: True
    return graphed_workspace


@pytest.fixture
def game(running_workspace: MonsterWorkspace) -> FakeGame:
    fake_game = FakeGame(running_workspace.manifest)  # type: ignore[arg-type]
    running_workspace.read_brain = fake_game
    return fake_game


@pytest.fixture
def seconds(running_workspace: MonsterWorkspace) -> list[float]:
    """The watch's clock, a one-item list a test moves."""
    now = [100.0]
    running_workspace.watch.clock = lambda: now[0]
    return now


@pytest.fixture
def panel(
    qtbot: Any, running_workspace: MonsterWorkspace, game: FakeGame, seconds: list[float]
) -> BehaviourPanel:
    """The Behaviour panel on the running workspace, game and clock faked."""
    return show_panel(qtbot, running_workspace, BehaviourPanel, (1100, 640), settle_ms=20)


def scope(qtbot: Any, panel: BehaviourPanel, key: str) -> None:
    """A click on the outline's row for `key`."""
    out = panel.outline
    QTest.mouseClick(out.viewport(), LEFT, NONE, out.visualItemRect(out.item_of(key)).center())
    qtbot.wait(40)


def titles(panel: BehaviourPanel) -> list[str]:
    """The frame titles top to bottom."""
    nodes = [node for node in panel.view.viewer.all_nodes() if not hasattr(node, "text_item")]
    return [node.name for node in sorted(nodes, key=lambda node: node.xy_pos[1])]


def poll(
    qtbot: Any, panel: BehaviourPanel, seconds: list[float], until: Callable[[], bool]
) -> None:
    """Ticks the panel a second apart until `until`; the read comes back from a worker."""

    def step() -> bool:
        seconds[0] += 1.0
        panel._tick()
        return until()

    qtbot.waitUntil(step, timeout=3000)


def watch(qtbot: Any, panel: BehaviourPanel, seconds: list[float]) -> None:
    """Switches Watch on and polls until the game has been read."""
    QTest.mouseClick(panel.watch, LEFT, NONE)
    poll(qtbot, panel, seconds, lambda: panel.workspace.fires is not None)


@pytest.fixture(autouse=True)
def _ui_setup(asked: list[Any], gl_back: None) -> None:
    """No question blocks; the GL context comes back after the test's windows close."""
