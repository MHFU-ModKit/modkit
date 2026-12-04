# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Parts panel: where he can be hit and for how much, the base monster's tables or yours.

`part` (the counter that breaks) and `hitzone_row` (the grid row a hit is scaled by) are
different fields of one record: a Tigrex wing is part 6 and row 5."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from mhfu import hitzone
from mhfu.em.intel import HitSphere, PartIntel
from mhfu_port.manifest import Hurtbox
from PySide6.QtWidgets import QVBoxLayout, QWidget

from mhfu_studio.monster import validate
from mhfu_studio.monster.render.hitboxes import PART_COLORS
from mhfu_studio.monster.tools import HOST, HURT, PORT
from mhfu_studio.ui import findings, kit

from .push import PushRow
from .widgets import (
    SendRow,
    VolumeForm,
    VolumePanel,
    base_name,
    export_button,
    place,
    shared_note,
    sync_see_through,
    sync_source,
    tiles,
)

if TYPE_CHECKING:
    from mhfu_studio.monster.parts import PartSession
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

Vol = HitSphere | Hurtbox
HOST_BONES = (
    "They keep the base monster's joint numbers: on your skeleton that is a start you can see,"
    " not the answer."
)
PART_VS_ROW = (
    "A breakable part is one of eight damage counters: what breaks when enough damage lands."
    " The damage row is which grid row scales a hit: a Tigrex wing is part 6 but row 5."
)
GRID_NOTE = (
    "Export writes the damage grid and the hurtboxes into the game. Grid writes change the damage"
    " a hit does; whether hurtbox writes move where hits land is unverified in game."
)


def _part(volume: Vol) -> int:
    return (volume.part or 0) & hitzone.PART_MASK


def _row(volume: Vol) -> int:
    return volume.hitzone_row or 0


class PartsPanel(VolumePanel):
    """Where the monster can be hit: show, copy the base monster's, pick, change, send."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        lay = self.lay
        self.add_show_section(
            tip="Whose tables, and whether the view draws them",
            what="hurtboxes and damage grid",
            on_source=lambda source: self._act("parts", lambda: self._source(source)),
            draw_tip="Draws the hurtboxes on the monster, coloured by breakable part",
            on_draw=lambda enabled: self._act("show parts", lambda: self._show(enabled)),
        )

        start = kit.Section(
            "Start from the base monster", tip="Copy the base monster's tables into yours"
        )
        self.adopt_grid = kit.button(
            "Copy the base monster's damage grid",
            tip="Copies the base monster's damage grid into yours to change. Without one,"
            " your port takes the base monster's anyway.",
            on=self._adopt_grid,
            icon="ph.copy",
            name="adopt_grid",
        )
        self.adopt_grid.setParent(self)  # until `place` lays it out: every widget needs a parent
        self.adopt_vols = kit.button(
            "Copy the base monster's hurtboxes",
            tip="Copies the base monster's hurtboxes into yours. " + HOST_BONES,
            on=self._adopt_volumes,
            icon="ph.copy",
            name="adopt_vols",
        )
        self.adopt_vols.setParent(self)
        self.vols_top, self.grid_top = QVBoxLayout(), QVBoxLayout()
        start.body.addLayout(self.vols_top)
        start.body.addLayout(self.grid_top)
        self.start_box = start
        lay.addWidget(start)

        parts = kit.Section("Breakable parts", tip=PART_VS_ROW)
        self.summary = kit.label(role="muted")
        self.orphans = kit.Alert(level="error")
        self.parts = kit.Table(
            ["Part", "Name", "Hurtboxes", "Damage row"],
            tip="The eight breakable parts and the hurtboxes that feed each. Click one to light"
            " only its hurtboxes in the view.",
            name="parts",
        )
        self.parts.picked.connect(self._pick_part)
        self.part_name = kit.text_field(
            tip="A name for the picked part, written into the manifest's [parts]",
            placeholder="head",
            name="part_name",
        )
        self.part_name.returnPressed.connect(self._name_part)
        self.part_name.textEdited.connect(lambda text: setattr(workspace, "part_name_buf", text))
        self.name_button = kit.button(
            "Name",
            tip="Names the picked part in your manifest",
            on=self._name_part,
            name="name_button",
        )
        self.name_row = kit.row(self.part_name, self.name_button)
        self.sever = kit.integer(
            tip="The picked part can be cut off only once the monster's HP is under this percent."
            " 0: at any HP.",
            low=0,
            high=100,
            on=self._sever_below,
            name="sever",
        )
        self.sever_form = kit.Form()
        self.sever_form.row("Severable below HP %", self.sever)
        for widget in (self.summary, self.orphans, self.parts, self.name_row, self.sever_form):
            parts.body.addWidget(widget)
        lay.addWidget(parts)

        vols = kit.Section("Hurtboxes", tip="Pick one here or click it in the view, then change it")
        self.host_hint = kit.label(role="muted")
        self.to_port = kit.button(
            "Edit yours",
            tip="Switches to your port's hurtboxes, the ones you can change",
            on=lambda: self._act("parts", lambda: self._source(PORT)),
            role="primary",
            name="to_port",
        )
        self.add = kit.button(
            "Add a sphere",
            tip="Adds one sphere on joint 1 to your hurtboxes, to move where you want it",
            on=self._add,
            icon="ph.plus",
            name="add_hurtbox",
        )
        self.vols_head = kit.label(role="muted")
        self.over = kit.Alert(level="error")
        self.only = kit.check(
            "Only the picked part",
            tip="Lists only the hurtboxes of the part picked above",
            on=lambda enabled: self._act(
                "only part", lambda: setattr(workspace, "only_selected_part", enabled)
            ),
            name="only",
        )
        self.vols = kit.Table(
            ["#", "Joint", "Radius", "Part", "Damage row"],
            tip="Your hurtboxes, one per row; * marks one changed since the last save. Click"
            " one to change it and light it in the view.",
            swatch_column=3,
            name="hurtboxes_table",
        )
        self.vols.picked.connect(self._pick_volume)
        self.pick_hint = kit.label(
            "Pick a hurtbox, here or in the view, to change it.", role="muted"
        )
        self.part_box = kit.integer(
            tip="The breakable part this hurtbox feeds (0 to 7): what breaks when enough damage"
            " lands. Not the damage row.",
            low=0,
            high=hitzone.PART_MASK,
            on=lambda value: self._stage(part=value),
            name="part_box",
        )
        self.row_box = kit.integer(
            tip="Which damage row's percentages this hurtbox takes (0 to 6). Not the part.",
            low=0,
            high=hitzone.MAX_ROW,
            on=lambda value: self._stage(hitzone_row=value),
            name="row_box",
        )
        self.form = VolumeForm(
            self._stage,
            lambda: None if workspace.viewport is None else workspace.viewport.selected_joint,
            bone_tip="A joint of your port's skeleton. Pick a joint in the view to read it.",
            extra=[("Part", self.part_box), ("Damage row", self.row_box)],
        )
        self.copy = kit.button(
            "Duplicate",
            tip="Adds a copy of this hurtbox to move",
            on=self._copy,
            icon="ph.copy",
            name="copy_hurtbox",
        )
        self.look = kit.button(
            "Frame it",
            tip="Points the camera at this hurtbox",
            on=self._act_slot("frame hurtbox", self._look),
            icon="ph.crosshair",
            name="look_at_hurtbox",
        )
        self.delete = kit.button(
            "Delete",
            tip="Removes this hurtbox",
            on=self._delete,
            role="danger",
            icon="ph.trash",
            name="delete_hurtbox",
        )
        self.form_box = QWidget()
        form_layout = QVBoxLayout(self.form_box)
        form_layout.setContentsMargins(0, 4, 0, 0)
        form_layout.addWidget(self.form)
        form_layout.addWidget(tiles(self.copy, self.look, self.delete, columns=3))
        for widget in (
            self.host_hint,
            self.to_port,
            self.vols_head,
            self.over,
            self.only,
            self.vols,
            self.add,
            self.pick_hint,
            self.form_box,
        ):
            vols.body.addWidget(widget)
        self.vols_box = vols
        lay.addWidget(vols)

        grid = kit.Section(
            "Damage grid",
            tip="How much of each kind of damage a hit takes, in percent, per row and per state",
        )
        self.grid_head = kit.label(role="muted")
        self.states = kit.Segmented(
            [("0", "state 0")],
            tip="The monster's states: normal, enraged and so on, each with its own grid",
            on=lambda state: self._act(
                "grid state", lambda: setattr(workspace, "grid_state", int(state))
            ),
            name="damage_states",
        )
        self.state_row = QWidget()
        self.state_lay = QVBoxLayout(self.state_row)
        self.state_lay.setContentsMargins(0, 0, 0, 0)
        self.state_lay.addWidget(self.states)
        self._state_names: tuple[str, ...] = ()
        self._heads: tuple[str, ...] = ()
        self.grid = kit.Grid(
            hitzone.COLUMNS,
            tip="Percent of each damage kind a hit on a row's hurtboxes takes (0 to 255);"
            " double-click a cell to type once you have a grid of your own. A * marks a"
            " column whose name is a guess.",
            rows=[str(row) for row in range(hitzone.MAX_ROW + 1)],
            name="damage_grid",
        )
        self.grid.edited.connect(self._grid_edit)
        for column_index, col in enumerate(hitzone.COLUMNS):
            head = self.grid.horizontalHeaderItem(column_index)
            if head is not None:
                head.setToolTip(hitzone.COLUMN_PROVENANCE.get(col, ""))
        self.shared = kit.Alert()
        for widget in (self.grid_head, self.state_row, self.grid, self.shared):
            grid.body.addWidget(widget)
        lay.addWidget(grid)

        self.send = SendRow(workspace, studio)
        self.push = PushRow(workspace, studio)
        lay.addWidget(self.send)
        lay.addWidget(self.push)
        self.no_manifest = kit.label(
            "This scene has no manifest, so there is nothing to write parts into.", role="muted"
        )
        lay.addWidget(self.no_manifest)

        self.more = kit.More(
            tip="The base monster's table address, test tools, copying again and export",
            name="more",
        )
        self.provenance = kit.label(role="muted", selectable=True)
        self.keep = kit.button(
            "Keep only the picked hurtbox",
            tip="Drops every other hurtbox: with one left, where a hit lands is the whole answer."
            " A test tool.",
            on=self._keep,
            name="keep_only_hurtbox",
        )
        self.max_row = kit.button(
            "Max the picked damage row",
            tip="Cut, impact and shot to 255% on the grid row picked: every weapon does the most"
            " the grid can say there. A quick way to prove which row a spot uses.",
            on=self._max_row,
            name="max_row",
        )
        self.again = QVBoxLayout()
        self.grid_text = kit.label(GRID_NOTE, role="muted")
        self.export = export_button(workspace, studio)
        self.more.body.addWidget(self.provenance)
        self.more.body.addWidget(tiles(self.keep, self.max_row, columns=1))
        self.more.body.addLayout(self.again)
        self.more.body.addWidget(self.grid_text)
        self.finish(
            self.more,
            self.export,
            {
                validate.PART_NAME: self.part_name,
                validate.HURT_PART: self.part_box,
                validate.HURT_JOINT: self.form.bone,
                validate.HURT_RADIUS: self.form.radius,
                validate.HURT_END: self.form.far,
                validate.HURTBOXES: self.vols,
                validate.GRID: self.grid,
            },
        )

    # ---- actions --------------------------------------------------------------------- #

    def _act_slot(self, label: str, action: Callable[[], object]) -> Callable[..., None]:
        return self.studio.act(label, action)

    def _source(self, key: str) -> None:
        self.workspace.parts_source = key
        self.workspace.selected_volume = None  # an index into the other source's list
        self.workspace.sync_hitboxes()

    def _show(self, enabled: bool) -> None:
        self.workspace.show_parts = enabled
        self.workspace.sync_hitboxes()

    def _session(self) -> PartSession:
        sess = self.workspace.part_session
        if sess is None:
            raise RuntimeError("no manifest to edit")
        return sess

    def _pick_part(self, part: object) -> None:
        if isinstance(part, int):
            pick = None if self.workspace.selected_part == part else part
            self._act("pick part", lambda: self.workspace.select_part(pick))

    def _name_part(self) -> None:
        part, name = self.workspace.selected_part, self.part_name.text()

        def run() -> None:
            sess = self._session()
            if part is not None:
                self.workspace.edit(f"part {part} = {name}", lambda: sess.name_part(part, name))

        self._act("name part", run)

    def _sever_below(self, pct: int) -> None:
        part = self.workspace.selected_part

        def run() -> None:
            sess = self._session()
            if part is not None:
                msg = f"part {part}: cut only below {pct}% HP" if pct else f"part {part}: any HP"
                self.workspace.edit(msg, lambda: sess.set_sever_below(part, pct))

        self._act("sever below", run)

    def _pick_volume(self, index: object) -> None:
        if isinstance(index, int):
            pick = None if self.workspace.selected_volume == index else index
            self._act("pick volume", lambda: self.workspace.select_volume(pick))

    def _stage(self, **fields: Any) -> None:
        index = self.workspace.selected_volume

        if index is not None:
            self._act("edit volume", lambda: self.workspace.edit_volume(HURT, index, **fields))

    def _add(self) -> None:
        def run() -> None:
            sess = self._session()
            new = Hurtbox(bone=1, radius=150.0, part=1, hitzone_row=0, offset=[0.0, 0.0, 0.0])
            if self.workspace.edit("added a hurtbox", lambda: sess.add_volume(new)):
                self.workspace.select_volume(len(sess.volumes()) - 1)

        self._act("add volume", run)

    def _keep(self) -> None:
        index = self.workspace.selected_volume

        def run() -> None:
            sess = self._session()
            if index is None:
                return
            gone = len(sess.volumes()) - 1
            msg = f"kept hurtbox {index}, dropped {gone}: a hit lands there or nowhere"
            if self.workspace.edit(msg, lambda: sess.keep_only(index)):
                self.workspace.select_volume(0)

        self._act("keep only", run)

    def _delete(self) -> None:
        index = self.workspace.selected_volume

        def run() -> None:
            sess = self._session()
            if index is not None and self.workspace.edit(
                f"deleted hurtbox {index}", lambda: sess.remove_volume(index)
            ):
                self.workspace.select_volume(None)

        self._act("delete volume", run)

    def _copy(self) -> None:
        index = self.workspace.selected_volume

        def run() -> None:
            sess = self._session()
            if index is None:
                return
            volume = sess.volumes()[index]
            if self.workspace.edit(f"hurtbox {index} duplicated", lambda: sess.add_volume(volume)):
                self.workspace.select_volume(len(sess.volumes()) - 1)

        self._act("duplicate volume", run)

    def _look(self) -> None:
        self.workspace.tools.frame(HURT, self.workspace.selected_volume)

    def _grid_edit(self, row: int, column: int, value: int) -> None:
        state = self.workspace.grid_state

        def run() -> None:
            sess = self._session()
            name = sess.states()[state].name
            msg = f"{name} row {row} {hitzone.COLUMNS[column]} = {value}"
            self.workspace.edit(msg, lambda: sess.set_hitzone(state, row, column, value))

        self._act("grid", run)

    def _max_row(self) -> None:
        state, row = self.workspace.grid_state, self.grid.currentRow()

        def run() -> None:
            sess = self._session()
            if row < 0:
                self.workspace.message = "pick a damage row in the grid first"
                return
            name = sess.states()[state].name
            msg = f"{name} row {row}: cut, impact, shot = 255, the most a byte says"
            self.workspace.edit(msg, lambda: sess.fill_row(state, row, 255))

        self._act("max row", run)

    def _adopt_grid(self) -> None:
        def run() -> None:
            sess, host = self._session(), self.workspace.host_parts()
            if host is None:
                return
            states = host.states
            msg = f"copied the damage grid of {base_name(self.workspace)} into yours"
            if self.workspace.edit(msg, lambda: sess.adopt_grid(states)):
                self._source(PORT)

        self._act("adopt grid", run)

    def _adopt_volumes(self) -> None:
        def run() -> None:
            sess, host = self._session(), self.workspace.host_parts()
            if host is None:
                return
            got = sess.adopt_volumes(host.spheres(), source=base_name(self.workspace))
            self.workspace.parts_source = PORT
            self.workspace.sync()
            self.workspace.message = got.describe()

        self._act("adopt volumes", run)

    # ---- sync ------------------------------------------------------------------------ #

    def volumes_now(self) -> Sequence[Vol]:
        """Whichever source the panel shows."""
        workspace = self.workspace
        if workspace.parts_source == PORT:
            sess = workspace.part_session
            return [] if sess is None else sess.volumes()
        host = workspace.host_parts()
        return [] if host is None else host.spheres()

    def sync(self) -> None:
        workspace = self.workspace
        self.pages.show_page(workspace.scene is not None)
        if workspace.scene is None:
            return
        host, sess = workspace.host_parts(), workspace.part_session
        sync_source(self.source, workspace, workspace.parts_source)
        kit.put(self.draw, workspace.show_parts)
        sync_see_through(self.xray, workspace)
        port = workspace.parts_source == PORT
        missing = not port and host is None
        gap = workspace.intel_gap("part")
        if gap and workspace.manifest is not None:
            gap += " Your port still takes hurtboxes of its own."
        self.no_intel.setText(gap)
        self.no_intel.setVisible(missing)
        vols = self.volumes_now()
        self._parts(vols, host, sess, missing)
        self._volumes(sess, port)
        self._grid(host, sess)
        has_doc = sess is not None and workspace.manifest is not None
        self._start(host, sess if has_doc else None)
        self.send.setVisible(has_doc)
        self.send.sync()
        self.push.setVisible(has_doc)
        self.push.sync()
        self.export.setEnabled(workspace.exportable())
        self.no_manifest.setVisible(not has_doc)
        self.keep.setEnabled(port and workspace.selected_volume is not None)
        findings.take(workspace, self.lands)

    def _start(self, host: PartIntel | None, sess: PartSession | None) -> None:
        """A copy of the base monster's tables: on top while yours lacks one, else in More."""
        shown = False
        for button, top, has, what in (
            (
                self.adopt_vols,
                self.vols_top,
                host is not None and bool(host.spheres()),
                "hurtboxes",
            ),
            (self.adopt_grid, self.grid_top, host is not None and host.has_grid, "damage grid"),
        ):
            mine = sess is not None and bool(
                sess.volumes() if button is self.adopt_vols else sess.states()
            )
            place(button, self.again if mine else top)
            button.setText(f"Copy the base monster's {what}" + (" again" if mine else ""))
            button.setVisible(sess is not None and has)
            shown |= sess is not None and has and not mine
        self.start_box.setVisible(shown)

    def _parts(
        self, vols: Sequence[Vol], host: PartIntel | None, sess: PartSession | None, missing: bool
    ) -> None:
        workspace = self.workspace
        bone_count = 0 if workspace.scene is None else workspace.scene.rig.joint_count
        real = [volume for volume in vols if not volume.is_marker]
        markers = "" if len(real) == len(vols) else f", +{len(vols) - len(real)} marker(s)"
        self.summary.setText(
            f"{len(real)} hurtbox(es) on {len({volume.bone for volume in real})} of {bone_count} "
            f"joints{markers}"
        )
        prov = ""
        if workspace.parts_source == HOST and host is not None:
            if host.active is not None:
                species_text = ",".join(map(str, host.active.species)) or "?"
                prov = (
                    f"The hurtbox set species {species_text} walks: 0x{host.active.address:08X}"
                    f" ({host.capacity} records). The overlay holds {len(host.hurtboxes)}; the"
                    " rest are other species ids'."
                )
            else:
                prov = (
                    "Every hurtbox set in the overlay: this data does not say which one the"
                    " species walks."
                )
        self.provenance.setText(prov)
        self.provenance.setVisible(bool(prov))
        lost = workspace.part_orphans
        self.orphans.setText(
            f"{len(lost)} hurtbox(es) name a joint your skeleton does not have"
            f" ({', '.join(str(getattr(volume, 'bone', '?')) for volume in lost[:6])}), so they "
            "are drawn"
            " nowhere. Joint numbers belong to the skeleton they were made for."
        )
        self.orphans.setVisible(bool(lost))
        self.parts.setVisible(not missing)
        by_part: dict[int, list[Vol]] = {}
        for volume in vols:
            by_part.setdefault(_part(volume), []).append(volume)
        rows, tips = [], []
        for part_id in range(hitzone.PART_MASK + 1):
            mine = by_part.get(part_id, [])
            name = "" if sess is None else sess.name_of(part_id)
            bones = sorted({volume.bone for volume in mine})
            rws = sorted({_row(volume) for volume in mine})
            rows.append(
                (
                    str(part_id),
                    name or ("none" if part_id == 0 else ""),
                    str(len(mine)) if mine else "",
                    ",".join(map(str, rws)),
                )
            )
            tip = [f"joints {', '.join(map(str, bones))}"] if bones else []
            if len(rws) > 1:
                tip.append(
                    "Its hurtboxes use different damage rows, so they take different"
                    " percentages. Not an error: the Tigrex's wings do it."
                )
            tips.append("\n".join(tip))
        part_count = hitzone.PART_MASK + 1
        self.parts.set_rows(
            rows, list(range(part_count)), colors=list(PART_COLORS[:part_count]), tips=tips
        )
        self.parts.fit(part_count)
        if workspace.selected_part is None:
            self.parts.clearSelection()
        else:
            self.parts.select_data(workspace.selected_part)
        naming = workspace.selected_part is not None and sess is not None
        self.name_row.setVisible(naming)
        if naming and workspace.selected_part is not None:
            self.name_button.setText(f"Name part {workspace.selected_part}")
            kit.put(self.part_name, workspace.part_name_buf)
        part = workspace.selected_part
        cuts = sess is not None and part is not None and sess.severable(part)
        self.sever_form.setVisible(cuts)
        if sess is not None and part is not None and cuts:
            kit.put(self.sever, sess.sever_below(part) or 0)

    def _volumes(self, sess: PartSession | None, port: bool) -> None:
        workspace = self.workspace
        vols = [] if sess is None else sess.volumes()
        editing = port and sess is not None
        self.vols_box.setVisible(sess is not None)
        self.host_hint.setVisible(not port)
        self.to_port.setVisible(not port)
        if not port:
            self.host_hint.setText(
                "These are the base monster's hurtboxes, read only. To change them, edit yours"
                + (": copy the base monster's first, above." if not vols else ".")
            )
        for widget in (self.vols_head, self.vols):
            widget.setVisible(editing and bool(vols))
        self.add.setVisible(editing and not vols)
        if not editing or sess is None:
            self.over.setVisible(False)
            self.only.setVisible(False)
            self.pick_hint.setVisible(False)
            self.form_box.setVisible(False)
            return
        head = f"{len(vols)} hurtbox(es)"
        if sess.capacity is not None:
            head += f", {sess.capacity} fit"
        self.vols_head.setText(head)
        self.over.setText(f"{sess.over_capacity} more than fit: the game drops the rest")
        self.over.setVisible(sess.over_capacity > 0)
        self.only.setVisible(bool(vols) and workspace.selected_part is not None)
        self.only.setText(f"Only part {workspace.selected_part}")
        kit.put(self.only, workspace.only_selected_part)
        rows, data, colors, tips = [], [], [], []
        for index, volume in enumerate(vols):
            part = _part(volume)
            if workspace.only_selected_part and workspace.selected_part not in (None, part):
                continue
            changed = sess.volume_changed(index)
            offset = volume.offset or (0.0, 0.0, 0.0)
            rows.append(
                (
                    f"{index}{' *' if changed else ''}",
                    f"0x{volume.bone:X} marker" if volume.is_marker else str(volume.bone),
                    f"{volume.radius:g}",
                    str(part),
                    str(_row(volume)),
                )
            )
            data.append(index)
            colors.append(PART_COLORS[part])
            tip = [f"{volume.shape}, offset {offset[0]:g} {offset[1]:g} {offset[2]:g}"]
            if changed:
                tip.append("Changed, not saved yet.")
            if volume.is_marker:
                tip.append("A marker for the game, not a joint: 0x7D is the tail-sever skip.")
            tips.append(" ".join(tip))
        self.vols.set_rows(rows, data, colors=colors, tips=tips)
        self.vols.fit(8)
        pick = workspace.selected_volume
        picked = pick is not None and 0 <= pick < len(vols)
        if picked and pick is not None:
            self.vols.select_data(pick)
            bone_count = 0 if workspace.scene is None else workspace.scene.rig.joint_count
            volume = vols[pick]
            self.form.show_volume(f"Hurtbox {pick}", volume, bone_count)
            kit.put(self.part_box, volume.part or 0)
            kit.put(self.row_box, volume.hitzone_row or 0)
            self.form.bone.setToolTip(
                f"A joint of your port's skeleton ({bone_count} joints). Pick a joint in the view "
                "to"
                " read it."
            )
        else:
            self.vols.clearSelection()
        self.pick_hint.setVisible(bool(vols) and not picked)
        self.form_box.setVisible(picked)

    def _grid(self, host: PartIntel | None, sess: PartSession | None) -> None:
        workspace = self.workspace
        own = [] if sess is None else sess.states()
        states: Sequence[Any] = own if own else (host.states if host is not None else ())
        editable = bool(own)
        if workspace.show_state is not None:  # a finding asked for this state
            workspace.grid_state, workspace.show_state = workspace.show_state, None
        if not states:
            self.grid_head.setText("No damage grid: copy the base monster's, above.")
            for widget in (self.state_row, self.grid):
                widget.setVisible(False)
        else:
            tail = "yours" if editable else "the base monster's, read only"
            self.grid_head.setText(f"{len(states)} state(s), {tail}")
            for widget in (self.state_row, self.grid):
                widget.setVisible(True)
            names = tuple(
                getattr(state, "name", None) or f"state {index}"
                for index, state in enumerate(states)
            )
            if names != self._state_names:
                self._state_names = names
                self.state_lay.removeWidget(self.states)
                self.states.deleteLater()
                self.states = kit.Segmented(
                    [(str(index), name) for index, name in enumerate(names)],
                    tip="The monster's states: normal, enraged and so on, each with its own grid",
                    on=lambda state: self._act(
                        "grid state", lambda: setattr(workspace, "grid_state", int(state))
                    ),
                    name="damage_states",
                )
                self.state_lay.addWidget(self.states)
            state = min(max(workspace.grid_state, 0), len(states) - 1)
            kit.put(self.states, str(state))
            inferred = set() if host is None else set(host.inferred_columns())
            heads = tuple(
                column + ("*" if column in inferred else "") for column in hitzone.COLUMNS
            )
            if heads != self._heads:
                self._heads = heads
                for column_index, text in enumerate(heads):
                    head = self.grid.horizontalHeaderItem(column_index)
                    if head is not None:
                        head.setText(text)
            rows = states[state].rows
            cells = [[str(value) for value in row] for row in rows]
            tips = [
                f"used by {owner}" if (owner := self.row_owner(row)) else ""
                for row in range(len(rows))
            ]
            self.grid.set_cells(cells, editable=editable, tips=tips)
            self.grid.fit(len(rows))
        self.max_row.setEnabled(editable)
        self.shared.setText(shared_note(workspace))
        self.shared.setVisible(editable)

    def row_owner(self, row: int) -> str:
        """Which named parts read this grid row: what makes the grid legible."""
        sess = self.workspace.part_session
        if sess is None:
            return ""
        names: list[str] = []
        for volume in self.volumes_now():
            if _row(volume) == row:
                name = sess.name_of(_part(volume))
                if name and name not in names:
                    names.append(name)
        return ", ".join(names)
