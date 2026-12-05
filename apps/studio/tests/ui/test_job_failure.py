# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A job that fails is an app error to the driver, wherever it ends: in the action that started it
or in the `wait` that follows."""

from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu_studio.shell.workspace import Job
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from ui_driver.protocol import events_in
from ui_driver.qt.local import LocalDriver

from .test_job import Sender, python

Make = Callable[..., Window]


@pytest.mark.parametrize(("code", "errors"), [("import sys; sys.exit(3)", 1), ("pass", 0)])
def test_a_failed_job_shows_in_the_waits_events(
    make_window: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, errors: int
) -> None:
    python(monkeypatch, f"import time; time.sleep(0.5); {code}")
    window = make_window(Sender(Job("push", ())))
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path) as driver:
        driver.raw("click", {"target": "studio/send", "timeout": 0.1})
        waited = driver.raw("wait", {"for": "idle", "timeout": 30})
    got = events_in(waited)["errors"]
    assert len(got) == errors
    assert errors == 0 or got[0]["source"] == "app" and "failed (3)" in got[0]["message"]
