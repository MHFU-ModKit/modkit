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
from mhfu_port.manifest import Manifest
from mhfu_studio.monster import rule_game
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


@pytest.fixture(autouse=True)
def _ui_setup(asked: list[Any], gl_back: None) -> None:
    """No question blocks; the GL context comes back after the test's windows close."""
