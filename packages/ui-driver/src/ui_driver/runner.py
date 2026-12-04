# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`ui-driver run`: a task's start (copies, lane, app) and its reference path.

    run = start(task, session, root=checkout, lane=3)    # copies, prepares, starts, waits ready
    outcome = replay(task, session, run)                  # the steps, then the success checks
    run.stop()

A run is a heavy process: the caller holds the heavy lock. The app is started detached, its
output in `run.log` in the session, and `MHFU_LANE` names the lane for the places it resolves.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ui_driver.client import Client
from ui_driver.outdir import outside_repos
from ui_driver.protocol import DriverError
from ui_driver.report import Check, check_all
from ui_driver.tasks import Task, fill
from ui_driver.transport import Session

APP_COMMANDS: Final[Mapping[str, tuple[str, ...]]] = {
    "studio": ("studio", "open", "--agent"),
    "hud": ("hud", "--agent"),
}
"""The command of each app up to the session directory; the task's `start.args` follow it."""
PREPARE_TIMEOUT: Final = 1800.0
"""Seconds a `game.prepare` command may run (a cold boot into a quest)."""
READY_TIMEOUT: Final = 120.0
REPLY_TIMEOUT: Final = 120.0
"""Seconds a replayed step waits for its reply."""
STOP_TIMEOUT: Final = 15.0
LOG: Final = "run.log"


class RunError(RuntimeError):
    """A run that could not start or finish its setup."""


def launch_command(task: Task, session: Path, fields: Mapping[str, object]) -> list[str]:
    """The command that starts the task's app on `session`."""
    args = [fill(argument, **fields) for argument in task.start.args]
    return [*APP_COMMANDS[task.app], str(session), *args]


@dataclass
class Run:
    """A started app: its process and the session it serves."""

    process: subprocess.Popen[bytes]
    session: Path

    def stop(self) -> None:
        """Ends the app: asks it to quit, then terminates it if it stays."""
        try:
            with Client.session(self.session, timeout=0.5, reply_timeout=STOP_TIMEOUT) as client:
                client.raw("quit", {"timeout": 2})
        except (TimeoutError, OSError):
            pass  # not serving any more
        try:
            self.process.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.process.send_signal(signal.SIGTERM)
            self.process.wait(STOP_TIMEOUT)


def _copy_in(task: Task, session: Path, root: Path) -> None:
    for entry in task.start.copy:
        source, target = root / entry.source, session / entry.target
        if not source.is_file():
            raise RunError(f"start.copy: no file {entry.source} in {root}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def _prepare(task: Task, fields: Mapping[str, object], root: Path, env: Mapping[str, str]) -> None:
    for text in task.game.prepare:
        done = subprocess.run(
            shlex.split(fill(text, **fields)),
            cwd=root,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=PREPARE_TIMEOUT,
            check=False,
        )
        if done.returncode != 0:
            raise RunError(
                f"prepare {text!r} exited {done.returncode}: {done.stderr.strip()[-400:]}"
            )


def _wait_ready(process: subprocess.Popen[bytes], session: Path, timeout: float) -> None:
    paths = Session(session)
    end = time.monotonic() + timeout
    while paths.read_ready() is None:
        if process.poll() is not None:
            tail = (session / LOG).read_text("utf-8", "replace")[-400:]
            raise RunError(f"the app exited {process.returncode} before it was ready: {tail}")
        if time.monotonic() >= end:
            process.terminate()
            raise RunError(f"the app was not ready in {timeout:g} s")
        time.sleep(0.1)


def start(
    task: Task,
    session: Path,
    *,
    root: Path,
    lane: int | None = None,
    launch: Callable[[Task, Path, Mapping[str, object]], Sequence[str]] | None = None,
    ready_timeout: float = READY_TIMEOUT,
    environment: Mapping[str, str] | None = None,
) -> Run:
    """Copies the task's files into `session`, prepares the lane, starts the app and waits for
    its `ready.json`. RunError says what failed; a lane task needs `lane`."""
    if task.game.lane and lane is None:
        raise RunError(f"{task.name} runs in a lane: give --lane N")
    session = outside_repos(session)
    fields: dict[str, object] = {"session": session, "root": root, "lane": lane}
    env = dict(os.environ if environment is None else environment)
    if lane is not None:
        env["MHFU_LANE"] = str(lane)
    _copy_in(task, session, root)
    _prepare(task, fields, root, env)
    with (session / LOG).open("ab") as log:
        process = subprocess.Popen(
            list((launch or launch_command)(task, session, fields)),
            cwd=root,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    _wait_ready(process, session, ready_timeout)
    return Run(process, session)


@dataclass(frozen=True)
class Outcome:
    """A replay: steps sent, the failing one if any, the success checks."""

    sent: int
    failed: str | None
    checks: Sequence[Check]

    @property
    def ok(self) -> bool:
        """Every step answered without an error and every success check holds."""
        return self.failed is None and bool(self.checks) and all(each.ok for each in self.checks)


def replay(task: Task, session: Path, *, root: Path, lane: int | None = None) -> Outcome:
    """Sends the task's steps in order, stopping at the first error reply or app error, then
    evaluates the success checks while the app is still up."""
    failed = None
    sent = 0
    with Client.session(session, READY_TIMEOUT, REPLY_TIMEOUT) as client:
        for number, step in enumerate(task.step, 1):
            sent = number
            try:
                reply = client.call(step.method, dict(step.params))
            except DriverError as error:
                failed = f"step {number} {step.method}: {error}"
                break
            if errors := (reply.events or {}).get("errors"):
                failed = f"step {number} {step.method}: app error {errors}"
                break
        checks = check_all(task, session=session, root=root, lane=lane, client=client)
    return Outcome(sent, failed, checks)
