# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

from mhfu import points
from mhfu.points import Point
from mhfu_map_edit.testing import SECTION_OTHER_STAGE, SECTION_STAGE
from mhfu_studio.map.panels.points import PointsPanel, command
from mhfu_studio.map.tools import POINT
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPushButton


def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> PointsPanel:
    points_panel = PointsPanel(workspace, studio)
    qtbot.addWidget(points_panel)
    studio.listen(points_panel.sync)
    points_panel.sync()
    return points_panel


def button(points_panel: PointsPanel, text: str) -> QPushButton:
    return next(
        push_button
        for push_button in points_panel.findChildren(QPushButton)
        if push_button.text() == text
    )


def test_set_name_and_save(
    qtbot: Any, workspace: MapWorkspace, studio: Studio, doc_dir: Path
) -> None:
    workspace.load_stage(SECTION_STAGE, row=0)
    points_panel = panel(qtbot, workspace, studio)
    assert kit.missing_tips(points_panel) == [] and points_panel.form.isHidden()
    button(points_panel, "Set a point").click()
    assert workspace.tools.tool == POINT
    studio.act("place", lambda: workspace.place_point((1200.0, 0.0, 1500.0)))()
    assert not points_panel.form.isHidden() and points_panel.name.text() == "point_1"
    points_panel.name.setText("wall")
    points_panel.name.editingFinished.emit()
    points_panel.note.setText("the Tigrex sticks here")
    points_panel.note.editingFinished.emit()
    points_panel.kind.activated.emit(points_panel.kind.findData("climb"))
    assert points_panel.heading.isEnabled()
    points_panel.heading.setValue(157.0)
    assert workspace.doc.points == [
        Point(
            "wall", SECTION_STAGE, (1200.0, 0.0, 1500.0), "climb", 157.0, "the Tigrex sticks here"
        )
    ]
    workspace.doc.save(doc_dir)
    assert points.load(doc_dir) == workspace.doc.points  # what `mhfu rig goto` reads
    button(points_panel, "Copy goto command").click()
    assert QGuiApplication.clipboard().text() == command("wall", doc_dir)
    assert command("wall", doc_dir) == f"mhfu rig goto wall --map {doc_dir}"


def test_refused_name(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> None:
    workspace.load_stage(SECTION_STAGE, row=0)
    workspace.doc.put_point(Point("a", SECTION_STAGE, (0.0, 0.0, 0.0)))
    workspace.doc.put_point(Point("b", SECTION_STAGE, (1.0, 0.0, 1.0)))
    workspace.point = "b"
    points_panel = panel(qtbot, workspace, studio)
    points_panel.name.setText("a")
    points_panel.name.editingFinished.emit()
    assert "already named a" in studio.message and workspace.doc.point("b") is not None


def test_pick_loads_its_area_and_remove(
    qtbot: Any, workspace: MapWorkspace, studio: Studio
) -> None:
    workspace.load_stage(SECTION_STAGE, row=0)
    workspace.doc.put_point(Point("far", SECTION_OTHER_STAGE, (5.0, 0.0, 5.0)))
    points_panel = panel(qtbot, workspace, studio)
    points_panel.items.picked.emit("far")
    assert (
        workspace.scene is not None
        and workspace.scene.stage == SECTION_OTHER_STAGE
        and workspace.point == "far"
    )
    button(points_panel, "Remove").click()
    assert workspace.doc.points == [] and workspace.point is None and points_panel.form.isHidden()
