# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from typing import Any

from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.panels.game import GamePanel
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import MAIN, Studio
from mhfu_studio.ui import kit

MOVE = {"op": "move", "sub": 0, "group": 0, "vertices": [0, 1, 2], "by": [0, 40, 0]}


class Runner:
    def __init__(self) -> None:
        self.started: list[tuple[list[str], bytes]] = []
        self.stopped = 0

    def start(self, argv: list[str], stdin: bytes) -> None:
        self.started.append((argv, stdin))

    def stop(self) -> None:
        self.stopped += 1


def panel(qtbot: Any, workspace: MapWorkspace) -> tuple[GamePanel, Studio, Runner]:
    studio = Studio([workspace])
    studio.runner = runner = Runner()
    game_panel = GamePanel(workspace, studio)
    qtbot.addWidget(game_panel)
    studio.listen(game_panel.sync)
    game_panel.sync()
    return game_panel, studio, runner


def edited(game: Extracted, atlas: Atlas) -> MapWorkspace:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    assert workspace.session is not None
    workspace.session.ops.append(dict(MOVE))
    return workspace


def test_nothing_loaded(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    game_panel, _, _ = panel(qtbot, MapWorkspace(game, atlas))
    assert (
        "Pick an area" in game_panel.gate.empty.hint.text() and kit.missing_tips(game_panel) == []
    )


def test_no_edits(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.load_stage(139, row=0)
    game_panel, _, _ = panel(qtbot, workspace)
    assert kit.missing_tips(game_panel) == [] and not any(
        push_button.isEnabled() for push_button in game_panel.pushes
    )
    assert (
        game_panel.restore.isEnabled()
        and game_panel.running.text() == "no edits to Pokke village yet"
    )


def test_unsaved_pushes(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = edited(game, atlas)
    game_panel, studio, runner = panel(qtbot, workspace)
    assert workspace.doc.directory is None and all(
        push_button.isEnabled() for push_button in game_panel.pushes
    )
    assert [push_button.text() for push_button in game_panel.pushes] == [
        "Mesh",
        "Collision",
        "Textures",
    ]  # Send is the bar's
    more = game_panel.findChild(kit.More)
    assert more is not None and all(
        more.isAncestorOf(push_button)
        for push_button in [*game_panel.pushes, game_panel.catch, game_panel.clear]
    )
    game_panel.pushes[0].click()
    argv, stdin = runner.started[0]
    assert argv[1:3] == ["-c", MAIN] and argv[3:] == list(workspace.push_job(("mesh",)).argv)
    assert json.loads(stdin) == [MOVE] and studio.job is not None
    assert not any(
        push_button.isEnabled() for push_button in [*game_panel.pushes, game_panel.restore]
    )
    assert game_panel.running.text() == "send Pokke village's mesh to the game… (running)"
    studio.stop()  # the toolbar's
    assert runner.stopped == 1
    studio.heard("line one")
    studio.ended(0)
    assert game_panel.log.toPlainText().splitlines()[1:] == ["line one", "[exit 0]"]
    assert game_panel.pushes[0].isEnabled()
    game_panel.restore.click()
    assert runner.started[1][0][-1] == "--restore" and runner.started[1][1] == b""
    game_panel.clear.click()
    assert game_panel.log.toPlainText() == "" and studio.log == []


def test_village_catch(qtbot: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = edited(game, atlas)
    game_panel, studio, runner = panel(qtbot, workspace)
    assert game_panel.catch.value() == 0 == workspace.catch and game_panel.village.isHidden()
    game_panel.catch.setValue(30)
    assert workspace.catch == 30 and not game_panel.village.isHidden()
    studio.send()  # Send to game
    argv = runner.started[0][0]
    assert argv[argv.index("--catch") + 1] == "30"
