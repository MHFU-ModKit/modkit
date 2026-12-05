# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The widget tree as driver nodes: roles, paths, refs, items, and finding a target.

A node is a window, a named container or an interactive control; unnamed containers fold away.
A path joins the object names of a node's named ancestors and its own, up to its window (a
menu goes on through its parent); a menu's actions and submenus hang under it and are its items.
Parts of a control (a spin box's line edit, a view's viewport, a tab bar's arrows) and scroll bars
are no nodes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QModelIndex, QPoint, QRect, Qt
from PySide6.QtGui import QAccessible, QAction
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDockWidget,
    QDoubleSpinBox,
    QGraphicsView,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListView,
    QMainWindow,
    QMenu,
    QMenuBar,
    QPlainTextEdit,
    QRadioButton,
    QScrollBar,
    QSpinBox,
    QTabBar,
    QTableView,
    QTextEdit,
    QTreeView,
    QWidget,
    QWidgetAction,
)
from shiboken6 import getCppPointer, isValid

from ui_driver.protocol import DriverError

INTERACTIVE = (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QAbstractSlider,
    QAbstractItemView,
    QTabBar,
    QGraphicsView,
    QTextEdit,
    QPlainTextEdit,
    QOpenGLWidget,
    QMenuBar,
)
"""Controls: a user clicks, types into or drags on them, and their children are their parts."""
CHROME = (QScrollBar, QHeaderView)
"""Parts of a container that are no control of their own."""
QT_NAME = "qt_"
"""Qt's own object names start so; they are no names of ours."""
REF = re.compile(r"^[wa]\d+$")
SUMMARY_ROWS = 3
"""Rows a view node shows of its items."""
ROW_LIMIT = 100
"""Rows `items` returns when its `count` says nothing."""

#: roles a click acts on; the rest are containers
CLICKABLE = frozenset(
    {"button", "check", "number", "choice", "field", "list", "table", "tree", "tab", "menu",
     "action", "canvas", "view"}
)  # fmt: skip


@dataclass(frozen=True)
class Item:
    """One item of a view or canvas: what names it, where it is drawn in `widget`."""

    name: str
    text: str
    rect: QRect | None = None
    widget: QWidget | None = None
    selected: bool = False
    depth: int = 0
    columns: tuple[str, ...] = ()
    enabled: bool = True
    index: QModelIndex | None = None
    target: str | None = None
    """What a request names it by when it is a node of its own (a menu's entry)."""

    def json(self, number: int) -> dict[str, Any]:
        """The item as `items` lists it, `number` its row."""
        out: dict[str, Any] = {"index": number, "text": self.text}
        if self.name and self.name != self.text:
            out["name"] = self.name
        if self.target is not None:
            out["target"] = self.target
        if len(self.columns) > 1:
            out["columns"] = list(self.columns)
        if self.depth:
            out["depth"] = self.depth
        if self.selected:
            out["selected"] = True
        if not self.enabled:
            out["enabled"] = False
        return out


ItemSource = Callable[[QWidget], Sequence[Item] | None]
"""The app's items of a canvas or view the generic walk cannot read; None for widgets it
does not know."""
RoleSource = Callable[[QWidget], str | None]
"""The app's role for a widget (its own 3D view); None to leave it to the walk."""


def plain(text: str) -> str:
    """`text` without mnemonic ampersands ("&File" -> "File", "&&" -> "&")."""
    return re.sub(r"&(.)", r"\1", text)


def same(left: str | None, right: str | None) -> bool:
    """Equal as a user reads them: mnemonics, case and outer space ignored."""
    if left is None or right is None:
        return False
    return plain(left).strip().casefold() == plain(right).strip().casefold()


def address(obj: Any) -> int:
    """The C++ object's address: one id for every wrapper of it."""
    return int(getCppPointer(obj)[0])


class Refs:
    """Session handles (`w12`, `a3`) for widgets and actions, valid while the object lives."""

    def __init__(self) -> None:
        self._refs: dict[tuple[int, str], str] = {}
        self._next = 0

    def handle(self, obj: Any) -> str:
        """`obj`'s ref, the same for as long as it lives."""
        key = (address(obj), type(obj).__name__)
        ref = self._refs.get(key)
        if ref is None:
            self._next += 1
            ref = f"{'a' if isinstance(obj, QAction) else 'w'}{self._next}"
            self._refs[key] = ref
        return ref


@dataclass(eq=False)
class Node:
    """One node: a widget, or an action of the menu `menu`."""

    obj: Any
    ref: str
    role: str
    name: str | None
    path: str | None
    parent: Node | None = None
    menu: QMenu | None = None
    children: list[Node] = field(default_factory=list)
    control: bool = False
    """Whether `is_control` says a user addresses it (and so it needs a name)."""

    @property
    def widget(self) -> QWidget | None:
        return self.obj if isinstance(self.obj, QWidget) else None

    def ancestors(self) -> Iterator[Node]:
        """Its parent, the parent's parent, up to the root."""
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def within(self, other: Node) -> bool:
        """Whether `other` is one of its ancestors."""
        return other is self or any(node is other for node in self.ancestors())


def own_name(obj: Any) -> str | None:
    """`obj`'s object name, unless it is Qt's own; a tool button lends its action's."""
    name = obj.objectName() if obj is not None else ""
    if not name and isinstance(obj, QAbstractButton) and hasattr(obj, "defaultAction"):
        action = obj.defaultAction()
        name = action.objectName() if action is not None else ""
    return name if name and not name.startswith(QT_NAME) else None


def boundary(widget: QWidget) -> bool:
    """A window: a root of its own in the walk, so no part of a control. A menu is none."""
    return widget.isWindow() and not isinstance(widget, QMenu)


def path_of(widget: QWidget) -> str | None:
    """The object names of `widget`'s named ancestors and its own, None when it has none. A
    dialog's path goes on through the window that owns it, as a menu's does."""
    name = own_name(widget)
    if name is None:
        return None
    names = [name]
    node = widget.parentWidget()
    while node is not None:
        if (parent_name := own_name(node)) is not None:
            names.append(parent_name)
        node = node.parentWidget()
    return "/".join(reversed(names))


def is_part(widget: QWidget) -> bool:
    """Inside a control (below its window): a spin box's line edit, a viewport, an editor."""
    node = widget.parentWidget()
    while node is not None and not boundary(node):
        if isinstance(node, INTERACTIVE):
            return True
        node = node.parentWidget()
    return False


def control_of(widget: QWidget) -> QWidget:
    """The control `widget` is part of (a combo for its list, a spin box for its line edit),
    else `widget`; the climb stops at a main window or dialog."""
    control = widget
    node: QWidget | None = widget
    while node is not None and not isinstance(node, QMainWindow | QDialog):
        if isinstance(node, INTERACTIVE) and not isinstance(node, QMenu):
            control = node
        node = node.parentWidget()
    return control


def is_chrome(widget: QWidget) -> bool:
    """Scroll bars, header sections and Qt's own (`qt_`) widgets: parts of a container."""
    return isinstance(widget, CHROME) or widget.objectName().startswith(QT_NAME)


def is_control(
    widget: QWidget,
    root: QWidget | None = None,
    interactive: tuple[type, ...] = INTERACTIVE,
) -> bool:
    """Whether a user or a driver addresses `widget` by name: one of `interactive`, and no
    chrome, no menu bar (its menus and actions carry the names), no tab bar of the docks of a
    main window, no read-only text, no part of another control. With `root`, parts above it
    are not looked at (a subtree's own audit)."""
    if is_chrome(widget) or isinstance(widget, QMenuBar):
        return False
    if isinstance(widget, QTabBar):
        return not isinstance(widget.parentWidget(), QMainWindow)
    if not isinstance(widget, interactive):
        return False
    if isinstance(widget, QPlainTextEdit | QTextEdit) and widget.isReadOnly():
        return False
    stop = None if root is None else root.parentWidget()
    parent = widget.parentWidget()
    while parent is not None and parent is not stop:
        if isinstance(parent, (*interactive, *CHROME)):
            return False
        parent = parent.parentWidget()
    return True


def role_of(widget: QWidget) -> str | None:
    """The driver role of a control or window, None for a plain container."""
    for kind, role in ROLES:
        if isinstance(widget, kind):
            return role
    if isinstance(widget, QDialog):
        return "dialog"
    if widget.isWindow():
        return "window"
    return None


ROLES: tuple[tuple[type, str], ...] = (
    (QMenuBar, "menu"),
    (QMenu, "menu"),
    (QCheckBox, "check"),
    (QRadioButton, "check"),
    (QAbstractButton, "button"),
    (QAbstractSpinBox, "number"),
    (QAbstractSlider, "number"),
    (QComboBox, "choice"),
    (QLineEdit, "field"),
    (QTextEdit, "field"),
    (QPlainTextEdit, "field"),
    (QTableView, "table"),
    (QTreeView, "tree"),
    (QAbstractItemView, "list"),
    (QTabBar, "tab"),
    (QGraphicsView, "canvas"),
    (QOpenGLWidget, "view"),
    (QDockWidget, "dock"),
    (QMainWindow, "window"),
)


def _owner(menu: QMenu) -> QWidget | None:
    """The menu or menu bar that lists `menu`."""
    for widget in menu.menuAction().associatedObjects():
        if isinstance(widget, QMenu | QMenuBar) and widget is not menu:
            return widget
    return None


def menu_chain(menu: QMenu) -> list[QWidget] | None:
    """The menu bar and the menus that open `menu`, outermost first, `menu` last; None when no
    menu bar leads to it."""
    chain: list[QWidget] = [menu]
    current: QWidget = menu
    while not isinstance(current, QMenuBar):
        owner = _owner(current) if isinstance(current, QMenu) else None
        if owner is None or owner in chain:
            return None
        chain.append(owner)
        current = owner
    return list(reversed(chain))


class Walk:
    """Every node of the app's windows, built fresh; `Refs` keep handles across walks."""

    def __init__(
        self,
        refs: Refs,
        roles: RoleSource | None = None,
        items: ItemSource | None = None,
        interactive: tuple[type, ...] = INTERACTIVE,
    ) -> None:
        self.refs = refs
        self.roles = roles
        self.items = items
        self.interactive = interactive
        self.roots: list[Node] = []
        self.nodes: list[Node] = []
        # a rebuilt page's old widgets stay in findChildren until their deleteLater runs
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for window in windows():
            self.roots.append(self._node(window, None))
        known = {address(node.obj) for node in self.nodes}
        for menu in QApplication.topLevelWidgets():  # context menus, open or (all) closed
            if (
                isinstance(menu, QMenu)
                and isValid(menu)
                and address(menu) not in known
                and _owner(menu) is None
                and not isinstance(menu.parentWidget(), QMenuBar)  # its overflow: the bar again
            ):
                self.roots.append(self._node(menu, None))

    def _role(self, widget: QWidget) -> str | None:
        if self.roles is not None and (role := self.roles(widget)) is not None:
            return role
        role = role_of(widget)
        if role is None and isinstance(widget, QLabel) and own_name(widget):
            return "label"
        if role is None and own_name(widget):
            return "page"
        return role

    def _node(self, widget: QWidget, parent: Node | None) -> Node:
        node = Node(
            widget,
            self.refs.handle(widget),
            self._role(widget) or "page",
            own_name(widget),
            path_of(widget),
            parent,
            control=is_control(widget, None, self.interactive),
        )
        self.nodes.append(node)
        if parent is not None:
            parent.children.append(node)
        if isinstance(widget, QMenuBar | QMenu):
            self._menu(node, widget)
        elif not isinstance(widget, INTERACTIVE):
            self._children(widget, node)
        return node

    def _children(self, widget: QWidget, node: Node) -> None:
        children = widget.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        for child in children:
            if boundary(child) or isinstance(child, (*CHROME, QMenu)) or is_part(child):
                continue  # menus hang under their menu bar, or are context menus (roots)
            self._place(child, node)

    def _place(self, child: QWidget, node: Node) -> None:
        if isinstance(child, INTERACTIVE) or own_name(child) is not None:
            self._node(child, node)
        else:
            self._children(child, node)  # an unnamed container folds away

    def _menu(self, node: Node, menu: QMenuBar | QMenu) -> None:
        """A menu bar's menus, a menu's actions and submenus, in the order they show."""
        for action in menu.actions():
            submenu = action.menu()
            if isinstance(submenu, QMenu):
                if not any(known.obj is submenu for known in node.ancestors()):
                    self._node(submenu, node)
                continue
            if action.isSeparator() or isinstance(menu, QMenuBar):
                continue
            if isinstance(action, QWidgetAction):  # a control in the menu (a search field)
                for shown in (action.defaultWidget(), *action.createdWidgets()):
                    if shown is not None and shown.parentWidget() is menu:
                        self._place(shown, node)
                continue
            name = own_name(action)
            path = None if name is None else (f"{node.path}/{name}" if node.path else name)
            child = Node(action, self.refs.handle(action), "action", name, path, node, menu)
            node.children.append(child)
            self.nodes.append(child)

    # ---- the node's facts -------------------------------------------------------------- #

    def json(self, node: Node, *, all_nodes: bool, depth: int | None) -> dict[str, Any]:
        """The node as `tree` gives it, children `depth` levels down."""
        out: dict[str, Any] = {
            "path": node.path,
            "ref": node.ref,
            "name": node.name,
            "role": node.role,
            "class": type(node.obj).__name__,
            "text": text_of(node),
            "accessible_name": accessible_name(node.obj),
            "tip": node.obj.toolTip() or None,
            "state": state_of(node),
            "geometry": geometry_of(node),
        }
        if node.control:
            out["control"] = True
        summary = self.summary(node)
        if summary is not None:
            out["items"] = summary
        children = [
            child for child in self.shown_children(node, all_nodes) if all_nodes or visible(child)
        ]
        if depth is None or depth > 0:
            out["children"] = [
                self.json(child, all_nodes=all_nodes, depth=None if depth is None else depth - 1)
                for child in children
            ]
        else:
            out["children"] = []
        return out

    def shown_children(self, node: Node, all_nodes: bool) -> list[Node]:
        """A closed menu's actions and submenus show only in a walk of everything."""
        if isinstance(node.obj, QMenu) and not node.obj.isVisible() and not all_nodes:
            return []
        return node.children

    def summary(self, node: Node) -> dict[str, Any] | None:
        """A view's count, current item and first rows; a menu's count of entries."""
        found = self.items_of(node)
        if found is None:
            return None
        if isinstance(node.obj, QMenu | QMenuBar):
            return {"count": len(found), "unit": "actions"}
        current = current_item(node.obj, found)
        return {
            "count": len(found),
            "unit": "tabs" if isinstance(node.obj, QTabBar) else "rows",
            "current": current,
            "first": [item.text for item in found[:SUMMARY_ROWS]],
        }

    def items_of(self, node: Node) -> list[Item] | None:
        """The items of a view, combo, tab bar or menu, or the app's for a canvas."""
        widget = node.obj
        if self.items is not None and isinstance(widget, QWidget):
            given = self.items(widget)
            if given is not None:
                return list(given)
        if isinstance(widget, QMenu | QMenuBar):
            return menu_items(node)
        if isinstance(widget, QComboBox):
            return combo_items(widget)
        if isinstance(widget, QTabBar):
            return [
                Item(plain(widget.tabText(index)), plain(widget.tabText(index)),
                     widget.tabRect(index), widget, index == widget.currentIndex(),
                     enabled=widget.isTabEnabled(index))
                for index in range(widget.count())
            ]  # fmt: skip
        if isinstance(widget, QAbstractItemView) and widget.model() is not None:
            return view_items(widget)
        return None


def windows() -> list[QWidget]:
    """Every window a user can see or open again, main windows first: no menus, no popups of
    a control and no tooltips."""
    out = []
    for widget in QApplication.topLevelWidgets():
        if not isValid(widget) or isinstance(widget, QMenu) or is_part(widget):
            continue
        kind = widget.windowType()
        if kind not in (Qt.WindowType.ToolTip, Qt.WindowType.Popup, Qt.WindowType.Desktop):
            out.append(widget)
    return sorted(out, key=lambda window: not isinstance(window, QMainWindow))


def menu_items(node: Node) -> list[Item]:
    """A menu's (or menu bar's) actions and submenus as it shows them, each with its target; a
    control in the menu is a node of its own."""
    out = []
    for child in node.children:
        action = child.obj.menuAction() if isinstance(child.obj, QMenu) else child.obj
        if isinstance(action, QAction) and action.isVisible():
            text = plain(action.text())
            out.append(
                Item(
                    text,
                    text,
                    None,
                    node.obj,
                    action.isChecked(),
                    enabled=enabled(child),
                    target=child.path or child.ref,
                )
            )
    return out


def title_of(window: QWidget) -> str:
    """A window's title as shown: Qt's platform window has the `[*]` placeholder resolved (a
    star while modified); one never shown has no platform window yet."""
    handle = window.windowHandle()
    return handle.title() if handle is not None else window.windowTitle()


def text_of(node: Node) -> str | None:
    """What a user reads on the control."""
    obj = node.obj
    text: str = ""
    if isinstance(obj, QAction):
        text = obj.text()
    elif isinstance(obj, QMenu):
        text = obj.title()
    elif isinstance(obj, QAbstractButton | QLabel | QLineEdit):
        text = obj.text()
        if not text and isinstance(obj, QAbstractButton):  # a tile: labels laid on a button
            labels = obj.findChildren(QLabel)
            text = " ".join(label.text() for label in labels if label.isVisibleTo(obj))
    elif isinstance(obj, QAbstractSpinBox):
        text = obj.text()
    elif isinstance(obj, QComboBox):
        text = obj.currentText()
    elif isinstance(obj, QTabBar):
        text = obj.tabText(obj.currentIndex()) if obj.currentIndex() >= 0 else ""
    elif isinstance(obj, QTextEdit | QPlainTextEdit):
        text = obj.toPlainText()
    elif isinstance(obj, QDockWidget) or (isinstance(obj, QWidget) and obj.isWindow()):
        text = title_of(obj)
    return plain(text) or None


def accessible_name(obj: Any) -> str | None:
    """The name Qt gives a screen reader: the explicit one, else its own (a button's text)."""
    if isinstance(obj, QAction):
        return plain(obj.text()) or None
    face = QAccessible.queryAccessibleInterface(obj)
    name = "" if face is None else face.text(QAccessible.Text.Name)
    return plain(name).strip() or None


def visible(node: Node) -> bool:
    """A user can see it, or reach it: a closed menu's action opens through the menu bar."""
    obj = node.obj
    if isinstance(obj, QAction):
        menu = node.menu
        return (
            obj.isVisible()
            and menu is not None
            and (menu.isVisible() or (menu_chain(menu) is not None and _bar_shown(menu)))
        )
    if isinstance(obj, QMenu) and not obj.isVisible():
        return menu_chain(obj) is not None and _bar_shown(obj)
    return bool(obj.isVisible())


def _bar_shown(menu: QMenu) -> bool:
    chain = menu_chain(menu)
    return chain is not None and chain[0].isVisible()


def enabled(node: Node) -> bool:
    """Whether a user could use it; an action needs its menu enabled too."""
    obj = node.obj
    if isinstance(obj, QAction):
        return bool(obj.isEnabled()) and (node.menu is None or node.menu.isEnabled())
    return bool(obj.isEnabled())


def state_of(node: Node) -> dict[str, Any]:
    """Enabled, visible, and checked, focused, value or range where they apply."""
    obj = node.obj
    out: dict[str, Any] = {"enabled": enabled(node), "visible": visible(node)}
    if isinstance(obj, QAction | QAbstractButton) and obj.isCheckable():
        out["checked"] = obj.isChecked()
    if isinstance(obj, QWidget) and obj.hasFocus():
        out["focused"] = True
    if isinstance(obj, QSpinBox | QDoubleSpinBox | QAbstractSlider):
        out["value"] = obj.value()
        out["range"] = [obj.minimum(), obj.maximum()]
    if (
        isinstance(obj, QLineEdit | QAbstractSpinBox | QTextEdit | QPlainTextEdit)
        and obj.isReadOnly()
    ):
        out["read_only"] = True
    if isinstance(obj, QComboBox | QTabBar):
        out["current"] = obj.currentIndex()
    elif isinstance(obj, QAbstractItemView):
        index = obj.currentIndex()
        if index.isValid():
            out["current"] = (
                [index.row(), index.column()] if isinstance(obj, QTableView) else index.row()
            )
    return out


def geometry_of(node: Node) -> list[int] | None:
    """[x, y, width, height] in the node's window; an open menu's action in its menu."""
    obj = node.obj
    if isinstance(obj, QAction):
        menu = node.menu
        if menu is None or not menu.isVisible():
            return None
        rect = menu.actionGeometry(obj)
        return [rect.x(), rect.y(), rect.width(), rect.height()]
    corner = obj.mapTo(obj.window(), QPoint(0, 0))
    return [corner.x(), corner.y(), obj.width(), obj.height()]


def combo_items(combo: QComboBox) -> list[Item]:
    """A combo's entries."""
    model, column = combo.model(), combo.modelColumn()
    out = []
    for row in range(model.rowCount()):
        index = model.index(row, column)
        label = plain(str(model.data(index) or ""))
        flags = model.flags(index)
        out.append(
            Item(label, label, None, combo, row == combo.currentIndex(),
                 enabled=bool(flags & Qt.ItemFlag.ItemIsEnabled), index=index)
        )  # fmt: skip
    return out


def view_items(view: QAbstractItemView) -> list[Item]:
    """A view's rows in reading order; a tree's open rows only, each with its depth."""
    model = view.model()
    selection = view.selectionModel()
    columns = model.columnCount() if isinstance(view, QTableView | QTreeView) else 1
    first = view.modelColumn() if isinstance(view, QListView) else 0
    out: list[Item] = []

    def visit(parent: QModelIndex, depth: int) -> None:
        for row in range(model.rowCount(parent)):
            index = model.index(row, first, parent)
            if _row_hidden(view, row, parent):
                continue
            cells = tuple(
                plain(str(model.data(model.index(row, column, parent)) or ""))
                for column in range(first, first + columns)
            )
            picked = selection is not None and selection.isSelected(index)
            enabled_here = bool(model.flags(index) & Qt.ItemFlag.ItemIsEnabled)
            out.append(
                Item(cells[0], cells[0], None, view.viewport(), picked, depth, cells,
                     enabled_here, index)
            )  # fmt: skip
            if isinstance(view, QTreeView) and view.isExpanded(index):
                visit(index, depth + 1)

    visit(QModelIndex(), 0)
    return out


def _row_hidden(view: QAbstractItemView, row: int, parent: QModelIndex) -> bool:
    if isinstance(view, QTreeView):
        return bool(view.isRowHidden(row, parent))
    if isinstance(view, QTableView | QListView):
        return bool(view.isRowHidden(row))
    return False


def current_item(widget: Any, found: Sequence[Item]) -> str | None:
    """The current entry's text of a combo, tab bar or view."""
    if isinstance(widget, QComboBox):
        return plain(widget.currentText()) or None
    if isinstance(widget, QTabBar):
        index = widget.currentIndex()
        return found[index].text if 0 <= index < len(found) else None
    if isinstance(widget, QAbstractItemView):
        current = widget.currentIndex()
        for item in found:
            if (
                item.index is not None
                and item.index.row() == current.row()
                and (item.index.parent() == current.parent())
            ):
                return item.text
        return None
    picked = [item.text for item in found if item.selected]
    return picked[0] if picked else None


def item_rect(item: Item) -> QRect:
    """Where `item` is drawn in its widget, scrolled into sight first."""
    widget = item.widget
    if item.index is not None and widget is not None:
        view = widget.parentWidget()
        if isinstance(view, QAbstractItemView):
            view.scrollTo(item.index)
            return view.visualRect(item.index)
    if item.rect is None:
        raise DriverError("unsupported", f"item {item.text!r} has no place on screen")
    return item.rect


def pick_item(found: Sequence[Item], wanted: Any) -> tuple[int, Item]:
    """The item `wanted` names: its index, [row, column] (the row), or its text or name."""
    if isinstance(wanted, bool):
        raise DriverError("bad_params", "item is a text, an index or [row, column]")
    if isinstance(wanted, list) and len(wanted) == 2 and all(isinstance(x, int) for x in wanted):
        wanted = wanted[0]
    if isinstance(wanted, int):
        if not 0 <= wanted < len(found):
            raise DriverError("not_found", f"no item {wanted}; there are {len(found)}")
        return wanted, found[wanted]
    if not isinstance(wanted, str):
        raise DriverError("bad_params", "item is a text, an index or [row, column]")
    by_text = [(number, item) for number, item in enumerate(found) if same(item.text, wanted)]
    found_matches = by_text or [
        (number, item)
        for number, item in enumerate(found)
        if same(item.name, wanted) or any(same(cell, wanted) for cell in item.columns)
    ]
    if not found_matches:
        raise DriverError("not_found", f"no item {wanted!r}", [item.text for item in found[:20]])
    if len(found_matches) > 1:
        raise DriverError(
            "ambiguous",
            f"{len(found_matches)} items match {wanted!r}; name one by its index",
            [number for number, _ in found_matches[:20]],
        )
    return found_matches[0]


# ---- finding a target -------------------------------------------------------------------- #


def describe(node: Node) -> dict[str, Any]:
    """A candidate in an `ambiguous` or `not_found` error."""
    return {"path": node.path, "ref": node.ref, "role": node.role, "text": text_of(node)}


def matches(node: Node, query: Mapping[str, Any]) -> bool:
    """Whether the node fits a query's role, name and text."""
    role, text, name = query.get("role"), query.get("text"), query.get("name")
    if role is not None and node.role != role:
        return False
    if name is not None and node.name != name:
        return False
    if text is not None and not (
        same(text_of(node), text) or same(accessible_name(node.obj), text)
    ):
        return False
    return True


def resolve(walk: Walk, target: Any) -> Node:
    """The one node `target` names: a ref, a path, or a query (`within`, `role`, `text`,
    `name`); a visible one wins over hidden ones of the same name."""
    if isinstance(target, str):
        if REF.match(target):
            found = [node for node in walk.nodes if node.ref == target]
            if not found:
                raise DriverError(
                    "not_found", f"{target} is gone (refs live as long as their control)"
                )
        else:
            found = [node for node in walk.nodes if node.path == target]
            if not found:
                last = target.rpartition("/")[2]
                near = [describe(node) for node in walk.nodes if node.name == last][:10]
                raise DriverError("not_found", f"no control at {target}", near or None)
    elif isinstance(target, dict):
        unknown = set(target) - {"within", "role", "text", "name"}
        if unknown or not target:
            raise DriverError("bad_params", "a query takes within, role, text and name")
        scope = resolve(walk, target["within"]) if "within" in target else None
        found = [
            node
            for node in walk.nodes
            if matches(node, target)
            and (scope is None or (node is not scope and node.within(scope)))
        ]
        if not found:
            raise DriverError("not_found", f"nothing matches {target}")
    else:
        raise DriverError("bad_params", "a target is a path, a ref or a query object")
    if len(found) > 1:
        shown = [node for node in found if visible(node)]
        objects = {address(node.obj) for node in shown}
        if len(objects) == 1:  # one action listed in several menus
            return shown[0]
        if len(shown) != 1:
            raise DriverError(
                "ambiguous", f"{len(found)} controls match", [describe(node) for node in found[:10]]
            )
        return shown[0]
    return found[0]
