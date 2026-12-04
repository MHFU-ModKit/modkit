# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Fixtures every studio test shares; game data comes from modkit-testing (`mhfu_data`).

Qt tests live in directories named `ui/` and are not collected where Qt cannot load (CI has
neither a display nor Qt's system libraries) or pytest-qt is not installed (`--no-group qt`).
"""

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from ui_driver.qt import loads, offscreen

PORTS = Path(__file__).parents[3] / "ports"


if loads(need_pytest_qt=True):
    # no windows on screen unless asked: offscreen draws every widget, but has no GL, so the
    # few tests of a real GL window skip; MHFU_UI_DISPLAY=1 runs them on the display
    if not os.environ.get("MHFU_UI_DISPLAY"):
        offscreen(force=False)
    from mhfu_studio.ui.app import prepare

    prepare()  # GL 3.3 core for every QOpenGLWidget: before pytest-qt makes the QApplication
else:
    collect_ignore_glob = ["ui/*", "*/ui/*"]


@pytest.fixture(autouse=True)
def _places(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No saved setting, guess, memory-stick variable, lane or brains folder of the user's reaches
    a test: a save never lands in the checkout's `brains/`."""
    from mhfu import inject
    from mhfu_studio.shell import places, settings

    monkeypatch.setattr(settings, "store", settings.Memory())
    monkeypatch.setattr(places, "GUESS_FROM", tmp_path / "guess")
    monkeypatch.delenv(inject.MEMSTICK_ENV, raising=False)
    monkeypatch.delenv(inject.LANE_ENV, raising=False)
    monkeypatch.setenv(places.BRAINS.env, str(tmp_path / "brains"))


@pytest.fixture(scope="session")
def gl_context() -> Iterator[Any]:
    """A headless moderngl context, or a skip that says why there is none."""
    try:
        from mhfu_studio.shell.context import ContextError, headless
    except ImportError as error:
        pytest.skip(f"no GL layer: {error}")
    try:
        ctx = headless()
    except ContextError as error:
        pytest.skip(str(error))
    yield ctx
    ctx.release()


@pytest.fixture(scope="session")
def ports() -> Path:
    """modkit's ports/ directory of port manifests."""
    return PORTS


# ---- Qt (use from a `ui/` directory, where Qt is known to load) ----


@pytest.fixture
def gl_back() -> Iterator[None]:
    """After a test that showed a GL view, the context current before it is current again."""
    from mhfu_studio.shell.context import borrowed

    with borrowed():
        yield


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every unsaved-edits question answers "discard" (Revert: yes), so a teardown never
    blocks; the questions and warnings land here."""
    from mhfu_studio.ui import dialogs

    got: list[Any] = []

    def confirm(parent: object, names: list[str]) -> str:
        got.append(list(names))
        return "discard"

    monkeypatch.setattr(dialogs, "confirm_unsaved", confirm)
    monkeypatch.setattr(dialogs, "confirm_revert", lambda parent, name: got.append(name) or True)
    monkeypatch.setattr(dialogs, "warn", lambda *args: got.append(args[1:]))
    return got


@pytest.fixture
def hunting_dialogs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """File, folder, picture, text and colour questions answer a cancel or something under the
    returned folder, so no dialog opens and nothing is written outside it."""
    from mhfu_studio.ui import dialogs
    from PySide6.QtGui import QColor, QImage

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
    monkeypatch.setattr(dialogs, "ask_text", lambda *args, **kwargs: "hunted")
    monkeypatch.setattr(dialogs, "ask_colour", lambda *args: QColor(10, 20, 30))
    return folder


@pytest.fixture
def press(qtbot: Any) -> Callable[..., None]:
    """`press(widget, key, modifiers)`: a key click once the widget's window is active and the
    widget has focus, which a shortcut needs. Offscreen activates a shown window at once, a display
    (`MHFU_UI_DISPLAY`) only later."""
    from PySide6.QtCore import Qt  # this conftest also loads where Qt does not
    from PySide6.QtTest import QTest

    def press_key(widget: Any, key: Any, modifiers: Any = Qt.KeyboardModifier.NoModifier) -> None:
        window = widget.window()
        with qtbot.waitActive(window):
            window.show()
            window.activateWindow()
        widget.setFocus()
        QTest.keyClick(widget, key, modifiers)

    return press_key


@pytest.fixture
def make_window(qtbot: Any, tmp_path: Path) -> Callable[..., Any]:
    """`make_window(*workspaces)`: a shown `Window` over them (two fakes by default), with
    its settings in `tmp_path`."""
    from mhfu_studio.shell.studio import Studio
    from mhfu_studio.ui.testing import FakeWorkspace
    from mhfu_studio.ui.window import Window
    from PySide6.QtCore import QSettings

    def make(*workspaces: Any, show: bool = True, native: bool | None = None) -> Window:
        found = list(workspaces) or [FakeWorkspace("map", ".toml"), FakeWorkspace("monster")]
        settings = QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat)
        window = Window(Studio(found), settings, native=native)
        qtbot.addWidget(window)
        if show:
            window.resize(1000, 700)
            window.show()
            qtbot.waitExposed(window)
        return window

    return make
