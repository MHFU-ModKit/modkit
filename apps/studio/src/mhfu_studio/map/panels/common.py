# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the map panels share: the empty states, in one wording, and texture thumbnails."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QListWidget, QVBoxLayout, QWidget

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

if TYPE_CHECKING:
    from mhfu_map_edit.edit import EditSession
    from mhfu_map_edit.scene import MapScene
    from mhp_formats.tmh import TextureImage

    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

NO_DATA = "No game files"
DATA_HINT = (
    "The map editor reads the game's own files: choose your MHFU extraction under Setup on the"
    " start page."
)
NO_AREA = "No area loaded"


class Gate(kit.Pages):
    """A map panel's page, or an empty state that says what is missing and how to get it."""

    empty: kit.Empty

    def __init__(self, page: QWidget, what: str) -> None:
        """`what` ends "Pick an area in the Areas panel to …", say "see its textures"."""
        super().__init__(page, kit.Empty(NO_AREA, ""))
        self.what = what

    def check(self, workspace: MapWorkspace, *, section: bool = True) -> bool:
        """The page when the game files are there and, with `section`, an area is loaded;
        else the empty state naming what is missing. True when the page shows."""
        if workspace.atlas is None:
            why = plain(workspace.data_error) or DATA_HINT
            return self.need(NO_DATA, why[:1].upper() + why[1:])
        if section and (workspace.scene is None or workspace.session is None):
            return self.need(NO_AREA, f"Pick an area in the Areas panel to {self.what}.")
        return self.ready()

    def need(self, title: str, hint: str) -> bool:
        """The empty state with `title` and `hint`; False."""
        self.empty.say(title, hint)
        self.show_page(False)
        return False

    def ready(self) -> bool:
        self.show_page(True)
        return True

    def open(self, workspace: MapWorkspace) -> tuple[MapScene, EditSession] | None:
        """The loaded area and its edit session when `check` passes, else None."""
        if not self.check(workspace):
            return None
        scene, session = workspace.scene, workspace.session
        assert scene is not None and session is not None
        return scene, session


class MapPanel(kit.Panel):
    """A map panel: the workspace and studio it reads, and the `Gate` in front of its page."""

    gate: Gate

    def __init__(self, workspace: MapWorkspace, studio: Studio, *, scroll: bool = True) -> None:
        super().__init__(scroll=scroll)
        self.workspace, self.studio = workspace, studio

    def sync(self) -> None:
        """`sync_area` once the gate opens; panels that gate by hand override this."""
        opened = self.gate.open(self.workspace)
        if opened is not None:
            self.sync_area(*opened)

    def sync_area(self, scene: MapScene, session: EditSession) -> None:
        """Re-reads the loaded area; the gate is open."""
        raise NotImplementedError

    def gated(self, page: QWidget, what: str) -> Gate:
        """A `Gate` over `page` (see `Gate`), added to the body."""
        gate = Gate(page, what)
        self.body.addWidget(gate)
        return gate


def column(spacing: int | None = None) -> tuple[QWidget, QVBoxLayout]:
    """A margin-less vertical page and its layout; `spacing` when given."""
    page = QWidget()
    lay = QVBoxLayout(page)
    lay.setContentsMargins(0, 0, 0, 0)
    if spacing is not None:
        lay.setSpacing(spacing)
    return page, lay


def fit(view: QListWidget, most: int = 5) -> None:
    """`view` as tall as its rows, up to `most` of them."""
    rows = max(1, min(view.count(), most)) * max(view.sizeHintForRow(0), 1)
    view.setFixedHeight(rows + 2 * view.frameWidth() + 4)


def image(texture: TextureImage) -> QImage:
    """The slot's pixels as an image that owns its memory."""
    width = texture.width
    return QImage(
        texture.rgba, width, texture.height, 4 * width, QImage.Format.Format_RGBA8888
    ).copy()


def thumbnail(texture: TextureImage, side: int) -> QPixmap:
    """The slot fitted into `side` x `side`, pixels kept sharp."""
    return QPixmap.fromImage(image(texture)).scaled(
        side,
        side,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
