# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Qt backend of the dispatcher: lookups, posted input, idle, events and shots."""

from __future__ import annotations

import sys
import threading
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol

from PySide6.QtCore import (
    QMessageLogContext,
    QPoint,
    QTimer,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtGui import QAction, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QMainWindow,
    QMenu,
    QWidget,
)

from ui_driver.adapter import App
from ui_driver.protocol import METHODS, DriverError
from ui_driver.qt import input as user
from ui_driver.qt.tree import (
    CLICKABLE,
    INTERACTIVE,
    Item,
    Node,
    Refs,
    Walk,
    address,
    control_of,
    describe,
    enabled,
    item_rect,
    menu_chain,
    path_of,
    pick_item,
    resolve,
    same,
    state_of,
    text_of,
    visible,
)
from ui_driver.server import Settle, number

NOISE = ("This plugin does not support", "Populating font family aliases")
"""Qt's offscreen platform says these about itself, not about the app."""
CHANGED_LIMIT = 40
"""Paths an action's `changed` lists; `changed_count` says how many there were."""
FIND_LIMIT = 50


class QtApp(App, Protocol):
    """What the Qt walk cannot know about the app it drives."""

    def info(self) -> Mapping[str, object]:
        """`hello`'s app facts: `app`, `version`, `gl`."""

    def role(self, widget: QWidget) -> str | None:
        """The app's role for a widget of its own (its 3D view), else None."""

    def items(self, widget: QWidget) -> Sequence[Item] | None:
        """The items of a canvas the walk cannot read (nodes, labels), else None."""

    def reset(self, args: Sequence[str] = ()) -> None:
        """A fresh window, as at start; `args` (the app's start arguments) replace the ones it
        started with."""

    # An app may also have `interactive`, a tuple of widget classes: `tree.INTERACTIVE` and the
    # groups and canvases of its own that count as one control; the tree's `control` follows it.


@dataclass
class Recorder:
    """Uncaught exceptions (Python, threads) and Qt's critical messages and warnings, from
    `install` to `uninstall`; each goes on to the hook it replaced."""

    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    _hooks: tuple[Any, ...] | None = None

    def install(self) -> None:
        """Starts recording: Python's, threads' and Qt's hooks point here."""
        previous_qt = qInstallMessageHandler(self._qt)
        self._hooks = (sys.excepthook, threading.excepthook, previous_qt)
        sys.excepthook = self._python
        threading.excepthook = self._thread

    def uninstall(self) -> None:
        """Puts the replaced hooks back."""
        if self._hooks is None:
            return
        sys.excepthook, threading.excepthook, previous_qt = self._hooks
        qInstallMessageHandler(previous_qt)
        self._hooks = None

    def _python(
        self, kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        self._error("exception", kind, error, trace)
        if self._hooks is not None:
            self._hooks[0](kind, error, trace)

    def _thread(self, args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            self._error("thread", args.exc_type, args.exc_value, args.exc_traceback)
        if self._hooks is not None:
            self._hooks[1](args)

    def _error(
        self,
        source: str,
        kind: type[BaseException],
        error: BaseException,
        trace: TracebackType | None,
    ) -> None:
        lines = traceback.format_exception(kind, error, trace)
        self.errors.append(
            {"source": source, "message": f"{kind.__name__}: {error}", "trace": lines[-4:]}
        )

    def _qt(self, kind: QtMsgType, context: QMessageLogContext, message: str) -> None:
        if not message.startswith(NOISE):
            if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                self.errors.append({"source": "qt", "message": message})
            elif kind == QtMsgType.QtWarningMsg:
                self.warnings.append(message)
        previous = self._hooks[2] if self._hooks is not None else None
        if previous is not None:
            previous(kind, context, message)
        else:
            print(message, file=sys.stderr)


@dataclass(frozen=True)
class Mark:
    """What the app showed when an action started."""

    failures: int
    errors: int
    warnings: int
    driver: int
    message: object
    modal: int | None
    popup: int | None
    shown: dict[str, tuple[object, ...]]


def _address(widget: QWidget | None) -> int | None:
    return None if widget is None else address(widget)


class QtBackend:
    """Drives the Qt widgets of `app`; every call on the GUI thread."""

    def __init__(self, app: QtApp, shots: Path) -> None:
        self.app = app
        self.shots = shots
        self.refs = Refs()
        self.steps = user.Steps()
        self.recorder = Recorder()
        self._shot_count = 0

    def start(self) -> QtBackend:
        """Records errors from now on."""
        self.recorder.install()
        return self

    def close(self) -> None:
        """Stops recording."""
        self.recorder.uninstall()

    def walk(self) -> Walk:
        """A fresh walk of every window, with the app's roles and items."""
        return Walk(
            self.refs,
            self.app.role,
            self.app.items,
            getattr(self.app, "interactive", INTERACTIVE),
        )

    # ---- Backend ----------------------------------------------------------------------- #

    def info(self) -> dict[str, Any]:
        """`hello`'s app, version, platform and GL, from the app's `info`."""
        return {"platform": QGuiApplication.platformName(), **self.app.info()}

    def methods(self) -> Sequence[str]:
        """Every method this backend answers."""
        return list(METHODS)

    def query(self, method: str, params: Mapping[str, Any]) -> Any:
        """Answers a method that changes nothing."""
        if method == "state":
            return self.state()
        if method == "tree":
            return self.tree(params)
        if method == "find":
            return self.find(params)
        if method == "items":
            return self.items(params)
        if method == "shot":
            return self.shot(params.get("target"))
        raise DriverError("unsupported", f"{method} is no lookup")

    def act(self, method: str, params: Mapping[str, Any]) -> Any:
        """Posts an action's input steps; the dispatcher then waits for idle."""
        if method == "reset":
            args = params.get("args", [])
            if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                raise DriverError("bad_params", "args is a list of start arguments")
            self.steps.post([lambda: self.app.reset(args)])
            return {}
        if method == "quit":
            self.steps.post([QApplication.closeAllWindows])
            return {}
        walk = self.walk()
        if method == "key" and params.get("target") is None:
            keys = params.get("keys")
            if not isinstance(keys, str):
                raise DriverError("bad_params", "key needs keys, a string like Ctrl+Z")
            self.steps.post(user.sequence(None, keys))
            return {}
        if "target" not in params:
            raise DriverError("bad_params", f"{method} needs a target")
        node = resolve(walk, params["target"])
        self.usable(node, method)
        steps = getattr(self, f"_{method}")(walk, node, params)
        self.steps.post(steps)
        return {"target": describe(node)}

    def mark(self) -> Mark:
        """What is true before an action, for its `events`."""
        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        return Mark(
            self.app.failures(),
            len(self.recorder.errors),
            len(self.recorder.warnings),
            len(self.steps.failures),
            self.app.state().get("message"),
            _address(modal),
            _address(popup),
            self.shown(),
        )

    def settle(self, mark: Mark) -> Settle:
        """Idle or not, what keeps it busy, and a modal or popup new since `mark`."""
        busy = [*self.app.busy(), *timers()]
        if self.steps.busy():
            busy.append("input")
        if self.steps.queued > 0:  # a menu or list our own next step goes into
            return Settle(False, tuple(busy))
        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        return Settle(
            not busy,
            tuple(busy),
            self.name(modal) if modal is not None and _address(modal) != mark.modal else None,
            self.name(popup) if popup is not None and _address(popup) != mark.popup else None,
        )

    def events(self, mark: Mark) -> dict[str, Any]:
        """Errors, warnings, modal, popup, message and changed paths since `mark`."""
        out: dict[str, Any] = {}
        errors = [*self.recorder.errors[mark.errors :]]
        errors += [
            {"source": "driver", "message": message}
            for message in self.steps.failures[mark.driver :]
        ]
        state = self.app.state()
        caught = self.app.failures() - mark.failures
        if caught > 0:
            errors.insert(
                0, {"source": "app", "count": caught, "message": str(state.get("message"))}
            )
        out["errors"] = errors
        out["warnings"] = self.recorder.warnings[mark.warnings :]
        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        out["modal"] = self.name(modal) if modal is not None else None
        out["popup"] = self.name(popup) if popup is not None else None
        message = state.get("message")
        out["message"] = message if message != mark.message else None
        now = self.shown()
        changed = sorted(
            key for key in now.keys() | mark.shown.keys() if now.get(key) != mark.shown.get(key)
        )
        out["changed"] = changed[:CHANGED_LIMIT]
        if len(changed) > CHANGED_LIMIT:
            out["changed_count"] = len(changed)
        return out

    def holds(self, condition: Mapping[str, Any]) -> bool:
        """Whether `wait`'s node condition holds: {"target": T, "state": {...}}."""
        if set(condition) - {"target", "state"} or "target" not in condition:
            raise DriverError("bad_params", 'a node state is {"target": T, "state": {...}}')
        wanted = condition.get("state", {})
        if not isinstance(wanted, dict):
            raise DriverError("bad_params", "state is an object")
        try:
            node = resolve(self.walk(), condition["target"])
        except DriverError as error:
            if error.code == "not_found":
                return wanted.get("exists") is False
            raise
        have = {**state_of(node), "exists": True, "text": text_of(node)}
        return all(have.get(key) == value for key, value in wanted.items())

    # ---- lookups ----------------------------------------------------------------------- #

    def name(self, widget: QWidget) -> str:
        """A widget's path, else its ref; a part (a combo's list, a spin box's line edit) is
        named by its control."""
        control = control_of(widget)
        return path_of(control) or self.refs.handle(control)

    def state(self) -> dict[str, Any]:
        """The app's state with busy, modal, popup and focus."""
        focus = QApplication.focusWidget()
        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        return {
            **self.app.state(),
            "busy": [*self.app.busy(), *timers()],
            "modal": None if modal is None else self.name(modal),
            "popup": None if popup is None else self.name(popup),
            "focus": None if focus is None else self.name(focus),
        }

    def tree(self, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The visible nodes (`all`: hidden ones too) from the roots or `root`."""
        all_nodes = bool(params.get("all", False))
        depth = params.get("depth")
        if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int)):
            raise DriverError("bad_params", "depth is a whole number")
        walk = self.walk()
        roots = [resolve(walk, params["root"])] if params.get("root") is not None else walk.roots
        return [
            walk.json(node, all_nodes=all_nodes, depth=depth)
            for node in roots
            if all_nodes or visible(node) or params.get("root") is not None
        ]

    def find(self, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Nodes matching text, role and name, in tree order, at most `FIND_LIMIT`."""
        text = params.get("text")
        walk = self.walk()
        scope = resolve(walk, params["within"]) if params.get("within") is not None else None
        out = []
        for node in walk.nodes:
            if not params.get("all") and not visible(node):
                continue
            if scope is not None and (node is scope or not node.within(scope)):
                continue
            if params.get("role") is not None and node.role != params["role"]:
                continue
            if params.get("name") is not None and node.name != params["name"]:
                continue
            if text is not None and not _holds_text(node, str(text)):
                continue
            found = walk.json(node, all_nodes=False, depth=0)
            del found["children"]
            out.append(found)
            if len(out) >= FIND_LIMIT:
                break
        return out

    def items(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """A view's rows, a combo's entries, a tab bar's tabs or a canvas's items."""
        walk = self.walk()
        node = resolve(walk, params.get("target"))
        found = walk.items_of(node)
        if found is None:
            raise DriverError(
                "not_interactive", f"{node.role} {node.path or node.ref} has no items"
            )
        start = int(number(params, "start", 0))
        count = int(number(params, "count", 100))
        summary = walk.summary(node) or {}
        return {
            "count": len(found),
            "current": summary.get("current"),
            "start": start,
            "rows": [
                item.json(start + offset)
                for offset, item in enumerate(found[start : start + count])
            ],
        }

    def shot(self, target: Any) -> str:
        """A PNG of the window or a node under `shots/`; its path."""
        self.shots.mkdir(parents=True, exist_ok=True)
        self._shot_count += 1
        if target in (None, "window", "screen"):
            window = main_window()
            if window is None:
                raise DriverError("not_found", "no window is open")
            image = screen(window) if target == "screen" else window.grab()
            label = str(target or "window")
        else:
            node = resolve(self.walk(), target)
            widget = node.widget or node.menu
            if widget is None:
                raise DriverError("not_interactive", "that node has no picture")
            image = widget.grab()
            label = (node.name or node.ref).replace("/", "_")
        path = self.shots / f"{self._shot_count:04d}-{label}.png"
        if not image.save(str(path)):
            raise DriverError("internal", f"could not write {path}")
        return str(path)

    def shown(self) -> dict[str, tuple[object, ...]]:
        """Every visible node's text and state, keyed by path (else ref)."""
        out: dict[str, tuple[object, ...]] = {}
        for node in self.walk().nodes:
            if isinstance(node.obj, QAction) or not visible(node):
                continue
            out[node.path or node.ref] = (
                text_of(node),
                tuple(sorted(state_of(node).items(), key=str)),
            )
        return out

    # ---- actions ----------------------------------------------------------------------- #

    def usable(self, node: Node, method: str) -> None:
        """Refuses what a user could not do: hidden, disabled, behind a modal, no control."""
        where = node.path or node.ref
        if not visible(node):
            raise DriverError("hidden", f"{where} is not on screen", describe(node))
        if not enabled(node):
            raise DriverError("disabled", f"{where} is disabled", describe(node))
        if node.role not in CLICKABLE:
            raise DriverError("not_interactive", f"{where} is a {node.role}, no control")
        modal = QApplication.activeModalWidget()
        widget = node.widget or node.menu
        if (
            modal is not None
            and widget is not None
            and not (widget is modal or modal.isAncestorOf(widget) or _popup_of(widget, modal))
        ):
            raise DriverError(
                "blocked_by_modal", f"{self.name(modal)} is open; act on it first", self.name(modal)
            )
        popup = QApplication.activePopupWidget()
        if (
            popup is not None
            and widget is not None
            and not (widget is popup or popup.isAncestorOf(widget) or isinstance(widget, QMenu))
        ):
            popup.close()  # a click outside a popup closes it first, as on screen

    def _click(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        button = user.button_of(params.get("button"))
        modifiers = user.modifiers_of(params.get("modifiers"))
        obj = node.obj
        if isinstance(obj, QAction):
            return self._menu_action(node, obj, modifiers)
        if isinstance(obj, QMenu) and node.role == "menu" and menu_chain(obj) is not None:
            chain = menu_chain(obj)
            assert chain is not None
            return user.open_menus(chain)
        if params.get("item") is not None:
            widget, point = self._item_point(walk, node, params["item"])
        else:
            widget, point = into(obj, user.point_of(params.get("at"), obj))
        return [user.click(widget, point, button, modifiers, bool(params.get("double")))]

    def _menu_action(self, node: Node, action: QAction, modifiers: Any) -> list[user.Step]:
        menu = node.menu
        assert menu is not None
        steps: list[user.Step] = []
        if not menu.isVisible():
            chain = menu_chain(menu)
            if chain is None:
                raise DriverError("hidden", f"{node.path or node.ref}: its menu is not open")
            steps += user.open_menus(chain)
        steps.append(user.trigger(menu, action, modifiers))
        return steps

    def _item_point(self, walk: Walk, node: Node, wanted: Any) -> tuple[QWidget, QPoint]:
        found = walk.items_of(node)
        if found is None:
            raise DriverError("not_interactive", f"{node.path or node.ref} has no items")
        _, item = pick_item(found, wanted)
        if not item.enabled:
            raise DriverError("disabled", f"item {item.text!r} is disabled")
        widget = item.widget or node.widget
        assert widget is not None
        return widget, item_rect(item).center()

    def _type(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        text = params.get("text")
        if not isinstance(text, str):
            raise DriverError("bad_params", "type needs text")
        widget = node.widget
        if widget is None or node.role not in ("field", "number", "choice"):
            raise DriverError(
                "not_interactive", f"{node.role} {node.path or node.ref} takes no text"
            )
        if node.role == "choice" and not widget.isEditable():  # type: ignore[attr-defined]
            raise DriverError("not_interactive", "this choice is not editable: select an item")
        return user.typed(widget, text, bool(params.get("replace")), bool(params.get("submit")))

    def _key(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        keys = params.get("keys")
        if not isinstance(keys, str):
            raise DriverError("bad_params", "key needs keys, a string like Ctrl+Z")
        if node.widget is None:
            raise DriverError("not_interactive", "keys go to a control, not an action")
        return user.sequence(node.widget, keys)

    def _select(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        if "item" not in params:
            raise DriverError("bad_params", "select needs an item")
        obj = node.obj
        found = walk.items_of(node)
        if found is None:
            raise DriverError(
                "not_interactive", f"{node.role} {node.path or node.ref} has no items"
            )
        row, item = pick_item(found, params["item"])
        if not item.enabled:
            raise DriverError("disabled", f"item {item.text!r} is disabled")
        if isinstance(obj, QComboBox):
            return user.choose(obj, row)
        modifiers = user.modifiers_of(params.get("modifiers"))
        widget = item.widget or node.widget
        assert widget is not None
        point = item_rect(item).center()
        return [user.click(widget, point, user.button_of(None), modifiers)]

    def _drag(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        widget = node.widget
        if widget is None:
            raise DriverError("not_interactive", "drag on a control")
        start = self._end(walk, node, params.get("from"))
        end = self._end(walk, node, params.get("to"))
        receiver, _ = into(widget, widget.rect().center())
        first = receiver.mapFromGlobal(start)
        last = receiver.mapFromGlobal(end)
        steps = int(number(params, "steps", 8))
        return user.drag(
            receiver,
            user.line(first, last, steps),
            user.button_of(params.get("button")),
            user.modifiers_of(params.get("modifiers")),
        )

    def _end(self, walk: Walk, node: Node, end: Any) -> QPoint:
        """A drag's end in global pixels: [x, y] in the target, {"item": ...} of the target, or
        another target ({"target": T, "at": [x, y]} or its path)."""
        widget = node.widget
        assert widget is not None
        if end is None:
            raise DriverError("bad_params", "drag needs from and to")
        if isinstance(end, list | tuple):
            return widget.mapToGlobal(user.point_of(end, widget))
        if isinstance(end, dict) and "item" in end:
            item_widget, point = self._item_point(walk, node, end["item"])
            return item_widget.mapToGlobal(point)
        other_target = end.get("target") if isinstance(end, dict) else end
        other = resolve(walk, other_target)
        other_widget = other.widget
        if other_widget is None:
            raise DriverError("not_interactive", "a drag ends on a control")
        at = end.get("at") if isinstance(end, dict) else None
        return other_widget.mapToGlobal(user.point_of(at, other_widget))

    def _scroll(self, walk: Walk, node: Node, params: Mapping[str, Any]) -> list[user.Step]:
        widget = node.widget
        if widget is None:
            raise DriverError("not_interactive", "scroll a control")
        receiver, point = into(widget, user.point_of(params.get("at"), widget))
        modifiers = user.modifiers_of(params.get("modifiers"))
        return [user.wheel(receiver, point, params.get("delta", -120), modifiers)]


def _holds_text(node: Node, text: str) -> bool:
    wanted = text.casefold()
    obj = node.obj
    for have in (text_of(node), node.name, obj.toolTip() if hasattr(obj, "toolTip") else None):
        if have and wanted in have.casefold():
            return True
    return same(node.role, text)


def _popup_of(widget: QWidget, modal: QWidget) -> bool:
    """A menu or combo list opened from inside the modal."""
    owner = widget.parentWidget()
    while owner is not None:
        if owner is modal:
            return True
        owner = owner.parentWidget()
    return False


def into(widget: QWidget, point: QPoint) -> tuple[QWidget, QPoint]:
    """Where a click at `point` lands: a scroll area's viewport, a tab bar or the widget."""
    if isinstance(widget, QAbstractScrollArea):
        viewport = widget.viewport()
        inner = viewport.mapFrom(widget, point)
        if viewport.rect().contains(inner):
            return viewport, inner
    return widget, point


def timers() -> list[str]:
    """Single-shot timers running under any window or the application: debounces and
    deferred syncs the app has yet to run."""
    seen: set[int] = set()
    out = []
    owners: list[Any] = [*QApplication.topLevelWidgets(), QApplication.instance()]
    for owner in owners:
        if owner is None:
            continue
        for timer in owner.findChildren(QTimer):
            if timer.isSingleShot() and timer.isActive() and id(timer) not in seen:
                seen.add(id(timer))
                parent = timer.parent()
                out.append(f"timer {timer.objectName() or type(parent).__name__}")
    return out


def main_window() -> QWidget | None:
    """The window a shot of "window" takes: the active main window, else the first shown
    main window, else the active or first shown window."""
    active = QApplication.activeWindow()
    shown = [widget for widget in QApplication.topLevelWidgets() if widget.isVisible()]
    mains = [widget for widget in shown if isinstance(widget, QMainWindow)]
    if isinstance(active, QMainWindow):
        return active
    if mains:
        return mains[0]
    return active if active is not None else (shown[0] if shown else None)


def screen(window: QWidget) -> QPixmap:
    """`window` with every other open window (dialogs, menus, popups) painted where it shows:
    an offscreen grab leaves them out."""
    image = window.grab()
    origin = window.mapToGlobal(QPoint(0, 0))
    painter = QPainter(image)
    for other in QApplication.topLevelWidgets():
        if other is not window and other.isVisible():
            painter.drawPixmap(other.mapToGlobal(QPoint(0, 0)) - origin, other.grab())
    painter.end()
    return image
