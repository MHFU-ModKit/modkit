# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What goes to the game with a port's own moves worked out: on one worker, one at a time, and
nowhere once its document is gone."""

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mhfu.findings import Finding
from mhfu.writes import Plan, Pushed
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.combat_edit import FULL
from mhfu_port.brain import hurt, own
from mhfu_port.donors import Prepared
from mhfu_port.manifest import Brain, Manifest, ManifestError, Move
from mhfu_studio.monster import errands, hunt, move_game, port_build, push, runtime
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.port_build import Made
from mhfu_studio.monster.workspace import COUNTING, FIRST, MonsterWorkspace, PortBrain
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import FakeWorkspace, wait_until
from mhfu_studio.shell.workers import Task
from ppsspp_debug import DebuggerError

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
    script: Any = None if workspace.manifest is None else SimpleNamespace(id=1)
    workspace.make_port = lambda manifest, games: Made(maker(manifest), script, script)
    for name in ("derives", "walks"):
        monkeypatch.setattr(runtime, name, lambda manifest: True)
    monkeypatch.setattr(
        runtime,
        "expanded",
        lambda manifest, host, games, source: runtime.HitModule(maker(manifest).manifest, host),
    )
    monkeypatch.setattr(move_game, "deploy", takes("modules", ([], 1)))
    monkeypatch.setattr(move_game, "other_model", lambda *_: None)
    monkeypatch.setattr(hunt, "put", takes("hunt", hunt.Told(True, "t runs it now")))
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


class OneWalk:
    """`own.expand`, whose walk is one thread's: a second one while it is at it is refused."""

    def __init__(self) -> None:
        self.walk = threading.Lock()
        self.second = threading.Event()

    def __call__(self, manifest: Manifest, _: object) -> tuple[Prepared, list[Finding]]:
        if not self.walk.acquire(blocking=False):
            self.second.set()
            raise ValueError("two threads are at one walk")
        try:
            self.second.wait(0.3)
            return Prepared(manifest), []
        finally:
            self.walk.release()


@pytest.fixture
def spliced(monkeypatch: pytest.MonkeyPatch) -> None:
    """A splice that came as far as the derived manifest."""
    said = finding_at("error", "TEST", "spliced")
    report = SimpleNamespace(findings=[said])
    monkeypatch.setattr(port_build, "splice_report", lambda *_: report)


@pytest.mark.parametrize("splice_first", [True, False])
def test_a_splice_and_a_send_derive_one_after_the_other(
    bare_brain: MonsterWorkspace,
    spliced: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    splice_first: bool,
) -> None:
    monkeypatch.setattr(own, "expand", OneWalk())
    monkeypatch.setattr(hurt, "expand", lambda manifest, _: (manifest, []))
    monkeypatch.setattr(port_build.build, "build", lambda *_: None)
    monkeypatch.setattr(bare_brain, "games", lambda _: None)
    monkeypatch.setattr(bare_brain, "mods_dir", lambda: tmp_path)
    for start in (bare_brain.splice_port, bare_brain.send)[:: 1 if splice_first else -1]:
        start()
    await_errand(bare_brain)
    assert bare_brain.message == "send failed: error spliced [TEST]"
    wait_until(lambda: not bare_brain.splicing())
    made = bare_brain.port_brain()
    assert made is not None and made.errors == ("error spliced [TEST]",)
    assert set(bare_brain.workers.pools) == {errands.POOL}


def test_what_a_port_derives_stays_while_its_tables_change(
    bare_brain: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    derived: list[tuple[Brain, object]] = []
    spliced: list[tuple[object, object]] = []

    def expand(manifest: Manifest, games: object) -> tuple[Prepared, list[Finding]]:
        assert manifest.brain is not None
        derived.append((manifest.brain, games))
        return Prepared(manifest), []

    def report(manifest: Manifest, *_: object) -> SimpleNamespace:
        assert manifest.brain is not None
        spliced.append((manifest.brain.cells, manifest.brain.combo, [*manifest.brain.table]))
        return SimpleNamespace(findings=[finding_at("error", "TEST", "spliced")])

    monkeypatch.setattr(own, "expand", expand)
    monkeypatch.setattr(port_build, "splice_report", report)
    games = ["one"]
    monkeypatch.setattr(bare_brain, "games", lambda _: games[0])
    doc = bare_brain.doc
    assert doc is not None
    cells: dict[str, dict[str, int | str]] = {"23:00000001": {"23:00000002": 4}}
    combo = {"mine": ["1,1"]}
    one = {"of": "23:00000001", "when": "if_enraged"}
    for change in (
        lambda manifest: None,
        lambda manifest: setattr(manifest.brain, "cells", cells),
        lambda manifest: setattr(manifest.brain, "combo", combo),
        lambda manifest: setattr(manifest.brain, "table", {"first": one, "second": one}),
        lambda manifest: setattr(manifest.brain, "table", {"second": one, "first": one}),
        lambda manifest: setattr(manifest.brain, "fatigue", True),
        lambda manifest: games.__setitem__(0, "two") or setattr(manifest.brain, "cells", {}),
    ):
        doc.edit(change)
        bare_brain.splice_port()
        wait_until(lambda: not bare_brain.splicing())
    used = [(brain.fatigue, which) for brain, which in derived]
    assert used == [(False, "one"), (True, "one"), (True, "two")]
    assert not any(brain.cells or brain.combo or brain.table for brain, _ in derived)
    order = ["second", "first"]
    assert spliced == [
        ({}, {}, []),
        (cells, {}, []),
        (cells, combo, []),
        (cells, combo, ["first", "second"]),
        (cells, combo, order),
        (cells, combo, order),
        ({}, combo, order),
    ]


def test_a_splice_says_what_does_not_fit_and_its_own_moves(
    bare_brain: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = [
        finding_at("warning", FULL, "no room", "x"),
        finding_at("warning", "TEST", "other", "y"),
        finding_at("warning", "RESTART_LOOP", "plays nothing", "z"),
    ]
    monkeypatch.setattr(own, "expand", lambda manifest, _: (Prepared(manifest), []))
    spliced = SimpleNamespace(moves={"spin": ("enter 16 0 0",)})
    report = SimpleNamespace(findings=found, built=None, spliced=spliced)
    monkeypatch.setattr(port_build, "splice_report", lambda *_: report)
    monkeypatch.setattr(port_build, "spliced_file", lambda *_: None)
    manifest = bare_brain.manifest
    assert manifest is not None
    made = port_build.PortMaker().splice(manifest, None)
    assert (made.misfits, made.moves) == (("no room",), spliced.moves)
    assert made.stalls == {"z"}


@pytest.fixture
def splicing(port: MonsterWorkspace) -> list[Manifest]:
    """`port` with a `[brain]`; the manifests a splice of it started with."""
    started: list[Manifest] = []
    port.splice_brain = lambda manifest, _: started.append(manifest) or PortBrain()
    assert port.doc is not None
    port.doc.edit(lambda manifest: setattr(manifest, "brain", Brain(donor=23)))
    port.sync()
    return started


def test_a_send_says_what_it_waits_for(
    port: MonsterWorkspace, maker: Maker, sent: list[str], splicing: Any
) -> None:
    port.splice_brain = lambda manifest, _: maker(manifest) and PortBrain()
    port.splice_port()
    wait_until(lambda: bool(maker.made))
    port.send()
    assert port.message.endswith(" (waits until this ends: splice the brain of t)")
    maker.gate.set()
    await_errand(port)
    assert port.message.endswith("in the hunt t runs it now") and maker.most == 1
    assert sent == ["modules", "hunt"]
    assert port.port_brain() == PortBrain() and not port.workers.running(errands.POOL)


def test_a_port_s_send_waits_for_a_count(port: MonsterWorkspace, splicing: Any) -> None:
    assert port.send_blocker() is None
    port.count._job = Task(Future())
    assert port.send_blocker() == COUNTING


def test_play_says_what_went_where(
    port: MonsterWorkspace, maker: Maker, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sent = [tmp_path / "brain" / "t.mhai", tmp_path / "mods" / "lib" / "t_moves.lua"]
    monkeypatch.setattr(move_game, "deploy", lambda *_: (sent, 1))
    maker.gate.set()
    port.play_move_in_game()
    await_errand(port)
    assert port.message.endswith("; saved, t.mhai, t_moves.lua sent to the memory stick")


def test_an_edit_takes_a_waiting_splice_out_of_the_way(
    port: MonsterWorkspace, maker: Maker, splicing: list[Manifest]
) -> None:
    port.send()
    port.splice_port()
    assert port.doc is not None and port.splicing()
    port.edit("", lambda: port.doc.edit(lambda manifest: setattr(manifest.port, "name", "other")))
    assert not port.workers.pending()[1:], "the Brain tab need not be looked at"
    maker.gate.set()
    await_errand(port)
    port.send()
    await_errand(port)
    assert splicing == [] and len(maker.made) == 2 and port.port_brain() is None


@pytest.mark.parametrize("leave", ["load", "close"])
def test_a_waiting_splice_goes_with_its_document(
    port: MonsterWorkspace,
    maker: Maker,
    sent: list[str],
    splicing: list[Manifest],
    synthetic_pac: bytes,
    leave: str,
) -> None:
    port.send()
    port.splice_port()
    worker = port.workers.pools[errands.POOL]
    if leave == "load":
        port.load(Scene.from_bytes(synthetic_pac, "other"))
        port.errands.drop()
    else:
        port.close()
    maker.gate.set()
    worker.shutdown(wait=True)
    assert splicing == [] and sent == [] and port.workers.pending() == []


def test_what_a_splice_refuses_with_is_words_and_a_bug_is_raised_once(
    port: MonsterWorkspace, splicing: Any
) -> None:
    def fails(error: Exception) -> None:
        port.splice_brain = lambda *_: (_ for _ in ()).throw(error)
        port._splice = None
        port.splice_port()
        assert port._splice is not None
        wait_until(port._splice[1].done)

    for error in (DebuggerError("memory", "refused"), KeyError("refused")):
        fails(error)
        made = port.port_brain()
        assert made is not None and "refused" in made.errors[0]
    fails(RuntimeError("a bug"))
    with pytest.raises(RuntimeError, match="a bug"):
        port.splicing()
    assert port.port_brain() is None and not port.splicing()
