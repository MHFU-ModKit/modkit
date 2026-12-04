# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every colour the studio shows: two families, each dark and light, as tokens.

The stylesheet, the palette, the icons and the overlay inks all come from the current `Theme`;
no other module names a colour (a test holds that), so a theme switch reaches everything.
"""

from __future__ import annotations

import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from mhfu.findings import LEVELS, Level
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QFont, QGuiApplication, QIcon, QPalette
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QProxyStyle,
    QStyle,
    QStyleHintReturn,
    QStyleOption,
    QWidget,
)
from shiboken6 import isValid

from mhfu_studio.shell.overlay import RGBA, Color, Ink

FAMILIES = ("Ember", "Moss")
#: the kinds of a line of AI script (`mhfu_ai_script.source.Line.kind`); `code` colours each, and
#: "label" the words after a line
CODE_KINDS = ("condition", "action", "random", "flow", "state", "structure", "data")
#: the marks Follow the game puts on a line (`monster.brain_game.KINDS`); `marks` fills each, and
#: "ink" is the text on one
MARK_KINDS = ("next", "playing", "parked")
#: what an edit did to a node or line of a brain file's script; `edits` colours each, as a tint
#: or an outline the panel chooses
EDIT_KINDS = ("edited", "new", "dead")
#: the monospace families, for code and for the `mono` label role
MONO = ("Menlo", "DejaVu Sans Mono")
Mode = Literal["system", "dark", "light"]
MODES: tuple[Mode, ...] = ("system", "dark", "light")


def _rgba(hex_: str, alpha: float = 1.0) -> RGBA:
    digits = hex_.lstrip("#")
    return (
        int(digits[0:2], 16) / 255,
        int(digits[2:4], 16) / 255,
        int(digits[4:6], 16) / 255,
        alpha,
    )


def _code(dark: bool) -> dict[str, str]:
    """Code colours, the same in both families: hue says the kind, the theme says light or dark."""
    if dark:
        return {
            "condition": "#6cb6ff", "action": "#7ee0a0", "random": "#c792ea", "flow": "#ffb454",
            "state": "#4dd0c8", "structure": "#e8c46a", "data": "#8d99a6", "label": "#a89a8f",
        }  # fmt: skip
    return {
        "condition": "#1f6fb8", "action": "#1b7f3f", "random": "#8a3fb3", "flow": "#b45309",
        "state": "#0f766e", "structure": "#8a6410", "data": "#6b7785", "label": "#86695a",
    }  # fmt: skip


def _marks(dark: bool) -> dict[str, str]:
    """Mark fills, the same in both families, each with room for `ink` on it."""
    if dark:
        return {"next": "#f5b73b", "playing": "#4ade80", "parked": "#a78bfa", "ink": "#10131a"}
    return {"next": "#b45309", "playing": "#15803d", "parked": "#6d28d9", "ink": "#ffffff"}


def _edits(dark: bool) -> dict[str, str]:
    """Edit colours, the same in both families: a game node changed, new code, dead code."""
    if dark:
        return {"edited": "#38bdf8", "new": "#f472b6", "dead": "#6b7280"}
    return {"edited": "#0369a1", "new": "#be185d", "dead": "#9ca3af"}


def _inks(dark: bool, accent: str) -> dict[Ink, RGBA]:
    return {
        Ink.AXIS_X: _rgba("#ef5350" if dark else "#e53935"),
        Ink.AXIS_Y: _rgba("#66bb6a" if dark else "#43a047"),
        Ink.AXIS_Z: _rgba("#42a5f5" if dark else "#1e88e5"),
        Ink.AXIS_VIEW: _rgba("#e6e6e6" if dark else "#37474f"),
        Ink.HOT: _rgba("#ffd54f" if dark else "#d97706"),
        Ink.SELECTION: _rgba(accent),
        Ink.HOVER: _rgba(accent, 0.6),
        Ink.BOX: _rgba(accent, 0.9),
        # over the picture, whatever the theme: light text on a dark shadow
        Ink.TEXT: _rgba("#f2f2f2", 0.92),
        Ink.SHADOW: _rgba("#000000", 0.6),
        Ink.WARNING: _rgba("#fbbf24" if dark else "#d97706"),
        Ink.ERROR: _rgba("#f87171" if dark else "#dc2626"),
        Ink.EFFECT: _rgba("#d170e8" if dark else "#8f24ab"),
    }


@dataclass(frozen=True)
class Theme:
    family: str
    dark: bool
    #: the window gradient, top left to bottom right
    stops: tuple[str, str, str]
    #: a panel's fill and every hairline
    card: str
    line: str
    #: an input's fill
    entry: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    #: text on an accent fill
    on_accent: str
    #: hover and selection fills
    soft: str
    #: the second accent: the unsaved chip, highlights that are not the selection
    second: str
    danger: str
    warning: str
    #: menus, popups, tooltips: opaque
    menu: str
    #: the viewport's clear colour
    view: RGBA
    ink: dict[Ink, RGBA] = field(compare=False)
    #: a line of code by its kind, and the words after it
    code: dict[str, str] = field(compare=False)
    #: a mark on a line of code by its kind, and the text on it
    marks: dict[str, str] = field(compare=False)
    #: an edited, new or dead node or line of a brain file's script
    edits: dict[str, str] = field(compare=False)

    @property
    def name(self) -> str:
        return f"{self.family} {'dark' if self.dark else 'light'}"


def _ember(dark: bool) -> Theme:
    if dark:
        return Theme(
            "Ember", True, ("#120d0c", "#26130f", "#3f1c12"),
            "rgba(255,236,224,0.05)", "rgba(255,236,224,0.10)", "rgba(10,5,3,0.45)",
            "#f4ebe4", "#b9a194", "#ff9f43", "#ffb76b", "#1f1006", "rgba(255,159,67,0.18)",
            "#f25f5c", "#f87171", "#fbbf24", "#241411", _rgba("#1a1311"),
            _inks(True, "#ff9f43"), _code(True), _marks(True), _edits(True),
        )  # fmt: skip
    return Theme(
        "Ember", False, ("#fdf8f3", "#f7ebe0", "#efd9c6"),
        "rgba(255,255,255,0.72)", "rgba(90,40,10,0.13)", "#fffdfb",
        "#2b1a10", "#86695a", "#e8590c", "#f06f24", "#ffffff", "rgba(232,89,12,0.12)",
        "#c2410c", "#dc2626", "#b45309", "#fffaf5", _rgba("#9b877c"),
        _inks(False, "#e8590c"), _code(False), _marks(False), _edits(False),
    )  # fmt: skip


def _moss(dark: bool) -> Theme:
    if dark:
        return Theme(
            "Moss", True, ("#091613", "#10261f", "#1e3d34"),
            "rgba(230,255,245,0.05)", "rgba(230,255,245,0.10)", "rgba(2,10,8,0.45)",
            "#e2efe9", "#8fb1a4", "#4ade80", "#7ae9a0", "#06210f", "rgba(74,222,128,0.16)",
            "#fbbf24", "#f87171", "#fbbf24", "#10241e", _rgba("#0f1a17"),
            _inks(True, "#4ade80"), _code(True), _marks(True), _edits(True),
        )  # fmt: skip
    return Theme(
        "Moss", False, ("#f5faf7", "#e5f1ea", "#d2e6db"),
        "rgba(255,255,255,0.72)", "rgba(16,60,40,0.13)", "#fcfefd",
        "#11261e", "#5a786c", "#16a34a", "#22b858", "#ffffff", "rgba(22,163,74,0.12)",
        "#d97706", "#dc2626", "#b45309", "#f8fcfa", _rgba("#80948a"),
        _inks(False, "#16a34a"), _code(False), _marks(False), _edits(False),
    )  # fmt: skip


_BUILD: dict[str, Callable[[bool], Theme]] = {"Ember": _ember, "Moss": _moss}


def theme(family: str, dark: bool) -> Theme:
    return _BUILD.get(family, _ember)(dark)


def system_dark() -> bool:
    hints = QGuiApplication.styleHints()
    hints.unsetColorScheme()  # forget the one `apply` set, to read the system's
    return hints.colorScheme() != Qt.ColorScheme.Light


def resolve(family: str, mode: Mode) -> Theme:
    return theme(family, system_dark() if mode == "system" else mode == "dark")


# ---- the current theme ------------------------------------------------------------------- #

_current = theme("Ember", True)
_bound: weakref.WeakKeyDictionary[QAbstractButton | QAction, tuple[str, bool]] = (
    weakref.WeakKeyDictionary()
)
_listeners: list[Callable[[Theme], None]] = []
_shown: weakref.WeakKeyDictionary[QApplication, Theme] = weakref.WeakKeyDictionary()


class Style(QProxyStyle):
    """Fusion, the one style that honours every stylesheet rule the same way, without the
    mnemonic underlines it draws in menus off macOS."""

    def __init__(self) -> None:
        super().__init__("Fusion")

    def styleHint(  # noqa: N802
        self,
        hint: QStyle.StyleHint,
        option: QStyleOption | None = None,
        widget: QWidget | None = None,
        data: QStyleHintReturn | None = None,
    ) -> int:
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return 0
        return super().styleHint(hint, option, widget, data)


def current() -> Theme:
    return _current


def apply(theme: Theme) -> None:
    """Makes `theme` current: the stylesheet, the palette, the native appearance, bound icons.
    The theme the application already shows changes nothing, so no widget is restyled."""
    global _current
    app = QApplication.instance()
    if isinstance(app, QApplication) and _shown.get(app) == theme:
        return
    _current = theme
    if isinstance(app, QApplication):
        if app not in _shown:  # a stylesheet wraps the style, so app.style() is never a Style
            app.setStyle(Style())
        _shown[app] = theme
        app.setPalette(palette(theme))
        app.setStyleSheet(qss(theme))
        QGuiApplication.styleHints().setColorScheme(
            Qt.ColorScheme.Dark if theme.dark else Qt.ColorScheme.Light  # native dialogs, title bar
        )
    for target, (name, outlined) in list(_bound.items()):
        if isValid(target):  # a deleted widget's wrapper lingers until Python collects it
            target.setIcon(icon(name, outlined=outlined))
    for callback in list(_listeners):
        callback(theme)


def on_change(callback: Callable[[Theme], None]) -> None:
    _listeners.append(callback)


def icon(name: str, *, accent: bool = False, outlined: bool = False) -> QIcon:
    """A qtawesome icon in the theme's colours. Checked, it takes the on-accent colour of a
    filled button, or the accent of an `outlined` one."""
    import qtawesome as qta

    theme = _current
    base = theme.accent if accent else theme.muted
    foreground = theme.accent if outlined else theme.on_accent
    got: QIcon = qta.icon(
        name,
        color=base,
        color_active=theme.text,
        color_disabled=theme.line,
        color_on=foreground,
        color_on_active=foreground,
    )
    return got


def status_icon(ok: bool) -> QIcon:
    """A found place's tick in the accent, a missing one's mark in the warning colour."""
    import qtawesome as qta

    theme = _current
    got: QIcon = qta.icon(
        "ph.check-circle-fill" if ok else "ph.warning-circle-fill",
        color=theme.accent if ok else theme.warning,
    )
    return got


def bind(target: QAbstractButton | QAction, name: str, *, outlined: bool = False) -> None:
    """Gives `target` the icon `name` now and again after every theme change."""
    _bound[target] = (name, outlined)
    target.setIcon(icon(name, outlined=outlined))


def color(value: Color) -> QColor:
    red, green, blue, alpha = _current.ink[value] if isinstance(value, Ink) else value
    return QColor.fromRgbF(red, green, blue, alpha)


def text(muted: bool = False) -> QColor:
    """The theme's text colour, or its muted one."""
    return QColor(_current.muted if muted else _current.text)


def code(kind: str) -> QColor:
    """The colour of a line of code of `kind` (`CODE_KINDS`), or "label"; the text colour for
    any other."""
    return QColor(_current.code.get(kind, _current.text))


def mark(kind: str) -> QColor:
    """The fill of a mark of `kind` (`MARK_KINDS`), or the text on it for "ink"; the accent for
    any other."""
    return QColor(_current.marks.get(kind, _current.accent))


def edit(kind: str) -> QColor:
    """The colour of an edit of `kind` (`EDIT_KINDS`); the second accent for any other."""
    return QColor(_current.edits.get(kind, _current.second))


def mono() -> QFont:
    """The font of code."""
    font = QFont()
    font.setFamilies(list(MONO))
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def accent() -> QColor:
    """The theme's accent: what is on, picked or just happened."""
    return QColor(_current.accent)


def level(level_name: Level) -> QColor:
    return QColor(_level(_current, level_name))


def _level(theme: Theme, level_name: Level) -> str:
    return {"error": theme.danger, "warning": theme.warning}.get(level_name, theme.muted)


def palette(theme: Theme) -> QPalette:
    qpalette = QPalette()
    role = QPalette.ColorRole
    solid = QColor(theme.menu)
    for color_role, colour in (
        (role.Window, solid),
        (role.WindowText, QColor(theme.text)),
        (role.Base, solid),
        (role.AlternateBase, solid.darker(110) if theme.dark else solid.darker(103)),
        (role.Text, QColor(theme.text)),
        (role.Button, solid),
        (role.ButtonText, QColor(theme.text)),
        (role.Highlight, QColor(theme.accent)),
        (role.HighlightedText, QColor(theme.on_accent)),
        (role.ToolTipBase, solid),
        (role.ToolTipText, QColor(theme.text)),
        (role.PlaceholderText, QColor(theme.muted)),
        (role.Link, QColor(theme.accent)),
    ):
        qpalette.setColor(color_role, colour)
    qpalette.setColor(QPalette.ColorGroup.Disabled, role.Text, QColor(theme.muted))
    qpalette.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, QColor(theme.muted))
    qpalette.setColor(QPalette.ColorGroup.Disabled, role.WindowText, QColor(theme.muted))
    return qpalette


def qss(theme: Theme) -> str:
    first_stop, second_stop, third_stop = theme.stops
    mono = ", ".join([*(f'"{family}"' for family in MONO), "monospace"])
    levels = "\n".join(
        f'QLabel[level="{level_name}"], '
        f'QPushButton[kind="problems"][level="{level_name}"] {{ color: '
        f"{_level(theme, level_name)}; }}"
        for level_name in LEVELS
    )
    return f"""
* {{ color: {theme.text}; }}
QMainWindow {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
    stop:0 {first_stop}, stop:0.55 {second_stop}, stop:1 {third_stop}); }}
QMainWindow::separator {{ background: transparent; width: 8px; height: 8px; }}
QLabel[role="muted"], QLabel[role="hint"] {{ color: {theme.muted}; }}
QLabel[role="title"] {{ font-weight: 600; }}
QLabel[role="heading"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="next"] {{ color: {theme.accent}; font-weight: 600; }}
QLabel[role="dock"] {{ font-size: 13px; font-weight: 600; }}
QLabel[role="caps"] {{ color: {theme.muted}; font-size: 11px; font-weight: 600; }}
QLabel[role="chip"] {{ color: {theme.second}; }}
QLabel[role="mono"] {{ font-family: {mono}; }}
{levels}
[kind="card"] {{ background: {theme.card}; border: none; border-radius: 8px; }}
[kind="start"] {{ background: transparent; }}
QPushButton[kind="tile"] {{ padding: 0; }}
QPushButton[kind="tile"]:disabled QLabel {{ color: {theme.muted}; }}
QProgressBar {{ background: {theme.entry}; border: none; border-radius: 3px; }}
QProgressBar::chunk {{ background: {theme.accent}; border-radius: 3px; }}
[kind="body"], QScrollArea {{ background: transparent; border: none; }}
[kind="seg"] {{ background: {theme.entry}; border: 1px solid {theme.line}; border-radius: 7px; }}
[kind="seg"] QToolButton {{ border: none; border-radius: 5px; padding: 3px 10px;
    color: {theme.muted}; }}
[kind="seg"] QToolButton:checked {{ background: {theme.accent}; color: {theme.on_accent};
    font-weight: 600; }}
[kind="seg"] QToolButton:hover:!checked {{ color: {theme.text}; background: {theme.soft}; }}
QToolBar {{ background: transparent; border: none; spacing: 3px; padding: 0 8px 4px 8px; }}
QToolBar::separator {{ width: 1px; background: {theme.line}; margin: 7px 8px; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 4px 8px;
    color: {theme.muted}; }}
QToolButton:hover {{ background: {theme.soft}; color: {theme.text}; }}
QToolButton:checked {{ background: {theme.accent}; color: {theme.on_accent}; font-weight: 600; }}
QToolButton[kind="more"] {{ padding: 2px 0; }}
QToolButton[kind="more"]:checked {{ background: transparent; color: {theme.text};
    font-weight: normal; }}
QToolButton[kind="more"]:hover, QToolButton[kind="more"]:focus {{ background: transparent;
    color: {theme.accent}; }}
QToolButton[toggle="true"] {{ border: 1px solid {theme.line}; padding: 3px 9px; }}
QToolButton[toggle="true"]:checked {{ background: {theme.soft}; color: {theme.accent};
    border-color: {theme.accent}; font-weight: normal; }}
[kind="send"] {{ background: {theme.accent}; color: {theme.on_accent}; font-weight: 600;
    padding: 4px 12px; }}
[kind="send"]:hover {{ background: {theme.accent_hover}; }}
[kind="send"]:disabled {{ background: {theme.soft}; color: {theme.muted}; }}
[kind="send"][busy="true"] {{ background: {theme.soft}; color: {theme.text}; }}
QPushButton {{ background: {theme.entry}; border: 1px solid {theme.line}; border-radius: 6px;
    padding: 4px 10px; }}
QPushButton:hover {{ border-color: {theme.accent}; }}
QPushButton:pressed {{ background: {theme.soft}; }}
QPushButton:disabled {{ color: {theme.muted}; background: transparent; }}
QPushButton[role="primary"] {{ background: {theme.accent}; color: {theme.on_accent}; border: none;
    font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: {theme.accent_hover}; }}
QPushButton[role="primary"]:disabled {{ background: {theme.soft}; color: {theme.muted}; }}
QPushButton[role="danger"] {{ color: {theme.danger}; }}
QPushButton[role="danger"]:hover {{ border-color: {theme.danger}; }}
QAbstractSpinBox, QLineEdit, QComboBox, QPlainTextEdit {{ background: {theme.entry};
    border: 1px solid {theme.line}; border-radius: 6px; padding: 2px 6px;
    selection-background-color: {theme.accent}; selection-color: {theme.on_accent}; }}
QAbstractSpinBox:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border-color: {theme.accent}; }}
QAbstractSpinBox:disabled, QLineEdit:disabled, QComboBox:disabled {{ color: {theme.muted}; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0; border: none; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {theme.menu}; border: 1px solid {theme.line};
    selection-background-color: {theme.soft}; selection-color: {theme.text}; outline: none; }}
QSlider::groove:horizontal {{ height: 4px; background: {theme.line}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {theme.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {theme.accent}; width: 14px; height: 14px;
    margin: -5px 0; border-radius: 7px; }}
QCheckBox, QRadioButton {{ spacing: 7px; }}
QCheckBox::indicator, QAbstractItemView::indicator {{ width: 14px; height: 14px;
    border-radius: 4px; border: 1px solid {theme.line}; background: {theme.entry}; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{ background: {theme.accent};
    border-color: {theme.accent}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 7px;
    border: 1px solid {theme.line}; background: {theme.entry}; }}
QRadioButton::indicator:checked {{ background: {theme.accent}; border-color: {theme.accent}; }}
QAbstractItemView {{ background: transparent; border: none; outline: none;
    alternate-background-color: {theme.card}; selection-background-color: {theme.soft};
    selection-color: {theme.text}; }}
QAbstractItemView::item {{ padding: 3px 6px; border-radius: 4px; }}
QAbstractItemView::item:hover, QAbstractItemView::item:selected {{ background: {theme.soft};
    color: {theme.text}; }}
QHeaderView::section {{ background: transparent; color: {theme.muted}; border: none;
    border-bottom: 1px solid {theme.line}; padding: 4px 6px; font-weight: 600; }}
QTableView {{ gridline-color: transparent; }}
QTableView::item {{ border-radius: 0; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {theme.muted}; padding: 4px 7px; border: none;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {theme.text}; border-bottom: 2px solid {theme.accent}; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
QScrollBar::handle {{ background: {theme.line}; border-radius: 3px; min-height: 28px;
    min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QStatusBar {{ background: transparent; color: {theme.muted}; }}
QStatusBar QLabel {{ color: {theme.muted}; padding: 0 6px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel[kind="hint"] {{ color: {theme.text}; }}
QPushButton[kind="problems"] {{ background: transparent; border: none; padding: 1px 8px;
    font-weight: 600; }}
QPushButton[kind="problems"]:hover {{ background: {theme.soft}; }}
QMenuBar {{ background: transparent; }}
QMenuBar::item {{ background: transparent; padding: 4px 9px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {theme.soft}; }}
QMenu {{ background: {theme.menu}; border: 1px solid {theme.line}; padding: 6px; }}
QMenu::item {{ padding: 5px 22px 5px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {theme.soft}; }}
QMenu::item:disabled {{ color: {theme.muted}; }}
QMenu::separator {{ height: 1px; background: {theme.line}; margin: 5px 8px; }}
QToolTip {{ background: {theme.menu}; color: {theme.text}; border: 1px solid {theme.line};
    padding: 6px 8px; }}
QFrame[kind="move_preview"] {{ background: {theme.menu}; border: 1px solid {theme.line};
    border-radius: 8px; }}
"""
