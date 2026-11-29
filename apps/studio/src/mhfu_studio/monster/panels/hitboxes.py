# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Hitboxes panel: where he hits YOU. The Parts panel's mirror, with hit groups for parts:
a move spawns an attack by id, the attack names a hit group, the group's spheres are the hitboxes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from mhfu import hitzone
from mhfu.em.intel import AttackIntel, AttackRecord
from mhfu_port.manifest import Hitbox
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.monster import validate
from mhfu_studio.monster.attacks import LEVERS
from mhfu_studio.monster.render.hitboxes import set_color
from mhfu_studio.monster.tools import HIT
from mhfu_studio.monster.workspace import PORT
from mhfu_studio.shell.findings import Level
from mhfu_studio.ui import findings, kit

from .common import bone_span
from .parts import HOST_BONES
from .push import PushRow
from .widgets import (
    NoScene,
    SendRow,
    VolumeForm,
    base_name,
    export_button,
    place,
    see_through,
    shared_note,
    source_switch,
    sync_see_through,
    sync_source,
    tiles,
)

if TYPE_CHECKING:
    from mhfu_studio.monster.attacks import AttackSession
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

GROUP_TIP = (
    "A move spawns an attack, the attack names a hit group, and the group's hitboxes are where"
    " the blow lands."
)
LEVER_HEADS = ("Attack", "Power", "Element", "Group", "From")


def moves_hitting(workspace: MonsterWorkspace, set_index: int) -> tuple[list[str], int]:
    """`(declared moves, other actions)` whose handler hits with this group."""
    host_intel = workspace.host_intel()
    if host_intel is None:
        return [], 0
    by_pair: dict[tuple[int, int], list[str]] = {}
    manifest = workspace.manifest
    for name, move_def in ({} if manifest is None else manifest.moves).items():
        if move_def.pair is not None:
            by_pair.setdefault(move_def.pair, []).append(name)
    names, others = [], 0
    for pair in host_intel.pairs_hitting_with(set_index, workspace.host_species):
        got = by_pair.get((pair.main, pair.sub))
        if got:
            names += got
        else:
            others += 1
    return names, others


class HitboxesPanel(kit.Panel):
    """Where the monster hits you: show, copy, pick a hit group, a hitbox, change it, send."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        self._records: list[AttackRecord] = []
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        show = kit.Section("Show", tip="Whose hitboxes, and whether the view draws them")
        self.source = source_switch(
            workspace,
            "hitboxes and attacks",
            lambda source: self._act("hitboxes", lambda: self._source(source)),
        )
        self.draw = kit.check(
            "Show in view",
            tip="Draws the hitboxes on the monster, one colour per hit group",
            on=lambda enabled: self._act("show hitboxes", lambda: self._show(enabled)),
        )
        self.xray = see_through(workspace, studio)
        self.no_intel = kit.Alert(level="info")
        for widget in (self.source, kit.row(self.draw, self.xray, stretch=True), self.no_intel):
            show.body.addWidget(widget)
        lay.addWidget(show)

        start = kit.Section(
            "Start from the base monster", tip="Copy the base monster's hitboxes into yours"
        )
        self.start_hint = kit.label(
            "You have no hitboxes yet: pick a hit group below and copy it from the base monster.",
            role="muted",
        )
        self.adopt_pair = kit.button(
            "Copy the hit groups this action uses",
            tip="Copies the base monster's hitboxes of every hit group the picked action"
            " spawns, to move onto the right joints of your skeleton. " + HOST_BONES,
            on=self._adopt_pair,
            icon="ph.copy",
        )
        start.body.addWidget(self.start_hint)
        self.start_box, self.start_lay = start, start.body
        lay.addWidget(start)

        sets = kit.Section("1  Pick a hit group", tip=GROUP_TIP)
        self.move_only = kit.check(
            "Only this action's hit groups",
            tip="Lists and draws only the hit groups the action picked in Actions uses",
            on=lambda enabled: self._act("action's groups", lambda: self._move_only(enabled)),
        )
        self.no_attack = kit.label(role="muted")
        self.orphans = kit.Alert(level="error")
        self.sets_head = kit.label(role="muted")
        self.sets = kit.Table(
            ["Group", "Hitboxes", "Used by", "Attacks"],
            tip="The hit groups; pick one to light it in the view. Hitboxes reads yours/fit: how"
            " many you have, how many fit.",
        )
        self.sets.picked.connect(self._pick_set)
        for widget in (self.move_only, self.no_attack, self.orphans, self.sets_head, self.sets):
            sets.body.addWidget(widget)
        self.sets_box = sets
        lay.addWidget(sets)

        vols = kit.Section("2  Pick a hitbox", tip="Pick one here or click it in the view")
        self.vols_box = vols
        self.host_hint = kit.label(role="muted")
        self.to_port = kit.button(
            "Edit yours",
            tip="Switches to your port's hitboxes, the ones you can change",
            on=lambda: self._act("hitboxes", lambda: self._source(PORT)),
            role="primary",
        )
        self.set_hint = kit.label(role="muted")
        self.adopt_set = kit.button(
            "Copy the base monster's hit group",
            tip="Copies the base monster's hitboxes of this hit group into yours, to move. "
            + HOST_BONES,
            on=self._adopt_set,
            icon="ph.copy",
        )
        self.add = kit.button(
            "Add a sphere",
            tip="Adds one sphere on joint 1 to the picked hit group, to move where you want it",
            on=self._add,
            icon="ph.plus",
        )
        self.vols_head = kit.label(role="muted")
        self.over = kit.Alert(level="error")
        self.vols = kit.Table(
            ["#", "Group", "Joint", "Radius"],
            tip="Your hitboxes, the picked group's or all; * marks one changed since the last"
            " save. Click one to change it and light it in the view.",
            swatch_column=1,
        )
        self.vols.picked.connect(self._pick_volume)
        self.pick_hint = kit.label(
            "Pick a hitbox, here or in the view, to change it.", role="muted"
        )
        self.adopt_here = QVBoxLayout()
        self.adopt_here.addWidget(self.adopt_set)
        for widget in (self.host_hint, self.to_port, self.set_hint):
            vols.body.addWidget(widget)
        vols.body.addLayout(self.adopt_here)
        for widget in (
            self.add,
            self.vols_head,
            self.over,
            self.vols,
            self.pick_hint,
        ):
            vols.body.addWidget(widget)
        lay.addWidget(vols)

        edit = kit.Section("3  Change it", tip="Each change is one undo step and shows at once")
        self.edit_box = edit
        self.set_box = kit.integer(
            tip="Which of the base monster's hit groups this hitbox belongs to: the attack picks"
            " the group",
            low=0,
            high=0,
            on=lambda volume: self._stage(set=volume),
        )
        self.set_swatch = kit.Swatch(tip="The hit group's colour in the view")
        self.label = kit.text_field(
            tip="Your note for this hitbox: 'tail tip', 'left claw'", placeholder="what it is"
        )
        self.label.editingFinished.connect(self._label)
        self.form = VolumeForm(
            self._stage,
            lambda: None if workspace.viewport is None else workspace.viewport.selected_joint,
            bone_tip="A joint of your port's skeleton; 126 and 127 are the attack's own place."
            " Pick a joint in the view to read it.",
            extra=[
                ("Hit group", kit.row(self.set_box, self.set_swatch, stretch=True)),
                ("Note", self.label),
            ],
        )
        self.copy = kit.button(
            "Duplicate", tip="Adds a copy of this hitbox to move", on=self._copy, icon="ph.copy"
        )
        self.look = kit.button(
            "Frame it",
            tip="Points the camera at this hitbox",
            on=self.studio.act("frame hitbox", self._look),
            icon="ph.crosshair",
        )
        self.delete = kit.button(
            "Delete", tip="Removes this hitbox", on=self._delete, role="danger", icon="ph.trash"
        )
        self.shared = kit.Alert()
        edit.body.addWidget(self.form)
        edit.body.addWidget(tiles(self.copy, self.look, self.delete, columns=3))
        edit.body.addWidget(self.shared)
        lay.addWidget(edit)

        ship = kit.Section(
            f"4  {workspace.send_label}",
            tip="Your hitboxes onto the memory stick, or into the game",
        )
        self.send = SendRow(workspace, studio)
        self.push = PushRow(workspace, studio)
        ship.body.addWidget(self.send)
        ship.body.addWidget(self.push)
        self.ship_box = ship
        lay.addWidget(ship)
        self.no_manifest = kit.label(
            "This scene has no manifest, so there is nothing to write hitboxes into.",
            role="muted",
        )
        lay.addWidget(self.no_manifest)

        self.more = kit.More(
            tip="Attack stats, where the attack table was found, test tools, copying again and"
            " export"
        )
        self.join = kit.Alert(level=None, role="muted")
        self.offset_note = kit.Alert(level=None, role="muted")
        self.records_head = kit.label(role="muted")
        self.records = kit.Grid(
            LEVER_HEADS,
            tip="The attacks on the picked hit group or action. On yours, double-click power,"
            " element (0x hex is fine) or group to change it; a value equal to the base"
            " monster's changes nothing.",
        )
        self.records.edited.connect(self._lever)
        self.to_host = kit.button(
            "Back to the base monster's",
            tip="Drops your changes to the picked attack: the base monster's stands",
            on=self._clear_record,
            icon="ph.arrow-counter-clockwise",
        )
        self.keep = kit.button(
            "Keep only the picked hitbox",
            tip="Drops the other hitboxes of its group, so where the blow lands is the whole"
            " answer. A test tool; the other groups stay.",
            on=self._keep,
        )
        self.again = QVBoxLayout()
        self.export = export_button(workspace, studio)
        stats = kit.label("Attack stats", role="caps", wrap=False)
        stats.setToolTip("Power, element and hit group of each attack: the decoded bytes")
        for widget in (self.join, self.offset_note, stats, self.records_head, self.records):
            self.more.body.addWidget(widget)
        self.more.body.addWidget(kit.row(self.to_host, stretch=True))
        self.more.body.addWidget(kit.row(self.keep, stretch=True))
        self.more.body.addLayout(self.again)
        self.more.body.addWidget(kit.row(self.export, stretch=True))
        lay.addWidget(self.more)

        self.pages = kit.Pages(page, NoScene(studio))
        self.body.addWidget(self.pages)
        self.body.addStretch(1)
        #: where a finding lands (`validate.FOCUS`)
        self.lands = {
            validate.HIT_JOINT: self.form.bone,
            validate.HIT_RADIUS: self.form.radius,
            validate.HIT_END: self.form.far,
            validate.HIT_GROUP: self.sets,
            validate.ATTACK_STATS: self.records,
        }

    # ---- actions --------------------------------------------------------------------- #

    def _act(self, label: str, action: Callable[[], object]) -> None:
        self.studio.act(label, action)()

    def _source(self, key: str) -> None:
        self.workspace.attacks_source = key
        self.workspace.selected_attack_volume = None
        self.workspace.sync_attacks()

    def _show(self, enabled: bool) -> None:
        self.workspace.show_attacks = enabled
        self.workspace.sync_attacks()

    def _move_only(self, enabled: bool) -> None:
        self.workspace.sets_of_move_only = enabled
        self.workspace.sync_attacks()

    def _session(self) -> AttackSession:
        sess = self.workspace.attack_session
        if sess is None:
            raise RuntimeError("no manifest to edit")
        return sess

    def _pick_set(self, index: object) -> None:
        if isinstance(index, int):
            pick = None if self.workspace.selected_set == index else index
            self._act("pick set", lambda: self.workspace.select_set(pick))

    def _pick_volume(self, index: object) -> None:
        if isinstance(index, int):
            pick = None if self.workspace.selected_attack_volume == index else index
            self._act("pick hitbox", lambda: self.workspace.select_attack_volume(pick))

    def _stage(self, **fields: Any) -> None:
        index = self.workspace.selected_attack_volume

        if index is not None:
            self._act("edit hitbox", lambda: self.workspace.edit_volume(HIT, index, **fields))

    def _label(self) -> None:
        sess, index = self.workspace.attack_session, self.workspace.selected_attack_volume
        if sess is None or index is None or not 0 <= index < len(sess.volumes()):
            return
        if self.label.text() != sess.volumes()[index].label:
            self._stage(label=self.label.text())

    def _add(self) -> None:
        set_index = self.workspace.selected_set

        def run() -> None:
            sess = self._session()
            if set_index is None:
                return
            new = Hitbox(bone=1, radius=150.0, set=set_index, offset=[0.0, 0.0, 0.0])
            if self.workspace.edit(
                f"added a hitbox to group {set_index}", lambda: sess.add_volume(new)
            ):
                self.workspace.select_attack_volume(len(sess.volumes()) - 1)

        self._act("add hitbox", run)

    def _adopt(self, sess: AttackSession, host: AttackIntel, set_index: int) -> bool:
        host_set = host.set(set_index)
        if host_set is None or not host_set.spheres:
            return False
        src = f"{base_name(self.workspace)} hit group {set_index}"
        try:
            got = sess.adopt_set(set_index, host_set.spheres, source=src)
        except ValueError as error:
            self.workspace.message = str(error)
            return False
        self.workspace.message = got.describe()
        return True

    def _adopt_set(self) -> None:
        set_index = self.workspace.selected_set

        def run() -> None:
            sess, host = self._session(), self.workspace.host_attacks()
            if set_index is not None and host is not None and self._adopt(sess, host, set_index):
                msg = self.workspace.message
                self.workspace.sync()
                self.workspace.message = msg

        self._act("copy hit group", run)

    def _adopt_pair(self) -> None:
        def run() -> None:
            sess, host = self._session(), self.workspace.host_attacks()
            if host is None:
                return
            done = sum(
                self._adopt(sess, host, set_index) for set_index in self.workspace.pair_sets()
            )
            self.workspace.attacks_source = PORT
            self.workspace.sync()
            self.workspace.message = (
                f"copied {done} hit group(s) from {base_name(self.workspace)}: its joint numbers on"
                " your skeleton, a start you can see, not the answer"
            )

        self._act("copy the action's groups", run)

    def _keep(self) -> None:
        index = self.workspace.selected_attack_volume

        def run() -> None:
            sess = self._session()
            if index is None:
                return
            set_index = sess.volumes()[index].set
            gone = len(sess.volumes_of(set_index)) - 1
            msg = (
                f"kept hitbox {index}, dropped {gone} from group {set_index}: the attack lands "
                "there or"
                " nowhere"
            )
            if self.workspace.edit(msg, lambda: sess.keep_only(index)):
                self.workspace.select_attack_volume(sess.volumes_of(set_index)[0][0])

        self._act("keep only", run)

    def _delete(self) -> None:
        index = self.workspace.selected_attack_volume

        def run() -> None:
            sess = self._session()
            if index is not None and self.workspace.edit(
                f"deleted hitbox {index}", lambda: sess.remove_volume(index)
            ):
                self.workspace.select_attack_volume(None)

        self._act("delete hitbox", run)

    def _copy(self) -> None:
        index = self.workspace.selected_attack_volume

        def run() -> None:
            sess = self._session()
            if index is None:
                return
            volume = sess.volumes()[index]
            if self.workspace.edit(f"hitbox {index} duplicated", lambda: sess.add_volume(volume)):
                self.workspace.select_attack_volume(len(sess.volumes()) - 1)

        self._act("duplicate hitbox", run)

    def _look(self) -> None:
        self.workspace.tools.frame(HIT, self.workspace.selected_attack_volume)

    def _lever(self, row: int, column: int, value: int) -> None:
        if not 0 <= row < len(self._records) or not 1 <= column <= len(LEVERS):
            return
        record, key = self._records[row], LEVERS[column - 1]

        def run() -> None:
            sess = self._session()
            host_value = int(getattr(record, key))
            same = ", the base monster's, so nothing changes" if value == host_value else ""
            levers = {key: None if value == host_value else value}
            msg = f"attack {record.id} {key} = {value}{same}"
            self.workspace.edit(msg, lambda: sess.set_attack(record.id, **levers))

        self._act("attack lever", run)

    def _clear_record(self) -> None:
        row = self.records.currentRow()

        def run() -> None:
            sess = self._session()
            if not 0 <= row < len(self._records):
                self.workspace.message = "pick an attack first"
                return
            aid = self._records[row].id
            self.workspace.edit(
                f"attack {aid}: back to the base monster's",
                lambda: sess.clear_attack(aid),
            )

        self._act("attack to base", run)

    # ---- sync ------------------------------------------------------------------------ #

    def sync(self) -> None:
        workspace = self.workspace
        self.pages.show_page(workspace.scene is not None)
        if workspace.scene is None:
            return
        host, sess = workspace.host_attacks(), workspace.attack_session
        sync_source(self.source, workspace, workspace.attacks_source)
        kit.put(self.draw, workspace.show_attacks)
        sync_see_through(self.xray, workspace)
        self.no_intel.setText(workspace.intel_gap("attack"))
        self.no_intel.setVisible(host is None)
        port = workspace.attacks_source == PORT
        has_doc = sess is not None and workspace.manifest is not None
        for widget in (self.sets_box, self.vols_box):
            widget.setVisible(host is not None)
        if host is None:
            for x in (self.join, self.offset_note, self.edit_box, self.start_box):
                x.setVisible(False)
        else:
            self._provenance(host)
            self._sets(host, sess if port else None)
            self._volumes(host, sess, port)
            self._levers(host, sess if port else None)
            self._start(sess if has_doc else None)
        self.shared.setText(shared_note(workspace))
        self.ship_box.setVisible(has_doc)
        self.send.sync()
        self.push.sync()
        self.export.setEnabled(workspace.exportable())
        self.keep.setEnabled(port and workspace.selected_attack_volume is not None)
        self.no_manifest.setVisible(not has_doc)
        findings.take(workspace, self.lands)

    def _start(self, sess: AttackSession | None) -> None:
        """Copying the action's groups: on top while you have no hitboxes, else in More."""
        workspace = self.workspace
        empty = sess is not None and not sess.volumes()
        place(self.adopt_pair, self.start_lay if empty else self.again)
        pair = bool(workspace.pair_sets()) and workspace.pair is not None
        self.adopt_pair.setVisible(sess is not None and pair)
        if workspace.pair is not None:
            main, sub = workspace.pair
            self.adopt_pair.setText(
                f"Copy the hit groups ({main},{sub}) uses" + ("" if empty else " again")
            )
        self.start_box.setVisible(empty)

    def _provenance(self, host: AttackIntel) -> None:
        workspace = self.workspace
        spawner_text = f"0x{host.spawner:08X}" if host.spawner else "?"
        if host.join == "measured":
            attack_count = len(host.primary.attacks) if host.primary else 0
            self.join.setText(
                f"Spawner {spawner_text} to the {attack_count}-attack table: measured in the game."
            )
        else:
            self.join.setText(
                f"Spawner {spawner_text} to its table: inferred ({host.join}). Only em75's was "
                "traced in"
                " the game; here the id range was matched to the biggest table."
            )
        self.join.set_level(None if host.join == "measured" else "warning")
        self.join.setToolTip(host.join_provenance)
        self.join.setVisible(True)
        hsp = workspace.host_species
        off = None if hsp is None else host.id_offset(hsp)
        if off is None:
            self.offset_note.setText(
                f"Species {hsp} shares this overlay but its id offset is unknown: an action's"
                " attack ids cannot be matched to attacks."
            )
        else:
            self.offset_note.setText(f"Species {hsp} uses attack = handler id + {off}.")
        self.offset_note.set_level("error" if off is None else None)
        self.offset_note.setVisible(off is None or bool(off))

    def _sets(self, host: AttackIntel, sess: AttackSession | None) -> None:
        workspace = self.workspace
        pair_sets = workspace.pair_sets()
        on_pair = bool(pair_sets) and workspace.pair is not None
        self.move_only.setVisible(on_pair)
        if on_pair and workspace.pair is not None:
            main, sub = workspace.pair
            self.move_only.setText(
                f"Only the groups ({main},{sub}) uses: " + ", ".join(map(str, pair_sets))
            )
            kit.put(self.move_only, workspace.sets_of_move_only)
        silent = workspace.pair is not None and not pair_sets
        if silent and workspace.pair is not None:
            self.no_attack.setText(
                f"({workspace.pair[0]},{workspace.pair[1]}) spawns no attack the code shows: a "
                "turn, a roar,"
                " a walk; or an id worked out while it runs."
            )
        self.no_attack.setVisible(silent)
        only = on_pair and workspace.sets_of_move_only
        listed = sorted(pair_sets) if only else [host_set.index for host_set in host.sets]
        if sess is not None and not only:
            listed = sorted(set(listed) | set(sess.sets()))
        lost = workspace.attack_orphans
        self.orphans.setText(
            f"{len(lost)} hitbox(es) name a joint your skeleton does not have"
            f" ({', '.join(str(getattr(volume, 'bone', '?')) for volume in lost[:6])}), so they "
            "are drawn"
            " nowhere. Joint numbers belong to the skeleton they were made for."
        )
        self.orphans.setVisible(bool(lost))
        self.sets_head.setText(
            f"{len(listed)} of {len(host.sets)} hit groups; {len(host.attacks)} attacks"
        )
        rows, tips, colors = [], [], []
        levels: list[Level | None] = []
        for set_index in listed:
            host_set = host.set(set_index)
            atks = host.attacks_using(set_index)
            more = f" +{len(atks) - 2}" if len(atks) > 2 else ""
            names, others = moves_hitting(workspace, set_index)
            moves = ", ".join(names[:1]) + (f" +{len(names) - 1}" if len(names) > 1 else "")
            if others:
                moves += (" " if moves else "") + f"({others} action{'' if others == 1 else 's'})"
            host_capacity = 0 if host_set is None else host_set.capacity
            over = 0
            if sess is not None:
                port_count, over = len(sess.volumes_of(set_index)), sess.over_capacity(set_index)
                count = f"{port_count or '·'}/{host_capacity}"
            else:
                count = str(host_capacity)
            unrigged = host_set is not None and not host_set.rigged
            if sess is not None and sess.volumes_of(set_index):
                mine = {hitbox.bone for _, hitbox in sess.volumes_of(set_index)}
                bones = sorted(bone for bone in mine if bone not in hitzone.MARKER_BONES)
            else:
                bones = [] if host_set is None else host_set.bones
            rows.append(
                (
                    str(set_index),
                    count,
                    moves,
                    ", ".join(f"{attack.id}(p{attack.power})" for attack in atks[:2]) + more,
                )
            )
            tip = [f"joints {bone_span(bones)}"] if bones else []
            tip += [f"attack {attack.id}: {attack.describe()}" for attack in atks]
            if names:
                tip.append("moves: " + ", ".join(names))
            if unrigged:
                tip.append(
                    "On no joint: every hitbox hangs on 126/127, the attack's own place, like a"
                    " projectile. Nothing here to move onto a joint."
                )
            if over:
                tip.append(f"{over} more than fit: the game drops the rest")
            tips.append("\n".join(tip))
            colors.append(set_color(set_index))
            levels.append("error" if over else None)
        self.sets.set_rows(rows, listed, colors=colors, tips=tips, levels=levels)
        self.sets.fit(8)
        if workspace.selected_set is None:
            self.sets.clearSelection()
        else:
            self.sets.select_data(workspace.selected_set)

    def _volumes(self, host: AttackIntel, sess: AttackSession | None, port: bool) -> None:
        workspace = self.workspace
        set_index = workspace.selected_set
        self.vols_box.title.setText(
            "2  Pick a hitbox" + ("" if set_index is None else f" in hit group {set_index}")
        )
        self.host_hint.setVisible(not port)
        self.to_port.setVisible(not port and sess is not None)
        if not port:
            self.host_hint.setText(
                "These are the base monster's hitboxes, read only. To change one, edit yours:"
                " copy the base monster's hit group there first."
            )
        editing = port and sess is not None
        vols = [] if sess is None else sess.volumes()
        rows_of = [] if sess is None or set_index is None else sess.volumes_of(set_index)
        empty_set = editing and set_index is not None and not rows_of
        host_set = None if set_index is None else host.set(set_index)
        self.set_hint.setVisible(editing and (empty_set or not vols))
        if empty_set:
            capacity = 0 if host_set is None else host_set.capacity
            self.set_hint.setText(
                f"Hit group {set_index}: none of yours yet, the base monster's {capacity} "
                "hitbox(es) stand."
            )
        elif editing and not vols:
            self.set_hint.setText("Pick a hit group above to copy the base monster's.")
        can_adopt = (
            editing and set_index is not None and host_set is not None and bool(host_set.spheres)
        )
        place(self.adopt_set, self.again if rows_of else self.adopt_here)
        self.adopt_set.setVisible(
            can_adopt and (bool(rows_of) or workspace.selected_attack_volume is None)
        )
        self.adopt_set.setText(
            f"Copy the base monster's hit group {set_index}" + (" again" if rows_of else "")
        )
        self.add.setVisible(
            editing and set_index is not None and workspace.selected_attack_volume is None
        )
        self.add.setText(f"Add a sphere to hit group {set_index}")
        listing = editing and bool(rows_of if set_index is not None else vols)
        for widget in (self.vols_head, self.vols):
            widget.setVisible(listing)
        self.over.setVisible(False)
        self.pick_hint.setVisible(False)
        self.edit_box.setVisible(False)
        if not listing or sess is None:
            return
        rows = rows_of if set_index is not None else list(enumerate(vols))
        if set_index is not None:
            cap = sess.capacities.get(set_index)
            head = f"Hit group {set_index}: {len(rows)} hitbox(es)" + (
                "" if cap is None else f", {cap} fit"
            )
            over = sess.over_capacity(set_index)
        else:
            head = f"{len(vols)} hitbox(es) in {len(sess.sets())} hit group(s)"
            over = sum(sess.over_capacity_all().values())
        self.vols_head.setText(head)
        self.over.setText(f"{over} more than fit: the game drops the rest of the group")
        self.over.setVisible(over > 0)
        cells, data, colors, tips = [], [], [], []
        for index, volume in rows:
            changed = sess.volume_changed(index)
            offset = volume.offset or (0.0, 0.0, 0.0)
            if volume.is_node_space:
                bone, tip = "attack", f"Joint {volume.bone}: the attack's own place, its origin."
            elif volume.is_marker:
                bone, tip = "0x7D", "A marker the game reads past, with no shape. Drawn nowhere."
            else:
                bone, tip = str(volume.bone), ""
            cells.append(
                (f"{index}{' *' if changed else ''}", str(volume.set), bone, f"{volume.radius:g}")
            )
            data.append(index)
            colors.append(set_color(volume.set))
            bits = (
                f"{volume.shape}, offset {offset[0]:g} {offset[1]:g} {offset[2]:g}",
                "Changed, not saved yet." if changed else "",
                tip,
            )
            tips.append(" ".join(bit for bit in bits if bit))
        self.vols.set_rows(cells, data, colors=colors, tips=tips)
        self.vols.fit(8)
        pick = workspace.selected_attack_volume
        if pick is None or not 0 <= pick < len(vols):
            self.vols.clearSelection()
            self.pick_hint.setVisible(True)
            return
        self.vols.select_data(pick)
        volume = vols[pick]
        bone_count = 0 if workspace.scene is None else workspace.scene.rig.joint_count
        self.form.show_volume(f"Hitbox {pick}", volume, bone_count)
        self.form.bone.setToolTip(
            f"A joint of your port's skeleton ({bone_count} joints); 126 and 127 are the attack's "
            "own"
            " place. Pick a joint in the view to read it."
        )
        self.set_box.setMaximum(max(len(host.sets) - 1, volume.set))
        kit.put(self.set_box, volume.set)
        self.set_swatch.set(set_color(volume.set))
        kit.put(self.label, volume.label)
        self.edit_box.setVisible(True)

    def _levers(self, host: AttackIntel, sess: AttackSession | None) -> None:
        workspace = self.workspace
        host_pair = workspace.host_pair()
        if workspace.selected_set is not None:
            recs = host.attacks_using(workspace.selected_set)
            title = f"Attacks using hit group {workspace.selected_set}"
        elif host_pair is not None and workspace.pair is not None:
            recs = host.records_for(host_pair.attack_ids, workspace.host_species)
            title = f"Attacks ({workspace.pair[0]},{workspace.pair[1]}) spawns"
        else:
            recs, title = [], ""
        self._records = list(recs)
        if not title:
            self.records_head.setText("Pick a hit group or an action to see its attacks.")
        elif not recs:
            self.records_head.setText(f"{title}: none.")
        else:
            self.records_head.setText(f"{title}: power, element, group.")
        self.records.setVisible(bool(recs))
        self.to_host.setVisible(bool(recs) and sess is not None)
        cells, tips = [], []
        for record in recs:
            mine = None if sess is None else sess.attack(record.id)
            vals = []
            for key in LEVERS:
                value = None if mine is None else getattr(mine, key)
                vals.append(int(getattr(record, key)) if value is None else int(value))
            tuned = mine is not None and not mine.is_empty
            cells.append(
                [
                    str(record.id),
                    str(vals[0]),
                    f"0x{vals[1]:02X}",
                    str(vals[2]),
                    "yours" if tuned else "base",
                ]
            )
            tips.append(
                f"attack 0x{record.address:08X}: kind {record.kind}, angle {record.angle}, tag "
                f"0x{record.tag:02X};"
                " the rest is not decoded"
            )
        editable = [False, True, True, True, False] if sess is not None else False
        self.records.set_cells(cells, editable=editable, tips=tips)
        self.records.fit(6)
