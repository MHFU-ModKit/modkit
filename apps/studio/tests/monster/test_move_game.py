# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Play in game for an own move: saved, the port's modules on a memory stick in tmp_path, the
move asked of a faked game by name."""

from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from mhfu import inject
from mhfu_live import moves as live_moves
from mhfu_port import layout, manifest, moves
from mhfu_port.data import Data
from mhfu_studio.monster import move_game, runtime
from mhfu_studio.monster.workspace import MonsterWorkspace

from .conftest import await_errand

#: the first test derives every move of the Zinogre: 25 s alone, past a minute on a busy machine
pytestmark = pytest.mark.timeout(240)


@pytest.fixture
def mods(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stick = tmp_path / "PSP"
    (stick / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(stick),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return stick / inject.MODS_SUBDIR


@pytest.fixture
def asked() -> list[tuple[str, bool]]:
    return []


@pytest.fixture
def zinogre(
    games: Data, zinogre_toml: Path, mods: Path, asked: list[tuple[str, bool]]
) -> MonsterWorkspace:
    """The Zinogre with a game that takes every own move asked of it."""
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None
    workspace.open(zinogre_toml)
    workspace.game_session = lambda: nullcontext("session")  # type: ignore[assignment,arg-type,return-value]
    workspace.game_running = lambda: True

    def play_own(live: Any, name: str, force: bool, build: int) -> bool:
        assert live == "session" and build > 0
        asked.append((name, force))
        return True

    workspace.play_own = play_own
    return workspace


def own_and_pair(workspace: MonsterWorkspace) -> tuple[str, str]:
    port_manifest = workspace.manifest
    assert port_manifest is not None
    own = next(name for name, move in port_manifest.moves.items() if move.own)
    pair = next(name for name, move in port_manifest.moves.items() if not move.own)
    return own, pair


def test_saves_deploys_and_asks(
    zinogre: MonsterWorkspace, mods: Path, asked: list[tuple[str, bool]]
) -> None:
    workspace, doc = zinogre, zinogre.doc
    assert doc is not None
    name, _ = own_and_pair(workspace)
    workspace.select_move(name)
    host = manifest.load(doc.path).port  # type: ignore[arg-type]
    inject.write_port_mod(mods, host.name, "old.bin", host.host_species, [77])
    assert workspace.set_move(label="edited, unsaved") and doc.dirty
    assert workspace.play_move_blocker() is None
    workspace.play_move_in_game()
    await_errand(workspace)
    assert asked == [(name, False)] and not doc.dirty, workspace.message
    port_manifest = manifest.load(doc.path)  # type: ignore[arg-type]
    assert port_manifest.moves[name].label == "edited, unsaved"
    lib = mods / layout.LIB
    text = (lib / moves.module_name(port_manifest)).read_text()
    assert f"{name} = {{ entry = " in text
    assert (lib / layout.module_name(port_manifest)).is_file()
    assert (lib / runtime.LIBRARY).read_bytes() == runtime.library().read_bytes()
    assert f'pac = "{port_manifest.port.pac}"' in (mods / f"{host.name}.lua").read_text()
    assert workspace.message.startswith(f"{name} plays in the game; saved, ")
    assert moves.module_name(port_manifest) in workspace.message
    workspace.play_move_in_game(force=True)
    await_errand(workspace)
    assert asked[-1] == (name, True)
    assert workspace.message.endswith("saved, the memory stick's modules were current")


def test_not_taken(zinogre: MonsterWorkspace) -> None:
    name, _ = own_and_pair(zinogre)
    zinogre.select_move(name)
    zinogre.play_own = lambda session, move, force, build: False
    zinogre.play_move_in_game()
    await_errand(zinogre)
    assert zinogre.message.startswith(f"the game did not take {name}: no port rides")


def test_bridge_missing(zinogre: MonsterWorkspace) -> None:
    def play_own(live: Any, name: str, force: bool, build: int) -> bool:
        raise TimeoutError("no ack from cli_bridge.lua")

    zinogre.select_move(own_and_pair(zinogre)[0])
    zinogre.play_own = play_own
    zinogre.play_move_in_game()
    await_errand(zinogre)
    assert zinogre.message == "not played in the game: no ack from cli_bridge.lua"


def test_blocked(zinogre: MonsterWorkspace, mods: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = zinogre
    own, pair = own_and_pair(workspace)
    workspace.select_move(pair)
    assert "rides the base monster's" in (workspace.play_move_blocker() or "")
    workspace.play_move_in_game()
    await_errand(workspace)
    assert (
        workspace.message.startswith("not played in the game: ")
        and "rides the base" in workspace.message
    )
    workspace.select_move(own)
    workspace.game_running = lambda: False
    assert workspace.play_move_blocker() == "no game running: start PPSSPP with the port in a quest"
    workspace.game_running = lambda: True
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(mods.parent / "nowhere"),))
    assert "memory stick" in (workspace.play_move_blocker() or "")


def test_moved_clip_refused(zinogre: MonsterWorkspace, asked: list[tuple[str, bool]]) -> None:
    """A move whose clip the unsaved layout put elsewhere: the game holds the injected build."""
    workspace, doc = zinogre, zinogre.doc
    assert doc is not None
    name, _ = own_and_pair(workspace)
    browser = workspace.browser()
    assert browser is not None
    cid = doc.manifest.clips[doc.manifest.moves[name].clip or ""].id
    current_anim = browser.layout().ids[cid]
    other = next(
        entry
        for entry in sorted(browser.layout().entries)
        if entry != current_anim and entry not in browser.layout().partial
    )
    workspace.edit_clip, workspace.name_buf = cid, ""
    workspace.place_clip(other)
    workspace.select_move(name)
    workspace.play_move_in_game()
    await_errand(workspace)
    assert "in the saved manifest: save, then build and inject" in workspace.message
    assert asked == [] and doc.dirty


def test_the_seam(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, ...]] = []

    def play_own(live: object, name: str, **kwargs: object) -> bool:
        seen.append((live, name, kwargs))
        return True

    monkeypatch.setattr(live_moves, "play_own", play_own)
    assert move_game.play_own("s", "stamp") is True  # type: ignore[arg-type]
    assert move_game.play_own("s", "stamp", force=True, build=7) is True  # type: ignore[arg-type]
    assert seen == [
        ("s", "stamp", {"force": False, "build": 0}),
        ("s", "stamp", {"force": True, "build": 7}),
    ]


def test_a_stale_module(zinogre: MonsterWorkspace) -> None:
    def play_own(live: Any, name: str, force: bool, build: int) -> bool:
        raise live_moves.Stale(f"the port does not run moves module build {build:08X}")

    zinogre.select_move(own_and_pair(zinogre)[0])
    zinogre.play_own = play_own
    zinogre.play_move_in_game()
    await_errand(zinogre)
    assert zinogre.message.startswith("not played in the game: the port does not run moves")


def test_running_scans_at_most_every_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    import ppsspp_debug

    scans: list[int] = []
    monkeypatch.setattr(ppsspp_debug, "emulators", lambda: scans.append(1) or [])
    clock = iter([10.0, 11.0, 12.5])
    running = move_game.Running(ttl=2.0, clock=lambda: next(clock))
    assert [running(), running(), running()] == [False, False, False]
    assert len(scans) == 2
