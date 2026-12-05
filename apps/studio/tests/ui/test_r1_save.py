# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 cluster E: Save of an untitled map starts in the user's folder with a name from the document,
not in the working directory (wall_climbable -05, wall_climbable_live -06)."""

from __future__ import annotations

from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.document import MapDocument
from mhfu_map_edit.fixtures import atlas, game
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.ui import dialogs
from mhfu_studio.ui.agent import StudioApp, start_args
from PySide6.QtWidgets import QFileDialog
from ui_driver.qt.local import LocalDriver

from .test_r1_surface import Make

__all__ = ["atlas", "game"]


def test_an_untitled_save_starts_in_the_users_documents(
    make_window: Make,
    game: Extracted,
    atlas: Atlas,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    documents = tmp_path / "docs"
    monkeypatch.setenv("MHFU_DOCUMENTS", str(documents))
    monkeypatch.chdir(tmp_path)
    maps = MapWorkspace(game, atlas)
    maps.load_stage(139, row=0)
    assert maps.session is not None
    maps.perform("climb", maps.session.set_climbable, [(0, 1)], True, 10)
    window = make_window(maps, native=False)
    started: list[tuple[str, str]] = []

    def cancel(box: QFileDialog) -> None:
        started.append((box.directory().absolutePath(), box.selectedFiles()[0]))

    monkeypatch.setattr(dialogs, "_chosen", cancel)
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path / "drv") as driver:
        driver.raw("click", {"target": "studio/menu_file/save"})
    folder = documents / "map" / "st139"
    assert [(Path(where).resolve(), Path(name).resolve()) for where, name in started] == [
        (folder.resolve(), (folder / "map.toml").resolve())
    ]
    assert not documents.exists()  # a cancelled Save leaves nothing behind


def test_a_map_suggests_its_name_else_its_first_area() -> None:
    doc = MapDocument.untitled()
    assert doc.suggested() == Path("map/map.toml")
    doc.ensure_stage(98)
    assert doc.suggested() == Path("st098/map.toml")
    doc.name = "snow"
    assert doc.suggested() == Path("snow/map.toml")


def test_a_save_that_takes_the_suggested_path_writes_there(
    make_window: Make,
    game: Extracted,
    atlas: Atlas,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    documents = tmp_path / "docs"
    monkeypatch.setenv("MHFU_DOCUMENTS", str(documents))
    maps = MapWorkspace(game, atlas)
    maps.load_stage(139, row=0)
    assert maps.session is not None
    maps.perform("climb", maps.session.set_climbable, [(0, 1)], True, 10)
    window = make_window(maps, native=False)
    monkeypatch.setattr(dialogs, "_chosen", lambda box: Path(box.selectedFiles()[0]))
    save, folder_there = maps.doc.save, []

    def watching(path: Path | None = None) -> Path:
        assert path is not None
        folder_there.append(path.parent.is_dir())  # a document kind that does not make it
        return save(path)

    monkeypatch.setattr(maps.doc, "save", watching)
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path / "drv") as driver:
        driver.raw("click", {"target": "studio/menu_file/save"})
    assert folder_there == [True]
    assert (documents / "map" / "st139" / "map.toml").is_file()
