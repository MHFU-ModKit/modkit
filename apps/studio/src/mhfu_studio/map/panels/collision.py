# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Collision panel: what collision shows and what is climbable, the selected triangles
(climbable, delete) and new collision; chunks, exact values and flags under More."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
from mhfu_map_edit.edit import COLLISION, CollisionSelection, count, triangle_name
from mhfu_map_edit.scene import CLASS_NAMES, CLASSES, MapScene
from PySide6.QtWidgets import QCheckBox, QSpinBox, QVBoxLayout, QWidget

from mhfu_studio.shell.camera import Bounds
from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

from ..render.overlays import CLASS_COLORS
from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

    from ..render.overlays import CollisionOverlay
    from ..workspace import MapWorkspace

CLASS_TIPS = {
    "floor": "Ground the hunter stands and walks on",
    "wall": "Walls and ceilings the hunter bumps into",
    "climb": "Walls the hunter can climb: material 9 or 10 on a near-vertical triangle",
    "sink": "Ground the hunter sinks into, such as deep snow or mud",
    "wade": "Ground the hunter wades through, such as shallow water",
}
CHUNKS = (("auto", "By slope"), ("0", "Walls (chunk 0)"), ("1", "Floor (chunk 1)"))
FLAG_FIELDS = ("surface", "material", "exclude")
FLAG_TIPS = (
    "Surface: which row of the area's surface table applies (sinking, sliding and the like)",
    "Material: the footstep sound and effects; 9 or 10 on a steep triangle makes it climbable",
    "Exclude: a bit mask; queries sharing a bit pass through the triangle",
)
FLAG_HI = (255, 255, 65535)
NEW_TIP = (
    "Added triangles need no room in the file: the game's collision grid links them one cell"
    " at a time."
)


def flags_of(fields: list[int]) -> dict[str, int]:
    return dict(zip(FLAG_FIELDS, fields, strict=True))


def _flag_boxes(group: str) -> list[QSpinBox]:
    """The surface, material and exclude fields, named `group.field`."""
    return [
        kit.integer(tip=tip, low=0, high=high, name=f"{group}.{field}")
        for field, tip, high in zip(FLAG_FIELDS, FLAG_TIPS, FLAG_HI, strict=True)
    ]


def _flag_form(boxes: list[QSpinBox]) -> kit.Form:
    form = kit.Form()
    for text, spin in zip(("Surface", "Material", "Exclude"), boxes, strict=True):
        form.row(text, spin)
    return form


SURFACE_NOTE = (
    "Vines (material 10) and rock (material 9) both let the hunter climb a near-vertical wall,"
    " once its area has loaded with the edit; Not climbable makes it plain again."
)


class SurfaceEdit(QWidget):
    """The surface buttons of the picked collision triangles: the one place that changes them,
    shown in the Selection and the Collision panels."""

    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace = workspace
        self.climb10 = kit.button(
            "Climbable: vines",
            tip="Makes the selected walls climbable like vines and ivy",
            on=studio.act("climbable", lambda: self.climb(True, 10)),
            name="climb10",
        )
        self.climb9 = kit.button(
            "Climbable: rock",
            tip="Makes the selected walls climbable like a rock face",
            on=studio.act("climbable", lambda: self.climb(True, 9)),
            name="climb9",
        )
        self.unclimb = kit.button(
            "Not climbable",
            tip="Makes the selected triangles plain again",
            on=studio.act("not climbable", lambda: self.climb(False)),
            name="unclimb",
        )
        self.note = kit.label(SURFACE_NOTE, role="muted")
        self.fit = kit.label("")
        self.warn = kit.Alert()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(kit.row(self.climb10, self.climb9, stretch=True))
        lay.addWidget(kit.row(self.unclimb, stretch=True))
        lay.addWidget(self.fit)
        lay.addWidget(self.warn)
        lay.addWidget(self.note)

    def climb(self, enabled: bool, material: int = 10) -> None:
        workspace = self.workspace
        if workspace.session is None or workspace.col_sel.empty:
            return
        warnings = workspace.session.climb_warnings(workspace.col_sel.tris) if enabled else []
        workspace.perform(
            "climb",
            workspace.session.set_climbable,
            list(workspace.col_sel.tris),
            enabled,
            material,
        )
        if warnings:
            workspace.message += "   [!] " + warnings[0]

    def sync(self) -> None:
        """Shown with a collision pick; under the buttons, whether the hunter could climb it."""
        sel, session = self.workspace.col_sel, self.workspace.session
        self.setVisible(not sel.empty and session is not None)
        if sel.empty or session is None:
            return
        warnings = [plain(warning) for warning in session.climb_warnings(sel.tris)[:4]]
        self.warn.setText("\n".join(warnings))
        self.warn.setVisible(bool(warnings))
        slope = min(session.scene.chunk(chunk).slope(tri) for chunk, tri in sel.tris)
        self.fit.setText(f"Steep and tall enough to climb: {slope:.0f} degrees")
        self.fit.setVisible(not warnings)


class CollisionPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        page, lay = column(8)

        shown = kit.Section(
            "What is shown",
            tip="Which collision the view draws while Show collision (C) is on; edits nothing",
        )
        self.classes = {
            kind: kit.check(
                CLASS_NAMES[kind],
                name=f"show.{kind}",
                tip=CLASS_TIPS[kind],
                on=self._view(self._class_setter(kind)),
            )
            for kind in CLASSES
        }
        for kind, box in self.classes.items():
            box.setIcon(kit.swatch_icon(CLASS_COLORS[kind]))
        self.xray = kit.check(
            "X-ray",
            tip="Shows the collision through the scenery, so walls behind a hill show too",
            on=self._view(lambda viewport, checked: setattr(viewport, "collision_xray", checked)),
            name="xray",
        )
        for box in (*self.classes.values(), self.xray):
            shown.body.addWidget(box)
        self.climb_text = kit.label()
        self.frame_climb = kit.button(
            "Frame them",
            tip="Points the camera at every climbable wall of the area",
            on=studio.act("frame climbable", self._frame_climb),
            icon="ph.frame-corners",
            name="frame_climb",
        )
        self.select_climb = kit.button(
            "Select them",
            tip="Selects every climbable triangle, to inspect or change them below",
            on=studio.act("select climbable", self._select_climb),
            name="select_climb",
        )
        shown.body.addWidget(self.climb_text)
        shown.body.addWidget(kit.row(self.frame_climb, self.select_climb, stretch=True))
        lay.addWidget(shown)

        picked = kit.Section("Selected triangles", tip="The collision triangles you clicked")
        self.hint = kit.label(
            "Press 4, or pick Collision on the toolbar, to click collision triangles in the view.",
            role="muted",
        )
        self.what = kit.label(role="title")
        self.surface_edit = SurfaceEdit(workspace, studio)
        self.delete = kit.button(
            "Delete",
            tip="Removes the selected triangles: the hunter walks through where they were",
            on=studio.act("delete collision", self._delete),
            role="danger",
            icon="ph.trash",
            name="delete_triangles",
        )
        self.edit = QWidget()
        edit = QVBoxLayout(self.edit)
        edit.setContentsMargins(0, 0, 0, 0)
        edit.addWidget(self.surface_edit)
        edit.addWidget(kit.row(self.delete, stretch=True))
        for part in (self.hint, self.what, self.edit):
            picked.body.addWidget(part)
        lay.addWidget(picked)

        new = kit.Section("New collision", tip=NEW_TIP)
        self.box = kit.button(
            "Box collider",
            tip="A solid box around what is selected in the view, so the hunter cannot walk"
            " through it",
            on=studio.act("box collider", self._box),
            icon="ph.bounding-box",
            name="add_box",
        )
        self.inflate = kit.number(
            tip="Grows the box by this much on every side, in map units",
            low=0.0,
            step=10.0,
            name="inflate",
        )
        self.from_faces = kit.button(
            "Faces to collision",
            tip="Every face selected in the view (pick Faces, 3) becomes a collision triangle."
            " To make a rock face climbable: select its faces, then Climbable.",
            on=studio.act("faces to collision", self._from_faces),
            name="from_faces",
        )
        new.body.addWidget(kit.row(self.box, kit.label("grown by", role="muted"), self.inflate))
        new.body.addWidget(kit.row(self.from_faces, stretch=True))
        lay.addWidget(new)

        more = kit.More(
            tip="How collision draws, the selection's exact values, new collision's", name="more"
        )
        draws = kit.Section("How it draws", tip="Changes nothing in the map")
        self.chunk_box = QWidget()
        self.chunk_lay = QVBoxLayout(self.chunk_box)
        self.chunk_lay.setContentsMargins(0, 0, 0, 0)
        self.chunk_checks: dict[int, QCheckBox] = {}
        self.fill = kit.Slider(
            0.0,
            1.0,
            0.28,
            tip="How solid the collision's faces look",
            on=self._view(lambda viewport, value: setattr(viewport.collision, "fill_alpha", value)),
            name="fill",
        )
        self.edge = kit.Slider(
            0.0,
            1.0,
            0.55,
            tip="How solid the collision's edges look",
            on=self._view(lambda viewport, value: setattr(viewport.collision, "edge_alpha", value)),
            name="edge",
        )
        self.fill_on = kit.check(
            "Faces",
            tip="Draws the collision triangles filled",
            on=self._view(lambda viewport, checked: setattr(viewport, "collision_fill", checked)),
            name="fill_on",
        )
        self.edge_on = kit.check(
            "Edges",
            tip="Draws the collision triangles' edges",
            on=self._view(lambda viewport, checked: setattr(viewport, "collision_edges", checked)),
            name="edge_on",
        )
        looks = kit.Form()
        looks.layout_.addRow(self.fill_on, self.fill)
        looks.layout_.addRow(self.edge_on, self.edge)
        self.surface = kit.label(role="muted", selectable=True)
        for widget in (self.chunk_box, looks, self.surface):
            draws.body.addWidget(widget)
        #: what draws only while the layer shows
        self.filters: list[QWidget] = [*self.classes.values(), self.xray, self.chunk_box, looks]

        self.exact = kit.Section("The selection's values", tip="The selected triangles' numbers")
        self.info = kit.label(role="muted", selectable=True)
        self.corners = kit.Form()
        self.verts = [
            kit.Vec3(
                tip=f"Corner {index} of the triangle, in map units",
                step=10.0,
                name=f"corner.{index}",
            )
            for index in range(3)
        ]
        for index, corner_input in enumerate(self.verts):
            self.corners.row(f"Corner {index}", corner_input)
        self.apply_verts = kit.button(
            "Apply corners",
            tip="Moves the triangle's corners to these positions as one edit",
            on=studio.act("collision corners", self._apply_verts),
            name="apply_verts",
        )
        self.flip = kit.button(
            "Flip",
            tip="Swaps two corners so the triangle faces the other way; the game tells floors"
            " from walls by which side faces up",
            on=studio.act("flip collision", self._flip),
            icon="ph.swap",
            name="flip",
        )
        self.one = QWidget()
        one = QVBoxLayout(self.one)
        one.setContentsMargins(0, 0, 0, 0)
        one.addWidget(self.corners)
        one.addWidget(kit.row(self.apply_verts, self.flip, stretch=True))
        self.flags = _flag_boxes("selection")
        self.apply_flags = kit.button(
            "Apply flags",
            tip="Gives every selected triangle these surface, material and exclude values",
            on=studio.act("collision flags", self._apply_flags),
            name="apply_flags",
        )
        for widget in (self.info, self.one, _flag_form(self.flags), kit.row(self.apply_flags)):
            self.exact.body.addWidget(widget)

        values = kit.Section("New collision's values", tip=NEW_TIP)
        self.add_chunk = kit.choice(
            CHUNKS,
            tip="Where new triangles go: the floor chunk (what the hunter stands on), the wall"
            " chunk (what he walks into), or sorted by their slope",
            on=lambda _: None,
            name="add_chunk",
        )
        self.add_flags = _flag_boxes("new")
        chunk = kit.Form()
        chunk.row("Chunk", self.add_chunk)
        for widget in (chunk, _flag_form(self.add_flags)):
            values.body.addWidget(widget)
        for part in (draws, self.exact, values):
            more.body.addWidget(part)
        lay.addWidget(more)
        lay.addStretch(1)
        self.gate = self.gated(page, "see and edit its collision")
        self._scene: MapScene | None = None
        self._seed: tuple[object, ...] | None = None

    # view settings

    def _view(self, callback: Callable[..., object]) -> Callable[[object], None]:
        """A control's slot that changes how the view draws the collision."""

        def run(value: object) -> None:
            viewport = self.workspace.viewport

            def apply() -> None:
                if viewport is not None and viewport.collision is not None:
                    callback(viewport, value)

            self.studio.act("collision view", apply)()

        return run

    @staticmethod
    def _class_setter(kind: str) -> Callable[..., None]:
        def set_class(viewport: object, enabled: bool) -> None:
            col: CollisionOverlay = viewport.collision  # type: ignore[attr-defined]
            col.set_class(kind, enabled)

        return set_class

    def _chunk(self, index: int) -> Callable[[bool], None]:
        return self._view(
            lambda viewport, checked: viewport.collision.show_chunk.__setitem__(index, checked)
        )

    def _frame_climb(self) -> None:
        scene, viewport = self.workspace.scene, self.workspace.viewport
        if scene is not None and viewport is not None and scene.climbable():
            pts = np.concatenate(
                [
                    scene.chunk(chunk_index).verts[tri_index]
                    for chunk_index, tri_index in scene.climbable()
                ]
            )
            viewport.camera.frame(Bounds.from_points(pts))

    def _select_climb(self) -> None:
        scene = self.workspace.scene
        if scene is not None:
            self.workspace.tools.set_kind(COLLISION)
            self.workspace.tools.select_collision(CollisionSelection(list(scene.climbable())))

    # edits

    def _apply_verts(self) -> None:
        workspace = self.workspace
        if workspace.session is not None and len(workspace.col_sel) == 1:
            chunk_index, tri_index = workspace.col_sel.tris[0]
            verts = [corner.value() for corner in self.verts]
            workspace.perform(
                "collision", workspace.session.collision_set, chunk_index, [tri_index], verts=verts
            )

    def _flip(self) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        if workspace.session is not None and scene is not None and len(workspace.col_sel) == 1:
            chunk_index, tri_index = workspace.col_sel.tris[0]
            corners = scene.chunk(chunk_index).verts[tri_index]
            flipped = [corners[0].tolist(), corners[2].tolist(), corners[1].tolist()]
            workspace.perform(
                "collision",
                workspace.session.collision_set,
                chunk_index,
                [tri_index],
                verts=flipped,
            )

    def _apply_flags(self) -> None:
        workspace = self.workspace
        if workspace.session is None:
            return
        flag_values = flags_of([spin.value() for spin in self.flags])
        for chunk_index, tri_indices in workspace.col_sel.by_chunk().items():
            workspace.perform(
                "collision",
                workspace.session.collision_set,
                chunk_index,
                tri_indices,
                flags=flag_values,
            )

    def _delete(self) -> None:
        workspace = self.workspace
        if workspace.session is not None and not workspace.col_sel.empty:
            workspace.perform(
                "delete", workspace.session.collision_delete, list(workspace.col_sel.tris)
            )

    def _new_args(self) -> tuple[dict[str, int], int | None]:
        chunk_data = self.add_chunk.currentData()
        chunk = None if chunk_data in (None, "auto") else int(chunk_data)
        return flags_of([spin.value() for spin in self.add_flags]), chunk

    def _from_faces(self) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        if workspace.session is None or scene is None or workspace.selection.empty:
            return
        tris = [
            scene.group(*key).positions[scene.group(*key).triangles[face]].tolist()
            for key, faces in workspace.selection.faces(scene).items()
            for face in faces
        ]
        flag_values, chunk = self._new_args()
        workspace.perform(
            "collision", workspace.session.collision_add, tris, flags=flag_values, chunk=chunk
        )

    def _box(self) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        if workspace.session is None or scene is None or workspace.selection.empty:
            return
        low, high = workspace.selection.bounds(scene)
        flag_values, chunk = self._new_args()
        workspace.perform(
            "collision",
            workspace.session.collision_box,
            low.tolist(),
            high.tolist(),
            flags=flag_values,
            chunk=chunk,
            inflate=self.inflate.value(),
        )

    # sync

    def sync(self) -> None:
        workspace = self.workspace
        if not self.gate.check(workspace):
            return
        scene, viewport = workspace.scene, workspace.viewport
        if scene is None or viewport is None or viewport.collision is None:
            self.gate.need("No view yet", "The collision shows here once the 3D view is up.")
            return
        col = viewport.collision
        if scene is not self._scene:
            self._scene = scene
            self._build_chunks(scene)
        for widget in self.filters:
            widget.setEnabled(viewport.show_collision)
        for chunk in scene.collision:
            box = self.chunk_checks[chunk.index]
            box.setText(
                f"Chunk {chunk.index}: {'floor' if chunk.index == 1 else 'walls and ceilings'},"
                f" {chunk.triangle_count} triangles"
            )
            kit.put(box, col.show_chunk.get(chunk.index, True))
        for kind, box in self.classes.items():
            class_count = sum(
                int(((chunk.klass == kind) & chunk.alive).sum()) for chunk in scene.collision
            )
            box.setText(f"{CLASS_NAMES[kind]}  ({class_count})")
            kit.put(box, col.show_class.get(kind, True))
        self.fill.set(col.fill_alpha)
        self.edge.set(col.edge_alpha)
        for box, enabled in (
            (self.xray, viewport.collision_xray),
            (self.fill_on, viewport.collision_fill),
            (self.edge_on, viewport.collision_edges),
        ):
            kit.put(box, enabled)
        climb = scene.climbable()
        self.climb_text.setText(
            count(len(climb), "climbable triangle") if climb else "No climbable wall in this area"
        )
        self.frame_climb.setEnabled(bool(climb))
        self.select_climb.setEnabled(bool(climb))
        table = scene.surface_table
        self.surface.setText(
            "Surface table: " + " ".join(f"0x{value:02X}" for value in table) if table else ""
        )
        self.surface.setVisible(bool(table))
        self._sync_picked(scene)
        mesh = workspace.selection
        class_count = mesh.face_count(scene) if not mesh.empty else 0
        self.from_faces.setText(
            f"Turn {count(class_count, 'selected face')} into collision"
            if class_count
            else "Faces to collision"
        )
        self.from_faces.setEnabled(class_count > 0)
        self.box.setEnabled(not mesh.empty)

    def _build_chunks(self, scene: MapScene) -> None:
        for box in self.chunk_checks.values():
            self.chunk_lay.removeWidget(box)
            box.deleteLater()
        self.chunk_checks = {}
        for chunk in scene.collision:
            box = kit.check(
                f"Chunk {chunk.index}",
                tip="Shows or hides this chunk: 1 is the floor, 0 the walls and ceilings. The game"
                f" looks its triangles up in a grid of {chunk.grid[0]} x {chunk.grid[1]} cells,"
                f" {chunk.cell[0]} units wide.",
                on=self._chunk(chunk.index),
                name=f"chunk.{chunk.index}",
            )
            self.chunk_checks[chunk.index] = box
            self.chunk_lay.addWidget(box)

    def _sync_picked(self, scene: MapScene) -> None:
        workspace = self.workspace
        sel = workspace.col_sel
        assert workspace.session is not None
        self.hint.setVisible(workspace.tools.kind != COLLISION)
        self.what.setText(sel.describe(scene))
        self.edit.setVisible(not sel.empty)
        self.surface_edit.sync()
        self.exact.setVisible(not sel.empty)
        self.one.setVisible(len(sel) == 1)
        if sel.empty:
            self.info.setText("")
            return
        chunk_index, tri_index = sel.tris[0]
        chunk = scene.chunk(chunk_index)
        if len(sel) == 1:
            normal = chunk.normals[tri_index]
            added = "" if tri_index < chunk.shipped_count else " (added)"
            upright = (
                "near-vertical"
                if chunk.vertical(tri_index)
                else f"flat (|n.y| {abs(normal[1]):.2f})"
            )
            height = float(chunk.verts[tri_index][:, 1].max() - chunk.verts[tri_index][:, 1].min())
            self.info.setText(
                f"{triangle_name(chunk_index, tri_index)}{added}: "
                f"{CLASS_NAMES[str(chunk.klass[tri_index])]}\n"
                f"normal ({normal[0]:.2f} {normal[1]:.2f} {normal[2]:.2f}), plane "
                f"{chunk.plane_offsets[tri_index]:.0f}\n"
                f"{upright}, {height:.0f} tall, cells {chunk.cells_of(tri_index)[:8]}"
            )
        else:
            mats = sorted(
                {
                    int(scene.chunk(chunk_index).material[tri_index])
                    for chunk_index, tri_index in sel.tris
                }
            )
            self.info.setText(f"{len(sel)} triangles; materials {mats}")
        flags = [
            int(chunk.surface_id[tri_index]),
            int(chunk.material[tri_index]),
            int(chunk.exclude[tri_index]),
        ]
        seed = (tuple(sel.tris), tuple(flags), chunk.verts[tri_index].tobytes())
        if seed != self._seed:
            self._seed = seed
            for spin, value in zip(self.flags, flags, strict=True):
                kit.put(spin, value)
            for vec, row in zip(self.verts, chunk.verts[tri_index], strict=True):
                vec.set([float(x) for x in row])
