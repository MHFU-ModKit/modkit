# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Groups panel: every group of the area, and the texture and colour of the picked one;
the totals, the far backdrop and a group's exact place under More."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mhfu_map_edit.edit import GROUP, Selection, count
from mhfu_map_edit.scene import Key, MeshGroup, group_name
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView

from mhfu_studio.shell.camera import Bounds
from mhfu_studio.ui import kit

from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

COLUMNS = ("Group", "Texture", "Triangles", "Objects")
BUDGET_TIP = (
    "What the area can be made to draw: added shapes ride on the drawing slots each group"
    " already has."
)


def rgba_of(word: int) -> list[int]:
    """A material colour word (red in the low byte) as four bytes."""
    return list(word.to_bytes(4, "little"))


class GroupsPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        self.show_backdrop = True
        page, lay = column(8)
        self.summary = kit.label(role="muted")
        self.summary.setToolTip(BUDGET_TIP)
        self.backdrop = kit.check(
            "List the far backdrop",
            tip="Also lists the groups of the sky and far terrain, which sit outside the"
            " playable area",
            on=studio.act("list backdrop", self._toggle_backdrop),
            checked=True,
            name="backdrop",
        )
        self.table = kit.Table(
            COLUMNS,
            tip="Every group: click one to select it in the view, click it again to let go,"
            " double-click to point the camera at it.",
            name="groups_table",
        )
        self.table.setMinimumHeight(220)
        head = self.table.horizontalHeader()  # the name gives way, the numbers stay whole
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.picked.connect(self._pick)
        self.table.cellDoubleClicked.connect(self._double)
        self.frame = kit.button(
            "Frame",
            tip="Points the camera at the picked group",
            on=studio.act("frame group", self._frame),
            icon="ph.frame-corners",
            name="frame_group",
        )
        self.hide_button = kit.button(
            "Hide",
            tip="Hides or shows the picked group in the view, to see and click what is behind"
            " it; the map itself does not change",
            on=studio.act("hide group", self._hide),
            icon="ph.eye-slash",
            name="hide_button",
        )
        self.show_all = kit.button(
            "Show all",
            tip="Shows every group you hid",
            on=studio.act("show all groups", self._show_all),
            icon="ph.eye",
            name="show_all",
        )
        self.hint = kit.label(role="muted")
        lay.addWidget(self.table)
        lay.addWidget(kit.row(self.frame, self.hide_button, self.show_all, stretch=True))
        lay.addWidget(self.hint)

        self.material = kit.Section(
            "Texture and colour",
            tip="What the picked group is drawn with; the game reads it when the area loads",
        )
        form = kit.Form()
        self.slot = kit.choice(
            [], tip="The texture slot the group draws with", on=lambda _: None, name="slot"
        )
        self.rgba = [
            kit.integer(
                tip=f"The colour's {name}, 0 to 255", low=0, high=255, name=f"channel.{name}"
            )
            for name in ("red", "green", "blue", "alpha")
        ]
        form.row("Texture", self.slot)
        form.row("Colour", kit.row(*self.rgba, spacing=4))
        self.shared = kit.Alert()
        self.apply = kit.button(
            "Apply material",
            tip="Writes the texture slot and colour into the group's material as one edit",
            on=studio.act("material", self._apply),
            role="primary",
            name="apply",
        )
        self.unresolved = kit.label(
            "This group's material cannot be found in the model, so it cannot be edited.",
            role="muted",
        )
        for part in (form, self.shared, kit.row(self.apply, stretch=True), self.unresolved):
            self.material.body.addWidget(part)
        lay.addWidget(self.material)

        more = kit.More(
            tip="The area's totals, the backdrop's groups and the picked one's place", name="more"
        )
        self.details = kit.label(role="muted", selectable=True)
        for widget in (self.summary, self.backdrop, self.details):
            more.body.addWidget(widget)
        lay.addWidget(more)
        lay.addStretch(1)
        self.gate = self.gated(page, "see its groups")
        #: the material fields were filled from (group, texture, colour word)
        self._seed: tuple[Key, int | None, int] | None = None

    def picked(self) -> Key | None:
        """The group the details and the material editor show."""
        workspace = self.workspace
        if workspace.selected_group is not None:
            return workspace.selected_group
        if len(workspace.selection.vertices) == 1:
            return next(iter(workspace.selection.vertices))
        return None

    def _toggle_backdrop(self) -> None:
        self.show_backdrop = self.backdrop.isChecked()

    def _pick(self, key: object) -> None:
        if not isinstance(key, tuple):
            return
        workspace = self.workspace

        def run() -> None:
            scene = workspace.scene
            if scene is not None:
                again = workspace.selected_group == key
                workspace.tools.select(Selection(GROUP) if again else Selection.group(scene, key))

        self.studio.act("select group", run)()

    def _double(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        key = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if isinstance(key, tuple):
            self.studio.act("frame group", lambda: self._frame(key))()

    def _frame(self, key: Key | None = None) -> None:
        workspace, key = self.workspace, key or self.picked()
        if workspace.viewport is not None and workspace.scene is not None and key is not None:
            workspace.viewport.camera.frame(
                Bounds.from_points(workspace.scene.group(*key).positions)
            )

    def _hide(self) -> None:
        mesh, key = self.workspace.viewport.mesh if self.workspace.viewport else None, self.picked()
        if mesh is not None and key is not None:
            mesh.hide_group(key, not mesh.is_hidden(key))

    def _show_all(self) -> None:
        mesh, scene = (
            self.workspace.viewport.mesh if self.workspace.viewport else None,
            self.workspace.scene,
        )
        if mesh is not None and scene is not None:
            for group in scene.groups:
                mesh.hide_group(group.key, False)

    def _apply(self) -> None:
        workspace, key = self.workspace, self.picked()
        scene, sess = workspace.scene, workspace.session
        if key is None or scene is None or sess is None:
            return
        group = scene.group(*key)
        if group.material is None:
            return
        mat = scene.materials[group.sub][group.material]
        rgba = [spin.value() for spin in self.rgba]
        slot = self.slot.currentData()
        texture = int(slot) if slot is not None else None
        workspace.perform(
            "material",
            sess.set_material,
            key,
            texture=texture if texture != group.texture else None,
            rgba=rgba if rgba != rgba_of(mat.color) else None,
        )

    def sync(self) -> None:
        workspace = self.workspace
        if not self.gate.check(workspace):
            return
        scene, viewport = workspace.scene, workspace.viewport
        if viewport is None or viewport.mesh is None or scene is None:
            self.gate.need("No view yet", "The area shows here once the 3D view is up.")
            return
        mesh = viewport.mesh
        terrain, props = scene.terrain, scene.props
        budget = sum(group.budget.triangles for group in scene.groups)
        self.summary.setText(
            f"Model: {count(len(terrain), 'group')}, "
            f"{count(sum(group.face_count for group in terrain), 'triangle')}."
            f" Second model: {count(len(props), 'group')},"
            f" {count(sum(group.face_count for group in props), 'triangle')}.\nCan draw {budget} "
            "triangles."
        )
        kit.put(self.backdrop, self.show_backdrop)
        shown = [group for group in scene.groups if self.show_backdrop or not group.backdrop]
        rows = [_row(group, mesh.is_hidden(group.key)) for group in shown]
        self.table.set_rows(rows, [group.key for group in shown], tips=[row[0] for row in rows])
        key = self.picked()
        self.table.select_data(key)
        self.frame.setEnabled(key is not None)
        self.hide_button.setEnabled(key is not None)
        hidden = key is not None and mesh.is_hidden(key)
        self.hide_button.setText("Show" if hidden else "Hide")
        self.show_all.setEnabled(any(mesh.is_hidden(group.key) for group in scene.groups))
        self.material.setVisible(key is not None)
        self.hint.setVisible(key is None)
        self.details.setVisible(key is not None)
        if key is None:
            self.hint.setText("Click a group in the list, or pick Groups (1) and click the view.")
            return
        group = scene.group(*key)
        low, high = group.bounds()
        tex = "none" if group.untextured else group.texture
        self.details.setText(
            f"{group.label}: material {group.material}, texture slot {tex},"
            f" {count(group.component_count, 'object')}.\nx {low[0]:.0f}..{high[0]:.0f}"
            f"  y {low[1]:.0f}..{high[1]:.0f}  z {low[2]:.0f}..{high[2]:.0f}"
        )
        self._sync_material(group)

    def _sync_material(self, group: MeshGroup) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        assert scene is not None and workspace.session is not None
        editable = group.material is not None
        for widget in (self.slot, *self.rgba, self.apply):
            widget.setEnabled(editable)
        self.unresolved.setVisible(not editable)
        slots = [
            (str(texture.index), f"slot {texture.index} ({texture.width} x {texture.height})")
            for texture in scene.textures
        ]
        kit.refill(self.slot, slots)
        if group.material is None:
            self.shared.setVisible(False)
            return
        color = scene.materials[group.sub][group.material].color
        seed = (group.key, group.texture, color)
        if seed != self._seed:
            self._seed = seed
            kit.refill(self.slot, slots, str(group.texture if group.texture is not None else 0))
            for box, value in zip(self.rgba, rgba_of(color), strict=True):
                kit.put(box, value)
        sharers = workspace.session.material_sharers(group.key)
        names = ", ".join(group_name(key) for key in sharers)
        self.shared.setText(f"Shared with {names}: they change too." if sharers else "")
        self.shared.setVisible(bool(sharers))


def _row(group: MeshGroup, hidden: bool) -> list[str]:
    name = group.label + (" (far)" if group.backdrop else "") + (" (hidden)" if hidden else "")
    tex = "none" if group.untextured else ("?" if group.texture is None else str(group.texture))
    return [name, tex, str(group.face_count), str(group.component_count)]
