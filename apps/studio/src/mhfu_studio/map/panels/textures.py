# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Textures panel: the bank as thumbnails with who wears each slot, and the import that
spends a slot (a PNG copied into the document's assets/, a flat colour; another stage's slot,
the palette and the thumbnail size under More). A texture edit reaches the game when it is
sent, and shows there next frame."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import files
from mhfu_map_edit.edit import count
from mhfu_map_edit.shapes import next_asset_name
from PySide6.QtCore import QSignalBlocker, QSize
from PySide6.QtGui import QIcon, QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QListView,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.ui import dialogs, kit, theme

from .common import MapPanel, thumbnail

if TYPE_CHECKING:
    from mhfu_map_edit.edit import EditSession
    from mhfu_map_edit.scene import MapScene
    from mhp_formats.tmh import TextureImage

    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

ZOOM = (48, 192, 72)
"""Thumbnail sides in pixels: smallest, largest, first."""
WIDE = 640
"""Wider than this, the import form sits beside the grid instead of above it."""
SIDE, SPIN = 330, 72
"""The import form's width beside the grid, a number field's least width."""
QWIDGETSIZE_MAX = (1 << 24) - 1
GRID_TIP = (
    "The area's textures, one picture per slot, with how many groups wear it. Click a slot to"
    " make it the one Picture or Flat colour replaces."
)


def wearers(scene: MapScene) -> dict[int, list[str]]:
    """Per slot, the groups wearing it."""
    out: dict[int, list[str]] = {}
    for group in scene.groups:
        if group.texture is not None:
            out.setdefault(group.texture, []).append(group.label)
    return out


def describe(texture: TextureImage) -> str:
    colours = f"{texture.colours} colours" if texture.colours else "direct colour"
    return f"{texture.width} x {texture.height}, {colours}"


class TexturesPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio, scroll=False)
        self.rgb = (128, 128, 128)
        self._worn: tuple[object, dict[int, list[str]]] | None = None
        self._iconed: tuple[object, int] | None = None
        self._stage: int | None = None

        self.target = kit.label(role="title")
        self.worn = kit.label(role="muted")
        self.picture = kit.button(
            "Picture…",
            tip="Replaces the slot with a PNG you pick, fitted to the slot's size and colours;"
            " a copy goes into the document's assets/ folder",
            on=self._png,
            icon="ph.image",
            name="picture",
        )
        self.flat = kit.button(
            "Flat colour…",
            tip="Fills the slot with one colour you pick: every surface wearing it turns that"
            " colour, tinted by its lighting",
            on=self._flat,
            icon="ph.paint-bucket",
            name="flat",
        )
        self.keep = kit.check(
            "Keep palette",
            tip="Draws the new picture with the slot's own colours (its palette) instead of"
            " making new ones: same colours, new arrangement. Off, the picture brings its own.",
            on=lambda checked: studio.act(
                "keep palette", lambda: setattr(workspace, "tex_keep", checked)
            )(),
            name="keep_palette",
        )
        self.from_stage = kit.integer(
            tip="The area, by its stNNN number, to take a slot from. The Assets panel shows the"
            " map's areas and their slots as pictures.",
            low=min(files.STAGES),
            high=max(files.STAGES),
            name="from_stage",
        )
        self.from_slot = kit.integer(
            tip="The slot of that area to copy", low=0, high=255, name="from_slot"
        )
        self.copy = kit.button(
            "Copy that slot here",
            tip="Replaces the slot with that area's slot",
            on=studio.act("copy slot", self.copy_slot),
            name="copy",
        )
        self.unsaved = kit.Alert(
            "Save the document first (File > Save) to import a picture: it is copied into its"
            " assets/ folder."
        )
        self.info = kit.label(role="muted")
        self.zoom = kit.Slider(
            *ZOOM,
            tip="How big the thumbnails are",
            decimals=0,
            on=lambda _: self._icons(force=True),
            name="zoom",
        )
        for box in (self.from_stage, self.from_slot):
            box.setMinimumWidth(SPIN)
        form = kit.Form()
        slot = kit.label("slot", role="muted", wrap=False)
        form.row("From area", kit.row(self.from_stage, slot, self.from_slot, stretch=True))
        form.row("", self.copy)
        form.row("Thumbnails", self.zoom)
        more = kit.More(
            tip="The palette, copying a slot by number, the thumbnails' size", name="more"
        )
        for widget in (self.keep, form, self.info):
            more.body.addWidget(widget)
        side = QWidget()
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.addWidget(self.target)
        lay.addWidget(self.worn)
        lay.addWidget(kit.row(self.picture, self.flat, stretch=True))
        lay.addWidget(self.unsaved)
        lay.addWidget(more)
        lay.addStretch(1)
        self.side = QScrollArea()
        self.side.setWidgetResizable(True)
        self.side.setFrameShape(QFrame.Shape.NoFrame)
        self.side.setWidget(side)
        self.side.setMinimumWidth(SIDE)
        self.side.setMaximumWidth(SIDE + 60)

        self.grid = kit.Items(tip=GRID_TIP, empty="This area has no textures.", name="texture_grid")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.picked.connect(self._pick)

        page = QWidget()
        self.split = QBoxLayout(QBoxLayout.Direction.LeftToRight, page)
        self.split.setContentsMargins(0, 0, 0, 0)
        self.split.addWidget(self.side)
        self.split.addWidget(self.grid, 1)
        self.gate = self.gated(page, "see its textures")

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        wide = event.size().width() > WIDE
        direction = QBoxLayout.Direction
        self.split.setDirection(direction.LeftToRight if wide else direction.TopToBottom)
        self.side.setMaximumWidth(SIDE + 60 if wide else QWIDGETSIZE_MAX)

    # ---- actions ---------------------------------------------------------------------- #

    def _pick(self, slot: object) -> None:
        if isinstance(slot, int):
            self.studio.act(
                f"pick slot {slot}", lambda: setattr(self.workspace, "tex_target", slot)
            )()

    def png(self, source: Path) -> None:
        """Copies a PNG into the document's assets/ and spends the target slot on it."""
        workspace, sess = self.workspace, self.workspace.session
        if sess is None:
            return
        if sess.base_dir is None:
            workspace.message = "save the document first: the image is copied into its assets/"
            return
        name = next_asset_name(sess.base_dir, f"tex{workspace.tex_target}", ".png")
        dst = sess.base_dir / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dst)
        workspace.perform(
            "texture",
            sess.import_texture,
            workspace.tex_target,
            png=name,
            keep_palette=workspace.tex_keep,
        )

    def _png(self) -> None:
        got = dialogs.ask_picture(self, f"A PNG for slot {self.workspace.tex_target}")
        if got is not None:
            self.studio.act("import picture", lambda: self.png(got))()

    def copy_slot(self) -> None:
        workspace, sess = self.workspace, self.workspace.session
        if sess is not None:
            source = (self.from_stage.value(), self.from_slot.value())
            keep = workspace.tex_keep
            workspace.perform(
                "texture",
                sess.import_texture,
                workspace.tex_target,
                from_=source,
                keep_palette=keep,
            )

    def fill(self, rgb: tuple[int, int, int]) -> None:
        workspace, sess = self.workspace, self.workspace.session
        if sess is not None:
            self.rgb = rgb
            workspace.perform("texture", sess.import_texture, workspace.tex_target, rgb=list(rgb))

    def _flat(self) -> None:
        red, green, blue = self.rgb
        got = dialogs.ask_colour(
            self,
            "flat_colour",
            f"A flat colour for slot {self.workspace.tex_target}",
            theme.color((red / 255, green / 255, blue / 255, 1.0)),
        )
        if got is not None and got.isValid():
            rgb = (got.red(), got.green(), got.blue())
            self.studio.act("flat colour", lambda: self.fill(rgb))()

    # ---- sync ------------------------------------------------------------------------- #

    def sync_area(self, scene: MapScene, sess: EditSession) -> None:
        workspace = self.workspace
        if scene.stage != self._stage:  # a section loaded: copy from it unless told otherwise
            self._stage = scene.stage
            with QSignalBlocker(self.from_stage):
                self.from_stage.setValue(scene.stage)
        slot = workspace.tex_target
        texture = scene.texture(slot)
        self.target.setText(
            f"Slot {slot}: {describe(texture)}" if texture else f"Slot {slot}: not in the bank"
        )
        with QSignalBlocker(self.keep):
            self.keep.setChecked(workspace.tex_keep)
        self.picture.setEnabled(sess.base_dir is not None)
        self.unsaved.setVisible(sess.base_dir is None)
        self.info.setText(
            f"{len(scene.textures)} slots, {scene.sub_sizes[1]:,} bytes. Every slot is in use and "
            "the"
            " bank cannot grow, so an import replaces one."
        )
        if self._worn is None or self._worn[0] is not scene.groups:
            self._worn = (scene.groups, wearers(scene))
        worn = self._worn[1]
        self.worn.setText(
            f"Worn by {count(len(worn[slot]), 'group')}." if slot in worn else "Nothing wears it."
        )
        rebuilt = self.grid.set_items(
            [
                kit.Item(
                    f"{x.index}\n"
                    + (count(len(worn[x.index]), "group") if x.index in worn else "unused"),
                    x.index,
                    f"Slot {x.index}: {describe(x)}\n"
                    f"Worn by: {', '.join(worn.get(x.index, ['nothing']))}\n"
                    "Click to make it the slot an import replaces.",
                )
                for x in scene.textures
            ]
        )
        self._icons(force=rebuilt)
        row = next((index for index, x in enumerate(scene.textures) if x.index == slot), -1)
        if self.grid.currentRow() != row:
            with QSignalBlocker(self.grid):
                self.grid.setCurrentRow(row)

    def _icons(self, *, force: bool = False) -> None:
        """Thumbnails for the grid, made again only when the pixels or the size change."""
        scene = self.workspace.scene
        if scene is None:
            return
        side = round(self.zoom.value())
        last = self._iconed
        if not force and last is not None and last[0] is scene.textures and last[1] == side:
            return
        self._iconed = (scene.textures, side)
        self.grid.setIconSize(QSize(side, side))
        self.grid.setGridSize(QSize(side + 28, side + 44))
        for index, texture in enumerate(scene.textures):
            item = self.grid.item(index)
            if item is not None:
                pix, icon = thumbnail(texture, side), QIcon()
                for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected):  # no selection tint
                    icon.addPixmap(pix, mode)
                item.setIcon(icon)
