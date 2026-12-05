# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Bug hunting: a hypothesis machine drives the HUD through the driver on the fake quest (`ci`),
every found sequence replays and must break no invariant, `MHFU_HUNT=deep` hunts a served
`hud --agent` for `MHFU_HUNT_MINUTES`."""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis.stateful import run_state_machine_as_test
from mhfu_hud.layouts.quest import QuestLayout
from mhfu_hud.testing import drive
from modkit_testing.gui import (
    Bug,
    Profile,
    ci_settings,
    hunt_until,
    loads,
    machine,
    replay,
)
from ui_driver.client import Client

FOUND = Path(__file__).parent / "hunting" / "found"
"""Found sequences, one JSON-lines file each: `replay` must meet no bug in any."""
PROFILE = Profile(main="hud", named=False, skip_keys=("Escape",))
"""Esc ends the HUD outside the help overlay."""
LIMIT = 120.0
"""Seconds a hunt may run in the loop."""
STEPS = 20


def test_the_ci_hunt_finds_nothing(app, tmp_path) -> None:
    def hunt(client: Client) -> None:
        run_state_machine_as_test(machine(client, PROFILE), settings=ci_settings(8, STEPS))

    drive(app, hunt, tmp_path, LIMIT)


@pytest.mark.parametrize("found", sorted(FOUND.glob("*.jsonl")), ids=lambda path: path.stem)
def test_a_found_sequence_breaks_no_invariant(found: Path, app, tmp_path) -> None:
    steps = loads(found.read_text(encoding="utf-8"))
    drive(app, lambda client: replay(client, PROFILE, steps), tmp_path)


def test_a_found_file_replays(app, tmp_path) -> None:
    sequence = (
        '{"method":"key","params":{"keys":"F3"}}\n'
        '{"method":"click","params":{"target":"live/roster/monster.2"}}\n'
    )
    hunt = drive(app, lambda client: replay(client, PROFILE, loads(sequence)), tmp_path)
    assert [step["method"] for step in hunt.steps] == ["key", "click"]


def test_the_hunt_finds_a_frame_that_raises(app, tmp_path, monkeypatch) -> None:
    """A planted bug: the quest layout raises on render, the hunt reports an exception."""
    monkeypatch.setattr(QuestLayout, "render", lambda *_: 1 / 0)  # `reset` rebuilds layouts

    def hunt(client: Client) -> None:
        settings = ci_settings(10, 6, shrink=False)
        run_state_machine_as_test(machine(client, PROFILE), settings=settings)

    with pytest.raises(Bug) as caught:
        drive(app, hunt, tmp_path, LIMIT)
    assert caught.value.kind == "exception" and "ZeroDivisionError" in caught.value.detail


# ---- deep --------------------------------------------------------------------------------- #

DEEP = os.environ.get("MHFU_HUNT") == "deep"
HUNT_MINUTES = float(os.environ.get("MHFU_HUNT_MINUTES", "30"))
DEEP_TIMEOUT = HUNT_MINUTES * 60 + 900
"""Seconds the hunt gets: its minutes, and slack for the round in progress."""


@contextmanager
def hud_process() -> Iterator[Client]:
    """`hud --agent` against the served fake quest, in a fresh session directory; its client, and
    both processes gone after, whatever happened."""
    root = Path(tempfile.mkdtemp(prefix="hud-"))
    env = {**os.environ, "XDG_CONFIG_HOME": str(root / "home"), "SDL_VIDEODRIVER": "dummy"}
    quiet = {"stderr": subprocess.DEVNULL, "env": env, "text": True}
    fake = subprocess.Popen(
        [sys.executable, "-m", "mhfu_hud.testing", "serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        **quiet,
    )
    hud = None
    try:
        port = fake.stdout.readline().strip()
        hud = subprocess.Popen(
            [sys.executable, "-m", "mhfu_hud", "--agent", str(root / "session"), "--port", port]
            + ["--poll-hz", "20"],
            stdout=subprocess.DEVNULL,
            **quiet,
        )
        with Client.session(root / "session", timeout=60.0, reply_timeout=60.0) as client:
            yield client
    finally:
        for process in (hud, fake):
            if process is not None:
                process.kill()
                process.wait()
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.timeout(DEEP_TIMEOUT)
@pytest.mark.skipif(not DEEP, reason="MHFU_HUNT=deep runs the long hunt")
def test_the_deep_hunt() -> None:
    """Minutes of hunting on the served HUD: found sequences land in `MHFU_HUNT_OUT`."""
    out = Path(os.environ["MHFU_HUNT_OUT"])
    profile = Profile(**{**vars(PROFILE), "strict": True})
    written = hunt_until(hud_process, [profile], HUNT_MINUTES * 60, out)
    assert written == [], f"{len(written)} bugs found; see {out}"
