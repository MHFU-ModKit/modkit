# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Bug hunting: a hypothesis machine drives the real window through the driver on synthetic
documents (`ci`), every found sequence replays and must break no invariant, and `MHFU_HUNT=deep`
hunts a served `studio open --agent` for as long as `MHFU_HUNT_MINUTES` says."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from hypothesis.errors import Flaky
from hypothesis.stateful import run_state_machine_as_test
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import dialogs
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from modkit_testing.gui import (
    Bug,
    Profile,
    ci_settings,
    hunt_until,
    loads,
    machine,
    replay,
)
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QImage
from ui_driver.client import Client
from ui_driver.qt.serve import Driven
from ui_driver.qt.testing import Plain, off_thread
from ui_driver.transport import Session

from ..monster.conftest import PORT, load_port
from .test_names import (  # noqa: F401  # fixtures the synthetic documents need
    _no_game_data,
    atlas,
    game,
    intel75,
    make_pair,
    species,
    synthetic_pac,
)

__all__ = ["_no_game_data", "atlas", "game", "intel75", "make_pair", "species", "synthetic_pac"]

# the hunt reads an uncaught slot exception as an event of its step; pytest-qt would fail the test
# at the end instead, without the steps
pytestmark = pytest.mark.qt_no_exception_capture

FOUND = Path(__file__).parent / "hunting" / "found"
"""Found sequences, one JSON-lines file each: `replay` must meet no bug in any."""
GAME_REACHING = (
    r"(^|/)(send|push|send_to_game|in_game|play_clip|play_seq|watch|fire|catch|following"
    r"|counting|restore|quit)(\.|$)"
)
"""Paths of controls that reach a lane or end the app; the hunt never acts on them."""
PROFILE = Profile(
    skip=(GAME_REACHING,),
    texts=("", "0", "-1", "1e9", "a/b", "x" * 40),
    skip_keys=("Ctrl+Q",),
    slow=r"/tile\.",  # a start page tile opens a document
)
CI_SECONDS = 240.0
"""Bound of one in-process hunt; a hang ends there, not in a CI timeout."""
WORKSPACES = ("map", "monster")


@pytest.fixture
def hunting_dialogs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The questions a platform answers natively (file, folder, picture, colour) answer a cancel
    or something under the returned folder; the others open as dialogs the hunt closes."""
    folder = tmp_path / "answers"
    folder.mkdir()
    picture = folder / "picture.png"
    QImage(4, 4, QImage.Format.Format_RGB32).save(str(picture))

    def directory(parent: object, name: str, title: str, start: str = "") -> Path:
        (folder / name).mkdir(exist_ok=True)
        return folder / name

    monkeypatch.setattr(dialogs, "ask_open", lambda parent, studio: None)
    monkeypatch.setattr(dialogs, "ask_folder", lambda parent, place: None)
    monkeypatch.setattr(dialogs, "ask_directory", directory)
    monkeypatch.setattr(dialogs, "ask_picture", lambda parent, title: picture)
    monkeypatch.setattr(dialogs, "ask_save_as", lambda parent, workspace: folder / "saved.toml")
    monkeypatch.setattr(dialogs, "ask_colour", lambda *args: QColor(10, 20, 30))
    return folder


@pytest.fixture
def make_world(
    game: Any,
    atlas: Any,
    synthetic_pac: bytes,
    intel75: Any,
    tmp_path: Path,
    hunting_dialogs: Path,
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[argparse.Namespace], Window]:
    """`make(start)`: a shown window over both workspaces on the synthetic documents, each time
    a new one, so an example never sees another's edits."""
    monkeypatch.chdir(tmp_path)  # an export writes relative to the working directory
    settings = QSettings(str(tmp_path / "hunt.ini"), QSettings.Format.IniFormat)
    path = tmp_path / "hunted.toml"

    def make(start: argparse.Namespace) -> Window:
        maps = MapWorkspace(game, atlas)
        maps.load_stage(139, row=0)
        path.write_text(PORT, encoding="utf-8")
        monsters = load_port(PortDocument.open(path), synthetic_pac, intel75, path)
        settings.clear()
        window = Window(Studio([maps, monsters]), settings, native=False)
        window.resize(1000, 700)
        window.show()
        if start.workspace:
            window.studio.switch(start.workspace)
        return window

    return make


@contextmanager
def served(app: Any, tmp_path: Path) -> Iterator[Client]:
    """An in-memory client of `app`'s driver; the last window closes after it."""
    session = Session(tmp_path / "session")
    session.root.mkdir()
    driven = Driven(app, session)
    try:
        yield Client(driven.handle)
    finally:
        driven.close()
        app.window.close()


@pytest.mark.parametrize("workspace", WORKSPACES)
def test_the_ci_hunt_finds_nothing(
    workspace: str, make_world: Callable[..., Window], tmp_path: Path
) -> None:
    app = StudioApp(make_world, start_args(["--workspace", workspace]))
    profile = Profile(**{**vars(PROFILE), "reset": ("--workspace", workspace)})
    with served(app, tmp_path) as client:
        off_thread(
            lambda: run_state_machine_as_test(machine(client, profile), settings=ci_settings()),
            CI_SECONDS,
        )


def test_a_found_sequence_breaks_no_invariant(
    make_world: Callable[..., Window], tmp_path: Path
) -> None:
    app = StudioApp(make_world, start_args([]))

    def replay_all(client: Client) -> list[str]:
        broken = []
        for found in sorted(FOUND.glob("*.jsonl")):
            try:
                replay(client, PROFILE, loads(found.read_text(encoding="utf-8")))
            except Bug as bug:
                broken.append(f"{found.name}: {bug.kind}")
        return broken

    with served(app, tmp_path) as client:
        assert off_thread(lambda: replay_all(client), CI_SECONDS) == []


def test_a_found_file_replays(make_world: Callable[..., Window], tmp_path: Path) -> None:
    sequence = (
        '{"method":"key","params":{"keys":"Ctrl+Z"}}\n'
        '{"method":"click","params":{"target":"studio/menu_view/next_steps"}}\n'
    )
    app = StudioApp(make_world, start_args([]))
    with served(app, tmp_path) as client:
        hunt = off_thread(lambda: replay(client, PROFILE, loads(sequence)), CI_SECONDS)
    assert [step["method"] for step in hunt.steps] == ["key", "click"]


# ---- the machine on a plain app: it finds what is planted --------------------------------- #

PLAIN = Profile(main="plain", named=False)


def test_the_hunt_finds_a_slot_that_raises(qtbot: Any, tmp_path: Path) -> None:
    """The plain app's Fail button raises in its slot: the hunt reports it as an exception at
    that click. Hypothesis may also call the replay of the failing example flaky (the event of a
    posted click can land one step late); that too is the bug seen."""
    app = Plain()
    app.window.show()
    profile = Profile(main="plain", named=False, skip=(r"^plain/(?!panel/(fail|apply)$)",))
    settings = ci_settings(10, 6, shrink=False)
    with served(app, tmp_path) as client, pytest.raises((Bug, Flaky)) as caught:
        off_thread(
            lambda: run_state_machine_as_test(machine(client, profile), settings=settings),
            CI_SECONDS,
        )
    if isinstance(caught.value, Bug):
        assert caught.value.kind == "exception"
        assert caught.value.steps[-1] == {
            "method": "click",
            "params": {"target": "plain/panel/fail"},
        }


def test_a_question_is_answered_not_a_bug(qtbot: Any, tmp_path: Path) -> None:
    """A modal is a node the hunt closes: Escape on a display, the No button offscreen."""
    app = Plain()
    app.window.show()
    steps = [{"method": "click", "params": {"target": "plain/panel/ask"}}]
    with served(app, tmp_path) as client:
        hunt = off_thread(lambda: replay(client, PLAIN, steps), CI_SECONDS)
        assert app.window.answers == ["no"]
    assert hunt.steps[-1]["method"] in ("key", "click")


# ---- deep --------------------------------------------------------------------------------- #

DEEP = os.environ.get("MHFU_HUNT") == "deep"
GAME_DATA = {key: os.environ[key] for key in ("MHFU_DATA", "MHP3RD_DATA") if key in os.environ}
"""The extractions as the session had them: the autouse `_no_game_data` hides them from the
tests, a deep hunt wants them."""
STUDIO = Path(sys.executable).with_name("studio")


@contextmanager
def studio_process(workspace: str, document: Path) -> Iterator[Client]:
    """`studio open --agent` on a fresh session directory; its client, and the process gone
    after, whatever happened."""
    root = Path(tempfile.mkdtemp(prefix="hunt", dir=Path.home() / ".cache" / "modkit" / "agent"))
    process = subprocess.Popen(
        [str(STUDIO), "open", "--agent", str(root), "--workspace", workspace, str(document)],
        env={**os.environ, **GAME_DATA},
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with Client.session(root, timeout=120.0, reply_timeout=180.0) as client:
            yield client
    finally:
        process.kill()
        process.wait()
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(not DEEP, reason="MHFU_HUNT=deep runs the long hunt")
def test_the_deep_hunt(tmp_path: Path, ports: Path) -> None:
    """Minutes of hunting on the served studio: found sequences land in `MHFU_HUNT_OUT`."""
    minutes = float(os.environ.get("MHFU_HUNT_MINUTES", "30"))
    out = Path(os.environ["MHFU_HUNT_OUT"])
    (Path.home() / ".cache" / "modkit" / "agent").mkdir(parents=True, exist_ok=True)
    document = tmp_path / "zinogre.toml"
    shutil.copy(ports / "zinogre.toml", document)  # a save lands here, not in the checkout
    profiles = [
        Profile(**{**vars(PROFILE), "strict": True, "reset": ("--workspace", name, str(document))})
        for name in WORKSPACES
    ]
    written = hunt_until(lambda: studio_process("monster", document), profiles, minutes * 60, out)
    assert written == [], f"{len(written)} bugs found; see {out}"
