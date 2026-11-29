# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Joint indices over the viewport, projected with the frame's own camera so they cannot drift
from their joints; picking and the gizmo are `monster.tools`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mhfu_studio.monster.render.skeleton import COLOR_SELECTED, project
from mhfu_studio.shell.overlay import Ink, Overlay

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace


def joint_labels(workspace: MonsterWorkspace, canvas: Overlay) -> None:
    """Every joint's index with `show_joint_ids`, else only the selected one's, in its colour."""
    viewport = workspace.viewport
    skeleton = None if viewport is None else viewport.skeleton
    if (
        viewport is None
        or skeleton is None
        or (not workspace.show_joint_ids and skeleton.selected is None)
    ):
        return
    screen_points, ok = project(viewport.camera, skeleton.positions, canvas.size)
    for joint in range(len(screen_points)):
        if ok[joint] and (workspace.show_joint_ids or joint == skeleton.selected):
            label_point = (
                float(screen_points[joint][0]) + 6.0,
                float(screen_points[joint][1]) - 7.0,
            )
            canvas.text(
                label_point, str(joint), COLOR_SELECTED if joint == skeleton.selected else Ink.TEXT
            )
