# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu_studio.monster.panels import handoffs
from mhfu_studio.monster.panels.handoffs import HandOffs
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

LEFT = Qt.MouseButton.LeftButton


def make(qtbot: Any, workspace: MonsterWorkspace) -> HandOffs:
    """Shown, and synced on every change as the window would."""
    studio = Studio([workspace])
    panel = HandOffs(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(900, 420)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    return panel


@pytest.fixture
def panel(qtbot: Any, workspace: MonsterWorkspace) -> HandOffs:
    return make(qtbot, workspace)


def handoff_point(panel: HandOffs, pair: tuple[int, int]) -> QPoint:
    return panel.canvas.mapFromScene(panel.canvas.nodes[pair].rect().center())


def empty_spot(panel: HandOffs) -> QPoint:
    """Canvas with no node under it, below the layout."""
    spot = panel.canvas.mapFromScene(panel.canvas.nodes_rect().bottomLeft())
    return QPoint(spot.x() + 4, spot.y() + 30)


def drag(widget: Any, start: QPoint, end: QPoint, button: Qt.MouseButton = LEFT) -> None:
    QTest.mousePress(widget, button, Qt.KeyboardModifier.NoModifier, start)
    for index in range(1, 6):
        QTest.mouseMove(widget, start + (end - start) * (index / 5))
    QTest.mouseRelease(widget, button, Qt.KeyboardModifier.NoModifier, end)


def wheel(widget: Any, pos: QPoint, notches: int) -> None:
    event = QWheelEvent(
        QPointF(pos),
        QPointF(widget.mapToGlobal(pos)),
        QPoint(0, 0),
        QPoint(0, 120 * notches),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_loaded(panel: HandOffs) -> None:
    assert kit.missing_tips(panel) == []
    assert panel.pages.currentWidget() is panel.canvas
    assert {(1, 4), (0, 3), (0, 1)} <= set(panel.canvas.nodes)
    assert "(1,4)" in panel.walk.text() or "brain picks" in panel.walk.text()


def test_click_picks_the_action(panel: HandOffs, workspace: MonsterWorkspace) -> None:
    viewport = panel.canvas.viewport()
    QTest.mouseClick(viewport, LEFT, Qt.KeyboardModifier.NoModifier, handoff_point(panel, (1, 4)))
    panel.sync()
    assert workspace.graph.picked == (1, 4) == panel.canvas.picked == workspace.pair
    assert workspace.move == "charge", "as a row does: the move bound on it"
    assert workspace.viewport is not None and workspace.viewport.clip is not None
    assert workspace.viewport.clip.slot == 1 and workspace.viewport.playback.phase == 0.0
    lines, hint = panel.canvas.info_lines()
    assert not hint and lines[0].startswith("(1,4)  charge")
    hot = [edge for edge in panel.canvas.edges if edge.hot]
    assert hot and all(edge.zValue() > 1 for edge in hot)
    QTest.mouseClick(viewport, LEFT, Qt.KeyboardModifier.NoModifier, empty_spot(panel))
    panel.sync()
    assert workspace.graph.picked is None and workspace.pair == (1, 4)
    QTest.mouseClick(viewport, LEFT, Qt.KeyboardModifier.NoModifier, handoff_point(panel, (0, 3)))
    panel.sync()
    assert panel.canvas.selected == (0, 3) and "(0,3)" in panel.walk.text()


def test_drag_moves_a_node(panel: HandOffs, workspace: MonsterWorkspace) -> None:
    node = workspace.graph.layout(workspace.intel, dict(workspace.manifest.moves), None).nodes[
        (1, 4)
    ]  # type: ignore[union-attr]
    x_before, y_before = node.x, node.y
    spot = handoff_point(panel, (1, 4))
    drag(panel.canvas.viewport(), spot, spot + QPoint(60, 30))
    zoom = panel.canvas.zoom()
    assert node.x == pytest.approx(x_before + 60 / zoom, abs=2 / zoom)
    assert node.y == pytest.approx(y_before + 30 / zoom, abs=2 / zoom)
    assert workspace.graph.picked is None, "a drag is not a click"
    rebuilt = HandOffs(workspace, Studio([workspace]))
    rebuilt.sync()
    assert rebuilt.canvas.nodes[(1, 4)].pos().x() == pytest.approx(node.x)


def test_drag_canvas_pans(panel: HandOffs) -> None:
    canvas = panel.canvas
    spot = empty_spot(panel)
    before = canvas.mapToScene(spot)
    drag(canvas.viewport(), spot, spot + QPoint(50, 0))
    assert canvas.mapToScene(spot).x() == pytest.approx(before.x() - 50 / canvas.zoom(), abs=2)
    before = canvas.mapToScene(spot)
    drag(canvas.viewport(), spot, spot + QPoint(0, 40), Qt.MouseButton.RightButton)
    assert canvas.mapToScene(spot).y() == pytest.approx(before.y() - 40 / canvas.zoom(), abs=2)


def test_wheel_zooms(panel: HandOffs) -> None:
    canvas = panel.canvas
    z = canvas.zoom()
    wheel(canvas.viewport(), handoff_point(panel, (1, 4)), 1)
    assert canvas.zoom() == pytest.approx(min(z * handoffs.STEP, handoffs.ZOOM[1]))
    wheel(canvas.viewport(), handoff_point(panel, (1, 4)), 40)
    assert canvas.zoom() == pytest.approx(handoffs.ZOOM[1])
    panel.fit.click()
    assert handoffs.FIT_ZOOM[0] <= canvas.zoom() <= handoffs.FIT_ZOOM[1]


def test_scope_switches(panel: HandOffs, workspace: MonsterWorkspace) -> None:
    panel.scope.buttons["attacks"].click()
    panel.sync()
    assert workspace.graph.scope == "attacks" and (3, 9) in panel.canvas.nodes
    panel.scope.buttons["selected"].click()
    panel.sync()
    assert panel.pages.currentWidget() is panel.note and "pick an action" in panel.note.hint.text()


def test_relayout_forgets_drags(panel: HandOffs, workspace: MonsterWorkspace) -> None:
    spot = handoff_point(panel, (1, 4))
    drag(panel.canvas.viewport(), spot, spot + QPoint(80, 0))
    moved = panel.canvas.nodes[(1, 4)].pos().x()
    panel.relayout.click()
    assert panel.canvas.nodes[(1, 4)].pos().x() < moved


def test_a_short_canvas_keeps_the_roots(panel: HandOffs, qtbot: Any) -> None:
    panel.pages.setFixedHeight(80)
    panel.resize(420, 200)
    qtbot.wait(10)
    panel.fit.click()
    canvas = panel.canvas
    assert canvas.zoom() == pytest.approx(handoffs.FIT_ZOOM[0])
    root = canvas.mapFromScene(canvas.nodes[(1, 4)].rect()).boundingRect()
    assert canvas.viewport().rect().contains(root.topLeft())
