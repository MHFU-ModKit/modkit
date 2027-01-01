# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Toolkit-free test doubles: a document, a workspace, a clock, an inline executor and a wait."""

from __future__ import annotations

import time
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from mhfu.findings import Finding

from mhfu_studio.shell.document import History
from mhfu_studio.shell.input import Button, Mod, Pointer
from mhfu_studio.shell.workspace import Workspace

if TYPE_CHECKING:
    import moderngl

    from mhfu_studio.shell.viewport import Viewport

Result = TypeVar("Result")
#: the size of the view the synthetic pointers are in
VIEW_SIZE = (320, 240)
ScreenPoint = tuple[float, float]


def pointer_event(
    kind: Literal["press", "move", "release"], position: ScreenPoint, mods: Mod = Mod.NONE
) -> Pointer:
    """A left-button press, move or release at `position` in a `VIEW_SIZE` view."""
    held = Button.LEFT if kind in ("press", "move") else Button.NONE
    changed = Button.NONE if kind == "move" else Button.LEFT
    return Pointer(
        kind, position[0], position[1], VIEW_SIZE, button=changed, buttons=held, mods=mods
    )


class Clock:
    """`time.monotonic` as a test moves it."""

    def __init__(self) -> None:
        self.time = 0.0

    def __call__(self) -> float:
        return self.time


def wait_until(check: Callable[[], bool], seconds: float = 10.0) -> None:
    """Returns once `check` holds; fails after `seconds`."""
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def resolved(func: Callable[..., Result], *args: Any) -> Future[Result]:
    """A future already holding what `func(*args)` returned, or the error it raised."""
    done: Future[Result] = Future()
    try:
        done.set_result(func(*args))
    except Exception as error:
        done.set_exception(error)
    return done


class Inline:
    """An executor that runs a call as it is asked."""

    def submit(self, func: Callable[..., Any], *args: Any) -> Future[Any]:
        return resolved(func, *args)

    def shutdown(self, *_: Any, **_kwargs: Any) -> None:
        pass


class FakeDocument:
    """A `Document` over a list of strings, with `History` undo and settable findings."""

    def __init__(self, path: Path | None = None, value: Sequence[str] = ()) -> None:
        self.path = path
        self.history: History[list[str]] = History(list(value))
        self.found: list[Finding] = []
        self.checks = 0
        self.saved_to: list[Path] = []

    @property
    def dirty(self) -> bool:
        return self.history.dirty

    def edit(self, item: str) -> None:
        self.history.edit(lambda items: items.append(item))

    def suggested(self) -> Path:
        return Path("fake.toml")

    def save(self, path: Path | None = None) -> Path:
        where = path or self.path
        if where is None:
            raise ValueError("no path to save to")
        self.path = where
        self.saved_to.append(where)
        self.history.saved()
        return where

    def findings(self) -> list[Finding]:
        self.checks += 1
        return list(self.found)

    def can_undo(self) -> bool:
        return self.history.can_undo()

    def can_redo(self) -> bool:
        return self.history.can_redo()

    def undo(self) -> None:
        self.history.undo()

    def redo(self) -> None:
        self.history.redo()


class FakeWorkspace(Workspace):
    """Opens files with `suffix` as a `FakeDocument`; its viewport is `make_viewport(ctx)`."""

    def __init__(
        self,
        name: str,
        suffix: str = ".txt",
        make_viewport: Callable[[moderngl.Context], Viewport] | None = None,
    ) -> None:
        self.name = name
        self.suffix = suffix
        self.filters = (f"{name} files", f"*{suffix}")
        self.make_viewport = make_viewport
        self.doc: FakeDocument | None = None
        self._viewport: Viewport | None = None
        self.log: list[tuple[str, object]] = []

    @property
    def document(self) -> FakeDocument | None:
        return self.doc

    @property
    def viewport(self) -> Viewport | None:
        return self._viewport

    def can_open(self, path: Path) -> bool:
        return path.suffix == self.suffix

    def open(self, path: Path) -> None:
        if not path.exists():
            raise FileNotFoundError(path)
        self.doc = FakeDocument(path, path.read_text().split())
        self.log.append(("open", path))

    def setup(self, ctx: moderngl.Context) -> Viewport:
        if self.make_viewport is None:
            raise RuntimeError("this fake workspace was given no make_viewport")
        self._viewport = self.make_viewport(ctx)
        return self._viewport

    def status(self) -> str:
        return f"{0 if self.doc is None else len(self.doc.history.value)} items"

    def reveal(self, target: Hashable, focus: str = "") -> None:
        self.log.append(("reveal", target))

    def refresh(self) -> None:
        self.log.append(("refresh", None))

    def close(self) -> None:
        if self._viewport is not None:
            self._viewport.release()
            self._viewport = None
        self.log.append(("close", None))
