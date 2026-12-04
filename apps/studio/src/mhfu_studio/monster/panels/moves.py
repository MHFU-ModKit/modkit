# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Moves dock: every move of the port, on a base monster's action or its own; an own move
made from the clip on screen, renamed, deleted, its fields and steer edited, and played in the
running game. Its attack windows are drawn on the Timeline. The moves that follow one another are
a sequence, grouped in the table and edited under the picked move. What plays them, and when, is
the Behaviour tab's graph."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mhfu.findings import Finding
from mhfu_port import sequence
from mhfu_port.behaviour import KINDS
from mhfu_port.manifest import DERIVED_TURNS, MOVE_ATTACKS, TURNS, Move
from PySide6.QtWidgets import QAbstractSpinBox, QSpinBox, QVBoxLayout, QWidget

from mhfu_studio.monster import validate
from mhfu_studio.monster.panels.common import kind
from mhfu_studio.monster.panels.sequence import ClipPicker, StepChips
from mhfu_studio.monster.panels.widgets import NoScene
from mhfu_studio.shell.text import plain
from mhfu_studio.ui import findings, kit

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

ROWS = 8
TURN_WORDS = {
    "clip": ("Clip's", "Turns as the clip does: its turn in Clips, or the ring in the view"),
    "still": ("Still", "Does not turn"),
    "hunter": ("Hunter", "Turns toward the target, at most Rate a frame"),
    "away": ("Away", "Turns away from the target, at most Rate a frame"),
    "fixed": ("Fixed", "Turns Angle degrees, spread evenly over Frames AI frames"),
    "aim": ("Aim", "Turns exactly onto the target along the donor's code turn; derived moves"),
}
SHOWN = (*TURNS, *DERIVED_TURNS)
"""The turn modes the row shows: the ones a person picks, then the derived ones."""
GAME_NOTE = (
    "Own moves reach the game from the moves module mhfu-port generates from this file with the"
    " port, not through Copy Lua; a mod or the behaviour graph plays them by name."
)


def row_name(name: str, place: int, count: int) -> str:
    """A move's cell in the table: a step under its head, or a head with its step count."""
    if place:
        return f"   \u2514 {name}"
    return name if count == 1 else f"{name} \u00b7 {count} steps"


def special(box: QSpinBox, text: str) -> QSpinBox:
    """`box` shows `text` at its lowest value, which means "none"."""
    box.setSpecialValueText(text)
    return box


class MovesPanel(kit.Panel):
    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        act = studio.act
        self._loaded: object = None

        self.count = kit.label(role="title", wrap=False)
        self.table = kit.Table(
            ["Move", "Plays on", "Clip", "Attacks"],
            tip="Your moves: on one of the base monster's actions, or your own, which the move"
            " player plays whole. The moves that follow one another are grouped under the first."
            " Click one to watch it.",
            name="moves_table",
        )
        self.table.picked.connect(
            lambda name: (
                act("pick move", lambda: workspace.select_move(str(name)))() if name else None
            )
        )
        self.new = kit.button(
            "New from the clip on screen",
            tip="Makes an own move that plays the clip on screen, named after it",
            on=act("new move", workspace.new_move),
            role="primary",
            icon="ph.plus",
            name="new_move",
        )
        self.delete = kit.button(
            "Delete",
            tip="Deletes the picked move; refused while another move, a block or an effect uses it",
            on=act("delete move", workspace.delete_move),
            icon="ph.trash",
            name="delete_move",
        )

        self.editor = kit.Section("This move", tip="The picked own move: what the game plays")
        self.title = kit.label(role="title", wrap=False)
        self.seq = self._sequence_section()
        self.clip = kit.label(role="muted")
        self.play_clip = kit.button(
            "Play its clip",
            tip="Puts the move's clip back on screen, turning as the move steers",
            on=act("play move", lambda: workspace.select_move(workspace.move or "")),
            icon="ph.play",
            name="play_clip",
        )
        self.in_game = kit.button(
            "Play in game",
            tip="Saves, sends the port's clips and moves modules to the memory stick and asks the"
            " running game's port to play this move (MHFU_LANE's PPSSPP, else the one running)",
            on=act(
                "play move in game", lambda: workspace.play_move_in_game(self.force.isChecked())
            ),
            icon="ph.game-controller",
            name="in_game",
        )
        self.force = kit.check("Force", tip=KINDS["force"].tip, on=lambda _: None, name="force")
        self.game_hint = kit.label(role="muted")
        self.pair_note = kit.label(role="muted")
        form = kit.Form()
        self.name = kit.text_field(
            tip="The move's name: a mod or a block plays it by this name; renaming follows them",
            placeholder="move name",
            name="move_name",
        )
        self.name.editingFinished.connect(self._rename)
        form.row("Name", self.name)
        self.length = special(
            kit.integer(
                name="length",
                tip="AI frames from the clip's start to the move's end; the lowest is until the"
                " clip ends",
                low=0,
                high=0xFFFF,
                on=lambda value: act("length", lambda: workspace.set_move(length=value or None))(),
            ),
            "until the clip ends",
        )
        self.length.setSuffix(" AI frames")
        form.row("Length", self.length)
        self.hub = kit.check(
            "The base monster's hub",
            tip="Rides the action the base monster's brain picks its next move from, which"
            " hands back to the brain once the clip ends; untick to give another",
            on=lambda checked: act(
                "carrier", lambda: self._carrier(None if checked else self._a_hub())
            )(),
            name="hub",
        )
        self.main = kit.integer(
            tip="The carrier's main state: the base monster's action the move rides",
            low=0,
            high=7,
            on=lambda _: act("carrier", lambda: self._carrier(self._typed()))(),
            name="main",
        )
        self.sub = kit.integer(
            tip="The carrier's sub state",
            low=0,
            high=255,
            on=lambda _: act("carrier", lambda: self._carrier(self._typed()))(),
            name="sub_state",
        )
        form.row("Carrier", kit.row(self.hub, self.main, self.sub, stretch=True))
        self.host_attacks = kit.check(
            "Keep the base monster's",
            tip="Keeps the attacks and effects the base monster's own clip in this anim spawns;"
            " by default only your attack windows hit",
            on=lambda checked: act(
                "host attacks", lambda: workspace.set_move(host_attacks=checked)
            )(),
            name="host_attacks",
        )
        form.row("Base attacks", self.host_attacks)
        self.after = kit.choice(
            [],
            tip="The move played when this one ends; none: the base monster's brain picks",
            on=lambda name: act("after", lambda: workspace.set_move(after=name or None))(),
            name="after",
        )
        form.row("Then", self.after)

        steer = kit.Form()
        self.turn = kit.Segmented(
            [(turn, TURN_WORDS[turn][0]) for turn in SHOWN],
            tip="How the move turns the monster",
            tips={turn: TURN_WORDS[turn][1] for turn in SHOWN},
            on=lambda turn: act("turn", lambda: workspace.set_steer(turn=turn))(),
            name="turn_mode",
        )
        steer.row("Turn", self.turn)
        self.rate = special(
            kit.integer(
                name="turn_rate",
                tip="Most YAW units a frame it turns (65536 a full turn); the lowest is the base"
                " monster's charge's",
                low=0,
                high=0xFFFF,
                on=lambda value: act("rate", lambda: workspace.set_steer(rate=value or None))(),
            ),
            "the charge's",
        )
        self.rate_label = steer.row("Rate", self.rate)
        self.angle = kit.number(
            tip="Degrees it turns over the move, + the way YAW grows (to its left); the ring in"
            " the view drags it too",
            low=-359,
            high=359,
            suffix="°",
            on=lambda value: act("angle", lambda: workspace.set_steer(angle=value))(),
            name="angle",
        )
        self.angle_label = steer.row("Angle", self.angle)
        self.frames = kit.integer(
            tip="AI frames the fixed turn is spread over",
            low=1,
            high=0x7FFF,
            on=lambda value: act("frames", lambda: workspace.set_steer(frames=value))(),
            name="frames",
        )
        self.frames_label = steer.row("Over", self.frames)
        self.walls = kit.check(
            "A wall ahead ends it",
            tip="Ends the move when the monster runs into a wall in the way it travels",
            on=lambda checked: act("walls", lambda: workspace.set_steer(walls=checked))(),
            name="walls",
        )
        steer.row("Walls", self.walls)
        self.dir = kit.number(
            tip="Which way it travels against its facing, for the walls: 0 forward, 180 back",
            low=-180,
            high=180,
            suffix="°",
            on=lambda value: act("travel", lambda: workspace.set_steer(dir=value))(),
            name="dir",
        )
        steer.row("Travels", self.dir)

        self.attacks = kit.Items(
            tip="The move's attacks: each spawns when the clip reaches its first frame and ends"
            " at its last. Click one to pick it on the Timeline.",
            empty="No attacks yet: drag on the Timeline's attack lanes to add one",
            name="attacks",
        )
        self.attacks.setMaximumHeight(110)
        self.attacks.picked.connect(
            lambda index: act("pick attack", lambda: setattr(workspace, "picked_window", index))()
        )
        self.attacks_note = kit.label(
            f"Drag on the Timeline's attack lanes to add or move one; {MOVE_ATTACKS} at most.",
            role="muted",
        )
        self.found = QWidget()
        self.found_lay = QVBoxLayout(self.found)
        self.found_lay.setContentsMargins(0, 0, 0, 0)
        self._found_key: object = None
        #: the own moves' checks, and the manifest they were made for
        self._checked: tuple[object, list[Finding]] = (None, [])

        self.own_body = QWidget()
        body = QVBoxLayout(self.own_body)
        body.setContentsMargins(0, 0, 0, 0)
        parts: tuple[QWidget, ...] = (
            form,
            kit.label("Turn and walls", role="caps"),
            steer,
            kit.label("Attacks", role="caps"),
            self.attacks,
            self.attacks_note,
        )
        for widget in parts:
            body.addWidget(widget)
        top: tuple[QWidget, ...] = (
            self.title,
            self.seq,
            kit.row(self.clip, self.play_clip, self.in_game, self.force, stretch=True),
            self.game_hint,
            self.pair_note,
            self.own_body,
            self.found,
        )
        for widget in top:
            self.editor.body.addWidget(widget)

        self.behaviour = kit.button(
            "Open the behaviour graph",
            tip="Opens the Behaviour tab: the events, states and conditions that play your moves",
            on=act("open behaviour", lambda: workspace.focus("Behaviour")),
            icon="ph.tree-structure",
            name="behaviour",
        )
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        shown: tuple[QWidget, ...] = (
            self.count,
            self.table,
            kit.row(self.new, self.delete, stretch=True),
            self.editor,
            kit.row(self.behaviour, stretch=True),
            kit.label(GAME_NOTE, role="muted"),
        )
        for widget in shown:
            lay.addWidget(widget)
        lay.addStretch(1)
        self.no_scene = NoScene(studio)
        self.no_scene.say(
            "No port manifest",
            "Moves live in a port manifest. Open one (ports/<name>.toml).",
        )
        self.pages = kit.Pages(page, self.no_scene)
        self.body.addWidget(self.pages)
        for box in (self.length, self.main, self.sub, self.rate, self.angle, self.frames, self.dir):
            box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

    def _sequence_section(self) -> kit.Section:
        """The picked move's sequence: a chip per step, the edits, the clip picker."""
        workspace, act = self.workspace, self.studio.act
        sec = kit.Section(
            "Sequence", tip="The moves that follow one another, each handing to the next by Then"
        )
        #: how the picker was opened, and for which move
        self._picking: tuple[str, str] | None = None
        self.chips = StepChips()
        self.chips.picked.connect(
            lambda name: act("pick step", lambda: workspace.select_move(name))()
        )
        self.add_step = kit.button(
            "Add step after",
            tip="Lists the clips best fit first after this move's clip, and puts the one you click"
            " in a new own move that follows this one",
            on=lambda: self._open("add"),
            icon="ph.plus",
            name="add_step",
        )
        self.change_clip = kit.button(
            "Change clip",
            tip="Lists the clips best fit first after the step before, and plays the one you"
            " click in this step",
            on=lambda: self._open("change"),
            icon="ph.swap",
            name="change_clip",
        )
        self.remove_step = kit.button(
            "Remove step",
            tip="Deletes this step; the move before it hands to the move after it. Refused while"
            " a block or an effect names it.",
            on=act("remove step", workspace.remove_step),
            icon="ph.trash",
            name="remove_step",
        )
        self.earlier = kit.button(
            "Earlier",
            tip="Swaps this step with the one before it",
            on=act("earlier", lambda: workspace.move_step(-1)),
            icon="ph.arrow-left",
            name="earlier",
        )
        self.later = kit.button(
            "Later",
            tip="Swaps this step with the one after it",
            on=act("later", lambda: workspace.move_step(1)),
            icon="ph.arrow-right",
            name="later",
        )
        self.split = kit.button(
            "Split here",
            tip="Ends the sequence before this step, which starts one of its own",
            on=act("split sequence", workspace.split_step),
            icon="ph.link-break",
            name="split",
        )
        self.play_seq = kit.button(
            "Play sequence",
            tip="Plays the sequence from its first step, each clip after the other at the game's"
            " speed, each turning as its move steers",
            on=act("play sequence", workspace.play_sequence),
            icon="ph.play",
            name="play_seq",
        )
        self.picker = ClipPicker(workspace, self.studio)
        self.picker.picked.connect(self._picked)
        self.picker.cancelled.connect(self._close_picker)
        self.picker.hide()
        for widget in (
            self.chips,
            kit.row(self.add_step, self.change_clip, self.remove_step, stretch=True),
            kit.row(self.earlier, self.later, self.split, self.play_seq, stretch=True),
            self.picker,
        ):
            sec.body.addWidget(widget)
        return sec

    # acting

    def _open(self, mode: str) -> None:
        if self.workspace.move is not None:
            self._picking = mode, self.workspace.move
            self._show_picker()

    def _close_picker(self) -> None:
        self._picking = None
        self.picker.hide()

    def _picked(self, clip: str) -> None:
        mode = self._picking[0] if self._picking else ""
        self._close_picker()
        if mode == "add":
            self.studio.act("add step", lambda: self.workspace.add_step(clip))()
        elif mode == "change":
            self.studio.act("change clip", lambda: self.workspace.set_step_clip(clip))()

    def _show_picker(self) -> None:
        """The picker for the move it was opened for, ranked after the clip it follows."""
        workspace, manifest = self.workspace, self.workspace.manifest
        if self._picking is None or manifest is None or workspace.move != self._picking[1]:
            self._close_picker()
            return
        mode, name = self._picking
        steps = workspace.sequence_of()
        index = steps.index(name)
        if mode == "add":
            after, title = manifest.moves[name].clip, f"A step after {name}"
        else:
            after = manifest.moves[steps[index - 1]].clip if index else None
            title = f"The clip of {name}"
        self.picker.show_after(after, title)
        self.picker.show()

    def _rename(self) -> None:
        new = self.name.text().strip()
        if new and new != self.workspace.move:
            self.studio.act("rename move", lambda: self.workspace.rename_move(new))()

    def _carrier(self, pair: tuple[int, int] | None) -> None:
        self.workspace.set_move(carrier=pair)

    def _typed(self) -> tuple[int, int]:
        return self.main.value(), self.sub.value()

    def _a_hub(self) -> tuple[int, int]:
        """The base monster's first hub, to start an own carrier from."""
        host_intel = self.workspace.host_intel()
        hubs = [] if host_intel is None else list(host_intel.hubs)
        return hubs[0] if hubs else (0, 0)

    # showing

    def sync(self) -> None:
        workspace, manifest = self.workspace, self.workspace.manifest
        self.pages.show_page(manifest is not None)
        if manifest is None:
            return
        own = sum(move_def.own for move_def in manifest.moves.values())
        self.count.setText(f"{len(manifest.moves)} moves, {own} of them own")
        rows, data, tips = [], [], []
        for steps in sequence.groups(manifest).values():
            for position, step_name in enumerate(steps):
                move_def = manifest.moves[step_name]
                shown = row_name(step_name, position, len(steps))
                rows.append(
                    [
                        shown,
                        kind(move_def),
                        move_def.clip or f"anim {move_def.anim}",
                        self._attacks(move_def),
                    ]
                )
                data.append(step_name)
                tips.append(
                    move_def.label or ("" if move_def.pair is None else "edit it in Actions")
                )
        self.table.set_rows(rows, data, tips=tips)
        self.table.fit(ROWS)
        self.table.select_data(workspace.move)
        viewport = workspace.viewport
        self.new.setEnabled(viewport is not None and viewport.clip is not None)
        picked = None if workspace.move is None else manifest.moves.get(workspace.move)
        self.delete.setEnabled(picked is not None)
        self.editor.setVisible(picked is not None)
        if picked is None:
            self._close_picker()
        if picked is not None and workspace.move is not None:
            self._sync_move(workspace.move, picked)
        findings.take(
            workspace, {validate.MOVE_WINDOWS: self.attacks, validate.MOVE_CLIP: self.play_clip}
        )

    @staticmethod
    def _attacks(move_def: Move) -> str:
        if move_def.pair is not None:
            return "the action's"
        return ", ".join(str(attack.id) for attack in move_def.attacks) or "·"

    def _sync_move(self, name: str, move_def: Move) -> None:
        workspace, manifest = self.workspace, self.workspace.manifest
        assert manifest is not None
        self.title.setText(f"{name} · {kind(move_def)}")
        own = move_def.pair is None
        self.own_body.setVisible(own)
        self.pair_note.setVisible(not own)
        self.pair_note.setText(
            f"Rides the base monster's ({move_def.main},{move_def.sub}): its clip and timing are "
            "in Actions."
        )
        slot = workspace.move_slot(move_def)
        on_screen = workspace.own_move_on_screen() is not None
        where = "" if slot is None else f" (anim {slot})" if slot >= 0 else " (in no anim)"
        self.clip.setText(f"Plays {move_def.clip or 'anim'}{where}")
        self.play_clip.setVisible(own and not on_screen)
        why = workspace.play_move_blocker()
        self.in_game.setEnabled(why is None)
        self.force.setEnabled(why is None)
        self.game_hint.setText(f"Play in game: {why}" if why else "")
        self.game_hint.setVisible(why is not None)
        if name != self._loaded:
            self._loaded = name
            kit.put(self.name, name)
        if own:
            self._sync_own(name, move_def)
        self._sync_sequence(name, own)
        self._findings(name)

    def _sync_sequence(self, name: str, own: bool) -> None:
        workspace = self.workspace
        steps = workspace.sequence_of(name)
        index = steps.index(name)
        self.chips.show_steps([workspace.step_of(step_name) for step_name in steps], name)
        for widget in (self.add_step, self.change_clip, self.remove_step):
            widget.setEnabled(own)
        self.earlier.setEnabled(index > 0)
        self.later.setEnabled(index < len(steps) - 1)
        self.split.setEnabled(index > 0)
        if self._picking is not None:
            self._show_picker()

    def _sync_own(self, name: str, move_def: Move) -> None:
        workspace, manifest = self.workspace, self.workspace.manifest
        assert manifest is not None
        kit.put(self.length, move_def.length or 0)
        kit.put(self.hub, move_def.carrier is None)
        main, sub = move_def.carrier if move_def.carrier is not None else self._a_hub()
        kit.put(self.main, main)
        kit.put(self.sub, sub)
        self.main.setEnabled(move_def.carrier is not None)
        self.sub.setEnabled(move_def.carrier is not None)
        kit.put(self.host_attacks, move_def.host_attacks)
        others = [
            (other_name, f"{other_name} \u00b7 {kind(other_move)}")
            for other_name, other_move in manifest.moves.items()
            if other_name != name
        ]
        kit.refill(self.after, [("", "the brain picks"), *others], move_def.after or "")
        steer = move_def.steer
        kit.put(self.turn, steer.turn)
        for derived in DERIVED_TURNS:  # one the move has no code turn for would be refused
            self.turn.buttons[derived].setEnabled(bool(move_def.code_turn))
        steers = steer.turn in ("hunter", "away")
        self.rate.setVisible(steers)
        self.rate_label.setVisible(steers)
        fixed = steer.turn == "fixed"
        for label in (self.angle_label, self.frames_label):
            label.setVisible(fixed)
        self.angle.setVisible(fixed)
        self.frames.setVisible(fixed)
        kit.put(self.rate, steer.rate or 0)
        kit.put(self.angle, steer.angle or 0.0)
        kit.put(self.frames, steer.frames or 1)
        kit.put(self.walls, steer.walls)
        kit.put(self.dir, steer.dir)
        items = []
        for index, attack in enumerate(move_def.attacks):
            rec = workspace.attack_record(attack.id)
            what = "no record" if rec is None else f"power {rec.power}, hit group {rec.volume}"
            span = (
                f"frame {attack.frame} on"
                if attack.end is None
                else f"frames {attack.frame}-{attack.end}"
            )
            items.append(
                kit.Item(
                    f"attack {attack.id}: {span} ({what})",
                    index,
                    attack.label or "",
                    "error" if rec is None and workspace.host_attacks() is not None else None,
                )
            )
        self.attacks.set_items(items)
        if workspace.picked_window is not None and workspace.picked_window < self.attacks.count():
            self.attacks.setCurrentRow(workspace.picked_window)

    def _checks(self) -> list[Finding]:
        """What the game will refuse or never reach in the own moves, once per manifest."""
        doc = self.workspace.doc
        if doc is None:
            return []
        manifest = doc.manifest
        if self._checked[0] is not manifest:
            self._checked = (
                manifest,
                validate.own_moves(manifest, doc.pac, doc.intel, doc.sources),
            )
        return self._checked[1]

    def _findings(self, name: str) -> None:
        """The checks on this move."""
        found = [finding for finding in self._checks() if finding.target == ("moves", name)]
        key = tuple(found)
        if key != self._found_key:
            self._found_key = key
            while (item := self.found_lay.takeAt(0)) is not None:
                if (widget := item.widget()) is not None:
                    widget.deleteLater()
            for finding in found:
                alert = kit.Alert(plain(finding.message), finding.level)
                alert.setToolTip(finding.code)
                self.found_lay.addWidget(alert)
        self.found.setVisible(bool(found))
