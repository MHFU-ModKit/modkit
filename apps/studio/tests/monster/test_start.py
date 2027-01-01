# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The monster on the start page: the ports, the warm-up before an open, the next steps."""

from pathlib import Path

import pytest
from mhfu import checkout, inject
from mhfu.em.intel import SpeciesIntel
from mhfu_port import donors
from mhfu_port.data import Data
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.workspace import MonsterWorkspace, port_choice, port_game
from mhfu_studio.shell import places
from mhfu_studio.shell.workspace import SEND_KEY

from .conftest import await_errand, warm_up


def test_ports(ports: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    shelf = MonsterWorkspace().start()[0]
    assert shelf.title == "Ports"
    names = {
        choice.path.name: (choice.label, choice.detail)
        for choice in shelf.choices
        if choice.path is not None
    }
    assert names["zinogre.toml"] == ("Zinogre", "on Tigrex (em75)")
    assert names["brute_tigrex.toml"][0] == "Brute Tigrex" and shelf.note == ""
    monkeypatch.setattr(checkout, "root", lambda: None)  # an install
    shelf = MonsterWorkspace().start()[0]
    assert shelf.choices == () and "No ports" in shelf.note and shelf.browse is not None


def test_shown_and_steps(
    loaded_workspace: MonsterWorkspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert MonsterWorkspace().shown() is None and MonsterWorkspace().next_steps() == ()
    assert loaded_workspace.shown() == (
        loaded_workspace.doc.path if loaded_workspace.doc else None,
        "t",
    )
    sess = loaded_workspace.attack_session
    assert sess is not None
    sess.drop_set(2)
    assert [step.done for step in loaded_workspace.next_steps()] == [True, True, False, False]
    assert loaded_workspace.next_steps()[3].key == SEND_KEY
    assert not loaded_workspace.steps_on("Brain")  # a port's steps are not about its brain
    loaded_workspace.select_action(1, 4)
    host = loaded_workspace.host_attacks()
    assert host is not None
    sess.adopt_set(2, host.sets[2].spheres)
    assert [step.done for step in loaded_workspace.next_steps()] == [True, True, False, False]
    sess.edit_volume(0, radius=55.0)
    assert [step.done for step in loaded_workspace.next_steps()] == [True, True, False, False]
    stick = tmp_path / "PSP"
    (stick / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    places.remember(places.MEMSTICK, stick)
    loaded_workspace.send()
    await_errand(loaded_workspace)
    assert loaded_workspace.next_steps()[3].done, loaded_workspace.message
    sess.edit_volume(0, radius=56.0)
    assert not loaded_workspace.next_steps()[3].done


@pytest.mark.parametrize("text", ["", "[source", "source = 5\nport = 5\n", "[source]\ngame = 5\n"])
def test_a_port_file_that_says_nothing_is_still_listed(tmp_path: Path, text: str) -> None:
    path = tmp_path / "odd_one.toml"
    path.write_text(text)
    assert port_game(path) == donors.DEFAULT and port_choice(path).label == "Odd One"


def test_no_warmup_for_a_pac(tmp_path: Path) -> None:
    assert MonsterWorkspace().warmup(tmp_path / "x.pac") is None


def test_warmup_without_the_games(monkeypatch: pytest.MonkeyPatch, ports: Path) -> None:
    for place in places.PLACES:
        monkeypatch.delenv(place.env, raising=False)
    workspace = MonsterWorkspace()
    assert workspace.warmup(ports / "zinogre.toml") is None  # open says what is missing
    with pytest.raises(places.Missing):
        workspace.open(ports / "zinogre.toml")


def test_open_takes_the_warmup(
    games: Data, em75: SpeciesIntel, ports: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = em75
    path = ports / "zinogre.toml"
    warm_up(workspace, path)
    monkeypatch.setattr(Scene, "from_manifest", None)  # open builds nothing now
    workspace.open(path)
    assert workspace.scene is not None and workspace.doc is not None and workspace.doc.path == path
