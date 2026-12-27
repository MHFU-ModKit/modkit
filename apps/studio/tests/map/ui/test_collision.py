# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.edit import COLLISION, CollisionSelection, Selection
from mhfu_studio.map.panels.collision import CollisionPanel
from mhfu_studio.map.panels.common import NO_AREA, NO_DATA
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from mhfu_studio.ui.testing import click_button, show_panel


@pytest.fixture
def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio) -> CollisionPanel:
    return show_panel(qtbot, workspace, CollisionPanel, studio=studio)


def pick(workspace: MapWorkspace, *tris: tuple[int, int]) -> None:
    workspace.tools.set_kind(COLLISION)
    workspace.tools.select_collision(CollisionSelection(list(tris)))


def test_empty(qtbot: Any, game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    for map_workspace, title in ((MapWorkspace(), NO_DATA), (MapWorkspace(game, atlas), NO_AREA)):
        collision_panel = CollisionPanel(map_workspace, Studio([map_workspace]))
        qtbot.addWidget(collision_panel)
        collision_panel.sync()
        assert collision_panel.gate.empty.title.text() == title and kit.audit(collision_panel) == []


def test_shows(panel: CollisionPanel, workspace: MapWorkspace) -> None:
    assert workspace.viewport is not None and workspace.viewport.collision is not None
    assert kit.audit(panel) == []
    assert sorted(panel.chunk_checks) == [0, 1] and "4 triangles" in panel.chunk_checks[1].text()
    assert "grid of 5 x 5 cells" in panel.chunk_checks[1].toolTip()
    assert (
        panel.classes["climb"].text() == "climbable  (1)"
        and not panel.classes["climb"].icon().isNull()
    )
    assert panel.climb_text.text() == "1 climbable triangle"
    assert panel.surface.text() == "Surface table: 0x00 0x20 0x00"
    more = panel.findChild(kit.More)
    assert more is not None and all(
        more.isAncestorOf(widget) for widget in (panel.chunk_box, *panel.flags)
    )
    assert not panel.hint.isHidden() and panel.edit.isHidden()
    assert not any(widget.isEnabled() for widget in panel.filters)  # drawn only while shown
    workspace.tools.show_layer(True)
    panel.sync()
    assert all(widget.isEnabled() for widget in panel.filters)
    panel.classes["floor"].setChecked(False)
    panel.chunk_checks[0].setChecked(False)
    panel.fill.slider.setValue(1000)
    assert (
        not workspace.viewport.collision.show_class["floor"]
        and not workspace.viewport.collision.show_chunk[0]
    )
    assert workspace.viewport.collision.fill_alpha == 1.0
    xray, edges = workspace.viewport.collision_xray, workspace.viewport.collision_edges
    panel.xray.click()
    panel.edge_on.click()
    assert workspace.viewport.collision_xray != xray and workspace.viewport.collision_edges != edges


def test_climbable(panel: CollisionPanel, workspace: MapWorkspace) -> None:
    assert workspace.viewport is not None
    target = workspace.viewport.camera.target.copy()
    click_button(panel, "Frame them")
    assert (workspace.viewport.camera.target != target).any()
    click_button(panel, "Select them")
    assert workspace.tools.kind == COLLISION and workspace.col_sel.tris == [(0, 0)]


def test_one_triangle(panel: CollisionPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    pick(workspace, (0, 1))
    panel.sync()
    assert panel.hint.isHidden() and not panel.one.isHidden()
    assert (
        "wall triangle 1: wall" in panel.info.text()
        and panel.what.text() == "1 collision triangle: wall"
    )
    assert panel.verts[0].value() == pytest.approx([1500.0, 0.0, 300.0])
    assert panel.surface_edit.fit.text() == "Steep and tall enough to climb: 90 degrees"
    click_button(panel, "Climbable: vines")
    assert (0, 1) in workspace.scene.climbable() and panel.flags[1].value() == 10
    wall = workspace.col_sel.tris
    assert len(wall) > 1 and set(wall) <= set(workspace.scene.climbable())
    click_button(panel, "Not climbable")
    assert not set(wall) & set(workspace.scene.climbable())
    pick(workspace, (0, 1))
    panel.sync()
    panel.verts[1].boxes[1].setValue(900.0)
    click_button(panel, "Apply corners")
    assert workspace.scene.chunk(0).verts[1][1][1] == pytest.approx(900.0)
    normal = workspace.scene.chunk(0).normals[1].copy()
    click_button(panel, "Flip")
    assert workspace.scene.chunk(0).normals[1] == pytest.approx(-normal, abs=1e-4)
    click_button(panel, "Delete")
    assert not workspace.scene.chunk(0).alive[1]


def test_flags_on_many(panel: CollisionPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    pick(workspace, (1, 0), (1, 1))
    panel.sync()
    assert panel.one.isHidden() and "2 triangles; materials [3]" in panel.info.text()
    assert "too flat to climb: 0 degrees, a wall needs 70" in panel.surface_edit.warn.text()
    assert panel.surface_edit.fit.isHidden()
    panel.flags[1].setValue(7)
    click_button(panel, "Apply flags")
    assert workspace.scene.chunk(1).material[0] == 7 and workspace.scene.chunk(1).material[1] == 7
    click_button(panel, "Climbable: rock")
    assert "too flat to climb" in workspace.message


def test_new_collision(panel: CollisionPanel, workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    assert not panel.box.isEnabled()
    workspace.tools.select(Selection.face(workspace.scene, (0, 1), 0))
    panel.add_flags[1].setValue(10)
    click_button(panel, "Turn 1 selected face into collision")
    operation = workspace.session.ops[-1]
    assert (
        operation["op"] == "collision"
        and len(operation["add"]) == 1
        and operation["flags"]["material"] == 10
    )
    panel.add_chunk.setCurrentIndex(panel.add_chunk.findData("1"))
    panel.inflate.setValue(20.0)
    click_button(panel, "Box collider")
    operation = workspace.session.ops[-1]
    assert operation["chunk"] == 1 and operation["inflate"] == 20.0 and "solid_box" in operation
