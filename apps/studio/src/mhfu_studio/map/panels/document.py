# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Document panel: the map document's name, folder and the areas it changes, and New.

Open, Save and Save As are the File menu's; Check is the Findings panel's; Export is under
More. Without game files it still opens and saves; nothing can load.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.stage import stage_title
from mhfu_map_edit.document import MapDocument
from mhfu_map_edit.edit import count
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

from .common import DATA_HINT, NO_DATA, fit

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

DOC_TIP = (
    "A map document is a folder: map.toml names the areas it changes, and each area keeps its"
    " edits in a .json file beside it, with the OBJ and PNG files they use in assets/."
)


def summary(manifest: dict[str, object]) -> str:
    """One line per exported area: each model fits or is left out, collision, textures."""
    parts = []
    stages = manifest.get("stages")
    for rec in stages if isinstance(stages, list) else []:
        bits = []
        for sub, mesh_record in rec["mesh"].items():
            model = "second model" if int(sub) else "model"
            bits.append(model if mesh_record["safe"] else f"{model} left out: it does not fit")
        if rec["collision"]:
            collision_record = rec["collision"]
            bits.append(
                f"collision ({collision_record['added']} added, {collision_record['moved']} moved)"
            )
        if rec["texture"]:
            bits.append("textures")
        parts.append(f"{stage_title(rec['stage'])}: {', '.join(bits) or 'nothing'}")
    return "\n".join(parts) or "nothing to export"


class DocumentPanel(kit.Panel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        self.name = kit.text_field(
            tip="The map mod's name, saved in map.toml. A new document takes its folder's"
            " name until you change it here.",
            on=self._rename,
        )
        self.dirty = kit.label("unsaved", role="chip", wrap=False)
        self.dirty.setToolTip("The document has edits that are not saved yet (File > Save)")
        self.where = kit.label(role="muted", selectable=True)
        self.where.setToolTip(DOC_TIP)
        head = kit.Form()
        head.row("Name", kit.row(self.name, self.dirty))
        head.row("Folder", self.where)
        self.stages = kit.Items(
            tip="The areas the document changes and how many edits each holds. Click one to"
            " load it.",
            empty="No area yet: edit one and it joins.",
        )
        self.stages.picked.connect(self._load)
        new = kit.button(
            "New…",
            tip="Starts a new document in a folder you pick, holding the loaded area's edits."
            " The old document's other areas are left behind, so save it first.",
            on=self._new,
            icon="ph.file-plus",
        )

        more = kit.More(tip="Export: the bytes a release of this map mod ships")
        export = kit.button(
            "Export…",
            tip="Writes, into a folder you pick, the changed bytes of every area and an"
            " export.json describing them. A model that would not fit is left out.",
            on=self._export,
            icon="ph.export",
        )
        more.body.addWidget(kit.row(export, stretch=True))
        self.note = kit.label(role="muted", selectable=True)
        more.body.addWidget(self.note)

        self.nodata = kit.Alert(f"{NO_DATA}: no area can load. {DATA_HINT}")
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self.intro = kit.label(
            "Your edits, area by area. File > Save writes them into a folder you pick.",
            role="muted",
        )
        self.intro.setToolTip(DOC_TIP)
        lay.addWidget(self.nodata)
        lay.addWidget(self.intro)
        lay.addWidget(head)
        lay.addWidget(self.stages)
        lay.addWidget(kit.row(new, stretch=True))
        lay.addWidget(more)
        lay.addStretch(1)
        self.body.addWidget(page)

    # ---- actions ---------------------------------------------------------------------- #

    def new(self, directory: Path) -> None:
        """A document in `directory` holding the loaded section's list; not saved yet."""
        workspace = self.workspace
        doc = MapDocument(directory.name, workspace.row, directory)
        doc.game = workspace.game
        if workspace.scene is not None and workspace.session is not None:
            doc.ensure_stage(workspace.scene.stage, ops=workspace.session.ops)
            doc.session = workspace.session
            workspace.session.base_dir = directory
        workspace.doc = doc
        self.studio.findings.stale()
        self.studio.message = f"new document {doc.name}: not saved yet"

    def _new(self) -> None:
        if not self.studio.discard_ok(self.workspace):
            return
        got = QFileDialog.getExistingDirectory(self, "A folder for the new map document")
        if got:
            self.studio.act("new document", lambda: self.new(Path(got)))()

    def _rename(self, name: str) -> None:
        doc = self.workspace.doc
        name = name.strip()
        if name and name != doc.name:
            self.studio.act("rename", lambda: self._set_name(name))()

    def _set_name(self, name: str) -> None:
        self.workspace.doc.name = name
        self.workspace.doc.touch()

    def _load(self, stage: object) -> None:
        if isinstance(stage, int):
            self.studio.act(f"load st{stage:03d}", lambda: self.workspace.load_stage(stage))()

    def export(self, out: Path) -> str:
        doc = self.workspace.doc
        if doc.directory is None:
            return "Save the document first: the export reads its assets from its folder."
        try:
            manifest = doc.export(out)
        except (ValueError, OSError) as error:
            return f"Export failed: {plain(str(error))}"
        return f"Exported to {plain(str(out))}:\n{summary(manifest)}"

    def _export(self) -> None:
        got = QFileDialog.getExistingDirectory(self, "A folder for the exported bytes")
        if got:
            self.studio.act("export", lambda: self.note.setText(self.export(Path(got))))()

    # ---- sync ------------------------------------------------------------------------- #

    def sync(self) -> None:
        workspace = self.workspace
        self.nodata.setVisible(workspace.atlas is None)
        doc, scene = workspace.doc, workspace.scene
        self.intro.setVisible(doc.directory is None and not doc.stages)
        if not self.name.hasFocus() and self.name.text() != doc.name:
            with QSignalBlocker(self.name):
                self.name.setText(doc.name)
        self.dirty.setVisible(doc.dirty)
        self.where.setText(plain(str(doc.directory)) if doc.directory else "not saved yet")
        loaded = scene.stage if scene is not None else None
        rebuilt = self.stages.set_items(
            [
                kit.Item(
                    f"{stage_title(stage.number)}: {count(len(stage.ops), 'edit')}"
                    + ("  (loaded)" if stage.number == loaded else ""),
                    stage.number,
                    f"Its edits are saved in {stage.ops_file}. Click to load it."
                    + ("" if stage.ops else " With no edit left it is not saved."),
                )
                for stage in doc.stages
            ]
        )
        if rebuilt:
            fit(self.stages)
