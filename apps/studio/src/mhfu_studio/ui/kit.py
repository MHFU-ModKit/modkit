# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The controls every panel is made of. Each one that does something takes `tip=`: what it
does, in words someone new understands, and a `name=`: its object name, which addresses it;
`audit` finds the ones that slipped. A tip is set once: a label, a part or a menu entry does
not repeat its control's.

Panels use these instead of raw Qt widgets so they look alike and the theme reaches them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeVar

from mhfu.findings import Level
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QAccessible,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from ui_driver.qt.tree import INTERACTIVE as QT_CONTROLS
from ui_driver.qt.tree import is_control
from ui_driver.qt.tree import path_of as driver_path

from mhfu_studio.ui import theme

Role = Literal["normal", "primary", "danger"]
#: a number field's least width; three share a 300 px dock
MIN_FIELD = 56
#: a data-colour square's side
SWATCH = 12
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
Slot = Callable[..., object]
WidgetT = TypeVar("WidgetT", bound=QWidget)


#: an object name: lower case, digits and `_`; a repeated control is `role.key`
NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)?")


def spoken(name: str) -> str:
    """The accessible name a control gets from its object name: `show_log` is "show log"."""
    return name.replace("_", " ").replace(".", " ")


def slug(text: str) -> str:
    """`text` as a name key: lower case, runs of other characters one `_`."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def named(widget: WidgetT, name: str) -> WidgetT:
    """Names `widget` for addressing; with no text of its own it is spoken from the name."""
    if NAME.fullmatch(name) is None:
        raise ValueError(f"{type(widget).__name__}: {name!r} is not a lower_case name")
    widget.setObjectName(name)
    own_text = isinstance(widget, QAbstractButton) and widget.text().strip()
    if not own_text:
        widget.setAccessibleName(spoken(name))
    return widget


def _tip(widget: QWidget, tip: str) -> None:
    if not tip.strip():
        raise ValueError(
            f"{type(widget).__name__} {widget.objectName() or ''}: a control needs a tip"
        )
    widget.setToolTip(tip)


def mark(widget: QWidget, kind: str) -> None:
    """What the theme styles `widget` as: a `kind` property, never an object name."""
    widget.setProperty("kind", kind)


def _call(slot: Slot) -> Callable[..., None]:
    def run(*_: object) -> None:
        slot()

    return run


# ---- buttons ----------------------------------------------------------------------------- #


def button(
    text: str, *, name: str, tip: str, on: Slot, role: Role = "normal", icon: str | None = None
) -> QPushButton:
    """`on` takes no arguments; wrap it in `studio.act` when it changes the document."""
    widget = QPushButton(text)
    named(widget, name)
    _tip(widget, tip)
    if role != "normal":
        widget.setProperty("role", role)
    if icon:
        theme.bind(widget, icon)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(_call(on))
    return widget


def icon_button(
    icon: str, *, name: str, tip: str, on: Slot, checkable: bool = False
) -> QToolButton:
    widget = QToolButton()
    named(widget, name)
    _tip(widget, tip)
    theme.bind(widget, icon)
    widget.setCheckable(checkable)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(_call(on))
    return widget


def check(
    text: str, *, name: str, tip: str, on: Callable[[bool], object], checked: bool = False
) -> QCheckBox:
    checkbox = QCheckBox(text)
    named(checkbox, name)
    _tip(checkbox, tip)
    checkbox.setChecked(checked)
    checkbox.toggled.connect(on)
    return checkbox


class Segment(QToolButton):
    """A button the theme draws bold when checked: as wide as its text in bold, else cut."""

    def sizeHint(self) -> QSize:  # noqa: N802
        size, text = super().sizeHint(), self.text()
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)  # the theme's 600
        extra_width = QFontMetrics(bold).horizontalAdvance(
            text
        ) - self.fontMetrics().horizontalAdvance(text)
        return QSize(size.width() + max(extra_width, 0), size.height())


class Segmented(QWidget):
    """A pill row of exclusive choices; `on(id)` fires on a click, not on `set`."""

    def __init__(
        self,
        choices: Sequence[tuple[str, str]],
        *,
        name: str,
        tip: str,
        on: Callable[[str], object],
        current: str | None = None,
        tips: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__()
        named(self, name)
        mark(self, "seg")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        _tip(self, tip)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.ids = [choice_id for choice_id, _ in choices]
        self.buttons: dict[str, QToolButton] = {}
        for index, (cid, label) in enumerate(choices):
            segment = Segment()
            segment.setText(label)
            segment.setObjectName(f"choice.{cid}")
            segment.setCheckable(True)
            segment.setToolTip((tips or {}).get(cid, ""))  # else the row's
            segment.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(segment, index)
            lay.addWidget(segment)
            self.buttons[cid] = segment
        self.set(current if current is not None else self.ids[0])
        self.group.idClicked.connect(lambda index: on(self.ids[index]))

    def set(self, cid: str) -> None:
        if cid in self.buttons:
            self.buttons[cid].setChecked(True)

    @property
    def value(self) -> str:
        return self.ids[max(self.group.checkedId(), 0)]


# ---- values ------------------------------------------------------------------------------ #


class _WheelNeedsFocus(QObject):
    """A wheel over a field without focus scrolls the panel instead of changing the value."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.Wheel or not isinstance(obj, QWidget) or obj.hasFocus():
            return False
        event.ignore()  # Qt hands an ignored wheel event on to the parent
        return True


def _wheel_needs_focus(widget: QWidget) -> None:
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # not WheelFocus: a wheel does not take it
    widget.installEventFilter(_WheelNeedsFocus(widget))


def number(
    *,
    name: str,
    tip: str,
    value: float = 0.0,
    step: float = 1.0,
    decimals: int = 0,
    low: float = -1e9,
    high: float = 1e9,
    suffix: str = "",
    on: Callable[[float], object] | None = None,
) -> QDoubleSpinBox:
    """`on` fires when an edit is done (Return, focus out, a step), not on every keystroke."""
    spin = _double(value=value, step=step, decimals=decimals, low=low, high=high, suffix=suffix)
    named(spin, name)
    _tip(spin, tip)
    if on is not None:
        spin.valueChanged.connect(on)
    return spin


def _double(
    *,
    value: float,
    step: float,
    decimals: int,
    low: float = -1e9,
    high: float = 1e9,
    suffix: str = "",
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(low, high)
    spin.setDecimals(decimals)
    spin.setSingleStep(step)
    spin.setValue(value)
    spin.setSuffix(suffix)
    spin.setKeyboardTracking(False)
    spin.setAccelerated(True)
    spin.setMinimumWidth(MIN_FIELD)  # else the range's widest text sets it, wider than a dock
    _wheel_needs_focus(spin)
    return spin


def integer(
    *,
    name: str,
    tip: str,
    value: int = 0,
    low: int = -(2**31),
    high: int = 2**31 - 1,
    step: int = 1,
    on: Callable[[int], object] | None = None,
) -> QSpinBox:
    spin = QSpinBox()
    named(spin, name)
    _tip(spin, tip)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setValue(value)
    spin.setKeyboardTracking(False)
    spin.setMinimumWidth(MIN_FIELD)
    _wheel_needs_focus(spin)
    if on is not None:
        spin.valueChanged.connect(on)
    return spin


class Vec3(QWidget):
    """x, y, z fields under one tip; `value()` reads them, `reset()` returns to the start."""

    def __init__(
        self,
        value: Sequence[float] = (0.0, 0.0, 0.0),
        *,
        name: str,
        tip: str,
        step: float = 1.0,
        decimals: int = 1,
        on: Callable[[list[float]], object] | None = None,
    ) -> None:
        super().__init__()
        named(self, name)
        _tip(self, tip)  # a field without its own shows this one
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.default = [float(component) for component in value]
        self.boxes = []
        for axis, component in zip("xyz", self.default, strict=True):
            spin = _double(value=component, step=step, decimals=decimals)
            spin.setPrefix(f"{axis}  ")
            spin.setObjectName(axis)
            spin.setAccessibleName(f"{spoken(name)} {axis}")
            if on is not None:
                spin.valueChanged.connect(lambda _: on(self.value()))
            lay.addWidget(spin, 1)
            self.boxes.append(spin)

    def value(self) -> list[float]:
        return [spin.value() for spin in self.boxes]

    def set(self, values: Sequence[float]) -> None:
        for spin, x in zip(self.boxes, values, strict=True):
            spin.blockSignals(True)
            spin.setValue(float(x))
            spin.blockSignals(False)

    def reset(self) -> None:
        self.set(self.default)


class Slider(QWidget):
    """A slider with its value beside it; `on(value)` while dragging."""

    def __init__(
        self,
        low: float,
        high: float,
        value: float,
        *,
        name: str,
        tip: str,
        decimals: int = 2,
        on: Callable[[float], object] | None = None,
    ) -> None:
        super().__init__()
        self.low, self.high, self.decimals = low, high, decimals
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        named(self, name)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("slider")
        self.slider.setAccessibleName(spoken(name))
        _tip(self, tip)  # the slider shows its parent's
        _wheel_needs_focus(self.slider)
        self.slider.setRange(0, 1000)
        self.label = label("", role="muted")
        self.label.setMinimumWidth(48)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.label)
        self.slider.valueChanged.connect(self._moved)
        self._on_change = on
        self.set(value)

    def _moved(self, position: int) -> None:
        value = self.value()
        self.label.setText(f"{value:.{self.decimals}f}")
        if self._on_change is not None:
            self._on_change(value)

    def value(self) -> float:
        return self.low + (self.high - self.low) * self.slider.value() / 1000

    def set(self, value: float) -> None:
        self.slider.blockSignals(True)
        span = (self.high - self.low) or 1.0
        self.slider.setValue(round((min(max(value, self.low), self.high) - self.low) / span * 1000))
        self.slider.blockSignals(False)
        self.label.setText(f"{self.value():.{self.decimals}f}")


def choice(
    items: Sequence[tuple[str, str]],
    *,
    name: str,
    tip: str,
    on: Callable[[str], object],
    current: str | None = None,
) -> QComboBox:
    """(id, label) pairs; `on(id)` fires on a user's pick."""
    box = QComboBox()
    named(box, name)
    _tip(box, tip)
    _wheel_needs_focus(box)
    for cid, text in items:
        box.addItem(text, cid)
    if current is not None:
        box.setCurrentIndex(max(box.findData(current), 0))
    box.activated.connect(lambda index: on(box.itemData(index)))
    return box


def refill(box: QComboBox, items: Sequence[tuple[str, str]], current: str | None = None) -> bool:
    """Sets `box`'s (id, label) items and current id without signals; rebuilds only on change."""
    box.blockSignals(True)
    try:
        now = [(box.itemData(row), box.itemText(row)) for row in range(box.count())]
        changed = now != list(items)
        if changed:
            box.clear()
            for cid, text in items:
                box.addItem(text, cid)
        if current is not None:
            box.setCurrentIndex(max(box.findData(current), 0))
        return changed
    finally:
        box.blockSignals(False)


def text_field(
    *,
    name: str,
    tip: str,
    text: str = "",
    placeholder: str = "",
    on: Callable[[str], object] | None = None,
) -> QLineEdit:
    """`on(text)` fires when editing is done."""
    line_edit = QLineEdit(text)
    named(line_edit, name)
    _tip(line_edit, tip)
    line_edit.setPlaceholderText(placeholder)
    if on is not None:
        line_edit.editingFinished.connect(lambda: on(line_edit.text()))
    return line_edit


def put(widget: QWidget, value: object) -> None:
    """Shows `value` in a control without firing its slot: a `sync()` must never act. A text
    field being typed in keeps what is typed."""
    if isinstance(widget, Vec3 | Slider):
        widget.set(value)  # type: ignore[arg-type]
        return
    with QSignalBlocker(widget):
        if isinstance(widget, QSpinBox):
            widget.setValue(int(value))  # type: ignore[call-overload]
        elif isinstance(widget, QDoubleSpinBox):
            widget.setValue(float(value))  # type: ignore[arg-type]
        elif isinstance(widget, QAbstractButton):
            widget.setChecked(bool(value))
        elif isinstance(widget, QLineEdit):
            if not widget.hasFocus() and widget.text() != str(value):
                widget.setText(str(value))
        elif isinstance(widget, QComboBox):
            widget.setCurrentIndex(max(widget.findData(value), 0))
        elif isinstance(widget, Segmented):
            widget.set(str(value))
        else:
            raise TypeError(f"put: {type(widget).__name__}")


# ---- text -------------------------------------------------------------------------------- #

LabelRole = Literal[
    "body", "muted", "title", "heading", "next", "dock", "caps", "chip", "mono", "hint"
]


def label(
    text: str = "", *, role: LabelRole = "body", wrap: bool = True, selectable: bool = False
) -> QLabel:
    widget = QLabel(text)
    if role != "body":
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


class Alert(QLabel):
    """Text in a level's colour (None: its role's), which a theme switch recolours."""

    def __init__(
        self,
        text: str = "",
        level: Level | None = "warning",
        *,
        role: LabelRole = "body",
        wrap: bool = True,
    ) -> None:
        super().__init__(text)
        if role != "body":
            self.setProperty("role", role)
        self.setWordWrap(wrap)
        self.set_level(level)

    @property
    def level(self) -> Level | None:
        current: Level | None = self.property("level")
        return current

    def set_level(self, level: Level | None) -> None:
        if self.level != level:
            self.setProperty("level", level)
            self.style().unpolish(self)  # the stylesheet's level rule applies on a re-polish
            self.style().polish(self)


class Elided(Alert):
    """A one-line `Alert` that takes the room it is given and ends in an ellipsis where that
    runs out, so a long word never widens its panel; its tip should carry the whole."""

    def __init__(
        self, text: str = "", level: Level | None = "warning", *, role: LabelRole = "body"
    ) -> None:
        super().__init__(text, level, role=role, wrap=False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        room = self.contentsRect()
        shown = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, room.width()
        )
        painter.drawText(room, int(LEFT), shown)


def pill(level: Level, text: str | None = None) -> Alert:
    """A one-line `Alert` that names its level unless given `text`."""
    return Alert(level if text is None else text, level, wrap=False)


def swatch_icon(color: Sequence[float]) -> QIcon:
    """A square of a data colour (RGB or RGBA, drawn opaque): the view's own, so a row and
    what it names in the view match."""
    pixmap = QPixmap(SWATCH, SWATCH)
    pixmap.fill(theme.color((float(color[0]), float(color[1]), float(color[2]), 1.0)))
    return QIcon(pixmap)


class Swatch(QLabel):
    """A data colour beside a heading or a field; `set(None)` hides it."""

    def __init__(self, color: Sequence[float] | None = None, tip: str = "") -> None:
        super().__init__()
        if tip:
            self.setToolTip(tip)
        self.set(color)

    def set(self, color: Sequence[float] | None) -> None:
        self.setVisible(color is not None)
        if color is not None:
            self.setPixmap(swatch_icon(color).pixmap(SWATCH, SWATCH))


# ---- layout ------------------------------------------------------------------------------ #


def row(
    *widgets: QWidget, stretch: bool = False, spacing: int = 6, grow: QWidget | None = None
) -> QWidget:
    """`widgets` side by side; `stretch` leaves the spare room at the end, `grow` gives it to one
    of them instead."""
    widget = QWidget()
    lay = QHBoxLayout(widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        lay.addWidget(x, int(x is grow))
    if stretch:
        lay.addStretch(1)
    return widget


class Form(QWidget):
    """Label: control rows."""

    def __init__(self) -> None:
        super().__init__()
        self.layout_ = QFormLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.layout_.setHorizontalSpacing(10)
        self.layout_.setVerticalSpacing(6)

    def row(self, text: str, widget: QWidget) -> QLabel:
        caption = label(text, role="muted", wrap=False)
        self.layout_.addRow(caption, widget)
        return caption


class Section(QFrame):
    """A titled group inside a panel, on the panel's own surface; add to `body`."""

    def __init__(self, title: str, *, tip: str = "") -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(6)
        self.title = label(title, role="caps", wrap=False)
        if tip:
            self.title.setToolTip(tip)
        lay.addWidget(self.title)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        lay.addLayout(self.body)


class More(QFrame):
    """A collapsed group for the expert controls of a panel; add to `body`."""

    def __init__(self, title: str = "More", *, name: str, tip: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(6)
        self.toggle = QToolButton()
        self.toggle.setObjectName(name)
        mark(self.toggle, "more")  # the theme draws it as a quiet disclosure
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setToolTip(tip)
        self.toggle.toggled.connect(self.set_open)
        lay.addWidget(self.toggle)
        self.inner = QWidget()
        self.body = QVBoxLayout(self.inner)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(6)
        lay.addWidget(self.inner)
        self.inner.setVisible(False)

    def set_open(self, opened: bool) -> None:
        self.toggle.setChecked(opened)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        self.inner.setVisible(opened)


class Pages(QStackedWidget):
    """A panel's page, or its empty state (a `Empty`, or a stack of them); only the one shown
    takes room. The other leaves the stack, whose height for a width is its tallest member's,
    hidden ones too."""

    def __init__(self, page: QWidget, empty: QWidget) -> None:
        super().__init__()
        self.page, self.empty = page, empty
        empty.setParent(self)
        empty.hide()
        self.addWidget(page)

    def show_page(self, shown: bool) -> None:
        cur, other = (self.page, self.empty) if shown else (self.empty, self.page)
        if self.currentWidget() is not cur:
            self.addWidget(cur)
            self.setCurrentWidget(cur)
            self.removeWidget(other)  # it stays our child, hidden


class Empty(QWidget):
    """What a panel shows when it has nothing: what is missing and the way to get it, as an
    action (button name, text, tip, slot)."""

    def __init__(
        self, title: str, hint: str, action: tuple[str, str, str, Slot] | None = None
    ) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 18, 12, 18)
        lay.setSpacing(6)
        lay.addStretch(1)
        self.title = label(title, role="title")
        self.hint = label(hint, role="muted")
        for widget in (self.title, self.hint):
            widget.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            lay.addWidget(widget)
        if action is not None:
            name, text, tip, callback = action
            action_button = button(text, name=name, tip=tip, on=callback, role="primary")
            lay.addWidget(action_button, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(2)

    def say(self, title: str, hint: str) -> None:
        self.title.setText(title)
        self.hint.setText(hint)


# ---- lists ------------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Item:
    text: str
    data: Hashable = None
    tip: str = ""
    level: Level | None = None


class Items(QListWidget):
    """A list rebuilt only when its items change; `picked` carries a clicked item's data."""

    picked = Signal(object)

    def __init__(self, *, name: str, tip: str, empty: str = "") -> None:
        super().__init__()
        named(self, name)
        _tip(self, tip)
        self.empty = empty
        self._shown: list[Item] | None = None
        self.itemClicked.connect(self._pick)
        self.itemActivated.connect(self._pick)

    def set_items(self, items: Sequence[Item]) -> bool:
        """True when it rebuilt."""
        items = list(items)
        if items == self._shown:
            return False
        self._shown = items
        self.clear()
        for item in items:
            list_item = QListWidgetItem(item.text)
            list_item.setData(Qt.ItemDataRole.UserRole, item.data)
            if item.tip:
                list_item.setToolTip(item.tip)
            if item.level is not None:
                list_item.setForeground(theme.level(item.level))
            self.addItem(list_item)
        if not items and self.empty:
            list_item = QListWidgetItem(self.empty)
            list_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addItem(list_item)
        return True

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:  # a theme switch: level colours follow
            for index, item in enumerate(self._shown or []):
                if item.level is not None:
                    self.item(index).setForeground(theme.level(item.level))

    def _pick(self, list_item: QListWidgetItem) -> None:
        data = list_item.data(Qt.ItemDataRole.UserRole)
        if data is not None:
            self.picked.emit(data)


def fit_rows(table: QTableWidget, most: int) -> None:
    """`table` as tall as its rows, up to `most` of them, with room for a sideways scroll bar."""
    visible_rows = max(1, min(table.rowCount(), most))
    head = table.horizontalHeader().sizeHint().height()
    bar = table.horizontalScrollBar().sizeHint().height()
    table.setFixedHeight(
        head + visible_rows * table.verticalHeader().defaultSectionSize() + bar + 4
    )


#: a shown row: cells, data, swatch colour, tip, level, the columns drawn muted
_Row = tuple[tuple[str, ...], Hashable, tuple[float, ...] | None, str, Level | None, frozenset[int]]


class Table(QTableWidget):
    """Rows of text, rebuilt only when they change; `picked` carries a clicked row's data.

    A row may also carry a data colour (a swatch in `swatch_column`), a tip and a level, whose
    colour follows the theme, and cells drawn muted. With `numbers_from`, the columns from there
    on are right aligned and those before it take the spare room, their text wrapped."""

    picked = Signal(object)

    def __init__(
        self,
        headers: Sequence[str],
        *,
        name: str,
        tip: str,
        swatch_column: int = 0,
        numbers_from: int | None = None,
    ) -> None:
        super().__init__(0, len(headers))
        named(self, name)
        _tip(self, tip)
        self.swatch_column = swatch_column
        self.numbers_from = numbers_from
        self._headers: tuple[str, ...] = ()
        self.verticalHeader().hide()
        head = self.horizontalHeader()
        head.setStretchLastSection(True)
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setDefaultAlignment(LEFT)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setShowGrid(False)
        self._shown: list[_Row] | None = None
        self.set_headers(headers)
        self.cellClicked.connect(lambda row, _: self._pick(row))

    def set_headers(self, headers: Sequence[str]) -> None:
        """Other columns; the rows go when they differ."""
        if tuple(headers) == self._headers:
            return
        self._headers, self._shown = tuple(headers), None
        self.setRowCount(0)
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(list(headers))
        if self.numbers_from is None:
            return
        head = self.horizontalHeader()
        head.setStretchLastSection(False)
        for column in range(len(headers)):
            number = column >= self.numbers_from
            mode = QHeaderView.ResizeMode.ResizeToContents
            head.setSectionResizeMode(column, mode if number else QHeaderView.ResizeMode.Stretch)
            if (item := self.horizontalHeaderItem(column)) is not None:
                item.setTextAlignment(RIGHT if number else LEFT)

    def set_rows(
        self,
        rows: Sequence[Sequence[str]],
        data: Sequence[Hashable] | None = None,
        *,
        colors: Sequence[Sequence[float] | None] | None = None,
        tips: Sequence[str] | None = None,
        levels: Sequence[Level | None] | None = None,
        muted: Sequence[Sequence[int]] | None = None,
    ) -> bool:
        """True when it rebuilt."""
        keyed: list[_Row] = []
        for index, row in enumerate(rows):
            row_colour = None if colors is None else colors[index]
            row_data = None if data is None else data[index]
            tip, level = (
                "" if tips is None else tips[index],
                None if levels is None else levels[index],
            )
            keyed.append(
                (
                    tuple(row),
                    row_data,
                    None if row_colour is None else tuple(row_colour),
                    tip,
                    level,
                    frozenset(() if muted is None else muted[index]),
                )
            )
        if keyed == self._shown:
            return False
        self._shown = keyed
        self.setRowCount(len(keyed))
        for index, (cells, row_data, color, tip, level, quiet) in enumerate(keyed):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, row_data)
                if tip:
                    item.setToolTip(tip)
                if level is not None:
                    item.setForeground(theme.level(level))
                if column in quiet:
                    item.setForeground(theme.text(muted=True))
                if self.numbers_from is not None and column >= self.numbers_from:
                    item.setTextAlignment(RIGHT)
                if color is not None and column == self.swatch_column:
                    item.setIcon(swatch_icon(color))
                self.setItem(index, column, item)
        if self.numbers_from is not None:
            self.resizeRowsToContents()
        return True

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.numbers_from is not None:  # the wrapped columns changed width
            self.resizeRowsToContents()

    def fit(self, most: int = 8) -> None:
        fit_rows(self, most)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:  # a theme switch: level colours follow
            for index, row in enumerate(self._shown or []):
                level, quiet = row[4], row[5]
                for column in range(self.columnCount()):
                    item = self.item(index, column)
                    if item is None:
                        continue
                    if level is not None:
                        item.setForeground(theme.level(level))
                    if column in quiet:
                        item.setForeground(theme.text(muted=True))

    def select_data(self, data: Hashable) -> None:
        for index, row in enumerate(self._shown or []):
            if row[1] == data:
                self.selectRow(index)
                return
        self.clearSelection()

    def _pick(self, row: int) -> None:
        if self._shown is not None and 0 <= row < len(self._shown):
            self.picked.emit(self._shown[row][1])


class Grid(QTableWidget):
    """Numbers to type into: `edited(row, column, value)` after an edit parses (`0x` hex too)
    and falls in `low..high`. Cells are rebuilt only when what they show changes."""

    edited = Signal(int, int, int)

    def __init__(
        self,
        columns: Sequence[str],
        *,
        name: str,
        tip: str,
        low: int = 0,
        high: int = 255,
        rows: Sequence[str] = (),
    ) -> None:
        super().__init__(len(rows), len(columns))
        named(self, name)
        _tip(self, tip)
        self.low, self.high = low, high
        self.setHorizontalHeaderLabels(list(columns))
        if rows:
            self.setVerticalHeaderLabels(list(rows))
        else:
            self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setStretchLastSection(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self._shown: object = None
        self.itemChanged.connect(self._changed)

    def set_cells(
        self,
        cells: Sequence[Sequence[str]],
        *,
        editable: bool | Sequence[bool] = True,
        tips: Sequence[str] | None = None,
        headers: Sequence[str] | None = None,
    ) -> bool:
        """Rows of cell text; `editable` for all, or per column. True when it rebuilt."""
        key = (tuple(map(tuple, cells)), editable, None if tips is None else tuple(tips), headers)
        if key == self._shown:
            return False
        self._shown = key
        with QSignalBlocker(self):
            self.setRowCount(len(cells))
            if headers is not None:
                self.setVerticalHeaderLabels(list(headers))
            for row_index, row in enumerate(cells):
                for column, text in enumerate(row):
                    item = QTableWidgetItem(text)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    is_editable = editable if isinstance(editable, bool) else editable[column]
                    if not is_editable:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if tips is not None and tips[row_index]:
                        item.setToolTip(tips[row_index])
                    self.setItem(row_index, column, item)
        return True

    def fit(self, most: int = 10) -> None:
        fit_rows(self, most)

    def _changed(self, item: QTableWidgetItem) -> None:
        try:
            value = int(item.text().strip(), 0)
        except ValueError:
            value = None
        if value is None or not self.low <= value <= self.high:
            self._shown = None  # the next sync puts the old value back
            return
        self.edited.emit(item.row(), item.column(), value)


# ---- panels ------------------------------------------------------------------------------ #


def scroller(inner: QWidget) -> QScrollArea:
    """`inner` in a scroll area as wide as it, both letting the surface behind them through."""
    mark(inner, "body")
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(inner)
    return area


class Panel(QWidget):
    """A dock's content: a card on the window gradient. Add to `body`; implement `sync()`."""

    def __init__(self, *, scroll: bool = True) -> None:
        super().__init__()
        mark(self, "card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        mark(inner, "body")  # also without a scroll area
        self.body = QVBoxLayout(inner)
        self.body.setContentsMargins(10, 8, 10, 8)
        self.body.setSpacing(12)
        outer.addWidget(scroller(inner) if scroll else inner)

    def sync(self) -> None:
        """Re-reads what the panel shows; cheap and idempotent, called after every change."""


# ---- every control is named and explains itself ---------------------------------------- #


class Canvas:
    """Mixed into a widget a person draws on or points at, so it counts as a control though Qt
    knows it as none: the 3D view, Qt's GL widget or a plain one where Qt has no GL."""


#: controls made of controls: the group is addressed, its parts are not
GROUPS = (Segmented, Vec3, Slider)
#: what a person uses: Qt's controls as `ui-driver` walks them, our groups and canvases
INTERACTIVE = (*QT_CONTROLS, *GROUPS, Canvas)
#: controls whose tip is what they show: a tab's label, a canvas, a text
UNTIPPED = (QTabBar, QGraphicsView, Canvas, QPlainTextEdit, QTextEdit)
GapKind = Literal["tip", "name", "accessible_name", "duplicate_path"]


@dataclass(frozen=True)
class Gap:
    """A control that fails the rules: what is missing, where."""

    widget: QWidget
    kind: GapKind
    path: str

    def __str__(self) -> str:
        return f"{self.kind}: {type(self.widget).__name__} {self.path}"


def path_of(widget: QWidget) -> str:
    """`widget`'s path as `ui-driver` resolves it; an unnamed one is `<Class>` under its
    parent's."""
    path = driver_path(widget)
    if path is not None:
        return path
    parent = widget.parentWidget()
    own = f"<{type(widget).__name__}>"
    return own if parent is None else f"{path_of(parent)}/{own}"


def accessible_name(widget: QWidget) -> str:
    """The name Qt's accessibility reports for `widget`."""
    iface = QAccessible.queryAccessibleInterface(widget)
    return "" if iface is None else iface.text(QAccessible.Text.Name).strip()


def controls(root: QWidget) -> list[QWidget]:
    """The controls under `root` (itself included): the ones a person or a driver addresses."""
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # a rebuilt page's old one
    return [
        child
        for child in [root, *root.findChildren(QWidget)]
        if is_control(child, root, INTERACTIVE)
    ]


def audit(root: QWidget) -> list[Gap]:
    """What is missing under `root`: a tip, an object name, an accessible name, or a path shared
    by two controls. A control's own parts (a spin box's line edit, a `Vec3`'s fields, a tab bar's
    scroll arrows) do not count. Empty when all is well."""
    gaps: list[Gap] = []
    paths: dict[str, QWidget] = {}
    for widget in controls(root):
        path = path_of(widget)
        if not isinstance(widget, UNTIPPED) and not widget.toolTip().strip():
            gaps.append(Gap(widget, "tip", path))
        if NAME.fullmatch(widget.objectName()) is None and not isinstance(widget, QTabBar):
            gaps.append(Gap(widget, "name", path))
        if not accessible_name(widget):
            gaps.append(Gap(widget, "accessible_name", path))
        if path in paths:
            gaps.append(Gap(widget, "duplicate_path", path))
        paths[path] = widget
    return gaps


def orphans() -> list[QWidget]:
    """Controls nothing owns: top-level widgets that are controls, which only Python holds."""
    return [top for top in QApplication.topLevelWidgets() if isinstance(top, INTERACTIVE)]
