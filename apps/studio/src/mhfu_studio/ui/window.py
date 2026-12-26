# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The main window: the viewport card, each workspace's docks in its own saved layout, the
toolbar, the menus, the title bar and the status bar.

Every change ends in `studio.changed()`; the window turns that into one `sync()` per
event-loop turn, which re-reads everything it shows. Nothing else updates a control.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from mhfu.findings import worst
from PySide6.QtCore import QByteArray, QPoint, QSettings, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import getCppPointer

from mhfu_studio.shell.studio import doc_name
from mhfu_studio.shell.text import plain
from mhfu_studio.shell.workspace import SAVE_KEY, SEND_KEY, Dock, Tool, ToolGroup, Workspace
from mhfu_studio.ui import about, chrome, dialogs, kit, steps, theme
from mhfu_studio.ui import settings as saved
from mhfu_studio.ui.findings import FindingsPanel
from mhfu_studio.ui.job import JobLog, ProcessRunner
from mhfu_studio.ui.start import StartPage
from mhfu_studio.ui.view import make_view

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio

#: bump when the docks change shape, so an old saved layout is not forced onto new docks
STATE_VERSION = 4
#: the centre's first tab, the 3D view; a workspace's `centre` docks are the others
HOME = "3D view"
HOME_TIP = "The 3D view, the next steps and the panels you left open around it"
FINDINGS = "Findings"
FINDINGS_TIP = "What the checks found in the document: errors, warnings and notes"
STOP_TIP = "Stops the running Send to game job; nothing runs now"
PROBLEMS_TIP = "Opens Findings: what the checks found wrong in the document, and where"
AREAS = {
    "left": Qt.DockWidgetArea.LeftDockWidgetArea,
    "right": Qt.DockWidgetArea.RightDockWidgetArea,
    "bottom": Qt.DockWidgetArea.BottomDockWidgetArea,
}
#: the share of the window each side's docks take in a fresh layout
SHARES = {"left": 0.22, "right": 0.22, "bottom": 0.32}
FAMILIES = {
    "Ember": "Warm: orange on dark brown, or burnt orange on cream",
    "Moss": "Cool: green on dark pine, or deep green on mint",
}
MODES: dict[theme.Mode, tuple[str, str]] = {
    "system": ("Match system", "Dark or light as the system is, following it when it changes"),
    "dark": ("Dark", "Always dark, whatever the system is set to"),
    "light": ("Light", "Always light, whatever the system is set to"),
}


@dataclass
class _Centre:
    """A `centre` dock: its spec, its panel in the centre's stack and its View > Panels entry."""

    spec: Dock
    panel: Any
    opener: QAction


class DockTitle(QWidget):
    """A dock's title: its name, which explains the dock, and a close button. Tabbed with
    others a dock shows only its tab, whose right-click menu hides it."""

    def __init__(self, dock: QDockWidget, tip: str) -> None:
        super().__init__()
        name = dock.windowTitle()
        self.setToolTip(tip)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 6, 2)
        lay.addWidget(kit.label(name, role="dock", wrap=False))
        lay.addStretch(1)
        self.hide_button = kit.icon_button(
            "ph.x",
            tip=f"Hides {name}; View > Panels > {name} brings it back",
            on=dock.close,
            name="hide",
        )
        self.hide_button.setIconSize(QSize(12, 12))
        lay.addWidget(self.hide_button)


class Window(QMainWindow):
    def __init__(
        self, studio: Studio, settings: QSettings | None = None, native: bool | None = None
    ) -> None:
        """`native`: macOS chrome or our own title bar; None is this platform's."""
        super().__init__()
        self.setObjectName("studio")
        self.studio = studio
        self.settings = settings if settings is not None else QSettings()
        saved.install(self.settings)
        studio.located()  # a place saved there may differ from what the workspaces found
        self._closed = False
        self._theming = False
        #: per dock: its title bar, and the blank one it wears while tabbed
        self._titles: dict[QDockWidget, tuple[DockTitle, QWidget]] = {}
        self._retitling = QTimer(self)
        self._retitling.setSingleShot(True)
        self._retitling.setInterval(0)
        self._retitling.timeout.connect(self._retitle)
        self.native = native = chrome.native() if native is None else native
        chrome.frame(self, native)
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.AllowNestedDocks
        )
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        # the stock menu lists every dock, other workspaces' too; the View menu is ours
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

        self.view = make_view(studio)
        kit.named(self.view, "view").setAccessibleName("3D view")
        studio.gl_current = self.view.current
        #: in the view's place while there is nothing to show (`Studio.on_start`)
        self.start_page = StartPage(studio)
        self.stage = QStackedWidget()
        self.stage.addWidget(self.view)
        self.stage.addWidget(self.start_page)
        self.steps = steps.Steps(studio)
        home = QWidget()  # the 3D view tab: the next steps over the stage
        home_lay = QVBoxLayout(home)
        home_lay.setContentsMargins(0, 0, 0, 0)
        home_lay.setSpacing(0)
        home_lay.addWidget(self.steps)
        home_lay.addWidget(self.stage)
        #: the centre's pages: the 3D view's, then a workspace's `centre` panels as built
        self.centre = QStackedWidget()
        self.centre.addWidget(home)
        self._home = home
        #: one tab for the 3D view and one per `centre` dock of the shown workspace
        self.tabs = QTabBar()
        self.tabs.setObjectName("tabs")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.hide()
        self.tabs.currentChanged.connect(self._tab_picked)
        card = QWidget()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(4, 0, 4, 2)
        lay.setSpacing(0)
        lay.addWidget(self.tabs)
        lay.addWidget(self.centre, 1)
        self.setCentralWidget(card)
        self.bar = chrome.TitleBar(self, studio, native)
        self.setMenuWidget(self.bar)

        self.tools = QToolBar("Tools")
        self.tools.setObjectName("tools")
        self.tools.setMovable(False)
        self.addToolBar(self.tools)
        #: one row of tools per workspace; a hidden row's keys do nothing
        self._tool_rows = QStackedWidget()
        self.tools.addWidget(self._tool_rows)
        #: per workspace: its row, and (group, tool, action) for each tool
        self._tool_sets: dict[str, tuple[QWidget, list[tuple[str, str, QAction]]]] = {}
        self._tool_actions: list[tuple[str, str, QAction]] = []

        self.findings = FindingsPanel(studio, ask_open=studio.act("open", self.ask_open))
        self.findings_dock = self._dock(FINDINGS, FINDINGS, self.findings, FINDINGS_TIP)
        self._docks: dict[str, list[QDockWidget]] = {}
        self._specs: dict[QDockWidget, Dock] = {
            self.findings_dock: Dock(FINDINGS, "bottom", lambda _: None, FINDINGS_TIP, shown=False)
        }
        self._panels: dict[QDockWidget, Any] = {self.findings_dock: self.findings}
        self._shown: str | None = None
        #: per workspace: its `centre` docks by label
        self._centres: dict[str, dict[str, _Centre]] = {}
        #: the shown workspace's shown tab
        self._tab = HOME
        #: per (workspace, tab): the dock layout the tab left, else the one it was saved with
        self._layouts: dict[tuple[str, str], QByteArray] = {}

        studio.runner = self.runner = ProcessRunner(studio, self)
        self._log: JobLog | None = None
        self._menus()
        self.bar.send.setDefaultAction(self.send_action)
        status = self.statusBar()
        status.setObjectName("status")
        status.setSizeGripEnabled(False)
        #: what is selected and the keys that act on it; clipped, not wrapped, when long
        self.hint = kit.label(wrap=False)
        kit.mark(self.hint, "hint")
        self.hint.setMinimumWidth(1)
        self.log_button = kit.icon_button(
            "ph.terminal-window",
            tip="Shows what Send to game printed, with Stop and Copy",
            on=self.show_log,
            name="show_log",
        )
        self.message = kit.label(wrap=False)
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.problems = kit.button("", tip=PROBLEMS_TIP, on=self.show_findings, name="problems")
        kit.mark(self.problems, "problems")
        self.problems.hide()
        status.addWidget(self.hint)
        status.addWidget(self.log_button)
        status.addWidget(self.message, 1)
        status.addPermanentWidget(self.problems)
        self._shortcuts: about.Shortcuts | None = None
        self._about: about.About | None = None

        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(0)
        self._pending.timeout.connect(self.sync)
        self._slow = QTimer(self)
        self._slow.setInterval(250)
        self._slow.timeout.connect(self._recheck)
        self._slow.timeout.connect(studio.guard("open", studio.poll))
        self._slow.start()

        family = str(self.settings.value("theme/family", "Ember"))
        mode = str(self.settings.value("theme/mode", "system"))
        self.family = family if family in theme.FAMILIES else "Ember"
        self.mode: theme.Mode = next(
            (known_mode for known_mode in theme.MODES if known_mode == mode), "system"
        )
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._scheme_changed)
        self._apply_theme()

        camera_shown = self.settings.value("view/camera", False, type=bool)
        self.camera_action.setChecked(bool(camera_shown))
        self.view.show_camera = bool(camera_shown)
        studio.ask_discard = lambda names: dialogs.confirm_unsaved(self, names)
        studio.ask_revert = lambda name: dialogs.confirm_revert(self, name)
        studio.ask_path = lambda workspace: dialogs.ask_save_as(self, workspace)
        geo = self.settings.value("geometry")
        if not (isinstance(geo, QByteArray) and self.restoreGeometry(geo)):
            self.resize(1500, 940)
        studio.listen(self._schedule)
        # the layout before the maximize: Qt retries one restored into a hidden, maximized
        # window on every resize, and on macOS each retry resizes again, forever
        maximized = self.windowState() & Qt.WindowState.WindowMaximized
        self.setWindowState(self.windowState() & ~maximized)
        self.sync()
        self.setWindowState(self.windowState() | maximized)

    # ---- docks ----------------------------------------------------------------------- #

    def _dock(self, name: str, label: str, widget: QWidget, tip: str) -> QDockWidget:
        dock = QDockWidget(label, self)
        dock.setObjectName(name)  # saveState keys on it
        dock.setAllowedAreas(AREAS["left"] | AREAS["right"] | AREAS["bottom"])
        dock.setWidget(widget)
        title = DockTitle(dock, tip)
        blank = QWidget(dock)
        blank.hide()
        self._titles[dock] = (title, blank)
        dock.setTitleBarWidget(title)
        opener = dock.toggleViewAction()
        opener.setObjectName(f"panel.{kit.slug(label)}")
        opener.setToolTip(tip)
        opener.triggered.connect(lambda checked: self._opened(dock, checked))
        dock.visibilityChanged.connect(partial(self._dock_shown, dock))
        dock.topLevelChanged.connect(self._retitle_soon)
        dock.dockLocationChanged.connect(self._retitle_soon)
        return dock

    def _dock_shown(self, dock: QDockWidget, visible: bool) -> None:
        self._retitle_soon()
        if visible:
            self._sync_panel(dock)

    def _retitle_soon(self, *_: object) -> None:
        """After the layout settles: a tab moved, a dock closed, floated or docked."""
        if not self._closed:
            self._retitling.start()

    def _retitle(self) -> None:
        """A dock alone in its area or floating wears its title bar; tabbed, only its tab."""
        for dock, (title, blank) in self._titles.items():
            tabbed = not dock.isFloating() and bool(self.tabifiedDockWidgets(dock))
            want = blank if tabbed else title
            if dock.titleBarWidget() is not want:
                dock.setTitleBarWidget(want)
        # the dock tab bars: Qt makes a new one for every tab group
        for bar in self.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if bar.contextMenuPolicy() != Qt.ContextMenuPolicy.CustomContextMenu:
                bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                bar.customContextMenuRequested.connect(partial(self._tab_menu, bar))

    def _tab_menu(self, bar: QTabBar, pos: QPoint) -> None:
        """A dock tab's right-click menu: its View menu entry, which hides it, and Float."""
        docks = {getCppPointer(dock)[0]: dock for dock in self._titles}
        dock = docks.get(bar.tabData(bar.tabAt(pos)))  # Qt keys a tab by its dock's address
        if dock is None:
            return
        name = dock.windowTitle()
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.setToolTipsVisible(True)
        menu.addAction(dock.toggleViewAction())
        action = menu.addAction(f"Float {name}")
        action.setToolTip(
            f"Takes {name} out into its own window; double-click its title to dock it"
        )
        action.triggered.connect(lambda: dock.setFloating(True))
        menu.popup(bar.mapToGlobal(pos))

    def _build(self, workspace: Workspace) -> list[QDockWidget]:
        out = []
        for spec in workspace.docks():
            widget = self._panel(spec)
            if spec.area == "centre":
                self._centres.setdefault(workspace.name, {})[spec.label] = self._centre(
                    workspace.name, spec, widget
                )
                continue
            dock = self._dock(f"{workspace.name}/{spec.label}", spec.label, widget, spec.tip)
            self._specs[dock] = spec
            self._panels[dock] = widget
            out.append(dock)
        return out

    def _centre(self, workspace: str, spec: Dock, widget: QWidget) -> _Centre:
        """A `centre` dock's panel into the centre's stack, with its View > Panels entry."""
        self.centre.addWidget(widget)
        widget.setObjectName(f"{workspace}/{spec.label}")
        opener = QAction(spec.label, self)
        opener.setObjectName(f"panel.{kit.slug(spec.label)}")
        opener.setCheckable(True)
        opener.setToolTip(spec.tip)
        opener.triggered.connect(lambda checked: self.show_tab(spec.label if checked else HOME))
        return _Centre(spec, widget, opener)

    def _panel(self, spec: Dock) -> Any:
        """`spec`'s widget, or a note saying why there is none."""
        built: list[Any] = []
        self.studio.guard(f"{spec.label} panel", lambda: built.append(spec.build(self.studio)))()
        if built:
            return built[0]
        panel = kit.Panel()
        panel.body.addWidget(kit.label(f"{spec.label} could not be built: {self.studio.message}"))
        return panel

    def _spec(self, dock: QDockWidget) -> Dock:
        return self._specs[dock]

    def _arrange(self, name: str) -> None:
        """The default layout: each side's docks tabbed together beside its `alone` ones, the
        first shown in front; a dock not `shown` stays closed, keeping its place."""
        sides: dict[str, list[QDockWidget]] = {}
        for dock in [*self._docks[name], self.findings_dock]:
            sides.setdefault(self._spec(dock).area, []).append(dock)
        for area, docks in sides.items():
            alone = [dock for dock in docks if self._spec(dock).alone]
            tabbed = [dock for dock in docks if dock not in alone]
            for dock in docks:
                dock.setFloating(False)
                self.removeDockWidget(dock)
            for dock in [*tabbed[:1], *alone]:
                self.addDockWidget(AREAS[area], dock)
                if tabbed and dock is not tabbed[0]:  # split before tabbing: a tab takes no split
                    self.splitDockWidget(tabbed[0], dock, Qt.Orientation.Vertical)
            for dock in tabbed[1:]:
                self.tabifyDockWidget(tabbed[0], dock)
            for dock in docks:  # every dock open at once can need more height than the window
                dock.setVisible(self._spec(dock).shown)
            if tabbed:
                ([dock for dock in tabbed if self._spec(dock).shown] or tabbed)[0].raise_()
        for area in sides:
            self._fit(area)
        self._retitle()

    def _docked(self, area: str) -> list[QDockWidget]:
        """The open docks at `area`, a tab group's front first."""
        out = [
            dock
            for dock in self._specs
            if self._spec(dock).area == area
            and not dock.isHidden()
            and not dock.isFloating()
            and self.dockWidgetArea(dock) == AREAS[area]
        ]
        return sorted(out, key=lambda dock: dock.visibleRegion().isEmpty())

    def _fit(self, area: str) -> None:
        """`area`'s open docks to their `size`, else to the area's share of the window."""
        docked = self._docked(area)
        alone = [dock for dock in docked if self._spec(dock).alone]
        docks = [*[dock for dock in docked if dock not in alone][:1], *alone]
        if not docks:
            return
        across = area != "bottom"
        full = self.width() if across else self.height()
        sizes = [self._spec(dock).size or round(full * SHARES[area]) for dock in docks]
        if across:  # side by side in the window: one width for the area
            self.resizeDocks(docks[:1], sizes[:1], Qt.Orientation.Horizontal)
        else:
            self.resizeDocks(docks, sizes, Qt.Orientation.Vertical)

    def _opened(self, dock: QDockWidget, opened: bool) -> None:
        """A dock just opened: in front of its tabs; an area it opens sized."""
        if not opened:
            return
        dock.raise_()
        area = self._spec(dock).area
        if not [x for x in self._docked(area) if x is not dock and not self._spec(x).alone]:
            self._fit(area)

    def _enter(self, workspace: Workspace) -> None:
        """Shows `workspace`'s docks and tools in its saved layout, after saving the last one's; its
        last document comes back the first time (`Studio.resume`)."""
        self.studio.guard("reopen", self.studio.resume)()
        if self._shown is not None:
            self._save_layouts(self._shown)
        self._shown = workspace.name
        self._hide_others()
        if workspace.name not in self._docks:
            self._docks[workspace.name] = self._build(workspace)
        self._tab = HOME
        self.centre.setCurrentIndex(0)
        self._fill_tabs(workspace.name)
        self._lay_out(workspace.name)
        self._fill_view_menu(workspace)
        self._show_tools(workspace)

    def _lay_out(self, name: str) -> None:
        """The shown tab's docks: its saved layout, else the default (the 3D view's) or none
        (a centre tab's, which has docks only once one is opened on it)."""
        state = self._saved(name, self._tab)
        # restored or arranged, never both: a replaced layout keeps its tab bars a loop turn
        if state is not None and self._restore(name, state):
            self._hide_others()  # in case a saved layout knew them as shown
        elif self._tab == HOME:
            self._arrange(name)
        else:
            for dock in [*self._docks[name], self.findings_dock]:
                dock.hide()
        self._retitle()

    def _restore(self, name: str, state: QByteArray) -> bool:
        """`state` as the layout, if it fits; a dock it does not know joins its side."""
        if not self.restoreState(state, STATE_VERSION):
            return False
        for dock in [*self._docks[name], self.findings_dock]:
            if (
                not dock.isFloating()
                and self.dockWidgetArea(dock) == Qt.DockWidgetArea.NoDockWidgetArea
            ):
                self.addDockWidget(AREAS[self._spec(dock).area], dock)
                dock.setVisible(self._spec(dock).shown)
        return True

    def _hide_others(self) -> None:
        for name, docks in self._docks.items():
            if name != self._shown:
                for dock in docks:
                    dock.hide()

    @staticmethod
    def _key(name: str, tab: str) -> str:
        return f"layout/{name}" if tab == HOME else f"layout/{name}@{tab}"

    def _saved(self, name: str, tab: str) -> QByteArray | None:
        """The layout `tab` of `name` left in this run, else the one it was saved with."""
        state = self._layouts.get((name, tab))
        if state is None:
            state = self.settings.value(self._key(name, tab))
        return state if isinstance(state, QByteArray) else None

    def _save_layouts(self, name: str) -> None:
        """Keeps the shown tab's layout, and writes every tab's of `name`."""
        self._layouts[name, self._tab] = self.saveState(STATE_VERSION)
        for (workspace, tab), state in self._layouts.items():
            if workspace == name:
                self.settings.setValue(self._key(workspace, tab), state)

    def reset_layout(self) -> None:
        """Every tab of the workspace back to its default layout."""
        name = self._shown
        if name is None:
            return
        for tab in (HOME, *self._centres.get(name, {})):
            self._layouts.pop((name, tab), None)
            self.settings.remove(self._key(name, tab))
        self._lay_out(name)

    def _take_focus(self, workspace: Workspace) -> None:
        """The dock or centre tab `workspace` asks for, opened if it was closed."""
        label = workspace.take_focus()
        if label in self._centres.get(workspace.name, {}):
            self.show_tab(label)
            return
        dock = self.findChild(QDockWidget, f"{workspace.name}/{label}") if label else None
        if dock is not None:
            dock.show()
            self._opened(dock, True)

    # ---- centre tabs ----------------------------------------------------------------- #

    def _fill_tabs(self, name: str) -> None:
        """The tab bar of workspace `name`: the 3D view, then its `centre` docks."""
        tabs = [
            (HOME, HOME_TIP),
            *(
                (centre.spec.label, centre.spec.tip)
                for centre in self._centres.get(name, {}).values()
            ),
        ]
        with QSignalBlocker(self.tabs):
            while self.tabs.count():
                self.tabs.removeTab(0)
            for label, tip in tabs:
                index = self.tabs.addTab(label)
                self.tabs.setTabData(index, label)
                self.tabs.setTabToolTip(index, tip)
        for centre in self._centres.get(name, {}).values():
            centre.opener.setChecked(False)

    def _tab_picked(self, index: int) -> None:
        self.show_tab(str(self.tabs.tabData(index)))

    def show_tab(self, label: str) -> None:
        """Shows centre tab `label` or the 3D view (`HOME`), each with the docks it left open."""
        name = self._shown
        centres = self._centres.get(name or "", {})
        if name is None or label == self._tab or (label != HOME and label not in centres):
            return
        self._layouts[name, self._tab] = self.saveState(STATE_VERSION)
        findings = self.findings_dock.isVisible()
        self._tab = label
        self.centre.setCurrentWidget(self._home if label == HOME else centres[label].panel)
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(([HOME, *centres]).index(label))
        for tab, centre in centres.items():
            centre.opener.setChecked(tab == label)
        self._lay_out(name)
        if findings != self.findings_dock.isVisible():  # about the document, not a tab
            self.findings_dock.setVisible(findings)
            if findings:
                self._opened(self.findings_dock, True)
        self._show_toolbar()
        if label == HOME:
            self.view.setFocus()
        self._sync_tab()

    def _show_toolbar(self) -> None:
        """The tools are the 3D view's: on its tab, and not on the start page."""
        have = bool(self._tool_actions) and self._tab == HOME and not self.studio.on_start()
        self.tools.setVisible(have)

    def _sync_tab(self) -> None:
        """The shown centre panel re-reads what it shows."""
        centre = self._centres.get(self._shown or "", {}).get(self._tab)
        sync = getattr(centre.panel, "sync", None) if centre is not None else None
        if callable(sync):
            self.studio.guard(f"{self._tab} panel", sync)()

    # ---- toolbar --------------------------------------------------------------------- #

    def _show_tools(self, workspace: Workspace) -> None:
        """`workspace`'s tools on the toolbar; made once and kept, as its docks are."""
        if workspace.name not in self._tool_sets:
            self._tool_sets[workspace.name] = self._make_tools(workspace)
            self._tool_rows.addWidget(self._tool_sets[workspace.name][0])
        row, self._tool_actions = self._tool_sets[workspace.name]
        self._tool_rows.setCurrentWidget(row)

    def _make_tools(self, workspace: Workspace) -> tuple[QWidget, list[tuple[str, str, QAction]]]:
        """A row of `workspace`'s tool groups: one-of tools as a segmented group under their name,
        on/off toggles as outlined buttons."""
        row = QWidget()
        row.setObjectName(workspace.name)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        tools: list[tuple[str, str, QAction]] = []
        for index, group in enumerate(workspace.tool_groups()):
            if index:
                lay.addSpacing(14)
            box = QWidget()
            inner = QHBoxLayout(box)
            exclusive = None if group.toggles else QActionGroup(self)
            if exclusive is not None:
                lay.addWidget(kit.label(group.label, role="caps", wrap=False))
                kit.mark(box, "seg")
                box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            inner.setContentsMargins(*((0, 0, 0, 0) if group.toggles else (2, 2, 2, 2)))
            inner.setSpacing(6 if group.toggles else 2)
            for tool in group.tools:
                action = QAction(tool.label, self)
                action.setObjectName(f"{group.id}.{kit.slug(tool.id)}")
                action.setCheckable(True)
                theme.bind(action, tool.icon, outlined=group.toggles)
                if tool.key:
                    action.setShortcut(QKeySequence(tool.key))
                action.setToolTip(f"{tool.tip} ({tool.key})" if tool.key else tool.tip)
                slot = partial(self._set_tool, workspace, group, tool, action)
                action.triggered.connect(self.studio.act(f"tool {tool.label}", slot))
                if exclusive is not None:
                    exclusive.addAction(action)
                inner.addWidget(
                    self._tool_button(action, group.toggles, f"{group.id}.{kit.slug(tool.id)}")
                )
                tools.append((group.id, tool.id, action))
            lay.addWidget(box)
        lay.addStretch(1)
        return row, tools

    @staticmethod
    def _tool_button(action: QAction, toggle: bool, name: str) -> QToolButton:
        tool_button = QToolButton() if toggle else kit.Segment()
        tool_button.setObjectName(name)
        tool_button.setDefaultAction(action)  # the action's keys work while the button shows
        tool_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tool_button.setIconSize(QSize(16, 16))
        tool_button.setCursor(Qt.CursorShape.PointingHandCursor)
        if toggle:
            tool_button.setProperty("toggle", True)
        return tool_button

    @staticmethod
    def _set_tool(workspace: Workspace, group: ToolGroup, tool: Tool, action: QAction) -> None:
        workspace.set_tool(group.id, tool.id, action.isChecked() if group.toggles else True)

    # ---- menus ----------------------------------------------------------------------- #

    def _action(
        self,
        text: str,
        tip: str,
        slot: Callable[[], object],
        key: QKeySequence.StandardKey | QKeySequence | None = None,
        *,
        name: str,
    ) -> QAction:
        action = QAction(text, self)
        action.setObjectName(name)
        action.setToolTip(tip)  # menus show it; no status tip, which would say it twice
        if key is not None:
            action.setShortcut(QKeySequence(key))
        action.triggered.connect(self.studio.act(text.rstrip("…").lower(), slot))
        return action

    def _menu(self, title: str, name: str) -> QMenu:
        menu = self.bar.menus.addMenu(title)
        menu.setObjectName(name)
        menu.setToolTipsVisible(True)
        return menu

    def _menus(self) -> None:
        standard_keys, studio = QKeySequence.StandardKey, self.studio
        file_menu = self._menu("&File", "menu_file")
        self.open_action = self._action(
            "Open…",
            "Opens a document; the workspace that reads it comes up",
            self.ask_open,
            standard_keys.Open,
            name="open",
        )
        self.save_action = self._action(
            "Save",
            "Writes the document back to its file; asks for one the first time",
            studio.save,
            QKeySequence(SAVE_KEY),
            name="save",
        )
        self.save_as_action = self._action(
            "Save As…",
            "Writes the document to a new file and goes on with that one",
            self.save_as,
            standard_keys.SaveAs,
            name="save_as",
        )
        self.revert_action = self._action(
            "Revert",
            "Drops the unsaved edits and goes back to the saved file; asks first",
            studio.revert,
            name="revert",
        )
        quit_ = self._action(
            "Quit",
            "Closes the studio; it asks first about unsaved edits",
            self.close,
            standard_keys.Quit,
            name="quit",
        )
        # tips and states follow the studio (`_sync_send`); Ctrl is Cmd on macOS
        self.send_action = self._action(
            Workspace.send_label,
            Workspace.send_tip,
            studio.send,
            QKeySequence(SEND_KEY),
            name="send_to_game",
        )
        self.stop_action = self._action(
            "Stop", STOP_TIP, studio.stop, QKeySequence("Ctrl+."), name="stop"
        )
        self.start_action = self._action(
            "Start page",
            "Shows the start page: setup, what to open, and the recent documents",
            lambda: studio.show_start(True),
            name="start_page",
        )
        file_menu.addActions([self.start_action, self.open_action])
        file_menu.addSeparator()
        file_menu.addActions([self.save_action, self.save_as_action, self.revert_action])
        file_menu.addSeparator()
        file_menu.addActions([self.send_action, self.stop_action])
        file_menu.addSeparator()
        file_menu.addAction(quit_)

        edit_menu = self._menu("&Edit", "menu_edit")
        self.undo_action = self._action(
            "Undo", "Takes back the last edit", studio.undo, standard_keys.Undo, name="undo"
        )
        self.redo_action = self._action(
            "Redo", "Puts back what Undo took back", studio.redo, standard_keys.Redo, name="redo"
        )
        edit_menu.addActions([self.undo_action, self.redo_action])

        self.view_menu = self._menu("&View", "menu_view")
        self.panels_menu = QMenu("Panels", self)
        self.panels_menu.setObjectName("menu_panels")
        self.panels_menu.setToolTipsVisible(True)
        self.camera_action = self._action(
            "Show camera readout",
            "Writes the camera's turn, tilt and distance in the view's corner",
            self._show_camera,
            name="show_camera",
        )
        self.camera_action.setCheckable(True)
        self.steps_action = self._action(
            "Next steps",
            "Shows the steps of the task at hand over the view, each ticked once done",
            lambda: steps.hide(studio.active, not self.steps_action.isChecked()),
            name="next_steps",
        )
        self.steps_action.setCheckable(True)
        self.reset_action = self._action(
            "Reset layout",
            "Puts this workspace's panels back where they started, on every tab",
            self.reset_layout,
            name="reset_layout",
        )
        self.theme_menu = QMenu("Theme", self)
        self.theme_menu.setObjectName("menu_theme")
        self.theme_menu.setToolTipsVisible(True)
        self.family_actions = self._radio(
            self.theme_menu,
            "family",
            [(name, name, tip) for name, tip in FAMILIES.items()],
            lambda name: self.set_theme(family=name),
        )
        self.theme_menu.addSeparator()
        self.mode_actions = self._radio(
            self.theme_menu,
            "mode",
            [(mode, label, tip) for mode, (label, tip) in MODES.items()],
            lambda mode: self.set_theme(mode=mode),
        )

        workspace_menu = self._menu("&Workspace", "menu_workspace")
        self.workspace_actions = self._radio(
            workspace_menu,
            "workspace",
            [(name, name.capitalize(), chrome.switch_tip(name)) for name in studio.names],
            studio.switch,
        )

        help_menu = self._menu("&Help", "menu_help")
        help_menu.addAction(
            self._action(
                "Keyboard shortcuts",
                "Every key and mouse gesture the studio knows, in one table",
                self.show_shortcuts,
                name="keyboard_shortcuts",
            )
        )
        help_menu.addAction(
            self._action(
                "About MHFU Studio",
                "What the studio is, its versions, what is open and what draws the 3D view",
                self.show_about,
                name="about",
            )
        )

    def _radio(
        self,
        menu: QMenu,
        role: str,
        items: list[tuple[str, str, str]],
        pick: Callable[[str], object],
    ) -> list[QAction]:
        """Checkable actions named `role.id`, one of them on; `pick(id)` on a choice."""
        group = QActionGroup(self)
        out = []
        for cid, text, tip in items:
            action = QAction(text, self)
            action.setObjectName(f"{role}.{kit.slug(cid)}")
            action.setCheckable(True)
            action.setData(cid)
            action.setToolTip(tip)
            action.triggered.connect(self.studio.act(f"pick {text}", partial(pick, cid)))
            group.addAction(action)
            menu.addAction(action)
            out.append(action)
        return out

    def _fill_view_menu(self, workspace: Workspace) -> None:
        """View > Panels: `workspace`'s docks by side, then Findings; a tick is an open one."""
        panels = self.panels_menu
        panels.clear()
        for area in AREAS:
            docks = [
                dock
                for dock in self._docks.get(workspace.name, [])
                if self._spec(dock).area == area
            ]
            panels.addActions([dock.toggleViewAction() for dock in docks])
            if docks:
                panels.addSeparator()
        tabs = self._centres.get(workspace.name, {}).values()
        panels.addActions([centre.opener for centre in tabs])
        if tabs:
            panels.addSeparator()
        panels.addAction(self.findings_dock.toggleViewAction())
        menu = self.view_menu
        menu.clear()
        menu.addMenu(panels)
        menu.addAction(self.steps_action)
        menu.addAction(self.camera_action)
        menu.addSeparator()
        menu.addAction(self.reset_action)
        menu.addMenu(self.theme_menu)

    # ---- the game -------------------------------------------------------------------- #

    def _sync_send(self) -> None:
        """Send only sends, Stop only stops; the title bar's button is Stop while a job runs."""
        job, why = self.studio.job, self.studio.send_blocker()
        self.send_action.setText(self.studio.active.send_label)
        for action, tip, enabled in (
            (self.send_action, why or self.studio.active.send_tip, why is None),
            (self.stop_action, STOP_TIP if job is None else f"Stops {job.title}", job is not None),
        ):
            key = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            action.setToolTip(f"{tip} ({key})")
            action.setEnabled(enabled)
        send_button = self.bar.send
        want = self.stop_action if job is not None else self.send_action
        if send_button.defaultAction() is not want:
            send_button.setDefaultAction(want)
            send_button.setProperty("busy", job is not None)
            send_button.style().unpolish(
                send_button
            )  # the stylesheet's busy rule applies on a re-polish
            send_button.style().polish(send_button)

    def _show_camera(self) -> None:
        checked = self.camera_action.isChecked()
        self.view.show_camera = checked
        self.settings.setValue("view/camera", checked)

    def show_findings(self) -> None:
        self.findings_dock.show()
        self._opened(self.findings_dock, True)

    def show_shortcuts(self) -> QDialog:
        """Help > Keyboard shortcuts, made on first use: the keys do not change after."""
        if self._shortcuts is None:
            self._shortcuts = about.Shortcuts(self.studio, self.bar.menus.actions(), self)
        return self._raise(self._shortcuts.dialog)

    def show_about(self) -> QDialog:
        if self._about is None:
            self._about = about.About(self.studio, self)
        self._about.sync()
        return self._raise(self._about.dialog)

    @staticmethod
    def _raise(dialog: QDialog) -> QDialog:
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def show_log(self) -> JobLog:
        """The job log window, made on first use and raised."""
        if self._log is None:
            self._log = JobLog(self.studio, self)
        self._log.sync()
        self._log.show()
        self._log.raise_()
        self._log.activateWindow()
        return self._log

    # ---- theme ----------------------------------------------------------------------- #

    def set_theme(self, family: str | None = None, mode: str | None = None) -> None:
        """Applies and remembers the theme; the menu's only way in."""
        self.family = family if family in theme.FAMILIES else self.family
        self.mode = next(
            (known_mode for known_mode in theme.MODES if known_mode == mode), self.mode
        )
        self.settings.setValue("theme/family", self.family)
        self.settings.setValue("theme/mode", self.mode)
        self._apply_theme()

    def _apply_theme(self) -> None:
        self._theming = True
        try:
            theme.apply(theme.resolve(self.family, self.mode))
            if self.mode == "system":  # apply pins the scheme; unpinned it follows the system
                QGuiApplication.styleHints().unsetColorScheme()
        finally:
            self._theming = False
        for action in self.family_actions:
            action.setChecked(action.data() == self.family)
        for action in self.mode_actions:
            action.setChecked(action.data() == self.mode)
        self._schedule()

    def _scheme_changed(self, *_: object) -> None:
        if self._closed or self._theming or self.mode != "system":
            return
        if theme.resolve(self.family, self.mode) != theme.current():
            self._apply_theme()

    # ---- documents ------------------------------------------------------------------- #

    def ask_open(self) -> None:
        dialogs.open_document(self, self.studio)

    def save_as(self) -> bool:
        path = dialogs.ask_save_as(self, self.studio.active)
        return path is not None and self.studio.save(path)

    # ---- sync ------------------------------------------------------------------------ #

    def _schedule(self) -> None:
        """Coalesces every change of this event-loop turn into one `sync`."""
        if not self._closed and not self._pending.isActive():
            self._pending.start()

    def sync(self) -> None:
        """Re-reads everything the window shows."""
        if self._closed:
            return
        with self.view.current():  # once for every guarded call below
            self._sync()

    def _sync(self) -> None:
        workspace = self.studio.active
        if workspace.name != self._shown:
            self._enter(workspace)
        self.studio.guard("take focus", lambda: self._take_focus(workspace))()
        for dock in [*self._docks.get(workspace.name, []), self.findings_dock]:
            if dock.isVisible():
                self._sync_panel(dock)
        self._sync_tab()
        self.studio.guard("send to game", self._sync_send)()
        self.studio.guard("start page", self._sync_start)()
        self.studio.guard("sync", lambda: self._sync_window(workspace))()
        if self._log is not None and self._log.isVisible():
            self._log.sync()
        self._retitle()
        self.view.update()

    def _sync_start(self) -> None:
        """The start page or the view; the next steps over the view."""
        visible = self.studio.on_start()
        want = self.start_page if visible else self.view
        self._show_toolbar()  # nothing to work on yet, on the start page
        self.tabs.setVisible(bool(self._centres.get(self.studio.active.name)) and not visible)
        if visible:
            self.show_tab(HOME)
        if self.stage.currentWidget() is not want:
            self.stage.setCurrentWidget(want)
            if not visible:
                self.view.setFocus()
        if visible:
            self.start_page.sync()
        self.steps.sync(visible)
        self.steps_action.setChecked(not steps.hidden(self.studio.active))

    def _sync_panel(self, dock: QDockWidget) -> None:
        sync = getattr(self._panels.get(dock), "sync", None)
        if callable(sync):
            self.studio.guard(f"{dock.objectName()} panel", sync)()

    def _sync_window(self, workspace: Workspace) -> None:
        doc = workspace.document
        self.undo_action.setEnabled(doc is not None and doc.can_undo())
        self.redo_action.setEnabled(doc is not None and doc.can_redo())
        self.save_action.setEnabled(doc is not None)
        self.save_as_action.setEnabled(doc is not None)
        self.revert_action.setEnabled(self.studio.can_revert())
        for group, tool, action in self._tool_actions:
            action.setChecked(workspace.tool_on(group, tool))
        for action in self.workspace_actions:
            action.setChecked(action.data() == workspace.name)
        self.bar.sync()
        title = chrome.title(doc_name(workspace), self.studio.title, self.native)
        self.setWindowTitle(title)
        if title or QGuiApplication.platformName() == "cocoa":  # cocoa: a dot in the close button
            self.setWindowModified(doc is not None and doc.dirty)
        message = plain(self.studio.message)
        self.message.setText(message)
        self.message.setToolTip(message)  # the bar clips it
        hint = workspace.hint()
        if hint and self.send_action.isEnabled():  # `_sync_send` asked the workspace
            label = self.studio.active.send_label.lower()
            hint += f" \u00b7 {about.native(self.send_action.shortcut())} {label}"
        self.hint.setText(hint)
        self.hint.setToolTip(hint)
        self._sync_problems()

    def _sync_problems(self) -> None:
        """The status bar's count of errors and warnings, in the worst one's colour."""
        doc = self.studio.active.document
        found = [] if doc is None else self.studio.findings.get(doc)
        bad = [finding for finding in found if finding.level != "info"]
        count = len(bad)
        self.problems.setText(f"{count} problem{'' if count == 1 else 's'}")
        self.problems.setVisible(count > 0)
        level = worst(bad)
        if self.problems.property("level") != level:
            self.problems.setProperty("level", level)
            self.problems.style().unpolish(self.problems)  # the level rule needs a re-polish
            self.problems.style().polish(self.problems)

    def _recheck(self) -> None:
        """The findings re-check on their own clock, never in the middle of a drag."""
        if self._closed or self.view.held:
            return
        if self.findings_dock.isVisible():
            self._sync_panel(self.findings_dock)
        self.studio.guard("findings", self._sync_problems)()

    # ---- closing --------------------------------------------------------------------- #

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self.studio.discard_ok(*self.studio.workspaces):
            event.ignore()
            return
        self._closed = True
        self._pending.stop()
        self._slow.stop()
        self._retitling.stop()
        if self._shown is not None:
            self._save_layouts(self._shown)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.sync()
        self.runner.close()
        self.view.release()
        event.accept()
