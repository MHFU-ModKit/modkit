# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable, Hashable
from pathlib import Path
from typing import Any

import pytest
from mhfu.findings import Finding
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import FakeDocument
from mhfu_studio.shell.workspace import Dock, Step
from mhfu_studio.ui import about, chrome, dialogs, kit, theme
from mhfu_studio.ui.testing import FakeWorkspace, elsewhere, gl_or_skip, qt_gl_or_skip
from mhfu_studio.ui.window import HOME, STATE_VERSION, DockTitle, Window
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence, QOpenGLContext
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QTabBar,
    QWidget,
)
from shiboken6 import getCppPointer

Make = Callable[..., Window]
LEFT, RIGHT = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
BOTTOM = Qt.DockWidgetArea.BottomDockWidgetArea


def dock(window: Window, name: str) -> QDockWidget:
    dock_widget = window.findChild(QDockWidget, name)
    assert dock_widget is not None, name
    return dock_widget


def switch(window: Window, name: str) -> None:
    window.studio.switch(name)
    window.sync()


def test_every_widget_has_a_qt_owner(make_window: Make) -> None:
    """A widget only Python holds dies when the collector runs, even while Qt walks every widget
    (a segfault)."""
    before = {getCppPointer(widget)[0] for widget in QApplication.topLevelWidgets()}
    window = make_window()
    window.studio.show_start(True)
    window.sync()
    window.studio.show_start(False)
    window.sync()
    loose = [
        type(widget).__name__
        for widget in QApplication.topLevelWidgets()
        if widget.parent() is None
        and widget is not window
        and getCppPointer(widget)[0] not in before
    ]
    assert loose == []


def test_layout_per_workspace(make_window: Make) -> None:
    window = make_window()
    items, notes = dock(window, "map/Items"), dock(window, "map/Notes")
    assert items.isVisible() and window.dockWidgetArea(items) == LEFT
    window.addDockWidget(RIGHT, items)
    notes.close()
    switch(window, "monster")
    assert not items.isVisible() and dock(window, "monster/Notes").isVisible()
    assert window.dockWidgetArea(dock(window, "monster/Items")) == LEFT
    switch(window, "map")
    assert items.isVisible() and window.dockWidgetArea(items) == RIGHT and not notes.isVisible()
    assert (
        not dock(window, "monster/Items").isVisible() and not dock(window, "Findings").isVisible()
    )


def test_layout_persists(make_window: Make) -> None:
    window = make_window()
    window.addDockWidget(RIGHT, dock(window, "map/Items"))
    window.close()
    again = make_window()
    assert again.dockWidgetArea(dock(again, "map/Items")) == RIGHT


class Tabbed(FakeWorkspace):
    """Two docks a side, so every side is a tab group."""

    def docks(self) -> tuple[Dock, ...]:
        own = tuple(super().docks())
        more = (
            Dock(f"{dock_widget.label} 2", dock_widget.area, lambda _: kit.Panel(), dock_widget.tip)
            for dock_widget in own
        )
        return (*own, *more)


def stray_tabs(window: Window) -> list[list[str]]:
    """The tabs of every shown tab bar over the title bar, the toolbar or the view."""
    others = [window.menuWidget(), window.tools, window.centralWidget()]
    bars = window.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly)
    return [
        [bar.tabText(index) for index in range(bar.count())]
        for bar in bars
        if bar.isVisible()
        and any(
            other.isVisible() and bar.geometry().intersects(other.geometry()) for other in others
        )
    ]


def test_arranged_once(make_window: Make, qtbot: Any, monkeypatch: Any) -> None:
    arranged: list[str] = []
    arrange = Window._arrange
    monkeypatch.setattr(
        Window, "_arrange", lambda window, name: arranged.append(name) or arrange(window, name)
    )
    window = make_window(Tabbed("map"), Tabbed("monster"))
    switch(window, "monster")
    switch(window, "map")
    assert arranged == ["map", "monster"]
    window.close()
    again = make_window(Tabbed("map"), Tabbed("monster"))
    switch(again, "monster")
    switch(again, "map")
    assert arranged == ["map", "monster"] and dock(again, "map/Items 2").isVisible()
    again.reset_layout()
    qtbot.wait(20)  # Qt deletes the tab bars a layout let go of on the loop's next turn
    assert arranged[-1] == "map" and stray_tabs(again) == []


class Closed(FakeWorkspace):
    """Items and Notes open; Extra closed on the right; Strip alone at the bottom, More closed."""

    def docks(self) -> tuple[Dock, ...]:
        def blank(studio: Studio) -> kit.Panel:
            return kit.Panel()

        return (
            *super().docks(),
            Dock("Extra", "right", blank, "A closed panel", shown=False),
            Dock("Strip", "bottom", blank, "A panel never tabbed", alone=True, size=90),
            Dock("More", "bottom", blank, "Another closed panel", shown=False),
        )


def test_closed_docks_open_in_place(make_window: Make, qtbot: Any) -> None:
    window = make_window(Closed("map"), Closed("monster"))
    extra, more, strip = (
        dock(window, "map/Extra"),
        dock(window, "map/More"),
        dock(window, "map/Strip"),
    )
    assert strip.isVisible() and not extra.isVisible() and not more.isVisible()
    assert extra.toggleViewAction() in window.panels_menu.actions()
    extra.toggleViewAction().trigger()
    more.toggleViewAction().trigger()
    dock(window, "Findings").toggleViewAction().trigger()
    qtbot.wait(20)
    assert window.dockWidgetArea(extra) == RIGHT and window.tabifiedDockWidgets(extra) == [
        dock(window, "map/Notes")
    ]
    assert not extra.visibleRegion().isEmpty()
    assert window.dockWidgetArea(more) == BOTTOM and window.tabifiedDockWidgets(strip) == []
    assert dock(window, "Findings") in window.tabifiedDockWidgets(more)
    assert more.geometry().bottom() < strip.geometry().top() and abs(strip.height() - 90) < 12


class Tall(Closed):
    """Closed's docks, More taller than the window."""

    def docks(self) -> tuple[Dock, ...]:
        def tall(studio: Studio) -> QWidget:
            panel = QWidget()
            panel.setMinimumHeight(2000)
            return panel

        own = super().docks()
        return (*own[:-1], Dock("More", "bottom", tall, "A tall closed panel", shown=False))


def test_closed_docks_do_not_grow_the_window(make_window: Make) -> None:
    window = make_window(Closed("map"), Tall("monster"))
    height = window.height()
    switch(window, "monster")
    assert window.height() == height and not dock(window, "monster/More").isVisible()


def test_take_focus_opens_a_closed_dock(make_window: Make, qtbot: Any) -> None:
    window = make_window(Closed("map"), Closed("monster"))
    more, strip = dock(window, "map/More"), dock(window, "map/Strip")
    window.studio.active.focus = "More"
    window.studio.changed()
    window.sync()
    qtbot.wait(20)
    assert more.isVisible() and more.height() > 2 * strip.height()


def test_old_layouts_are_dropped(make_window: Make) -> None:
    window = make_window()
    window.addDockWidget(RIGHT, dock(window, "map/Items"))
    old = window.saveState(STATE_VERSION - 1)
    window.close()
    window.settings.setValue("layout/map", old)
    again = make_window()
    assert again.dockWidgetArea(dock(again, "map/Items")) == LEFT


def test_layout_restores_unmaximized(make_window: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """A layout restored into a hidden, maximized window looped forever on macOS."""
    window = make_window()
    window.showMaximized()
    window.close()
    states: list[Qt.WindowState] = []
    restore = QMainWindow.restoreState

    def spy(self: QMainWindow, state: Any, version: int = 0) -> bool:
        states.append(self.windowState())
        return restore(self, state, version)

    monkeypatch.setattr(QMainWindow, "restoreState", spy)
    again = make_window(show=False)
    assert states and not any(
        window_state & Qt.WindowState.WindowMaximized for window_state in states
    )
    assert again.windowState() & Qt.WindowState.WindowMaximized


def test_restore_places_new_docks(make_window: Make) -> None:
    make_window().close()
    window = make_window(Tabbed("map"), Tabbed("monster"))
    assert window.dockWidgetArea(dock(window, "map/Notes 2")) == RIGHT


def test_reset_layout(make_window: Make) -> None:
    window = make_window()
    items, notes = dock(window, "map/Items"), dock(window, "map/Notes")
    window.addDockWidget(RIGHT, items)
    notes.close()
    dock(window, "Findings").show()
    window.reset_action.trigger()
    assert window.dockWidgetArea(items) == LEFT and window.dockWidgetArea(notes) == RIGHT
    assert notes.isVisible() and not dock(window, "Findings").isVisible()


class Canvas(kit.Panel):
    def __init__(self) -> None:
        super().__init__()
        self.syncs = 0

    def sync(self) -> None:
        self.syncs += 1


class Centred(FakeWorkspace):
    """Items and Notes open, Extra closed on the right, and a Canvas tab in the centre."""

    def docks(self) -> tuple[Dock, ...]:
        return (
            *super().docks(),
            Dock("Extra", "right", lambda _: kit.Panel(), "A closed panel", shown=False),
            Dock("Canvas", "centre", lambda _: Canvas(), "A tab of the centre"),
        )

    about = ""

    def next_steps(self) -> tuple[Step, ...]:
        return (Step("Do it"),)

    def steps_on(self, tab: str) -> bool:
        return tab == self.about

    def reveal(self, target: Hashable, focus: str = "") -> None:
        super().reveal(target, focus)
        self.focus = "Canvas"


def centred(make_window: Make) -> Window:
    return make_window(Centred("map"), Centred("monster"))


def open_docks(window: Window) -> dict[str, Any]:
    """The geometry of every open dock, by name."""
    return {
        dock_widget.objectName(): dock_widget.geometry()
        for dock_widget in window.findChildren(QDockWidget)
        if dock_widget.isVisible()
    }


def canvas(window: Window) -> Canvas:
    canvas_widget = window.findChild(Canvas)
    assert canvas_widget is not None
    return canvas_widget


def test_no_tab_bar_without_a_centre_dock(make_window: Make) -> None:
    window = make_window()
    assert not window.tabs.isVisible() and window.tabs.count() == 1 and window.centre.count() == 1
    assert window.centre.currentWidget().isAncestorOf(window.stage)


def test_centre_tabs_have_tips_and_the_steps_where_they_apply(make_window: Make) -> None:
    window = centred(make_window)
    assert window.tabs.isVisible() and [
        window.tabs.tabText(index) for index in range(window.tabs.count())
    ] == [
        HOME,
        "Canvas",
    ]
    assert all(window.tabs.tabToolTip(index) for index in range(window.tabs.count()))
    assert kit.audit(window) == [] and window.steps.isVisible()
    window.show_tab("Canvas")
    assert canvas(window).isVisible() and not window.stage.isVisible()
    assert not window.steps.isVisible()
    workspace = window.studio.active
    assert isinstance(workspace, Centred)
    workspace.about = "Canvas"
    window.show_tab(HOME)
    window.show_tab("Canvas")
    assert window.steps.isVisible()


def test_a_centre_tab_has_no_docks_and_the_view_comes_back_exactly(make_window: Make) -> None:
    window = centred(make_window)
    before = open_docks(window)
    assert set(before) == {"map/Items", "map/Notes"}
    window.tabs.setCurrentIndex(1)
    assert open_docks(window) == {} and window.centre.currentWidget() is canvas(window)
    window.tabs.setCurrentIndex(0)
    assert open_docks(window) == before and window.centre.currentWidget().isAncestorOf(window.stage)


def test_a_dock_opened_on_a_centre_tab_stays_with_it(make_window: Make) -> None:
    window = centred(make_window)
    extra = dock(window, "map/Extra")
    window.show_tab("Canvas")
    extra.toggleViewAction().trigger()
    assert set(open_docks(window)) == {"map/Extra"}
    window.show_tab(HOME)
    assert not extra.isVisible() and dock(window, "map/Items").isVisible()
    window.show_tab("Canvas")
    assert set(open_docks(window)) == {"map/Extra"}


def test_each_tabs_layout_survives_a_rebuild(make_window: Make) -> None:
    window = centred(make_window)
    window.addDockWidget(RIGHT, dock(window, "map/Items"))
    window.show_tab("Canvas")
    dock(window, "map/Extra").toggleViewAction().trigger()
    window.close()
    again = centred(make_window)
    assert again.dockWidgetArea(dock(again, "map/Items")) == RIGHT
    again.show_tab("Canvas")
    assert set(open_docks(again)) == {"map/Extra"}
    again.show_tab(HOME)
    assert set(open_docks(again)) == {"map/Items", "map/Notes"}


def test_focus_a_finding_and_the_menu_switch_the_tab(make_window: Make) -> None:
    window = centred(make_window)
    workspace = window.studio.active
    workspace.focus = "Canvas"
    window.studio.changed()
    window.sync()
    assert window.centre.currentWidget() is canvas(window) and window.tabs.currentIndex() == 1
    window.show_tab(HOME)
    workspace.doc = FakeDocument()
    workspace.doc.found = [Finding("error", "x", "bad", target=3)]
    window.studio.findings.stale()
    window.findings_dock.show()
    window.sync()
    window.findings.list.itemClicked.emit(window.findings.list.item(0))
    window.sync()
    assert workspace.log[-1] == ("reveal", 3) and window.tabs.currentIndex() == 1
    [opener] = [action for action in window.panels_menu.actions() if action.text() == "Canvas"]
    assert opener.isChecked() and opener.toolTip()
    opener.trigger()
    assert window.tabs.currentIndex() == 0 and not opener.isChecked()
    opener.trigger()
    assert window.tabs.currentIndex() == 1 and opener.isChecked()


def test_reset_layout_resets_every_tab(make_window: Make) -> None:
    window = centred(make_window)
    items = dock(window, "map/Items")
    window.addDockWidget(RIGHT, items)
    window.show_tab("Canvas")
    dock(window, "map/Extra").toggleViewAction().trigger()
    window.reset_layout()
    assert open_docks(window) == {}
    window.show_tab(HOME)
    assert window.dockWidgetArea(items) == LEFT
    window.show_tab("Canvas")
    assert open_docks(window) == {}


def test_the_tools_belong_to_the_3d_view(make_window: Make) -> None:
    window = centred(make_window)
    assert window.tools.isVisible()
    window.show_tab("Canvas")
    assert not window.tools.isVisible()
    window.sync()
    assert not window.tools.isVisible()
    window.show_tab(HOME)
    assert window.tools.isVisible()


def test_findings_stays_open_across_tabs(make_window: Make) -> None:
    window = centred(make_window)
    workspace = window.studio.active
    workspace.doc = FakeDocument()
    workspace.doc.found = [Finding("error", "x", "bad", target=3)]
    window.studio.findings.stale()
    findings = window.findings_dock
    assert not findings.isVisible()
    window.show_tab("Canvas")
    assert not findings.isVisible()  # closed stays closed
    window.show_tab(HOME)
    findings.show()
    before = open_docks(window)
    window.sync()
    window.findings.list.itemClicked.emit(window.findings.list.item(0))  # lands on Canvas
    window.sync()
    assert window.tabs.currentIndex() == 1 and findings.isVisible()
    assert set(open_docks(window)) == {"Findings"}
    findings.close()
    window.show_tab(HOME)
    assert not findings.isVisible()
    findings.show()
    window.show_tab("Canvas")
    window.show_tab(HOME)
    assert findings.isVisible() and set(open_docks(window)) == set(before)


def test_a_workspace_switch_keeps_each_tabs_layout(make_window: Make) -> None:
    window = centred(make_window)
    window.show_tab("Canvas")
    dock(window, "map/Extra").toggleViewAction().trigger()
    switch(window, "monster")
    assert window.tabs.currentIndex() == 0 and window.centre.currentWidget().isAncestorOf(
        window.stage
    )
    switch(window, "map")
    assert window.tabs.currentIndex() == 0 and set(open_docks(window)) == {"map/Items", "map/Notes"}
    [opener] = [action for action in window.panels_menu.actions() if action.text() == "Canvas"]
    assert not opener.isChecked()
    window.show_tab("Canvas")
    assert set(open_docks(window)) == {"map/Extra"}


def test_a_centre_panel_syncs_while_its_tab_shows(make_window: Make) -> None:
    window = centred(make_window)
    canvas_widget = canvas(window)
    window.sync()
    assert canvas_widget.syncs == 0
    window.show_tab("Canvas")
    sync_count = canvas_widget.syncs
    assert sync_count >= 1
    window.studio.changed()
    window.sync()
    assert canvas_widget.syncs > sync_count
    window.show_tab(HOME)
    sync_count = canvas_widget.syncs
    window.sync()
    assert canvas_widget.syncs == sync_count


def test_the_start_page_takes_the_view_back(make_window: Make) -> None:
    window = centred(make_window)
    window.show_tab("Canvas")
    window.studio.show_start(True)
    window.sync()
    assert window.tabs.currentIndex() == 0 and not window.tabs.isVisible()
    window.studio.show_start(False)
    window.sync()
    assert window.tabs.isVisible()


def test_tabbed_docks_show_only_their_tab(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    items, notes = dock(window, "map/Items"), dock(window, "map/Notes")
    titled = [
        dock_widget
        for dock_widget in (items, notes)
        if isinstance(dock_widget.titleBarWidget(), DockTitle)
    ]
    assert titled == [items, notes]
    window.tabifyDockWidget(items, notes)
    window.sync()
    assert not isinstance(items.titleBarWidget(), DockTitle)
    assert not isinstance(notes.titleBarWidget(), DockTitle)
    notes.close()
    qtbot.waitUntil(lambda: isinstance(items.titleBarWidget(), DockTitle))
    notes.show()
    qtbot.waitUntil(lambda: not isinstance(items.titleBarWidget(), DockTitle))
    items.setFloating(True)
    qtbot.waitUntil(lambda: isinstance(items.titleBarWidget(), DockTitle))


def tab_menu(window: Window, dock_widget: QDockWidget) -> QMenu:
    """The menu a right-click on `dock_widget`'s tab opens."""
    window.sync()
    dock_pointer = getCppPointer(dock_widget)[0]
    for bar in window.findChildren(QTabBar):
        for index in range(bar.count()):
            if bar.tabData(index) == dock_pointer:
                bar.customContextMenuRequested.emit(bar.tabRect(index).center())
                menu = QApplication.activePopupWidget()
                assert isinstance(menu, QMenu)
                return menu
    raise AssertionError(f"{dock_widget.objectName()} has no tab")


def test_tab_menu(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    items, notes = dock(window, "map/Items"), dock(window, "map/Notes")
    window.tabifyDockWidget(items, notes)
    menu = tab_menu(window, notes)
    menu.actions()[0].trigger()
    menu.close()
    assert notes.isHidden() and not notes.toggleViewAction().isChecked()
    assert notes.toggleViewAction() in window.panels_menu.actions()
    notes.show()
    window.addDockWidget(RIGHT, items)
    window.addDockWidget(RIGHT, notes)
    window.tabifyDockWidget(notes, items)
    menu = tab_menu(window, items)
    menu.actions()[0].trigger()
    menu.close()
    assert items.isHidden() and notes.isVisible()
    items.show()
    switch(window, "monster")
    switch(window, "map")  # a saved layout comes back: new tab bars
    assert window.tabifiedDockWidgets(notes) == [items]
    menu = tab_menu(window, notes)
    menu.actions()[1].trigger()
    menu.close()
    qtbot.waitUntil(lambda: isinstance(notes.titleBarWidget(), DockTitle))
    assert notes.isFloating() and kit.audit(window) == []
    qtbot.mouseDClick(notes.titleBarWidget(), Qt.MouseButton.LeftButton)
    assert not notes.isFloating()


def test_default_shares(make_window: Make) -> None:
    window = make_window()
    window.resize(1200, 800)
    window.reset_layout()
    dock(window, "Findings").toggleViewAction().trigger()
    QApplication.processEvents()
    side, bottom = dock(window, "map/Items").width(), dock(window, "Findings").height()
    assert 0.18 < side / window.width() < 0.26 and 0.28 < bottom / window.height() < 0.36


def test_theme_menu(make_window: Make) -> None:
    window = make_window()
    pick = {action.data(): action for action in [*window.family_actions, *window.mode_actions]}
    pick["Moss"].trigger()
    pick["light"].trigger()
    assert (theme.current().family, theme.current().dark) == ("Moss", False)
    assert (
        window.settings.value("theme/family") == "Moss"
        and window.settings.value("theme/mode") == "light"
    )
    pick["Ember"].trigger()
    pick["dark"].trigger()
    assert theme.current().name == "Ember dark"
    window.settings.setValue("theme/family", "Moss")
    again = make_window(show=False)
    assert theme.current().name == "Moss dark"
    assert [
        action.data() for action in again.family_actions + again.mode_actions if action.isChecked()
    ] == [
        "Moss",
        "dark",
    ]


def test_tool_shortcuts(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    window.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is window)
    workspace = window.studio.active
    window.view.setFocus()
    qtbot.keyClick(window.view, Qt.Key.Key_W)
    qtbot.keyClick(window.view, Qt.Key.Key_S)
    assert (workspace.tool, workspace.snap) == ("move", True)
    window.sync()
    assert [action.text() for _, _, action in window._tool_actions if action.isChecked()] == [
        "Move",
        "Snap",
    ]
    notes = workspace.built["Notes"]
    for field in (notes.field, notes.number):
        field.setFocus()
        qtbot.keyClick(field, Qt.Key.Key_Q)
        qtbot.keyClick(field, Qt.Key.Key_S)
    assert (workspace.tool, workspace.snap, notes.field.text()) == ("move", True, "qs")


def test_toolbar_follows_workspace(make_window: Make) -> None:
    window = make_window()
    move = next(action for _, tool, action in window._tool_actions if tool == "move")
    move.trigger()
    assert window.studio.active.tool == "move"
    switch(window, "monster")
    assert [action.isChecked() for _, tool, action in window._tool_actions if tool == "select"] == [
        True
    ]


def test_undo_menu(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    workspace = window.studio.active
    qtbot.mouseClick(workspace.built["Items"].add, Qt.MouseButton.LeftButton)
    window.sync()
    assert workspace.doc.history.value == ["item0"] and window.undo_action.isEnabled()
    assert window.bar.chip.text() and workspace.built["Items"].list.count() == 1
    window.undo_action.trigger()
    window.sync()
    assert workspace.doc.history.value == [] and not window.undo_action.isEnabled()
    assert window.redo_action.isEnabled()


def test_close_asks(make_window: Make, asked: list[Any], monkeypatch: Any, tmp_path: Path) -> None:
    window = make_window()
    window.studio.active.add_item()
    monkeypatch.setattr(
        dialogs, "confirm_unsaved", lambda parent, names: asked.append(names) or "cancel"
    )
    assert not window.close() and window.isVisible()
    assert asked == [["untitled map"]]
    monkeypatch.setattr(dialogs, "confirm_unsaved", lambda parent, names: "save")
    monkeypatch.setattr(dialogs, "ask_save_as", lambda parent, workspace: tmp_path / "a.toml")
    assert window.close() and not window.isVisible()
    assert window.studio.workspace("map").doc.saved_to == [tmp_path / "a.toml"]


def test_open_asks(make_window: Make, asked: list[Any], monkeypatch: Any, tmp_path: Path) -> None:
    window = make_window()
    window.studio.active.add_item()
    monkeypatch.setattr(dialogs, "ask_open", lambda *args: tmp_path / "b.toml")
    monkeypatch.setattr(
        dialogs, "confirm_unsaved", lambda parent, names: asked.append(names) or "cancel"
    )
    (tmp_path / "b.toml").write_text("x")
    window.open_action.trigger()
    assert asked == [["untitled map"]] and window.studio.active.doc.path is None
    monkeypatch.setattr(
        dialogs, "confirm_unsaved", lambda parent, names: "discard"
    )  # teardown closes


def test_revert_menu(make_window: Make, asked: list[Any], tmp_path: Path) -> None:
    window = make_window()
    (tmp_path / "a.toml").write_text("x y")
    assert window.studio.open(tmp_path / "a.toml")
    workspace = window.studio.active
    window.sync()
    assert not window.revert_action.isEnabled()
    workspace.add_item()
    window.sync()
    assert window.revert_action.isEnabled()
    window.revert_action.trigger()
    window.sync()
    assert asked == ["a.toml"] and workspace.doc.history.value == ["x", "y"]
    assert (
        not window.revert_action.isEnabled() and window.message.text() == "back to the saved a.toml"
    )


def test_revert_question(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    box = dialogs.revert_box(parent, "a.toml")
    roles = {box.buttonRole(button): button.text() for button in box.buttons()}
    cancel = box.button(QMessageBox.StandardButton.Cancel)
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    assert roles[QMessageBox.ButtonRole.DestructiveRole] == "Revert" and "a.toml" in box.text()


def test_refusals_reach_the_status_bar(make_window: Make) -> None:
    window = make_window()
    workspace = window.studio.active
    window.studio.act("move", lambda: setattr(workspace, "message", "move refused: no room"))()
    window.sync()
    assert window.message.text() == "move refused: no room"


def test_status_line(make_window: Make, monkeypatch: Any) -> None:
    window = make_window()
    workspace = window.studio.active
    assert window.hint.text() == "select: Delete removes"
    monkeypatch.setattr(workspace, "send_blocker", lambda: None)
    workspace.set_tool("tool", "move")
    window.sync()
    send = about.native(QKeySequence("Ctrl+Return"))
    assert window.hint.text() == f"move: Delete removes \u00b7 {send} send to game"


def test_problems(make_window: Make) -> None:
    window = make_window()
    workspace = window.studio.active
    workspace.doc = FakeDocument()
    window.sync()
    assert window.problems.isHidden()
    workspace.doc.found = [Finding("warning", "w", "odd"), Finding("info", "i", "fyi")]
    window.studio.findings.stale()
    window.sync()
    assert window.problems.text() == "1 problem" and window.problems.property("level") == "warning"
    workspace.doc.found.append(Finding("error", "e", "bad"))
    window.studio.findings.stale()
    window._recheck()
    assert window.problems.text() == "2 problems" and window.problems.property("level") == "error"
    window.problems.click()
    assert window.findings_dock.isVisible() and window.findings.list.count() == 3


def test_help(make_window: Make) -> None:
    window = make_window()
    keys = {
        (where, key): does
        for where, key, does in about.rows(window.studio, window.bar.menus.actions())
    }
    assert keys["File menu", about.native(QKeySequence.StandardKey.Save)] == "Save"
    assert keys["Map toolbar", "W"] == "Tool: Move" and ("Monster toolbar", "W") in keys
    assert keys["Map view", "Del"] == "Removes the picked item"
    assert ("The view", "Wheel") in keys
    table = window.show_shortcuts().findChild(kit.Table)
    assert table is not None and table.rowCount() == len(keys)
    box = window.show_about()
    assert "0 items" in [label.text() for label in box.findChildren(QLabel)]
    for dialog in (box, table.window()):
        assert kit.audit(dialog) == []
        dialog.close()


def test_camera_readout(make_window: Make) -> None:
    window = make_window()
    assert not window.view.show_camera and not window.camera_action.isChecked()
    window.camera_action.trigger()
    assert window.view.show_camera
    window.close()
    assert make_window().view.show_camera


def test_take_focus(make_window: Make) -> None:
    window = make_window()
    workspace = window.studio.active
    items = dock(window, "map/Items")
    items.close()
    workspace.focus = "Items"
    window.studio.changed()
    window.sync()
    assert items.isVisible() and workspace.focus is None


def test_hidden_docks_skip_sync(make_window: Make) -> None:
    window = make_window()
    notes = dock(window, "map/Notes")
    panel = window.studio.active.built["Notes"]
    notes.close()
    sync_count = panel.syncs
    window.sync()
    assert panel.syncs == sync_count
    notes.show()
    assert panel.syncs == sync_count + 1


def test_findings(make_window: Make) -> None:
    window = make_window()
    window.set_theme(family="Ember", mode="dark")
    workspace = window.studio.active
    workspace.doc = FakeDocument()
    workspace.doc.found = [Finding("error", "x", "bad", target=3), Finding("info", "y", "fyi")]
    window.studio.findings.stale()
    window.findings_dock.show()
    window.sync()
    panel = window.findings
    assert panel.list.count() == 2 and panel.pills["error"].text() == "1 error"
    first = panel.list.item(0)
    assert first.text() == "bad" and first.toolTip().startswith("error: x")
    assert panel.pills["warning"].isHidden()
    window.set_theme(family="Moss", mode="light")
    assert panel.list.item(0).foreground().color() == theme.level("error")
    panel.list.itemClicked.emit(panel.list.item(0))
    assert workspace.log[-1] == ("reveal", 3)
    workspace.doc = None
    window.sync()
    assert panel.stack.currentWidget() is panel.empty


def test_title_bar_switches(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    qtbot.mouseClick(window.bar.switcher.buttons["monster"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window._shown == "monster")
    assert window.studio.active.name == "monster" and dock(window, "monster/Items").isVisible()
    assert [action.data() for action in window.workspace_actions if action.isChecked()] == [
        "monster"
    ]


def test_offscreen_draws_our_own_chrome(make_window: Make) -> None:
    window = make_window()
    assert not chrome.native() and not window.native and len(window.bar.buttons) == 3
    assert window.bar.menus.isVisible() and window.windowTitle().endswith("- MHFU Studio")


@pytest.mark.parametrize("native", [True, False])
def test_window_title(make_window: Make, qtlog: Any, native: bool) -> None:
    window = make_window(native=native)
    window.studio.active.add_item()
    window.sync()
    assert window.windowTitle() == ("" if native else "untitled map[*] - MHFU Studio")
    assert window.bar.doc.text() == "untitled map" and window.bar.chip.text()
    assert not [record for record in qtlog.records if "[*]" in record.message]


def menu_actions(actions: list[QAction]) -> list[QAction]:
    out = []
    for action in actions:
        if action.menu() is not None:
            out += menu_actions(action.menu().actions())
        elif not action.isSeparator():
            out.append(action)
    return out


def test_tips(make_window: Make, qtbot: Any) -> None:
    window = make_window()
    assert kit.audit(window) == []
    menus = menu_actions(window.bar.menus.actions())
    assert [action.text() for action in menus if action.toolTip() == action.text()] == []
    assert [action.text() for action in menus if action.statusTip()] == []
    labels = [
        label for title in window.findChildren(DockTitle) for label in title.findChildren(QLabel)
    ]
    assert labels and not [label for label in labels if label.toolTip()]
    host = QMainWindow()
    qtbot.addWidget(host)
    bar = chrome.TitleBar(host, Studio([FakeWorkspace()]), native=False)
    assert len(bar.buttons) == 3 and kit.audit(bar) == []


def test_draws(make_window: Make, qtbot: Any) -> None:
    gl_or_skip()
    window = make_window()
    workspace = window.studio.active
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)
    img = window.view.grabFramebuffer()
    assert window.studio.error is None and window.studio.errors == []
    colours = {img.pixel(x, y) for x in range(0, img.width(), 7) for y in range(0, img.height(), 7)}
    assert len(colours) > 20, "the viewport is flat: nothing was drawn"
    qtbot.waitUntil(lambda: bool(window.studio.renderer))


def test_view_follows_resize(make_window: Make, qtbot: Any) -> None:
    gl_or_skip()
    window = make_window()
    workspace, view = window.studio.active, window.view
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)

    def follows() -> bool:
        view.grabFramebuffer()
        return bool(
            workspace.viewport.target.size == (view.size() * view.devicePixelRatioF()).toTuple()
        )

    for size in ((700, 500), (1200, 800)):
        before = view.size()
        window.resize(*size)
        qtbot.waitUntil(lambda: view.size() != before)  # noqa: B023
        qtbot.waitUntil(follows)


def test_actions_run_in_the_view_context(make_window: Make, qtbot: Any) -> None:
    """Whatever context a click left current, an action's GL objects are the view's."""
    qt_gl_or_skip()
    window = make_window()
    workspace = window.studio.active
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)
    seen: list[Any] = []
    with elsewhere():
        window.studio.act("look", lambda: seen.append(QOpenGLContext.currentContext()))()
    assert seen == [window.view.context()]
    img = window.view.grabFramebuffer()  # a guard inside the paint leaves its context alone
    colours = {img.pixel(x, y) for x in range(0, img.width(), 7) for y in range(0, img.height(), 7)}
    assert len(colours) > 20 and window.studio.errors == []


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_viewport_follows_theme(make_window: Make, qtbot: Any, mode: str) -> None:
    gl_or_skip()
    window = make_window()
    window.set_theme(family="Moss", mode=mode)
    workspace = window.studio.active
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)
    window.view.grabFramebuffer()
    assert workspace.viewport.background == theme.current().view
