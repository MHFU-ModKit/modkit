# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.common import NO_AREA, NO_DATA, Gate, thumbnail
from mhfu_studio.map.workspace import MapWorkspace
from PySide6.QtWidgets import QLabel


def test_gate(qtbot: Any, game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    page = QLabel("page")
    gate = Gate(page, "see it")
    qtbot.addWidget(gate)
    assert not gate.check(MapWorkspace())
    assert gate.empty.title.text() == NO_DATA and "start page" in gate.empty.hint.text()
    workspace = MapWorkspace(game, atlas)
    assert gate.check(workspace, section=False) and gate.currentWidget() is page
    assert not gate.check(workspace) and gate.empty.title.text() == NO_AREA
    assert "to see it." in gate.empty.hint.text()
    workspace.load_stage(139)
    assert gate.check(workspace) and gate.currentWidget() is page


def test_thumbnail(qapp: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139)
    assert workspace.scene is not None
    wide = workspace.scene.texture(1)
    assert wide is not None and (wide.width, wide.height) == (32, 8)
    pix = thumbnail(wide, 64)
    assert (pix.width(), pix.height()) == (64, 16)
