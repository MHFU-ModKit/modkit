# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Selection panel: what is selected, a typed transform, remove, and the area's edits;
sizes, groups and the space left to draw under More. Undo and Redo are the Edit menu's."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mhfu_map_edit import ops
from mhfu_map_edit.edit import COLLISION, count, describe_op
from mhfu_map_edit.scene import group_name
from PySide6.QtCore import Qt

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import findings, kit

from .collision import SurfaceEdit
from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_map_edit.edit import EditSession
    from mhfu_map_edit.scene import MapScene

    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

#: the selected groups listed by name before "and N more"
SHOWN_GROUPS = 6
REMOVE_TIP = (
    "Clears the selected objects: they stop drawing, and their drawing slots are free for the"
    " Add panel to fill."
)
HINT = (
    "Click something in the view to select it. Shift-click adds; in the Select tool a drag takes"
    " everything in a box."
)
CLIMB_HINT = f"{HINT} To make a wall climbable, choose Pick: Collision first."
COLLISION_HINT = f"{HINT} A wall you pick can be made climbable here."
BUDGET_TIP = (
    "An area draws only what its drawing slots already hold; removing an object frees slots,"
    " adding fills them. Moving, turning and scaling cost nothing."
)


class SelectionPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        page, lay = column(8)
        self.what = kit.label(role="title")
        self.hint = kit.label(CLIMB_HINT, role="muted")
        self.frame = kit.button(
            "Frame",
            tip="Points the camera at the selection (F in the view)",
            on=studio.act("frame", workspace.frame_selection),
            icon="ph.frame-corners",
            name="frame_selection",
        )
        self.clear = kit.button(
            "Clear",
            tip="Selects nothing (Esc in the view)",
            on=studio.act("clear selection", workspace.tools.clear),
            icon="ph.selection-slash",
            name="clear_selection",
        )
        for widget in (self.what, self.hint):
            lay.addWidget(widget)
        lay.addWidget(kit.row(self.frame, self.clear, stretch=True))
        self.surface = SurfaceEdit(workspace, studio)
        lay.addWidget(self.surface)

        self.transform = kit.Section(
            "Move, rotate or scale",
            tip="Typed amounts about the selection's centre, applied as one edit",
        )
        form = kit.Form()
        self.shift = kit.Vec3(
            tip="How far to move the selection, in map units", step=10.0, name="shift"
        )
        self.turn = kit.Vec3(
            tip="Degrees to turn the selection about its centre", step=5.0, name="turn_degrees"
        )
        self.factor = kit.Vec3(
            (1.0, 1.0, 1.0),
            tip="Size factor about the centre; 1 keeps the size, 2 doubles it",
            step=0.05,
            decimals=3,
            name="factor",
        )
        form.row("Move by", self.shift)
        form.row("Rotate", self.turn)
        form.row("Scale", self.factor)
        apply = kit.button(
            "Apply",
            tip="Moves, turns and scales the selection by these amounts as one edit",
            on=studio.act("transform", self._apply),
            role="primary",
            name="apply",
        )
        reset = kit.button(
            "Reset fields", tip="Puts the fields back to no change", on=self._reset, name="reset"
        )
        self.transform.body.addWidget(form)
        self.transform.body.addWidget(kit.row(apply, reset, stretch=True))
        lay.addWidget(self.transform)

        self.remove = kit.button(
            "Remove",
            tip=f"{REMOVE_TIP} (Delete in the view)",
            on=studio.act("remove", lambda: workspace.remove_selected(solid=False)),
            role="danger",
            icon="ph.trash",
            name="remove",
        )
        self.remove_solid = kit.button(
            "Remove + collision",
            tip="Removes the objects and the invisible collision inside their box, so the"
            " hunter can walk where they stood.",
            on=studio.act("remove with collision", lambda: workspace.remove_selected(solid=True)),
            role="danger",
            name="remove_solid",
        )
        lay.addWidget(kit.row(self.remove, self.remove_solid, stretch=True))
        self.range = kit.Alert()
        lay.addWidget(self.range)

        edits = kit.Section(
            "Edits", tip="This area's edits, newest first. Undo and Redo are in the Edit menu."
        )
        self.count = kit.label(role="muted")
        self.ops = kit.Items(
            tip="Every edit to this area, newest first; Undo takes back the top one",
            empty="No edits to this area yet",
            name="ops",
        )
        self.ops.setMinimumHeight(140)
        self.warnings = kit.Alert()
        for part in (self.count, self.ops, self.warnings):
            edits.body.addWidget(part)
        lay.addWidget(edits)

        more = kit.More(
            tip="The selection's size and groups, and the area's space left to draw", name="more"
        )
        self.stats = kit.label(role="muted", selectable=True)
        self.groups = kit.label(role="muted", selectable=True)
        self.budget = kit.label(role="muted")
        self.budget.setToolTip(BUDGET_TIP)
        for widget in (self.stats, self.groups, self.budget):
            more.body.addWidget(widget)
        lay.addWidget(more)
        lay.addStretch(1)
        self.gate = self.gated(page, "select things and edit them")
        #: the session and revision the budget and the edit list were read at
        self._read: tuple[object, int] | None = None

    def _apply(self) -> None:
        self.workspace.apply_numeric(self.shift.value(), self.turn.value(), self.factor.value())

    def _reset(self) -> None:
        for field in (self.shift, self.turn, self.factor):
            field.reset()

    def sync_area(self, scene: MapScene, sess: EditSession) -> None:
        workspace = self.workspace
        col = workspace.tools.kind == COLLISION
        sel: Any = workspace.col_sel if col else workspace.selection
        said = sel.describe(scene) if col else workspace.selected()
        self.what.setText("Nothing selected" if sel.empty else said[:1].upper() + said[1:])
        if col:
            self.surface.sync()
        else:
            self.surface.hide()
        self.hint.setText(COLLISION_HINT if col else CLIMB_HINT)
        self.hint.setVisible(sel.empty)
        lines, groups = [], []
        if not sel.empty:
            low, high = sel.bounds(scene)
            centre, size = (low + high) * 0.5, high - low
            if not col:
                selection = workspace.selection
                spans = selection.straddling(scene)
                lines.append(
                    f"{selection.vertex_count} vertices, "
                    f"{count(selection.face_count(scene), 'face')}"
                    + (f", {spans} spanning two groups" if spans else "")
                )
                for key in list(selection.vertices)[:SHOWN_GROUPS]:
                    group = scene.group(*key)
                    tex = "no texture" if group.untextured else f"texture slot {group.texture}"
                    groups.append(f"{group.label}: {tex}, {count(group.component_count, 'object')}")
                if len(selection.vertices) > SHOWN_GROUPS:
                    groups.append(f"and {len(selection.vertices) - SHOWN_GROUPS} more groups")
            lines.append(
                f"centre {centre[0]:.0f}, {centre[1]:.0f}, {centre[2]:.0f}"
                f"   size {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f}"
            )
        self.stats.setText("\n".join(lines))
        self.stats.setVisible(bool(lines))
        self.groups.setText("\n".join(groups))
        self.groups.setVisible(bool(groups))
        self.frame.setEnabled(not sel.empty)
        self.clear.setEnabled(not sel.empty)
        self.remove.setEnabled(not sel.empty and not col)
        self.remove_solid.setEnabled(not sel.empty and not col)
        self.transform.setEnabled(not sel.empty)
        read = (sess, sess.revision)
        if read != self._read:
            self._read = read
            self._read_session()
        if workspace.landing == ops.EDIT:  # a finding on an edit: that line, picked
            for row in range(self.ops.count()):
                item = self.ops.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == workspace.shown_op:
                    self.ops.setCurrentItem(item)
        findings.take(workspace, {ops.EDIT: self.ops})

    def _read_session(self) -> None:
        """The budget, the range check and the edit list: they change only with an edit."""
        sess = self.workspace.session
        assert sess is not None
        budget = sess.budget()
        self.budget.setText(
            f"Space left to draw: {budget['free']} triangles free, {budget['drawn']} of "
            f"{budget['total']} drawn"
        )
        bad = sess.range_check()
        where = ", ".join(f"{group_name(key)}: {op_count}" for key, op_count in bad.items())
        self.range.setText(f"Vertices past what the model can store ({where})" if bad else "")
        self.range.setVisible(bool(bad))
        op_count = len(sess.ops)
        self.count.setText(count(op_count, "edit") if op_count else "No edits yet")
        newest = reversed(list(enumerate(sess.ops)))
        self.ops.set_items(
            [
                kit.Item(f"{ops.edit_number(index)}. {describe_op(operation)}", index)
                for index, operation in newest
            ]
        )
        warnings = [plain(warning) for warning in sess.warnings()[:3]]
        self.warnings.setText("\n".join(warnings))
        self.warnings.setVisible(bool(warnings))
