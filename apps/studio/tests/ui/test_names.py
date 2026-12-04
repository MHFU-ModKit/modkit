# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every control of the real window is named, explained and addressable, and the names are
stable: a rename shows as a diff of `golden/names.txt` (`STUDIO_GOLDEN_UPDATE=1` rewrites it)."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.fixtures import atlas, game
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.ui import dialogs, kit
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import QApplication, QDockWidget, QFileDialog, QMenu, QWidget
from ui_driver.qt.local import LocalDriver
from ui_driver.qt.tree import address

from ..monster.conftest import (
    intel75,
    loaded_workspace,
    make_pair,
    port_doc,
    species,
    synthetic_pac,
)

__all__ = [
    "atlas",
    "game",
    "intel75",
    "loaded_workspace",
    "make_pair",
    "port_doc",
    "species",
    "synthetic_pac",
]


@pytest.fixture(autouse=True)
def _no_game_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic documents only: what a game extraction adds is not what is named here."""
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monkeypatch.delenv("MHP3RD_DATA", raising=False)


GOLDEN = Path(__file__).parent / "golden" / "names.txt"
Make = Callable[..., Window]


def show_everything(window: Window) -> None:
    """Every workspace entered, every dock and centre tab shown, the window's dialogs up."""
    studio = window.studio
    for name in studio.names:
        studio.switch(name)
        window.sync()
        for dock in window.findChildren(QDockWidget):
            if dock.objectName().startswith(f"{name}/"):
                dock.show()
        for label in list(window._centres.get(name, {})):
            window.show_tab(label)
            window.sync()
        window.show_tab("3D view")
    window.show_shortcuts()
    window.show_about()
    window.show_log()
    window.sync()
    QCoreApplication.sendPostedEvents(None, 0)


def dialog_boxes(parent: QWidget) -> list[QWidget]:
    """One of every box `ui.dialogs` builds."""
    return [
        dialogs.file_box(parent, "choose_place", "t", mode=QFileDialog.FileMode.Directory),
        dialogs.text_box(parent, "note", "Note", "A note:", lines=True),
        dialogs.colour_box(parent, "flat_colour", "c", QColor(1, 2, 3)),
        dialogs.unsaved_box(parent, ["a"]),
        dialogs.revert_box(parent, "a"),
        dialogs.warn_box(parent, "t", "x"),
    ]


def top_levels(window: Window) -> list[QWidget]:
    """The window and its dialogs: the roots a path starts from."""
    tops = [window, *(child for child in window.findChildren(QWidget) if child.isWindow())]
    return [top for top in tops if top.objectName()]


def menus(window: Window) -> list[QMenu]:
    """The menu bar's menus and the two inside View."""
    shown = [action.menu() for action in window.bar.menus.actions() if action.menu() is not None]
    return [*shown, window.panels_menu, window.theme_menu]  # type: ignore[list-item]


def menu_actions(window: Window) -> list[tuple[QMenu, QAction]]:
    return [
        (menu, action)
        for menu in menus(window)
        for action in menu.actions()
        if not action.isSeparator() and action.menu() is None
    ]


def paths(window: Window) -> list[str]:
    """Every control's and menu entry's path, a repeated control's key folded to `role.*`."""
    out = {kit.path_of(widget) for top in top_levels(window) for widget in kit.controls(top)}
    for menu, action in menu_actions(window):
        out.add(f"{kit.path_of(menu)}/{action.objectName()}")
    return sorted({re.sub(r"\.[a-z0-9_]+$", ".*", path) for path in out})


def build(make_window: Make, game: Extracted, atlas: Atlas, loaded: MonsterWorkspace) -> Window:
    maps = MapWorkspace(game, atlas)
    maps.load_stage(139, row=0)
    return make_window(maps, loaded, native=False)


def test_every_control_is_named(
    make_window: Make, game: Extracted, atlas: Atlas, loaded_workspace: MonsterWorkspace
) -> None:
    before = {id(orphan) for orphan in kit.orphans()}  # other tests' leftovers are not ours
    window = build(make_window, game, atlas, loaded_workspace)
    show_everything(window)
    elsewhere = QWidget()  # the boxes' own parts are Qt's, so they are not under the window
    assert all(box.objectName() for box in dialog_boxes(elsewhere))
    gaps = [str(gap) for top in top_levels(window) for gap in kit.audit(top)]
    unnamed = [action.text() for _, action in menu_actions(window) if not action.objectName()]
    orphans = [orphan for orphan in kit.orphans() if id(orphan) not in before]
    assert gaps == [] and unnamed == [] and orphans == []
    assert not window.studio.errors


def test_an_empty_window_is_named_too(make_window: Make) -> None:
    window = make_window(MapWorkspace(), MonsterWorkspace(), native=False)
    show_everything(window)
    assert [str(gap) for top in top_levels(window) for gap in kit.audit(top)] == []


def test_names_match_the_golden(
    make_window: Make, game: Extracted, atlas: Atlas, loaded_workspace: MonsterWorkspace
) -> None:
    window = build(make_window, game, atlas, loaded_workspace)
    show_everything(window)
    got = "\n".join(paths(window)) + "\n"
    if os.environ.get("STUDIO_GOLDEN_UPDATE"):
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(got, encoding="utf-8")
    assert got == GOLDEN.read_text(encoding="utf-8")
    assert QApplication.instance() is not None


def test_the_driver_reaches_every_control_by_its_path(
    make_window: Make,
    game: Extracted,
    atlas: Atlas,
    loaded_workspace: MonsterWorkspace,
    tmp_path: Path,
) -> None:
    window = build(make_window, game, atlas, loaded_workspace)
    show_everything(window)
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path) as driver:
        walked = {address(node.obj): node.path for node in driver.backend.walk().nodes}
    controls = [widget for top in top_levels(window) for widget in kit.controls(top)]
    assert len(controls) > 300
    assert [
        kit.path_of(widget)
        for widget in controls
        if walked.get(address(widget), "") != kit.path_of(widget)
    ] == []
