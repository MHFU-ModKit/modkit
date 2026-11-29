# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.document import DocumentPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.text import plain
from mhfu_studio.ui import dialogs, kit
from PySide6.QtWidgets import QFileDialog, QPushButton

TEXTURE = {"op": "texture", "slot": 1, "rgb": [9, 9, 9]}


def panel(qtbot: Any, workspace: MapWorkspace, studio: Studio | None = None) -> DocumentPanel:
    studio = studio or Studio([workspace])
    document_panel = DocumentPanel(workspace, studio)
    qtbot.addWidget(document_panel)
    studio.listen(document_panel.sync)  # the window's part
    document_panel.sync()
    return document_panel


def button(document_panel: DocumentPanel, text: str) -> QPushButton:
    return next(
        push_button
        for push_button in document_panel.findChildren(QPushButton)
        if push_button.text() == text
    )


def folder(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(path))


def test_no_data(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    document_panel = panel(qtbot, MapWorkspace())
    assert not document_panel.nodata.isHidden() and kit.missing_tips(document_panel) == []


def test_new_and_save(
    qtbot: Any, game: Extracted, atlas: Atlas, doc_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    document_panel = panel(qtbot, workspace)
    assert kit.missing_tips(document_panel) == [] and document_panel.where.text() == "not saved yet"
    folder(monkeypatch, doc_dir)
    button(document_panel, "New…").click()
    assert (
        workspace.doc.directory == doc_dir
        and workspace.doc.name == "doc"
        and workspace.doc.stage(139)
    )
    document_panel.name.setText("snow")
    document_panel.name.editingFinished.emit()
    assert workspace.doc.name == "snow" and not document_panel.dirty.isHidden()
    document_panel.studio.save()  # the File menu's
    assert (
        (doc_dir / "map.toml").is_file()
        and not workspace.doc.dirty
        and document_panel.dirty.isHidden()
    )


def test_save_as_and_open(
    qtbot: Any, game: Extracted, atlas: Atlas, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    studio = Studio([workspace])
    document_panel = panel(qtbot, workspace, studio)
    assert workspace.session is not None
    workspace.session.push([dict(TEXTURE)])
    workspace.sync_renderer()
    studio.ask_path = lambda workspace: tmp_path / "a" / "map.toml"  # the window's part
    studio.save()
    document_panel.sync()
    assert (tmp_path / "a" / "st139.json").is_file() and document_panel.name.text() == "a"
    assert document_panel.where.text() == plain(str(tmp_path / "a"))
    monkeypatch.setattr(dialogs, "ask_open", lambda *args: tmp_path / "a")
    workspace.load_stage(98)
    dialogs.open_document(document_panel, studio)
    assert "opened" in studio.message and workspace.doc.directory == tmp_path / "a"


def test_new_asks_first(
    qtbot: Any, game: Extracted, atlas: Atlas, doc_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    studio = Studio([workspace])
    document_panel = panel(qtbot, workspace, studio)
    assert workspace.session is not None
    workspace.session.push([dict(TEXTURE)])
    workspace.sync_renderer()
    asked: list[list[str]] = []
    studio.ask_discard = lambda names: asked.append(names) or "cancel"
    folder(monkeypatch, doc_dir)
    old = workspace.doc
    button(document_panel, "New…").click()
    assert asked == [["untitled map"]] and workspace.doc is old


def test_export_and_no_copies(
    qtbot: Any, game: Extracted, atlas: Atlas, doc_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    document_panel = panel(qtbot, workspace)
    assert workspace.session is not None
    workspace.session.push([dict(TEXTURE)])
    workspace.sync_renderer()
    document_panel.sync()
    assert document_panel.stages.item(0).text() == "Pokke village (st139): 1 edit  (loaded)"
    assert "Save the document first" in document_panel.export(doc_dir / "out")
    workspace.doc.save(doc_dir)
    folder(monkeypatch, doc_dir / "out")
    button(document_panel, "Export…").click()
    assert (doc_dir / "out" / "export.json").is_file()
    assert document_panel.note.text().endswith("Pokke village (st139): textures")
    assert not [
        push_button
        for push_button in document_panel.findChildren(QPushButton)
        if push_button.text() in ("Open…", "Save", "Check")
    ]
