# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Test doubles for the Qt window: a workspace on the Qt hooks, a GL check, screenshots, a
shown panel and its buttons."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext, QPainter
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QPushButton, QWidget

from mhfu_studio.harness.selftest import Selftest
from mhfu_studio.shell import testing
from mhfu_studio.shell.context import ContextError, borrowed, headless
from mhfu_studio.shell.input import Key, Pointer
from mhfu_studio.shell.overlay import Ink, Overlay
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Dock, Gesture, Shortcut, Tool, ToolGroup, Workspace
from mhfu_studio.ui import kit
from mhfu_studio.ui.app import surface_format
from mhfu_studio.ui.view import HEADLESS_PLATFORMS

if TYPE_CHECKING:
    import moderngl

    from mhfu_studio.shell.viewport import Viewport

TOOLS = ToolGroup(
    "tool",
    "Tool",
    (
        Tool("select", "Select", "Q", "ph.cursor", "Click an item to pick it"),
        Tool("move", "Move", "W", "ph.arrows-out-cardinal", "Drag to move the picked item"),
    ),
)
VIEW = ToolGroup(
    "view", "View", (Tool("snap", "Snap", "S", "ph.magnet", "Moves go in whole steps"),), True
)


class ItemsPanel(kit.Panel):
    """The document's items and a button that adds one."""

    def __init__(self, workspace: FakeWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace = workspace
        self.syncs = 0
        self.list = kit.Items(tip="The document's items", empty="No items", name="items")
        self.add = kit.button(
            "Add",
            tip="Adds an item to the document",
            on=studio.act("add item", workspace.add_item),
            name="add",
        )
        self.body.addWidget(self.list)
        self.body.addWidget(self.add)

    def sync(self) -> None:
        self.syncs += 1
        doc = self.workspace.doc
        self.list.set_items(
            [kit.Item(entry) for entry in ([] if doc is None else doc.history.value)]
        )


class NotesPanel(kit.Panel):
    """A text field and a number, to type into."""

    def __init__(self) -> None:
        super().__init__()
        self.syncs = 0
        self.field = kit.text_field(tip="Type a note", name="field")
        self.number = kit.number(tip="Type a number", name="number")
        self.body.addWidget(self.field)
        self.body.addWidget(self.number)
        self.body.addStretch(1)

    def sync(self) -> None:
        self.syncs += 1


class FakeWorkspace(testing.FakeWorkspace):
    """`shell.testing`'s fake on the Qt hooks: two docks, a tool group and a toggle group,
    and every `Pointer` and `Key` it got."""

    def __init__(
        self,
        name: str = "fake",
        suffix: str = ".txt",
        make_viewport: Callable[[moderngl.Context], Viewport] | None = None,
    ) -> None:
        super().__init__(name, suffix, make_viewport or Selftest)
        self.tool = "select"
        self.snap = False
        self.pointers: list[Pointer] = []
        self.keys: list[Key] = []
        #: the gestures every press consumes
        self.consume = Gesture.NONE
        #: the dock label `take_focus` hands out once
        self.focus: str | None = None
        self.built: dict[str, kit.Panel] = {}

    def add_item(self) -> None:
        if self.doc is None:
            self.doc = testing.FakeDocument()
        self.doc.edit(f"item{len(self.doc.history.value)}")

    def docks(self) -> Sequence[Dock]:
        return (
            Dock("Items", "left", self._make_items, tip="The document's items, one per row"),
            Dock("Notes", "right", self._make_notes, tip="Fields to type into"),
        )

    def _make_items(self, studio: Studio) -> QWidget:
        self.built["Items"] = panel = ItemsPanel(self, studio)
        return panel

    def _make_notes(self, studio: Studio) -> QWidget:
        self.built["Notes"] = panel = NotesPanel()
        return panel

    def tool_groups(self) -> Sequence[ToolGroup]:
        return (TOOLS, VIEW)

    def tool_on(self, group: str, tool: str) -> bool:
        return self.snap if group == VIEW.id else self.tool == tool

    def set_tool(self, group: str, tool: str, enabled: bool = True) -> None:
        if group == VIEW.id:
            self.snap = enabled
        else:
            self.tool = tool

    def pointer(self, event: Pointer) -> Gesture:
        self.pointers.append(event)
        return self.consume if event.kind == "press" else Gesture.NONE

    def key(self, event: Key) -> bool:
        self.keys.append(event)
        return event.name == "Delete"

    def paint(self, overlay: Overlay) -> None:
        overlay.line((20.0, 90.0), (120.0, 90.0), Ink.SELECTION, 3.0)
        overlay.text((20.0, 100.0), f"{self.name} overlay")

    def hud(self) -> str:
        return f"{self.name}: {self.status()}"

    def hint(self) -> str:
        return f"{self.tool}: Delete removes"

    def shortcuts(self) -> Sequence[Shortcut]:
        return (Shortcut(("Delete",), "Removes the picked item"),)

    def take_focus(self) -> str | None:
        label, self.focus = self.focus, None
        return label


def gl_or_skip() -> None:
    """Skips the calling test where the window's view cannot draw: Qt makes no GL 3.3 context,
    or, where the view is the headless one, no standalone context can be made."""
    if QGuiApplication.platformName() in HEADLESS_PLATFORMS:
        try:
            with borrowed():  # making one makes it current
                headless(remember=False).release()
        except ContextError as error:
            pytest.skip(str(error))
        return
    qt_gl_or_skip()


def qt_gl_or_skip() -> None:
    """Skips the calling test where Qt cannot make a GL 3.3 context, as `elsewhere` needs."""
    if QGuiApplication.platformName() in HEADLESS_PLATFORMS:
        pytest.skip(f"the {QGuiApplication.platformName()} platform has no GL")
    ctx, surface = QOpenGLContext(), QOffscreenSurface()
    ctx.setFormat(surface_format())
    surface.setFormat(surface_format())
    surface.create()
    if not ctx.create() or not ctx.makeCurrent(surface):
        pytest.skip("Qt could not make a GL context here")
    ok = ctx.format().version() >= (3, 3)
    ctx.doneCurrent()
    if not ok:
        pytest.skip(f"GL {ctx.format().version()} is older than 3.3")


@contextmanager
def elsewhere() -> Iterator[None]:
    """Another GL context current inside, in the window's share group, as Qt's own is once it
    has composed the window: what an action meets when a click runs it."""
    ctx, surface = QOpenGLContext(), QOffscreenSurface()
    ctx.setFormat(surface_format())
    ctx.setShareContext(QOpenGLContext.globalShareContext())
    surface.setFormat(surface_format())
    surface.create()
    if not (ctx.create() and ctx.makeCurrent(surface)):
        raise RuntimeError("no second GL context")
    try:
        yield
    finally:
        ctx.doneCurrent()


def no_gl_or_skip() -> None:
    """Skips the calling test where the view is Qt's GL view: it would draw a workspace set up
    on the test's headless context from its own context, which does not own those objects."""
    if QGuiApplication.platformName() not in HEADLESS_PLATFORMS:
        pytest.skip(f"the {QGuiApplication.platformName()} view draws with its own GL context")


def shot(widget: QWidget, path: Path | str) -> Path:
    """A PNG of `widget` as it shows on screen.

    `grab` redirects a GL view's QPainter into the picture and then covers it with the bare
    framebuffer, so each view's own grab goes on top, inside its rounded mask.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img = widget.grab()
    painter = QPainter(img)
    for gl_widget in widget.findChildren(QOpenGLWidget):
        if gl_widget.isVisible():
            offset = gl_widget.mapTo(widget, QPoint(0, 0))
            if not gl_widget.mask().isEmpty():
                painter.setClipRegion(gl_widget.mask().translated(offset))
            painter.drawImage(QRect(offset, gl_widget.size()), gl_widget.grabFramebuffer())
            painter.setClipping(False)
    painter.end()
    if not img.save(str(path)):
        raise OSError(f"could not write {path}")
    return path


Panel = TypeVar("Panel", bound=kit.Panel)
Space = TypeVar("Space", bound=Workspace)


def show_panel(
    qtbot: Any,
    workspace: Space,
    cls: Callable[[Space, Studio], Panel],
    size: tuple[int, int] | None = None,
    *,
    studio: Studio | None = None,
    settle_ms: int = 0,
) -> Panel:
    """A `cls` panel synced on every change as the window would; shown at `size` when given."""
    studio = studio or Studio([workspace])
    panel = cls(workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    if size is not None:
        panel.resize(*size)
        panel.show()
        qtbot.waitExposed(panel)
    panel.sync()
    if settle_ms:
        qtbot.wait(settle_ms)
    return panel


def button(widget: QWidget, text: str) -> QPushButton:
    """`widget`'s button labelled `text`."""
    return next(found for found in widget.findChildren(QPushButton) if found.text() == text)


def click_button(panel: kit.Panel, text: str) -> None:
    """Clicks the button `text` as the window would: synced before and after."""
    panel.sync()
    found = button(panel, text)
    assert found.isEnabled(), text
    found.click()
    panel.sync()
