# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What goes to the game with a port's own moves worked out: on one worker, one at a time, and
nowhere once its document is gone."""

import threading
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from mhfu.writes import Plan, Pushed
from mhfu_port.donors import Prepared
from mhfu_port.manifest import Manifest, ManifestError, Move
from mhfu_studio.monster import errands, move_game, push, runtime
from mhfu_studio.monster.workspace import FIRST, MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import FakeWorkspace

from .conftest import await_errand, until_done


class Maker:
    """The derivation, held until `gate` is set: who asked, on which thread, and how many ran at
    once."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.threads: list[str] = []
        self.made: list[Manifest] = []
        self.running = self.most = 0
        self.error: Exception | None = None

    def __call__(self, manifest: Manifest) -> Prepared:
        self.running += 1
        self.most = max(self.most, self.running)
        self.threads.append(threading.current_thread().name)
        self.made.append(manifest)
        assert self.gate.wait(20)
        self.running -= 1
        if self.error is not None:
            raise self.error
        return Prepared(manifest)


@pytest.fixture
def maker() -> Iterator[Maker]:
    made = Maker()
    yield made
    made.gate.set()  # a worker left waiting holds the interpreter at exit


@pytest.fixture
def sent() -> list[str]:
    """What reached the game or a file."""
    return []


@pytest.fixture
def port(
    loaded_workspace: MonsterWorkspace,
    maker: Maker,
    sent: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MonsterWorkspace:
    """A port whose own moves are derived by `maker`, with a game and a stick that take all."""

    def takes(what: str, answer: Any) -> Callable[..., Any]:
        return lambda *_args, **_kwargs: sent.append(what) or answer

    workspace = loaded_workspace
    monkeypatch.setattr(runtime, "derives", lambda manifest: True)
    monkeypatch.setattr(
        runtime, "expanded", lambda manifest, games, source: (maker(manifest), source)
    )
    monkeypatch.setattr(move_game, "make", lambda manifest, games: (maker(manifest), None))
    monkeypatch.setattr(move_game, "deploy", takes("modules", ([], 1)))
    module = tmp_path / "t_hit.lua"
    monkeypatch.setattr(runtime, "ship", takes("stick", runtime.Deployment(module, None)))
    monkeypatch.setattr(runtime, "export", takes("file", module))
    monkeypatch.setattr(push, "to_game", takes("push", Pushed(Plan(()), 0.0)))
    monkeypatch.setattr(workspace, "games", lambda manifest: None)
    monkeypatch.setattr(workspace, "mods_dir", lambda: tmp_path)
    monkeypatch.setattr(workspace, "entry_in_game", lambda clip: 0)
    workspace.game_session = lambda: nullcontext("session")  # type: ignore[assignment,arg-type,return-value]
    workspace.game_running = lambda: True
    workspace.play_own = lambda session, name, force, module: sent.append(name) is None
    assert workspace.doc is not None
    workspace.doc.edit(lambda manifest: manifest.moves.update(stamp=Move(clip="walk")))
    workspace.move = "stamp"
    return workspace


ACTIONS = {
    "play_move_in_game": ("playing ", ["modules", "MOVE"]),
    "send": ("sending ", ["stick"]),
    "push": ("pushing ", ["push"]),
    "export_hit": ("writing ", ["file"]),
}


@pytest.mark.parametrize("action", ACTIONS)
def test_only_the_worker_derives(
    port: MonsterWorkspace, maker: Maker, sent: list[str], action: str
) -> None:
    says, reaches = ACTIONS[action]
    getattr(port, action)()
    assert port.message.startswith(says) and port.message.endswith(FIRST) and sent == []
    maker.gate.set()
    await_errand(port)
    assert sent == [port.move if what == "MOVE" else what for what in reaches], port.message
    assert len(maker.threads) == 1 and maker.threads[0].startswith(errands.POOL)
    assert port.errands.busy is None


def test_the_next_one_waits(port: MonsterWorkspace, maker: Maker, sent: list[str]) -> None:
    port.play_move_in_game()
    busy = f"busy: playing {port.move} in the game"
    assert port.play_move_blocker() == port.send_blocker() == port.push_blocker() == busy
    for action in ACTIONS:
        getattr(port, action)()
        assert port.message.endswith(busy), action
    maker.gate.set()
    await_errand(port)
    assert port.message.startswith(f"{port.move} plays in the game; ")
    assert (maker.most, len(maker.made)) == (1, 1) and "stick" not in sent
    assert port.play_move_blocker() is None and port.send_blocker() is None


def test_it_takes_the_document_as_it_was_asked(port: MonsterWorkspace, maker: Maker) -> None:
    asked = port.manifest
    port.send()
    assert port.doc is not None
    port.doc.edit(lambda manifest: setattr(manifest.hurtboxes[0], "radius", 77.0))
    maker.gate.set()
    await_errand(port)
    assert maker.made == [asked] and port._sent is asked and port.manifest is not asked


@pytest.mark.parametrize("leave", ["open", "close"])
def test_nothing_goes_out_for_a_document_that_is_gone(
    port: MonsterWorkspace,
    maker: Maker,
    sent: list[str],
    leave: str,
    synthetic_pac: bytes,
    tmp_path: Path,
) -> None:
    port.play_move_in_game()
    name, worker = port.move, port.workers.pools[errands.POOL]
    if leave == "open":
        other = tmp_path / "other.pac"
        other.write_bytes(synthetic_pac)
        port.open(other)
        assert port.message == f"opened other.pac; no longer playing {name} in the game"
    else:
        port.close()
    assert port.errands.busy is None and port.finished() is None
    maker.gate.set()
    worker.shutdown(wait=True)
    assert len(maker.made) == 1 and sent == []


def test_a_refusal_is_a_message(port: MonsterWorkspace, maker: Maker, sent: list[str]) -> None:
    maker.error = ManifestError("no donor pair")
    maker.gate.set()
    port.send()
    await_errand(port)
    assert port.message == "send failed: no donor pair" and sent == []
    assert port._sent is None and port.send_blocker() is None


def test_the_studio_takes_it_whatever_is_shown(port: MonsterWorkspace, maker: Maker) -> None:
    studio = Studio([port, FakeWorkspace("map")])
    port.send()
    studio.switch("map")
    assert studio.busy()[0].startswith("derive: sending the hitboxes (running ")
    studio.poll()
    assert port.errands.busy is not None
    maker.gate.set()
    until_done(port)
    studio.poll()
    assert port.errands.busy is None and studio.busy() == [] and not studio.message
    studio.switch("monster")
    assert studio.message.startswith("sent t_hit.lua to ")


def test_a_bug_is_the_studios_to_say(port: MonsterWorkspace, maker: Maker) -> None:
    studio = Studio([port])
    maker.error = RuntimeError("a bug")
    maker.gate.set()
    studio.act("send", port.send)()
    until_done(port)
    studio.poll()
    assert studio.message == "monster: RuntimeError: a bug" and studio.failures == 1
    assert port.errands.busy is None and port.send_blocker() is None
