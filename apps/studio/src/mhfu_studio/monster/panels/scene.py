# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Scene, View and Joints panels: what is in the file, what is drawn, and the bones."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QVBoxLayout, QWidget

from mhfu_studio.monster import species
from mhfu_studio.monster.render import skeleton
from mhfu_studio.monster.render.mesh import MODES
from mhfu_studio.ui import kit, theme

from .widgets import NoScene, base_name

if TYPE_CHECKING:
    from mhfu_studio.monster.render.skeleton import SkeletonOverlay
    from mhfu_studio.monster.render.viewport import MonsterViewport
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

VIEWS = {
    "front": "Front",
    "back": "Back",
    "side": "Side",
    "other_side": "Other side",
    "three": "Three-quarter",
    "top": "Top",
}
SHADING = {
    "textured": ("Textured", "The model with its own textures, as the game draws it"),
    "flat": ("Flat", "One plain colour with light: the shape alone, easier to judge"),
    "vgroup": ("Groups", "Each mesh group in its own colour: which piece is which"),
}
ISOLATE = (
    ("all", "Show all", "Draw the whole model"),
    ("only", "Only tagged", "Draw only the geometry the tagged joints carry"),
    ("hide", "Hide tagged", "Draw everything except what the tagged joints carry"),
)
FORK_TIP = (
    "The fork is the joint where the body splits front from rear; the lead chain runs from the"
    " root down to it. A clip's travel must ride the lead chain, or half the animal lifts and"
    " the waist tears."
)
#: a joint's part in the rig, for its row's tip
ROLES = {
    "fork": "Where the body splits front from rear (the fork)",
    "lead": "On the chain from the root to the fork (the lead chain): a clip's travel rides it",
    "still": "No clip moves it: what hangs on it stays put",
}
GAMES = {"mhfu": "MHFU model", "mhp3rd": "MHP3rd model"}


def _look(name: str) -> Callable[[MonsterViewport], object]:
    return lambda viewport: viewport.camera.look(name)


def _page() -> tuple[QWidget, QVBoxLayout]:
    widget = QWidget()
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    return widget, lay


class ScenePanel(kit.Panel):
    """What the opened port holds."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace = workspace
        page, lay = _page()
        self.name = kit.label(role="title")
        self.game = kit.label(role="muted")
        form = kit.Form()
        self.values: dict[str, tuple[QLabel, QLabel]] = {}
        detail = kit.Form()
        for key, text, tip, where in (
            ("host", "Base monster", "The MHFU monster your port runs on: its AI, actions and"
             " hit tables", form),
            ("bones", "Joints", "Joints in the skeleton; clips and hitboxes name them by number",
             form),
            ("clips", "Clips", "Animations in the file, one per anim #", form),
            ("groups", "Mesh groups", "Pieces of the model, each drawn with one texture", detail),
            ("vertices", "Vertices", "Points of the model's mesh", detail),
            ("textures", "Textures", "Images the model is painted with", detail),
        ):  # fmt: skip
            value = kit.label(role="mono", wrap=False)
            value.setToolTip(tip)
            self.values[key] = (where.row(text, value), value)
        self.notes_box = kit.Section("Notes", tip="What the loader noticed reading the file")
        self.notes = kit.label(role="muted", selectable=True)
        self.notes_box.body.addWidget(self.notes)
        self.more = kit.More(tip="The mesh's counts", name="more")
        self.more.body.addWidget(detail)
        for widget in (self.name, self.game, form, self.notes_box, self.more):
            lay.addWidget(widget)
        self.pages = kit.Pages(page, NoScene(studio))
        self.body.addWidget(self.pages)
        self.body.addStretch(1)

    def sync(self) -> None:
        scene = self.workspace.scene
        self.pages.show_page(scene is not None)
        if scene is None:
            return
        self.name.setText(scene.name)
        self.game.setText(GAMES.get(scene.game, scene.game))
        host_species = self.workspace.host_species
        for key, value in (
            ("host", "" if host_species is None else base_name(self.workspace)),
            ("bones", scene.rig.joint_count),
            ("groups", len(scene.groups)),
            ("vertices", scene.vertex_count),
            ("textures", len(scene.textures)),
            ("clips", len(scene.clips)),
        ):
            label, field = self.values[key]
            field.setText(str(value))
            label.setVisible(value != "")
            field.setVisible(value != "")
        self.notes_box.setVisible(bool(scene.notes))
        self.notes.setText("\n".join(f"• {note}" for note in scene.notes))


class ViewPanel(kit.Panel):
    """What the view shows and from where; nothing here changes the port."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        page, lay = _page()

        cam = kit.Section("Camera", tip="Where you look from; drag in the view to orbit")
        grid = QGridLayout()
        grid.setSpacing(4)
        for index, (key, text) in enumerate(VIEWS.items()):
            button = kit.button(
                text,
                tip=f"Looks at the monster from the {text.lower()} view",
                on=self._vp_act(f"look {key}", _look(key)),
                name=f"look.{key}",
            )
            grid.addWidget(button, index // 3, index % 3)
        frame = kit.button(
            "Frame",
            tip="Fits the camera to what is on screen, the base monster beside included",
            on=self._vp_act("frame", lambda viewport: viewport.camera.frame(viewport.bounds())),
            icon="ph.frame-corners",
            name="frame_camera",
        )
        grid.addWidget(frame, 2, 0, 1, 3)
        cam.body.addLayout(grid)
        self.fov = kit.Slider(
            15.0,
            90.0,
            40.0,
            tip="The lens: narrow flattens the monster like a telephoto, wide exaggerates depth",
            decimals=0,
            on=lambda value: self._vp_act(
                "field of view", lambda viewport: setattr(viewport.camera, "fov", value)
            )(),
            name="fov",
        )
        fov = kit.Form()
        fov.row("Field of view", self.fov)

        model = kit.Section("Model", tip="How the monster's mesh is drawn")
        self.shading = kit.Segmented(
            [(key, label) for key, (label, _) in SHADING.items()],
            tip="How the mesh is coloured",
            tips={key: tip for key, (_, tip) in SHADING.items()},
            on=lambda mode: self._vp_act(
                "shading", lambda viewport: setattr(viewport.mesh, "mode", MODES.index(mode))
            )(),
            name="shading",
        )
        self.mesh = self._toggle("Mesh", "show_mesh", "Draws the model; off leaves the bones")
        self.wire = self._toggle(
            "Wireframe", "wireframe", "Draws the mesh's triangle edges instead of its surface"
        )
        model.body.addWidget(self.shading)
        model.body.addWidget(kit.row(self.mesh, self.wire, stretch=True))

        bones = kit.Section("Skeleton", tip="The joints the animation moves")
        self.bones = self._toggle(
            "Bones",
            "show_skeleton",
            "Draws the joints and bones: amber the fork, green the lead chain, red the picked",
        )
        self.xray = self._toggle(
            "Bones on top", "skeleton_xray", "Draws the bones over the model, even inside it"
        )
        self.ids = kit.check(
            "Joint numbers",
            tip="Writes every joint's number beside it; off shows only the picked joint's",
            on=lambda checked: studio.act(
                "joint numbers", lambda: setattr(workspace, "show_joint_ids", checked)
            )(),
            name="ids",
        )
        bones.body.addWidget(kit.row(self.bones, self.xray, stretch=True))
        bones.body.addWidget(self.ids)

        around = kit.Section("Around it", tip="What the view draws beside the monster")
        self.host = kit.check(
            "Base monster beside",
            tip="Loads the base monster's own model and stands it beside yours, playing the clip"
            " it plays for the picked action: what the action really looks like",
            on=lambda checked: studio.act("base monster beside", lambda: self._host(checked))(),
            name="host",
        )
        self.ground = self._toggle("Ground", "show_ground", "Draws a floor grid under the feet")
        self.axes = self._toggle("Axes", "show_axes", "Draws the X, Y and Z axes at the origin")
        self.box = self._toggle(
            "Bounds", "show_bounds", "Draws the box around what is on screen; Frame fits to it"
        )
        self.points = self._toggle(
            "Bind points", "show_points", "Draws every vertex where it sits before any clip"
        )
        around.body.addWidget(self.host)
        around.body.addWidget(self.ground)
        self.more = kit.More(tip="The lens, and helpers for checking the model", name="more")
        self.more.body.addWidget(fov)
        self.more.body.addWidget(kit.row(self.axes, self.box, self.points, stretch=True))

        for widget in (cam, model, bones, around, self.more):
            lay.addWidget(widget)
        self.empty = NoScene(studio)
        self.pages = kit.Pages(page, self.empty)
        self.body.addWidget(self.pages)
        self.body.addStretch(1)

    def _vp_act(
        self, label: str, action: Callable[[MonsterViewport], object]
    ) -> Callable[..., None]:
        def run() -> None:
            if self.workspace.viewport is not None:
                action(self.workspace.viewport)

        return self.studio.act(label, run)

    def _toggle(self, text: str, attr: str, tip: str) -> QCheckBox:
        return kit.check(
            text,
            name=attr,
            tip=tip,
            on=lambda checked: self._vp_act(
                text, lambda viewport: setattr(viewport, attr, checked)
            )(),
        )

    def _host(self, enabled: bool) -> None:
        self.workspace.show_host = enabled
        self.workspace.sync_reference()

    def sync(self) -> None:
        workspace, viewport = self.workspace, self.workspace.viewport
        ready = viewport is not None and viewport.mesh is not None
        self.pages.show_page(ready)
        if viewport is None or viewport.mesh is None:
            if workspace.scene is not None:
                self.empty.say("No 3D view", self.studio.error or "The view starts in a moment.")
            return
        self.fov.set(viewport.camera.fov)
        kit.put(self.shading, MODES[viewport.mesh.mode])
        for box, attr in (
            (self.mesh, "show_mesh"),
            (self.wire, "wireframe"),
            (self.bones, "show_skeleton"),
            (self.xray, "skeleton_xray"),
            (self.ground, "show_ground"),
            (self.axes, "show_axes"),
            (self.box, "show_bounds"),
            (self.points, "show_points"),
        ):
            kit.put(box, getattr(viewport, attr))
        kit.put(self.ids, workspace.show_joint_ids)
        kit.put(self.host, workspace.show_host)
        species_id = workspace.browsing_species
        name = (
            None if species_id is None else species.NAMES.get(species_id, species.label(species_id))
        )
        self.host.setText(
            "Base monster beside"
            if species_id is None or workspace.browsing_the_host
            else f"{name} beside"
        )


class JointsPanel(kit.Panel):
    """The skeleton's joints: pick one to find it, tag some to isolate their geometry."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__(scroll=False)
        self.workspace, self.studio = workspace, studio
        self._picked: int | None = None
        page, lay = _page()
        self.head = kit.label(role="mono", selectable=True)
        self.head.setToolTip(FORK_TIP)
        self.undriven = kit.Alert()
        self.isolate = kit.Segmented(
            [(key, text) for key, text, _ in ISOLATE],
            tip="Which geometry the view draws, by the tagged joints",
            tips={key: tip for key, _, tip in ISOLATE},
            on=lambda key: self._mesh_act("isolate", [index for index, *_ in ISOLATE].index(key)),
            name="isolate",
        )
        clear = kit.button(
            "Clear tags",
            tip="Untags every joint",
            on=self._vp_act("clear tags", lambda viewport: viewport.tag_joints(())),
            name="untag_joints",
        )
        lead = kit.button(
            "Tag the lead chain",
            tip="Tags the root-to-fork chain: the joints a clip's travel may ride",
            on=self._vp_act(
                "tag lead",
                lambda viewport: viewport.tag_joints(
                    viewport.skeleton.lead if viewport.skeleton else ()
                ),
            ),
            name="lead",
        )
        self.table = kit.Table(
            ["Tag", "Joint", "Vertices"],
            tip="Every joint. Click one to pick it (red in the view); click its Tag box to paint"
            " the geometry it carries red, then show or hide it above.",
            swatch_column=1,
            name="joints_table",
        )
        self.table.cellClicked.connect(self._clicked)
        self._tags: tuple[object, frozenset[int]] | None = None
        for widget in (self.undriven, self.isolate, kit.row(clear, stretch=True)):
            lay.addWidget(widget)
        lay.addWidget(self.table, 1)
        self.more = kit.More(
            tip="The fork and the lead chain: where a clip's travel may ride", name="more"
        )
        self.more.body.addWidget(self.head)
        self.more.body.addWidget(kit.row(lead, stretch=True))
        lay.addWidget(self.more)
        self.pages = kit.Pages(page, NoScene(studio))
        self.body.addWidget(self.pages)

    def _vp_act(
        self, label: str, action: Callable[[MonsterViewport], object]
    ) -> Callable[..., None]:
        def run() -> None:
            viewport = self.workspace.viewport
            if viewport is not None and viewport.skeleton is not None:
                action(viewport)

        return self.studio.act(label, run)

    def _mesh_act(self, label: str, isolate: int) -> None:
        self._vp_act(label, lambda viewport: setattr(viewport.mesh, "isolate", isolate))()

    def _clicked(self, row: int, column: int) -> None:
        viewport = self.workspace.viewport
        if viewport is None or viewport.mesh is None:
            return
        if column == 0:
            tags = set(viewport.mesh.tagged) ^ {row}
            self.studio.act("tag joint", lambda: viewport.tag_joints(sorted(tags)))()
        else:
            joint = None if viewport.selected_joint == row else row
            self.studio.act("pick joint", lambda: viewport.select_joint(joint))()

    def sync(self) -> None:
        workspace, viewport = self.workspace, self.workspace.viewport
        skeleton_overlay = None if viewport is None else viewport.skeleton
        self.pages.show_page(skeleton_overlay is not None)
        if viewport is None or skeleton_overlay is None or viewport.mesh is None:
            return
        self.head.setText(
            f"fork {skeleton_overlay.fork}   lead chain "
            f"{', '.join(map(str, skeleton_overlay.lead)) or '-'}"
        )
        if workspace.undriven:
            joints = ", ".join(map(str, sorted(workspace.undriven)))
            self.undriven.setText(
                f"{sum(workspace.undriven.values())} vertices hang on joints no clip moves "
                f"({joints}):"
                " they stay put, which is why they sit apart from the animal."
            )
        self.undriven.setVisible(bool(workspace.undriven))
        kit.put(self.isolate, ISOLATE[viewport.mesh.isolate][0])
        counts = workspace.joint_counts()
        joint_count = len(skeleton_overlay.positions)
        rows = [("", str(joint), str(counts.get(joint, 0) or "")) for joint in range(joint_count)]
        colors = [joint_color(skeleton_overlay, joint) for joint in range(joint_count)]
        tips = [role(skeleton_overlay, joint) for joint in range(joint_count)]
        rebuilt = self.table.set_rows(rows, list(range(joint_count)), colors=colors, tips=tips)
        tags = (theme.current(), frozenset(viewport.mesh.tagged))
        if rebuilt or tags != self._tags:
            self._tags = tags
            checked_icon, off = (
                theme.icon("ph.check-square-fill", accent=True),
                theme.icon("ph.square"),
            )
            for joint in range(joint_count):
                item = self.table.item(joint, 0)
                if item is not None:
                    item.setIcon(checked_icon if joint in tags[1] else off)
                    item.setToolTip(
                        "Tagged: click to untag" if joint in tags[1] else "Click to tag"
                    )
        if skeleton_overlay.selected is None:
            self.table.clearSelection()
        elif self._picked != skeleton_overlay.selected:
            self.table.select_data(skeleton_overlay.selected)
            item = self.table.item(skeleton_overlay.selected, 1)
            if item is not None:
                self.table.scrollToItem(item)
        self._picked = skeleton_overlay.selected


def role(skeleton_overlay: SkeletonOverlay, joint: int) -> str:
    """A joint's part in the rig, in words: fork, lead chain, still."""
    bits = []
    if joint == skeleton_overlay.fork:
        bits.append(ROLES["fork"])
    elif joint in skeleton_overlay.lead:
        bits.append(ROLES["lead"])
    if skeleton_overlay.driven is not None and joint not in skeleton_overlay.driven:
        bits.append(ROLES["still"])
    return ". ".join(bits)


def joint_color(skeleton_overlay: SkeletonOverlay, joint: int) -> tuple[float, float, float, float]:
    """The joint's colour in the view."""
    if joint == skeleton_overlay.selected:
        return skeleton.COLOR_SELECTED
    if joint == skeleton_overlay.fork:
        return skeleton.COLOR_FORK
    if joint in skeleton_overlay.lead:
        return skeleton.COLOR_LEAD
    return skeleton.COLOR_JOINT
