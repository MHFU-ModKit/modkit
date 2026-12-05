# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Input as a user gives it, through QTest, posted to the event loop step by step.

No handler runs inside the driver's own call: a step that opens a modal waits in its nested
loop while the driver's next requests come through. A menu action opens the menus on its path
first; a combo opens its list and clicks the row.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import shiboken6
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QContextMenuEvent, QKeySequence, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QMenu,
    QMenuBar,
    QRadioButton,
    QScrollArea,
    QWidget,
)

from ui_driver.protocol import DriverError

Step = Callable[[], bool | None]
"""One piece of input; False asks to be run again a little later (a menu not up yet)."""
RETRY_MS = 10
RETRIES = 50
"""How often a step that is not ready yet runs again, half a second in all."""

BUTTONS = {
    "left": Qt.MouseButton.LeftButton,
    "right": Qt.MouseButton.RightButton,
    "middle": Qt.MouseButton.MiddleButton,
}
MODIFIERS = {
    "shift": Qt.KeyboardModifier.ShiftModifier,
    "ctrl": Qt.KeyboardModifier.ControlModifier,
    "alt": Qt.KeyboardModifier.AltModifier,
    "meta": Qt.KeyboardModifier.MetaModifier,
}


def button_of(name: Any) -> Qt.MouseButton:
    """A mouse button by name, left when None."""
    if name is None:
        return Qt.MouseButton.LeftButton
    if name not in BUTTONS:
        raise DriverError("bad_params", f"button is one of {', '.join(BUTTONS)}")
    return BUTTONS[name]


def modifiers_of(names: Any) -> Qt.KeyboardModifier:
    """A list of "shift", "ctrl", "alt", "meta" (Ctrl is Cmd on macOS, as in Qt)."""
    out = Qt.KeyboardModifier.NoModifier
    for name in names or ():
        if name not in MODIFIERS:
            raise DriverError("bad_params", f"modifiers are {', '.join(MODIFIERS)}")
        out |= MODIFIERS[name]
    return out


def point_of(value: Any, widget: QWidget) -> QPoint:
    """[x, y] inside `widget`, its centre when None (a check box's box and label, which take
    the click, not its stretched width)."""
    if value is None:
        if isinstance(widget, QCheckBox | QRadioButton):
            return QPoint(min(widget.sizeHint().width(), widget.width()) // 2, widget.height() // 2)
        return widget.rect().center()
    if (
        not isinstance(value, list | tuple)
        or len(value) != 2
        or not all(isinstance(number, int | float) for number in value)
    ):
        raise DriverError("bad_params", "a point is [x, y]")
    point = QPoint(round(value[0]), round(value[1]))
    if not widget.rect().contains(point):
        raise DriverError(
            "bad_params",
            f"{list(value)} is outside the target ({widget.width()}x{widget.height()})",
        )
    return point


@dataclass
class Steps:
    """Input chains in flight: one is busy while queued, or running outside a modal."""

    queued: int = 0
    running: int = 0
    failures: list[str] = field(default_factory=list)

    def post(self, steps: Sequence[Step]) -> None:
        """Runs `steps` one per event-loop turn, from the next turn on."""
        self.queued += 1
        QTimer.singleShot(0, lambda: self._run(list(steps), 0, 0))

    def busy(self) -> bool:
        """Whether input is queued, or runs with no modal or popup holding it."""
        blocked = QApplication.activeModalWidget() or QApplication.activePopupWidget()
        return self.queued > 0 or (self.running > 0 and blocked is None)

    def _run(self, steps: list[Step], index: int, tries: int) -> None:
        self.queued -= 1
        self.running += 1
        try:
            ready = steps[index]()
        except DriverError as error:
            self.failures.append(error.message)
            ready = None
            steps = steps[: index + 1]
        except Exception as error:  # the app's slot raised through QTest: the app's error
            self.failures.append(f"{type(error).__name__}: {error}")
            ready = None
            steps = steps[: index + 1]
        finally:
            self.running -= 1
        if ready is False:
            if tries >= RETRIES:
                self.failures.append(f"step {index + 1} of {len(steps)} never got ready")
                return
            self.queued += 1
            QTimer.singleShot(RETRY_MS, lambda: self._run(steps, index, tries + 1))
        elif index + 1 < len(steps):
            self.queued += 1
            QTimer.singleShot(0, lambda: self._run(steps, index + 1, 0))


# ---- mouse ------------------------------------------------------------------------------- #


def into_sight(widget: QWidget) -> None:
    """Scrolls every scroll area around `widget` to it, as a user would before a click."""
    inner, outer = widget, widget.parentWidget()
    while outer is not None and not outer.isWindow():
        content = outer.widget() if isinstance(outer, QScrollArea) else None
        if isinstance(outer, QScrollArea) and content is not None and content.isAncestorOf(inner):
            outer.ensureWidgetVisible(inner)
            inner = outer
        outer = outer.parentWidget()


def click(
    widget: QWidget, point: QPoint, button: Qt.MouseButton, modifiers: Any, double: bool = False
) -> Step:
    """A click; a right one asks for the context menu while held, as the window system does,
    and a double one is a click then the double-click (an item view needs the press first)."""

    def step() -> None:
        into_sight(widget)
        if double:
            QTest.mouseClick(widget, button, modifiers, point)
            QTest.mouseDClick(widget, button, modifiers, point)
        elif button == Qt.MouseButton.RightButton:
            QTest.mousePress(widget, button, modifiers, point)
            menu = QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, point, widget.mapToGlobal(point), modifiers
            )
            QApplication.sendEvent(widget, menu)
            QTest.mouseRelease(widget, button, modifiers, point)
        else:
            QTest.mouseClick(widget, button, modifiers, point)

    return step


def drag(
    widget: QWidget,
    points: Sequence[QPoint],
    button: Qt.MouseButton,
    modifiers: Any,
) -> list[Step]:
    """Press at the first point, a move to each next one, release at the last."""

    def press() -> None:
        QTest.mousePress(widget, button, modifiers, points[0])

    def move(point: QPoint) -> Step:
        return lambda: QTest.mouseMove(widget, point)

    def release() -> None:
        QTest.mouseRelease(widget, button, modifiers, points[-1])

    return [press, *(move(point) for point in points[1:]), release]


def line(start: QPoint, end: QPoint, steps: int) -> list[QPoint]:
    """`steps` points from `start` to `end`, both included."""
    count = max(1, steps)
    return [
        QPoint(
            round(start.x() + (end.x() - start.x()) * number / count),
            round(start.y() + (end.y() - start.y()) * number / count),
        )
        for number in range(count + 1)
    ]


def wheel(widget: QWidget, point: QPoint, delta: Any, modifiers: Any) -> Step:
    """A wheel turn of `delta` (y, or [x, y]) eighths of a degree; 120 is one notch."""
    if isinstance(delta, int | float) and not isinstance(delta, bool):
        angle = QPoint(0, round(delta))
    elif isinstance(delta, list | tuple) and len(delta) == 2:
        angle = QPoint(round(delta[0]), round(delta[1]))
    else:
        raise DriverError("bad_params", "delta is a number or [x, y]")

    def step() -> None:
        event = QWheelEvent(
            QPointF(point),
            QPointF(widget.mapToGlobal(point)),
            QPoint(),
            angle,
            Qt.MouseButton.NoButton,
            modifiers,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(widget, event)

    return step


# ---- menus ------------------------------------------------------------------------------- #


def open_menus(chain: Sequence[QWidget]) -> list[Step]:
    """Opens each menu of `chain` (a menu bar, then menus) by clicking its title in the one
    before; the last menu ends up open."""
    out: list[Step] = []
    for outer, inner in zip(chain, chain[1:], strict=False):
        out.append(_open(outer, inner))
    return out


def _open(outer: QWidget, inner: QWidget) -> Step:
    def step() -> bool | None:
        if inner.isVisible():
            return None
        if not outer.isVisible():
            return False
        assert isinstance(inner, QMenu)
        rect = (
            outer.actionGeometry(inner.menuAction())
            if isinstance(outer, QMenuBar | QMenu)
            else None
        )
        if rect is None or rect.isEmpty():
            return False
        QTest.mouseClick(
            outer, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center()
        )
        return None

    return step


def trigger(menu: QMenu, action: QAction, modifiers: Any) -> Step:
    """Clicks `action` in `menu` once it is up."""

    def step() -> bool | None:
        if not menu.isVisible():
            return False
        rect = menu.actionGeometry(action)
        if rect.isEmpty():
            return False
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, modifiers, rect.center())
        return None

    return step


# ---- combos ------------------------------------------------------------------------------ #


def replaced(widget: QWidget) -> bool:
    """Whether the app deleted `widget` since the step before: its own pick or click may rebuild
    the control, and a step on a gone control has nothing left to do."""
    return not shiboken6.isValid(widget)


def choose(combo: QComboBox, row: int) -> list[Step]:
    """Opens the list, moves onto the row and clicks it. The move goes far from the opening
    click first: Qt ignores a release near it for a double-click interval."""

    def opened() -> None:
        QTest.mouseClick(combo, Qt.MouseButton.LeftButton)

    def pick() -> bool | None:
        if replaced(combo):
            return None
        view = combo.view()
        if not view.isVisible():
            return False
        index = combo.model().index(row, combo.modelColumn())
        view.scrollTo(index)
        rect = view.visualRect(index)
        viewport = view.viewport()
        far = (
            viewport.rect().bottomRight()
            if rect.center().y() < viewport.height() / 2
            else QPoint(1, 1)
        )
        QTest.mouseMove(viewport, far)
        QTest.mouseMove(viewport, rect.center())
        QTest.mouseClick(
            viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center()
        )
        return None

    def closed() -> bool | None:
        if replaced(combo):
            return None
        if combo.view().isVisible():  # the click was eaten: the keyboard, as a user would
            QTest.keyClick(combo.view(), Qt.Key.Key_Escape)
            combo.setFocus()
            QTest.keyClick(combo, Qt.Key.Key_Home)
            for _ in range(row):
                QTest.keyClick(combo, Qt.Key.Key_Down)
        return None

    return [opened, pick, closed]


# ---- keys -------------------------------------------------------------------------------- #


def focus(widget: QWidget) -> Step:
    """The widget takes the keyboard as a click into it would give it."""

    def step() -> None:
        window = widget.window()
        if not window.isActiveWindow():
            window.activateWindow()
        widget.setFocus(Qt.FocusReason.MouseFocusReason)

    return step


def typed(widget: QWidget, text: str, replace: bool, submit: bool) -> list[Step]:
    """Steps typing `text`: select-all first when `replace`, Return after when `submit`."""
    inner = widget.lineEdit() if isinstance(widget, QAbstractSpinBox | QComboBox) else None
    receiver = inner if inner is not None else widget

    def select_all() -> None:
        QTest.keySequence(receiver, QKeySequence(QKeySequence.StandardKey.SelectAll))

    def keys() -> None:
        for char in text:
            if char.isascii():
                QTest.keyClicks(receiver, char)
            else:  # QTest maps only ASCII to keys and aborts the process on the rest
                QTest.sendKeyEvent(
                    QTest.KeyAction.Click,
                    receiver,
                    Qt.Key.Key_unknown,
                    char,
                    Qt.KeyboardModifier.NoModifier,
                )

    def enter() -> None:
        QTest.keyClick(receiver, Qt.Key.Key_Return)

    steps: list[Step] = [focus(widget)]
    if replace:
        steps.append(select_all)
    steps.append(keys)
    if submit:
        steps.append(enter)
    return steps


def _readable(parsed: QKeySequence) -> bool:
    keys = [parsed[index].key() for index in range(parsed.count())]  # type: ignore[index]  # stubs lack operator[]
    return bool(keys) and Qt.Key.Key_unknown not in keys


def sequence(widget: QWidget | None, keys: str) -> list[Step]:
    """A key sequence ("Ctrl+Z", "Return", "Alt+Left", or as the system writes it) to
    `widget`, else to the focused control of the active window."""
    parsed = QKeySequence.fromString(keys, QKeySequence.SequenceFormat.PortableText)
    if not _readable(parsed):
        parsed = QKeySequence.fromString(keys, QKeySequence.SequenceFormat.NativeText)
    if not _readable(parsed):
        raise DriverError("bad_params", f"{keys!r} is no key sequence Qt reads")

    def step() -> None:
        receiver = widget or QApplication.focusWidget() or QApplication.activeWindow()
        if receiver is None:
            raise DriverError("not_found", "no control has the keyboard")
        QTest.keySequence(receiver, parsed)

    return [focus(widget), step] if widget is not None else [step]
