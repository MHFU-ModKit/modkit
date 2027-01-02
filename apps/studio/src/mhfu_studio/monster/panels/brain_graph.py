# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's graph pane: one scope of a routine as a tree of nodes (`GraphView(tree=True)`).

`monster/brain_graph.py` plans and places a scope; the pane draws it at the sizes the canvas
measured and tells the user's intents. What the game and the edits add (flags, Follow's marks,
Count's badges, findings) is read from the workspace on every `sync`. It changes nothing: the edits
are the code's (`panels/brain_code.py`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import TYPE_CHECKING

from mhfu_ai_script import graph as script_graph
from mhfu_ai_script.graph import ENTRY, ROOT, Stmt
from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QShowEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster import brain_game
from mhfu_studio.monster import brain_graph as model
from mhfu_studio.monster.panels.move_preview import MovePopup
from mhfu_studio.monster.panels.node_graph import FrameSpec, GraphView, LinkSpec, NodeSpec
from mhfu_studio.shell.overlay import RGBA
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

Size = tuple[float, float]
TIMES, ARROW, SEP = "×", "\u25b8", "\u203a"
#: what a box's kind is tinted as: the code colours of `theme` (the catalogue's kinds, and the
#: pane's own entry and join); a test fails on a kind of the catalogue without one
CODE = {
    "move": "action",
    "condition": "condition",
    "switch": "condition",
    "pick": "random",
    "call": "flow",
    "jump": "flow",
    "end": "flow",
    "repeat": "flow",
    "target": "state",
    "var": "state",
    "operation": "structure",
    "entry": "structure",
    "join": "data",
}
LEVEL_MARK = {"error": "\u2716", "warning": "\u26a0", "info": "\u2139"}
#: a node's flag by what happened to it, the first that holds
INNER = "inner"
SLACK = 0.5
"""How much a drawn size may differ from the placed one, in scene units, before a scope is placed
again."""


def floats(colour: QColor, alpha: float | None = None) -> RGBA:
    """A colour as the (r, g, b, a) floats the canvas takes."""
    return (
        colour.redF(),
        colour.greenF(),
        colour.blueF(),
        colour.alphaF() if alpha is None else alpha,
    )


def roles() -> dict[str, RGBA]:
    """The tint of each box kind, in the theme."""
    return {kind: floats(theme.code(code)) for kind, code in CODE.items()}


def tags() -> dict[str, RGBA]:
    """The colour of each flag and mark, in the theme."""
    out = {kind: floats(theme.edit(kind)) for kind in theme.EDIT_KINDS}
    out |= {kind: floats(theme.mark(kind)) for kind in theme.MARK_KINDS}
    out[INNER] = floats(theme.edit("edited"), 0.55)
    return out


class GraphPane(QWidget):
    """The graph of one scope with its breadcrumb. `show_scope` and `select` are silent; `sync`
    follows the workspace."""

    node_picked = Signal(str)
    """A node or arm was selected on the canvas, by the user."""
    scope_opened = Signal(str, str)
    """A compact block was opened, a breadcrumb clicked or Follow moved the scope: the routine and
    the scope's key, already drawn."""
    link_followed = Signal(str)
    """A link was followed: the routine it leads to; the panel goes there."""

    def __init__(
        self, workspace: MonsterWorkspace, studio: Studio, preview: MovePopup | None = None
    ) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        #: a Move node under the mouse in miniature, shared with the operand bar's
        self.preview = preview or MovePopup(workspace, studio, self)
        self._at: tuple[int, str, str] | None = None
        self._scene: model.Scene | None = None
        #: what was drawn last (nodes at the origin, frames) and the sizes it was drawn at
        self._key: tuple[object, ...] | None = None
        self._sizes: dict[str, Size] = {}
        self._crumbs: tuple[script_graph.Crumb, ...] = ()
        self._picked: str | None = None
        self._followed: str | None = None
        self._theme = theme.current()
        self._refit = False

        self.view = GraphView(tree=True)
        self.view.set_roles(roles())
        self.view.set_tags(tags())
        self.view.set_palette([])
        self.view.picked.connect(self._pick)
        self.view.activated.connect(self._activate)
        self.view.menu_requested.connect(self._menu)
        self.view.hovered.connect(self._hover)
        self.trail = QHBoxLayout()
        self.trail.setContentsMargins(0, 0, 0, 0)
        self.trail.setSpacing(2)
        self.status = kit.Elided("", None, role="muted")
        self.fit = kit.button(
            "Fit",
            tip="Frames the whole scope",
            on=lambda: self.view.fit(),
            icon="ph.arrows-out",
            name="fit_scope",
        )
        bar = QWidget()
        head = QHBoxLayout(bar)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addLayout(self.trail)
        head.addWidget(self.status, 1)
        head.addWidget(self.fit)
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        col.addWidget(bar)
        col.addWidget(self.view, 1)
        self.empty = kit.Empty(
            "No scope to draw", "Pick a routine in the outline or the code, and a script to read."
        )
        self.pages = kit.Pages(page, self.empty)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.pages)
        self.pages.show_page(False)

    # -- what the panel calls -- #

    def show_scope(self, row: int, routine: str, scope: str = "") -> None:
        """Draws `scope` (a routine's own when empty) of `routine`; the canvas is framed when
        it is another scope than the one drawn. Silent."""
        here = (row, routine, scope)
        moved = here != self._at
        self._at = here
        self._draw(refit=moved)

    @property
    def routine(self) -> str | None:
        """The routine drawn."""
        return None if self._at is None else self._at[1]

    def select(self, node: str | None) -> None:
        """Selects `node` where it is drawn (clears the selection when it is not), without
        `node_picked`, and brings it into view."""
        self._picked = node if node is not None and self._drawn(node) else None
        self.view.select([] if self._picked is None else [self._picked])
        if self._picked is not None:
            self._reveal(self._picked)

    def sync(self) -> None:
        """After any change: the theme, then the scope again from what the workspace has now
        (a new build, Follow's marks, Count's badges). A pass that changes nothing draws
        nothing."""
        if theme.current() is not self._theme:
            self._theme = theme.current()
            self.view.set_roles(roles())
            self.view.set_tags(tags())
            self.view.set_canvas(self._theme.view)
            self._key = None
        if self._at is None:
            return
        self._draw()
        self._follow()

    # -- drawing -- #

    def _draw(self, *, refit: bool = False) -> None:
        if self._at is None:
            return
        row, routine, scope = self._at
        header = self.workspace.brain_header
        self.workspace.brain_built(row)  # takes a build that is done: the one drawn is the newest
        plan = self.workspace.brain_plan(row, routine, scope, header)
        lost = None
        if (
            plan is None
            and scope != ROOT
            and self.workspace.brain_routine_graph(row, routine, header)
        ):
            plan = self.workspace.brain_plan(
                row, routine, ROOT, header
            )  # the scope is gone: its routine
            lost = (routine, ROOT)
            self._at, refit = (row, routine, ROOT), True
        if plan is None:
            self._nothing(row, routine)
            return
        self.pages.show_page(True)
        if refit:
            self._refit, self._key, self._sizes = True, None, {}
        self._place(plan, row)
        if self._picked is not None and not self._drawn(self._picked):
            self._picked = None  # it is in another scope, or gone
        self._crumb(plan.crumbs)
        self._say_pending(row)
        if self._refit and self.isVisible():
            self._refit = False
            self.view.fit()
        if lost is not None:
            self.scope_opened.emit(*lost)

    def _nothing(self, row: int, routine: str) -> None:
        """No scope to draw: the script is not built yet, failed, or has no such routine. The
        last scope stays up while the next builds."""
        error = self.workspace.brain_error(row)
        if self.workspace.brain_built(row) is None:
            title, hint = (
                ("The script did not build" if error else "The script is not ready"),
                (error or "It is read in the background; this fills in when it is done."),
            )
        else:
            title, hint = (
                f"No routine {routine}",
                "A change removed it, or it is not in this script.",
            )
        self.empty.say(title, hint)
        if self._scene is None or self.workspace.brain_built(row) is not None:
            self._scene, self._key = None, None
            self.pages.show_page(False)

    def _place(self, plan: model.Plan, row: int) -> None:
        """Draws `plan` and, when a node came out another size than it was placed at, places it
        again at the sizes the canvas drew. Draws nothing when nothing differs."""
        scene = plan.place(self._sizes)
        look = _Look(self.workspace, row, scene)
        nodes, frames = look.nodes(scene), look.frames(scene)
        key = (
            tuple(dataclasses.replace(node, position=(0.0, 0.0)) for node in nodes),
            tuple(frames),
        )
        if key == self._key:
            self._scene = scene
            return
        links = _links(scene)
        self.view.show(nodes, links, frames)
        drawn = self.view.sizes()
        if any(_differs(box.size, drawn[box.id]) for box in scene.nodes):
            scene = plan.place(drawn)
            self.view.show(look.nodes(scene), _links(scene), look.frames(scene))
        self._sizes, self._key, self._scene = drawn, key, scene

    def _crumb(self, crumbs: tuple[script_graph.Crumb, ...]) -> None:
        if crumbs != self._crumbs:
            self._crumbs = crumbs
            while (item := self.trail.takeAt(0)) is not None:
                if (widget := item.widget()) is not None:
                    widget.deleteLater()
            for index, crumb in enumerate(crumbs):
                if index:
                    self.trail.addWidget(kit.label(SEP, role="muted", wrap=False))
                if index == len(crumbs) - 1:  # the scope shown now: its name, not a way to it
                    here = kit.label(crumb.label, role="heading", wrap=False)
                    here.setToolTip("The scope shown now")
                    self.trail.addWidget(here)
                    continue
                button = QToolButton()
                button.setText(crumb.label)
                kit.named(button, f"crumb.{index}")
                button.setAutoRaise(True)
                button.setToolTip(
                    f"Opens {crumb.label}" + (" and selects its block" if crumb.node else "")
                )
                button.clicked.connect(
                    lambda _=False, crumb=crumb: self._goto(crumb.scope, crumb.node)
                )
                self.trail.addWidget(button)

    def _say_pending(self, row: int) -> None:
        pending = self.workspace.brain_pending(row)
        self.status.setText("updating…" if pending else "")
        self.status.setToolTip("An edit is being built; this scope shows the last build")

    # -- Follow -- #

    def _follow(self) -> None:
        """With Follow on, the scope follows the monster to its NEXT node when that moves, if
        the node is in the routine shown (the panel goes to another routine itself)."""
        follow = self.workspace.follow
        node = follow.next_node if follow.enabled else None
        if node is None or node == self._followed or self._at is None:
            self._followed = node if follow.enabled else None
            return
        self._followed = node
        row, routine, scope = self._at
        routine_graph = self.workspace.brain_routine_graph(
            row, routine, self.workspace.brain_header
        )
        if routine_graph is None or node not in routine_graph.nodes:
            return
        want = model.scope_for(routine_graph, node, scope)
        if want is not None and want != scope:
            self.show_scope(row, routine, want)
            self.scope_opened.emit(routine, want)
        self.select(node)

    def _reveal(self, node: str) -> None:
        """Scrolls to `node` when it is not in view."""
        rect = self.view.viewer.mapToScene(self.view.viewer.viewport().rect()).boundingRect()
        node_box = self.view.node_rect(node)
        if node_box is not None and not rect.contains(node_box):
            self.view.frame([node])

    # -- the user's intents -- #

    def _pick(self, now: object) -> None:
        """The canvas's selection changed: a node, an arm or nothing. The entry and a join are
        not the script's nodes, so they tell nothing."""
        if not isinstance(now, str):
            self._picked = None
            return
        self._picked = now
        box = self._box(now)
        if box is None or box.kind not in ("entry", "join"):
            self.node_picked.emit(now)

    def _hover(self, node: object) -> None:
        """A Move node under the mouse: its move in miniature, above or below the node."""
        if self._at is not None and isinstance(node, str):
            row = self._at[0]
            pair, near = self.workspace.brain_move(row, node), self.view.node_on_screen(node)
            if pair is not None and near is not None:
                self.preview.ask(row, pair, near)
                return
        self.preview.drop()

    def _activate(self, node: str) -> None:
        """Double-click or Return: a compact block opens, a call follows its link."""
        box = self._box(node)
        if box is None:
            return
        if box.compact:
            self._open(box)
            return
        for badge in box.links:
            if badge.link.target is not None:
                self.link_followed.emit(badge.link.target)
                return
        if box.links:
            self.status.setText(box.links[0].text)

    def _open(self, box: model.Box) -> None:
        """A compact block's one arm opens; with several the user picks."""
        if len(box.opens) == 1:
            self._goto(box.opens[0].scope)
            return
        menu = QMenu(self)
        self._openers(menu, box)
        menu.popup(QCursor.pos())

    def _openers(self, menu: QMenu, box: model.Box) -> None:
        for opener in box.opens:
            action = menu.addAction(f"{opener.name} · {_nodes(opener.size)}")
            action.setToolTip(f"Opens the {opener.name} branch as a scope of its own")
            action.triggered.connect(lambda _=False, scope=opener.scope: self._goto(scope))

    def _goto(self, scope: str, select: str | None = None) -> None:
        if self._at is None:
            return
        row, routine, _ = self._at
        self.show_scope(row, routine, scope)
        self.scope_opened.emit(routine, scope)
        if select is not None:
            self.select(select)
            self.node_picked.emit(select)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._refit:
            self._refit = False
            QTimer.singleShot(0, self, self.view.fit)  # once the layout has sized the canvas

    def _drawn(self, node: str) -> bool:
        """`node` is a node or an arm's frame of the scope shown."""
        scene = self._scene
        return scene is not None and (
            self._box(node) is not None or any(frame.id == node for frame in scene.frames)
        )

    def _box(self, node: str) -> model.Box | None:
        try:
            return None if self._scene is None else self._scene.box(node)
        except KeyError:
            return None

    # -- the node menu -- #

    def _menu(self, node: str, menu: QMenu) -> None:
        """Fills a node's right-click menu: where it leads."""
        box = self._box(node)
        if box is None:
            return
        if box.compact:
            sub = menu.addMenu("Open")
            sub.setToolTipsVisible(True)
            self._openers(sub, box)
        self._links_menu(menu, box)

    def _links_menu(self, menu: QMenu, box: model.Box) -> None:
        for badge in box.links:
            if badge.link.target is None:
                continue
            action = menu.addAction(f"Follow: {badge.text}")
            action.setToolTip("Goes to that routine; Back in the code returns")
            action.triggered.connect(
                lambda _=False, target=badge.link.target: self.link_followed.emit(target)
            )


def _nodes(count: int) -> str:
    return "empty" if count == 0 else f"{count} node" + "s" * (count != 1)


def _differs(left: Size, right: Size) -> bool:
    return abs(left[0] - right[0]) > SLACK or abs(left[1] - right[1]) > SLACK


def _links(scene: model.Scene) -> list[LinkSpec]:
    return [LinkSpec(wire.src, wire.src_port, wire.dst, wire.dst_port) for wire in scene.wires]


class _Look:
    """What the workspace adds to a scope as it is now: Follow's marks, Count's badges and what
    never ran, the file's notes. It turns a scene into the specs the canvas draws."""

    def __init__(self, workspace: MonsterWorkspace, row: int, scene: model.Scene) -> None:
        self.routine_graph = scene.plan.routine_graph
        self.notes = workspace.brain_notes(row)
        counted = workspace.count.result
        self.count = None if workspace.count.stale else counted
        self.marks = _marks(workspace, row, scene)
        self.ports = _port_keys(scene)

    def nodes(self, scene: model.Scene) -> list[NodeSpec]:
        return [self.node(box) for box in scene.nodes]

    def node(self, box: model.Box) -> NodeSpec:
        count = self.count
        ran = (
            None
            if count is None
            else (count.nodes.get(box.id) if box.id != ENTRY else self._starts(count))
        )
        never = count is not None and box.id in count.never
        badge = " ".join(
            [
                *([f"{TIMES}{ran}"] if ran is not None else []),
                *(
                    [f"{LEVEL_MARK.get(box.level or '', LEVEL_MARK['warning'])}{box.findings}"]
                    if box.findings
                    else []
                ),
            ]
        )
        kinds = self.marks.get(box.id, ())
        link = box.badge
        if box.compact:
            link = f"{ARROW} " + " · ".join(f"{opener.name} {opener.size}" for opener in box.opens)
        return NodeSpec(
            box.id,
            box.title,
            box.kind,
            box.position,
            box.inputs,
            box.outputs,
            box.summary,
            badge,
            box.dead or never,
            self._tip(box, ran, never),
            captions=self._captions(box),
            link=link,
            flag=_flag(box),
            marks=tuple(kind for kind, _ in kinds),
        )

    def _starts(self, counted: brain_game.Counted) -> int | None:
        total = counted.routines.get(self.routine_graph.name)
        return None if total is None else total.starts

    def _captions(self, box: model.Box) -> tuple[str, ...]:
        if not box.ports:
            return ()
        got = self.count
        out = []
        for port in box.ports:
            taken = None if got is None else got.taken.get(self.ports[box.id][port.key])
            out.append(port.name + (f" {TIMES}{taken}" if taken is not None else ""))
        return (*out, *([""] if box.exit else []))

    def _tip(self, box: model.Box, ran: int | None, never: bool) -> str:
        lines = [box.tip]
        lines += [badge.text for badge in box.links]
        if box.compact:
            lines.append("Double-click to open its branches")
        elif any(badge.link.target for badge in box.links):
            lines.append("Double-click or Return follows the link")
        if note := self.notes.get(box.id):
            lines.append(f"Note: {note}")
        if ran is not None:
            lines.append(f"Ran {ran} times in the count")
        elif never:
            lines.append("Did not run in the count")
        lines += [label for _, label in self.marks.get(box.id, ()) if label]
        return "\n".join(lines)

    def frames(self, scene: model.Scene) -> list[FrameSpec]:
        got = self.count
        out = []
        for frame in scene.frames:
            taken = None if got is None else got.taken.get(frame.id)
            mark = (f" {brain_game.DOT} {TIMES}{taken}" if taken is not None else "") + (
                f" {brain_game.DOT} edited" if frame.edited else ""
            )
            out.append(
                FrameSpec(
                    frame.id,
                    frame.title,
                    frame.nodes,
                    frame.role,
                    mark=mark,
                    flag="edited" if frame.edited else "",
                )
            )
        return out


def _flag(box: model.Box) -> str:
    """How a node was changed: dead code, new code, an edited node, or a block with edits in it."""
    if box.dead:
        return "dead"
    if box.new:
        return "new"
    if box.edited:
        return "edited"
    return INNER if box.inner else ""


def _port_keys(scene: model.Scene) -> dict[str, dict[str, str]]:
    """For each block drawn with ports, the key `Counted.taken` has for each port."""
    routine_graph = scene.plan.routine_graph
    out: dict[str, dict[str, str]] = {}
    for box in scene.nodes:
        stmt = routine_graph.nodes.get(box.id)
        if box.ports and isinstance(stmt, Stmt):
            out[box.id] = {
                port.key: brain_game.port_key(box.id, stmt_port)
                for port, stmt_port in zip(box.ports, stmt.ports, strict=True)
            }
    return out


def _marks(
    workspace: MonsterWorkspace, row: int, scene: model.Scene
) -> dict[str, tuple[tuple[str, str], ...]]:
    """Follow's marks by node: (kind, label) in the order a line shows them. A node inside a
    compact block marks the block."""
    follow = workspace.follow
    if not follow.enabled:
        return {}
    view = workspace.brain_view(row, workspace.brain_header)
    by_theme: dict[str, list[tuple[str, str]]] = {}
    if view is not None:
        for mark_row, here in follow.marks.items():
            node = view.lines[mark_row].node if 0 <= mark_row < len(view.lines) else None
            if node is not None:
                by_theme.setdefault(node, []).extend((mark.kind, mark.label) for mark in here)
    if follow.next_node is not None and not any(
        kind == brain_game.NEXT for kind, _ in by_theme.get(follow.next_node, ())
    ):
        by_theme.setdefault(follow.next_node, []).append((brain_game.NEXT, ""))
    drawn = {box.id: box for box in scene.nodes}
    out: dict[str, list[tuple[str, str]]] = {}
    covers = _covers(scene)
    for node, marks in by_theme.items():
        for target in [node] if node in drawn else [covers[node]] if node in covers else []:
            out.setdefault(target, []).extend(marks)
    order = {kind: rank for rank, kind in enumerate(brain_game.KINDS)}
    return {
        node: tuple(sorted(dict.fromkeys(marks), key=lambda mark: order.get(mark[0], len(order))))
        for node, marks in out.items()
    }


def _covers(scene: model.Scene) -> dict[str, str]:
    """The compact block that stands for each node inside it."""
    routine_graph = scene.plan.routine_graph
    out: dict[str, str] = {}

    def inside(block: Stmt) -> Iterable[str]:
        for port in block.ports:
            if port.scope is None:
                continue
            for sid in routine_graph.scopes[port.scope].body:
                yield sid
                node = routine_graph.nodes[sid]
                if isinstance(node, Stmt):
                    yield from inside(node)
                    yield from (port.arm for port in node.ports if port.arm)

    for box in scene.nodes:
        stmt = routine_graph.nodes.get(box.id)
        if box.compact and isinstance(stmt, Stmt):
            for nid in inside(stmt):
                out[nid] = box.id
            out.update({port.arm: box.id for port in stmt.ports if port.arm})
    return out
