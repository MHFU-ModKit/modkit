# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`studio open --agent DIR`: the window offscreen, served to `ui-driver` on DIR's socket."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from PySide6.QtCore import QRect, QRectF, QSettings
from PySide6.QtWidgets import QGraphicsView, QMenuBar, QWidget
from ui_driver.outdir import outside_repos
from ui_driver.qt import offscreen
from ui_driver.qt.serve import serve
from ui_driver.qt.tree import Item
from ui_driver.transport import Session

from mhfu_studio.cli import parser
from mhfu_studio.shell import places
from mhfu_studio.shell.overlay import Recorder
from mhfu_studio.shell.studio import doc_name
from mhfu_studio.ui import about
from mhfu_studio.ui.app import application, build
from mhfu_studio.ui.kit import INTERACTIVE
from mhfu_studio.ui.window import Window

LABEL_SIZE = 9
"""Pixels round a 3D view label's anchor that a click on the label hits."""


@runtime_checkable
class NodeCanvas(Protocol):
    """A NodeGraphQt canvas (the monster's `node_graph.GraphView`): its nodes by id."""

    @property
    def viewer(self) -> Any: ...

    def sizes(self) -> dict[str, tuple[float, float]]: ...

    def node_rect(self, node: str) -> QRectF | None: ...


@runtime_checkable
class PairCanvas(Protocol):
    """The Actions canvas (the monster's `handoffs.GraphView`): a node per (main, sub) pair,
    each with its scene `rect()` and the `node.lines` it shows."""

    nodes: Mapping[tuple[int, int], Any]


def start_args(args: Sequence[str]) -> argparse.Namespace:
    """`studio open ARGS` parsed: `path`, `workspace`, `size`; ValueError when it does not."""
    try:
        return parser().parse_args(["open", *args])
    except SystemExit:
        raise ValueError(f"studio open does not take {' '.join(args)}") from None


def opener(settings: QSettings) -> Callable[[argparse.Namespace], Window]:
    """The window as `studio open` makes it, shown, each time on cleared `settings` (no recent
    documents)."""

    def make(start: argparse.Namespace) -> Window:
        settings.clear()
        window = build(start.path, start.workspace, start.size, settings)
        window.show()
        return window

    return make


class StudioApp:
    """`ui_driver.qt.backend.QtApp` over the window `make` builds; `reset` builds it anew."""

    #: what the tree marks `control`: Qt's controls and the studio's groups and canvases
    interactive = INTERACTIVE

    def __init__(
        self, make: Callable[[argparse.Namespace], Window], start: argparse.Namespace
    ) -> None:
        self.make = make
        self.start = start
        self.window = make(start)

    # ---- ui_driver.adapter.App ---------------------------------------------------------- #

    def busy(self) -> list[str]:
        return self.window.studio.busy()

    def failures(self) -> int:
        return self.window.studio.failures

    def state(self) -> Mapping[str, object]:
        studio = self.window.studio
        workspace = studio.active
        doc = workspace.document
        bar = self.window.findChild(QMenuBar)
        document = None
        if doc is not None:
            path = None if doc.path is None else str(doc.path)
            document = {"name": doc_name(workspace), "path": path, "dirty": doc.dirty}
        return {
            "workspace": workspace.name,
            "document": document,
            "message": studio.message,
            "hint": workspace.hint(),
            "next_steps": [
                {"text": step.text, "done": step.done, "key": step.key}
                for step in workspace.next_steps()
            ],
            "findings": [
                {"level": got.level, "code": got.code, "message": got.message, "where": got.where}
                for got in studio.findings.found
            ],
            "shortcuts": [
                {"where": where, "keys": keys, "does": does}
                for where, keys, does in about.rows(studio, bar.actions() if bar else [])
            ],
        }

    def reset(self, args: Sequence[str] = ()) -> None:
        start = start_args(args) if args else self.start
        old = self.window
        old.studio.ask_discard = None  # a reset drops unsaved edits without a question
        old.close()
        old.deleteLater()
        self.window = self.make(start)

    # ---- ui_driver.qt.backend.QtApp ----------------------------------------------------- #

    def info(self) -> Mapping[str, object]:
        renderer = self.window.studio.renderer or None
        return {"app": "studio", "version": metadata.version("mhfu-studio"), "gl": renderer}

    def role(self, widget: QWidget) -> str | None:
        return "view" if widget is self.window.view else None

    def items(self, widget: QWidget) -> Sequence[Item] | None:
        if widget is self.window.view:
            return self._labels(widget)
        if isinstance(widget, QGraphicsView) and isinstance(widget, PairCanvas):
            return [
                Item(f"{main}.{sub}", " ".join(node.node.lines[:1]), *_drawn(widget, node.rect()))
                for (main, sub), node in widget.nodes.items()
            ]
        graph = _graph_of(widget)
        if graph is None:
            return None
        rects = {node_id: graph.node_rect(node_id) for node_id in graph.sizes()}
        return [
            Item(node_id, node_id, *_drawn(graph.viewer, rect))
            for node_id, rect in rects.items()
            if rect is not None
        ]

    def _labels(self, view: QWidget) -> list[Item]:
        """The 3D view's text labels where its overlay draws them."""
        workspace = self.window.studio.active
        if workspace.viewport is None:
            return []
        recorder = Recorder((view.width(), view.height()))
        workspace.paint(recorder)
        half = LABEL_SIZE // 2
        out = []
        for kind, point, text, *_ in recorder.calls:
            if kind == "text":
                left, top = round(point[0]) - half, round(point[1]) - half
                out.append(Item(text, text, QRect(left, top, LABEL_SIZE, LABEL_SIZE)))
        return out


def _drawn(view: QGraphicsView | Any, scene_rect: QRectF) -> tuple[QRect, QWidget]:
    """Where `view` draws `scene_rect`, and the viewport whose pixels those are."""
    drawn: QRect = view.mapFromScene(scene_rect).boundingRect()
    return drawn, view.viewport()


def _graph_of(widget: QWidget) -> NodeCanvas | None:
    """The node graph whose viewer `widget` is."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, NodeCanvas):
            return parent if parent.viewer is widget else None
        parent = parent.parentWidget()
    return None


def confine(root: Path) -> None:
    """Places from the environment only, no guess finding the user's; the folders of
    `places.SAVES`, unless the environment names them, in session directory `root`, so a save
    never lands in the checkout or the user's documents."""
    places.GUESS_FROM = root
    for place in places.SAVES:
        os.environ.setdefault(place.env, str(root / place.key))


def main(root: Path, start: argparse.Namespace) -> int:
    """Serves the window `studio open` would show on session directory `root`, offscreen
    whatever the environment says, until it closes."""
    offscreen()
    root = outside_repos(root)
    session = Session(root).create()
    log = session.stderr.open("a", encoding="utf-8", buffering=1)
    os.dup2(log.fileno(), sys.stderr.fileno())  # Qt's and GL's own lines too
    sys.stderr = log
    confine(root)
    app = application()
    settings = QSettings(str(session.settings), QSettings.Format.IniFormat)
    studio_app = StudioApp(opener(settings), start)
    driven, served = serve(studio_app, root, "studio")
    try:
        return int(app.exec())
    finally:
        served.close()
        driven.close()
