# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Actions dock: for each of the base monster's actions, the clip your port plays, what it
hits with and whether the timing fits (`actions.rows`). Pick one to watch it, give it another
clip, and copy the moves into your mod's Lua, which is how they reach the game.

A ported monster has no AI of its own: the engine runs the one MHFU overlay `port.host_species`
names, so every `(main, sub)` here is that base monster's, with the port's animation on it."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from functools import partial
from typing import TYPE_CHECKING

from mhfu import files
from mhfu.em.intel import PairIntel, SpeciesIntel
from mhfu.findings import Level, worst
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget

from mhfu_studio.monster import actions, clips, species
from mhfu_studio.monster.actions import ActionRow
from mhfu_studio.monster.align import Alignment
from mhfu_studio.monster.panels import graph
from mhfu_studio.monster.panels.common import COVERAGE
from mhfu_studio.monster.panels.handoffs import HandOffs
from mhfu_studio.monster.panels.widgets import NoScene
from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

#: the background survey is looked at this often (ms) until it is done
POLL = 250
#: rows the tables show before they scroll
ROWS, CLIP_ROWS = 10, 8
#: said once for every action without a census, so not on the picked one's line
EVERYWHERE = {"UNMEASURED"}
LUA_NOTE = (
    "The game reads moves from your mod's Lua file, not from this file. Copy them into the"
    " mod's port.define{...}; Send hitboxes to game carries nothing else."
)
ROWS_TIP = (
    "Every action worth a clip: your moves, then the base monster's attacks, then what the game"
    " goes into by itself (read from its code). Plays now is the clip on screen while the game"
    " is in it; Hits, its hit group; Timing, your clip's impact against the frame the code"
    " checks. Click one to watch it from the start."
)


class Strip(QWidget):
    """A row (or a column) of buttons and labels, rebuilt only when its `key` changes."""

    def __init__(self, column: bool = False) -> None:
        super().__init__()
        self.lay = QVBoxLayout(self) if column else QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(6)
        self._key: Hashable = object()

    def fill(self, key: Hashable, build: Callable[[], Sequence[QWidget]]) -> None:
        if key == self._key:
            return
        self._key = key
        while (item := self.lay.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.deleteLater()
        for widget in build():
            self.lay.addWidget(widget)
        if isinstance(self.lay, QHBoxLayout):
            self.lay.addStretch(1)


def species_choices(workspace: MonsterWorkspace) -> list[int]:
    return (
        species.available(workspace.intel_root) if workspace.intel_root else list(files.EM_SPECIES)
    )


def pair_row(pair_intel: PairIntel) -> list[str]:
    """action, ends, checks, effects, then: "stays" never ends itself, "?" is not known."""
    gates = ", ".join(f"{frame:g}" for frame in pair_intel.tested_frames[:4]) or "·"
    nxt = " ".join(f"({main},{sub})" for main, sub in pair_intel.successors[:4])
    after = "?" if pair_intel.next is None else "stays" if not pair_intel.next else nxt
    if len(pair_intel.successors) > 4:
        after += " +"
    ends = graph.ends_text(pair_intel) or "?"
    return [
        f"({pair_intel.main},{pair_intel.sub})",
        ends,
        gates,
        str(len(pair_intel.effects)) if pair_intel.effects else "",
        after,
    ]


def row_level(row: ActionRow) -> Level | None:
    """An idle copy is loud on every row (forced, it looks like an override that never fired);
    a missing clip or a bad timing only on your own moves."""
    mine = row.group == actions.MOVE
    if mine and (row.timing.level == "error" or row.plays.kind == clips.MISSING):
        return "error"
    if row.plays.kind == clips.FILLER or (mine and row.timing.level == "warning"):
        return "warning"
    return None


def stretch(table: kit.Table, column: int) -> None:
    """`column`, a clip's name, takes the width the dock has left, eliding."""
    head = table.horizontalHeader()
    head.setStretchLastSection(False)
    head.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)


def matches(row: ActionRow, needle: str) -> bool:
    words = [*row.cells(), row.plays.name, f"anim {row.plays.slot}", row.label]
    words += [f"({main},{sub})" for main, sub in row.alike]
    return needle in " ".join(words).lower()


class ActionsPanel(kit.Panel):
    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        act = studio.act
        self._picker_for: object = None
        self._name_for: object = None

        # the base monster, and its model beside yours
        self.host_note = kit.label(role="muted", wrap=False)
        self.beside = kit.check(
            "Base monster beside",
            tip="Stands the base monster's own model beside yours, playing its own anim for the"
            " picked action from the same frame: what the action really looks like",
            on=lambda checked: act(
                "base monster beside", lambda: workspace.set_show_host(checked)
            )(),
            name="beside",
        )
        self.no_intel = kit.Alert()

        # every action worth a clip
        self.filter = kit.text_field(
            tip="Shows only the rows with this text: a move or clip name, an anim like 'anim 17',"
            " an action like (1,4), or a kind like 'idle'",
            placeholder="Filter: name, anim, (1,4) or kind",
            name="filter_actions",
        )
        self.filter.textChanged.connect(lambda _: self.sync())
        self.count = kit.label(role="muted", wrap=False)
        self.table = kit.Table(
            ["Action", "Plays now", "Hits", "Timing"],
            tip=ROWS_TIP,
            swatch_column=1,
            name="actions_table",
        )
        stretch(self.table, 1)
        self.table.picked.connect(self._pick)

        # the picked action
        self.title = kit.label(role="title", wrap=False)
        self.plays = kit.label()
        self.headline = kit.label(role="muted")
        self.preview = kit.Alert(level="info")
        self.change = kit.button(
            "Change clip…",
            tip="Lists your clips: click one to watch it on this action, then use it",
            on=lambda: self._open_picker(not self.picker.isVisible()),
            icon="ph.film-strip",
            name="change",
        )
        self.unbind = kit.button(
            "Remove the move",
            tip="Deletes this move from the manifest: the action plays the base monster's anim"
            " in your port again",
            on=act("remove move", workspace.unbind),
            icon="ph.link-break",
            name="unbind",
        )
        self.name = kit.text_field(
            tip="The move's name: your mod's Lua plays it by this name (m:play(\"lunge\"))",
            placeholder="move name",
            name="move_name",
        )
        self.name.editingFinished.connect(self._rename)
        self.name_form = kit.Form()
        self.name_form.row("Name", self.name)

        # the clip picker
        self.clip_filter = kit.text_field(
            tip="Shows only the clips whose anim #, name, kind or label has this text",
            placeholder="Filter clips",
            name="clip_filter",
        )
        self.clip_filter.textChanged.connect(lambda _: self.sync())
        self.clips = kit.Table(
            ["Anim", "Clip", "Kind", "Frames"],
            tip="Your clips; click one to watch it on this action from its first frame",
            swatch_column=2,
            name="clips",
        )
        stretch(self.clips, 1)
        self.clips.picked.connect(self._preview)
        self.use = kit.button(
            "Use this clip",
            tip="Writes the clip on screen into the manifest as this action's move: the move keeps"
            " its other settings, and an unnamed clip gets a name",
            on=self._use,
            role="primary",
            icon="ph.link",
            name="use_clip",
        )
        self.cancel = kit.button(
            "Close",
            tip="Closes the list; the clip stays as it is in the manifest",
            on=lambda: self._open_picker(False),
            name="cancel",
        )
        self.picker = QWidget()
        lay = QVBoxLayout(self.picker)
        lay.setContentsMargins(0, 0, 0, 0)
        for widget in (self.clip_filter, self.clips, kit.row(self.use, self.cancel, stretch=True)):
            lay.addWidget(widget)
        self.picker.setVisible(False)
        self.refused = kit.Alert(role="muted")

        self.hits_text = kit.label(selectable=True)
        self.hits = Strip(column=True)
        self.holds = kit.Alert()
        self.dots = kit.Alert()

        picked = kit.Section("This action", tip="The picked action, and the clip it plays")
        for widget in (
            self.title,
            self.plays,
            self.headline,
            self.preview,
            kit.row(self.change, self.unbind, stretch=True),
            self.picker,
            self.name_form,
            self.refused,
            self.hits_text,
            self.hits,
            self.holds,
            self.dots,
        ):
            picked.body.addWidget(widget)
        self.picked = picked

        # how moves reach the game
        self.lua_note = kit.label(LUA_NOTE, role="muted")
        self.copy = kit.button(
            "Copy Lua",
            tip="Copies your moves as the clips = {…} and moves = {…} lines of a mod's"
            " port.define{...}, to paste over the old ones",
            on=act("copy lua", self._copy),
            icon="ph.copy",
            name="copy",
        )
        self.lua = kit.label(role="mono", selectable=True)
        self.lua.setToolTip("What Copy Lua copies: paste it into your mod's port.define{...}")
        game = kit.Section(
            "How this reaches the game", tip="Moves live in your mod's Lua, not in the manifest"
        )
        for widget in (self.lua_note, kit.row(self.copy, stretch=True), self.lua):
            game.body.addWidget(widget)

        # expert: every action, the hand-off graph, the code, another monster's actions
        self.more = kit.More(
            tip="Every action of the base monster as a graph and a table, the code behind the"
            " picked one, and another monster's actions to compare",
            name="more",
        )
        self.more.toggle.toggled.connect(lambda _: self.sync())
        self._build_more()

        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(10)
        for widget in (
            kit.row(self.host_note, self.beside, stretch=True),
            self.no_intel,
            kit.row(self.filter, self.count),
            self.table,
            picked,
            game,
            self.more,
        ):
            page_layout.addWidget(widget)
        page_layout.addStretch(1)
        self.no_scene = NoScene(studio)
        self.no_scene.say(
            "No port manifest",
            "An action plays one of your clips when the base monster enters it, so it needs a"
            " port manifest. Open one (ports/<name>.toml).",
        )
        self.pages = kit.Pages(page, self.no_scene)
        self.body.addWidget(self.pages)
        self.poll = QTimer(self)
        self.poll.setInterval(POLL)
        self.poll.timeout.connect(self.sync)

    def _build_more(self) -> None:
        workspace, act = self.workspace, self.studio.act
        self.species = kit.choice(
            [],
            tip="Whose actions the graph and the table read. Your base monster's are the ones"
            " the game runs for your port; another one is for comparing, not for moves.",
            on=lambda species_id: act(
                "browse", lambda: workspace.browse_species(int(species_id))
            )(),
            name="species",
        )
        self._species_key: object = None
        self._choices = species_choices(workspace)
        self.browsing = kit.Alert()
        self.compare = kit.check(
            "Compare the monsters",
            tip="Every MHFU monster's actions side by side: which base monster gives your port"
            " the most to work with",
            on=lambda _: self.sync(),
            name="compare",
        )
        self.hosts_wait = kit.label(
            "Reading every monster's actions (once, then kept)…", role="muted"
        )
        self.hosts = kit.Table(
            ["Monster", "Actions", "Timed", "Timer", "Effects", "Hidden"],
            tip="Click a monster to read its actions. Timed actions wait for clip frames; timer"
            " ones end on a countdown. Hidden: groups whose actions the studio cannot list.",
            name="hosts",
        )
        self.hosts.picked.connect(
            lambda species_id: act("browse", lambda: workspace.browse_species(species_id))()
        )
        self.graph = HandOffs(workspace, self.studio)
        self.pairs_filter = kit.text_field(
            tip="Shows only the actions whose row has this text: an action like 1,4, a frame,"
            " where it goes, or 'timer'",
            placeholder="filter actions",
            name="pairs_filter",
        )
        self.pairs_filter.textChanged.connect(lambda _: self.sync())
        self.pairs_count = kit.label(role="muted", wrap=False)
        self.pairs = kit.Table(
            ["Action", "Ends", "Checks", "Effects", "Then"],
            tip="Every action the base monster's code runs; click one to pick it. Ends: what"
            " finishes it; Checks: frames its code waits for; Then: where it goes next.",
            name="pairs",
        )
        self._pairs_key: object = None
        self.pairs.picked.connect(
            lambda pair: act("pick action", lambda: workspace.select_action(*pair))()
        )
        self.handler = kit.label(role="mono", selectable=True)
        self.handler.setToolTip("Where the action's code is in the game, and the anims it names")
        self.then = Strip(column=True)
        self.declared = kit.label(role="muted")
        self.show_findings = kit.check(
            "Every finding",
            tip="Every check on the picked action against its clip, with what it means",
            on=lambda _: self.sync(),
            name="show_findings",
        )
        self.findings = QWidget()
        self.findings_lay = QVBoxLayout(self.findings)
        self.findings_lay.setContentsMargins(0, 0, 0, 0)
        self._findings_key: object = None
        self.show_effects = kit.check(
            "Effects of no action",
            tip="The base monster's timed effects that no action is known to fire; joints are"
            " the base monster's",
            on=lambda _: self.sync(),
            name="show_effects",
        )
        self.effects = kit.Table(
            ["Effect", "Joint", "Frame"],
            tip="Hover a row: what that joint is on your skeleton",
            name="effects",
        )
        browse = kit.Form()
        browse.row("Actions of", self.species)
        for widget in (
            browse,
            self.browsing,
            self.compare,
            self.hosts_wait,
            self.hosts,
            kit.label("Where each action goes when it ends", role="caps"),
            self.graph,
            kit.label("Every action", role="caps"),
            kit.row(self.pairs_filter, self.pairs_count),
            self.pairs,
            self.handler,
            self.then,
            self.declared,
            self.show_findings,
            self.findings,
            self.show_effects,
            self.effects,
        ):
            self.more.body.addWidget(widget)

    # ---- actions ----------------------------------------------------------------------- #

    def _pick(self, key: object) -> None:
        """A row: back on the base monster's actions if another's were browsed."""
        if not isinstance(key, tuple):
            return
        main, sub, move = key
        workspace = self.workspace

        def run() -> None:
            if not workspace.browsing_the_host and workspace.host_species is not None:
                workspace.browse_species(workspace.host_species)
            workspace.select_action(main, sub, move)

        self.studio.act("pick action", run)()

    def _preview(self, slot: object) -> None:
        if isinstance(slot, int):
            self.studio.act(f"try anim {slot}", lambda: self.workspace.play_slot(slot))()

    def _use(self) -> None:
        """Binds the clip on screen; the list closes once it is in the manifest."""
        before = self.workspace.manifest
        self.studio.act("use clip", lambda: self.workspace.bind_move())()
        if self.workspace.manifest is not before:
            self._open_picker(False)

    def _open_picker(self, show: bool) -> None:
        self.picker.setVisible(show)
        if show:
            self.sync()

    def _rename(self) -> None:
        new = self.name.text().strip()
        if new and new != self.workspace.move:
            self.studio.act("rename move", lambda: self.workspace.rename_move(new))()

    def _copy(self) -> None:
        manifest = self.workspace.manifest
        text = "" if manifest is None else actions.lua_moves(manifest)
        if not text:
            self.workspace.message = "no moves to copy yet: use a clip for an action first"
            return
        QGuiApplication.clipboard().setText(text + "\n")
        count = (
            0
            if manifest is None
            else sum(move_def.pair is not None for move_def in manifest.moves.values())
        )
        self.workspace.message = (
            f"copied {count} moves as Lua: paste them into your mod's port.define{{...}}"
        )

    # ---- sync -------------------------------------------------------------------------- #

    def sync(self) -> None:
        workspace = self.workspace
        manifest = workspace.manifest
        self.pages.show_page(manifest is not None)
        if manifest is None:
            self.poll.stop()
            return
        self.host_note.setText(f"Base monster: {species.label(workspace.host_species)}")
        kit.put(self.beside, workspace.show_host)
        gap = workspace.intel_gap("action")
        self.no_intel.setText(gap)
        self.no_intel.setVisible(bool(gap))
        self._sync_rows()
        self._sync_picked()
        lua = actions.lua_moves(manifest)
        self.lua.setText(lua or "No moves yet: use a clip for an action and its Lua shows here.")
        self.copy.setEnabled(bool(lua))
        if self.more.toggle.isChecked():
            self._sync_more()
        else:
            self.poll.stop()

    def _sync_rows(self) -> None:
        workspace = self.workspace
        rows = workspace.action_rows()
        needle = self.filter.text().strip().lower()
        shown = [row for row in rows if not needle or matches(row, needle)]
        self.table.set_rows(
            [row.cells() for row in shown],
            [row.key for row in shown],
            colors=[COVERAGE.get(row.plays.kind or "") for row in shown],
            tips=[row.tip() for row in shown],
            levels=[row_level(row) for row in shown],
        )
        self.table.fit(ROWS)
        self.count.setText(f"{len(shown)} of {len(rows)}")
        self.table.select_data(self._selected_key(shown))

    def _selected_key(self, rows: list[ActionRow]) -> object:
        """The row of the picked action: its own, or the one it is listed alike under."""
        workspace = self.workspace
        if workspace.pair is None:
            return None
        for row in rows:
            if row.move == workspace.move and (
                row.pair == workspace.pair or workspace.pair in row.alike
            ):
                return row.key
        return None

    def _sync_picked(self) -> None:
        workspace, manifest, pair = self.workspace, self.workspace.manifest, self.workspace.pair
        self.picked.setVisible(pair is not None)
        if pair is None or manifest is None:
            self.picker.setVisible(False)
            return
        if (pair, workspace.move) != self._picker_for:  # another action closes the list
            self._picker_for = (pair, workspace.move)
            self.picker.setVisible(False)
        host = workspace.browsing_the_host
        bound = workspace.move is not None and workspace.move in manifest.moves
        now = workspace.plays(*pair, workspace.move)
        name = f"({pair[0]},{pair[1]})"
        self.title.setText(f"{workspace.move} {name}" if bound else name)
        frames = "" if now.frames is None else f", {now.frames} frames"
        anim = "" if now.slot is None or not now.name else f" (anim {now.slot})"
        self.plays.setText(f"Plays {now.text()}{anim}{frames}" if host else "")
        self.plays.setToolTip(now.why)
        self.plays.setVisible(host)
        alignment = workspace.alignment
        self.headline.setText("" if alignment is None else plain(alignment.headline))
        self.headline.setVisible(alignment is not None)
        viewport = workspace.viewport
        on_screen = None if viewport is None or viewport.clip is None else viewport.clip.slot
        trying = host and on_screen is not None and on_screen != now.slot
        self.preview.setVisible(trying)
        if trying:
            found = workspace.manifest_clip(on_screen) if on_screen is not None else None
            label = f" {found[0]}" if found else ""
            self.preview.setText(
                f"On screen: anim {on_screen}{label}, not what plays now. Use this clip keeps it."
            )
        refusal = self._refusal(alignment)
        self.refused.setText(refusal)
        self.refused.setVisible(bool(refusal))
        can = not refusal and workspace.label_session is not None
        self.change.setVisible(can)
        self.unbind.setVisible(bound and host)
        self.name_form.setVisible(bound and host)
        if bound and (pair, workspace.move) != self._name_for:
            self._name_for = (pair, workspace.move)
            kit.put(self.name, workspace.move or "")
        if not can:
            self.picker.setVisible(False)
        if self.picker.isVisible():
            self._sync_picker(on_screen, now.slot, bound and not now.claimed)
        self._hits(alignment)
        self._holds(alignment)
        self._dots(alignment)

    def _refusal(self, alignment: Alignment | None) -> str:
        """Why no clip can be used here: another monster's action, or one the game never
        enters (`allow_unentered` belongs in the file, beside the reason)."""
        workspace = self.workspace
        if not workspace.browsing_the_host:
            return (
                f"These are {species.label(workspace.browsing_species)}'s actions, for comparing: "
                "the"
                f" game runs {species.label(workspace.host_species)}'s for your port."
            )
        if alignment is not None and any(
            finding.code == "NEVER_ENTERED" for finding in alignment.errors
        ):
            return "No clip here: the game was watched and never enters this action."
        return ""

    def _sync_picker(self, on_screen: int | None, plays: int | None, bound: bool) -> None:
        workspace, scene = self.workspace, self.workspace.scene
        if scene is None:
            return
        cov = workspace.vocabulary().coverage
        needle = self.clip_filter.text().strip().lower()
        rows, data, colors = [], [], []
        for clip in scene.clips:
            slot_coverage = cov.slots.get(clip.slot)
            found = workspace.manifest_clip(clip.slot)
            name = found[0] if found else ""
            kind = "" if slot_coverage is None else clips.KIND_WORDS[slot_coverage.kind][0]
            label = found[1].label if found else ""
            cells = [
                str(clip.slot),
                name,
                kind,
                f"{clip.frames} loop" if clip.loop else str(clip.frames),
            ]
            if needle and needle not in " ".join([*cells, label]).lower():
                continue
            rows.append(cells)
            data.append(clip.slot)
            colors.append(None if slot_coverage is None else COVERAGE[slot_coverage.kind])
        self.clips.set_rows(rows, data, colors=colors)
        self.clips.fit(CLIP_ROWS)
        self.clips.select_data(on_screen)
        same = on_screen is not None and on_screen == plays and bound
        self.use.setEnabled(on_screen is not None and not same)

    def _hits(self, alignment: Alignment | None) -> None:
        """What the action hits with: the attack records its code spawns, and their groups."""
        workspace = self.workspace
        pair_intel = None if alignment is None else alignment.pair
        host = workspace.host_attacks()
        recs = (
            []
            if host is None or pair_intel is None
            else host.records_for(pair_intel.attack_ids, workspace.host_species)
        )
        text = ""
        if (
            host is not None
            and pair_intel is not None
            and workspace.browsing_the_host
            and pair_intel.attack_ids
        ):
            if recs:
                text = "Hits with " + "; ".join(
                    f"attack {attack.id} (power {attack.power}) using hit group {attack.volume}"
                    for attack in recs
                )
            else:
                text = (
                    f"Hits with attack {', '.join(map(str, pair_intel.attack_ids))}, whose hit "
                    "group"
                    f" cannot be matched for {species.label(workspace.host_species)}."
                )
        self.hits_text.setText(plain(text))
        self.hits_text.setVisible(bool(text))
        sets = sorted({attack.volume for attack in recs}) if workspace.browsing_the_host else []
        act = self.studio.act
        self.hits.setVisible(bool(sets))
        self.hits.fill(
            tuple(sets),
            lambda: [
                kit.button(
                    f"Edit hit group {volume_set} in Hitboxes",
                    tip=f"Opens hit group {volume_set} in Hitboxes: yours when you have it, else "
                    "the"
                    " base monster's to copy",
                    on=act("edit set", partial(workspace.edit_set, volume_set)),
                    icon="ph.arrow-square-out",
                    name=f"edit_set.{volume_set}",
                )
                for volume_set in sets
            ],
        )

    def _holds(self, alignment: Alignment | None) -> None:
        pair_intel = None if alignment is None else alignment.pair
        holds = pair_intel is not None and pair_intel.next is not None and not pair_intel.next
        self.holds.setVisible(holds)
        if pair_intel is not None:
            self.holds.setText(
                f"({pair_intel.main},{pair_intel.sub}) never ends by itself: played from your mod, "
                "the monster stays"
                " in it. Its move needs an after = in the manifest."
            )

    def _dots(self, alignment: Alignment | None) -> None:
        """The worst finding on one line; every one in More, codes in the tips."""
        found = [] if alignment is None else alignment.findings
        bad = [
            finding
            for finding in found
            if finding.level != "info" and finding.code not in EVERYWHERE
        ]
        first = max(bad, key=lambda finding: finding.level == "error", default=None)
        self.dots.setVisible(first is not None)
        if first is not None and alignment is not None:
            self.dots.setText(plain(first.message))
            self.dots.setToolTip(" · ".join(finding.code for finding in bad))
            self.dots.set_level(worst(bad))

    def _sync_more(self) -> None:
        workspace = self.workspace
        self._sync_species()
        intel = workspace.intel
        self.graph.sync()
        self.pairs.setVisible(intel is not None)
        if intel is not None:
            self._sync_pairs(intel)
        alignment = workspace.alignment
        pair_intel = None if alignment is None else alignment.pair
        a1 = "" if pair_intel is None else ",".join(map(str, pair_intel.a1)) or "-"
        self.handler.setText(
            f"code at 0x{pair_intel.handler:08X}   anims {a1}"
            if pair_intel is not None and pair_intel.handler
            else ""
        )
        self.handler.setVisible(bool(self.handler.text()))
        self._then(alignment)
        self._findings(alignment)
        effects = [] if intel is None else intel.framed_effects()
        self.show_effects.setVisible(bool(effects))
        self.show_effects.setText(f"Effects of no action ({len(effects)})")
        self.effects.setVisible(bool(effects) and self.show_effects.isChecked())
        if effects and self.effects.isVisible():
            rig = workspace.port_rig()
            self.effects.set_rows(
                [
                    [
                        str(effect.id),
                        "?" if effect.bone is None else str(effect.bone),
                        str(effect.frame),
                    ]
                    for effect in effects
                ],
                tips=[
                    ""
                    if rig is None or effect.bone is None
                    else f"on your rig: {rig.describe(effect.bone)}"
                    for effect in effects
                ],
            )
            self.effects.fit(6)

    def _sync_species(self) -> None:
        workspace = self.workspace
        ids, cur, host_species = self._choices, workspace.browsing_species, workspace.host_species
        if (tuple(ids), host_species) != self._species_key:
            self._species_key = (tuple(ids), host_species)
            self.species.blockSignals(True)
            self.species.clear()
            for species_id in ids:
                self.species.addItem(
                    species.label(species_id) + (", base" if species_id == host_species else ""),
                    species_id,
                )
            self.species.blockSignals(False)
        kit.put(self.species, cur)
        self.browsing.setVisible(not workspace.browsing_the_host)
        self.browsing.setText(
            f"Reading the actions of {species.label(cur)}: the game runs "
            f"{species.label(host_species)}'s"
            " for your port, not these. This compares; changing the base monster is a rebuild."
        )
        comparing = self.compare.isChecked()
        hosts = workspace.host_options() if comparing else None
        waiting = comparing and hosts is None
        self.hosts_wait.setVisible(waiting)
        self.hosts.setVisible(comparing and not waiting)
        if waiting:
            self.poll.start()
        else:
            self.poll.stop()
        if hosts is not None:
            self.hosts.set_rows(
                [
                    [
                        species.label(host.species)
                        + (", base" if host.species == host_species else ""),
                        str(host.pairs),
                        str(host.timed),
                        str(host.budget),
                        str(host.effects),
                        f"{host.opaque_mains}/8",
                    ]
                    for host in hosts
                ],
                [host.species for host in hosts],
            )
            self.hosts.fit()
            self.hosts.select_data(cur)

    def _sync_pairs(self, intel: SpeciesIntel) -> None:
        needle = self.pairs_filter.text().strip().lower()
        if (id(intel), needle) != self._pairs_key:
            self._pairs_key = (id(intel), needle)
            shown = [
                pair_intel
                for pair_intel in intel
                if not needle or needle in " ".join(pair_row(pair_intel)).lower()
            ]
            self.pairs.set_rows(
                [pair_row(pair_intel) for pair_intel in shown],
                [(pair_intel.main, pair_intel.sub) for pair_intel in shown],
                tips=["\n".join(map(str, pair_intel.next or ())) for pair_intel in shown],
                levels=["warning" if pair_intel.budget.gated else None for pair_intel in shown],
            )
            self.pairs_count.setText(
                f"{len(shown)} of {len(intel)} actions of "
                f"{species.label(self.workspace.browsing_species)}"
            )
        self.pairs.fit(ROWS)
        self.pairs.select_data(self.workspace.pair)

    def _then(self, alignment: Alignment | None) -> None:
        """Where the GAME goes after this action, beside what the move DECLARES."""
        workspace, act = self.workspace, self.studio.act
        pair_intel = None if alignment is None else alignment.pair
        nxt = () if pair_intel is None or not pair_intel.next else tuple(pair_intel.next)

        def build() -> list[QWidget]:
            out: list[QWidget] = [kit.label("When it ends, the game goes to", role="muted")]
            for index, entry in enumerate(nxt):
                tgt = "/".join(f"({main},{sub})" for main, sub in entry.targets) or "?"
                button = kit.button(
                    tgt,
                    tip=plain(f"Picks {tgt}, the action this one goes to: {entry}"),
                    on=act(
                        "then",
                        partial(workspace.select_action, *entry.targets[0])
                        if entry.targets
                        else lambda: None,
                    ),
                    name=f"then.{index}",
                )
                why = kit.label(f"when {entry.reason}" if entry.reason else "always", role="muted")
                out.append(kit.row(button, why, stretch=True))
            return out

        self.then.setVisible(bool(nxt))
        self.then.fill(tuple(str(entry) for entry in nxt), build)
        manifest = workspace.manifest
        move_def = (
            None
            if manifest is None or alignment is None or not alignment.move
            else manifest.moves.get(alignment.move)
        )
        text = ""
        if manifest is not None and move_def is not None and move_def.after:
            next_move = manifest.moves.get(move_def.after)
            pair = None if next_move is None else next_move.pair
            target = (
                " (no such move!)"
                if next_move is None
                else " (own move)"
                if pair is None
                else f" ({pair[0]},{pair[1]})"
            )
            text = f"your move goes on to {move_def.after}{target}"
        self.declared.setText(text)
        self.declared.setVisible(bool(text))

    def _findings(self, alignment: Alignment | None) -> None:
        found = [] if alignment is None else alignment.findings
        self.show_findings.setVisible(bool(found))
        self.show_findings.setText(f"Every finding ({len(found)})")
        self.findings.setVisible(bool(found) and self.show_findings.isChecked())
        key = (
            None
            if alignment is None
            else (alignment.move, alignment.main, alignment.sub, alignment.clip, tuple(found))
        )
        if key == self._findings_key:
            return
        self._findings_key = key
        while (item := self.findings_lay.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.deleteLater()
        marks = {"error": "x", "warning": "!", "info": "·"}
        for finding in found:
            alert = kit.Alert(
                plain(f"{marks.get(finding.level, '·')}  {finding.message}"), finding.level
            )
            alert.setToolTip(finding.code)
            self.findings_lay.addWidget(alert)
