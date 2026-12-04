# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The 3D view: the active workspace's offscreen render shown in the window, then its overlay
and the HUD through QPainter. Input reaches the workspace as `shell.input` data.

`GLView` blits the render inside Qt's GL context. Where Qt has no GL (`HEADLESS_PLATFORMS`),
`HeadlessView` draws the same frame on a standalone context and paints it read back; `make_view`
picks one.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QOpenGLContext,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QRegion,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from mhfu_studio.shell.context import borrowed
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.overlay import Color, Ink, Point
from mhfu_studio.shell.text import camera_line, plain
from mhfu_studio.shell.workspace import Gesture, Shortcut
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    import moderngl

    from mhfu_studio.shell.studio import Studio
    from mhfu_studio.shell.viewport import Viewport

    _Widget = QWidget  # the widget class `ViewBase` is mixed into
else:
    _Widget = object

#: moderngl leaves the pixel store at 1 and QPainter's glyph uploads then shear
GL_UNPACK_ALIGNMENT, GL_PACK_ALIGNMENT = 0x0CF5, 0x0D05
#: the card's corner radius, the theme's #Card one
RADIUS = 8
HUD_AT: Point = (10.0, 8.0)
#: Qt platforms without GL (offscreen only with QT_QPA_OFFSCREEN_NO_GLX on Linux), where the
#: window takes `HeadlessView`
HEADLESS_PLATFORMS = ("offscreen", "minimal")
#: the headless view's repaint interval while a workspace animates: nobody watches it live
HEADLESS_FRAME_MS = 100
PAN_BUTTONS = Button.RIGHT | Button.MIDDLE
#: the camera's gestures, for Help > Keyboard shortcuts
MOUSE = (
    Shortcut(("Left-drag",), "Turns the view (Alt-drag where a drag selects)"),
    Shortcut(("Right-drag", "Middle-drag"), "Pans the view"),
    Shortcut(("Wheel",), "Zooms the view"),
)

_BUTTONS = (
    (Qt.MouseButton.LeftButton, Button.LEFT),
    (Qt.MouseButton.RightButton, Button.RIGHT),
    (Qt.MouseButton.MiddleButton, Button.MIDDLE),
)
_MODS = (
    (Qt.KeyboardModifier.ShiftModifier, Mod.SHIFT),
    (Qt.KeyboardModifier.ControlModifier, Mod.CTRL),  # Cmd on macOS
    (Qt.KeyboardModifier.AltModifier, Mod.ALT),
)
_MODIFIER_KEYS = {
    Qt.Key.Key_Shift,
    Qt.Key.Key_Control,
    Qt.Key.Key_Meta,
    Qt.Key.Key_Alt,
    Qt.Key.Key_AltGr,
    Qt.Key.Key_CapsLock,
}

Kind = Literal["press", "move", "release", "wheel", "leave"]


# ---- Qt events as shell.input data ------------------------------------------------------- #


def buttons(mouse_buttons: Qt.MouseButton) -> Button:
    out = Button.NONE
    for qt_flag, ours in _BUTTONS:
        if mouse_buttons & qt_flag:
            out |= ours
    return out


def mods(modifiers: Qt.KeyboardModifier) -> Mod:
    out = Mod.NONE
    for qt_flag, ours in _MODS:
        if modifiers & qt_flag:
            out |= ours
    return out


def pointer(
    kind: Kind, event: QMouseEvent | QWheelEvent, size: tuple[int, int], double: bool = False
) -> Pointer:
    position = event.position()
    return Pointer(
        kind,
        position.x(),
        position.y(),
        size,
        button=buttons(event.button()) if isinstance(event, QMouseEvent) else Button.NONE,
        buttons=buttons(event.buttons()),
        mods=mods(event.modifiers()),
        wheel=event.angleDelta().y() / 120.0 if isinstance(event, QWheelEvent) else 0.0,
        double=double,
    )


def key(event: QKeyEvent) -> Key | None:
    """None for a bare modifier and keys Qt has no name for."""
    try:
        qt_key = Qt.Key(event.key())
    except ValueError:
        return None
    if qt_key in _MODIFIER_KEYS:
        return None
    return Key(qt_key.name.removeprefix("Key_"), mods(event.modifiers()))


# ---- the overlay ------------------------------------------------------------------------- #


class QtOverlay:
    """`shell.overlay.Overlay` on a QPainter; `Ink` roles come from the theme."""

    def __init__(self, painter: QPainter, font: QFont, size: tuple[int, int] | None = None) -> None:
        dev = painter.device()
        self.size = size or (dev.width(), dev.height())
        self.painter = painter
        self.font = QFont(font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def _ink(self, color: Color | None, fill: Color | None = None, width: float = 1.0) -> None:
        painter = self.painter
        painter.setPen(Qt.PenStyle.NoPen if color is None else QPen(theme.color(color), width))
        painter.setBrush(Qt.BrushStyle.NoBrush if fill is None else theme.color(fill))

    def line(self, start: Point, end: Point, color: Color, width: float = 1.0) -> None:
        self._ink(color, None, width)
        self.painter.drawLine(QPointF(*start), QPointF(*end))

    def polyline(
        self, pts: Sequence[Point], color: Color, width: float = 1.0, closed: bool = False
    ) -> None:
        self._ink(color, None, width)
        poly = QPolygonF([QPointF(*point) for point in pts])
        if closed:
            self.painter.drawPolygon(poly)
        else:
            self.painter.drawPolyline(poly)

    def polygon(self, pts: Sequence[Point], fill: Color) -> None:
        self._ink(None, fill)
        self.painter.drawPolygon(QPolygonF([QPointF(*point) for point in pts]))

    def rect(
        self, first: Point, second: Point, color: Color | None = None, fill: Color | None = None
    ) -> None:
        self._ink(color, fill)
        self.painter.drawRect(QRectF(QPointF(*first), QPointF(*second)).normalized())

    def circle(
        self,
        center: Point,
        radius: float,
        color: Color | None = None,
        fill: Color | None = None,
        width: float = 1.0,
    ) -> None:
        self._ink(color, fill, width)
        self.painter.drawEllipse(QPointF(*center), radius, radius)

    def text(
        self,
        point: Point,
        text: str,
        color: Color = Ink.TEXT,
        size: float = 11.0,
        shadow: bool = True,
    ) -> None:
        """`size` in points of the view, like the coordinates."""
        font = QFont(self.font)
        font.setPixelSize(max(1, round(size)))
        self.painter.setFont(font)
        metrics = self.painter.fontMetrics()
        x, y = point
        for line_index, line in enumerate(text.splitlines()):
            origin = QPointF(x, y + metrics.ascent() + line_index * metrics.lineSpacing())
            if shadow:
                self.painter.setPen(theme.color(Ink.SHADOW))
                self.painter.drawText(origin + QPointF(1, 1), line)
            self.painter.setPen(theme.color(color))
            self.painter.drawText(origin, line)


# ---- the widgets ------------------------------------------------------------------------- #


class ViewBase(kit.Canvas, _Widget):
    """What both views share: the frame, the overlay, the rounded mask and the input. Mixed in
    before the Qt widget class, which `_set_up` finishes."""

    studio: Studio

    def _set_up(self, studio: Studio) -> None:
        self.studio = studio
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self._clock = time.monotonic()
        #: the gestures each held button's press consumed, until that button's release
        self._held: dict[Button, Gesture] = {}
        self._last: tuple[float, float] | None = None
        #: the camera's yaw, pitch and distance under the HUD (View > Show camera readout)
        self.show_camera = False

    # ---- the frame --------------------------------------------------------------------- #

    def _frame(self) -> Viewport | None:
        """The active workspace set up, advanced to now and on the theme's background, for the
        view to draw; None, the reason painted, without GL. Call with its context current."""
        workspace = self.studio.active
        fresh = workspace.viewport is None
        viewport = self.studio.ensure_gl(workspace)
        if viewport is None:
            self._paint_error()
            return None
        if fresh:
            self.studio.changed()  # set up: the status and the renderer have something to say
        now = time.monotonic()
        workspace.frame(now - self._clock)
        self._clock = now
        viewport.background = theme.current().view
        return viewport

    def _paint_over(self, viewport: Viewport, frame: QImage | None = None) -> None:
        """`frame` (a read-back render) when given, then the workspace's overlay and the HUD."""
        painter = QPainter(self)  # after moderngl, not around it: a native bracket loses the text
        try:
            if frame is not None:
                painter.drawImage(QPointF(0, 0), frame)
            overlay = QtOverlay(painter, self.font(), (self.width(), self.height()))
            workspace = self.studio.active
            workspace.paint(overlay)
            camera = camera_line(viewport.camera) if self.show_camera else ""
            hud = "\n".join(part for part in (workspace.hud(), camera) if part)
            overlay.text(HUD_AT, plain(hud))
        finally:
            painter.end()

    def _paint_error(self) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color(theme.current().view))
        painter.setPen(theme.color(Ink.TEXT))
        painter.drawText(
            QRectF(self.rect()).adjusted(16, 16, -16, -16),
            Qt.TextFlag.TextWordWrap.value,
            f"No 3D view: {self.studio.error or 'no GL'}",
        )
        painter.end()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    # ---- input ------------------------------------------------------------------------- #

    @property
    def held(self) -> bool:
        """A mouse button is down over the view: a drag may be under way."""
        return bool(self._held)

    def _size(self) -> tuple[int, int]:
        return self.width(), self.height()

    def _ask(self, label: str, callback: Callable[[], object]) -> object:
        """`callback()` guarded: a workspace's error goes to the status line, not out of Qt."""
        got: list[object] = [None]
        self.studio.guard(label, lambda: got.__setitem__(0, callback()))()
        return got[0]

    def _send(self, event: Pointer) -> Gesture:
        got = self._ask("pointer", lambda: self.studio.active.pointer(event))
        return got if isinstance(got, Gesture) else Gesture.NONE

    def _consumed(self) -> Gesture:
        out = Gesture.NONE
        for gesture in self._held.values():
            out |= gesture
        return out

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._press(pointer("press", event, self._size()))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._press(pointer("press", event, self._size(), double=True))

    def _press(self, event: Pointer) -> None:
        self._held[event.button] = self._send(event)
        self._last = event.pos
        self.studio.changed()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pointer_event = pointer("move", event, self._size())
        used = self._send(pointer_event) | self._consumed()
        last, self._last = self._last, pointer_event.pos
        viewport = self.studio.active.viewport
        if viewport is not None and last is not None:
            delta_x, delta_y = pointer_event.x - last[0], pointer_event.y - last[1]
            if Button.LEFT in self._held and Button.LEFT in pointer_event.buttons:
                if Gesture.ORBIT not in used:
                    viewport.camera.orbit(delta_x, delta_y)
            elif (
                any(button in self._held for button in PAN_BUTTONS)
                and pointer_event.buttons & PAN_BUTTONS
            ):
                if Gesture.PAN not in used:
                    viewport.camera.pan(delta_x, delta_y, self.height())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pointer_event = pointer("release", event, self._size())
        self._send(pointer_event)
        self._held.pop(pointer_event.button, None)
        self._last = pointer_event.pos
        self.studio.changed()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        pointer_event = pointer("wheel", event, self._size())
        used = self._send(pointer_event)
        viewport = self.studio.active.viewport
        if viewport is not None and Gesture.DOLLY not in (used | self._consumed()):
            viewport.camera.dolly(pointer_event.wheel)
        if used:
            self.studio.changed()
        else:
            self.update()

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        x, y = self._last or (-1.0, -1.0)
        self._send(Pointer("leave", x, y, self._size()))
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        named_key = key(event)
        if named_key is not None and self._ask("key", lambda: self.studio.active.key(named_key)):
            self.studio.changed()
        else:
            super().keyPressEvent(event)


class GLView(ViewBase, QOpenGLWidget):
    """Draws `studio.active`, whichever workspace that is, in Qt's GL context."""

    def __init__(self, studio: Studio, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._set_up(studio)

    def initializeGL(self) -> None:  # noqa: N802
        ctx = self.context()
        if ctx is not None:
            ctx.aboutToBeDestroyed.connect(self.release)

    def release(self) -> None:
        """The workspaces' GL objects, then moderngl's view of the context, while current."""
        ctx = self.studio.ctx
        live = self.isValid()
        if live:
            self.makeCurrent()
        self.studio.close()
        if ctx is not None:
            ctx.release()
        if live:
            self.doneCurrent()

    @contextmanager
    def current(self) -> Iterator[None]:
        """This view's GL context current inside (`Studio.gl_current`), none after; nothing to
        do before the view has a context, or while it is current (a paint)."""
        ctx = self.context()
        if ctx is None or not self.isValid() or QOpenGLContext.currentContext() is ctx:
            yield
            return
        with borrowed():
            self.makeCurrent()
            try:
                yield
            finally:
                self.doneCurrent()

    def paintGL(self) -> None:  # noqa: N802
        self.studio.guard("draw", self._draw)()

    def _draw(self) -> None:
        viewport = self._frame()
        if viewport is None:
            return
        screen = self._screen_fbo(viewport.ctx)
        screen.use()  # Viewport.draw comes back to it
        viewport.resize(screen.size)
        viewport.draw()
        viewport.ctx.copy_framebuffer(screen, viewport.target.resolved)
        screen.use()
        self._pixel_store()
        self._paint_over(viewport)
        if self.studio.active.animating():
            self.update()

    def _screen_fbo(self, ctx: moderngl.Context) -> moderngl.Framebuffer:
        """The widget's own framebuffer, asked for every frame: a resize makes a new one, which
        may reuse the old one's name. A reference: never released."""
        return ctx.detect_framebuffer(int(self.defaultFramebufferObject()))

    def _pixel_store(self) -> None:
        ctx = self.context()
        if ctx is not None:
            gl_funcs = ctx.functions()
            gl_funcs.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
            gl_funcs.glPixelStorei(GL_PACK_ALIGNMENT, 4)


class HeadlessView(ViewBase, QWidget):
    """`GLView`'s frame where Qt has no GL: drawn on the active viewport's context (the
    studio's standalone one, `Studio.standalone_gl`, for a workspace set up here), read back and
    painted. While a workspace animates it repaints every `HEADLESS_FRAME_MS`."""

    def __init__(self, studio: Studio, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._set_up(studio)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._released = False
        self._inside = False
        self._frames = QTimer(self)  # repeating: an idle wait never counts it
        self._frames.setInterval(HEADLESS_FRAME_MS)
        self._frames.timeout.connect(self.update)

    def _context(self, make: bool) -> moderngl.Context | None:
        """The context the active workspace draws on: its viewport's, else the studio's, made
        first when `make`; None before it is made, without GL and once released."""
        if self._released:
            return None
        viewport = self.studio.active.viewport
        if viewport is not None:
            return viewport.ctx
        return self.studio.standalone_gl() if make else self.studio.ctx

    @contextmanager
    def current(self) -> Iterator[None]:
        """The active workspace's context current inside (`Studio.gl_current`); nothing to do
        before the first frame."""
        ctx = self._context(make=False)
        if ctx is None:
            yield
            return
        with self._entered(ctx):
            yield

    @contextmanager
    def _entered(self, ctx: moderngl.Context) -> Iterator[None]:
        """`ctx` current inside, the newest standalone one after (`borrowed`): leaving `with ctx:`
        gives back the one before on CGL but none on EGL. Inside already (a paint), nothing."""
        if self._inside:
            yield
            return
        self._inside = True
        try:
            with borrowed(), ctx:
                yield
        finally:
            self._inside = False

    def release(self) -> None:
        """The workspaces' GL objects inside their context, then the studio's standalone one;
        once."""
        if self._released:
            return
        self._frames.stop()
        ctx = self.studio.ctx
        with self.current():
            self.studio.close()
        self._released = True
        if ctx is not None:
            with borrowed():  # a release may leave no context current
                ctx.release()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        self.studio.guard("draw", self._draw)()

    def _draw(self) -> None:
        ctx = self._context(make=True)
        if ctx is None:
            self._paint_error()
            return
        with self._entered(ctx):
            viewport = self._frame()
            if viewport is None:
                return
            ratio = self.devicePixelRatioF()
            viewport.resize((round(self.width() * ratio), round(self.height() * ratio)))
            viewport.draw()
            pixels = viewport.target.read()
        height, width = pixels.shape[:2]
        frame = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBX8888)
        frame.setDevicePixelRatio(ratio)
        self._paint_over(viewport, frame)
        if not self.studio.active.animating():
            self._frames.stop()
        elif not self._frames.isActive():
            self._frames.start()

    def grabFramebuffer(self) -> QImage:  # noqa: N802
        """The view as it shows, frame and overlay: `QOpenGLWidget.grabFramebuffer`'s twin."""
        return self.grab().toImage()


def make_view(studio: Studio, parent: QWidget | None = None) -> GLView | HeadlessView:
    """The window's 3D view: Qt's GL widget, or the headless one on a platform without GL."""
    if QGuiApplication.platformName() in HEADLESS_PLATFORMS:
        return HeadlessView(studio, parent)
    return GLView(studio, parent)
