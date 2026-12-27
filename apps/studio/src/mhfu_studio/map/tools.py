# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The viewport's tools: the toolbar's groups, hover, click and box select, the gizmo, and the
keys the window leaves to the view.

The gizmo's pose is the selection's turn at its centre: unturned when the selection is picked,
turned by each commit until another is picked or an undo. While a handle is dragged the session
previews `M = pose @ inv(pose0)`, a world matrix applied to its snapshot; the release commits
the same M.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from mhfu.stage import FLOOR_CHUNK
from mhfu_map_edit.edit import (
    COLLISION,
    FACE,
    GROUP,
    KINDS,
    OBJECT,
    CollisionSelection,
    EditError,
    Selection,
)
from mhfu_map_edit.pick import Hit, in_rect, pick, pick_collision
from mhfu_map_edit.scene import Array

from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.manipulator import Manipulation, Manipulator, Operation
from mhfu_studio.shell.overlay import Ink, Overlay
from mhfu_studio.shell.workspace import Gesture, Tool, ToolGroup

from .render.stage_mesh import HL_HOVER

if TYPE_CHECKING:
    from .workspace import MapWorkspace

SELECT, MOVE, ROTATE, SCALE, POINT = "select", "move", "rotate", "scale", "point"
TOOLS = (SELECT, MOVE, ROTATE, SCALE, POINT)
OPERATIONS: dict[str, Operation] = {MOVE: "translate", ROTATE: "rotate", SCALE: "scale"}
VERBS = {MOVE: "move", ROTATE: "turn", SCALE: "resize"}
SNAP, LOCAL, LAYER = "snap", "local", "collision layer"
TOOL, PICK, OPTIONS = "tool", "pick", "options"
CLICK_SLOP = 4.0
"""A press and release closer than this is a click, not a box."""
Box = tuple[float, float, float, float]


def turn_of(matrix: Array) -> Array:
    """The rotation nearest `matrix`'s linear part: its turn without its scale."""
    left_vectors, _, right_transposed = np.linalg.svd(np.asarray(matrix, np.float64)[:3, :3])
    if np.linalg.det(left_vectors @ right_transposed) < 0:
        left_vectors[:, -1] *= -1.0
    out: Array = left_vectors @ right_transposed
    return out


GROUPS = (
    ToolGroup(
        TOOL,
        "Tool",
        (
            Tool(
                SELECT, "Select", "Q", "ph.cursor",
                "Click picks what is under the pointer, shift-click adds or takes it away, and a"
                " drag selects everything inside a box. Alt-drag turns the camera.",
            ),
            Tool(
                MOVE, "Move", "W", "ph.arrows-out-cardinal",
                "Drag an arrow to move the selection along it, a square to move it flat in that"
                " plane, or the dot to slide it across the view. A click elsewhere still picks.",
            ),
            Tool(
                ROTATE, "Rotate", "E", "ph.arrow-clockwise",
                "Drag a coloured ring to turn the selection about that axis, or the outer ring"
                " to turn it about your line of sight.",
            ),
            Tool(
                SCALE, "Scale", "R", "ph.arrows-out",
                "Drag a box handle to stretch the selection along that axis, or the centre box"
                " to grow it (drag right) or shrink it (drag left) evenly.",
            ),
            Tool(
                POINT, "Point", "P", "ph.map-pin",
                "Click the ground to set a named point there, a place `mhfu rig goto` and"
                " `mhfu rig walk` take the hunter to. The Points panel names and edits it.",
            ),
        ),
    ),
    ToolGroup(
        PICK,
        "Pick",
        (
            Tool(
                GROUP, "Groups", "1", "ph.stack",
                "A click picks a whole group: every piece of the area drawn with one texture"
                " and colour.",
            ),
            Tool(
                OBJECT, "Objects", "2", "ph.cube",
                "A click picks one object: the connected piece of mesh under the pointer, such"
                " as a crate, a rock or a roof.",
            ),
            Tool(
                FACE, "Faces", "3", "ph.triangle",
                "A click picks single triangles of the mesh, for fine edits or to turn them into"
                " collision in the Collision panel.",
            ),
            Tool(
                COLLISION, "Collision", "4", "ph.wall",
                "Shows the invisible collision the hunter stands on, bumps into and climbs. A"
                " click picks its triangles, to make a wall climbable or to move it.",
            ),
        ),
    ),
    ToolGroup(
        OPTIONS,
        "Options",
        (
            Tool(
                SNAP, "Snap", "", "ph.magnet",
                "Gizmo drags move in whole steps: 50 units, 15 degrees, or a tenth of the size."
                " Turn it off to place things freely.",
            ),
            Tool(
                LOCAL, "Local", "", "ph.compass",
                "The gizmo's arrows and rings follow the selection's own turn, the sum of your"
                " rotations since you picked it, instead of the world's axes. Scaling always"
                " uses the selection's own axes.",
            ),
            Tool(
                LAYER, "Show collision", "C", "ph.eye",
                "Draws the invisible floors and walls over the mesh, coloured by what they do; the"
                " view names the colours. Picking Collision turns it on, and picking something"
                " else puts it back.",
            ),
        ),
        toggles=True,
    ),
)  # fmt: skip


class ViewportTools:
    def __init__(self, workspace: MapWorkspace) -> None:
        self.workspace = workspace
        self.tool = SELECT
        self.kind = OBJECT
        self.space_local = False
        self.snap = False
        self.snaps = {MOVE: 50.0, ROTATE: 15.0, SCALE: 0.1}
        self.hover: Hit | None = None
        self.col_hover: tuple[int, int] | None = None
        self.last_pick: Hit | None = None
        #: the rubber band being dragged, in view points
        self.box: Box | None = None
        self.manipulator = Manipulator()
        #: whether the collision showed before Pick > Collision turned it on; None outside it
        self._layer_was: bool | None = None
        self._press: tuple[float, float] | None = None
        self._pose: Array | None = None
        #: the selection's turn since it was picked: the gizmo's own axes
        self._turn: Array = np.eye(3)
        #: the pose a running drag started from; None when no drag runs
        self._pose0: Array | None = None

    @property
    def gizmo_visible(self) -> bool:
        if self.tool in (SELECT, POINT):
            return False
        if self.kind == COLLISION:
            return self.layer_shown and not self.workspace.col_sel.empty
        return not self.workspace.selection.empty

    @property
    def layer_shown(self) -> bool:
        viewport = self.workspace.viewport
        return viewport is not None and viewport.show_collision

    @property
    def dragging(self) -> bool:
        return self._pose0 is not None

    def pose(self) -> Array:
        """The gizmo's pose: the running drag's, else the selection's turn at its centre."""
        if self._pose is None:
            scene = self.workspace.scene
            assert scene is not None
            sel = self.workspace.col_sel if self.kind == COLLISION else self.workspace.selection
            pose = np.eye(4)
            pose[:3, :3] = self._turn
            pose[:3, 3] = sel.centroid(scene)
            self._pose = pose
        return self._pose

    # the toolbar

    def is_on(self, group: str, tool: str) -> bool:
        if group == TOOL:
            return self.tool == tool
        if group == PICK:
            return self.kind == tool
        return {SNAP: self.snap, LOCAL: self.space_local, LAYER: self.layer_shown}.get(tool, False)

    def choose(self, group: str, tool: str, enabled: bool = True) -> None:
        if group == TOOL:
            self.set_tool(tool)
        elif group == PICK:
            self.set_kind(tool)
        elif tool == SNAP:
            self.snap = enabled
        elif tool == LOCAL:
            self.space_local = enabled
        elif tool == LAYER:
            self.show_layer(enabled)

    def show_layer(self, enabled: bool) -> None:
        """The collision layer on or off, for good: picking another kind leaves it so."""
        self._layer_was = None
        self._show(enabled)

    def _show(self, enabled: bool) -> None:
        viewport = self.workspace.viewport
        if viewport is not None:
            if not enabled:
                self.end_gizmo()
                self._set_col_hover(None)
            viewport.show_collision = enabled

    def set_tool(self, tool: str) -> None:
        if tool in TOOLS and tool != self.tool:
            self.end_gizmo()
            self.tool = tool

    def set_kind(self, kind: str) -> None:
        if kind not in KINDS or kind == self.kind:
            return
        self.end_gizmo()
        self.kind = kind
        if kind == COLLISION:
            # the collision layer is what gets picked; the mesh selection is dropped
            self._layer_was = self.layer_shown
            self._show(True)
            self.workspace.set_selection(Selection(OBJECT))
        else:
            if self._layer_was is not None:
                self._show(self._layer_was)
                self._layer_was = None
            self.select_collision(CollisionSelection())
            self.select(Selection(kind))

    def select(self, sel: Selection) -> None:
        self.end_gizmo()
        self.workspace.set_selection(sel)

    def select_collision(self, sel: CollisionSelection) -> None:
        self.end_gizmo()
        self.workspace.set_collision_selection(sel)

    def clear(self) -> None:
        """Selects nothing of the current pick kind."""
        if self.kind == COLLISION:
            self.select_collision(CollisionSelection())
        else:
            self.select(Selection(self.kind))

    def hint(self) -> str:
        """What the mouse does now, for the HUD."""
        if self.tool == SELECT:
            return "click picks, shift adds, drag boxes; Alt-drag orbits, right-drag pans"
        if self.tool == POINT:
            return "click the ground to set a point; drag orbits, right-drag pans"
        verb = VERBS[self.tool]
        if self.gizmo_visible:
            return f"drag a handle to {verb}; drag elsewhere orbits, right-drag pans"
        return f"click something to {verb} it; drag orbits, right-drag pans"

    # input

    def pointer(self, event: Pointer) -> Gesture:
        """Hover, clicks, the box and the gizmo; returns the camera gestures they took."""
        workspace = self.workspace
        if workspace.viewport is None or workspace.scene is None or workspace.session is None:
            return Gesture.NONE
        if event.kind == "wheel":
            return Gesture.NONE
        if self.gizmo_visible:
            got = self._gizmo(event)
            if got.consumed or got.done or got.over:
                self._unhover()
                return got.consumed
        if event.kind == "leave":
            self._unhover()
        elif event.kind == "move":
            self._move(event)
        elif event.kind == "press" and event.button == Button.LEFT:
            if Mod.ALT in event.mods:
                return Gesture.NONE
            self._press = event.pos
            # a drag in the select tool is a box, not an orbit
            return Gesture.ORBIT if self.tool == SELECT else Gesture.NONE
        elif event.kind == "release" and event.button == Button.LEFT:
            self._release(event)
        return Gesture.NONE

    def key(self, event: Key) -> bool:
        workspace = self.workspace
        if workspace.scene is None or event.mods & (Mod.CTRL | Mod.ALT):
            return False
        if event.name == "Escape":
            if self.dragging:
                self.end_gizmo()
            elif self._press is not None:
                self._press = self.box = None
            else:
                self.clear()
            return True
        if event.name in ("Delete", "Backspace"):
            workspace.delete_selected()
            return True
        if event.name == "F":
            workspace.frame_selection()
            return True
        return False

    def paint(self, overlay: Overlay) -> None:
        """The gizmo and the rubber band."""
        viewport = self.workspace.viewport
        if viewport is None or self.workspace.scene is None:
            return
        if self.gizmo_visible:
            operation = OPERATIONS[self.tool]
            self.manipulator.paint(
                overlay,
                viewport.camera,
                overlay.size,
                self.pose(),
                operation,
                local=self.space_local,
            )
        if self.box is not None:
            left, top, right, bottom = self.box
            overlay.rect((left, top), (right, bottom), color=Ink.BOX)

    def _move(self, event: Pointer) -> None:
        if self.tool == POINT:
            return
        if self._press is not None and Button.LEFT in event.buttons and self.tool == SELECT:
            press_x, press_y = self._press
            if abs(event.x - press_x) > CLICK_SLOP or abs(event.y - press_y) > CLICK_SLOP:
                self.box = (press_x, press_y, event.x, event.y)
        if self.box is not None:
            self._unhover()
        else:
            self._hover(event.pos, event.size)

    def _release(self, event: Pointer) -> None:
        press, box = self._press, self.box
        self._press = self.box = None
        if press is None:
            return
        shift = Mod.SHIFT in event.mods
        if box is not None:
            self.box_select(box, event.size, shift)
        elif abs(event.x - press[0]) <= CLICK_SLOP and abs(event.y - press[1]) <= CLICK_SLOP:
            self.click(event.pos, event.size, shift)

    # picking

    def _visible_chunks(self) -> list[int]:
        """The chunks a pick may hit: none while the layer is hidden."""
        viewport, scene = self.workspace.viewport, self.workspace.scene
        assert viewport is not None and scene is not None
        col = viewport.collision
        if not viewport.show_collision:
            return []
        return [
            chunk.index
            for chunk in scene.collision
            if col is None or col.show_chunk.get(chunk.index, True)
        ]

    def _pick_col(self, origin: Array, direction: Array) -> tuple[int, int] | None:
        """The nearest visible collision triangle (chunk and class toggles honoured)."""
        viewport, scene = self.workspace.viewport, self.workspace.scene
        assert viewport is not None and scene is not None
        hit = pick_collision(scene, origin, direction, chunks=self._visible_chunks())
        if hit is None:
            return None
        klass = str(scene.chunk(hit[0]).klass[hit[1]])
        if viewport.collision is not None and not viewport.collision.show_class.get(klass, True):
            return None
        return hit[0], hit[1]

    def ground(self, origin: Array, direction: Array) -> tuple[float, float, float] | None:
        """Where the ray meets the walkable floor (the collision's floor chunk), else the
        drawn mesh; None for neither."""
        scene = self.workspace.scene
        assert scene is not None
        hit = pick_collision(scene, origin, direction, chunks=[FLOOR_CHUNK])
        if hit is not None:
            x, y, z = (
                np.asarray(origin, np.float64) + np.asarray(direction, np.float64) * hit[2]
            ).tolist()
            return x, y, z
        mesh = self._pick_mesh(origin, direction)
        if mesh is None:
            return None
        x, y, z = mesh.point.tolist()
        return x, y, z

    def _pick_mesh(self, origin: Array, direction: Array) -> Hit | None:
        viewport, scene = self.workspace.viewport, self.workspace.scene
        assert viewport is not None and scene is not None and viewport.mesh is not None
        hidden = [group.key for group in scene.groups if viewport.mesh.is_hidden(group.key)]
        return pick(scene, origin, direction, hidden=hidden, backdrop=viewport.mesh.show_backdrop)

    def _hover(self, mouse: tuple[float, float], size: tuple[int, int]) -> None:
        viewport = self.workspace.viewport
        assert viewport is not None
        origin, direction = viewport.camera.ray(mouse[0], mouse[1], size)
        if self.kind == COLLISION:
            self._set_hover(None)
            self._set_col_hover(self._pick_col(origin, direction))
            return
        self._set_col_hover(None)
        self._set_hover(self._pick_mesh(origin, direction))

    def _unhover(self) -> None:
        self._set_hover(None)
        self._set_col_hover(None)

    def _set_col_hover(self, pair: tuple[int, int] | None) -> None:
        if pair != self.col_hover:
            self.col_hover = pair
            viewport = self.workspace.viewport
            if viewport is not None and viewport.collision is not None:
                viewport.collision.hover(pair)

    def _part_of(self, hit: Hit) -> int:
        if self.kind == GROUP:
            return 0
        scene = self.workspace.scene
        assert scene is not None
        group = scene.group(*hit.key)
        if self.kind == FACE:
            return hit.face
        return int(group.components[group.triangles[hit.face][0]])

    def _set_hover(self, hit: Hit | None) -> None:
        old, self.hover = self.hover, hit
        same = (hit is None and old is None) or (
            hit is not None
            and old is not None
            and hit.key == old.key
            and self._part_of(hit) == self._part_of(old)
        )
        viewport, scene = self.workspace.viewport, self.workspace.scene
        if same or viewport is None or viewport.mesh is None or scene is None:
            return
        viewport.mesh.clear_highlight(HL_HOVER)
        if hit is not None:
            sel = Selection.from_pick(scene, self.kind, hit.key, hit.face)
            for key, ids in sel.vertices.items():
                viewport.mesh.highlight(key, ids, HL_HOVER, replace=False)

    def click(self, mouse: tuple[float, float], size: tuple[int, int], shift: bool) -> None:
        workspace = self.workspace
        viewport, scene = workspace.viewport, workspace.scene
        assert viewport is not None and scene is not None
        origin, direction = viewport.camera.ray(mouse[0], mouse[1], size)
        if self.tool == POINT:
            workspace.place_point(self.ground(origin, direction))
            return
        if self.kind == COLLISION:
            pair = self._pick_col(origin, direction)
            if pair is None:
                if not shift:
                    self.select_collision(CollisionSelection())
            elif shift:
                self.select_collision(workspace.col_sel.toggle(pair))
            else:
                self.select_collision(CollisionSelection([pair]))
            return
        hit = self._pick_mesh(origin, direction)
        self.last_pick = hit
        if hit is None:
            if not shift:
                self.select(Selection(self.kind))
            return
        picked = Selection.from_pick(scene, self.kind, hit.key, hit.face)
        if shift and workspace.selection.kind == self.kind:
            self.select(workspace.selection.toggle(scene, picked))
        else:
            self.select(picked)

    def box_select(self, box: Box, size: tuple[int, int], shift: bool) -> None:
        workspace = self.workspace
        viewport, scene = workspace.viewport, workspace.scene
        assert viewport is not None and scene is not None and viewport.mesh is not None
        left, top, right, bottom = box
        if self.kind == COLLISION:
            got = list(workspace.col_sel.tris) if shift else []
            col = viewport.collision
            off = (
                [class_name for class_name, shown in col.show_class.items() if not shown]
                if col is not None
                else []
            )
            for chunk_index in self._visible_chunks():
                chunk = scene.chunk(chunk_index)
                if not chunk.triangle_count:
                    continue
                proj = viewport.camera.project(chunk.verts.reshape(-1, 3), size)
                inside = in_rect(proj, left, top, right, bottom).reshape(-1, 3).all(1) & chunk.alive
                inside &= ~np.isin(chunk.klass, off)
                got += [
                    (chunk_index, int(tri_index))
                    for tri_index in np.nonzero(inside)[0]
                    if (chunk_index, int(tri_index)) not in got
                ]
            self.select_collision(CollisionSelection(got))
            return
        keep = shift and workspace.selection.kind == self.kind
        out = workspace.selection if keep else Selection(self.kind)
        for group in scene.groups:
            if not group.vertex_count or viewport.mesh.is_hidden(group.key):
                continue
            if group.backdrop and not viewport.mesh.show_backdrop:
                continue
            inside = in_rect(
                viewport.camera.project(group.positions, size), left, top, right, bottom
            )
            if not inside.any():
                continue
            if self.kind == GROUP:
                out = out.add(Selection.group(scene, group.key))
            elif self.kind == OBJECT:
                for cid in np.unique(group.components[inside]):
                    out = out.add(Selection.object(scene, group.key, int(cid)))
            else:
                for face in np.nonzero(inside[group.triangles].all(1))[0]:
                    out = out.add(Selection.face(scene, group.key, int(face)))
        self.select(out)

    # the gizmo

    def _gizmo(self, event: Pointer) -> Manipulation:
        workspace = self.workspace
        viewport, sess = workspace.viewport, workspace.session
        assert viewport is not None and sess is not None
        snap = self.snaps[self.tool] if self.snap else None
        got = self.manipulator.pointer(
            event,
            viewport.camera,
            self.pose(),
            OPERATIONS[self.tool],
            local=self.space_local,
            snap=snap,
        )
        if got.using:
            self._pose = got.matrix
            if self._pose0 is None:  # the press that took a handle
                self._pose0 = got.matrix.copy()
                if self.kind == COLLISION:
                    sess.begin_collision(workspace.col_sel)
                else:
                    sess.begin(workspace.selection)
            else:
                sess.preview(got.matrix @ np.linalg.inv(self._pose0))
        elif got.done and self._pose0 is not None:
            pose0, self._pose0 = self._pose0, None
            try:
                ops = sess.commit(got.matrix @ np.linalg.inv(pose0), pose0[:3, 3])
            except EditError as error:
                ops, workspace.message = [], f"refused: {error}"
            if ops:
                self._turn = turn_of(got.matrix)
            workspace.after_commit(ops)
            self.follow()
        return got

    def end_gizmo(self) -> None:
        """Abandons a running drag; the selection goes back where it was."""
        if self._pose0 is not None:
            self.manipulator.cancel()
            sess = self.workspace.session
            if sess is not None and sess.previewing:
                sess.cancel()
            self._pose0 = None
        self.follow()

    def turned(self, matrix: Array) -> None:
        """The selection was turned by the world matrix `matrix` (a typed transform)."""
        self._turn = turn_of(matrix) @ self._turn
        self.follow()

    def follow(self) -> None:
        """The gizmo goes to the selection's centre, keeping its turn: after an edit."""
        if self._pose0 is None:
            self._pose = None

    def reseat(self) -> None:
        """The gizmo restarts unturned: a new selection, an undo or a redo."""
        if self._pose0 is None:
            self._turn = np.eye(3)
            self._pose = None
