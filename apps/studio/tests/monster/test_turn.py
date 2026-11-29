# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The turn gizmo, driven with synthetic pointers: over the carried synthetic port, and over
the Zinogre when the games are there."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from mhfu_port import manifest
from mhfu_port.data import Data
from mhfu_port.manifest import Steer
from mhfu_studio.monster.turn import heading
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.overlay import Recorder
from mhfu_studio.shell.workspace import Gesture

VIEW = (320, 240)
ScreenPoint = tuple[float, float]


def pointer_event(kind: str, position: ScreenPoint, mods: Mod = Mod.NONE) -> Pointer:
    held = Button.LEFT if kind in ("press", "move") else Button.NONE
    changed = Button.NONE if kind == "move" else Button.LEFT
    return Pointer(kind, position[0], position[1], VIEW, button=changed, buttons=held, mods=mods)  # type: ignore[arg-type]


def ring(workspace: MonsterWorkspace, deg: float) -> ScreenPoint:
    """The point of the ring `deg` degrees round, on screen."""
    assert workspace.viewport is not None
    point = heading(deg) * workspace.turn._radius()
    x, y, _ = workspace.viewport.camera.project(point, VIEW)[0]
    return float(x), float(y)


def drag_to(workspace: MonsterWorkspace, deg: float, mods: Mod = Mod.NONE) -> list[Gesture]:
    handle = workspace.turn.handle(VIEW)
    assert handle is not None
    got = [workspace.pointer(pointer_event("press", handle, mods))]
    got.append(workspace.pointer(pointer_event("move", ring(workspace, deg / 2), mods)))
    got.append(workspace.pointer(pointer_event("move", ring(workspace, deg), mods)))
    got.append(workspace.pointer(pointer_event("release", ring(workspace, deg), mods)))
    return got


def facing(workspace: MonsterWorkspace) -> float:
    """Degrees the drawn skeleton is turned about y from the clip's own pose, at the playhead."""
    viewport = workspace.viewport
    assert viewport is not None and viewport.actor is not None and viewport.clip is not None
    scene = viewport.actor.scene
    drawn = viewport.actor.skeleton.positions[:, [0, 2]]
    own = scene.world(*scene.curves(viewport.clip).pose(viewport.frame))[:, [0, 2], 3]
    own_centred, drawn_centred = own - own.mean(0), drawn - drawn.mean(0)
    cross = float(
        np.sum(own_centred[:, 1] * drawn_centred[:, 0] - own_centred[:, 0] * drawn_centred[:, 1])
    )
    return math.degrees(math.atan2(cross, float(np.sum(own_centred * drawn_centred))))


def test_drag_to_90_sets_the_clip_turn(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    target = workspace.turn.target()
    assert target is not None and target.end == 0.0 and target.writes == "clip"
    assert drag_to(workspace, 90.0) == [Gesture.ALL] * 4
    assert workspace.manifest is not None and workspace.manifest.clips["walk"].turn == 90.0
    assert workspace.viewport is not None and workspace.viewport.clip is not None
    workspace.seek(workspace.viewport.clip.frames)
    assert facing(workspace) == pytest.approx(90.0, abs=1.0)
    workspace.seek(0.0)
    assert facing(workspace) == pytest.approx(0.0, abs=1.0)
    assert workspace.doc is not None
    workspace.doc.undo()
    workspace.refresh()
    assert workspace.manifest.clips["walk"].turn is None and not workspace.doc.can_undo(), (
        "one step"
    )


def test_the_handle_shows_its_number(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    handle = workspace.turn.handle(VIEW)
    assert handle is not None
    workspace.pointer(pointer_event("press", handle))
    workspace.pointer(pointer_event("move", ring(workspace, -45.0)))
    rec = Recorder(VIEW)
    workspace.paint(rec)
    assert "-45°" in rec.texts(), "the number follows the drag"
    assert workspace.manifest is not None and workspace.manifest.clips["walk"].turn is None, (
        "nothing yet"
    )
    assert workspace.key(Key("Escape")) and workspace.turn.dragged is None
    workspace.pointer(pointer_event("release", ring(workspace, -45.0)))
    assert workspace.manifest.clips["walk"].turn is None


def test_shift_snaps_and_past_half_a_turn(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    handle = workspace.turn.handle(VIEW)
    assert handle is not None
    workspace.pointer(pointer_event("press", handle, Mod.SHIFT))
    for deg in (60.0, 120.0, 170.0, 230.0):
        workspace.pointer(pointer_event("move", ring(workspace, deg), Mod.SHIFT))
    workspace.pointer(pointer_event("release", ring(workspace, 233.0), Mod.SHIFT))
    assert workspace.manifest is not None and workspace.manifest.clips["walk"].turn == 225.0


def test_an_unnamed_clip_is_named(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(2)
    drag_to(workspace, -30.0)
    port_manifest = workspace.manifest
    assert port_manifest is not None and port_manifest.clips["clip_02"].turn == -30.0


def test_a_fixed_steer_is_dragged(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    workspace.new_move("stamp")
    workspace.set_steer(turn="fixed")
    target = workspace.turn.target()
    assert target is not None and target.writes == "steer" and target.end == 0.0
    drag_to(workspace, 90.0)
    move = workspace.own_move()
    assert move is not None and move.steer == Steer("fixed", angle=90.0, frames=5)
    assert workspace.manifest is not None and workspace.manifest.clips["walk"].turn is None
    assert workspace.viewport is not None
    workspace.seek(10.0)
    assert facing(workspace) == pytest.approx(90.0, abs=1.0)


@pytest.mark.parametrize(
    ("turn", "end", "text"),
    [("still", 0.0, "still"), ("hunter", None, "toward the target"), ("away", None, "away")],
)
def test_other_steers_show_and_refuse(
    carried: MonsterWorkspace, turn: str, end: float | None, text: str
) -> None:
    workspace = carried
    workspace.play_slot(1)
    workspace.new_move("stamp")
    workspace.set_steer(turn=turn)
    target = workspace.turn.target()
    assert (
        target is not None and target.end == end and target.writes is None and text in target.text
    )
    rec = Recorder(VIEW)
    workspace.paint(rec)
    assert any(text in line_text for line_text in rec.texts())
    if end is not None:
        drag_to(workspace, 40.0)
        assert "nothing to drag" in workspace.message


def test_an_aim_steer_is_labelled_as_one(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    workspace.new_move("stamp")
    move = workspace.own_move()
    assert move is not None
    move.steer, move.code_turn = Steer("aim"), [0, 4096, 8192]
    target = workspace.turn.target()
    assert target is not None and target.end is None and target.writes is None
    assert "aim" in target.text and "target" in target.text and "away" not in target.text


def test_t_hides_it(carried: MonsterWorkspace) -> None:
    workspace = carried
    workspace.play_slot(1)
    assert workspace.turn.target() is not None and "set the turn" in workspace.hint()
    assert workspace.key(Key("T")) and workspace.turn.target() is None
    rec = Recorder(VIEW)
    workspace.paint(rec)
    assert not rec.calls
    assert workspace.key(Key("T")) and workspace.turn.target() is not None


def test_zinogre_turn_left_by_90(gl_context: object, games: Data, zinogre_toml: Path) -> None:
    """The owner's case: turn_left carries no turn in its data; the gizmo gives it one."""
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None
    workspace.setup(gl_context)  # type: ignore[arg-type]
    try:
        workspace.open(zinogre_toml)
        workspace.play_source(9)
        workspace.name_buf, workspace.label_buf = "turn_left", "turning left in standing position"
        workspace.label()
        assert workspace.viewport is not None and workspace.viewport.clip is not None
        workspace.viewport.camera.frame(workspace.viewport.bounds()).look("three")
        drag_to(workspace, 90.0)
        assert workspace.manifest is not None and workspace.manifest.clips["turn_left"].turn == 90.0
        workspace.seek(workspace.viewport.clip.frames)
        assert facing(workspace) == pytest.approx(90.0, abs=1.0)
        assert workspace.doc is not None
        assert manifest.load(workspace.doc.save()).clips["turn_left"].turn == 90.0
    finally:
        workspace.close()
