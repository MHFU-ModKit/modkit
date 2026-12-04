# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Points panel: the document's named points, and the one picked: its name, kind, place and
note. The Point tool sets new ones; `mhfu rig goto|walk` reads them from the saved map.toml.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mhfu.stage import stage_title
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

from ..tools import POINT, TOOL
from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

KINDS = (
    ("point", "Point: a place to go to"),
    ("waypoint", "Waypoint: a stop on the way"),
    ("climb", "Climb: the foot of a ledge"),
)
CLIMB_TIP = (
    "Degrees the hunter faces to climb, square on to the face: 0 is +z, 90 is +x. A walk may"
    " climb here on its way, and climbs on arriving."
)


def command(name: str, folder: object) -> str:
    """What takes the hunter to the point in the running game."""
    where = f" --map {folder}" if folder else ""
    return f"mhfu rig goto {name}{where}"


class PointsPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        self.items = kit.Items(
            tip="The document's named points; this area's first. Click one to edit it (and"
            " load its area).",
            empty="No point yet: pick the Point tool (P) and click the ground.",
            name="items",
        )
        self.items.picked.connect(self._pick)
        add = kit.button(
            "Set a point",
            tip="Turns on the Point tool: the next click on the ground sets a point there",
            on=studio.act("point tool", lambda: workspace.set_tool(TOOL, POINT)),
            icon="ph.map-pin",
            name="add",
        )
        self.name = kit.text_field(
            tip="The point's name, what `mhfu rig goto` takes; unique in the document",
            on=self._rename,
            name="point_name",
        )
        self.kind = kit.choice(
            KINDS,
            tip="A point is somewhere to go; a waypoint a stop on the way; a climb the foot of"
            " a ledge, which a walk may climb",
            on=lambda kind: self._edit("kind", kind=kind),
            name="kind",
        )
        self.heading = kit.number(
            tip=CLIMB_TIP, low=-180, high=360, step=5, suffix=" deg",
            on=lambda heading: self._edit("heading", heading=float(heading)),
        name="heading")  # fmt: skip
        self.position = kit.Vec3(
            tip="Where the point is, in the area's world units; y is the ground",
            decimals=0,
            step=10,
            on=lambda position: self._edit(
                "place", position=(position[0], position[1], position[2])
            ),
            name="point_position",
        )
        self.note = kit.text_field(
            tip="Anything to remember about the point",
            on=lambda text: self._edit("note", note=text),
            name="note",
        )
        self.where = kit.label(role="muted", selectable=True)
        copy = kit.button(
            "Copy goto command",
            tip="Copies the command that takes the hunter here in the running game",
            on=self._copy,
            icon="ph.copy",
            name="copy",
        )
        remove = kit.button(
            "Remove",
            tip="Takes the point out of the document",
            on=self._remove,
            icon="ph.trash",
            name="remove",
        )
        form = kit.Form()
        form.row("Name", self.name)
        form.row("Kind", self.kind)
        form.row("Climb", self.heading)
        form.row("At", self.position)
        form.row("Note", self.note)
        form.row("Area", self.where)
        self.form = QWidget()
        lay = QVBoxLayout(self.form)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(form)
        lay.addWidget(kit.row(copy, remove, stretch=True))

        page, lay = column()
        lay.addWidget(self.items)
        lay.addWidget(kit.row(add, stretch=True))
        lay.addWidget(self.form)
        lay.addStretch(1)
        self.gate = self.gated(page, "set points on it")

    # ---- actions ---------------------------------------------------------------------- #

    def _pick(self, name: object) -> None:
        if isinstance(name, str):
            self.studio.act(f"pick {name}", lambda: self.pick(name))()

    def pick(self, name: str) -> None:
        """Edit the point `name`, loading its area when another is loaded."""
        workspace, point = self.workspace, self.workspace.doc.point(name)
        if point is None:
            return
        workspace.point = name
        if point not in workspace.points_here():
            workspace.load_stage(point.stage)

    def _edit(self, what: str, **changes: Any) -> None:
        name = self.workspace.point
        if name is not None:
            self.studio.act(
                f"point {what}", lambda: self._say(self.workspace.edit_point(name, **changes))
            )()

    def _rename(self, text: str) -> None:
        if self.workspace.point is not None and text.strip() != self.workspace.point:
            self._edit("name", name=text.strip())

    def _say(self, refusal: str | None) -> None:
        if refusal:
            self.studio.message = f"point not changed: {refusal}"

    def _remove(self) -> None:
        name = self.workspace.point
        if name is not None:
            self.studio.act(f"remove {name}", lambda: self.workspace.remove_point(name))()

    def _copy(self) -> None:
        if self.workspace.point is not None:
            text = command(self.workspace.point, self.workspace.doc.directory)
            QGuiApplication.clipboard().setText(text)
            self.studio.message = f"copied: {text}"

    # ---- sync ------------------------------------------------------------------------- #

    def sync(self) -> None:
        workspace = self.workspace
        if not self.gate.check(workspace, section=False):
            return
        here = {point.name for point in workspace.points_here()}
        ordered = sorted(workspace.doc.points, key=lambda point: point.name not in here)
        self.items.set_items(
            [
                kit.Item(
                    f"{point.name}  ({stage_title(point.stage)})"
                    + ("" if point.kind == "point" else f", {point.kind}"),
                    point.name,
                    plain(point.note) or command(point.name, workspace.doc.directory),
                )
                for point in ordered
            ]
        )
        point = workspace.doc.point(workspace.point) if workspace.point else None
        self.form.setVisible(point is not None)
        if point is None:
            return
        kit.put(self.name, point.name)
        kit.put(self.kind, point.kind)
        kit.put(self.heading, point.heading or 0.0)
        self.heading.setEnabled(point.kind == "climb")
        kit.put(self.position, point.position)
        kit.put(self.note, point.note)
        self.where.setText(f"{stage_title(point.stage)} (st{point.stage:03d})")
