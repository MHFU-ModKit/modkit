# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Add panel: edits the workspace's `AddForm` and adds what it describes; which group draws
it, and replacing the selection, under More."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QWidget

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

from ..adding import COPY, KINDS, PLACES
from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_map_edit.edit import EditSession
    from mhfu_map_edit.scene import MapScene

    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

SHAPES = {
    "box": "Box",
    "plane": "Flat plane",
    "ramp": "Ramp",
    "cylinder": "Cylinder",
    "sphere": "Sphere",
    COPY: "Copy of the selection",
}
WHERE = {
    "selection": "The selection's bottom centre",
    "click": "Where you last clicked",
    "typed": "A typed position",
}
UVS = ("Planar: the group's own texture", "Keep the slots' UVs", "The shape's own UVs")
SOLIDS = ("None", "A box around it", "Every triangle")
SIZE_LABELS = {"box": "Size", "plane": "Size (y unused)", "ramp": "Width, height, length"}
ROOM_TIP = (
    "A group draws only in its own drawing slots: the free ones and, with Replace, the selected"
    " objects'. An estimate; Add says what did not fit."
)


class AddPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        add_form = workspace.add
        page, lay = column(8)

        what = kit.Section("What", tip="The shape to add, and its size")
        self.what = kit.Form()
        self.shape = kit.choice(
            list(SHAPES.items()),
            tip="A simple shape to build, or a copy of what is selected in the view",
            on=self._set("shape", lambda kind: KINDS.index(kind)),
            name="shape",
        )
        self.dims = kit.Vec3(
            add_form.size,
            tip="The shape's size in map units",
            step=50.0,
            decimals=0,
            on=self._set("size"),
            name="dims",
        )
        self.divisions = kit.integer(
            tip="How many rows and columns of squares the plane is cut into; more bend better"
            " but cost more triangles",
            low=1,
            high=8,
            on=self._set("divisions"),
            name="divisions",
        )
        self.radius = kit.number(
            tip="The shape's radius in map units",
            low=1.0,
            step=25.0,
            on=self._set("radius"),
            name="radius",
        )
        self.tall = kit.number(
            tip="The cylinder's height in map units",
            low=1.0,
            step=25.0,
            on=self._set("height"),
            name="height",
        )
        self.rings = kit.integer(
            tip="Bands from pole to pole; more look rounder but cost more triangles",
            low=2,
            high=16,
            on=self._set("rings"),
            name="rings",
        )
        self.segments = kit.integer(
            tip="Sides around the shape; more look rounder but cost more triangles",
            low=3,
            high=24,
            on=self._set("segments"),
            name="segments",
        )
        self.copy_scale = kit.number(
            tip="Size of the copy against the original; 1 keeps it",
            low=0.01,
            step=0.1,
            decimals=2,
            on=self._set("copy_scale"),
            name="copy_scale",
        )
        self.rotate = kit.Slider(
            -180.0,
            180.0,
            add_form.rotate,
            tip="Turns the shape about the vertical axis, in degrees",
            decimals=0,
            on=self._set("rotate"),
            name="rotate",
        )
        self.what.row("Shape", self.shape)
        self.size_label = self.what.row("Size", self.dims)
        for text, widget in (
            ("Divisions", self.divisions),
            ("Radius", self.radius),
            ("Height", self.tall),
            ("Rings", self.rings),
            ("Segments", self.segments),
            ("Copy scale", self.copy_scale),
            ("Rotate", self.rotate),
        ):
            self.what.row(text, widget)
        what.body.addWidget(self.what)
        lay.addWidget(what)

        where = kit.Section("Where", tip="Where it goes")
        self.where = kit.Form()
        self.place = kit.choice(
            list(WHERE.items()),
            tip="Where the shape's bottom centre goes",
            on=self._set("at_mode", lambda place: PLACES.index(place)),
            name="placement",
        )
        self.position = kit.Vec3(
            add_form.position,
            tip="The position to add at, in map units",
            decimals=0,
            on=self._set("position"),
            name="add_position",
        )
        self.at_shown = kit.label(role="muted")
        self.where.row("Place at", self.place)
        self.where.row("Position", self.position)
        self.where.row("", self.at_shown)
        where.body.addWidget(self.where)
        lay.addWidget(where)

        how = kit.Section("Finish", tip="How the shape is textured, coloured and made solid")
        form = kit.Form()
        self.uv_mode = kit.choice(
            [(str(index), label) for index, label in enumerate(UVS)],
            tip="How the texture lies on the shape: projected flat from above, the old"
            " triangles' coordinates, or the shape's own",
            on=self._set("uv_mode", lambda mode: int(str(mode))),
            name="uv_mode",
        )
        self.solid = kit.choice(
            [(str(index), label) for index, label in enumerate(SOLIDS)],
            tip="Invisible collision for the new shape, so the hunter bumps into it or stands"
            " on it: none, one box around it, or every triangle of it",
            on=self._set("solid", lambda solid: int(str(solid))),
            name="solid",
        )
        form.row("Texture", self.uv_mode)
        form.row("Collision", self.solid)
        self.colour = kit.check(
            "Colour it like the selection",
            tip="Gives the shape the selection's average vertex colour (the baked lighting),"
            " so it is not lit brighter than its neighbours; else it is white",
            on=self._set("colour"),
            name="colour",
        )
        self.add = kit.button(
            "Add",
            tip="Builds the shape, saves it into the document's assets folder and draws it in"
            " the chosen group; Undo takes it back",
            on=studio.act("add", self._add),
            role="primary",
            icon="ph.plus",
            name="add",
        )
        self.remove = kit.button(
            "Remove the selection",
            tip="Clears the selected objects so their drawing slots are free for what you add",
            on=studio.act("remove", lambda: workspace.remove_selected(solid=False)),
            role="danger",
            name="remove",
        )
        self.fits = kit.Alert(level="info")
        self.fits.setToolTip(ROOM_TIP)
        self.message = kit.label(role="muted", selectable=True)
        how.body.addWidget(form)
        how.body.addWidget(self.colour)
        how.body.addWidget(self.fits)
        how.body.addWidget(kit.row(self.add, self.remove, stretch=True))
        how.body.addWidget(self.message)
        lay.addWidget(how)

        more = kit.More(
            tip="Which group draws the shape, and giving it the selection's room", name="more"
        )
        self.group = kit.choice(
            [],
            tip="The group that draws the shape: it takes that group's texture and colour, and"
            " its drawing slots. Picking something in the view picks its group.",
            on=self._set("group", lambda group: int(str(group))),
            name="draw_group",
        )
        self.replace = kit.check(
            "Replace the selected objects",
            tip="Lets the shape take the drawing slots of the objects selected in its group;"
            " they stop drawing and the shape draws in their place",
            on=self._set("replace"),
            name="replace",
        )
        into = kit.Form()
        into.row("Into group", self.group)
        more.body.addWidget(into)
        more.body.addWidget(self.replace)
        lay.addWidget(more)
        lay.addStretch(1)
        self.gate = self.gated(page, "add shapes to it")

    def _set(
        self, name: str, convert: Callable[[object], object] | None = None
    ) -> Callable[[object], None]:
        """A control's slot that writes `name` of the form."""

        def run(value: object) -> None:
            new_value = value if convert is None else convert(value)
            self.studio.act(f"add {name}", lambda: setattr(self.workspace.add, name, new_value))()

        return run

    def _add(self) -> None:
        self.workspace.add.add()

    def sync_area(self, scene: MapScene, sess: EditSession) -> None:
        workspace = self.workspace
        add_form = workspace.add
        kind = add_form.kind
        kit.refill(self.shape, list(SHAPES.items()), kind)
        kit.refill(self.place, list(WHERE.items()), PLACES[add_form.at_mode])
        names = [
            (str(index), group.label + ("  (far)" if group.backdrop else ""))
            for index, group in enumerate(scene.groups)
        ]
        target = add_form.target()
        kit.refill(self.group, names, str(scene.groups.index(target)) if target else None)
        kit.refill(
            self.uv_mode,
            [(str(index), label) for index, label in enumerate(UVS)],
            str(add_form.uv_mode),
        )
        kit.refill(
            self.solid,
            [(str(index), label) for index, label in enumerate(SOLIDS)],
            str(add_form.solid),
        )
        self.dims.set(add_form.size)
        self.position.set(add_form.position)
        self.rotate.set(add_form.rotate)
        for box, value in (
            (self.divisions, add_form.divisions),
            (self.radius, add_form.radius),
            (self.tall, add_form.height),
            (self.rings, add_form.rings),
            (self.segments, add_form.segments),
            (self.copy_scale, add_form.copy_scale),
        ):
            kit.put(box, value)
        for check, enabled in ((self.replace, add_form.replace), (self.colour, add_form.colour)):
            kit.put(check, enabled)
        shown: dict[QWidget, bool] = {
            self.dims: kind in SIZE_LABELS,
            self.divisions: kind == "plane",
            self.radius: kind in ("cylinder", "sphere"),
            self.tall: kind == "cylinder",
            self.rings: kind == "sphere",
            self.segments: kind in ("cylinder", "sphere"),
            self.copy_scale: kind == COPY,
            self.rotate: kind not in ("cylinder", "sphere"),
        }
        for row, enabled in shown.items():
            self.what.layout_.setRowVisible(row, enabled)
        self.size_label.setText(SIZE_LABELS.get(kind, "Size"))
        typed = PLACES[add_form.at_mode] == "typed"
        self.where.layout_.setRowVisible(self.position, typed)
        self.where.layout_.setRowVisible(self.at_shown, not typed)
        x, y, z = add_form.placement()
        self.at_shown.setText(f"({x:.0f}, {y:.0f}, {z:.0f})")
        self.replace.setEnabled(kind != COPY)
        need, (cap, free) = add_form.needs(), add_form.capacity()
        extra = f" ({cap - free} from the selection)" if cap > free else ""
        into = target.label if target is not None else "no group"
        self.fits.setText(f"Needs {need} triangles; room for {cap} in {into}{extra}")
        self.fits.set_level("info" if need <= cap else "error")
        self.add.setEnabled(need > 0 and (kind != COPY or not workspace.selection.empty))
        self.remove.setEnabled(not workspace.selection.empty)
        self.message.setText(plain(add_form.message))
        self.message.setVisible(bool(add_form.message))
