# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import sys
from collections.abc import Callable
from typing import Any

import pytest
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell import studio as studio_module
from mhfu_studio.shell.workspace import Job
from mhfu_studio.ui.job import ProcessRunner
from mhfu_studio.ui.testing import FakeWorkspace
from mhfu_studio.ui.window import Window
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

Make = Callable[..., Window]
LONG = 60_000


class Sender(FakeWorkspace):
    def __init__(self, job: Job | None = None, why: str | None = None) -> None:
        super().__init__("map", ".toml")
        self.job, self.why = job, why

    def send_blocker(self) -> str | None:
        return self.why

    def send(self) -> Job | None:
        return self.job


def python(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    """Every job runs `code` instead of the studio's command line."""
    monkeypatch.setattr(studio_module, "command", lambda job: [sys.executable, "-c", code])


def tip(text: str) -> str:
    """An action's tip without the key it ends with."""
    return text.rsplit(" (", 1)[0]


def test_send_runs_a_job(make_window: Make, qtbot: Any) -> None:
    window = make_window(Sender(Job("help", ("--help",))), FakeWorkspace("monster"))
    studio = window.studio
    assert isinstance(studio.runner, ProcessRunner)
    assert window.bar.send.isEnabled() and window.bar.send.text() == "Send to game"
    assert not window.stop_action.isEnabled()
    window.send_action.trigger()
    window.sync()
    assert (
        studio.job is not None
        and window.bar.send.text() == "Stop"
        and window.bar.send.property("busy")
    )
    assert tip(window.bar.send.toolTip()) == "Stops help" and studio.message == "help…"
    assert not window.send_action.isEnabled() and tip(window.send_action.toolTip()) == "busy: help"
    assert window.stop_action.isEnabled()
    qtbot.waitUntil(lambda: studio.job is None, timeout=LONG)
    window.sync()
    assert studio.message == "help: done" and any("usage" in line for line in studio.log)
    assert window.bar.send.text() == "Send to game" and not window.bar.send.property("busy")
    log = window.show_log()
    assert "usage" in log.text.toPlainText() and not log.stop.isEnabled()
    log.copy.click()
    assert QGuiApplication.clipboard().text() == "\n".join(studio.log)


def test_send_blocked(make_window: Make) -> None:
    window = make_window(Sender(why="no section loaded"), FakeWorkspace("monster"))
    assert not window.bar.send.isEnabled() and tip(window.bar.send.toolTip()) == "no section loaded"
    assert not window.send_action.isEnabled()
    window.studio.switch("monster")
    window.sync()
    assert tip(window.bar.send.toolTip()) == "nothing here goes to the game"


def test_stdin_lines(make_window: Make, qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    python(monkeypatch, "import sys; print(sys.stdin.read().upper(), end='')")
    window = make_window()
    window.studio.start(Job("shout", (), b"one\r\ntwo"))
    qtbot.waitUntil(lambda: window.studio.job is None, timeout=LONG)
    assert window.studio.log[-3:] == ["ONE", "TWO", "[exit 0]"]


def test_stop(make_window: Make, qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    python(monkeypatch, "import time; print('up'); time.sleep(60)")
    window = make_window()
    studio = window.studio
    studio.start(Job("nap", ()))
    qtbot.waitUntil(lambda: "up" in studio.log, timeout=LONG)
    log = window.show_log()
    assert log.stop.isEnabled() and "up" in log.text.toPlainText()
    log.stop.click()
    qtbot.waitUntil(lambda: studio.job is None, timeout=LONG)
    assert studio.message == "nap: stopped"


def test_second_send_does_not_stop(
    make_window: Make, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    python(monkeypatch, "import time; time.sleep(60)")
    window = make_window(Sender(Job("push", ())), FakeWorkspace("monster"))
    studio = window.studio
    window.send_action.trigger()
    window.sync()
    job = studio.job
    window.send_action.trigger()
    studio.send()
    assert studio.job is job and studio.message == "busy: push"
    assert window.stop_action.shortcut().toString() == "Ctrl+."
    qtbot.mouseClick(window.bar.send, Qt.MouseButton.LeftButton)  # reads Stop while busy
    qtbot.waitUntil(lambda: studio.job is None, timeout=LONG)
    assert studio.message == "push: stopped"


def test_start_fails(make_window: Make, qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(studio_module, "command", lambda job: ["/nonexistent/studio"])
    window = make_window()
    window.studio.start(Job("ghost", ()))
    qtbot.waitUntil(lambda: window.studio.job is None, timeout=LONG)
    assert (
        window.studio.log[-2].startswith("could not start") and window.studio.log[-1] == "[exit -1]"
    )
    assert window.studio.message == "ghost: failed (-1), see the log"


def test_close_ends_the_job(make_window: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    python(monkeypatch, "import time; time.sleep(60)")
    window = make_window()
    window.studio.start(Job("nap", ()))
    assert window.close() and window.studio.job is None


def test_message_tip(make_window: Make) -> None:
    window = make_window()
    window.studio.message = "x" * 400
    window.sync()
    assert window.message.toolTip() == "x" * 400


def test_send_says_what_it_sends(make_window: Make) -> None:
    sender = Sender(Job("help", ("--help",)))
    sender.send_label = "Send hitboxes to game"
    window = make_window(sender, FakeWorkspace("monster"))
    window.sync()
    assert window.bar.send.text() == "Send hitboxes to game"
    assert MonsterWorkspace.send_label == "Send hitboxes to game"
