# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu_port.manifest import AttackWindow
from mhfu_studio.monster.panels.timeline import LANE_HEIGHT, STRIP_TIP, TimelinePanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit, theme
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

LEFT = Qt.MouseButton.LeftButton


def make(qtbot: Any, workspace: MonsterWorkspace) -> TimelinePanel:
    """Shown, and synced on every change as the window would."""
    studio = Studio([workspace])
    panel = TimelinePanel(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(900, 320)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    return panel


@pytest.fixture
def panel(qtbot: Any, workspace: MonsterWorkspace) -> TimelinePanel:
    workspace.play_slot(1)
    workspace.play_pause()
    return make(qtbot, workspace)


def test_empty(qtbot: Any, workspace: MonsterWorkspace) -> None:
    panel = make(qtbot, MonsterWorkspace())
    assert panel.empty.currentWidget() is panel.no_scene and kit.missing_tips(panel) == []
    assert workspace.viewport is not None
    workspace.viewport.play_clip(None)
    panel = make(qtbot, workspace)
    assert (
        panel.empty.currentWidget() is panel.no_clip and panel.pages.currentWidget() is panel.empty
    )


def test_loaded(panel: TimelinePanel) -> None:
    assert kit.missing_tips(panel) == []
    assert panel.pages.currentWidget() is not panel.empty
    assert panel.frame.text() == "frame 0.0 / 10" and panel.loop.isChecked()
    assert panel.hint.isVisible() and not panel.strip.markers
    assert "impact" in panel.impact_note.text() and not panel.speed.isVisibleTo(panel)
    panel.more.set_open(True)
    assert panel.speed.isVisibleTo(panel) and kit.missing_tips(panel) == []


def test_transport(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    assert workspace.viewport is not None
    playback = workspace.viewport.playback
    panel.play.click()
    assert playback.playing and panel.timer.isActive()
    panel.play.click()
    assert not playback.playing and not panel.timer.isActive()
    panel.fwd.click()
    assert (
        playback.phase == playback.speed
        and panel.frame.text() == f"frame {playback.speed:.1f} / 10"
    )
    panel.back.click()
    panel.rewind.click()
    assert playback.phase == 0.0
    panel.speed.setValue(1.5)
    assert playback.speed == 1.5
    panel.loop.click()
    assert not playback.loop
    panel.in_place.click()
    assert workspace.viewport.strip_root


def test_playback_ends_by_itself(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    assert workspace.viewport is not None
    playback = workspace.viewport.playback
    playback.loop = False
    panel.play.click()
    workspace.frame(1.0)
    panel._tick()
    assert not playback.playing and not panel.timer.isActive()
    assert panel.frame.text() == "frame 10.0 / 10"


def test_scrub(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    assert workspace.viewport is not None
    strip = panel.strip
    x = round(strip.x_of(6.0))
    QTest.mousePress(strip, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(x, 10))
    assert workspace.viewport.playback.phase == pytest.approx(6.0, abs=0.2)
    QTest.mouseMove(strip, QPoint(round(strip.x_of(3.0)), 10))
    QTest.mouseRelease(
        strip, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(round(strip.x_of(3.0)), 10)
    )
    assert workspace.viewport.frame == pytest.approx(3.0, abs=0.2)
    QTest.mousePress(strip, LEFT, Qt.KeyboardModifier.NoModifier, QPoint(strip.width() - 1, 10))
    assert workspace.viewport.playback.phase == 10.0, "a scrub stops at the clip's end"


def test_markers_and_the_past_end(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    workspace.select_pair(1, 4, "charge")
    panel.sync()
    strip = panel.strip
    assert strip.markers == workspace.markers and not panel.hint.isVisible()
    never = [marker for marker in strip.markers if marker.unreachable]
    assert [marker.frame for marker in never] == [40]
    assert strip.span > strip.end == 10.0, "the strip runs on past the clip"
    assert strip.x_of(10.0) < strip.x_of(40.0) <= strip.width()
    assert strip.marker_at(strip.x_of(40.0), 10) is never[0]
    assert strip.marker_at(strip.x_of(40.0), 40) is None, "the legend row is not a marker"
    assert "hit check" in STRIP_TIP
    strip.grab()  # paints


def test_set_impact(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    workspace.seek(4.0)
    panel.sync()
    assert panel.impact.text() == "Set impact = frame 4"
    panel.impact.click()
    assert workspace.manifest is not None
    assert workspace.manifest.clips["walk"].impact_frame == 4
    assert panel.impact_note.text() == "impact at 4"


def test_sync_shows_an_outside_change(panel: TimelinePanel, workspace: MonsterWorkspace) -> None:
    workspace.step(1)
    assert panel.frame.text() == "frame 0.0 / 10", "nothing re-reads without a change"
    panel.sync()
    assert panel.frame.text() != "frame 0.0 / 10"


def test_labels_read_in_a_light_theme(qtbot: Any, workspace: MonsterWorkspace) -> None:
    theme.apply(theme.theme("Moss", False))
    try:
        workspace.play_slot(1)
        workspace.play_pause()
        workspace.select_pair(1, 4)
        panel = make(qtbot, workspace)
        lane_strip = panel.strip
        first_marker = next(marker for marker in lane_strip.markers if not marker.unreachable)
        img = lane_strip.grab().toImage()
        under = img.pixelColor(
            round(lane_strip.x_of(first_marker.frame) + 2), 4
        )  # the label's chip
        strip = theme.color(theme.current().view)
        assert under.lightnessF() < strip.lightnessF() - 0.2
    finally:
        theme.apply(theme.theme("Ember", True))


def lane_drag(panel: TimelinePanel, lane: int, start: float, end: float) -> None:
    lanes = panel.lanes
    y = round((lane + 0.5) * LANE_HEIGHT)
    press_point, release_point = (
        QPoint(round(lanes.x_of(start)), y),
        QPoint(round(lanes.x_of(end)), y),
    )
    QTest.mousePress(lanes, LEFT, Qt.KeyboardModifier.NoModifier, press_point)
    QTest.mouseMove(lanes, (press_point + release_point) / 2)
    QTest.mouseMove(lanes, release_point)
    QTest.mouseRelease(lanes, LEFT, Qt.KeyboardModifier.NoModifier, release_point)


@pytest.fixture
def own(qtbot: Any, workspace: MonsterWorkspace) -> TimelinePanel:
    """The walk made an own move, paused at frame 0."""
    workspace.play_slot(1)
    workspace.new_move("stamp")
    workspace.viewport.playback.pause()  # type: ignore[union-attr]
    return make(qtbot, workspace)


def test_no_lanes_without_an_own_move(panel: TimelinePanel) -> None:
    assert not panel.lanes.isVisibleTo(panel) and not panel.attack_row.isVisibleTo(panel)


def test_lanes_for_an_own_move(own: TimelinePanel) -> None:
    assert own.lanes.isVisible() and own.attack_row.isVisible() and kit.missing_tips(own) == []
    assert own.lanes.height() == int(LANE_HEIGHT) + 2, "the lane to add on"


def test_two_windows_by_drag(own: TimelinePanel, workspace: MonsterWorkspace) -> None:
    own.attack_id.setValue(6)
    lane_drag(own, 0, 2.0, 5.0)
    own.sync()
    own.attack_id.setValue(7)
    assert workspace.own_move().attacks[0].id == 7, "the picked one's id"  # type: ignore[union-attr]
    workspace.picked_window = None
    own.sync()
    own.attack_id.setValue(6)
    lane_drag(own, 1, 9.0, 6.0)
    move = workspace.own_move()
    assert move is not None and move.attacks == [AttackWindow(7, 2, 5), AttackWindow(6, 6, 9)]
    assert own.lanes.height() == int(LANE_HEIGHT * 3) + 2
    lane_drag(own, 1, 9.0, 10.0)
    assert workspace.own_move().attacks[1] == AttackWindow(6, 6, 10)  # type: ignore[union-attr]
    workspace.set_move(length=3)
    own.lanes.grab()  # paints, the length too


def test_playhead_shows_what_is_out(own: TimelinePanel, workspace: MonsterWorkspace) -> None:
    own.attack_id.setValue(6)
    lane_drag(own, 0, 2.0, 5.0)
    workspace.seek(3.0)
    own.sync()
    assert own.attack_live.text() == "out: 6"
    workspace.seek(6.0)
    own.sync()
    assert own.attack_live.text() == "no attack out"
    assert "power 64, hit group 2" in own.attack_what.text()


def test_delete_key_removes(own: TimelinePanel, workspace: MonsterWorkspace) -> None:
    lane_drag(own, 0, 2.0, 5.0)
    assert workspace.picked_window == 0
    own.lanes.setFocus()
    QTest.keyClick(own.lanes, Qt.Key.Key_Delete)
    assert workspace.own_move().attacks == []  # type: ignore[union-attr]
