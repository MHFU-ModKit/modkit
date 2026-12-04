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
from hypothesis.stateful import run_state_machine_as_test
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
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
from ui_driver.client import Client
from ui_driver.protocol import Reply
from ui_driver.qt.local import LocalDriver, ModalOpened
from ui_driver.qt.serve import Driven
from ui_driver.qt.testing import Plain, off_thread
from ui_driver.transport import Session

from ..monster.conftest import PORT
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
    texts=("", "0", "-1", "1e9", "a/b", "x" * 40, "café"),
    skip_keys=("Ctrl+Q",),
)
CI_SECONDS = 240.0
"""Bound of one in-process hunt; a hang ends there, not in a CI timeout."""
WORKSPACES = ("map", "monster")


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
        document = PortDocument.open(path)
        monsters = MonsterWorkspace()
        monsters.intel_cache[75] = intel75
        scene = Scene.from_bytes(synthetic_pac, "t", manifest=document.manifest, path=path)
        monsters.load(scene, document)
        settings.clear()
        window = Window(Studio([maps, monsters]), settings, native=False)
        window.resize(1000, 700)
        window.show()
        if start.workspace:
            window.studio.switch(start.workspace)
        return window

    return make


class Rejecting:
    """A `LocalDriver` whose watchdog-rejected dialogs are listed in `rejected`, not raised: in
    `ci` every question is patched, so a dialog that still opens is one the patch missed."""

    def __init__(self, driver: LocalDriver) -> None:
        self.driver = driver
        self.rejected: list[str] = []

    def call(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> Reply:
        try:
            return self.driver.call(method, params, **more)
        except ModalOpened as opened:
            self.rejected.append(opened.title)
            return opened.reply or Reply(None, {"ok": True, "ms": 0, "busy": []}, {"errors": []})


@contextmanager
def local(app: Any, tmp_path: Path) -> Iterator[Rejecting]:
    """The driver over `app` on this thread (a thread hop costs ~120 ms a request, a local call
    1 ms); the last window closes after it."""
    try:
        with LocalDriver(app, tmp_path / "shots") as driver:
            yield Rejecting(driver)
    finally:
        app.window.close()


@pytest.mark.parametrize("workspace", WORKSPACES)
def test_the_ci_hunt_finds_nothing(
    workspace: str, make_world: Callable[..., Window], tmp_path: Path
) -> None:
    app = StudioApp(make_world, start_args(["--workspace", workspace]))
    profile = Profile(**{**vars(PROFILE), "reset": ("--workspace", workspace)})
    with local(app, tmp_path) as driver:
        run_state_machine_as_test(machine(driver, profile), settings=ci_settings())
    assert driver.rejected == []


def test_a_found_sequence_breaks_no_invariant(
    make_world: Callable[..., Window], tmp_path: Path
) -> None:
    app = StudioApp(make_world, start_args([]))
    broken = []
    with local(app, tmp_path) as driver:
        for found in sorted(FOUND.glob("*.jsonl")):
            try:
                replay(driver, PROFILE, loads(found.read_text(encoding="utf-8")))
            except Bug as bug:
                broken.append(f"{found.name}: {bug.kind}")
    assert broken == []


def test_a_found_file_replays(make_world: Callable[..., Window], tmp_path: Path) -> None:
    sequence = (
        '{"method":"key","params":{"keys":"Ctrl+Z"}}\n'
        '{"method":"click","params":{"target":"studio/menu_view/next_steps"}}\n'
    )
    app = StudioApp(make_world, start_args([]))
    with local(app, tmp_path) as driver:
        hunt = replay(driver, PROFILE, loads(sequence))
    assert [step["method"] for step in hunt.steps] == ["key", "click"]


# ---- the machine on a plain app: it finds what is planted --------------------------------- #

PLAIN = Profile(main="plain", named=False)


def test_the_hunt_finds_a_slot_that_raises(qtbot: Any, tmp_path: Path) -> None:
    app = Plain()
    app.window.show()
    profile = Profile(main="plain", named=False, skip=(r"/(slow|later)$",))
    with local(app, tmp_path) as driver, pytest.raises(Bug) as caught:
        run_state_machine_as_test(machine(driver, profile), settings=ci_settings(40, shrink=False))
    assert caught.value.kind == "exception"
    assert caught.value.steps[-1] == {"method": "click", "params": {"target": "plain/panel/fail"}}


def test_a_question_is_answered_not_a_bug(qtbot: Any, tmp_path: Path) -> None:
    """Served, since a modal there is a node the hunt acts on and closes."""
    session = Session(tmp_path / "plain")
    session.root.mkdir()
    app = Plain()
    app.window.show()
    driven = Driven(app, session)
    steps = [{"method": "click", "params": {"target": "plain/panel/ask"}}]
    try:
        hunt = off_thread(lambda: replay(Client(driven.handle), PLAIN, steps), CI_SECONDS)
    finally:
        driven.close()
    assert app.window.answers == ["no"]  # Escape closes the box on a display, the button offscreen
    assert hunt.steps[-1]["method"] in ("key", "click")
    app.window.close()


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
