# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Assets panel: the map's other areas, their objects and texture slots, to copy here;
the group that draws a copy under More."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

import numpy as np
from mhfu.stage import stage_name, stage_title
from mhfu_map_edit import shapes
from mhfu_map_edit.edit import OBJECT, EditError, Selection, count
from PySide6.QtWidgets import QLabel, QWidget

from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit

from .common import MapPanel, column, thumbnail

if TYPE_CHECKING:
    from mhfu_map_edit.scene import Array, Key, MapScene, MeshGroup
    from mhp_formats.tmh import TextureImage

    from mhfu_studio.shell.studio import Studio

    from ..workspace import MapWorkspace

T = TypeVar("T")
OBJECTS = 60
"""The largest objects of a group offered, at least three vertices each."""
THUMB = 96


def object_label(group: MeshGroup, component: int) -> str:
    ids = group.component_vertices(component)
    size = group.positions[ids].max(0) - group.positions[ids].min(0)
    return (
        f"object {component}: {count(len(group.component_faces(component)), 'triangle')},"
        f" {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f}"
    )


def objects(group: MeshGroup) -> list[tuple[str, str]]:
    """(component, label) of the group's largest objects, largest first."""
    sizes = np.bincount(group.components, minlength=group.component_count)
    order = [int(component) for component in np.argsort(sizes)[::-1] if sizes[component] >= 3][
        :OBJECTS
    ]
    return [(str(component), object_label(group, component)) for component in order]


def group_id(key: Key) -> str:
    return f"{key[0]}.{key[1]}"


def key_of(gid: str) -> Key:
    sub, group_index = gid.split(".")
    return int(sub), int(group_index)


def _same(left: object, right: object) -> bool:
    return left is right or (isinstance(left, int | str | tuple) and left == right)


class AssetsPanel(MapPanel):
    def __init__(self, workspace: MapWorkspace, studio: Studio) -> None:
        super().__init__(workspace, studio)
        self.src: int | None = None
        self.gid: str | None = None
        self.obj: str | None = None
        self.into: str | None = None
        self.slot: str | None = None
        self._memos: dict[str, tuple[tuple[object, ...], Any]] = {}

        self.section = kit.choice(
            [],
            tip="The area to copy from: any area of the loaded one's map, itself too",
            on=lambda value: self._pick("src", int(value)),
            name="section",
        )
        head = kit.Form()
        head.row("From", self.section)

        obj = kit.Section(
            "Copy an object", tip="A piece of scenery from that area, drawn by a group of this one"
        )
        self.group = kit.choice(
            [],
            tip="The group to take an object from: a group draws all its triangles with one"
            " texture",
            on=lambda value: self._pick("gid", value),
            name="source_group",
        )
        self.object = kit.choice(
            [],
            tip="An object of that group: one connected piece of mesh, largest first, with its"
            " triangles and size",
            on=lambda value: self._pick("obj", value),
            name="object",
        )
        form = kit.Form()
        form.row("Group", self.group)
        form.row("Object", self.object)
        self.need = kit.Alert(level="info")
        self.mismatch = kit.Alert()
        self.where = kit.label(role="muted")
        self.where.setToolTip(
            "Where the Add panel puts a new shape: the selection, the last click or a typed point"
        )
        self.unsaved = kit.Alert(
            "Save the document first (File > Save): the copy is written into its assets/ folder."
        )
        self.copy_button = kit.button(
            "Copy the object here",
            tip="Copies the object here, where the Add panel puts a new shape and turned by its"
            " rotation. The copy is saved as an OBJ file in the document's assets/ folder.",
            on=studio.act("copy object", self.copy),
            role="primary",
            name="copy_button",
        )
        parts: tuple[QWidget, ...] = (form, self.need, self.mismatch, self.where, self.unsaved)
        for widget in (*parts, self.copy_button):
            obj.body.addWidget(widget)

        tex = kit.Section(
            "Copy a texture", tip="A picture from that area's textures, into a slot of this one"
        )
        self.slot_box = kit.choice(
            [],
            tip="A slot of that area's textures: one numbered picture, with its size",
            on=lambda value: self._pick("slot", value),
            name="slot_box",
        )
        self.thumb = QLabel()
        self.thumb.setToolTip("The picture in that slot")
        self.goes = kit.label(role="muted")
        self.copy_tex = kit.button(
            "Copy the texture",
            tip="Replaces a slot of this area with that picture: everything here wearing the"
            " slot wears the new one. Send to game shows it in the running game.",
            on=studio.act("copy texture", self.copy_texture),
            name="copy_tex",
        )
        slots = kit.Form()
        slots.row("Slot", self.slot_box)
        for widget in (slots, self.thumb, self.goes, self.copy_tex):
            tex.body.addWidget(widget)

        more = kit.More(
            tip="The group here that draws a copied object, and what the area holds", name="more"
        )
        self.target = kit.choice(
            [],
            tip="The group here that draws the copy, in its free drawing slots or those of its"
            " objects you select. Picking something in the view picks its group.",
            on=lambda value: self._pick("into", value),
            name="target",
        )
        into = kit.Form()
        into.row("Into group", self.target)
        self.counts = kit.label(role="muted")
        more.body.addWidget(into)
        more.body.addWidget(self.counts)

        page, lay = column()
        for part in (head, obj, tex, more):
            lay.addWidget(part)
        lay.addStretch(1)
        self.obj_section, self.tex_section = obj, tex
        self.gate = self.gated(page, "copy objects and textures into it")

    # ---- picks ------------------------------------------------------------------------ #

    def _pick(self, what: str, value: object) -> None:
        self.studio.act("pick", lambda: setattr(self, what, value))()

    def _memo(self, name: str, key: tuple[object, ...], compute: Callable[[], T]) -> T:
        """`compute()` again only when `key` changed (objects by identity)."""
        old = self._memos.get(name)
        if old is not None and len(old[0]) == len(key):
            if all(
                _same(old_part, new_part) for old_part, new_part in zip(old[0], key, strict=True)
            ):
                got: T = old[1]
                return got
        value = compute()
        self._memos[name] = (key, value)
        return value

    # ---- what is picked --------------------------------------------------------------- #

    def other(self) -> MapScene | None:
        workspace = self.workspace
        if workspace.scene is not None and self.src == workspace.scene.stage:
            return workspace.scene
        return workspace.asset_scene(self.src) if self.src is not None else None

    def source(self) -> tuple[MeshGroup, int] | None:
        """The picked group and object of the other section."""
        other = self.other()
        if other is None or self.gid is None or self.obj is None:
            return None
        try:
            return other.group(*key_of(self.gid)), int(self.obj)
        except KeyError:
            return None

    def into_group(self) -> MeshGroup | None:
        scene = self.workspace.scene
        if scene is None or self.into is None:
            return None
        try:
            return scene.group(*key_of(self.into))
        except KeyError:
            return None

    def sacrifice(self, target_group: MeshGroup) -> Selection | None:
        sel = self.workspace.selection
        return sel if target_group.key in sel.vertices else None

    # ---- actions ---------------------------------------------------------------------- #

    def copy(self) -> None:
        """The picked object packed into the target group here."""
        workspace, sess, src, target_group = (
            self.workspace,
            self.workspace.session,
            self.source(),
            self.into_group(),
        )
        if sess is None or src is None or target_group is None or self.src is None:
            return
        if sess.base_dir is None:
            workspace.message = (
                "save the document first (File > Save): the copy goes into its assets/"
            )
            return
        group, cid = src
        other = self.other()
        assert other is not None
        ids: Array = group.component_vertices(cid)
        position = tuple(workspace.add.placement())
        vertices, triangles, uvs = shapes.from_group(
            other, group.key, ids, position=position, rotate_y=workspace.add.rotate
        )
        name = shapes.next_asset_name(sess.base_dir, f"st{self.src:03d}_g{group.vg_rec}")
        shapes.write_obj(
            sess.base_dir / name, vertices, triangles, uvs, name.split("/")[-1].rsplit(".", 1)[0]
        )
        colour = None
        if group.colours is not None:
            colour = [int(x) for x in group.colours[ids].mean(0).round()]
        uv_mode = (
            "obj" if (group.texture == target_group.texture and not group.untextured) else "planar"
        )
        try:
            new = sess.add_mesh(
                target_group.key,
                name,
                len(triangles),
                sacrifice=self.sacrifice(target_group),
                uv=uv_mode,
                colour=colour,
            )
        except EditError as error:
            workspace.message = f"refused: {plain(str(error))}"
            (sess.base_dir / name).unlink(missing_ok=True)
            return
        workspace.after_commit(sess.ops[-1:])
        workspace.tools.kind = OBJECT
        workspace.tools.select(new)

    def copy_texture(self) -> None:
        workspace, sess = self.workspace, self.workspace.session
        if sess is None or self.src is None or self.slot is None:
            return
        workspace.perform(
            "texture",
            sess.import_texture,
            workspace.tex_target,
            from_=(self.src, int(self.slot)),
            keep_palette=workspace.tex_keep,
        )

    # ---- sync ------------------------------------------------------------------------- #

    def sync(self) -> None:
        workspace = self.workspace
        if not self.gate.check(workspace):
            return
        scene, atlas = workspace.scene, workspace.atlas
        assert scene is not None and atlas is not None
        secs = (
            [x for x in atlas.row(workspace.row).sections if x.present]
            if workspace.row is not None
            else []
        )
        if not secs:
            self.gate.need("Nothing to copy from", "The loaded area's map has no other area.")
            return
        if self.src not in [x.stage for x in secs]:
            self.src = secs[0].stage
        kit.refill(
            self.section,
            [
                (
                    str(x.stage),
                    f"{stage_title(x.stage)}{'  (this one)' if x.stage == scene.stage else ''}",
                )
                for x in secs
            ],
            str(self.src),
        )
        other = self.other()
        self.obj_section.setVisible(other is not None)
        self.tex_section.setVisible(other is not None)
        if other is None:
            self.counts.setText(f"{stage_title(self.src)} could not be loaded.")
            return
        self.counts.setText(
            f"{stage_name(self.src)} holds {count(len(other.groups), 'group')},"
            f" {count(sum(group.component_count for group in other.groups), 'object')} and"
            f" {count(len(other.textures), 'texture')}."
        )
        self._sync_object(scene, other)
        self._sync_texture(other)

    def _sync_object(self, scene: MapScene, other: MapScene) -> None:
        workspace, sess = self.workspace, self.workspace.session
        assert sess is not None
        groups = [group for group in other.groups if group.face_count]
        ids = [group_id(group.key) for group in groups]
        if self.gid not in ids:
            self.gid = ids[0] if ids else None
        kit.refill(
            self.group,
            [
                (
                    group_id(group.key),
                    f"{group.label}: {count(group.component_count, 'object')}, "
                    + ("no texture" if group.untextured else f"texture slot {group.texture}"),
                )
                for group in groups
            ],
            self.gid,
        )
        picked = other.group(*key_of(self.gid)) if self.gid is not None else None
        objs = self._memo(
            "objects", (picked,), lambda: objects(picked) if picked is not None else []
        )
        if self.obj not in [component for component, _ in objs]:
            self.obj = objs[0][0] if objs else None
        kit.refill(self.object, objs, self.obj)
        targets = [(group_id(group.key), group.label) for group in scene.groups]
        if self.into not in [key for key, _ in targets] and targets:
            add = workspace.add.group  # the Add panel's group, which a selection sets
            self.into = targets[add if 0 <= add < len(targets) else 0][0]
        kit.refill(self.target, targets, self.into)
        src, target_group = self.source(), self.into_group()
        ready = src is not None and target_group is not None
        for widget in (self.need, self.where, self.copy_button):
            widget.setEnabled(ready)
        if src is None or target_group is None:
            self.need.setText("This group has no object with faces.")
            self.mismatch.hide()
            return
        group, cid = src
        sac = self.sacrifice(target_group)
        cap = self._memo(
            "capacity",
            (target_group, sess.revision, sac),
            lambda: sess.capacity(target_group.key, sac),
        )
        tris = self._memo("faces", (group, cid), lambda: len(group.component_faces(cid)))
        note = " (replacing the selection)" if sac else ""
        self.need.setText(f"Needs {tris} triangles; room for {cap} in {target_group.label}{note}.")
        self.need.set_level("error" if tris > cap else "info")
        self.mismatch.setText(
            f"It wears texture slot {group.texture}, which holds another picture here: copy that"
            f" texture too (below), or it wears {target_group.label}'s."
        )
        differs = self._memo(
            "mismatch", (group, scene.textures), lambda: _differs(group, scene, other)
        )
        self.mismatch.setVisible(differs)
        position = workspace.add.placement()
        self.where.setText(f"Lands at {position[0]:.0f}, {position[1]:.0f}, {position[2]:.0f}.")
        self.unsaved.setVisible(sess.base_dir is None)
        self.copy_button.setEnabled(sess.base_dir is not None and tris <= cap)

    def _sync_texture(self, other: MapScene) -> None:
        workspace = self.workspace
        slots = [
            (str(texture.index), f"slot {texture.index} ({texture.width} x {texture.height})")
            for texture in other.textures
        ]
        if self.slot not in [slot for slot, _ in slots]:
            self.slot = slots[0][0] if slots else None
        kit.refill(self.slot_box, slots, self.slot)
        texture: TextureImage | None = (
            other.texture(int(self.slot)) if self.slot is not None else None
        )
        pix = self._memo(
            "thumb", (texture,), lambda: thumbnail(texture, THUMB) if texture is not None else None
        )
        if pix is not None:
            self.thumb.setPixmap(pix)
        else:
            self.thumb.clear()
        here = workspace.scene.texture(workspace.tex_target) if workspace.scene else None
        size = f" ({here.width}x{here.height})" if here else ""
        self.goes.setText(
            f"Goes into slot {workspace.tex_target}{size} here. Pick another slot in the Textures "
            "panel."
        )
        self.copy_tex.setText(f"Copy into slot {workspace.tex_target}")
        self.copy_tex.setEnabled(texture is not None)


def _differs(group: MeshGroup, here: MapScene, there: MapScene) -> bool:
    """The group's texture slot holds other pixels here than in its own section."""
    if group.texture is None or group.untextured:
        return False
    here_texture, there_texture = here.texture(group.texture), there.texture(group.texture)
    return (
        here_texture is None
        or there_texture is None
        or (here_texture.width, here_texture.height, here_texture.rgba)
        != (there_texture.width, there_texture.height, there_texture.rgba)
    )
