# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Behaviour tab: the port's behaviour graph (`mhfu_port.behaviour`) on a node canvas.

A node is a move or a block, drawn compact; a wire is a link the manifest stores
(`monster/behaviour.py`). The outline beside the canvas scopes it: All is the canvas as stored,
a trigger shows only its rules, one framed row each in the order they are checked (`rows`), laid
out for display and never written to a block's `position`. The selected node's values and note are
edited in the bar under the canvas. The document is the owner: every gesture of the canvas and
every edit of the bar arrives as intents, is applied as one undo step, and is shown again from
the document.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from functools import partial
from typing import TYPE_CHECKING

from mhfu_port import behaviour as model
from mhfu_port.behaviour import KINDS, Kind, Path, Trigger
from mhfu_port.manifest import Manifest, ManifestError, Move
from PySide6.QtCore import QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QMenu, QSizePolicy, QVBoxLayout, QWidget

from mhfu_studio.monster import behaviour as graph
from mhfu_studio.monster import rule_game
from mhfu_studio.monster.behaviour import ALL, CANVAS, ORDER
from mhfu_studio.monster.panels import rows, triggers
from mhfu_studio.monster.panels.common import kind
from mhfu_studio.monster.panels.node_graph import FrameSpec, GraphView, LinkSpec, NodeSpec
from mhfu_studio.monster.panels.properties import Detail, Play, Plays, PropertyBar
from mhfu_studio.monster.panels.widgets import NoScene
from mhfu_studio.shell.overlay import Color, Ink
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

#: a node's colour by role; a move has a role of its own
ROLES: dict[str, Color] = {
    "event": Ink.AXIS_X,
    "state": Ink.AXIS_Y,
    "condition": Ink.AXIS_Z,
    "modifier": Ink.WARNING,
    "effect": Ink.EFFECT,
    "move": Ink.SELECTION,
}
MOVE_ROLE = "move"
WARN = chr(0x26A0)
HINT = (
    "Right-click adds a block · drag from a port to wire · higher blocks are checked first,"
    " but paths that play nothing run before all of them"
)
#: over a trigger's rows, and what a wire dragged there is told
SCOPED_HINT = (
    "+ Rule adds a rule · right-click a block to insert one · Delete removes · drag a frame to"
    " reorder · wire in All, Canvas"
)
ORDER_HINT = (
    "Right-click a block to insert one · Delete removes · drag a frame to reorder · wire in Canvas"
)
FIRE_TIP = "Raises {} in the running game now; the rules' counts show whether their conditions held"
SCOPED = "Wire by dragging ports in All, Canvas"
UNPLACED = "A rule with no move yet is checked by nothing, so it has no place to move"
CROSSED = "; a rule moves only among its own trigger's rules, the others keep their places"


class BehaviourPanel(kit.Panel):
    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__(scroll=False)
        self.workspace, self.studio = workspace, studio
        #: the manifest and theme the canvas was last shown for
        self._drawn: Manifest | None = None
        self._theme: object = None
        #: the move the canvas last followed
        self._move: str | None = None
        #: the intents of the gesture in flight, and where its nodes were dropped
        self._gesture: graph.Gesture | None = None
        self._dropped: dict[str, graph.Point] = {}
        #: the block the gesture creates
        self._made: str | None = None
        #: what the canvas was last drawn from, for the bar and the outline
        self._read: graph.Reading | None = None
        self._triggers: list[Trigger] = []
        #: the rules with no move yet, by their trigger's key
        self._opens: dict[str, list[Path]] = {}
        #: the rows now drawn (None: All), and what to pick once the next edit is drawn
        self._plan: rows.Plan | None = None
        self._after: tuple[str, str | None] | None = None
        self._frame_after: str | None = None
        self._scope: tuple[str, str] | None = None
        self._outlined: object = None
        #: the rows as last laid out (nodes, wires, frames), for the marks to draw again
        self._laid: tuple[list[NodeSpec], list[LinkSpec], list[FrameSpec]] | None = None
        self._palette = ALL

        self.title = kit.label(role="title", wrap=False)
        self.hint = kit.label(HINT, role="muted", wrap=False)
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.fit = kit.button(
            "Fit",
            tip="Frames every node",
            on=lambda: self.view.fit(),
            icon="ph.arrows-out",
            name="fit_graph",
        )
        self.add_rule = kit.button(
            "+ Rule",
            tip="Adds a rule for this trigger. It is checked after every other rule: drag its"
            " frame up to raise it",
            on=self._add_rule,
            name="add_rule",
        )
        self.fire = kit.button(
            "Fire",
            tip=FIRE_TIP,
            on=studio.act("fire in the game", self._fire),
            icon="ph.lightning",
            name="fire",
        )
        self.mode = kit.Segmented(
            [(ORDER, "In order"), (CANVAS, "Canvas")],
            tip="All rules: each as a framed row in the order they are checked, or the free"
            " canvas as stored",
            on=self._mode,
            current=workspace.all_view,
            tips={
                ORDER: "Every rule as a row, first checked first; edit them here as in a trigger",
                CANVAS: "The canvas as stored: free blocks, free wires, and how every path crosses",
            },
            name="mode",
        )
        self.spread = kit.button(
            "Spread out",
            tip="Moves every node away from the top left so crowded ones stop overlapping; which"
            " block is higher stays so, and so does every path's priority",
            on=studio.act("spread nodes", lambda: workspace.edit("", self._spread)),
            icon="ph.arrows-out-simple",
            name="spread",
        )
        self.rage = kit.check(
            "Natural rage",
            tip="On: the monster rages as the game has it, when its anger builds. Off: only an"
            " Enrage block or a script rages it.",
            on=self._natural_rage,
            name="rage",
        )
        self.watch = kit.check(
            "Watch the game",
            tip="Marks every rule with how often the running game has fired it, read once a"
            " second while this tab is open. The game must run this port's rules: Play in game"
            " sends them",
            on=lambda checked: studio.act("watch the game", lambda: self._watching(checked))(),
            checked=workspace.watch.enabled,
            name="watch",
        )
        self.live = kit.Elided("", None, role="muted")
        self.ticker = QTimer(self)
        self.ticker.setInterval(round(rule_game.PERIOD * 1000))
        self.ticker.timeout.connect(studio.guard("watch the game", self._tick))
        self.glow = QTimer(self)
        self.glow.setSingleShot(True)
        self.glow.timeout.connect(self._marks)
        self.view = GraphView()
        self.view.set_palette(graph.palette())
        view = self.view
        view.link_requested.connect(lambda *wire: self._collect(self._wire(graph.link, *wire)))
        view.unlink_requested.connect(lambda *wire: self._collect(self._wire(graph.unlink, *wire)))
        view.delete_requested.connect(self._delete)
        view.moved.connect(self._moved)
        view.create_requested.connect(self._create)
        view.picked.connect(self._picked)
        view.selection_changed.connect(lambda _: self._focus())
        view.settled.connect(self._settle)
        view.menu_requested.connect(self._menu)
        view.frame_moved.connect(self._frame_moved)
        self.bar = PropertyBar()
        self.bar.param_changed.connect(self._param)
        self.bar.label_changed.connect(self._label)
        self.bar.plays_changed.connect(self._plays)
        self.bar.play_requested.connect(self._play)

        self.outline = kit.named(triggers.Outline(), "triggers")
        self.outline.picked.connect(self._scoped)
        page = QWidget()
        side = QHBoxLayout(page)
        side.setContentsMargins(10, 8, 10, 8)
        side.setSpacing(10)
        left = QWidget()
        col = QVBoxLayout(left)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        col.addWidget(self.outline, 1)
        col.addWidget(self.rage)  # not in the header: with Watch and Fire it needs 1586 px
        side.addWidget(left)
        main = QWidget()
        side.addWidget(main, 1)
        lay = QVBoxLayout(main)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(
            kit.row(
                self.title,
                self.hint,
                self.mode,
                self.add_rule,
                self.fire,
                self.fit,
                self.spread,
                self.watch,
                self.live,
                grow=self.live,
            )
        )
        lay.addWidget(self.view, 1)
        lay.addWidget(self.bar)
        self.no_scene = NoScene(studio)
        self.no_scene.say(
            "No port manifest",
            "The behaviour graph lives in a port manifest. Open one (ports/<name>.toml).",
        )
        self.pages = kit.Pages(page, self.no_scene)
        self.body.addWidget(self.pages)

    def _spread(self) -> str:
        doc = self.workspace.doc
        if doc is None:
            raise ManifestError("no port manifest open")
        return graph.spread(doc)

    def _natural_rage(self, enabled: bool) -> None:
        doc = self.workspace.doc
        if doc is not None:
            self.studio.act(
                "natural rage",
                lambda: self.workspace.edit("", lambda: graph.set_natural_rage(doc, enabled)),
            )()

    def _scoped(self, key: str) -> None:
        """A row of the outline picked: that trigger's rules, framed to fit."""
        self.workspace.scope = key
        self.sync()

    def _mode(self, mode: str) -> None:
        """In order or Canvas picked for All."""
        self.workspace.all_view = mode
        self.sync()

    # what the bar tells: the same intents as the canvas's, one undo step each

    def _param(self, node: str, name: str, value: object) -> None:
        self._collect(lambda edits: graph.set_param(edits, node, name, value))
        self._settle()

    def _label(self, node: str, text: str) -> None:
        row = self._plan.row_of(node) if self._plan is not None else None
        if row is not None and node == row.id:  # a frame's note is its first block's
            node = row.path.blocks[0]
        else:
            node = rows.node_of(node)
        self._collect(lambda edits: graph.set_label(edits, node, text))
        self._settle()

    def _plays(self, block: str, old: str | None, new: str | None) -> None:
        self._collect(lambda edits: graph.set_play(edits, block, old, new))
        self._after = (block, new)
        self._settle()

    def _play(self, move: str) -> None:
        """Play in game, as the Moves panel does it, for `move`."""

        def play() -> None:
            if self.workspace.move != move:
                self.workspace.select_move(move)
            self.workspace.play_move_in_game()

        self.studio.act("play move in game", play)()

    def _add_rule(self) -> None:
        trigger, doc = self._current(), self.workspace.doc
        if trigger is None or doc is None:
            return
        self._made = model.new_id(doc.manifest.behaviour)
        self._collect(lambda edits: graph.add_rule(edits, trigger))
        self._settle()

    def _current(self) -> Trigger | None:
        """The trigger the canvas is scoped to; None for All."""
        return next(
            (trigger for trigger in self._triggers if trigger.key == self.workspace.scope), None
        )

    # what a node's menu offers, in a trigger's rows

    def _menu(self, node: str, menu: QMenu) -> None:
        plan, manifest = self._plan, self.workspace.manifest
        row = plan.row_of(node) if plan is not None else None
        menu.setToolTipsVisible(True)
        if manifest is None or row is None:
            move = graph.move_name(node)
            if move is not None and plan is not None:
                self._play_entry(menu, move)
            return
        ref = rows.ref_of(node)
        if ref is not None:  # a reference or the placeholder: before the play
            block, move = ref
            self._insert_menu(menu, "Insert before the play", block, None, move)
            if move is not None:
                menu.addAction("Delete the play").triggered.connect(
                    lambda: self._drop_play(block, move)
                )
                self._play_entry(menu, move)
            return
        if rows.is_start(node):  # a while-playing rule's start: its move
            move = graph.move_name(rows.node_of(node))
            if move is not None:
                self._play_entry(menu, move)
            return
        position, block = row.blocks.index(node), row.path.blocks[row.blocks.index(node)]
        last = position == len(row.path.blocks) - 1
        target_id = None if last else row.path.blocks[position + 1]
        self._insert_menu(
            menu, "Insert after", block, target_id, row.path.play or None if last else None
        )
        name = "Delete the rule" if position == 0 else "Delete the block"
        menu.addAction(name).triggered.connect(lambda: self._delete_now([node]))

    def _insert_menu(
        self, menu: QMenu, title: str, after: str, target_id: str | None, play: str | None
    ) -> None:
        sub = menu.addMenu(title)
        sub.setToolTipsVisible(True)
        for group, kinds in graph.insertable():
            inner = sub.addMenu(group) if len(graph.insertable()) > 1 else sub
            inner.setToolTipsVisible(True)
            for kind_, name, tip in kinds:
                act = inner.addAction(name)
                act.setToolTip(tip)
                act.triggered.connect(
                    lambda _=False, block_kind=kind_: self._insert(
                        after, block_kind, target_id, play
                    )
                )

    def _playable(self, move: str) -> Play:
        return Play(move, self.workspace.play_move_blocker(move) or "")

    def _play_entry(self, menu: QMenu, move: str) -> None:
        act = menu.addAction("Play in game")
        off = self.workspace.play_move_blocker(move)
        act.setEnabled(off is None)
        act.setToolTip(
            "Plays this move in the running game, as Play in game does in Moves"
            if off is None
            else f"Play in game: {off}"
        )
        act.triggered.connect(lambda: self._play(move))

    def _insert(self, after: str, kind_: str, target_id: str | None, play: str | None) -> None:
        doc = self.workspace.doc
        if doc is None:
            return
        self._made = model.new_id(doc.manifest.behaviour)
        self._collect(lambda edits: graph.insert_block(edits, after, kind_, target_id, play))
        self._settle()

    def _drop_play(self, block: str, move: str) -> None:
        self._collect(lambda edits: graph.set_play(edits, block, move, None))
        self._after = (block, None)
        self._settle()

    # what the canvas tells

    def _collect(self, callback: Callable[[graph.Edits], str]) -> None:
        doc = self.workspace.doc
        if doc is None:
            return
        if self._gesture is None:
            self._gesture = graph.Gesture(doc)
        self._gesture.run(callback)

    def _free(self) -> bool:
        """Whether the canvas is the stored one, where blocks and wires are free."""
        return self.workspace.scope == ALL and self.workspace.all_view == CANVAS

    def _wire(self, edit: Callable[..., str], *wire: str) -> Callable[[graph.Edits], str]:
        """The edit of a wire intent, or the refusal the rows give for it."""
        return (lambda edits: edit(edits, *wire)) if self._free() else self._refuse(SCOPED)

    def _delete(self, ids: list[str]) -> None:
        plan = self._plan
        if plan is None:
            self._collect(lambda edits: graph.delete(edits, list(dict.fromkeys(ids))))
            return
        whole = {  # a rule goes with its frame or its first block
            plan_row.id
            for block_id in ids
            if (plan_row := plan.row_of(block_id)) is not None
            and (block_id == plan_row.id or block_id == plan_row.blocks[0])
        }
        for plan_row in plan.rows:
            if plan_row.id in whole:
                self._collect(
                    partial(
                        graph.drop_rule,
                        blocks=plan_row.path.blocks,
                        play=plan_row.path.play or None,
                    )
                )
        for block_id in ids:
            row, ref = plan.row_of(block_id), rows.ref_of(block_id)
            if row is None:  # a move: refused, as in All
                self._collect(partial(graph.delete, ids=[block_id]))
            elif row.id in whole or rows.is_start(block_id):
                continue
            elif ref is not None:
                if ref[1] is not None:
                    self._collect(partial(graph.set_play, block=ref[0], old=ref[1], new=None))
            else:
                self._collect(partial(graph.drop_block, block=rows.node_of(block_id)))

    def _frame_moved(self, frame: str, x: float, y: float) -> None:
        """A rule's frame dropped: the rule takes the place among its trigger's rules that the
        drop is at, or the drop is refused and the frame goes back."""
        plan = self._plan
        row = (
            next((plan_row for plan_row in plan.rows if plan_row.id == frame), None)
            if plan is not None
            else None
        )
        if plan is None or row is None:
            return
        if row.rank is None:
            self._collect(self._refuse(UNPLACED))
            return
        ranked = [
            plan_row
            for plan_row in plan.rows
            if plan_row.rank is not None and plan_row.key == row.key
        ]
        rects = self.view.frame_rects()
        middle = rects[frame].center().y()
        every = [plan_row for plan_row in plan.rows if plan_row.rank is not None]
        target_rank = sum(
            1
            for plan_row in ranked
            if plan_row is not row and rects[plan_row.id].center().y() < middle
        )
        above = sum(
            1
            for plan_row in every
            if plan_row is not row and rects[plan_row.id].center().y() < middle
        )
        paths = [plan_row.path for plan_row in ranked]
        old_rank = ranked.index(row)
        self._frame_after = f"{rows.FRAME}{ranked[target_rank].rank}"  # the places are handed round
        crossed = (
            every.index(ranked[target_rank]) != above
        )  # the drop was among other triggers' rules

        def move(edits: graph.Edits) -> str:
            said = graph.move_rule(edits, paths, old_rank, target_rank)
            return said + (CROSSED if crossed else "")

        self._collect(move)

    @staticmethod
    def _refuse(why: str) -> Callable[[graph.Edits], str]:
        def refuse(_: graph.Edits) -> str:
            raise ManifestError(why)

        return refuse

    def _delete_now(self, ids: list[str]) -> None:
        self._delete(ids)
        self._settle()

    def _moved(self, node: str, x: float, y: float) -> None:
        if self._free():  # the rows are laid out for display: a drag snaps back
            self._dropped[node] = (x, y)

    def _create(self, kind_: str, x: float, y: float) -> None:
        doc = self.workspace.doc
        if doc is None:
            return
        if not self._free():
            self._collect(self._refuse(SCOPED))
            return
        self._made = model.new_id(doc.manifest.behaviour)
        self._collect(lambda edits: graph.add_block(edits, kind_, (x, y)))

    def _settle(self) -> None:
        """The gesture is whole: one undo step, or one refusal."""
        doc, gesture, dropped = self.workspace.doc, self._gesture, self._dropped
        made, self._gesture, self._dropped, self._made = self._made, None, {}, None
        after, self._after = self._after, None
        frame, self._frame_after = self._frame_after, None
        if doc is None:
            return
        if dropped:
            gesture = gesture or graph.Gesture(doc)
            gesture.run(lambda edits: graph.move_nodes(edits, dropped))
        if gesture is None:
            return
        done, was = gesture, doc.manifest

        def edit() -> None:
            self.workspace.edit("", done.commit)
            self.sync()  # the window syncs a turn on: after the view would have put the canvas back

        self.studio.act("edit behaviour", edit)()
        manifest = self.workspace.manifest
        if made is not None and manifest is not None and made in manifest.behaviour.blocks:
            self.view.select([made])
            self._show_bar()
        elif frame is not None and manifest is not was and frame in self.view.frame_rects():
            self.view.select([frame])
            self._show_bar()
        elif after is not None and self._plan is not None:
            ends = [
                node.id
                for row in self._plan.rows
                for node in row.nodes
                if rows.ref_of(node.id) == after
            ]
            if ends:
                self.view.select(ends[:1])
                self._show_bar()

    def _picked(self, node: object) -> None:
        """A move node picks its move, as the Moves table does; the bar shows the node."""
        self._show_bar()
        name = graph.move_name(rows.node_of(node)) if isinstance(node, str) else None
        if name is None or name == self.workspace.move:
            return

        def pick() -> None:
            self.workspace.select_move(name)
            self._move = self.workspace.move

        self.studio.act("pick move", pick)()

    # showing

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._show_bar()  # a game may have started while the tab was away
        self._arm()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        super().hideEvent(event)
        self._arm()

    # Watch the game: the marks

    def _watching(self, enabled: bool) -> None:
        self.workspace.watch.set(enabled)
        self._arm()
        if enabled:
            self.workspace.poll_game()
        self._marks()

    def _arm(self) -> None:
        """Polls once a second while the toggle is on and this tab is shown, else not at all."""
        if self.workspace.watch.enabled and self.isVisible():
            if not self.ticker.isActive():
                self.ticker.start()
        else:
            self.ticker.stop()

    def _tick(self) -> None:
        if self.workspace.poll_game():
            self._marks()

    def _marks(self) -> None:
        """Draws the status and the marks again, nothing else of the canvas."""
        self._status()
        if self.workspace.manifest is None or self._read is None:
            return
        if self._laid is not None:
            nodes, links, frames = self._laid
            self.view.show(nodes, links, self._marked(frames))
        if self.workspace.watch.lit():
            self.glow.start(round(rule_game.FLASH * 1000) + 50)

    def _fire(self) -> None:
        """Raises the scoped trigger in the running game; the game is not the document, so there
        is no undo step."""
        trigger = self._current()
        if trigger is not None:
            self.workspace.fire(trigger)

    def _status(self) -> None:
        """The header's words on the watch, Fire's state, and the outline's totals."""
        trigger = self._current()
        self.fire.setVisible(trigger is not None and trigger.kind in rule_game.FIRE)
        if trigger is not None and trigger.kind in rule_game.FIRE:
            why = self.workspace.fire_blocker(trigger)
            self.fire.setEnabled(why is None)
            self.fire.setToolTip(
                FIRE_TIP.format(triggers.title(trigger)) if why is None else f"Fire: {why}"
            )
        watch = self.workspace.watch
        self.live.setText(watch.status)
        self.live.setToolTip(watch.status)
        self.live.set_level(None if watch.fires is not None else "warning")
        fires = watch.fires
        totals = (
            {}
            if fires is None
            else {
                trigger.key: triggers.times(triggers.total(trigger, fires))
                for trigger in self._triggers
                if trigger.rules
            }
        )
        self.outline.set_fired(
            {} if fires is None else {ALL: triggers.times(sum(fires.values())), **totals}
        )

    def _marked(self, frames: list[FrameSpec]) -> list[FrameSpec]:
        """`frames` with how often the game fired each rule after its title, quiet at none and
        outlined when the count just rose."""
        fires, plan = self.workspace.fires, self._plan
        if fires is None or plan is None:
            return frames
        lit, place = self.workspace.watch.lit(), {row.id: row.rank for row in plan.rows}
        out = []
        for frame in frames:
            rank = place.get(frame.id)
            if rank is None:  # a rule with no move yet is checked by nothing
                out.append(frame)
                continue
            count = fires.get(rank, 0)
            out.append(
                dataclasses.replace(
                    frame,
                    mark=f" {triggers.DOT} {triggers.times(count)}",
                    muted=count == 0,
                    lit=rank in lit,
                )
            )
        return out

    def sync(self) -> None:
        manifest = self.workspace.manifest
        self.pages.show_page(manifest is not None)
        if manifest is None:
            return
        if theme.current() is not self._theme:
            self._theme = theme.current()
            self.view.set_roles(ROLES)
            self.view.set_canvas(theme.current().view)
            self._outlined = None
        if self._drawn is not manifest:
            self._drawn = manifest
            self._read = graph.read(manifest)
            self._triggers = model.triggers(manifest)
            self._opens = {}
            for open_path in graph.open_rules(manifest):
                self._opens.setdefault(model.trigger_key(manifest, open_path), []).append(open_path)
            self._scope = None
            kit.put(self.rage, graph.natural_rage(manifest))
        block = self.workspace.take_block()
        if block in manifest.behaviour.blocks:
            self._reach(block)
        if self.workspace.scope not in (ALL, *(trigger.key for trigger in self._triggers)):
            self.workspace.scope = ALL  # its trigger is gone
        if self._scope != (self.workspace.scope, self.workspace.all_view) or self._outlined is None:
            self._draw(manifest)
        self._follow(manifest, block)
        self._show_bar()

    def _reach(self, block: str) -> None:
        """A block that a finding named and the scope does not draw: its trigger's rows, or All
        for a block on no rule."""
        key = self.workspace.scope
        on_rule = triggers.owner(self._triggers, self._opens, block)
        if key != ALL and not triggers.holds(self._triggers, self._opens, key, block):
            self.workspace.scope = on_rule or ALL
        if self.workspace.scope == ALL and on_rule is None:
            self.workspace.all_view = CANVAS  # a block on no rule is not in the rows

    def _show_bar(self) -> None:
        """The bar shows the one frame or node selected, from the document: a refused edit goes
        back."""
        manifest, ids = self.workspace.manifest, self.view.selected()
        frames = self.view.selected_frames()
        pick = frames[0] if len(frames) == 1 else ids[0] if len(ids) == 1 else None
        self.bar.show_detail(
            None if manifest is None or pick is None else self._detail(manifest, pick)
        )

    def _detail(self, manifest: Manifest, shown: str) -> Detail | None:
        row = self._plan.row_of(shown) if self._plan is not None else None
        if row is not None and shown == row.id:
            root = manifest.behaviour.blocks.get(row.path.blocks[0])
            title = "Rule " + (f"#{row.rank}" if row.rank else "(no move yet)")
            return (
                None
                if root is None
                else Detail(
                    shown,
                    title,
                    "A rule: its blocks run left to right, then the move it plays",
                    label=root.label,
                    note_tip="The rule's note, which titles its frame: kept on its first block",
                )
            )
        ref = rows.ref_of(shown)
        if ref is not None:
            return self._ref_detail(manifest, shown, *ref)
        node = rows.node_of(shown)
        name = graph.move_name(node)
        if name is not None:
            move_def = manifest.moves.get(name)
            if move_def is None:
                return None
            return Detail(
                node,
                name,
                self._move_tip(move_def),
                label=move_def.label,
                play=self._playable(name),
            )
        blk = manifest.behaviour.blocks.get(node)
        if blk is None or self._read is None:
            return None
        kind_info = KINDS[blk.kind]
        values = model.params(blk)
        tip = self._block_tip(kind_info, self._read.refused.get(node))
        return Detail(
            node,
            kind_info.title,
            tip,
            kind_info.params,
            {param.name: values.get(param.name) for param in kind_info.params},
            graph.options(manifest, blk.kind),
            blk.label,
        )

    def _ref_detail(
        self, manifest: Manifest, shown: str, block: str, move: str | None
    ) -> Detail | None:
        """A reference or the placeholder: the picker for the move, and the move's own note."""
        if block not in manifest.behaviour.blocks or (
            move is not None and move not in manifest.moves
        ):
            return None
        if move is None:
            plays = Plays(block, None, tuple(manifest.moves), "pick a move")
            return Detail(
                shown, "Move", "No move yet: pick one and the rule runs", plays=plays, note=False
            )
        move_def = manifest.moves[move]
        return Detail(
            shown,
            "Move",
            self._move_tip(move_def),
            label=move_def.label,
            note_tip="A note on this move, kept in the port manifest",
            plays=Plays(block, move, tuple(manifest.moves)),
            play=self._playable(move),
        )

    @staticmethod
    def _block_tip(kind_info: Kind, why: str | None) -> str:
        return "\n".join([kind_info.tip, *([f"{WARN} {why}"] if why else [])])

    @staticmethod
    def _move_tip(move_def: Move) -> str:
        plays = f"plays {move_def.clip}" if move_def.clip else f"plays anim {move_def.anim}"
        return "\n".join(
            [
                f"{kind(move_def)} · {plays}",
                *([f"Note: {move_def.label}"] if move_def.label else []),
            ]
        )

    def _draw(self, manifest: Manifest) -> None:
        reading = self._read
        assert reading is not None
        scope = self.workspace.scope
        total = len(reading.paths)
        key = (
            tuple((trigger.key, trigger.ranks) for trigger in self._triggers),
            total,
            scope,
            theme.current(),
        )
        if key != self._outlined:
            self._outlined = key
            self.outline.set_triggers(self._triggers, total, scope)
        blocks, moves = self._blocks(manifest, reading), self._moves(manifest)
        trigger = self._current()
        free = trigger is None and self.workspace.all_view == CANVAS
        self._laid = None
        if free:
            self._plan = None
            self._canvas(manifest, reading, blocks + moves)
            loose = f" · {len(reading.loose)} loose" if reading.loose else ""
            self.title.setText(
                f"{len(manifest.behaviour.blocks)} blocks · {total} of {model.SEAM_RULES} paths"
                + loose
            )
        else:
            self._draw_rows(manifest, reading, trigger, blocks, moves)
            self.title.setText(
                triggers.says(trigger, total) if trigger is not None else triggers.says_all(total)
            )
        self.hint.setText(HINT if free else SCOPED_HINT if trigger is not None else ORDER_HINT)
        self.mode.setVisible(trigger is None)
        self.mode.set(self.workspace.all_view)
        self.spread.setVisible(free)
        self.add_rule.setVisible(trigger is not None)
        if self._palette != (ALL if free else ""):  # rows take no free blocks
            self._palette = ALL if free else ""
            self.view.set_palette(graph.palette() if free else [])
        self._status()
        here = (scope, self.workspace.all_view)
        if self._scope is not None and self._scope != here:
            self.view.fit()
        self._scope = here

    def _canvas(self, manifest: Manifest, reading: graph.Reading, nodes: list[NodeSpec]) -> None:
        """The stored canvas; with a node selected, all but the rules through it is dimmed."""
        wires = graph.wires(manifest)
        rules = [
            *reading.paths,
            *(open_path for open_paths in self._opens.values() for open_path in open_paths),
        ]
        lit = graph.focus(manifest, rules, self.view.selected())
        if lit is not None:
            nodes = [dataclasses.replace(node, dim=node.id not in lit.nodes) for node in nodes]
        faded = [] if lit is None else [LinkSpec(*wire) for wire in wires if wire not in lit.wires]
        self.view.show(nodes, [LinkSpec(*wire) for wire in wires], faded=faded)

    def _focus(self) -> None:
        """The selection changed: the stored canvas follows it."""
        manifest = self.workspace.manifest
        if manifest is not None and self._read is not None and self._free():
            self._canvas(
                manifest, self._read, self._blocks(manifest, self._read) + self._moves(manifest)
            )

    def _draw_rows(
        self,
        manifest: Manifest,
        reading: graph.Reading,
        trigger: Trigger | None,
        blocks: list[NodeSpec],
        moves: list[NodeSpec],
    ) -> None:
        """`trigger`'s rules as rows (every rule if None): drawn once to measure the nodes, then
        placed."""
        notes = {block_id: block.label for block_id, block in manifest.behaviour.blocks.items()}
        specs, played = {node.id: node for node in blocks}, rows.players(reading.paths)
        if trigger is not None:
            by_move = dict(zip(manifest.moves, moves, strict=True))
            own = self._opens.get(trigger.key, [])
            plan = rows.plan(
                trigger, specs, notes, by_move, played, own, self._tips(manifest, played)
            )
        else:
            opens = [
                (model.trigger_key(manifest, open_path), open_path)
                for open_path in graph.open_rules(manifest)
            ]
            labels = {x.key: triggers.label(x) for x in self._triggers}
            tips = self._tips(manifest, played)
            plan = rows.plan_all(self._triggers, opens, specs, notes, played, labels, tips)
        self._plan = plan
        links = list(plan.links)
        self.view.show(
            [dataclasses.replace(node, position=(0.0, 0.0)) for node in plan.nodes], links
        )
        placed, frames = rows.place(plan, self.view.sizes())
        self._laid = (placed, links, frames)
        self.view.show(placed, links, self._marked(frames))

    def _tips(self, manifest: Manifest, played: Mapping[str, tuple[int, ...]]) -> dict[str, str]:
        """Each move's tip: the rules that play it, by rank and trigger, and its sequence."""
        who = {
            key: triggers.label(trigger) for trigger in self._triggers for key, _ in trigger.rules
        }
        return {
            name: triggers.plays_tip(
                name, [(key, who[key]) for key in played.get(name, ())], graph.then(manifest, name)
            )
            for name in manifest.moves
        }

    @staticmethod
    def _blocks(manifest: Manifest, reading: graph.Reading) -> list[NodeSpec]:
        out = []
        for block_id, blk in manifest.behaviour.blocks.items():
            kind_info = KINDS[blk.kind]
            why = reading.refused.get(block_id)
            marks = [
                *(f"#{number}" for number in reading.priority.get(block_id, [])),
                *([WARN] if why else []),
            ]
            note = [f"Note: {blk.label}"] if blk.label else []
            out.append(
                NodeSpec(
                    block_id,
                    kind_info.title,
                    kind_info.role,
                    blk.position,
                    (graph.IN,),
                    (graph.OUT,),
                    model.summary(manifest, blk),
                    " ".join(marks),
                    block_id in reading.loose,
                    "\n".join([BehaviourPanel._block_tip(kind_info, why), *note]),
                )
            )
        return out

    @staticmethod
    def _moves(manifest: Manifest) -> list[NodeSpec]:
        spots = graph.spots(manifest)
        out = []
        for name, move_def in manifest.moves.items():
            out.append(
                NodeSpec(
                    graph.move_id(name),
                    name,
                    MOVE_ROLE,
                    spots[name],
                    (graph.PLAY,),
                    (graph.WHILE, graph.THEN),
                    tip=BehaviourPanel._move_tip(move_def),
                )
            )
        return out

    def _follow(self, manifest: Manifest, block: str | None) -> None:
        """A block a finding named is picked and framed; a move picked elsewhere is selected."""
        workspace = self.workspace
        if block in manifest.behaviour.blocks:
            self.view.select([block])
            self.view.frame([block])
        elif (
            workspace.move != self._move
            and workspace.move is not None
            and workspace.move in manifest.moves
        ):
            self.view.select([graph.move_id(workspace.move)])
        self._move = workspace.move
