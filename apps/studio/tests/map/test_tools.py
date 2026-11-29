# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The viewport tools on synthetic pointer and key events, over the synthetic village."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.core.edit import COLLISION, FACE, GROUP, OBJECT, Selection
from mhfu_studio.map.document import MapDocument
from mhfu_studio.map.tools import (
    GROUPS,
    LAYER,
    LOCAL,
    MOVE,
    OPTIONS,
    PICK,
    POINT,
    ROTATE,
    SCALE,
    SNAP,
    TOOL,
)
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.manipulator import ARM_PX, Handle, hit, world_per_px
from mhfu_studio.shell.overlay import Ink, Recorder
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Gesture, registered

SIZE = (320, 200)
ScreenPoint = tuple[float, float]


@pytest.fixture
def workspace(gl_context: Any, game: Extracted, atlas: Atlas) -> Iterator[MapWorkspace]:
    map_workspace = MapWorkspace(game, atlas)
    map_workspace.setup(gl_context)
    assert map_workspace.viewport is not None
    map_workspace.viewport.resize(SIZE)
    map_workspace.viewport.camera.look("top")
    yield map_workspace
    map_workspace.close()


def pointer_event(
    kind: str, screen_point: ScreenPoint, button: Button = Button.LEFT, mods: Mod = Mod.NONE
) -> Pointer:
    held = button if kind in ("press", "move") else Button.NONE
    changed = Button.NONE if kind == "move" else button
    return Pointer(
        kind, screen_point[0], screen_point[1], SIZE, button=changed, buttons=held, mods=mods
    )  # type: ignore[arg-type]


def click(map_workspace: MapWorkspace, screen_point: ScreenPoint, mods: Mod = Mod.NONE) -> Gesture:
    got = map_workspace.pointer(pointer_event("press", screen_point, mods=mods))
    map_workspace.pointer(pointer_event("release", screen_point, mods=mods))
    return got


def drag(
    map_workspace: MapWorkspace,
    start_point: ScreenPoint,
    end_point: ScreenPoint,
    mods: Mod = Mod.NONE,
    rec: Recorder | None = None,
) -> None:
    map_workspace.pointer(pointer_event("press", start_point, mods=mods))
    for fraction in (0.5, 1.0):
        map_workspace.pointer(
            pointer_event(
                "move",
                (
                    start_point[0] + fraction * (end_point[0] - start_point[0]),
                    start_point[1] + fraction * (end_point[1] - start_point[1]),
                ),
                mods=mods,
            )
        )
    if rec is not None:
        map_workspace.paint(rec)
    map_workspace.pointer(pointer_event("release", end_point, mods=mods))
    map_workspace.frame(0.0)


def screen(map_workspace: MapWorkspace, new_point: Any) -> ScreenPoint:
    assert map_workspace.viewport is not None
    x, y, _ = map_workspace.viewport.camera.project(np.asarray(new_point, np.float64), SIZE)[0]
    return float(x), float(y)


def crate(map_workspace: MapWorkspace) -> ScreenPoint:
    """The second crate's centre on screen."""
    assert map_workspace.scene is not None
    group = map_workspace.scene.group(0, 1)
    return screen(map_workspace, group.positions[group.component_vertices(1)].mean(0))


def arm(
    map_workspace: MapWorkspace, direction: Any, arm_fraction: float = 0.7
) -> tuple[Any, ScreenPoint]:
    """The pivot, and a point `arm_fraction` of an arm's length from it along `direction`."""
    assert map_workspace.viewport is not None
    pivot = map_workspace.tools.pose()[:3, 3]
    reach = ARM_PX * world_per_px(map_workspace.viewport.camera, pivot, SIZE[1])
    return pivot, screen(
        map_workspace, pivot + arm_fraction * reach * np.asarray(direction, np.float64)
    )


def pick_crate(map_workspace: MapWorkspace, tool: str) -> None:
    assert map_workspace.scene is not None
    map_workspace.tools.select(Selection.object(map_workspace.scene, (0, 1), 1))
    map_workspace.set_tool(TOOL, tool)


def test_registered() -> None:
    assert registered()["map"] is MapWorkspace


def test_without_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    map_workspace = MapWorkspace()
    assert (
        map_workspace.atlas is None
        and "start page" in map_workspace.status()
        and "start page" in map_workspace.hud()
    )
    assert map_workspace.pointer(
        pointer_event("press", (5.0, 5.0))
    ) == Gesture.NONE and not map_workspace.key(Key("F"))
    rec = Recorder(SIZE)
    map_workspace.paint(rec)
    assert rec.calls == []


def test_tool_groups(workspace: MapWorkspace) -> None:
    assert [group.id for group in workspace.tool_groups()] == [TOOL, PICK, OPTIONS]
    tools = [tool for group in GROUPS for tool in group.tools]
    keys = [tool.key for tool in tools if tool.key]
    assert keys == ["Q", "W", "E", "R", "P", "1", "2", "3", "4", "C"]
    assert all(tool.tip and tool.icon.startswith("ph.") for tool in tools)
    assert workspace.tool_on(TOOL, "select") and workspace.tool_on(PICK, OBJECT)
    workspace.set_tool(TOOL, ROTATE)
    workspace.set_tool(PICK, FACE)
    workspace.set_tool(OPTIONS, SNAP, True)
    workspace.set_tool(OPTIONS, LOCAL, True)
    assert (
        workspace.tools.tool,
        workspace.tools.kind,
        workspace.tools.snap,
        workspace.tools.space_local,
    ) == (
        ROTATE,
        FACE,
        True,
        True,
    )
    assert (
        workspace.tool_on(TOOL, ROTATE)
        and workspace.tool_on(OPTIONS, SNAP)
        and not workspace.tool_on(TOOL, MOVE)
    )
    workspace.set_tool(OPTIONS, SNAP, False)
    assert not workspace.tool_on(OPTIONS, SNAP)
    workspace.set_tool(PICK, COLLISION)
    assert workspace.viewport is not None and workspace.viewport.show_collision


def test_gestures(workspace: MapWorkspace) -> None:
    assert click(workspace, (1.0, 1.0)) == Gesture.ORBIT  # a drag in the select tool is a box
    assert click(workspace, (1.0, 1.0), Mod.ALT) == Gesture.NONE
    assert workspace.pointer(pointer_event("press", (1.0, 1.0), Button.RIGHT)) == Gesture.NONE
    assert workspace.pointer(pointer_event("wheel", (1.0, 1.0), Button.NONE)) == Gesture.NONE
    workspace.set_tool(TOOL, MOVE)
    assert click(workspace, (1.0, 1.0)) == Gesture.NONE  # off the gizmo a drag orbits


def test_click_and_shift(workspace: MapWorkspace) -> None:
    crate_point = crate(workspace)
    click(workspace, crate_point)
    assert workspace.selection.parts == {(0, 1): [1]} and workspace.selected_group is None
    assert workspace.tools.last_pick is not None
    click(workspace, crate_point, Mod.SHIFT)
    assert workspace.selection.empty
    workspace.set_tool(PICK, GROUP)
    click(workspace, crate_point)
    assert workspace.selected_group == (0, 1)
    assert workspace.viewport is not None and workspace.viewport.mesh is not None
    workspace.viewport.mesh.show_backdrop = False  # from above the far quad is under every corner
    click(workspace, (1.0, 1.0))
    assert workspace.selection.empty


def test_hover(workspace: MapWorkspace) -> None:
    workspace.pointer(pointer_event("move", crate(workspace), Button.NONE))
    assert workspace.tools.hover is not None
    workspace.pointer(pointer_event("leave", (0.0, 0.0), Button.NONE))
    assert workspace.tools.hover is None


def test_box(workspace: MapWorkspace) -> None:
    rec = Recorder(SIZE)
    drag(workspace, (0.0, 0.0), (float(SIZE[0]), float(SIZE[1])), rec=rec)
    assert ("rect", (0.0, 0.0), (320.0, 200.0), Ink.BOX, None) in rec.calls
    assert (0, 1) in workspace.selection.vertices and workspace.selection.kind == OBJECT
    assert workspace.tools.box is None
    workspace.set_tool(PICK, COLLISION)
    drag(workspace, (0.0, 0.0), (float(SIZE[0]), float(SIZE[1])))
    assert len(workspace.col_sel) == 6
    click(workspace, crate(workspace))
    assert workspace.col_sel.tris and workspace.col_sel.tris[0][0] == 1
    click(workspace, (1.0, 1.0))
    assert workspace.col_sel.empty


def test_collision_layer(workspace: MapWorkspace) -> None:
    viewport = workspace.viewport
    assert (
        viewport is not None
        and not viewport.show_collision
        and not workspace.tool_on(OPTIONS, LAYER)
    )
    workspace.set_tool(PICK, COLLISION)
    assert viewport.show_collision and workspace.tool_on(OPTIONS, LAYER)
    workspace.set_tool(PICK, OBJECT)
    assert not viewport.show_collision  # put back
    workspace.set_tool(OPTIONS, LAYER, True)
    workspace.set_tool(PICK, COLLISION)
    workspace.set_tool(PICK, FACE)
    assert viewport.show_collision
    workspace.set_tool(PICK, COLLISION)
    workspace.set_tool(OPTIONS, LAYER, False)  # chosen in the mode: it outlives the mode
    workspace.set_tool(PICK, OBJECT)
    assert not viewport.show_collision


def test_hidden_collision_is_not_picked(workspace: MapWorkspace) -> None:
    workspace.set_tool(PICK, COLLISION)
    click(workspace, crate(workspace))
    assert workspace.col_sel.tris
    workspace.set_tool(TOOL, MOVE)
    assert workspace.tools.gizmo_visible
    workspace.set_tool(OPTIONS, LAYER, False)
    assert not workspace.tools.gizmo_visible and workspace.tools.col_hover is None
    workspace.set_tool(TOOL, "select")
    click(workspace, crate(workspace))
    workspace.pointer(pointer_event("move", crate(workspace), Button.NONE))
    assert workspace.col_sel.empty and workspace.tools.col_hover is None
    drag(workspace, (0.0, 0.0), (float(SIZE[0]), float(SIZE[1])))
    assert workspace.col_sel.empty
    workspace.set_tool(OPTIONS, LAYER, True)
    click(workspace, crate(workspace))
    assert workspace.col_sel.tris


def test_alt_drag_orbits(workspace: MapWorkspace) -> None:
    drag(workspace, (0.0, 0.0), (300.0, 190.0), Mod.ALT)
    assert workspace.selection.empty and workspace.tools.box is None


def test_move(workspace: MapWorkspace) -> None:
    assert (
        workspace.scene is not None
        and workspace.session is not None
        and workspace.viewport is not None
    )
    pick_crate(workspace, MOVE)
    start = workspace.selection.centroid(workspace.scene)
    _, start_point = arm(workspace, (1, 0, 0))
    assert hit(
        workspace.viewport.camera, SIZE, workspace.tools.pose(), "translate", *start_point
    ) == Handle("axis", 0)
    _, end_point = arm(workspace, (1, 0, 0), 1.7)
    assert workspace.pointer(pointer_event("press", start_point)) == Gesture.ALL
    workspace.pointer(pointer_event("move", end_point))
    assert workspace.session.previewing and workspace.tools.dragging
    rec = Recorder(SIZE)
    workspace.paint(rec)
    assert "polygon" in rec.kinds() and any(text.startswith("X ") for text in rec.texts())
    workspace.pointer(pointer_event("release", end_point))
    workspace.frame(0.0)
    assert len(workspace.session.ops) == 1 and not workspace.session.previewing
    moved = workspace.selection.centroid(workspace.scene) - start
    assert moved[0] > 100.0 and abs(moved[1]) < 1.0 and abs(moved[2]) < 1.0
    assert workspace.session.ops[0]["by"][0] == pytest.approx(moved[0], abs=1.0)
    assert "applied: group 1: moved by" in workspace.message and workspace.document.dirty
    assert np.allclose(workspace.tools.pose()[:3, 3], workspace.selection.centroid(workspace.scene))
    workspace.document.undo()
    workspace.refresh()
    workspace.frame(0.0)
    assert not workspace.session.ops and np.allclose(
        workspace.selection.centroid(workspace.scene), start, atol=1.0
    )
    assert "applied" not in workspace.message


def test_snap(workspace: MapWorkspace) -> None:
    assert workspace.session is not None
    pick_crate(workspace, MOVE)
    workspace.set_tool(OPTIONS, SNAP, True)
    _, start_point = arm(workspace, (1, 0, 0))
    _, end_point = arm(workspace, (1, 0, 0), 1.33)
    drag(workspace, start_point, end_point)
    shift = workspace.session.ops[0]["by"][0]
    assert shift != 0 and shift % 50.0 == pytest.approx(0.0, abs=1e-6)


def test_rotate(workspace: MapWorkspace) -> None:
    assert workspace.session is not None
    pick_crate(workspace, ROTATE)
    root_half = 1 / np.sqrt(2)
    _, start_point = arm(workspace, (root_half, 0, root_half), 1.0)
    _, end_point = arm(workspace, (root_half, 0, -root_half), 1.0)
    drag(workspace, start_point, end_point)
    assert abs(workspace.session.ops[0]["rotate"][1]) == pytest.approx(90.0, abs=2.0)


def test_scale(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    pick_crate(workspace, SCALE)
    low, high = workspace.selection.bounds(workspace.scene)
    _, start_point = arm(workspace, (1, 0, 0), 1.0)
    _, end_point = arm(workspace, (1, 0, 0), 2.0)
    drag(workspace, start_point, end_point)
    assert workspace.session.ops[0]["scale"][0] == pytest.approx(2.0, abs=0.05)
    lo2, hi2 = workspace.selection.bounds(workspace.scene)
    assert (hi2 - lo2)[0] == pytest.approx(2 * (high - low)[0], rel=0.05)


def test_turn_is_kept(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    pick_crate(workspace, ROTATE)
    root_half = 1 / np.sqrt(2)
    _, start_point = arm(workspace, (root_half, 0, root_half), 1.0)
    _, end_point = arm(workspace, (root_half, 0, -root_half), 1.0)
    drag(workspace, start_point, end_point)
    turn = workspace.tools.pose()[:3, :3]
    assert abs(turn[2, 0]) == pytest.approx(1.0, abs=0.05)  # local x now runs along world z
    workspace.set_tool(TOOL, SCALE)
    _, start_point = arm(workspace, turn[:, 0], 1.0)
    _, end_point = arm(workspace, turn[:, 0], 2.0)
    assert workspace.viewport is not None
    assert hit(
        workspace.viewport.camera, SIZE, workspace.tools.pose(), "scale", *start_point
    ) == Handle("axis", 0)
    drag(workspace, start_point, end_point)
    assert workspace.session.ops[-1]["scale"] == pytest.approx([1.0, 1.0, 2.0], abs=0.05)
    assert np.allclose(workspace.tools.pose()[:3, :3], turn)
    workspace.document.undo()
    workspace.refresh()
    assert np.allclose(workspace.tools.pose()[:3, :3], np.eye(3))


def test_new_selection_is_unturned(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    pick_crate(workspace, MOVE)
    workspace.apply_numeric((0, 0, 0), (0, 90, 0), (1, 1, 1))
    workspace.frame(0.0)
    assert not np.allclose(workspace.tools.pose()[:3, :3], np.eye(3))
    workspace.tools.select(Selection.object(workspace.scene, (0, 1), 0))
    assert np.allclose(workspace.tools.pose()[:3, :3], np.eye(3))


def test_collision_gizmo(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    workspace.set_tool(PICK, COLLISION)
    click(workspace, crate(workspace))
    before = workspace.scene.chunk(1).verts[workspace.col_sel.tris[0][1]].copy()
    workspace.set_tool(TOOL, MOVE)
    _, start_point = arm(workspace, (0, 0, 1))
    _, end_point = arm(workspace, (0, 0, 1), 1.5)
    drag(workspace, start_point, end_point)
    operation = workspace.session.ops[0]
    assert operation["op"] == "collision" and "verts" in operation
    after = workspace.scene.chunk(1).verts[operation["tri"]]
    assert (after[:, 2] - before[:, 2]).min() > 50.0


def test_escape(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None and workspace.session is not None
    pick_crate(workspace, MOVE)
    start = workspace.selection.centroid(workspace.scene)
    _, start_point = arm(workspace, (1, 0, 0))
    _, end_point = arm(workspace, (1, 0, 0), 1.7)
    workspace.pointer(pointer_event("press", start_point))
    workspace.pointer(pointer_event("move", end_point))
    assert workspace.key(Key("Escape"))
    assert not workspace.session.previewing and not workspace.tools.dragging
    assert workspace.pointer(pointer_event("release", end_point)) == Gesture.NONE
    workspace.frame(0.0)
    assert not workspace.session.ops and not workspace.selection.empty
    assert np.allclose(workspace.selection.centroid(workspace.scene), start)
    assert workspace.key(Key("Escape")) and workspace.selection.empty
    workspace.pointer(pointer_event("press", (1.0, 1.0)))
    workspace.set_tool(TOOL, "select")
    workspace.pointer(pointer_event("press", (1.0, 1.0)))
    workspace.pointer(pointer_event("move", (100.0, 100.0)))
    assert (
        workspace.tools.box is not None
        and workspace.key(Key("Escape"))
        and workspace.tools.box is None
    )


def test_keys(workspace: MapWorkspace) -> None:
    assert (
        workspace.scene is not None
        and workspace.session is not None
        and workspace.viewport is not None
    )
    pick_crate(workspace, "select")
    target = workspace.viewport.camera.target.copy()
    assert workspace.key(Key("F"))
    assert not np.allclose(workspace.viewport.camera.target, target)
    assert not workspace.key(Key("F", Mod.CTRL)) and not workspace.key(Key("Q"))
    assert workspace.key(Key("Delete"))
    assert workspace.session.ops[-1]["op"] == "clear" and workspace.selection.empty
    workspace.set_tool(PICK, COLLISION)
    click(workspace, crate(workspace))
    chunk, triangle = workspace.col_sel.tris[0]
    assert workspace.key(Key("Backspace"))
    assert not workspace.scene.chunk(chunk).alive[triangle]


def test_labels(workspace: MapWorkspace, game: Extracted, synth: Any) -> None:
    assert workspace.viewport is not None
    workspace.viewport.set_scene(synth.build(game))  # the one with exits and spheres
    workspace.viewport.camera.look("top")
    rec = Recorder(SIZE)
    workspace.paint(rec)
    texts = [call for call in rec.calls if call[0] == "text"]
    assert any("\u2192 Snowy base camp (st098)" in call[2] for call in texts)
    assert any("sphere 24" in call[2] for call in texts)
    exit_label = next(call for call in texts if "(st098)" in call[2])
    assert exit_label[3][:3] == pytest.approx((1.0, 0.55, 0.15))
    workspace.viewport.show_labels = False
    rec = Recorder(SIZE)
    workspace.paint(rec)
    assert rec.texts() == []


def test_hud_and_hint(workspace: MapWorkspace) -> None:
    assert workspace.hud() == "Pokke village (st139)"
    assert workspace.hint().startswith("Click an object to select it")
    pick_crate(workspace, MOVE)
    assert workspace.hint().startswith(
        "1 object in group 1: drag a handle to move it \u00b7 E rotate"
    )
    assert "Del remove" in workspace.hint()
    workspace.set_tool(PICK, COLLISION)
    assert workspace.hint().startswith("Click a collision triangle to move it")


def test_revert_opens_the_file_again(workspace: MapWorkspace, doc_dir: Path) -> None:
    move = {"op": "transform", "sub": 0, "group": 1, "vertices": [0, 1, 2], "by": [0, 9, 0]}
    document = MapDocument("d", 0, doc_dir)
    document.ensure_stage(139).ops.append(move)
    document.save()
    workspace.open(doc_dir)
    assert workspace.session is not None
    workspace.session.push([move])
    assert workspace.doc.dirty
    Studio([workspace]).revert()
    assert (
        not workspace.doc.dirty
        and workspace.session is not None
        and len(workspace.session.ops) == 1
    )


def test_open_and_reveal(workspace: MapWorkspace, doc_dir: Path) -> None:
    document = MapDocument("d", 0, doc_dir)
    document.ensure_stage(98).ops.extend(
        [
            {"op": "transform", "sub": 0, "group": 1, "vertices": [0, 1, 2], "by": [0, 9, 0]},
            {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"material": 10}},
        ]
    )
    document.save()
    workspace.open(doc_dir)
    assert (
        workspace.document.directory == doc_dir
        and workspace.scene is not None
        and workspace.scene.stage == 139
    )
    assert workspace.can_open(doc_dir / "map.toml") and not workspace.can_open(doc_dir / "a.pac")
    workspace.reveal((98, 0))
    assert workspace.scene.stage == 98 and workspace.selection.vertex_count == 3
    assert workspace.message.startswith("Snowy base camp (st098), edit 1: ")
    assert workspace.take_focus() == "Selection" and workspace.take_focus() is None
    workspace.reveal((98, 1))
    assert workspace.col_sel.tris == [(0, 1)] and workspace.tools.kind == COLLISION
    assert workspace.take_focus() == "Collision"
    workspace.reveal("nothing")
    assert workspace.scene.stage == 98


def test_point_tool(workspace: MapWorkspace) -> None:
    assert workspace.scene is not None
    workspace.set_tool(TOOL, POINT)
    assert "Click the ground" in workspace.hint() and not workspace.tools.gizmo_visible
    assert click(workspace, screen(workspace, (1200.0, 0.0, 1500.0))) == Gesture.NONE
    (new_point,) = workspace.doc.points
    assert new_point.stage == workspace.scene.stage and new_point.position == pytest.approx(
        (1200.0, 0.0, 1500.0), abs=5.0
    )
    assert (
        workspace.point == new_point.name
        and workspace.points_here() == [new_point]
        and workspace.doc.dirty
    )
    rec = Recorder(SIZE)
    workspace.paint(rec)
    assert new_point.name in rec.texts() and "circle" in rec.kinds()
    assert workspace.place_point(None) is None  # a click on nothing
    assert len(workspace.doc.points) == 1 and "no ground" in workspace.message
    assert workspace.edit_point(new_point.name, name="ledge", kind="climb") is None
    assert workspace.doc.point("ledge").heading == 0.0 and workspace.point == "ledge"
    assert workspace.edit_point("ledge", kind="point") is None
    assert workspace.doc.point("ledge").heading is None
    workspace.place_point((0.0, 0.0, 0.0))
    assert "already named" in (workspace.edit_point("point_1", name="ledge") or "")
    workspace.remove_point("ledge")
    assert [map_point.name for map_point in workspace.doc.points] == ["point_1"]
