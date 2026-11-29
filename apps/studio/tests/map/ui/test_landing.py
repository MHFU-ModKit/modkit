# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A finding on an edit lands on that edit in Selection's list."""

from pathlib import Path
from typing import Any

from mhfu_studio.map.document import MapDocument
from mhfu_studio.map.panels.selection import SelectionPanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.stage import ops as O
from PySide6.QtCore import Qt


def test_an_edit_error_selects_the_edit(
    qtbot: Any, workspace: MapWorkspace, studio: Studio, doc_dir: Path
) -> None:
    document = MapDocument("d", 0, doc_dir)
    document.ensure_stage(98).ops.extend(
        [
            {"op": "transform", "sub": 0, "group": 1, "vertices": [0, 1, 2], "by": [0, 9, 0]},
            {"op": "move", "sub": 0, "group": 1, "vertices": [0], "by": [0, 1, 0], "odd": 1},
        ]
    )
    document.save()
    workspace.open(doc_dir)
    finding = next(
        finding for finding in workspace.document.findings() if finding.code == "unknown-key"
    )
    assert finding.target == (98, 1) and finding.focus == O.EDIT
    selection_panel = SelectionPanel(workspace, studio)
    qtbot.addWidget(selection_panel)
    selection_panel.show()
    qtbot.waitExposed(selection_panel)
    workspace.reveal(finding.target, finding.focus)
    assert workspace.take_focus() == "Selection"
    selection_panel.sync()
    assert (
        workspace.landing == ""
        and selection_panel.ops.currentItem().data(Qt.ItemDataRole.UserRole) == 1
    )
    qtbot.waitUntil(lambda: selection_panel.focusWidget() is selection_panel.ops)
