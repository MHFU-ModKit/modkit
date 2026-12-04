# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Qt pieces the monster panels share: the volume panel, the source switch, a volume's form, the
no-scene state, the see-through switch and the Send hitboxes to game row."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDoubleSpinBox,
    QGridLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster import species
from mhfu_studio.monster.tools import HOST, PORT
from mhfu_studio.ui import kit

if TYPE_CHECKING:
    from mhfu_port.manifest import Hitbox, Hurtbox

    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

OPEN_HINT = "Pick a port on the start page, or open a port manifest or a monster PAC."
#: the source switch: the base monster's tables, or the ones your port writes over them
SOURCES = ((HOST, "Base monster (read only)"), (PORT, "Yours"))
SHAPES = (
    ("sphere", "Sphere", "A ball around one point"),
    ("capsule", "Capsule", "A rounded rod between two points: a tail, a wing edge"),
)
#: one capsule end from the other, where a sphere turned capsule starts
CAPSULE_TO = [0.0, 0.0, 200.0]
#: the game keeps one table per species: said once where the shared tables are edited
SHARED = "A native {name} in the same area takes these changes too: the game shares this table."


def tiles(*widgets: QWidget, columns: int = 2) -> QWidget:
    """Buttons in rows of `columns`, sharing the width: a dock is narrow."""
    widget = QWidget()
    lay = QGridLayout(widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    for index, x in enumerate(widgets):
        lay.addWidget(x, index // columns, index % columns)
    return widget


def base_name(workspace: MonsterWorkspace) -> str:
    """The base monster, `Tigrex (em75)`."""
    return species.label(workspace.host_species)


def source_switch(
    workspace: MonsterWorkspace, what: str, callback: Callable[[str], object]
) -> kit.Segmented:
    """Base monster (read only) | Yours, for `what` ("hitboxes")."""
    return kit.Segmented(
        SOURCES,
        name="source",
        tip=f"Whose {what} to show",
        tips={
            HOST: f"The base monster's own {what}, as the game has them: read only",
            PORT: f"The {what} your port writes over the base monster's: yours to change",
        },
        on=callback,
    )


def sync_source(box: kit.Segmented, workspace: MonsterWorkspace, current: str) -> None:
    """The base monster's name in its button's tip; a bare PAC has none."""
    button = box.buttons[HOST]
    text = "No base monster" if workspace.host_species is None else SOURCES[0][1]
    if button.text() != text:
        button.setText(text)
    button.setToolTip(f"{base_name(workspace)}: read only")
    kit.put(box, current)


def shared_note(workspace: MonsterWorkspace) -> str:
    """`SHARED` for the base monster."""
    return SHARED.format(name=species.NAMES.get(workspace.host_species or 0, base_name(workspace)))


def place(widget: QWidget, lay: QVBoxLayout) -> None:
    """`widget` into `lay` unless it is there already: a button that moves between a panel's top
    and its More as the document changes."""
    if lay.indexOf(widget) < 0:
        lay.addWidget(widget)


def narrow(box: QAbstractSpinBox, span: float | None = None) -> None:
    """Lets a number box shrink to a dock's width; `span` caps a range made for a sentinel."""
    if span is not None and isinstance(box, QDoubleSpinBox):
        box.setRange(-span, span)
    box.setMinimumWidth(kit.MIN_FIELD)
    box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)


class NoScene(kit.Empty):
    """What a monster panel shows with nothing open: the start page beside it opens one."""

    def __init__(self, studio: Studio, hint: str = OPEN_HINT) -> None:
        super().__init__("No monster open", hint)
        self.studio = studio


def see_through(workspace: MonsterWorkspace, studio: Studio) -> QCheckBox:
    """The one switch drawing hitboxes and hurtboxes over the body; `sync_see_through` it."""

    def run(enabled: bool) -> None:
        if workspace.viewport is not None:
            workspace.viewport.hitboxes_xray = enabled

    return kit.check(
        "See through the body",
        name="see_through",
        tip="Draws hitboxes and hurtboxes over the model, even where the body hides them."
        " One switch for both panels.",
        on=lambda checked: studio.act("see through", lambda: run(checked))(),
    )


def sync_see_through(box: QCheckBox, workspace: MonsterWorkspace) -> None:
    kit.put(box, workspace.viewport is not None and workspace.viewport.hitboxes_xray)
    box.setEnabled(workspace.viewport is not None)


class VolumePanel(kit.Panel):
    """The Hitboxes and Parts panels' shared frame: the Show section, the page, the tail."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        self.page = QWidget()
        self.lay = QVBoxLayout(self.page)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)

    def _act(self, label: str, action: Callable[[], object]) -> None:
        self.studio.act(label, action)()

    def add_show_section(
        self,
        *,
        tip: str,
        what: str,
        on_source: Callable[[str], object],
        draw_tip: str,
        on_draw: Callable[[bool], object],
    ) -> None:
        """The Show section: whose volumes, whether the view draws them, the see-through switch."""
        show = kit.Section("Show", tip=tip)
        self.source = source_switch(self.workspace, what, on_source)
        self.draw = kit.check("Show in view", tip=draw_tip, on=on_draw, name="draw")
        self.xray = see_through(self.workspace, self.studio)
        self.no_intel = kit.Alert(level="info")
        for widget in (self.source, kit.row(self.draw, self.xray, stretch=True), self.no_intel):
            show.body.addWidget(widget)
        self.lay.addWidget(show)

    def finish(self, more: kit.More, export: QWidget, lands: dict[str, QWidget]) -> None:
        """Closes the page: the More section's export row, the pages, where a finding lands."""
        more.body.addWidget(kit.row(export, stretch=True))
        self.lay.addWidget(more)

        self.pages = kit.Pages(self.page, NoScene(self.studio))
        self.body.addWidget(self.pages)
        self.body.addStretch(1)
        #: where a finding lands (`validate.FOCUS`)
        self.lands = lands


class SendRow(QWidget):
    """The title bar's Send hitboxes to game where a panel's task ends, and why it cannot run."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        self.send = kit.button(
            workspace.send_label,
            tip="Puts your hitboxes, hurtboxes and damage grid on the memory stick, saved or"
            " not; a running game reloads them. The title bar's button (⌘↩) does the same.",
            on=studio.act("send", studio.send),
            icon="ph.paper-plane-tilt",
            name="send",
        )
        self.hint = kit.label(role="muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(kit.row(self.send, stretch=True))
        lay.addWidget(self.hint)

    def sync(self) -> None:
        studio = self.studio
        why = (
            studio.send_blocker()
            if studio.active is self.workspace
            else self.workspace.send_blocker()
        )
        self.send.setEnabled(why is None)
        self.hint.setText(why or "")
        self.hint.setVisible(why is not None)


def export_button(workspace: MonsterWorkspace, studio: Studio) -> QPushButton:
    """Writes the module to a file without sending it; for a panel's More."""
    return kit.button(
        "Export to a file",
        name="export",
        tip="Writes <name>_hit.lua into the folder the studio was started from, without"
        " sending it: to copy by hand or to read.",
        on=studio.act("export", workspace.export_hit),
        icon="ph.export",
    )


class VolumeForm(QWidget):
    """A volume's place and size: joint, shape, radius, offset and a capsule's far end.

    `stage(**fields)` gets each change; `extra` rows (a part, a hit group) go after the joint.
    """

    def __init__(
        self,
        stage: Callable[..., object],
        picked: Callable[[], int | None],
        *,
        bone_tip: str,
        extra: Sequence[tuple[str, QWidget]] = (),
    ) -> None:
        super().__init__()
        self._stage, self._picked = stage, picked
        self._volume: Hurtbox | Hitbox | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.title = kit.label(role="title")
        lay.addWidget(self.title)
        lay.addWidget(kit.label("Or drag it in the view: W moves it, R resizes it.", role="muted"))
        form = kit.Form()
        self.bone = kit.integer(
            tip=bone_tip, low=0, high=0xFFFF, on=lambda volume: stage(bone=volume), name="bone"
        )
        self.joint = kit.button(
            "Picked joint",
            tip="Moves it onto the joint picked in the view or the Joints panel",
            on=self._to_joint,
            icon="ph.crosshair",
            name="joint",
        )
        form.row("Joint", kit.row(self.bone, self.joint, stretch=True))
        for text, widget in extra:
            form.row(text, widget)
        self.shape = kit.Segmented(
            [(key, label) for key, label, _ in SHAPES],
            tip="A sphere, or a capsule from the offset to its far end",
            tips={key: tip for key, _, tip in SHAPES},
            on=self._shape,
            name="shape",
        )
        form.row("Shape", self.shape)
        self.radius = kit.number(
            tip="How big it is: the sphere's radius, or the capsule's thickness, in model units",
            low=0.0,
            high=5000.0,
            step=5.0,
            decimals=1,
            on=lambda volume: stage(radius=volume),
            name="radius",
        )
        scale = [
            kit.button(
                text,
                name=f"scale.{key}",
                tip=f"Multiplies the radius by {factor:g}: a change big enough to see in a test",
                on=lambda factor=factor: self._scale(factor),
            )
            for text, factor, key in (
                ("×½", 0.5, "half"),
                ("×2", 2.0, "double"),
                ("×3", 3.0, "triple"),
            )
        ]
        form.row("Radius", kit.row(self.radius, *scale, spacing=4))
        self.offset = kit.Vec3(
            tip="Where its centre sits, from the joint, in the joint's own axes",
            step=5.0,
            on=lambda volume: stage(offset=volume),
            name="offset",
        )
        form.row("Offset", self.offset)
        self.far = kit.Vec3(
            tip="The capsule's far end, from the joint",
            step=5.0,
            on=lambda volume: stage(far=volume),
            name="far",
        )
        self.far_label = form.row("Far end", self.far)
        for box in (*self.offset.boxes, *self.far.boxes):
            narrow(box, 1e5)
        narrow(self.radius)
        lay.addWidget(form)
        self.flags = kit.label(role="muted")
        self.flags.setToolTip("Bits the studio does not decode; they ship as they are")
        lay.addWidget(self.flags)

    def show_volume(self, title: str, volume: Hurtbox | Hitbox, bone_count: int) -> None:
        self._volume = volume
        self.title.setText(title + (f": {volume.label}" if volume.label else ""))
        kit.put(self.bone, volume.bone)
        kit.put(self.shape, volume.shape)
        kit.put(self.radius, volume.radius)
        kit.put(self.offset, list(volume.offset or (0.0, 0.0, 0.0)))
        kit.put(self.far, list(volume.far or (0.0, 0.0, 0.0)))
        self.far.setVisible(volume.is_capsule)
        self.far_label.setVisible(volume.is_capsule)
        self.flags.setText(f"flags 0x{volume.flags:X} (shipped as they are)")
        self.flags.setVisible(bool(volume.flags))
        self.joint.setEnabled(self._picked() is not None)

    def _to_joint(self) -> None:
        joint = self._picked()
        if joint is not None:
            self._stage(bone=joint)

    def _scale(self, factor: float) -> None:
        if self._volume is not None:
            self._stage(radius=round(self._volume.radius * factor, 3))

    def _shape(self, shape: str) -> None:
        volume = self._volume
        if volume is None or shape == volume.shape:
            return
        capsule_end = (
            (list(volume.far) if volume.far else list(CAPSULE_TO))
            if shape == "capsule"
            else volume.far
        )
        self._stage(shape=shape, far=capsule_end)
