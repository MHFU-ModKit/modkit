# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from pathlib import Path

import pytest
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.ui import theme
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QStyle, QWidget
from pytestqt.qtbot import QtBot

SRC = Path(theme.__file__).parents[1]
COLOUR = re.compile(r"#[0-9a-fA-F]{6}\b|QColor\(|fromRgbF?\(|rgba?\(")
RULE = re.compile(r"[^{}]+\{([^{}]*)\}")
DECLARATION = re.compile(r"[\w-]+\s*:\s*\S.*", re.DOTALL)


@pytest.mark.parametrize("family", theme.FAMILIES)
@pytest.mark.parametrize("dark", [True, False])
def test_every_theme_is_whole(family: str, dark: bool) -> None:
    current_theme = theme.theme(family, dark)
    assert set(current_theme.ink) == set(Ink)
    assert current_theme.accent in theme.qss(current_theme)


@pytest.mark.parametrize("family", theme.FAMILIES)
@pytest.mark.parametrize("dark", [True, False])
def test_every_rule_is_whole(family: str, dark: bool) -> None:
    stylesheet = theme.qss(theme.theme(family, dark))
    assert not RULE.sub("", stylesheet).strip()
    declarations = [part.strip() for body in RULE.findall(stylesheet) for part in body.split(";")]
    assert all(DECLARATION.fullmatch(part) for part in declarations if part)


def test_apply_reaches_bound_icons(qapp: object) -> None:
    action = QAction()
    theme.apply(theme.theme("Ember", True))
    theme.bind(action, "ph.cursor")
    before = action.icon().pixmap(16, 16).toImage()
    theme.apply(theme.theme("Moss", False))
    assert action.icon().pixmap(16, 16).toImage() != before


def test_colours_live_in_the_theme() -> None:
    qt = [
        path
        for path in SRC.rglob("*.py")
        if "PySide6" in path.read_text() and path.name != "theme.py"
    ]
    bad = [
        f"{path.relative_to(SRC)}:{match.group()}"
        for path in qt
        for match in COLOUR.finditer(path.read_text())
    ]
    assert not bad


def test_item_views_match_the_controls() -> None:
    current_theme = theme.theme("Moss", False)
    stylesheet = theme.qss(current_theme)
    assert (
        "QAbstractItemView::indicator" in stylesheet
        and "QCheckBox::indicator, QAbstractItemView" in stylesheet
    )
    assert (
        f"selection-background-color: {current_theme.soft};\n    selection-color: "
        f"{current_theme.text};" in stylesheet
    )


def test_no_mnemonic_underlines(qapp: QApplication) -> None:
    theme.apply(theme.theme("Moss", False))
    assert qapp.style().styleHint(QStyle.StyleHint.SH_UnderlineShortcut) == 0


class _StyleChanges(QObject):
    """Counts the style changes its parent widget receives."""

    def __init__(self, widget: QWidget) -> None:
        super().__init__(widget)
        self.count = 0
        widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.StyleChange:
            self.count += 1
        return False


def test_a_theme_shown_again_restyles_nothing(qapp: QApplication, qtbot: QtBot) -> None:
    theme.apply(theme.theme("Ember", True))
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.ensurePolished()
    changes = _StyleChanges(widget)
    theme.apply(theme.theme("Ember", True))
    assert changes.count == 0
    theme.apply(theme.theme("Moss", False))
    assert changes.count > 0


def test_the_style_is_installed_once(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    theme.apply(theme.theme("Ember", True))
    made: list[theme.Style] = []

    class Counted(theme.Style):
        def __init__(self) -> None:
            super().__init__()
            made.append(self)

    monkeypatch.setattr(theme, "Style", Counted)
    theme.apply(theme.theme("Moss", False))
    theme.apply(theme.theme("Ember", True))
    assert not made
