# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 cluster D: a send that holds says its edit landed; the push log names a retag."""

import io
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu_map_edit import live
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.fixtures import atlas as atlas
from mhfu_map_edit.fixtures import game as game
from mhfu_studio.cli import main
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell import studio as studio_module
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from ui_driver.qt.local import LocalDriver

Make = Callable[..., Window]
CLIMB = {"op": "collision", "group": None, "chunk": 0, "tri": 0, "flags": {"material": 9}}


def test_a_holding_send_says_it_landed(
    make_window: Make,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    game: Extracted,
    atlas: Atlas,
) -> None:
    #: what a holding push prints once it has written, then the hold itself
    holding = (
        "import time; print('collision: applied', flush=True); "
        f"print({live.hold_notice(120)!r}, flush=True); time.sleep(30)"
    )
    workspace = MapWorkspace(game, atlas)
    assert workspace.load_stage(139) and workspace.session is not None
    workspace.session.ops.append(dict(CLIMB))
    assert "--hold" in workspace.push_job().argv
    monkeypatch.setattr(studio_module, "command", lambda job: [sys.executable, "-c", holding])
    window = make_window(workspace)
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path) as driver:
        driver.raw("click", {"target": "studio/send", "timeout": 0.1})
        shown = ""
        for _ in range(100):
            shown = str(driver.raw("state", {})["result"]["message"])
            if "edit applied" in shown:
                break
            driver.raw("wait", {"for": "idle", "timeout": 0.2})
        assert "edit applied. Now walk out of the area and back in" in shown
        assert "holding 120 s for the next area load (Stop ends it)" in shown
        window.studio.stop()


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
