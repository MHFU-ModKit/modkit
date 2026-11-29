# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Picking and joint labels through the workspace's pointer and paint hooks."""

import numpy as np
from mhfu_studio.monster.render.skeleton import COLOR_SELECTED, project
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.input import Button, Pointer
from mhfu_studio.shell.overlay import Ink, Recorder
from mhfu_studio.shell.workspace import Gesture

SIZE = (320, 240)


def click(
    workspace: MonsterWorkspace, x: float, y: float, end_point: tuple[float, float] | None = None
) -> None:
    release_x, release_y = end_point or (x, y)
    held = workspace.pointer(Pointer("press", x, y, SIZE, Button.LEFT, Button.LEFT))
    moved = workspace.pointer(Pointer("move", release_x, release_y, SIZE, buttons=Button.LEFT))
    released = workspace.pointer(Pointer("release", release_x, release_y, SIZE, Button.LEFT))
    assert held == moved == released == Gesture.NONE, "the camera keeps every drag"


def joint(workspace: MonsterWorkspace) -> tuple[int, float, float]:
    """The last joint on screen and where."""
    assert workspace.viewport is not None and workspace.viewport.skeleton is not None
    points, ok = project(workspace.viewport.camera, workspace.viewport.skeleton.positions, SIZE)
    joint_index = int(np.flatnonzero(ok)[-1])
    return joint_index, float(points[joint_index][0]), float(points[joint_index][1])


def test_click_picks_a_joint(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    joint_index, x, y = joint(monster_workspace)
    click(monster_workspace, x, y)
    assert monster_workspace.viewport.selected_joint == joint_index
    click(monster_workspace, x, y)
    assert monster_workspace.viewport.selected_joint is None, "a second click lets go"


def test_drag_does_not_pick(workspace: MonsterWorkspace) -> None:
    joint_index, x, y = joint(workspace)
    click(workspace, x, y, end_point=(x + 30, y))
    assert workspace.viewport is not None and workspace.viewport.selected_joint is None


def test_selected_joint_is_labelled(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    monster_workspace.turn.shown = False
    recorder = Recorder(SIZE)
    monster_workspace.paint(recorder)
    assert recorder.calls == []
    joint_index, x, y = joint(monster_workspace)
    click(monster_workspace, x, y)
    recorder = Recorder(SIZE)
    monster_workspace.paint(recorder)
    assert recorder.texts() == [str(joint_index)]
    _, label_point, _, color, *_ = recorder.calls[0]
    assert color == COLOR_SELECTED and label_point == (x + 6.0, y - 7.0)


def test_joint_ids_label_every_joint(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert (
        monster_workspace.viewport is not None and monster_workspace.viewport.skeleton is not None
    )
    monster_workspace.show_joint_ids = True
    monster_workspace.turn.shown = False
    recorder = Recorder(SIZE)
    monster_workspace.paint(recorder)
    _, ok = project(
        monster_workspace.viewport.camera, monster_workspace.viewport.skeleton.positions, SIZE
    )
    assert recorder.texts() == [str(index) for index in np.flatnonzero(ok)]
    assert {call[3] for call in recorder.calls} == {Ink.TEXT}


def test_a_port_volume_wins_over_a_joint(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    sess, host = monster_workspace.part_session, monster_workspace.host_parts()
    assert sess is not None and host is not None and monster_workspace.viewport is not None
    sess.adopt_volumes(host.spheres()[:2])
    monster_workspace.show_parts, monster_workspace.parts_source = True, "port"
    monster_workspace.sync()
    overlay = monster_workspace.viewport.hitboxes
    assert overlay is not None
    points, ok = project(monster_workspace.viewport.camera, overlay.world_centres(), SIZE)
    index = int(np.flatnonzero(ok)[0])
    click(monster_workspace, float(points[index][0]), float(points[index][1]))
    assert monster_workspace.selected_volume == overlay.index_of(overlay.shown()[index])
    assert monster_workspace.viewport.selected_joint is None
