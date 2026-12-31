# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Clips panel: every clip of the original by its id there, the anim it plays in, what is
really in that anim (an idle copy plays idle, and forcing it looks exactly like a failed
override), and its name; naming, placing and Play in game."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mhfu.findings import Level
from mhfu_port import continuity, donors
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.monster import clips, validate
from mhfu_studio.monster.clip_browser import SourceClip
from mhfu_studio.monster.clips import SlotCoverage, Vocabulary
from mhfu_studio.monster.render.playback import DEFAULT_SPEED, wall_clock
from mhfu_studio.ui import findings, kit

from .common import COVERAGE
from .widgets import NoScene

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

KINDS = (clips.CARRIED, clips.FILLER, clips.HOST, clips.ALTERED)
KIND_TIPS = {
    clips.CARRIED: "The original's own clip, intact: forcing this anim plays the move you ported",
    clips.FILLER: "A copy of the idle clip where the original had nothing: forcing it plays"
    " idle, which looks exactly like an override that never fired",
    clips.HOST: "The base monster's own clip, left in place: its motion on your skeleton",
    clips.ALTERED: "Matches neither the original's clip nor the base monster's",
}
FILLER_WARNING = (
    "{n} anims are idle copies. Forcing one plays idle, which looks just like an override that"
    " never fired: check the kind before blaming the script."
)
BUILD_TIP = (
    "The build a name typed here is keyed to. Anim numbers are per build: rebuild the port and"
    " they can shift, so every name remembers the build and its clip's length."
)
#: a name's health in words
STATUS = {
    clips.MOVED: "moved",
    clips.AMBIGUOUS: "unclear",
    clips.LOST: "gone",
    clips.UNCHECKABLE: "unchecked",
}
UNPLACED = "in no anim: the base monster has no anim left for it"
ORDERS = (("id", "By id"), ("fit", "Fits after the one on screen"))
FIT_COLUMN = 5


def _page() -> tuple[QWidget, QVBoxLayout]:
    widget = QWidget()
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    return widget, lay


class ClipsPanel(kit.Panel):
    """Every clip: play one, see what it really holds, name it, place it."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__(scroll=False)
        self.workspace, self.studio = workspace, studio
        self._picked: tuple[str, int] | None = None
        #: the row whose name and label the boxes were loaded with
        self._loaded: tuple[str, int] | None = None
        #: the row the arrow keys just played, so the click that follows does not replay it
        self._stepped_to: object = None
        self._rows: list[SourceClip] = []
        page, lay = _page()

        self.count = kit.label(role="title", wrap=False)
        lay.addWidget(self.count)

        self.kinds: dict[str, tuple[kit.Swatch, kit.Alert]] = {}
        row: list[QWidget] = []
        for kind in KINDS:
            swatch = kit.Swatch(COVERAGE[kind], KIND_TIPS[kind])
            text = kit.Alert(level=None, wrap=False)
            text.setToolTip(KIND_TIPS[kind])
            self.kinds[kind] = (swatch, text)
            row += [swatch, text]
        self.kind_row = kit.row(*row, stretch=True)
        lay.addWidget(self.kind_row)
        self.filler = kit.Alert()
        self.filler.setToolTip(KIND_TIPS[clips.FILLER])
        self.dropped = kit.label(role="muted")
        self.dropped.setToolTip(
            "The base monster has no anim left for these clips of the original: they are not"
            " in this build. Place one over another clip to put it in."
        )
        self.notes = kit.label(role="muted")
        self.health = kit.Alert()
        self.suspect = kit.Items(
            tip="Names that stopped meaning what they say in this build; hover one for why",
            name="suspect",
        )
        self.suspect.setMaximumHeight(110)
        for widget in (self.filler, self.dropped, self.notes, self.health, self.suspect):
            lay.addWidget(widget)

        self.filter = kit.text_field(
            tip="Shows only the clips whose id, stream, anim #, name, kind or label contains this"
            " text ('stream 2', 'unnamed')",
            placeholder="Filter: id, stream 2, anim #, name, kind, label",
            name="filter_clips",
        )
        self.filter.textChanged.connect(self._filter)
        lay.addWidget(self.filter)
        self.order = kit.Segmented(
            list(ORDERS),
            tip="By id: the original's order. Fits after the one on screen: best first by how"
            " well each clip's first pose continues where the clip on screen ends, to find the"
            " next part of a chain.",
            on=lambda value: self.studio.act(
                "order clips", lambda: setattr(self.workspace, "clip_order", value)
            )(),
            current=workspace.clip_order,
            name="clip_order",
        )
        self.order_note = kit.label(role="muted")
        lay.addWidget(kit.row(self.order, stretch=True))
        lay.addWidget(self.order_note)
        self.table = kit.Table(
            ["Id", "Anim", "Frames", "Travel", "Name", "Fit", "Used in"],
            tip="Every clip of the original by the id it has there, and the anim"
            " that plays it: what a script passes to force it. Click one, or step with the arrow"
            " keys, to play it from the start; a clip that repeats says loop after its frames;"
            " Travel is how far the clip carries the body; Fit, when ordered by it, is the mean"
            " angle between the clip on screen's last pose and this clip's first; Used in names"
            " the moves that play it.",
            swatch_column=1,
            name="clips_table",
        )
        self.table.picked.connect(self._clicked)
        self.table.currentCellChanged.connect(self._stepped)
        lay.addWidget(self.table, 1)

        self.editor = kit.Section("Name the clip", tip="Write a name and a label into the manifest")
        self.slot = kit.label(role="title", wrap=False)
        self.slot_swatch = kit.Swatch()
        self.slot_kind = kit.label(wrap=False)
        self.editor.body.addWidget(
            kit.row(self.slot, self.slot_swatch, self.slot_kind, stretch=True)
        )
        self.why = kit.Alert(level=None, role="muted")
        self.editor.body.addWidget(self.why)
        form = kit.Form()
        self.name = kit.text_field(
            tip="The clip's key in the manifest (letters, digits, - and _). Moves name their clip"
            " by it; renaming follows them. Naming moves no clip. Return goes on to Shows.",
            placeholder="clip_07",
            name="clip_name",
        )
        self.label = kit.text_field(
            tip="What the clip shows, in your words: 'tail sweep', 'roar'. Return applies and"
            " plays the next clip.",
            placeholder="tail sweep",
            name="clip_label",
        )
        self.name.returnPressed.connect(self.label.setFocus)
        self.label.returnPressed.connect(self._apply_next)
        form.row("Name", self.name)
        form.row("Shows", self.label)
        self.anim = kit.integer(
            tip="The anim (executor entry) to play this clip in. Place pins it there; a clip"
            " pinned there swaps into this one's anim, any other takes the anim this frees.",
            low=0,
            high=0,
            name="anim",
        )
        self.place = kit.button(
            "Place",
            tip="Moves the clip to the anim beside; the port is built again. Undo takes it back.",
            on=self._place,
            icon="ph.swap",
            name="move_clip",
        )
        form.row("Anim", kit.row(self.anim, self.place, stretch=True))
        self.turn = kit.number(
            tip="Degrees the monster turns over the clip, + the way YAW grows (to its left):"
            " clips like a turn on the spot carry none of their own. The ring in the view"
            " drags it too.",
            low=-359,
            high=359,
            suffix="\u00b0",
            on=lambda value: self.studio.act(
                "clip turn", lambda: self.workspace.set_clip_turn(value)
            )(),
            name="turn_degrees",
        )
        self.own_turn = kit.button(
            "Its own",
            tip="Drops the turn set here: the clip turns as its own body does",
            on=self.studio.act("clip turn", lambda: self.workspace.set_clip_turn(None)),
            icon="ph.arrow-counter-clockwise",
            name="own_turn",
        )
        self.gizmo = kit.check(
            "Ring",
            tip="Shows the turn gizmo on the floor of the view (T)",
            on=lambda checked: self.studio.act("turn gizmo", lambda: self._gizmo(checked))(),
            checked=True,
            name="gizmo",
        )
        self.turn_label = form.row("Turn", kit.row(self.turn, self.own_turn, self.gizmo))
        self.editor.body.addWidget(form)
        self.apply = kit.button(
            "Apply",
            tip="Writes the name and label into the manifest, keyed to this build",
            on=self._apply,
            icon="ph.check",
            name="apply",
        )
        self.in_game = kit.button(
            "Play in game",
            tip="Holds this clip's anim on the running game's big monster through the"
            " framework's cli_bridge.lua (MHFU_LANE's PPSSPP, else the one running)",
            on=self.studio.act("play in game", self.workspace.play_in_game),
            icon="ph.play",
            name="in_game",
        )
        self.release = kit.button(
            "Release",
            tip="Lets the big monster's own brain pick its moves again",
            on=self.studio.act("release", self.workspace.release_in_game),
            icon="ph.square",
            name="release",
        )
        self.new_move = kit.button(
            "New move",
            tip="Makes an own move that plays this clip, in Moves: its attacks, turn and what"
            " follows it",
            on=self.studio.act("new move", self._new_move),
            icon="ph.plus",
            name="new_move",
        )
        self.editor.body.addWidget(
            kit.row(self.apply, self.in_game, self.release, self.new_move, stretch=True)
        )
        self.edit_hint = kit.label(role="muted")
        self.editor.body.addWidget(self.edit_hint)
        lay.addWidget(self.editor)

        self.more = kit.More(tip="Which build the names are keyed to", name="more")
        self.build = kit.label(role="mono", selectable=True)
        self.build.setToolTip(BUILD_TIP)
        self.more.body.addWidget(self.build)
        lay.addWidget(self.more)

        self.empty = NoScene(studio)
        self.pages = kit.Pages(page, self.empty)
        self.body.addWidget(self.pages)

    # acting

    def _filter(self, text: str) -> None:
        self.studio.act("filter clips", lambda: setattr(self.workspace, "clip_filter", text))()

    def _play(self, key: object) -> None:
        if not isinstance(key, tuple):
            return
        what, clip_id = key
        if what == "clip":
            self.studio.act(f"play clip {clip_id}", lambda: self.workspace.play_source(clip_id))()
        else:
            self.studio.act(f"play anim {clip_id}", lambda: self.workspace.play_slot(clip_id))()

    def _stepped(self, row: int, _col: int, before: int, _before_col: int) -> None:
        """A new current row plays: the arrow keys, or the press of a click."""
        item = self.table.item(row, 0)
        if row != before and item is not None:
            self._stepped_to = item.data(Qt.ItemDataRole.UserRole)
            self._play(self._stepped_to)

    def _clicked(self, key: object) -> None:
        """A click replays from the start, unless its own press just played the row."""
        if key != self._stepped_to:
            self._play(key)
        self._stepped_to = None

    def _apply(self) -> None:
        def run() -> None:
            self.workspace.name_buf, self.workspace.label_buf = self.name.text(), self.label.text()
            self.workspace.label()

        self.studio.act("name clip", run)()

    def _apply_next(self) -> None:
        """Apply, then the next row plays, the name box ready for it."""
        name, label = self.name.text().strip(), self.label.text()
        self._apply()
        clip = None if self.workspace.manifest is None else self.workspace.manifest.clips.get(name)
        if clip is None or clip.label != label:
            return  # refused: stay on the clip
        keys = [row.key for row in self._rows]
        if self._picked in keys and keys.index(self._picked) + 1 < len(keys):
            self._play(keys[keys.index(self._picked) + 1])
        self.name.setText(self.workspace.name_buf)
        self.label.setText(self.workspace.label_buf)
        self.name.setFocus()
        self.name.selectAll()

    def _gizmo(self, enabled: bool) -> None:
        self.workspace.turn.shown = enabled

    def _new_move(self) -> None:
        before = self.workspace.manifest
        self.workspace.new_move()
        if self.workspace.manifest is not before:
            self.workspace.focus("Moves")

    def _place(self) -> None:
        def run() -> None:
            self.workspace.name_buf = self.name.text()
            self.workspace.place_clip(self.anim.value())

        self.studio.act("place clip", run)()

    # showing

    def sync(self) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        has = scene is not None and bool(scene.clips)
        self.pages.show_page(has)
        if scene is None or not has:
            if scene is not None:
                self.empty.say("No clips", "This PAC has no animation in it.")
            return
        vocab = workspace.vocabulary()
        self._rows = workspace.source_rows()
        donor = workspace.browser() is not None and any(row.id is not None for row in self._rows)
        self._picked = self._editing()
        if donor:
            ids = [row for row in self._rows if row.id is not None]
            streams = len({row.place[0] for row in ids if row.place})
            named = sum(bool(row.name) for row in ids)
            where = f" in {streams} streams" if streams else ""
            self.count.setText(f"{len(ids)} clips{where}, {named} named")
        else:
            self.count.setText(
                f"{len(scene.clips)} clips, {sum(clip.loop for clip in scene.clips)} looping"
            )
        self.build.setText(f"build {vocab.build}" if vocab.build else "build not identified")
        self._coverage(vocab)
        self.table.setColumnHidden(0, not donor)
        self._table(vocab)
        self._editor(vocab)
        findings.take(workspace, {validate.CLIP_NAME: self.name})

    def _editing(self) -> tuple[str, int] | None:
        """The row picked for naming: the one in the picked anim, else a clip in none."""
        workspace = self.workspace
        if workspace.edit_slot is not None:
            return next((row.key for row in self._rows if row.entry == workspace.edit_slot), None)
        if workspace.edit_clip is not None and any(
            row.id == workspace.edit_clip for row in self._rows
        ):
            return "clip", workspace.edit_clip
        return None

    def _playing(self) -> tuple[str, int] | None:
        viewport = self.workspace.viewport
        clip = None if viewport is None else viewport.clip
        if clip is None:
            return None
        cid = self.workspace.playing_clip()
        if cid is not None and any(row.id == cid for row in self._rows):
            return "clip", cid
        return "anim", clip.slot

    def _coverage(self, vocab: Vocabulary) -> None:
        cov = vocab.coverage
        counts = cov.counts()
        self.kind_row.setVisible(cov.has_source)
        for kind, (swatch, text) in self.kinds.items():
            text.setText(f"{counts[kind]} {clips.KIND_WORDS[kind][counts[kind] != 1]}")
            text.set_level("warning" if kind == clips.FILLER and counts[kind] else None)
            text.setVisible(bool(counts[kind]))
            swatch.setVisible(bool(counts[kind]))
        self.filler.setText(FILLER_WARNING.format(n=counts[clips.FILLER]))
        self.filler.setVisible(cov.has_source and counts[clips.FILLER] > 0)
        out = [row.id for row in self._rows if row.id is not None and row.entry is None]
        self.dropped.setText(
            f"{len(out)} of the original's clips are in no anim: " + ", ".join(map(str, out))
        )
        self.dropped.setVisible(bool(out))
        notes = [
            *vocab.notes,
            *([self.workspace.browser_note] if self.workspace.browser_note else []),
        ]
        self.notes.setText("\n".join(f"• {note}" for note in notes))
        self.notes.setVisible(bool(notes))
        bad = vocab.suspect
        self.health.setText(f"{len(bad)} name(s) do not match this build")
        self.health.setVisible(bool(bad))
        self.suspect.setVisible(bool(bad))
        self.suspect.set_items(
            [
                kit.Item(
                    f"{track.name} (anim {track.slot}): {STATUS[track.status]}",
                    track.slot,
                    track.message,
                    "warning",
                )
                for track in bad
            ]
        )

    def _table(self, vocab: Vocabulary) -> None:
        workspace, viewport = self.workspace, self.workspace.viewport
        kit.put(self.filter, workspace.clip_filter)
        needle = workspace.clip_filter.strip().lower()
        speed = (
            DEFAULT_SPEED if viewport is None or viewport.actor is None else viewport.playback.speed
        )
        fit = self._fits()
        manifest = workspace.manifest
        game = "" if manifest is None else donors.game(manifest.source.game).name
        rows, data, colors, tips, levels = [], [], [], [], []
        for row in rated_first(self._rows, fit):
            cov = None if row.entry is None else vocab.coverage.slots.get(row.entry)
            text = " ".join(
                [
                    "" if row.id is None else f"{row.id}{stream_text(row)}",
                    f"anim {row.entry}" if row.entry is not None else "unplaced",
                    row.name or "unnamed",
                    kind_text(cov),
                    row.label,
                    *row.used,
                ]
            )
            if needle and needle not in text.lower():
                continue
            rated = None if row.id is None else fit.get(row.id)
            net = 0.0 if row.entry is None else workspace.travel(row.entry)[0]
            rows.append(
                (
                    "" if row.id is None else str(row.id),
                    "·" if row.entry is None else str(row.entry),
                    f"{row.frames} loop" if row.loop else str(row.frames),
                    f"{net:.0f}" if net >= 1.0 else "",
                    row.name,
                    fit_text(rated),
                    ", ".join(row.used),
                )
            )
            data.append(row.key)
            colors.append(None if cov is None else COVERAGE[cov.kind])
            tips.append(row_tip(row, game, cov, speed, rated))
            levels.append(level_of(cov))
        playing = self._playing()
        with QSignalBlocker(self.table):
            self.table.set_rows(rows, data, colors=colors, tips=tips, levels=levels)
            if playing is None:
                self.table.clearSelection()
            else:
                self.table.select_data(playing)

    def _fits(self) -> dict[int, float]:
        """How well each clip follows the one on screen, when the table is ordered by it."""
        workspace = self.workspace
        kit.put(self.order, workspace.clip_order)
        by_fit = workspace.clip_order == "fit"
        self.table.setColumnHidden(FIT_COLUMN, not by_fit)
        fit = workspace.fits_after() if by_fit else {}
        self.order_note.setVisible(by_fit and not fit)
        self.order_note.setText(
            workspace.ends_note or "Play a clip of the original to rank the rest by it"
        )
        return fit

    def _editor(self, vocab: Vocabulary) -> None:
        workspace = self.workspace
        row = next((row for row in self._rows if row.key == self._picked), None)
        editing = workspace.manifest is not None and row is not None
        for widget in (self.slot, self.why, self.name, self.label, self.apply, self.slot_kind):
            widget.setVisible(editing)
        placeable = editing and row is not None and row.id is not None
        self.anim.setVisible(placeable)
        self.place.setVisible(placeable)
        self.slot_swatch.setVisible(False)
        if workspace.manifest is None:
            self.edit_hint.setText("Names and labels live in a manifest: open a port manifest.")
        elif row is None:
            self.edit_hint.setText("Click a clip above to play it and name it.")
        elif row.entry is None:
            self.edit_hint.setText("Place it in an anim to play it in the game.")
        self.edit_hint.setVisible(not editing or (row is not None and row.entry is None))
        if not editing or row is None:
            return
        cov = None if row.entry is None else vocab.coverage.slots.get(row.entry)
        head = f"Clip {row.id}" if row.id is not None else f"Anim {row.entry}"
        where = (
            ""
            if row.id is None
            else f" {stream_text(row)}{',' if row.place else ''} "
            + (f"anim {row.entry}" if row.entry is not None else "no anim")
        )
        self.slot.setText(head + where)
        self.slot_swatch.set(None if cov is None else COVERAGE[cov.kind])
        self.slot_kind.setText(kind_text(cov))
        self.why.setText(cov.why() if cov else UNPLACED if row.entry is None else "Kind unknown.")
        self.why.set_level(level_of(cov))
        self.in_game.setEnabled(row.entry is not None)
        self._turn()
        browser = workspace.browser()
        if placeable and browser is not None:
            self.anim.setMaximum(max(browser.layout().capacity - 1, 0))
            kit.put(self.anim, row.entry if row.entry is not None else 0)
        if row.key != self._loaded:  # a new pick loads its name; typing stays
            self._loaded = row.key
            kit.put(self.name, workspace.name_buf)
            kit.put(self.label, workspace.label_buf)

    def _turn(self) -> None:
        """The clip on screen's turn: the one set here, else its own body's."""
        got = self.workspace.clip_turn()
        for widget in (self.turn, self.own_turn, self.gizmo, self.turn_label):
            widget.setVisible(got is not None)
        if got is None:
            return
        deg, given = got
        kit.put(self.turn, deg)
        kit.put(self.gizmo, self.workspace.turn.shown)
        self.own_turn.setEnabled(given)
        self.turn_label.setText("Turn" if given else "Turn (own)")


def kind_text(cov: SlotCoverage | None) -> str:
    return "" if cov is None else clips.KIND_WORDS[cov.kind][0]


def level_of(cov: SlotCoverage | None) -> Level | None:
    """An idle copy is the loud one: a forced idle looks like an override that never fired."""
    return "warning" if cov is not None and cov.kind == clips.FILLER else None


def rated_first(rows: list[SourceClip], fit: dict[int, float]) -> list[SourceClip]:
    """`rows` with the clips `fit` rates first, best first, the rest as they were."""
    place = {cid: rank for rank, cid in enumerate(fit)}
    return sorted(
        rows, key=lambda row: len(place) if row.id is None else place.get(row.id, len(place))
    )


def fit_text(degrees: float | None) -> str:
    return "" if degrees is None else f"{degrees:.0f}\u00b0 {continuity.word(degrees)}"


def stream_text(source_clip: SourceClip) -> str:
    """The stream its game keeps it in; empty in a game that numbers a clip by its entry."""
    return "" if source_clip.place is None else f" stream {source_clip.place[0]}"


def row_tip(
    source_clip: SourceClip,
    game: str,
    cov: SlotCoverage | None,
    speed: float,
    fit: float | None = None,
) -> str:
    lines = []
    if source_clip.id is not None:
        place = source_clip.place
        where = "" if place is None else f": stream {place[0]}, slot {place[1]}"
        lines.append(f"{game} clip {source_clip.id}{where}")
    lines.append(cov.why() if cov else UNPLACED if source_clip.entry is None else "Kind unknown")
    lines.append(f"{wall_clock(source_clip.frames, speed):.2f} s at speed {speed:.2f}")
    if fit is not None:
        lines.append(f"{fit_text(fit)} from the end of the clip on screen")
    if source_clip.label:
        lines.append(source_clip.label)
    return "\n".join(lines)
