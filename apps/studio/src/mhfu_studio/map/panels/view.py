# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The View panel: how the area is drawn, its layers and camera presets; the expert layers
and the colour gain under More. Nothing here changes the map. Collision shows from the
toolbar and looks as the Collision panel says."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox

from mhfu_studio.ui import kit

from ..render.stage_mesh import MODES
from ..render.viewport import LENS
from .common import MapPanel, column

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

    from ..render.viewport import MapViewport
    from ..workspace import MapWorkspace

#: each of `MODES` by its name in the list
MODE_NAMES = {
    "textured": "As in the game",
    "vertex colour": "Lighting only",
    "texture only": "Textures only",
    "by group": "A colour per group",
    "flat": "One flat colour",
}
VIEW_TIPS = {
    "iso": "From above at an angle: the overview",
    "top": "Straight down, like a map",
    "front": "Level from the front",
    "back": "Level from the back",
    "side": "Level from the side",
    "low": "Close to the ground, looking across",
}
Owner = Callable[[], object | None]


def modes() -> list[tuple[str, str]]:
    return [(str(index), MODE_NAMES[mode]) for index, mode in enumerate(MODES)]


class ViewPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        self._toggles: list[tuple[QCheckBox, Owner, str]] = []

        def mesh() -> object | None:
            return workspace.viewport.mesh if workspace.viewport is not None else None

        def current_viewport() -> object | None:
            return workspace.viewport

        def lens() -> object | None:
            return workspace.viewport.camera if workspace.viewport is not None else None

        draw = kit.Section("Draw", tip="How the area's surfaces are drawn")
        self.mode = kit.choice(
            modes(),
            tip="What colours the surfaces: as the game draws them, the lighting or the textures"
            " alone, a colour per group, or one flat colour",
            on=lambda mode: self._set(mesh, "mode", int(mode)),
            name="mode",
        )
        form = kit.Form()
        form.row("Colours", self.mode)
        draw.body.addWidget(form)
        draw.body.addWidget(
            self._toggle(
                "Backdrop (sky, far terrain)",
                "Shows the sky dome and the far scenery around the playable area",
                mesh,
                "show_backdrop",
            )
        )
        draw.body.addWidget(
            self._toggle(
                "Wireframe",
                "Draws the triangle edges over the surfaces",
                current_viewport,
                "wireframe",
            )
        )

        layers = kit.Section("Layers", tip="What is drawn besides the area itself")
        for text, tip, attr in (
            ("Mesh", "The visible scenery: what the player sees", "show_mesh"),
            ("Exits", "The invisible cylinders that take the player to another area", "show_exits"),
            ("Arrivals", "Where the player lands coming in from another area", "show_arrivals"),
            ("Labels", "Names over the exits, arrivals and marker spheres", "show_labels"),
        ):
            layers.body.addWidget(self._toggle(text, tip, current_viewport, attr))
        layers.body.addWidget(
            kit.label(
                "Collision: Show collision on the toolbar (C); the Collision panel sets how it"
                " looks.",
                role="muted",
            )
        )

        camera = kit.Section("Camera", tip="Where the view looks from")
        names = list(LENS.views)
        half = (len(names) + 1) // 2
        for part in (names[:half], names[half:]):
            camera.body.addWidget(
                kit.row(
                    *(
                        kit.button(
                            name.capitalize(),
                            tip=VIEW_TIPS.get(name, f"The {name} view"),
                            on=self._look(name),
                            name=f"look.{name}",
                        )
                        for name in part
                    ),
                    stretch=True,
                )
            )
        camera.body.addWidget(
            kit.row(
                kit.button(
                    "Frame area",
                    tip="Fits the whole area into the view (F in the view)",
                    on=self._camera("frame area", lambda viewport: viewport.frame_all()),
                    name="frame_area",
                ),
                kit.button(
                    "Hunter's eye",
                    tip="Stands the camera where the player arrives, at eye height (which way"
                    " it faces is a guess)",
                    on=self._camera("hunter's eye", lambda viewport: viewport.stand_at_entry()),
                    name="hunters_eye",
                ),
                stretch=True,
            )
        )
        self.fov = kit.Slider(
            20.0,
            90.0,
            LENS.fov,
            tip="Field of view in degrees: wider shows more, narrower looks like a telephoto",
            decimals=0,
            on=lambda value: self._set(lens, "fov", value),
            name="fov",
        )
        fov = kit.Form()
        fov.row("Field of view", self.fov)
        camera.body.addWidget(fov)

        more = kit.More(
            tip="Brightness, and the layers for checking the game's own data", name="more"
        )
        self.gain = kit.Slider(
            0.5,
            2.5,
            1.0,
            tip="Texture times vertex colour times this; 1.0 is a plain multiply. Not yet"
            " checked against the game.",
            on=lambda value: self._set(mesh, "gain", value),
            name="gain",
        )
        gain = kit.Form()
        gain.row("Brightness", self.gain)
        more.body.addWidget(gain)
        for text, tip, owner, attr in (
            (
                "Fog colour as background",
                "Fills the empty background with the area's fog colour, as the game does",
                current_viewport,
                "use_fog_background",
            ),
            (
                "Collision grid",
                "The grid the game looks collision up in; a triangle is solid only where its"
                " cells list it",
                current_viewport,
                "show_lattice",
            ),
            (
                "Marker spheres",
                "Spots the area's code places, such as the supply box's prompt",
                current_viewport,
                "show_spheres",
            ),
            (
                "Play area box",
                "The box around the area's playable part",
                current_viewport,
                "show_bounds",
            ),
            ("Axes", "The world's x, y and z axes at the origin", current_viewport, "show_axes"),
        ):
            more.body.addWidget(self._toggle(text, tip, owner, attr))

        page, lay = column()
        for section in (draw, layers, camera, more):
            lay.addWidget(section)
        lay.addStretch(1)
        self.gate = self.gated(page, "")

    def _toggle(self, text: str, tip: str, owner: Owner, attr: str) -> QCheckBox:
        """A checkbox showing `owner().attr`."""
        checkbox = kit.check(
            text, tip=tip, on=lambda value: self._set(owner, attr, value), name=attr
        )
        self._toggles.append((checkbox, owner, attr))
        return checkbox

    def _set(self, owner: Owner, attr: str, value: object) -> None:
        def run() -> None:
            target = owner()
            if target is not None:
                setattr(target, attr, value)

        self.studio.act(f"view {attr}", run)()

    def _look(self, view: str) -> Callable[[], None]:
        return self._camera(f"{view} view", lambda viewport: viewport.look(view))

    def _camera(self, label: str, callback: Callable[[MapViewport], object]) -> Callable[[], None]:
        def run() -> None:
            if self.workspace.viewport is not None:
                callback(self.workspace.viewport)

        return self.studio.act(label, run)

    def sync(self) -> None:
        workspace, viewport = self.workspace, self.workspace.viewport
        if not self.gate.check(workspace, section=False):
            return
        if viewport is None:
            why = self.studio.error
            self.gate.need(
                "No 3D view" if why else "The view is starting",
                f"The 3D view could not start: {why}"
                if why
                else "The view sets itself up when it first draws; its settings show here then.",
            )
            return
        for checkbox, owner, attr in self._toggles:
            target = owner()
            checkbox.setEnabled(target is not None)
            if target is not None:
                with QSignalBlocker(checkbox):
                    checkbox.setChecked(bool(getattr(target, attr)))
        mesh = viewport.mesh
        self.mode.setEnabled(mesh is not None)
        self.gain.setEnabled(mesh is not None)
        if mesh is not None:
            kit.refill(self.mode, modes(), str(mesh.mode))
            self.gain.set(mesh.gain)
        self.fov.set(viewport.camera.fov)
