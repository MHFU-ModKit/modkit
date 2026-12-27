# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 cluster D: the push log names a retag."""

import io

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.fixtures import atlas as atlas
from mhfu_map_edit.fixtures import game as game
from mhfu_studio.cli import main
from mhfu_studio.map.workspace import MapWorkspace

CLIMB = {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"climb": True}}


def test_a_retag_is_not_a_move(
    game: Extracted,
    atlas: Atlas,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = MapWorkspace(game, atlas)
    assert workspace.load_stage(139) and workspace.session is not None
    workspace.session.ops.append(dict(CLIMB))
    job = workspace.push_job()
    monkeypatch.setattr("sys.stdin", io.StringIO(job.stdin.decode()))
    assert main([*job.argv, "--dry"]) == 0
    said = capsys.readouterr().out
    assert "collision: 0 moved, 1 retagged" in said
