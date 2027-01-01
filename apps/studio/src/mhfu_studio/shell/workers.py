# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every background task of the studio in one registry, so idle can see them all.

A pool is a named thread of its own, started on first use; a task is one call on it. The GUI
thread takes a task's result (`Task.result`), which ends its claim on busy: a task done but not
taken keeps the studio busy for `TAKE_WITHIN` seconds, then nobody's (`Workers.unclaimed`).
Periodic reads (Follow, Watch) never keep it busy. No toolkit.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Generic, Protocol, TypeVar

Result = TypeVar("Result")

TAKE_WITHIN = 2.0
"""Seconds a finished task keeps the studio busy until it is taken; the pollers take theirs
within 250 ms."""
STUCK_AFTER = 60.0
"""Seconds a one-shot task may run before it counts as stuck."""


class Pool(Protocol):
    """What runs a pool's calls: its own thread, or a test's inline executor."""

    def submit(self, func: Callable[..., Any], /, *args: Any) -> Future[Any]: ...

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None: ...


def one_thread(pool: str) -> Pool:
    """A pool's own thread, named after it."""
    return ThreadPoolExecutor(1, thread_name_prefix=pool)


class Task(Generic[Result]):
    """One call on a pool: `done`, then `result` on the GUI thread takes it.

    Without `workers` it is tracked by nobody (a test's future).
    """

    def __init__(
        self,
        future: Future[Result],
        label: str = "",
        pool: str = "",
        periodic: bool = False,
        workers: Workers | None = None,
    ) -> None:
        self.future = future
        self.label = label
        self.pool = pool
        self.periodic = periodic
        self._workers = workers
        clock = time.monotonic if workers is None else workers.clock
        #: when it was asked for, and when the call ended (None while it waits or runs)
        self.since = clock()
        self.ended: float | None = None
        future.add_done_callback(lambda _: setattr(self, "ended", clock()))  # the pool's thread

    def done(self) -> bool:
        return self.future.done()

    def result(self) -> Result:
        """What the call returned, or raises what it raised; the task is taken."""
        self.drop()
        return self.future.result()

    def cancel(self) -> bool:
        """Stops the call if it has not started; nobody takes it either way. True when stopped."""
        self.drop()
        return self.future.cancel()

    def drop(self) -> None:
        """Nobody takes it; a running call goes on to its end."""
        if self._workers is not None:
            self._workers.forget(self)

    def says(self, now: float) -> str:
        """What it is and how long it has run, for `Studio.busy`."""
        state = "done, not taken" if self.ended is not None else f"running {now - self.since:.1f} s"
        return f"{self.pool}: {self.label} ({state})"


class Workers:
    """The studio's pools, and the tasks on them that are not taken yet."""

    def __init__(
        self,
        make_pool: Callable[[str], Pool] = one_thread,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.make_pool = make_pool
        self.clock = clock
        #: the pools started so far, by name
        self.pools: dict[str, Pool] = {}
        self._tasks: list[Task[Any]] = []
        self._running: dict[str, str] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        pool: str,
        label: str,
        func: Callable[..., Result],
        *args: Any,
        periodic: bool = False,
    ) -> Task[Result]:
        """`func(*args)` on `pool`'s thread, which starts on first use; `label` says what it
        is."""
        runner = self.pools.get(pool)
        if runner is None:
            runner = self.pools[pool] = self.make_pool(pool)

        def call() -> Result:
            self._running[pool] = label
            try:
                return func(*args)
            finally:
                self._running.pop(pool, None)

        task: Task[Result] = Task(runner.submit(call), label, pool, periodic, self)
        with self._lock:
            self._tasks.append(task)
        return task

    def running(self, pool: str) -> str:
        """The label of the call `pool` is at, one nobody takes any more too; empty when idle."""
        return self._running.get(pool, "")

    def pending(self) -> list[Task[Any]]:
        """What keeps the studio busy: one-shot calls waiting or running, and finished ones
        nobody took yet, for `TAKE_WITHIN` seconds."""
        now = self.clock()
        with self._lock:
            return [
                task
                for task in self._tasks
                if not task.periodic and (task.ended is None or now - task.ended <= TAKE_WITHIN)
            ]

    def stuck(self) -> list[Task[Any]]:
        """One-shot calls asked for over `STUCK_AFTER` seconds ago and not ended."""
        now = self.clock()
        with self._lock:
            return [
                task
                for task in self._tasks
                if not task.periodic and task.ended is None and now - task.since > STUCK_AFTER
            ]

    def unclaimed(self) -> list[Task[Any]]:
        """One-shot tasks that ended over `TAKE_WITHIN` seconds ago and nobody took, each said
        once: they leave the registry, and so do periodic ones that old (their poll takes them
        when it runs again)."""
        now = self.clock()
        with self._lock:
            old = [
                task
                for task in self._tasks
                if task.ended is not None and now - task.ended > TAKE_WITHIN
            ]
            self._tasks = [task for task in self._tasks if all(task is not gone for gone in old)]
        return [task for task in old if not task.periodic]

    def forget(self, task: Task[Any]) -> None:
        """`task` is no longer anyone's to take (`Task.drop`)."""
        with self._lock:
            self._tasks = [held for held in self._tasks if held is not task]

    def shutdown(self, *pools: str) -> None:
        """Stops `pools` (every pool without one), dropping calls not started, and forgets their
        tasks; a pool asked for again starts anew."""
        names = set(pools or self.pools)
        for name in names:
            runner = self.pools.pop(name, None)
            if runner is not None:
                runner.shutdown(wait=False, cancel_futures=True)
        with self._lock:
            self._tasks = [task for task in self._tasks if task.pool not in names]
