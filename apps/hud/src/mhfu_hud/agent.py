# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`hud --agent DIR`: the window with no screen, served to `ui-driver` on DIR's socket.

pygame draws pixels, so the tree is the window's state plus the regions its layouts mark
(`regions.py`): `<tab>/<panel>` nodes holding `<tab>/<panel>/<kind>[.<key>]` leaves. `click`
and `key` post pygame events into the loop's queue, so a click takes the road a mouse click
takes; `type`, `select`, `drag`, `scroll` and `items` are not served. The transport thread
hands each request to the loop, which answers them once per frame (`FramePump`).
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import CancelledError, Future, wait
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, TypeVar

import pygame
from mhfu.checkout import outside_repos
from ui_driver.protocol import DriverError
from ui_driver.server import Dispatcher, Gone, Settle, Transcript
from ui_driver.transport import Served, Session

from .app import _HELP, WINDOW_TITLE, HUDApp
from .regions import Region

Result = TypeVar("Result")

SERVED = ("hello", "state", "tree", "find", "click", "key", "shot", "wait", "reset", "quit")
"""The methods the HUD answers; the rest of protocol 1 is `unsupported`."""
CHECK = 0.05
"""Seconds between two looks at whether the loop ended while a call waits."""
CHANGED_LIMIT = 40
FIND_LIMIT = 50
INPUT = (pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION)
MODIFIERS = {
    "ctrl": pygame.KMOD_CTRL,
    "control": pygame.KMOD_CTRL,
    "shift": pygame.KMOD_SHIFT,
    "alt": pygame.KMOD_ALT,
    "meta": pygame.KMOD_META,
    "cmd": pygame.KMOD_META,
}
KEY_ALIASES = {
    "esc": "escape",
    "enter": "return",
    "pgup": "page up",
    "pgdn": "page down",
    "pgdown": "page down",
    "del": "delete",
    "plus": "+",
    "minus": "-",
    "equal": "=",
    "equals": "=",
    "comma": ",",
    "period": ".",
    "lbracket": "[",
    "rbracket": "]",
}


class FramePump:
    """Runs calls on the thread that drains it once per frame; for a call from another thread,
    the call waits for the next frame."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[tuple[Callable[[], Any], Future[Any]]] = queue.SimpleQueue()
        self._gone = threading.Event()
        self._loop: int | None = None

    def drain(self) -> None:
        """Runs the calls waiting; the loop calls it at the start of each frame."""
        self._loop = threading.get_ident()
        while True:
            try:
                call, future = self._jobs.get_nowait()
            except queue.Empty:
                return
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(call())
            except BaseException as error:  # handed to the waiting thread
                future.set_exception(error)

    def stop(self) -> None:
        """The loop ended: waiting calls, and later ones, raise `Gone`."""
        self._gone.set()
        while True:
            try:
                _, future = self._jobs.get_nowait()
            except queue.Empty:
                return
            future.cancel()

    def run(self, call: Callable[[], Result], timeout: float) -> Result:
        """`call()` in the loop, waited for up to `timeout` seconds."""
        if threading.get_ident() == self._loop:
            return call()
        if self._gone.is_set():
            raise Gone()
        future: Future[Result] = Future()
        self._jobs.put((call, future))
        deadline = time.monotonic() + timeout
        while not future.done():
            left = deadline - time.monotonic()
            if self._gone.is_set() or left <= 0:
                future.cancel()
                if self._gone.is_set():
                    raise Gone()
                raise DriverError(
                    "timeout", f"the HUD did not answer in {timeout:g} s: its loop is busy"
                )
            wait([future], timeout=min(CHECK, left))
        try:
            return future.result()
        except CancelledError:  # `stop` dropped it unrun
            raise Gone() from None

    def pause(self, seconds: float) -> None:
        """Waits, on the caller's thread."""
        time.sleep(seconds)


@dataclass(frozen=True)
class Node:
    """A tree node: a panel (its region when it has one) or a leaf region."""

    path: str
    name: str
    role: str
    label: str | None
    state: Mapping[str, Any]
    rect: pygame.Rect | None
    clickable: bool = False
    children: list[Node] = field(default_factory=list)

    def within(self, scope: Node) -> bool:
        """Whether `scope` holds this node."""
        return self.path.startswith(scope.path + "/")


@dataclass(frozen=True)
class Mark:
    """What the window showed when an action started."""

    failures: int
    message: str
    modal: str | None
    shown: dict[str, tuple[object, ...]]


def key_event(chord: str) -> tuple[int, int, str]:
    """A chord like `Ctrl+Shift+Z`, `Return` or `Shift++` as pygame's key, modifier mask and
    character; `bad_params` for one it does not know."""
    parts = ["+"] if chord == "+" else chord.split("+")
    if chord.endswith("++") and chord != "+":
        parts = [*chord[:-2].split("+"), "+"]
    mask = 0
    for word in parts[:-1]:
        if word.lower() not in MODIFIERS:
            raise DriverError(
                "bad_params", f"{word!r} in {chord!r} is no modifier", sorted(MODIFIERS)
            )
        mask |= MODIFIERS[word.lower()]
    name = parts[-1]
    try:
        key = pygame.key.key_code(KEY_ALIASES.get(name.lower(), name))
    except ValueError:
        raise DriverError("bad_params", f"{name!r} in {chord!r} is no key") from None
    return key, mask, name if len(name) == 1 else ""


def _flat(region: Region) -> dict[str, object]:
    return {"enabled": True, "visible": True, **region.state}


class HudBackend:
    """Drives `app` through its queue and its regions; every call on the loop's thread."""

    def __init__(self, app: HUDApp, shots: Path) -> None:
        self.app = app
        self.shots = shots
        self._shot_count = 0

    # ---- Backend ----------------------------------------------------------------------- #

    def info(self) -> dict[str, Any]:
        """`hello`'s app, version, platform and GL."""
        return {
            "app": "hud",
            "version": metadata.version("mhfu-hud"),
            "platform": f"pygame-{pygame.display.get_driver()}",
            "gl": None,
        }

    def methods(self) -> Sequence[str]:
        """Every method this backend answers."""
        return SERVED

    def query(self, method: str, params: Mapping[str, Any]) -> Any:
        """Answers a method that changes nothing."""
        lookups: dict[str, Callable[[], Any]] = {
            "state": self.state,
            "tree": lambda: self.tree(params),
            "find": lambda: self.find(params),
            "shot": lambda: self.shot(params.get("target")),
        }
        if method not in lookups:
            raise DriverError("unsupported", f"{method} is no lookup")
        return lookups[method]()

    def act(self, method: str, params: Mapping[str, Any]) -> Any:
        """Posts an action's events (or resets, or ends the loop)."""
        if method == "quit":
            self.app.running = False
            return {}
        if method == "reset":
            if params.get("args"):
                raise DriverError("bad_params", "the HUD takes no start arguments")
            self.app.reset()
            return {}
        if method == "key":
            return self.key(params)
        return self.click(params)

    def mark(self) -> Mark:
        """What is true before an action, for its `events`."""
        return Mark(
            len(self.app.failures),
            self.app.reader.snapshot.status_text,
            self._modal(),
            self.shown(),
        )

    def settle(self, mark: Mark) -> Settle:
        """Idle once the posted input is handled; the help overlay is a modal."""
        busy = ["input"] if pygame.event.peek(list(INPUT)) else []
        modal = self._modal()
        return Settle(not busy, tuple(busy), modal if modal != mark.modal else None)

    def events(self, mark: Mark) -> dict[str, Any]:
        """Errors, modal, message and changed paths since `mark`."""
        errors = [{"source": "app", "message": text} for text in self.app.failures[mark.failures :]]
        message = self.app.reader.snapshot.status_text
        now = self.shown()
        changed = sorted(
            key for key in now.keys() | mark.shown.keys() if now.get(key) != mark.shown.get(key)
        )
        return {
            "errors": errors,
            "warnings": [],
            "modal": self._modal(),
            "popup": None,
            "message": message if message != mark.message else None,
            "changed": changed[:CHANGED_LIMIT],
            **({"changed_count": len(changed)} if len(changed) > CHANGED_LIMIT else {}),
        }

    def holds(self, condition: Mapping[str, Any]) -> bool:
        """Whether `wait`'s node condition holds: {"target": T, "state": {...}}."""
        target, wanted = node_condition(condition)
        try:
            node = self.resolve(target)
        except DriverError as error:
            if error.code != "not_found":
                raise
            return wanted.get("exists") is False
        have = {**node.state, "exists": True, "text": node.label}
        return all(have.get(key) == value for key, value in wanted.items())

    # ---- the tree ---------------------------------------------------------------------- #

    def nodes(self) -> list[Node]:
        """The window, its tab and the panels and regions of the last frame."""
        regions = self.app.regions()
        tab = self.app.tab
        panels: dict[str, Node] = {}
        for region in regions:
            _, panel, kind = region.name.split("/", 2)
            path = f"{tab}/{panel}"
            if path not in panels:
                panels[path] = Node(path, panel, "panel", None, {}, None)
            if kind == "panel":
                panels[path] = Node(
                    path, panel, region.role, region.label, _flat(region), region.rect, False
                )
        for region in regions:
            _, panel, kind = region.name.split("/", 2)
            if kind != "panel":
                leaf = Node(
                    region.name,
                    kind,
                    region.role,
                    region.label,
                    _flat(region),
                    region.rect,
                    region.clickable,
                )
                panels[f"{tab}/{panel}"].children.append(leaf)
        page = Node(tab, tab, "page", None, {"enabled": True, "visible": True}, None)
        page.children.extend(panels.values())
        width, height = self.app.screen.get_size()
        window = Node(
            "hud",
            "hud",
            "window",
            WINDOW_TITLE,
            {"enabled": True, "visible": True, "tab": tab, "help": self.app.show_help},
            pygame.Rect(0, 0, width, height),
        )
        window.children.append(page)
        return [window]

    def walk(self) -> list[Node]:
        """Every node, depth first."""
        out: list[Node] = []

        def visit(node: Node) -> None:
            out.append(node)
            for child in node.children:
                visit(child)

        for root in self.nodes():
            visit(root)
        return out

    def geometry(self, node: Node) -> list[int] | None:
        """[x, y, width, height] in window pixels; the window's own is its size."""
        if node.rect is None:
            return None
        if node.path == "hud":
            return [0, 0, node.rect.w, node.rect.h]
        left, top = self.app.to_window(node.rect.topleft)
        right, bottom = self.app.to_window(node.rect.bottomright)
        return [left, top, right - left, bottom - top]

    def json(self, node: Node, depth: int | None) -> dict[str, Any]:
        """The node as `tree` gives it, children `depth` levels down."""
        state = {"enabled": True, "visible": True, **node.state}
        out: dict[str, Any] = {
            "path": node.path,
            "ref": None,
            "name": node.name,
            "role": node.role,
            "class": "Region" if node.rect is not None else "Group",
            "text": node.label,
            "accessible_name": None,
            "tip": None,
            "state": state,
            "geometry": self.geometry(node),
            "children": [],
        }
        if depth is None or depth > 0:
            deeper = None if depth is None else depth - 1
            out["children"] = [self.json(child, deeper) for child in node.children]
        return out

    def resolve(self, target: Any) -> Node:
        """The one node `target` names: a path or a query (`within`, `role`, `text`, `name`)."""
        nodes = self.walk()
        if isinstance(target, str):
            found = [node for node in nodes if node.path == target]
            if not found:
                last = target.rpartition("/")[2]
                near = [describe(node) for node in nodes if node.name == last][:10]
                raise DriverError("not_found", f"no region at {target}", near or None)
        elif isinstance(target, dict):
            unknown = set(target) - {"within", "role", "text", "name"}
            if unknown or not target:
                raise DriverError("bad_params", "a query takes within, role, text and name")
            scope = self.resolve(target["within"]) if "within" in target else None
            found = [
                node
                for node in nodes
                if matches(node, target) and (scope is None or node.within(scope))
            ]
            if not found:
                raise DriverError("not_found", f"nothing matches {target}")
        else:
            raise DriverError("bad_params", "a target is a path or a query object")
        if len(found) > 1:
            raise DriverError(
                "ambiguous", f"{len(found)} regions match", [describe(node) for node in found[:10]]
            )
        return found[0]

    def shown(self) -> dict[str, tuple[object, ...]]:
        """Every node's text and state, keyed by path."""
        return {
            node.path: (node.label, tuple(sorted(node.state.items(), key=str)))
            for node in self.walk()
            if node.path != "hud"
        }

    def _modal(self) -> str | None:
        return f"{self.app.tab}/help/page" if self.app.show_help else None

    # ---- lookups ----------------------------------------------------------------------- #

    def state(self) -> dict[str, Any]:
        """The window's state: tab, context, forced layout, help, writer."""
        app = self.app
        snap = app.reader.snapshot
        status = app.writer.status if app.writer else None
        return {
            "workspace": app.tab,
            "document": None,
            "message": snap.status_text,
            "hint": "",
            "next_steps": [],
            "findings": [{"level": "error", "message": text} for text in app.failures],
            "shortcuts": [
                {"where": "hud", "keys": keys, "does": does} for keys, does in _HELP if keys
            ],
            "context": app._context(snap).value,
            "forced": None if app.forced is None else app.forced.value,
            "help": app.show_help,
            "connected": snap.connected,
            "writing": None if status is None else status.enabled,
            "staged": 0 if status is None else len(status.staged),
            "busy": ["input"] if pygame.event.peek(list(INPUT)) else [],
            "modal": self._modal(),
            "popup": None,
            "focus": None,
        }

    def tree(self, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The window from the root, or from `root`, `depth` levels down."""
        depth = params.get("depth")
        if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int)):
            raise DriverError("bad_params", "depth is a whole number")
        roots = [self.resolve(params["root"])] if params.get("root") is not None else self.nodes()
        return [self.json(node, depth) for node in roots]

    def find(self, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Nodes matching text (a part of the label or name), role and name, in tree order, at
        most `FIND_LIMIT`, optionally only inside `within`."""
        scope = self.resolve(params["within"]) if params.get("within") is not None else None
        exact = {key: params[key] for key in ("role", "name") if params.get(key) is not None}
        word = str(params.get("text", "")).casefold()
        found = [
            node
            for node in self.walk()
            if matches(node, exact)
            and word in f"{node.label} {node.name}".casefold()
            and (scope is None or node.within(scope))
        ]
        out = []
        for node in found[:FIND_LIMIT]:
            shown = self.json(node, 0)
            del shown["children"]
            out.append(shown)
        return out

    def shot(self, target: Any) -> str:
        """A PNG of the canvas, or of one region, under `shots/`; its path."""
        self.shots.mkdir(parents=True, exist_ok=True)
        self._shot_count += 1
        canvas = self.app.canvas
        if target in (None, "window", "screen", "canvas"):
            picture, label = canvas, str(target or "canvas")
        else:
            node = self.resolve(target)
            if node.rect is None:
                raise DriverError("not_interactive", "that node has no picture")
            picture = canvas.subsurface(node.rect.clip(canvas.get_rect()))
            label = node.path.replace("/", "_")
        path = self.shots / f"{self._shot_count:04d}-{label}.png"
        pygame.image.save(picture, str(path))
        return str(path)

    # ---- actions ----------------------------------------------------------------------- #

    def key(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """Posts each chord of `keys` as a key down and a key up."""
        keys = params.get("keys")
        if not isinstance(keys, str) or not keys.strip():
            raise DriverError("bad_params", "key needs keys, a string like Ctrl+Z")
        if params.get("target") is not None:
            self.resolve(params["target"])
        chords = [key_event(chord) for chord in keys.split()]
        for key, mask, char in chords:
            fields = {"key": key, "mod": mask, "unicode": char, "scancode": 0}
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, fields))
            pygame.event.post(pygame.event.Event(pygame.KEYUP, fields))
        return {"keys": keys}

    def click(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """Posts a mouse move and a left click on a region: its centre, or `at` inside it."""
        if params.get("target") is None:
            raise DriverError("bad_params", "click needs a target")
        if params.get("item") is not None:
            raise DriverError("bad_params", "the HUD has no items: name the region")
        if params.get("button") not in (None, "left"):
            raise DriverError("unsupported", "the HUD takes the left button only")
        node = self.resolve(params["target"])
        where = node.path
        if node.rect is None:
            raise DriverError("not_interactive", f"{where} is a group, no control")
        modal = self._modal()
        if modal is not None and node.path != modal:
            raise DriverError("blocked_by_modal", f"{modal} is open; close it first", modal)
        at = params.get("at")
        if at is None:
            if not node.clickable:
                raise DriverError(
                    "not_interactive",
                    f"{where} is a {node.role}, no control; click a point `at` in it",
                )
            point = self.app.landing(node.path)
            if point is None:
                raise DriverError(
                    "hidden", f"{where} is covered by another region; a user could not click it"
                )
        else:
            point = self._inside(node, at)
        position = self.app.to_window(point)
        for _ in range(2 if params.get("double") else 1):
            pygame.event.post(
                pygame.event.Event(pygame.MOUSEMOTION, pos=position, rel=(0, 0), buttons=(0, 0, 0))
            )
            for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                pygame.event.post(pygame.event.Event(kind, pos=position, button=1))
        return {"target": describe(node), "at": list(position)}

    @staticmethod
    def _inside(node: Node, at: Any) -> tuple[int, int]:
        """`at` ([x, y] from the node's corner) as a canvas point inside it."""
        rect = node.rect
        assert rect is not None
        numbers = (int, float)
        if not (
            isinstance(at, list | tuple)
            and len(at) == 2
            and all(isinstance(part, numbers) and not isinstance(part, bool) for part in at)
        ):
            raise DriverError("bad_params", "at is [x, y] inside the target")
        point = (rect.x + int(at[0]), rect.y + int(at[1]))
        if not rect.collidepoint(point):
            raise DriverError("bad_params", f"{at} is outside {node.path} ({rect.w}x{rect.h})")
        return point


def node_condition(condition: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    """The target and wanted state of a `wait` node condition; `bad_params` for a malformed one."""
    shape = 'a node state is {"target": T, "state": {...}}'
    if "target" not in condition or not set(condition) <= {"target", "state"}:
        raise DriverError("bad_params", shape)
    wanted = condition.get("state", {})
    if not isinstance(wanted, dict):
        raise DriverError("bad_params", shape)
    return condition["target"], wanted


def describe(node: Node) -> dict[str, Any]:
    """A candidate in an `ambiguous` or `not_found` error, and a click's target."""
    return {"path": node.path, "ref": None, "role": node.role, "text": node.label}


def matches(node: Node, query: Mapping[str, Any]) -> bool:
    """Whether the node has the query's role and name and a label equal to its text (case
    folded); keys it does not know, `within` among them, are for the caller."""
    have = {"role": node.role, "name": node.name, "text": (node.label or "").casefold()}
    wanted = {key: value for key, value in query.items() if key in have and value is not None}
    wanted = {
        key: str(value).casefold() if key == "text" else value for key, value in wanted.items()
    }
    return all(have[key] == value for key, value in wanted.items())


class Driven:
    """The dispatcher over `app`: hand `handle` to a socket or call it from another thread
    while `run` owns the loop."""

    def __init__(self, app: HUDApp, session: Session) -> None:
        self.app = app
        self.pump = FramePump()
        self.backend = HudBackend(app, session.shots)
        self.dispatcher = Dispatcher(self.backend, self.pump, Transcript(session.transcript))

    @property
    def handle(self) -> Callable[[str], str]:
        return self.dispatcher.handle

    def run(self) -> None:
        """Frames until the window closes (a `quit`, ESC); then calls waiting get `Gone`."""
        try:
            self.app.run(before_frame=self.pump.drain, keep_going=True)
        finally:
            self.pump.stop()


def start(root: Path) -> Session:
    """Session directory `root` made (never inside a repository), SDL on its dummy driver
    whatever the environment says, stderr in `stderr.log`."""
    os.environ["SDL_VIDEODRIVER"] = "dummy"
    session = Session(outside_repos(root)).create()
    log = session.stderr.open("a", encoding="utf-8", buffering=1)
    os.dup2(log.fileno(), sys.stderr.fileno())
    sys.stderr = log
    return session


def serve(app: HUDApp, session: Session) -> int:
    """`app` served on `session`'s socket until it closes."""
    driven = Driven(app, session)
    served = Served(session, driven.handle).start("hud")
    try:
        driven.run()
    finally:
        served.close()
        pygame.quit()
    return 0
