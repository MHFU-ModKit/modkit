# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import pytest
from mhfu_studio.shell import workers as workers_module
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import Clock, FakeWorkspace, Inline, wait_until
from mhfu_studio.shell.workers import STUCK_AFTER, TAKE_WITHIN, Task, Workers

SRC = Path(workers_module.__file__).parents[1]
#: what starts a thread or a pool of them; only `shell/workers.py` may
EXECUTOR = re.compile(
    r"\b(ThreadPoolExecutor|ProcessPoolExecutor|threading\.Thread|QThreadPool|QThread|"
    r"QRunnable|multiprocessing)\b"
)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def inline(clock: Clock) -> Workers:
    return Workers(lambda pool: Inline(), clock)


def test_a_300_ms_task_keeps_the_studio_busy_until_taken() -> None:
    studio = Studio([FakeWorkspace("map")])
    assert studio.workspace("map").workers is studio.workers
    task = studio.workers.submit("reads", "a slow read", time.sleep, 0.3)
    assert studio.busy()[0].startswith("reads: a slow read (running ")
    wait_until(task.done)
    assert studio.busy() == ["reads: a slow read (done, not taken)"]
    task.result()
    assert studio.busy() == []
    studio.close()


def test_busy_names_each_running_task_but_no_periodic_one() -> None:
    gate = threading.Event()
    studio = Studio([FakeWorkspace("map")])
    try:
        first = studio.workers.submit("brain", "decode", gate.wait)
        second = studio.workers.submit("reads", "survey", gate.wait)
        studio.workers.submit("other", "follow", gate.wait, periodic=True)
        said = [line.split(" (")[0] for line in studio.busy()]
        assert said == ["brain: decode", "reads: survey"]
    finally:
        gate.set()  # a worker left waiting holds the interpreter at exit
    wait_until(lambda: first.done() and second.done())
    assert first.result() and second.result()
    assert studio.busy() == []
    studio.close()


def test_a_result_nobody_takes_stops_counting_and_is_said_once(
    inline: Workers, clock: Clock
) -> None:
    task = inline.submit("brain", "build", lambda: 7)
    follow = inline.submit("reads", "follow", lambda: 1, periodic=True)
    assert inline.pending() == [task] and inline.unclaimed() == []
    clock.time += TAKE_WITHIN + 0.1
    assert inline.pending() == [] and inline.unclaimed() == [task]
    assert inline.unclaimed() == [] and task.result() == 7 and follow.result() == 1


def test_taken_dropped_and_cancelled_tasks_leave(inline: Workers) -> None:
    taken = inline.submit("brain", "a", lambda: 1)
    dropped = inline.submit("brain", "b", lambda: 2)
    cancelled = inline.submit("brain", "c", lambda: 3)
    assert taken.result() == 1
    dropped.drop()
    assert not cancelled.cancel()  # it ran already
    assert inline.pending() == []


def test_an_error_is_raised_by_result(inline: Workers) -> None:
    task = inline.submit("brain", "bad", int, "x")
    with pytest.raises(ValueError):
        task.result()
    assert inline.pending() == []


def test_a_task_running_too_long_is_stuck(clock: Clock) -> None:
    held: Future[int] = Future()

    class Holds:
        def submit(self, func: object, *args: object) -> Future[int]:
            return held

        def shutdown(self, *args: object, **kwargs: object) -> None:
            pass

    registry = Workers(lambda pool: Holds(), clock)
    task = registry.submit("reads", "count", int)
    clock.time += STUCK_AFTER + 1
    assert registry.stuck() == [task] and registry.pending() == [task]
    held.set_result(1)
    assert registry.stuck() == []


def test_shutdown_stops_only_the_named_pools(inline: Workers) -> None:
    inline.submit("brain", "a", lambda: 1)
    inline.submit("reads", "b", lambda: 2)
    inline.shutdown("brain")
    assert list(inline.pools) == ["reads"] and [task.label for task in inline.pending()] == ["b"]
    inline.shutdown()
    assert inline.pools == {} and inline.pending() == []


def test_a_pool_says_what_it_is_at_taken_or_not() -> None:
    gate, started = threading.Event(), threading.Event()
    workers = Workers()
    try:
        first = workers.submit("brain", "first", lambda: started.set() or gate.wait(20))
        workers.submit("brain", "second", int)
        assert started.wait(20)
        first.cancel()
        assert workers.running("brain") == "first" and workers.running("reads") == ""
    finally:
        gate.set()
    wait_until(lambda: not workers.running("brain") and workers.pending()[0].done())
    failed = workers.submit("brain", "third", int, "x")
    wait_until(failed.done)
    assert workers.running("brain") == ""


def test_a_task_of_nobody_is_untracked() -> None:
    done: Future[int] = Future()
    done.set_result(3)
    task = Task(done)
    assert task.done() and task.result() == 3 and task.ended is not None


def test_no_executor_outside_the_registry() -> None:
    """Idle sees only what runs through `Workers`: no other pool or thread in the studio."""
    bad = [
        f"{path.relative_to(SRC)}:{match.group()}"
        for path in SRC.rglob("*.py")
        if path.name != "workers.py" or path.parent.name != "shell"
        for match in EXECUTOR.finditer(path.read_text())
    ]
    assert not bad
