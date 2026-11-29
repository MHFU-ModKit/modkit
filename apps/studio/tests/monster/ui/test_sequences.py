# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Sequences on screen: the Moves strip and picker, the Timeline's bar, playing a chain, the Clips
sort, over the synthetic port."""

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu_port import continuity
from mhfu_port.behaviour import Block
from mhfu_port.manifest import Clip
from mhfu_studio.monster.clip_browser import SourceClip
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.panels.clips import ClipsPanel
from mhfu_studio.monster.panels.moves import MovesPanel
from mhfu_studio.monster.panels.timeline import TimelinePanel
from mhfu_studio.monster.render.playback import pose_at
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from mhp_formats.anim import Channel, Keyframe, Track, quantize
from mhp_formats.anim import Clip as AnimClip
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest


def show(qtbot: Any, workspace: MonsterWorkspace, cls: Any, size: tuple[int, int]) -> Any:
    """A panel shown and synced on every change, as the window would."""
    studio = Studio([workspace])
    panel = cls(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(*size)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    return panel


@pytest.fixture
def sequence_workspace(workspace: MonsterWorkspace) -> MonsterWorkspace:
    """The synthetic port with clips walk (anim 1, 10 frames) and roar (anim 2, 6) and the own
    moves a (walk), a_2 (roar), a_3 (walk), a sequence; a_3 selected."""
    assert workspace.doc is not None
    workspace.doc.edit(
        lambda port_manifest: port_manifest.clips.__setitem__("roar", Clip(slot=2, frames=6))
    )
    workspace.sync()
    workspace.play_slot(1)
    workspace.new_move("a")
    workspace.add_step("roar")
    workspace.add_step("walk")
    assert workspace.sequence_of() == ["a", "a_2", "a_3"] and workspace.move == "a_3"
    return workspace


@pytest.fixture
def moves(qtbot: Any, sequence_workspace: MonsterWorkspace) -> MovesPanel:
    return show(qtbot, sequence_workspace, MovesPanel, (460, 1000))


def names(panel: MovesPanel) -> list[str]:
    table = panel.table
    return [table.item(row, 0).text() for row in range(table.rowCount())]


def poses(*turns: float) -> continuity.Ends:
    """Clips 1, 2, ... each starting turned by `turns` degrees about x and ending at rest."""
    rad = np.radians(turns)
    cosine, sine = np.cos(rad), np.sin(rad)
    first = np.zeros((len(turns), 1, 3, 3))
    first[:, 0] = np.eye(3)
    first[:, 0, 1, 1], first[:, 0, 1, 2], first[:, 0, 2, 1], first[:, 0, 2, 2] = (
        cosine,
        -sine,
        sine,
        cosine,
    )
    last = np.broadcast_to(np.eye(3), first.shape).copy()
    return continuity.Ends(tuple(range(1, len(turns) + 1)), first, last)


def test_the_table_groups_a_sequence(moves: MovesPanel) -> None:
    assert names(moves) == ["charge", "a · 3 steps", "   └ a_2", "   └ a_3"]
    assert moves.table.item(1, 0).data(Qt.ItemDataRole.UserRole) == "a"
    assert moves.table.currentRow() == 3, "the picked step"
    assert kit.missing_tips(moves) == []


def test_the_strip_shows_the_chain(moves: MovesPanel, sequence_workspace: MonsterWorkspace) -> None:
    chips = moves.chips.chips
    assert chips is not None and list(chips.buttons) == ["a", "a_2", "a_3"]
    assert [button.text() for button in chips.buttons.values()] == [
        "walk 10f",
        "roar 6f",
        "walk 10f",
    ]
    assert chips.value == "a_3"
    chips.buttons["a_2"].click()
    assert (
        sequence_workspace.move == "a_2"
        and chips.value == "a_2"
        and sequence_workspace.viewport.clip.slot == 2
    )  # type: ignore[union-attr]
    moves.table.picked.emit("a")
    assert chips.value == "a"
    assert kit.missing_tips(moves) == []


def test_the_strip_of_a_pair_move_is_read_only(
    moves: MovesPanel, sequence_workspace: MonsterWorkspace
) -> None:
    moves.table.picked.emit("charge")
    assert list(moves.chips.chips.buttons) == ["charge"]  # type: ignore[union-attr]
    assert not moves.add_step.isEnabled() and not moves.remove_step.isEnabled()
    assert not moves.change_clip.isEnabled()
    assert not moves.earlier.isEnabled() and not moves.split.isEnabled()


def test_add_a_step_through_the_picker(
    moves: MovesPanel, sequence_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sequence_workspace, "ends", lambda: poses(0.0, 90.0))
    moves.table.picked.emit("a")
    assert not moves.picker.isVisible()
    moves.add_step.click()
    table = moves.picker.table
    cells = [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]
    assert cells == [
        ["walk", "", "10f", "0° good", "charge, a, a_3"],
        ["roar", "", "6f", "90° poor", "a_2"],
    ]
    assert moves.picker.title.text() == "A step after a"
    moves.picker.order.buttons["near"].click()
    assert sequence_workspace.pick_by == "near" and table.item(0, 0).text() == "roar", (
        "clip 2 is next to clip 1"
    )
    before = sequence_workspace.manifest
    moves.picker.table.picked.emit("roar")
    assert (
        sequence_workspace.sequence_of() == ["a", "a_4", "a_2", "a_3"]
        and sequence_workspace.move == "a_4"
    )
    assert not moves.picker.isVisible() and moves.chips.chips.value == "a_4"  # type: ignore[union-attr]
    assert (
        sequence_workspace.manifest is not before
        and sequence_workspace.manifest.moves["a_4"].clip == "roar"
    )  # type: ignore[union-attr]
    sequence_workspace.doc.undo()  # type: ignore[union-attr]
    sequence_workspace.refresh()
    assert sequence_workspace.sequence_of("a") == ["a", "a_2", "a_3"], "one undo step"


def test_the_picker_cancels_and_follows_the_move(
    moves: MovesPanel, sequence_workspace: MonsterWorkspace
) -> None:
    moves.add_step.click()
    assert moves.picker.isVisible() and moves.picker.note.isVisible(), "no donor to rate by"
    moves.picker.cancel.click()
    assert not moves.picker.isVisible()
    moves.add_step.click()
    moves.table.picked.emit("a")
    assert not moves.picker.isVisible(), "another step was picked"


def test_change_the_clip_of_a_step(moves: MovesPanel, sequence_workspace: MonsterWorkspace) -> None:
    moves.table.picked.emit("a_2")
    moves.change_clip.click()
    assert moves.picker.title.text() == "The clip of a_2"
    moves.picker.table.picked.emit("walk")
    assert sequence_workspace.manifest.moves["a_2"].clip == "walk"  # type: ignore[union-attr]
    assert moves.chips.chips.buttons["a_2"].text() == "walk 10f"  # type: ignore[union-attr]


def test_earlier_later_split_remove(
    moves: MovesPanel, sequence_workspace: MonsterWorkspace
) -> None:
    assert not moves.later.isEnabled() and moves.earlier.isEnabled() and moves.split.isEnabled()
    moves.earlier.click()
    assert (
        sequence_workspace.sequence_of() == ["a", "a_3", "a_2"] and sequence_workspace.move == "a_3"
    )
    moves.later.click()
    assert sequence_workspace.sequence_of() == ["a", "a_2", "a_3"]
    moves.table.picked.emit("a")
    assert not moves.earlier.isEnabled() and not moves.split.isEnabled()
    moves.table.picked.emit("a_2")
    moves.split.click()
    assert names(moves) == ["charge", "a", "a_2 · 2 steps", "   └ a_3"]
    moves.remove_step.click()
    assert names(moves) == ["charge", "a", "a_3"] and sequence_workspace.move == "a_3"


def test_play_sequence_button(moves: MovesPanel, sequence_workspace: MonsterWorkspace) -> None:
    moves.play_seq.click()
    assert sequence_workspace.playing_step == "a" and moves.chips.chips.value == "a"  # type: ignore[union-attr]


def test_remove_picks_a_neighbour(moves: MovesPanel, sequence_workspace: MonsterWorkspace) -> None:
    moves.table.picked.emit("a_2")
    moves.remove_step.click()
    assert sequence_workspace.sequence_of("a") == ["a", "a_3"] and sequence_workspace.move == "a"
    moves.table.picked.emit("a")
    moves.remove_step.click()
    assert sequence_workspace.move == "a_3"
    moves.remove_step.click()
    assert sequence_workspace.move is None and not moves.editor.isVisible()


def test_a_refusal_reaches_the_status(
    moves: MovesPanel, sequence_workspace: MonsterWorkspace
) -> None:
    assert sequence_workspace.doc is not None
    sequence_workspace.doc.edit(
        lambda port_manifest: port_manifest.behaviour.blocks.__setitem__(
            "b1", Block("on_noticed", (0, 0), play=["a_3"])
        )
    )
    sequence_workspace.sync()
    moves.table.picked.emit("a_3")
    moves.remove_step.click()
    assert "still used by" in sequence_workspace.message and sequence_workspace.sequence_of() == [
        "a",
        "a_2",
        "a_3",
    ]


# ---- the Timeline ----


@pytest.fixture
def timeline(qtbot: Any, sequence_workspace: MonsterWorkspace) -> TimelinePanel:
    return show(qtbot, sequence_workspace, TimelinePanel, (900, 320))


def test_the_bar_shows_the_steps(
    timeline: TimelinePanel, sequence_workspace: MonsterWorkspace
) -> None:
    bar = timeline.steps
    assert bar.isVisible() and bar.picked == "a_3"
    segs = bar.segments()
    assert [segment.name for segment, _, _ in segs] == ["a", "a_2", "a_3"]
    widths = [end - start for _, start, end in segs]
    assert widths[1] < widths[0] and widths[0] == pytest.approx(widths[2]), "as long as the clips"
    assert segs[2][2] == pytest.approx(bar.width())
    x = round((segs[1][1] + segs[1][2]) / 2)
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, 5))
    assert sequence_workspace.move == "a_2" and bar.picked == "a_2"
    bar.grab()  # paints
    assert kit.missing_tips(timeline) == []


def test_the_bar_hides_for_one_move(
    timeline: TimelinePanel, sequence_workspace: MonsterWorkspace
) -> None:
    sequence_workspace.select_move("charge")
    timeline.sync()
    assert not timeline.steps.isVisibleTo(timeline)


# ---- playing a sequence ----


def test_a_sequence_plays_step_after_step(sequence_workspace: MonsterWorkspace) -> None:
    viewport = sequence_workspace.viewport
    assert viewport is not None
    sequence_workspace.select_move("a_2")
    sequence_workspace.play_sequence()
    assert (
        sequence_workspace.move == "a"
        and sequence_workspace.playing_step == "a"
        and viewport.clip.slot == 1
    )  # type: ignore[union-attr]
    assert viewport.playback.playing and not viewport.playback.loop, "a looping clip plays once"
    sequence_workspace.frame(0.05)
    assert sequence_workspace.playing_step == "a" and not sequence_workspace.take_stepped()
    for want, slot in (("a_2", 2), ("a_3", 1)):
        sequence_workspace.frame(1.0)
        assert (sequence_workspace.playing_step, sequence_workspace.move, viewport.clip.slot) == (
            want,
            want,
            slot,
        )  # type: ignore[union-attr]
        assert (
            viewport.playback.playing
            and viewport.playback.phase == 0.0
            and sequence_workspace.take_stepped()
        )
    sequence_workspace.frame(1.0)
    assert (
        sequence_workspace.playing_step is None
        and not viewport.playback.playing
        and sequence_workspace.take_stepped()
    )
    assert sequence_workspace.move == "a_3"


def test_a_loop_plays_on(sequence_workspace: MonsterWorkspace) -> None:
    assert sequence_workspace.set_move(after="a")
    sequence_workspace.select_move("a")
    sequence_workspace.play_sequence()
    seen = []
    for _ in range(5):
        sequence_workspace.frame(1.0)
        seen.append(sequence_workspace.move)
    assert seen == ["a_2", "a_3", "a", "a_2", "a_3"]


def test_the_length_ends_a_step(sequence_workspace: MonsterWorkspace) -> None:
    sequence_workspace.select_move("a")
    assert sequence_workspace.set_move(length=2)  # 2 AI frames at speed 2.0: clip frame 4 of 10
    sequence_workspace.play_sequence()
    sequence_workspace.frame(0.1)  # 3 game frames
    assert sequence_workspace.move == "a_2"


def test_picking_something_else_stops_it(sequence_workspace: MonsterWorkspace) -> None:
    sequence_workspace.play_sequence()
    sequence_workspace.select_move("a_3")
    sequence_workspace.frame(1.0)
    assert sequence_workspace.playing_step is None and sequence_workspace.move == "a_3"
    sequence_workspace.play_sequence()
    sequence_workspace.play_slot(2)
    sequence_workspace.frame(1.0)
    assert sequence_workspace.playing_step is None


def test_the_timeline_follows_the_sequence(
    timeline: TimelinePanel, sequence_workspace: MonsterWorkspace
) -> None:
    sequence_workspace.play_sequence()
    timeline.sync()
    assert timeline.timer.isActive() and timeline.steps.picked == "a"
    sequence_workspace.frame(1.0)
    timeline._tick()
    assert timeline.steps.picked == "a_2" and timeline.frame.text() == "frame 0.0 / 6"


# ---- the body carried across steps ----


@pytest.fixture
def walking(sequence_workspace: MonsterWorkspace, synthetic_pac: bytes) -> MonsterWorkspace:
    """`sequence_workspace` on a rig whose clips both walk the root 100 units forward by frame 10; a
    turns 90 degrees (fixed steer), a_2 and a_3 do not."""
    assert sequence_workspace.doc is not None
    scene = Scene.from_bytes(synthetic_pac, "t", manifest=sequence_workspace.doc.manifest)
    track = Track([Channel(0x100, [Keyframe(0, 0), Keyframe(quantize("loc", 100.0), 10)])])
    for clip in scene.clips:
        clip.source = AnimClip([track, Track(), Track()])
    sequence_workspace.load(scene, sequence_workspace.doc)
    sequence_workspace.select_move("a")
    assert sequence_workspace.set_steer(turn="fixed", angle=90.0)
    return sequence_workspace


def test_a_sequence_carries_the_body(walking: MonsterWorkspace) -> None:
    workspace = walking
    viewport = workspace.viewport
    assert viewport is not None and viewport.actor is not None and viewport.clip is not None
    first, speed = viewport.clip, viewport.playback.speed
    workspace.play_sequence()
    assert viewport.actor.carry is None, "the first step starts where clips start"
    joint = pose_at(
        viewport.actor.scene, first, first.frames, steer=viewport.actor.steer, speed=speed
    ).joints[0]
    workspace.frame(1.0)
    carry_before = viewport.actor.carry
    assert (
        workspace.move == "a_2"
        and carry_before is not None
        and carry_before.yaw == pytest.approx(math.pi / 2)
    )
    start = pose_at(viewport.actor.scene, viewport.clip, 0.0, carry=carry_before).joints[0]
    assert abs(joint[0]) > 90.0 and np.allclose(start, joint, atol=1e-6), (
        "from where a ended, turned"
    )
    workspace.frame(1.0)
    carry_after = viewport.actor.carry
    assert workspace.move == "a_3" and carry_after is not None
    assert carry_after.yaw == pytest.approx(math.pi / 2), "a_2 does not turn"
    assert carry_after.shift[0] > carry_before.shift[0] + 50.0, "and walked on from there"


def test_anything_else_played_starts_where_clips_start(walking: MonsterWorkspace) -> None:
    workspace = walking
    viewport = workspace.viewport
    assert viewport is not None and viewport.actor is not None
    workspace.play_sequence()
    workspace.frame(1.0)
    assert viewport.actor.carry is not None
    workspace.select_move("a_2")  # the same step, picked again
    assert viewport.actor.carry is None
    workspace.play_sequence()
    workspace.frame(1.0)
    assert viewport.actor.carry is not None
    workspace.play_slot(2)
    assert viewport.actor.carry is None
    workspace.play_sequence()
    workspace.frame(1.0)
    workspace.play_sequence()
    assert viewport.actor.carry is None, "again from the head"


# ---- the Clips table ----


@pytest.fixture
def clips(
    qtbot: Any, sequence_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> ClipsPanel:
    """The Clips panel over three donor clips, 7 the one on screen: 9 fits after it best."""
    rows = [
        SourceClip(index, None, 10, False, name, "", used)
        for index, name, used in (
            (5, "five", ()),
            (7, "seven", ("a",)),
            (9, "nine", ("a_2", "a_3")),
        )
    ]
    monkeypatch.setattr(sequence_workspace, "source_rows", lambda: rows)
    monkeypatch.setattr(sequence_workspace, "browser", lambda: object())
    monkeypatch.setattr(sequence_workspace, "playing_clip", lambda: 7)
    monkeypatch.setattr(
        sequence_workspace, "ends", lambda: poses(80.0, 30.0, 10.0, 0.0, 5.0, 90.0, 45.0, 0.0, 2.0)
    )
    return show(qtbot, sequence_workspace, ClipsPanel, (460, 800))


def ids(panel: ClipsPanel) -> list[str]:
    return [panel.table.item(row, 0).text() for row in range(panel.table.rowCount())]


def test_the_clips_sort_by_fit(clips: ClipsPanel, sequence_workspace: MonsterWorkspace) -> None:
    panel = clips
    assert ids(panel) == ["5", "7", "9"] and panel.table.isColumnHidden(5)
    assert [panel.table.item(row, 6).text() for row in range(3)] == ["", "a", "a_2, a_3"]
    panel.order.buttons["fit"].click()
    assert sequence_workspace.clip_order == "fit" and not panel.table.isColumnHidden(5)
    assert ids(panel) == ["9", "5", "7"], "clip 9 starts nearest where 7 ends"
    fits = [panel.table.item(row, 5).text() for row in range(3)]
    assert fits == ["2° good", "5° good", "45° poor"]
    assert "from the end of the clip on screen" in panel.table.item(0, 0).toolTip()
    panel.order.buttons["id"].click()
    assert ids(panel) == ["5", "7", "9"]
    assert kit.missing_tips(panel) == []


def test_the_sort_says_why_it_cannot(
    clips: ClipsPanel, sequence_workspace: MonsterWorkspace
) -> None:
    sequence_workspace.playing_clip = lambda: None  # type: ignore[method-assign]
    clips.order.buttons["fit"].click()
    assert ids(clips) == ["5", "7", "9"] and clips.order_note.isVisibleTo(clips)


# ---- the Zinogre's donor (MHP3RD_DATA) ----


def test_the_zinogre_backflip_sorts_to_its_next_part(
    gl_context: Any, games: Any, qtbot: Any, zinogre_toml: Path
) -> None:
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None
    workspace.setup(gl_context)
    workspace.open(zinogre_toml)
    try:
        panel = show(qtbot, workspace, ClipsPanel, (460, 800))
        workspace.play_source(218)
        panel.order.buttons["fit"].click()
        assert ids(panel)[0] == "219" and panel.table.item(0, 5).text().endswith("fair")
    finally:
        workspace.close()
