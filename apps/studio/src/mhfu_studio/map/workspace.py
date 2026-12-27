# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The map workspace: one section at a time, its edit session, and the map document.

On screen a row is a "map" and a section an "area" (`core.atlas`). Selecting a section loads it
alone, the way the player walks through them; its list in the document replays into a fresh
session. Everything a panel shares (the scene, the session, the selections, the last message)
lives here.
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from mhfu import points
from mhfu.files import Extracted
from mhfu.points import Point
from mhfu.stage import STAGE_NAMES, row_name, stage_id, stage_name, stage_title
from mhfu_map_edit import ops
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.document import MANIFEST, MapDocument
from mhfu_map_edit.edit import (
    COLLISION,
    FACE,
    GROUP,
    OBJECT,
    CollisionSelection,
    EditError,
    EditOperation,
    EditSession,
    Selection,
    compose,
    count,
    describe_op,
)
from mhfu_map_edit.live import CLIMB, HOLDING, QUEST_CATCH, REAPPLIED
from mhfu_map_edit.scene import CLASS_NAMES, WALL, Key, MapScene, SceneError, group_name, open_stage

from mhfu_studio.shell import places
from mhfu_studio.shell.camera import Bounds
from mhfu_studio.shell.input import Key as KeyEvent
from mhfu_studio.shell.input import Pointer
from mhfu_studio.shell.overlay import Overlay
from mhfu_studio.shell.text import keys, plain
from mhfu_studio.shell.workspace import (
    SEND_KEY,
    Choice,
    Dock,
    Gesture,
    Job,
    Shelf,
    Shortcut,
    Step,
    ToolGroup,
    Workspace,
    register,
    save_step,
)

from .adding import AddForm
from .tools import GROUPS, MOVE, POINT, ROTATE, SCALE, SELECT, VERBS, ViewportTools

if TYPE_CHECKING:
    import moderngl

    from mhfu_studio.shell.studio import Studio

    from .render.viewport import MapViewport

VILLAGE = 139
"""The section a viewport set up with nothing loaded shows: Pokke village, row 0."""
SMALL = 50.0
"""A selection smaller than this is framed as a box this size around its centre."""
POINT_COLORS = {
    "point": (1.0, 0.82, 0.25, 1.0),
    "waypoint": (0.45, 0.85, 1.0, 1.0),
    "climb": (0.75, 1.0, 0.45, 1.0),
}
"""A named point's marker, by kind."""


CLEAR = Shortcut(("Escape",), "Clears the selection, or drops a drag or a box under way")
REMOVE = Shortcut(
    ("Delete", "Backspace"), "Removes the selection (with Collision picked: its triangles)"
)
FRAME = Shortcut(("F",), "Frames the selection, or the whole area")
#: the view's keys; `MapWorkspace.key` passes on no other
KEYS = (CLEAR, REMOVE, FRAME)
#: what a click picks, per pick kind
NOUNS = {
    GROUP: "a group",
    OBJECT: "an object",
    FACE: "a triangle",
    COLLISION: "a collision triangle",
}
#: the legend's line height and its distance from the view's corner, in points
LEGEND_ROW, LEGEND_PAD = 17.0, 12.0
TOOLS = {tool.id: tool for group in GROUPS for tool in group.tools}
TRANSFORMS = (MOVE, ROTATE, SCALE)


def climbs(ops: Sequence[EditOperation]) -> bool:
    """A collision op setting a climbable material: read at area load, so the push holds."""
    for operation in ops:
        flags = operation.get("flags")
        if operation.get("op") == "collision" and isinstance(flags, dict):
            if flags.get("material") in CLIMB:
                return True
    return False


@dataclass(frozen=True)
class Sending:
    """A send under way: `mark` is the (stage, revision) it carries, `what` its edits in words."""

    job: Job
    mark: tuple[int, int]
    what: str
    climbs: bool


class MapWorkspace(Workspace):
    name = "map"
    filters = ("Map document", MANIFEST)

    def __init__(self, game: Extracted | None = None, atlas: Atlas | None = None) -> None:
        #: why there is no game, in words
        self.data_error = ""
        #: a game handed in stays; else `locate` finds it through `places`
        self._handed = game is not None
        self.game = game
        self.atlas = atlas if atlas is not None or game is None else Atlas(game)
        self.doc = MapDocument.untitled()
        self.doc.game = game
        self._viewport: MapViewport | None = None
        self.scene: MapScene | None = None
        self.session: EditSession | None = None
        self.row: int | None = None
        self.selection = Selection()
        self.col_sel = CollisionSelection()
        self.selected_group: Key | None = None
        self.tools = ViewportTools(self)
        self.message = ""
        self.load_error = ""
        self.load_time = 0.0
        #: the bank slot an import goes into (the Textures panel picks it)
        self.tex_target = 0
        #: an import re-indexes through the slot's shipped palette
        self.tex_keep = False
        #: seconds a push watches for the area reload (0 in the village); the Game panel's
        self.catch = QUEST_CATCH
        self._want: int | None = None
        self._seen = -1
        self._assets: dict[int, MapScene | None] = {}
        #: the Add panel's form; Assets places with it too
        self.add = AddForm(self)
        #: a dock to bring forward, for the window (`take_focus`)
        self._focus: str | None = None
        self._sending: Sending | None = None
        #: the `Sending.mark` last written into the game, and the last an area then loaded with
        self._sent: tuple[int, int] | None = None
        self._loaded: tuple[int, int] | None = None
        #: the op a finding showed, and the control its panel lands on (`land`)
        self.shown_op: int | None = None
        self.landing = ""
        #: the named point the Points panel edits
        self.point: str | None = None
        self.locate()

    # the shell's hooks

    def locate(self) -> None:
        """The game from `places` again; a different one reloads the atlas and the area."""
        if self._handed:
            return
        try:
            game: Extracted | None = places.extracted(places.MHFU)
            atlas = Atlas(game) if game is not None else None
        except places.Missing as error:
            game, atlas, self.data_error = None, None, error.words
        except (OSError, ValueError) as error:
            game, atlas = None, None
            self.data_error = f"the MHFU extraction does not read as the game ({error})"
        else:
            self.data_error = ""
        if (game and game.root) == (self.game and self.game.root):
            return
        self.game, self.atlas, self.doc.game = game, atlas, game
        self._assets.clear()
        if self.scene is not None and game is not None:
            self.load_stage(self.scene.stage, row=self.row)

    @property
    def document(self) -> MapDocument:
        return self.doc

    @property
    def viewport(self) -> MapViewport | None:
        return self._viewport

    def can_open(self, path: Path) -> bool:
        return path.name == MANIFEST or (path.is_dir() and (path / MANIFEST).is_file())

    def open(self, path: Path) -> None:
        doc = MapDocument.load(path)
        doc.game = self.game
        self.doc = doc
        self._seen = -1
        stage_count = len(doc.stages)
        self.message = f"opened {doc.name} ({doc.path}): edits in {count(stage_count, 'area')}"
        if self.scene is not None:
            self.load_stage(self.scene.stage, row=self.row)
        elif doc.stages:
            self._want, self.row = doc.stages[0].number, doc.row
            self.load_stage(self._want, row=doc.row)

    def setup(self, ctx: moderngl.Context) -> MapViewport:
        from .render.viewport import MapViewport

        self._viewport = MapViewport(ctx)
        if self.scene is not None:
            self._show()
        elif self.atlas is not None:
            want = self._want if self._want is not None else VILLAGE
            self.load_stage(want, row=self.row if self._want is not None else 0)
        return self._viewport

    def shown(self) -> Hashable | None:
        scene = self.scene
        return None if scene is None else (self.doc.path, scene.stage)

    def start(self) -> Sequence[Shelf]:
        named = self.named_areas()
        if self.atlas is None:
            note = "The areas come from the game: choose the MHFU extraction under Setup."
        else:
            note = "Every other map and area is in the Areas panel."
        return (
            Shelf("Pick an area", named, note, needs=(places.MHFU,)),
            Shelf(
                "Your map mods",
                note="A map mod is a folder with a map.toml: your edits to one or more areas.",
                browse=("Open a map mod\u2026", "Opens a map mod's map.toml and its first area"),
            ),
        )

    def named_areas(self) -> tuple[Choice, ...]:
        """The areas the game names, by map: the village, then each map's entry, then by name.
        One click loads one."""
        if self.atlas is None:
            return ()
        out: list[Choice] = []
        seen: set[int] = set()
        for row in self.atlas.live_rows():
            named = [
                section
                for section in row.sections
                if section.stage in STAGE_NAMES and section.present
            ]
            named.sort(
                key=lambda scene: (
                    scene.stage != VILLAGE,
                    not scene.is_entry,
                    stage_name(scene.stage),
                )
            )
            for sec in (section for section in named if section.stage not in seen):
                seen.add(sec.stage)
                out.append(
                    Choice(
                        stage_name(sec.stage),
                        f"Loads {stage_title(sec.stage)} of {row_name(row.index)}",
                        key=f"area:{sec.stage}:{row.index}",
                        detail=stage_id(sec.stage),
                        group=row_name(row.index),
                    )
                )
        return tuple(out)

    def choose(self, key: str) -> None:
        """`area:<stage>:<row>` loads that area."""
        kind, _, rest = key.partition(":")
        stage, _, row = rest.partition(":")
        if kind != "area" or not stage.isdigit():
            raise ValueError(f"no area {key!r}")
        if not self.load_stage(int(stage), row=int(row) if row.isdigit() else None):
            raise ValueError(self.load_error or f"{stage_title(int(stage))} did not load")

    def next_steps(self) -> Sequence[Step]:
        scene, sess = self.scene, self.session
        if scene is None or sess is None:
            return ()
        edits = bool(sess.ops)
        picked = edits or not self.selection.empty or not self.col_sel.empty
        mark = (scene.stage, sess.revision)
        kind = self.tools.kind
        if edits:  # whatever the edit was
            change = Step("Change it", True)
        elif kind == COLLISION:
            change = Step("Make it climbable or move it")
        else:
            change = Step("Move it", key=TOOLS[MOVE].key)
        return (
            Step(f"Pick {NOUNS[kind]}", picked),
            change,
            save_step(edits, self.doc.dirty or self.doc.stage(scene.stage) is None),
            Step(self.send_label, self._sent == mark, SEND_KEY),
            *(
                [Step("Walk out of the area and back in", self._loaded == mark)]
                if climbs(sess.ops) and not self.in_village()
                else []
            ),
        )

    def docks(self) -> Sequence[Dock]:
        def build(module: str, panel: str) -> Callable[[Studio], Any]:
            """The panel class imported when its dock is first built (Qt loads only then)."""
            return lambda studio: getattr(import_module(f"mhfu_studio.map.panels.{module}"), panel)(
                self, studio
            )

        return (
            Dock(
                "Areas", "left", build("browser", "BrowserPanel"),
                "Every map of the game and its areas, in walking order. Click an area to load"
                " it alone, the way the player walks through them.",
            ),
            Dock(
                "View", "left", build("view", "ViewPanel"),
                "How the area is drawn: its colours, which layers show, and camera presets."
                " Changes nothing in the map.",
                shown=False,
            ),
            Dock(
                "Document", "left", build("document", "DocumentPanel"),
                "Your map edits as one document: its name, its folder and the areas it changes."
                " Open and Save are in the File menu.",
                shown=False,
            ),
            Dock(
                "Game", "left", build("game", "GamePanel"),
                "What Send to game does, putting the game's own area back, and what the last"
                " send printed.",
                shown=False,
            ),
            Dock(
                "Selection", "right", build("selection", "SelectionPanel"),
                "What you clicked in the view: move, rotate or scale it by typed amounts, remove"
                " it, and this area's edits.",
            ),
            Dock(
                "Add", "right", build("add", "AddPanel"),
                "Put a new shape, or a copy of the selection, into the area. It reuses free"
                " drawing slots, so the space left decides what fits.",
                shown=False,
            ),
            Dock(
                "Assets", "right", build("assets", "AssetsPanel"),
                "Objects and textures from the map's other areas, to copy into this one.",
                shown=False,
            ),
            Dock(
                "Groups", "right", build("groups", "GroupsPanel"),
                "Every group of the area, and the texture and colour of the one you pick.",
                shown=False,
            ),
            Dock(
                "Collision", "right", build("collision", "CollisionPanel"),
                "The invisible floors and walls the player stands on and bumps into: what is"
                " climbable, and changing the triangles you select.",
                shown=False,
            ),
            Dock(
                "Points", "right", build("points", "PointsPanel"),
                "Named places on the map for `mhfu rig goto` and `walk`: set one with the Point"
                " tool, name it here, and save the document.",
                shown=False,
            ),
            Dock(
                "Textures", "bottom", build("textures", "TexturesPanel"),
                "The area's textures: who wears each slot, and replacing one with a picture or a"
                " flat colour. Send to game shows the change in the running game.",
                shown=False,
            ),
        )  # fmt: skip

    def status(self) -> str:
        if self.data_error:
            return self.data_error
        scene = self.scene
        if scene is None:
            return "no area loaded"
        where = "" if self.row is None else f" in {row_name(self.row)}"
        return f"{stage_title(scene.stage)}{where}, loaded in {self.load_time:.2f} s"

    def close(self) -> None:
        if self._viewport is not None:
            self._viewport.release()
            self._viewport = None

    def frame(self, delta_time: float) -> None:
        self.sync_renderer()

    def hud(self) -> str:
        scene = self.scene
        return stage_title(scene.stage) if scene else plain(self.data_error) or "no area loaded"

    def hint(self) -> str:
        scene, tools = self.scene, self.tools
        if scene is None:
            return plain(self.data_error) or "Click an area in Areas to load it"
        if tools.tool == POINT:
            return "Click the ground to set a named point \u00b7 drag turns the view"
        col = tools.kind == COLLISION
        sel = self.col_sel if col else self.selection
        if sel.empty:
            if tools.tool == SELECT:
                then = ", then make it climbable or move it" if col else ""
                return (
                    f"Click {NOUNS[tools.kind]} to select it{then} \u00b7 shift-click adds"
                    " \u00b7 drag draws a box \u00b7 Alt-drag turns the view \u00b7 right-drag pans"
                )
            return (
                f"Click {NOUNS[tools.kind]} to {VERBS[tools.tool]} it \u00b7 drag turns the view"
                " \u00b7 right-drag pans"
            )
        plain_walls = col and any(
            scene.chunk(chunk_index).klass[tri_index] == WALL
            for chunk_index, tri_index in self.col_sel.tris
        )
        acts = ["make it climbable in Selection"] if plain_walls else []
        acts += [f"drag a handle to {VERBS[tools.tool]} it"] if tools.gizmo_visible else []
        acts += [f"{TOOLS[x].key} {TOOLS[x].label.lower()}" for x in TRANSFORMS if x != tools.tool]
        acts += [
            f"{keys(shortcut.keys[:1])} {verb}"
            for shortcut, verb in ((REMOVE, "remove"), (FRAME, "frame"))
            if not (col and shortcut is REMOVE)
        ]
        acts.append(f"{keys(CLEAR.keys)} deselect")
        return f"{self.selected()}: " + " \u00b7 ".join(acts)

    def selected(self) -> str:
        """The selection in words: "2 objects in group 8"."""
        if self.tools.kind == COLLISION:
            return count(len(self.col_sel), "collision triangle")
        return self.selection.describe()

    def tool_groups(self) -> Sequence[ToolGroup]:
        return GROUPS

    def tool_on(self, group: str, tool: str) -> bool:
        return self.tools.is_on(group, tool)

    def set_tool(self, group: str, tool: str, enabled: bool = True) -> None:
        self.tools.choose(group, tool, enabled)

    def pointer(self, event: Pointer) -> Gesture:
        return self.tools.pointer(event)

    def key(self, event: KeyEvent) -> bool:
        return any(event.name in shortcut.keys for shortcut in KEYS) and self.tools.key(event)

    def shortcuts(self) -> Sequence[Shortcut]:
        return KEYS

    def paint(self, overlay: Overlay) -> None:
        self._labels(overlay)
        self._points(overlay)
        self._legend(overlay)
        self.tools.paint(overlay)

    def _legend(self, overlay: Overlay) -> None:
        """What the collision's colours mean, bottom left, while the view draws it."""
        viewport = self._viewport
        if viewport is None or viewport.collision is None or not viewport.show_collision:
            return
        rows = viewport.collision.key()
        top = overlay.size[1] - LEGEND_ROW * len(rows) - LEGEND_PAD
        for index, (kind, color) in enumerate(rows):
            y = top + LEGEND_ROW * index
            overlay.rect((LEGEND_PAD, y + 2.0), (LEGEND_PAD + 11.0, y + 13.0), fill=color)
            overlay.text((LEGEND_PAD + 18.0, y), CLASS_NAMES[kind])

    def _points(self, overlay: Overlay) -> None:
        """The area's named points: a ring on the ground and the name above it."""
        viewport, here = self._viewport, self.points_here()
        if viewport is None or not here:
            return
        overlay_width, overlay_height = overlay.size
        pts = viewport.camera.project(
            np.array([point.position for point in here], np.float64), overlay.size
        )
        for point, (x, y, z) in zip(here, pts, strict=True):
            if 0.0 <= z <= 1.0 and 0.0 <= x <= overlay_width and 0.0 <= y <= overlay_height:
                color = POINT_COLORS[point.kind]
                width = 3.0 if point.name == self.point else 1.5
                overlay.circle((float(x), float(y)), 6.0, color=color, width=width)
                overlay.text((float(x) + 8.0, float(y) - 16.0), point.name, color)

    def _labels(self, overlay: Overlay) -> None:
        """The exits', arrivals' and spheres' names at their places, in their colours."""
        viewport = self._viewport
        labels = viewport.labels() if viewport is not None else []
        if viewport is None or not labels:
            return
        overlay_width, overlay_height = overlay.size
        pts = viewport.camera.project(np.array([label.pos for label in labels]), overlay.size)
        for label, (x, y, z) in zip(labels, pts, strict=True):
            if 0.0 <= z <= 1.0 and 0.0 <= x <= overlay_width and 0.0 <= y <= overlay_height:
                red, green, blue, _ = label.color
                overlay.text((float(x) + 6.0, float(y) - 8.0), label.text, (red, green, blue, 0.95))

    def reveal(self, target: Hashable, focus: str = "") -> None:
        """A finding's (stage, op index): load the stage, select what the op names, and land on
        `focus` (the edit in Selection's list)."""
        if not isinstance(target, tuple) or len(target) != 2:
            return
        stage, op_index = target
        if not isinstance(stage, int):
            return
        if self.scene is None or self.scene.stage != stage:
            self.load_stage(stage)
        sess, scene = self.session, self.scene
        if scene is None or scene.stage != stage:
            return
        if (
            sess is None
            or scene is None
            or not isinstance(op_index, int)
            or not 0 <= op_index < len(sess.ops)
        ):
            return
        operation = sess.ops[op_index]
        self.message = f"{ops.place(stage_title(stage), op_index)}: {describe_op(operation)}"
        self.shown_op, self.landing = op_index, focus
        if focus:
            self._focus = "Selection"
        group = operation.get("group")
        if isinstance(group, int) and operation.get("vertices"):
            try:
                vertex_count = scene.group(int(operation.get("sub", 0)), group).vertex_count
            except KeyError:
                return
            ids = np.array(
                [vertex for vertex in operation["vertices"] if 0 <= vertex < vertex_count], np.int64
            )
            self.tools.select(Selection(OBJECT, {(int(operation.get("sub", 0)), group): ids}, {}))
            self.frame_selection()
            self._focus = "Selection"
        elif operation.get("op") == "collision" and "tri" in operation:
            self.tools.set_kind(COLLISION)
            self.tools.select_collision(
                CollisionSelection([(int(operation.get("chunk", 1)), operation["tri"])])
            )
            self._focus = self._focus or "Collision"

    def refresh(self) -> None:
        self.message = ""  # it named the edit an undo just took back
        self.tools.reseat()

    def take_focus(self) -> str | None:
        label, self._focus = self._focus, None
        return label

    # the game

    def send_blocker(self) -> str | None:
        return self.push_blocker()

    def send(self) -> Job:
        job = self.push_job()
        scene, sess = self.scene, self.session
        if scene is not None and sess is not None:
            what = describe_op(sess.ops[0]) if len(sess.ops) == 1 else count(len(sess.ops), "edit")
            self._sending = Sending(job, (scene.stage, sess.revision), what, climbs(sess.ops))
        return job

    def ended(self, job: Job, ok: bool) -> None:
        sending, self._sending = self._sending, None
        if not ok or sending is None or sending.job is not job:
            return
        self._sent = sending.mark
        label = stage_name(sending.mark[0])
        if sending.climbs and self._loaded != sending.mark:
            self.message = f"{label}: written, but no wall is climbable yet: " + (
                "the game reads the village only once"
                if self.in_village()
                else "the area has not loaded since. Send again, then walk out and back in"
            )
        else:
            self.message = f"{label} is in the game: {sending.what}"

    def heard(self, job: Job, line: str) -> None:
        sending = self._sending
        mark = sending.mark if sending is not None and sending.job is job else None
        if line.startswith(HOLDING):
            self._sent = mark or self._sent
            self.message = (
                f"{job.title}: edit applied. Now walk out of the area and back in: a wall turns"
                f" climbable only as its area loads; {line}"
            )
        elif REAPPLIED in line:
            self._loaded = mark or self._loaded
            self.message = f"{job.title}: the area loaded with the edit in it, try the wall"

    def push_blocker(self, *, restore: bool = False) -> str | None:
        """Why the loaded section cannot be sent (restored) now; None when it can."""
        if self.game is None:
            return "no game files" + (f": {self.data_error}" if self.data_error else "")
        scene, sess = self.scene, self.session
        if scene is None or sess is None:
            return "no area loaded"
        if restore:
            return None
        if not sess.ops:
            return f"no edits to {stage_name(scene.stage)} yet"
        bad = [
            finding
            for finding in ops.check(sess.ops, base_dir=sess.base_dir)
            if finding.level == "error"
        ]
        if bad:
            return f"{bad[0].where} has an error: {bad[0].message}"
        return None

    def push_job(self, halves: Sequence[str] = (), *, restore: bool = False) -> Job:
        """`studio map push` of the loaded section's list, unsaved, on stdin: `halves` of it
        (all when empty), or with `restore` the file's own bytes back. Send and the Game panel
        both run this."""
        why = self.push_blocker(restore=restore)
        if why is not None:
            raise ValueError(why)
        scene, sess, game = self.scene, self.session, self.game
        assert scene is not None and sess is not None and game is not None
        label = stage_name(scene.stage)
        argv = ["map", "push", "--stage", str(scene.stage), "--data", str(game.root)]
        if restore:
            return Job(f"restore {label} in the game", (*argv, "--restore"))
        catch = f"{self.catch:g}"
        argv += ["--ops", "-", "--catch", catch, *(f"--{half}" for half in halves)]
        if sess.base_dir is not None:
            argv += ["--base", str(sess.base_dir)]
        if (not halves or "collision" in halves) and climbs(sess.ops):
            argv += ["--hold", catch]
        what = f"{label}'s {' and '.join(halves)}" if halves else label
        return Job(f"send {what} to the game", tuple(argv), json.dumps(sess.ops).encode())

    def in_village(self) -> bool:
        """The loaded section is in row 0 (the village), whose files the game never re-reads."""
        scene, atlas = self.scene, self.atlas
        return (
            scene is not None
            and atlas is not None
            and any(row == 0 for row, _ in atlas.rows_of(scene.stage))
        )

    # sections

    def load_stage(self, stage: int, *, row: int | None = None) -> bool:
        """Loads one section alone, unloading the previous one."""
        if self.game is None or self.atlas is None:
            self.load_error = self.data_error
            return False
        start_time = time.monotonic()
        try:
            scene = open_stage(self.game, stage)
        except SceneError as error:
            self.load_error = str(error)
            return False
        self.load_error = ""
        self.scene = scene
        if row is not None:
            self.row = row
        elif self.row is None or self.atlas.row(self.row).slot_of(stage) is None:
            rows = self.atlas.rows_of(stage)
            self.row = rows[0][0] if rows else self.row
        self.catch = 0.0 if self.in_village() else QUEST_CATCH
        self.selected_group = None
        entry = self.doc.stage(stage)
        ops: list[EditOperation] = entry.ops if entry is not None else []
        self.session = EditSession(scene, ops, self.doc.directory)
        self.doc.session = self.session
        self._seen = self.session.revision
        if ops:
            refused = [finding for finding in self.session.findings if finding.level == "error"]
            self.message = f"{stage_name(stage)}: {count(len(ops), 'edit')} applied" + (
                f", {len(refused)} refused: {refused[0].message}" if refused else ""
            )
        self.selection = Selection(self.tools.kind if self.tools.kind != COLLISION else OBJECT)
        self.col_sel = CollisionSelection()
        self.tools.reseat()
        self._show()
        self.load_time = time.monotonic() - start_time
        return True

    def _show(self) -> None:
        """The loaded section into the viewport, when there is one."""
        scene, viewport, atlas = self.scene, self._viewport, self.atlas
        if scene is not None and viewport is not None and atlas is not None:
            viewport.set_scene(scene, atlas.arrivals(scene.stage))
            self._clear_flags()
        self.add.position = (
            [float(value) for value in viewport.framed.center]
            if viewport is not None
            else [0.0] * 3
        )

    def _clear_flags(self) -> None:
        sess = self.session
        if sess is not None:
            sess.dirty.clear()
            sess.rebuilt.clear()
            sess.textures_changed = sess.collision_changed = sess.collision_preview = False

    def sync_renderer(self) -> None:
        """What the session changed -> the GPU; the selections re-derived over rebuilt groups;
        a list that got its first op joins the document."""
        viewport, sess, scene = self._viewport, self.session, self.scene
        if sess is None or scene is None:
            return
        if sess.revision != self._seen:
            self._seen = sess.revision
            if sess.ops and self.doc.stage(scene.stage) is None:
                self.doc.ensure_stage(scene.stage, ops=sess.ops, row=self.row)
        if viewport is None or viewport.mesh is None:
            return
        if sess.rebuilt:
            viewport.mesh.rebuild(set(sess.rebuilt))
            sess.rebuilt.clear()
            sess.dirty.clear()
            self.set_selection(self.selection.refresh(scene))
        if sess.dirty:
            viewport.mesh.sync(sess.dirty)
        if sess.textures_changed:
            viewport.mesh.reload_textures()
            sess.textures_changed = False
        if sess.collision_changed and viewport.collision is not None:
            viewport.collision.rebuild()
            sess.collision_changed = sess.collision_preview = False
            keep = [
                (chunk_index, tri_index)
                for chunk_index, tri_index in self.col_sel.tris
                if tri_index < scene.chunk(chunk_index).triangle_count
                and scene.chunk(chunk_index).alive[tri_index]
            ]
            self.set_collision_selection(CollisionSelection(keep))
        elif sess.collision_preview and viewport.collision is not None:
            viewport.collision.refresh_all()
            sess.collision_preview = False

    def asset_scene(self, stage: int) -> MapScene | None:
        """Another section of the row, for the asset browser; loaded once."""
        if stage not in self._assets and self.game is not None:
            try:
                self._assets[stage] = open_stage(self.game, stage)
            except SceneError:
                self._assets[stage] = None
        return self._assets.get(stage)

    # selections and edits

    def set_selection(self, sel: Selection) -> None:
        from .render.stage_mesh import HL_SELECTED

        same = sel.same(self.selection)
        self.selection = sel
        mesh = self._viewport.mesh if self._viewport is not None else None
        if mesh is not None:
            mesh.clear_highlight(HL_SELECTED)
            for key, ids in sel.vertices.items():
                mesh.highlight(key, ids, HL_SELECTED, replace=False)
        keys = list(sel.vertices)
        self.selected_group = keys[0] if len(keys) == 1 and sel.kind == GROUP else None
        if mesh is not None:
            mesh.select_group(self.selected_group)
        if sel.kind != self.tools.kind and self.tools.kind != COLLISION:
            self.tools.kind = sel.kind
        if keys and self.scene is not None:
            self.add.group = self.scene.groups.index(self.scene.group(*keys[0]))
            self.add.at_mode = 0
        self._seat(same)

    def set_collision_selection(self, sel: CollisionSelection) -> None:
        same = sel.tris == self.col_sel.tris
        self.col_sel = sel
        if self._viewport is not None and self._viewport.collision is not None:
            self._viewport.collision.select(sel.tris)
        self._seat(same)

    def _seat(self, same: bool) -> None:
        """The gizmo keeps its turn over the same selection (re-derived after a rebuild)."""
        if same:
            self.tools.follow()
        else:
            self.tools.reseat()

    def after_commit(self, ops: Sequence[EditOperation]) -> None:
        if not ops:
            return
        more = f" (+{len(ops) - 3})" if len(ops) > 3 else ""
        self.message = (
            "applied: " + "; ".join(describe_op(operation) for operation in ops[:3]) + more
        )
        warnings = self.session.warnings() if self.session else []
        if warnings:
            self.message += "   [!] " + warnings[0]
        self._check_range()

    def perform(self, what: str, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Runs a session edit and reports it in the HUD, or its refusal."""
        try:
            ops = callback(*args, **kwargs)
        except EditError as error:
            self.message = f"{what} refused: {plain(str(error))}"
            return None
        if isinstance(ops, list):
            self.after_commit(ops)
        else:
            self.message = f"{what}: done"
        self.tools.follow()
        return ops

    def delete_selected(self) -> None:
        """The collision triangles in collision mode, else the selected objects' primitives."""
        if self.session is None:
            return
        if self.tools.kind == COLLISION:
            if not self.col_sel.empty:
                self.perform("delete", self.session.collision_delete, list(self.col_sel.tris))
        elif not self.selection.empty:
            self.remove_selected(solid=False)

    def remove_selected(self, *, solid: bool) -> None:
        if self.session is None or self.selection.empty:
            return
        if self.perform("remove", self.session.remove, self.selection, solid=solid):
            self.tools.select(
                Selection(self.tools.kind if self.tools.kind != COLLISION else OBJECT)
            )

    def _check_range(self) -> None:
        bad = self.session.range_check() if self.session else {}
        if bad:
            where = ", ".join(f"{group_name(key)}: {bad_count}" for key, bad_count in bad.items())
            self.message += (
                f"   [!] vertices past what the model can store ({where}): export pulls them back"
            )

    def frame_selection(self) -> None:
        """The camera on the selection of the current pick kind, else on the whole section."""
        viewport, scene = self._viewport, self.scene
        if viewport is None or scene is None:
            return
        sel = self.col_sel if self.tools.kind == COLLISION else self.selection
        if sel.empty:
            viewport.frame_all()
            return
        low, high = sel.bounds(scene)
        bounds = Bounds(low.astype(float), high.astype(float))
        if bounds.radius < SMALL:
            bounds = Bounds(bounds.center - 4 * SMALL, bounds.center + 4 * SMALL)
        viewport.camera.frame(bounds)

    def apply_numeric(
        self, shift: Sequence[float], rotate: Sequence[float], scale: Sequence[float]
    ) -> None:
        sess, scene = self.session, self.scene
        if sess is None or scene is None:
            return
        if self.tools.kind == COLLISION:
            if not self.col_sel.empty:
                matrix = compose(
                    pivot=self.col_sel.centroid(scene), by=shift, rotate=rotate, scale=scale
                )
                sess.begin_collision(self.col_sel)
                if self.perform("transform", sess.commit_collision, matrix):
                    self.tools.turned(matrix)
            return
        if not self.selection.empty:
            matrix = compose(
                pivot=self.selection.centroid(scene), by=shift, rotate=rotate, scale=scale
            )
            if self.perform("transform", sess.apply_now, self.selection, matrix):
                self.tools.turned(matrix)

    # named points

    def points_here(self) -> list[Point]:
        """The document's points on the loaded area, or on its twin of the other time of day."""
        scene = self.scene
        return [] if scene is None else points.on_stage(self.doc.points, scene.stage, self.game)

    def place_point(self, position: tuple[float, float, float] | None) -> Point | None:
        """A new point on the loaded area at `position`, picked for the Points panel."""
        scene = self.scene
        if scene is None:
            return None
        if position is None:
            self.message = "no ground under the pointer: click the floor to set a point"
            return None
        point = Point(self.doc.new_point_name(), scene.stage, position)
        self.doc.put_point(point)
        self.point = point.name
        x, y, z = position
        self.message = f"set {point.name} at ({x:.0f}, {y:.0f}, {z:.0f}): name it in Points"
        self._focus = "Points"
        return point

    def edit_point(self, which: str, /, **changes: Any) -> str | None:
        """Change the point named `which` (fields of `Point`); the refusal in words, None when
        done."""
        old = self.doc.point(which)
        if old is None:
            return f"no point {which}"
        new = dataclasses.replace(old, **changes)
        if new.kind != "climb":
            new = dataclasses.replace(new, heading=None)
        elif new.heading is None:
            new = dataclasses.replace(new, heading=0.0)
        try:
            self.doc.put_point(new, replacing=which)
        except points.PointError as error:
            return str(error)
        self.point = new.name
        return None

    def remove_point(self, name: str) -> None:
        self.doc.remove_point(name)
        if self.point == name:
            self.point = None

    def select_group(self, key: Key | None) -> None:
        scene = self.scene
        if scene is not None:
            self.tools.select(Selection.group(scene, key) if key is not None else Selection(GROUP))


register("map", MapWorkspace)
