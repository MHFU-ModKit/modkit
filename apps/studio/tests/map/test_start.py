# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map on the start page: its areas, choosing one, the next steps, finding the game."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.edit import COLLISION, OBJECT, Selection
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell import places
from mhfu_studio.shell.workspace import SAVE_KEY, SEND_KEY, Job


def test_areas_and_choose(game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    assert workspace.shown() is None
    areas, mods = workspace.start()
    assert [(choice.label, choice.key, choice.detail) for choice in areas.choices] == [
        ("Pokke village", "area:139:0", "st139"),
        ("Snowy base camp", "area:98:0", "st098"),
    ]
    assert mods.browse is not None and mods.browse[0] == "Open a map mod…"
    workspace.choose("area:98:0")
    assert (
        workspace.scene is not None
        and workspace.scene.stage == 98
        and workspace.shown() == (None, 98)
    )
    with pytest.raises(ValueError, match="no area"):
        workspace.choose("st098")


def test_choose_without_the_game(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    workspace = MapWorkspace()
    assert workspace.start()[0].choices == () and "Setup" in workspace.start()[0].note
    with pytest.raises(ValueError, match="no MHFU extraction found .choose it under Setup"):
        workspace.choose("area:139:0")


def test_locate(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    workspace = MapWorkspace()
    assert workspace.game is None and "start page" in workspace.data_error
    (tmp_path / "g" / "data_files").mkdir(parents=True)
    places.remember(places.MHFU, tmp_path / "g")
    workspace.locate()  # an extraction without the map table
    assert workspace.game is None and "does not read as the game" in workspace.data_error


def test_setup_shows_what_was_chosen(gl_context: Any, game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    workspace.choose("area:98:0")
    workspace.setup(gl_context)
    assert (
        workspace.viewport is not None
        and workspace.viewport.scene is workspace.scene
        and workspace.scene is not None
    )
    assert workspace.scene.stage == 98
    workspace.close()


def test_next_steps(game: Extracted, atlas: Atlas) -> None:
    workspace = MapWorkspace(game, atlas)
    assert workspace.next_steps() == ()
    workspace.choose("area:139:0")
    assert [step.done for step in workspace.next_steps()] == [False] * 4
    assert [step.key for step in workspace.next_steps()] == ["", "W", SAVE_KEY, SEND_KEY]
    workspace.tools.select(Selection(OBJECT, {(0, 0): np.array([0, 1, 2], np.int64)}, {}))
    assert [step.done for step in workspace.next_steps()] == [True, False, False, False]
    workspace.apply_numeric((0.0, 40.0, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
    assert [step.done for step in workspace.next_steps()] == [True, True, False, False]
    job = workspace.send()
    workspace.ended(Job("other", ()), True)
    assert not workspace.next_steps()[3].done
    job = workspace.send()
    workspace.ended(job, True)
    assert workspace.next_steps()[3].done
    assert workspace.message.startswith("Pokke village is in the game: group 0: moved by 0, 40, 0")
    workspace.apply_numeric((0.0, 40.0, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
    assert not workspace.next_steps()[3].done  # a later edit is not in the game yet


def test_steps_of_a_surface_edit(game: Extracted, atlas: Atlas, tmp_path: Path) -> None:
    """Making a wall climbable never reads as a move, and Save ticks once the file has it."""
    workspace = MapWorkspace(game, atlas)
    workspace.choose("area:139:0")
    workspace.tools.set_kind(COLLISION)
    before = [step.text for step in workspace.next_steps()]
    assert before[:2] == ["Pick a collision triangle", "Make it climbable or move it"]
    assert "climbable" in workspace.hint()
    assert workspace.session is not None
    workspace.perform("climb", workspace.session.set_climbable, [(0, 1)], True, 10)
    steps = workspace.next_steps()
    assert steps[1].done and "ove" not in steps[1].text
    assert not steps[2].done
    workspace.sync_renderer()  # the area joins the document
    workspace.doc.save(tmp_path / "map.toml")
    assert workspace.next_steps()[2].done
