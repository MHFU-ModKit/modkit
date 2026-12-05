# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A scripted backend for the toolkit-free tests. The Qt tests live in `qt/`, are not collected
where Qt or pytest-qt cannot load, and run offscreen whatever the environment says, as
`--agent` does."""

import shutil
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from ui_driver.protocol import METHODS, DriverError
from ui_driver.qt import loads, offscreen
from ui_driver.server import Dispatcher, Gone, Settle, Transcript

if loads(need_pytest_qt=True):
    offscreen()
else:
    collect_ignore_glob = ["qt/*"]

NODES = [
    {
        "path": "fake",
        "ref": "w1",
        "name": "fake",
        "role": "window",
        "text": "Fake",
        "state": {"enabled": True, "visible": True},
        "children": [
            {
                "path": "fake/save",
                "ref": "w2",
                "name": "save",
                "role": "button",
                "text": "Save",
                "state": {"enabled": True, "visible": True},
                "children": [],
            }
        ],
    }
]
"""The fake app's tree."""


@dataclass
class FakeBackend:
    """A backend whose busy polls, modal, events and failures a test scripts."""

    busy_polls: int = 0
    """Polls that say busy after each action; -1 is busy for ever."""
    modal: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)
    changed_after: int = -1
    """Event looks before `changed` shows; -1 never."""
    holds_after: int = -1
    """Looks before a node state holds; -1 never."""
    fault: BaseException | None = None
    """Raised by the next `act`."""
    served: Sequence[str] = tuple(METHODS)
    acted: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    looks: int = 0

    def info(self) -> dict[str, Any]:
        return {"app": "fake", "version": "0", "platform": "none", "gl": None}

    def methods(self) -> Sequence[str]:
        return self.served

    def query(self, method: str, params: Mapping[str, Any]) -> Any:
        if params.get("root") == "nowhere":
            raise DriverError("not_found", "no control at nowhere")
        return NODES if method == "tree" else {"method": method, "params": dict(params)}

    def act(self, method: str, params: Mapping[str, Any]) -> Any:
        if self.fault is not None:
            fault, self.fault = self.fault, None
            raise fault
        self.acted.append((method, dict(params)))
        return {"target": params.get("target")}

    def mark(self) -> int:
        return len(self.acted)

    def settle(self, mark: Any) -> Settle:
        if self.busy_polls != 0:
            self.busy_polls -= 1 if self.busy_polls > 0 else 0
            return Settle(False, ("job",))
        return Settle(True, (), self.modal)

    def events(self, mark: Any) -> dict[str, Any]:
        self.looks += 1
        changed = ["fake/save"] if 0 <= self.changed_after < self.looks else []
        return {"errors": list(self.errors), "modal": self.modal, "changed": changed}

    def holds(self, condition: Mapping[str, Any]) -> bool:
        if "target" not in condition:
            raise DriverError("bad_params", "a node state names its target")
        self.looks += 1
        return 0 <= self.holds_after < self.looks


@dataclass
class Ticking:
    """A pump on the caller's thread with a clock that moves only when it pauses."""

    now: float = 0.0
    gone: bool = False
    answer_seconds: float = 0.0
    """How long the UI thread takes to answer a call; a shorter limit times out, as `GuiPump`."""

    def run(self, call: Callable[[], Any], timeout: float) -> Any:
        if self.gone:
            raise Gone
        if timeout < self.answer_seconds:
            raise DriverError("timeout", f"the app did not answer in {timeout:g} s")
        return call()

    def pause(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def pump() -> Ticking:
    return Ticking()


@pytest.fixture
def dispatcher(fake: FakeBackend, pump: Ticking, tmp_path: Path) -> Dispatcher:
    """The dispatcher over the fake, its transcript in `tmp_path`."""
    return Dispatcher(fake, pump, Transcript(tmp_path / "transcript.jsonl"), clock=pump.clock)


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A directory whose socket path fits a Unix socket (pytest's own is too deep on macOS)."""
    root = Path(tempfile.mkdtemp(prefix="ud-"))
    yield root / "session"
    shutil.rmtree(root, ignore_errors=True)
