# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The seamless title bar on the window gradient, and the window flags it needs.

macOS keeps its native traffic lights and the global menu bar (`native`). Linux, Windows and
offscreen get a frameless window: our own window buttons, the menus inline, resizing from a thin
border.
"""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QMenuBar, QToolButton, QWidget

from mhfu_studio.shell.studio import doc_name
from mhfu_studio.ui import kit

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

#: the traffic lights span 9 to 69 points from the left and sit centred in the title area,
#: whose height is the window's top safe-area margin (32 points on macOS 26)
MAC_INSET, MAC_HEIGHT = 84, 32
HEIGHT = 40
#: the frameless window's resize border
GRIP = 5

SEND_TIP = "Sends this workspace's edits into the running game"
SWITCH_TIP = (
    "The workspace: which kind of document you edit. Each keeps its own document, panels,"
    " tools and layout."
)


def native() -> bool:
    """Whether the window system draws the frame and a global menu bar: on macOS's own platform
    only, so offscreen gets our title bar on every system."""
    return QGuiApplication.platformName() == "cocoa"


def switch_tip(name: str) -> str:
    return f"Switch to the {name} workspace. {SWITCH_TIP}"


def frame(win: QMainWindow, native: bool) -> None:
    """The window flags for `TitleBar`; before the window is first shown."""
    if native:
        with warnings.catch_warnings():  # PySide6 resolves it to a deprecated alias and warns
            warnings.simplefilter("ignore", DeprecationWarning)
            win.setWindowFlag(Qt.WindowType.ExpandedClientAreaHint, True)
        win.setWindowFlag(Qt.WindowType.NoTitleBarBackgroundHint, True)
        win.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
    else:
        win.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        win.setContentsMargins(GRIP, GRIP, GRIP, GRIP)
        Grips(win)


def title(doc: str, app: str, native: bool) -> str:
    """The window system's title: none on macOS, where AppKit draws it over `TitleBar`, which
    names the document already."""
    return "" if native else f"{doc}[*] - {app}"


class TitleBar(QWidget):
    """The app's name, the workspace switcher, the document and its unsaved chip, Send to game;
    the menus and window buttons too where the platform does not draw them."""

    def __init__(self, win: QMainWindow, studio: Studio, native: bool) -> None:
        super().__init__(win)
        self.studio = studio
        self.native = native
        self._watching = False
        self.setFixedHeight(MAC_HEIGHT if native else HEIGHT)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(MAC_INSET if native else 14, 0, 12 if native else 6, 0)
        lay.setSpacing(12)
        lay.addWidget(kit.label("MHFU Studio", role="title", wrap=False))
        self.switcher = kit.Segmented(
            [(name, name.capitalize()) for name in studio.names],
            tip=SWITCH_TIP,
            on=self._switch,
            current=studio.active.name,
            name="switcher",
        )
        lay.addWidget(self.switcher)
        #: native on macOS (the global bar while this window is active), inline elsewhere
        self.menus = QMenuBar(self)
        if not native:
            self.menus.setNativeMenuBar(False)
            lay.addWidget(self.menus, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        self.doc = kit.label(role="muted", wrap=False)
        self.chip = kit.label(role="chip", wrap=False)
        lay.addWidget(self.doc)
        lay.addWidget(self.chip)
        lay.addStretch(1)
        #: the window gives it its action (`setDefaultAction`)
        self.send = QToolButton()
        kit.named(self.send, "send")
        kit.mark(self.send, "send")
        self.send.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.send.setToolTip(SEND_TIP)
        self.send.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.send)
        self.buttons: list[QToolButton] = []
        if not native:
            for icon, key, tip, callback in (
                ("ph.minus", "minimise", "Minimises the window", win.showMinimized),
                (
                    "ph.square",
                    "maximise",
                    "Maximises the window, or gives it back its size",
                    self._zoom,
                ),
                (
                    "ph.x",
                    "close",
                    "Closes the studio; it asks first about unsaved edits",
                    win.close,
                ),
            ):
                button = kit.icon_button(icon, tip=tip, on=callback, name=f"window.{key}")
                lay.addWidget(button)
                self.buttons.append(button)

    def _switch(self, name: str) -> None:
        self.studio.act(f"switch to {name}", lambda: self.studio.switch(name))()

    def _zoom(self) -> None:
        window = self.window()
        if window.isMaximized():
            window.showNormal()
        else:
            window.showMaximized()

    def sync(self) -> None:
        workspace = self.studio.active
        self.switcher.set(workspace.name)
        self.doc.setText(doc_name(workspace))
        dirty = workspace.document is not None and workspace.document.dirty
        self.chip.setText("● unsaved" if dirty else "")

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        window_handle = self.window().windowHandle()
        if self.native and window_handle is not None and not self._watching:
            window_handle.safeAreaMarginsChanged.connect(self._fit)
            self._watching = True
            self._fit()

    def _fit(self, *_: object) -> None:
        """As tall as the native title area, so the traffic lights sit centred in the bar."""
        window_handle = self.window().windowHandle()
        top = window_handle.safeAreaMargins().top() if window_handle is not None else 0
        self.setFixedHeight(top if top > 0 else MAC_HEIGHT)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        window_handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and window_handle is not None:
            window_handle.startSystemMove()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._zoom()


def _cursor(edges: Qt.Edge) -> Qt.CursorShape:
    edge, cursor = Qt.Edge, Qt.CursorShape
    across = bool(edges & (edge.LeftEdge | edge.RightEdge))
    along = bool(edges & (edge.TopEdge | edge.BottomEdge))
    if across and along:
        falling = edges in (edge.LeftEdge | edge.TopEdge, edge.RightEdge | edge.BottomEdge)
        return cursor.SizeFDiagCursor if falling else cursor.SizeBDiagCursor
    return cursor.SizeHorCursor if across else cursor.SizeVerCursor


class Grip(QWidget):
    """One strip or corner of the border; a press hands the resize to the window system."""

    def __init__(self, win: QWidget, edges: Qt.Edge) -> None:
        super().__init__(win)
        self.edges = edges
        self.setCursor(_cursor(edges))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        window_handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and window_handle is not None:
            window_handle.startSystemResize(self.edges)


class Grips(QObject):
    """Eight `Grip`s around a frameless window's edge, kept in place as it resizes."""

    def __init__(self, win: QWidget) -> None:
        super().__init__(win)
        self.win = win
        edge = Qt.Edge
        self.grips = [
            Grip(win, edges)
            for edges in (
                edge.LeftEdge,
                edge.RightEdge,
                edge.TopEdge,
                edge.BottomEdge,
                edge.LeftEdge | edge.TopEdge,
                edge.RightEdge | edge.TopEdge,
                edge.LeftEdge | edge.BottomEdge,
                edge.RightEdge | edge.BottomEdge,
            )
        ]
        win.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Resize, QEvent.Type.WindowStateChange, QEvent.Type.Show):
            self.place()
        return False

    def place(self) -> None:
        width, height, grip_size = self.win.width(), self.win.height(), GRIP
        free = not (self.win.isMaximized() or self.win.isFullScreen())
        edge = Qt.Edge
        for grip in self.grips:
            x = (
                0
                if grip.edges & edge.LeftEdge
                else width - grip_size
                if grip.edges & edge.RightEdge
                else grip_size
            )
            y = (
                0
                if grip.edges & edge.TopEdge
                else height - grip_size
                if grip.edges & edge.BottomEdge
                else grip_size
            )
            grip_width = (
                grip_size
                if grip.edges & (edge.LeftEdge | edge.RightEdge)
                else width - 2 * grip_size
            )
            grip_height = (
                grip_size
                if grip.edges & (edge.TopEdge | edge.BottomEdge)
                else height - 2 * grip_size
            )
            grip.setGeometry(x, y, grip_width, grip_height)
            grip.setVisible(free)
            grip.raise_()
